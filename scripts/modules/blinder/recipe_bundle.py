# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Portable snapshot of a Scene IR recipe and the external files it loads.

Writes a new directory with ``scene.blinder.json``, ``resources.json``, and
content-addressed files under ``resources/``. PBR image roles, UDIM tiles, HDRI
paths, lookdev maps, camera plates, CAD STEP/SVG inputs, and shader or
geometry-node images that resolve from the recipe directory are hashed from the
source and copied in a stream. Identical bytes are stored once. Imports must be
self-contained GLB files. Scheduled exports are omitted and recorded as a loss.
Runtime component values are opaque and are not treated as file paths. The
manifest records only bundle-relative paths.
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any

from . import api, export, scene_ir

FORMAT = "blinder.recipe_bundle/1"
SCENE_NAME = "scene.blinder.json"
MANIFEST_NAME = "resources.json"
_EXPORT_LOSS = (
    "Scheduled exports were omitted. Their destinations are not copied, "
    "and loading this bundle does not run them."
)
_KEPT = {
    "schema_version", "name", "units", "qa_preset", "auto_uv", "materials", "node_groups",
    "objects", "constraints", "animation", "rigs", "lighting", "booleans", "exports",
    "lightmap", "runtime", "texture_presets", "frame_rate", "assembly", "lookdev",
    "cameras", "solids", "metadata", "simulation", "motion_blur",
}
_LOOKDEV_FILE_KEYS = ("hdri", "hdri_path", "image")
_CAMERA_FILE_KEYS = ("plate", "background", "background_image", "image", "filepath")
_GRAPH_IMAGE_KEY = "image"
_BLOB_RE = re.compile(r"^resources/[0-9a-f]{64}(?:\.[a-z0-9]{1,8})?$")
_UDIM_RE = re.compile(r"^resources/udim/[0-9a-f]{64}/<UDIM>(?:\.[a-z0-9]{1,8})?$")
_HEX64_RE = re.compile(r"^[0-9a-fA-F]{64}$")


def bundle(filepath: str, output_dir: str, expected_sha256: str | None = None) -> dict[str, Any]:
    """Write a new directory containing the recipe and its supported inputs.

    ``expected_sha256`` is the SHA-256 of the source file bytes. The live scene
    is not modified. ``output_dir`` must not already exist.
    """
    source = _recipe_path(filepath)
    destination = _new_dir(output_dir)
    raw = source.read_bytes()
    source_sha = hashlib.sha256(raw).hexdigest()
    _check_expected(expected_sha256, source_sha)
    spec = _load_recipe(raw)
    _refuse_unsupported(spec)
    normalized = scene_ir.validate_scene_ir(copy.deepcopy(spec))
    files = _Files()
    groups = _Groups()
    omissions = _omit_exports(normalized)
    _rewrite_materials(normalized, source.parent, files, groups)
    _rewrite_imports(normalized, source.parent, files)
    _rewrite_hdri(normalized, source.parent, files)
    _rewrite_lookdev(normalized, source.parent, files)
    _rewrite_cameras(normalized, source.parent, files)
    _rewrite_solids(normalized, source.parent, files)
    _rewrite_graph_images(normalized, source.parent, files)
    scene_ir.validate_scene_ir(copy.deepcopy(normalized))
    _assert_scene_paths(normalized)
    scene_bytes = _encode(normalized)
    manifest = {
        "format": FORMAT,
        "scene": SCENE_NAME,
        "scene_sha256": hashlib.sha256(scene_bytes).hexdigest(),
        "source_sha256": source_sha,
        "resources": files.public(),
        "udim_groups": groups.public(),
        "omissions": omissions,
        "reused": files.reused,
    }
    _assert_manifest_paths(manifest)
    _publish(destination, scene_bytes, _encode(manifest), files, groups)
    return {
        "output_dir": str(destination),
        "scene": SCENE_NAME,
        "manifest": MANIFEST_NAME,
        "source_sha256": source_sha,
        "scene_sha256": manifest["scene_sha256"],
        "resources": manifest["resources"],
        "udim_groups": manifest["udim_groups"],
        "omissions": omissions,
        "reused": files.reused,
    }


class _Files:
    """Hash cache keyed by source path. File bytes are never retained."""

    def __init__(self) -> None:
        self.reused = 0
        self._source: dict[str, dict[str, Any]] = {}
        self._blob: dict[tuple[str, str], dict[str, Any]] = {}

    def add(self, path: str, label: str, use: dict[str, Any]) -> dict[str, Any]:
        source = os.path.abspath(path)
        info = self._source.get(source)
        if info is None:
            if not os.path.isfile(source):
                raise ValueError(f"{label} does not exist or is not a file")
            try:
                info = {
                    "source": source,
                    "sha256": export._sha256_file(source),
                    "bytes": os.path.getsize(source),
                    "ext": _suffix(source),
                }
            except OSError as exc:
                raise ValueError(f"{label} could not be read: {exc}") from exc
            self._source[source] = info
        key = (info["sha256"], info["ext"])
        blob = self._blob.get(key)
        placed = {"path": f"resources/{info['sha256']}{info['ext']}", "sha256": info["sha256"], "ext": info["ext"]}
        if blob is None:
            self._blob[key] = {**info, "path": placed["path"], "uses": [use]}
        else:
            self.reused += 1
            blob["uses"].append(use)
        return placed

    def public(self) -> list[dict[str, Any]]:
        items = [
            {"path": item["path"], "sha256": item["sha256"], "bytes": item["bytes"], "uses": _sort_uses(item["uses"])}
            for item in self._blob.values()
        ]
        items.sort(key=lambda item: item["path"])
        return items

    def blobs(self) -> list[dict[str, Any]]:
        return list(self._blob.values())


class _Groups:
    def __init__(self) -> None:
        self._groups: dict[tuple[Any, ...], dict[str, Any]] = {}

    def template(self, rows: list[tuple[int, str, str]], use: dict[str, Any]) -> str:
        key = tuple(rows)
        group = self._groups.get(key)
        if group is None:
            payload = "".join(f"{number} {digest}{ext}\n" for number, digest, ext in rows)
            digest = hashlib.sha256(payload.encode("utf-8")).hexdigest()
            ext = rows[0][2]
            group = {
                "ext": ext,
                "path": f"resources/udim/{digest}/<UDIM>{ext}",
                "dir": digest,
                "tiles": [
                    {"tile": number, "sha256": tile_sha, "path": f"resources/{tile_sha}{ext}"}
                    for number, tile_sha, _ext in rows
                ],
                "uses": [],
            }
            self._groups[key] = group
        group["uses"].append(use)
        return group["path"]

    def public(self) -> list[dict[str, Any]]:
        items = [
            {"path": group["path"], "tiles": group["tiles"], "uses": _sort_uses(group["uses"])}
            for group in self._groups.values()
        ]
        items.sort(key=lambda item: item["path"])
        return items

    def internal(self) -> list[dict[str, Any]]:
        return list(self._groups.values())


def _recipe_path(filepath: str) -> Path:
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("filepath must be a non-empty .blinder.json path")
    path = Path(filepath).expanduser().absolute()
    if not path.name.lower().endswith(".blinder.json"):
        raise ValueError("filepath must be a .blinder.json recipe")
    if not path.is_file():
        raise ValueError(f"Recipe file does not exist: {path.name}")
    return path


def _new_dir(output_dir: str) -> Path:
    if not isinstance(output_dir, str) or not output_dir.strip():
        raise ValueError("output_dir must be a non-empty new directory path")
    path = Path(output_dir).expanduser().absolute()
    if path.exists() or path.is_symlink():
        raise ValueError("output_dir already exists")
    return path


def _check_expected(expected: str | None, actual: str) -> None:
    if expected is None:
        return
    if not isinstance(expected, str) or _HEX64_RE.fullmatch(expected) is None:
        raise ValueError("expected_sha256 must be a SHA-256 hex digest")
    if expected.lower() != actual:
        raise ValueError(f"Recipe file changed; sha256 is {actual}")


def _load_recipe(raw: bytes) -> dict[str, Any]:
    try:
        spec = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"Recipe is not UTF-8 JSON: {exc}") from exc
    if not isinstance(spec, dict):
        raise ValueError("Recipe must be a JSON object")
    return spec


def _encode(doc: Any) -> bytes:
    return (json.dumps(doc, indent=2, sort_keys=False, allow_nan=False) + "\n").encode("utf-8")


def _suffix(path: str) -> str:
    suffix = os.path.splitext(os.path.basename(path))[1].lower()
    if re.fullmatch(r"\.[a-z0-9]{1,8}", suffix or ""):
        return suffix
    return ""


def _use(role: str, **extra: Any) -> dict[str, Any]:
    item = {"role": role}
    for key, value in extra.items():
        if value is not None:
            item[key] = value
    return item


def _sort_uses(uses: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        uses,
        key=lambda use: (
            use.get("role", ""),
            use.get("material") or "",
            use.get("object") or "",
            use.get("udim") if isinstance(use.get("udim"), int) else -1,
        ),
    )


def _refuse_unsupported(spec: dict[str, Any]) -> None:
    unknown = sorted(set(spec) - _KEPT)
    if unknown:
        raise ValueError(
            f"Recipe has fields this bundle cannot track: {unknown}. Refusing so external data is not dropped."
        )
    materials = spec.get("materials") if isinstance(spec.get("materials"), dict) else {}
    for name, mat in materials.items():
        if isinstance(mat, dict):
            _refuse_graph(mat.get("graph"), f"Material {name!r}")
    groups = spec.get("node_groups") if isinstance(spec.get("node_groups"), dict) else {}
    for name, group in groups.items():
        _refuse_graph(group, f"Node group {name!r}")
    for obj in spec.get("objects") or []:
        if not isinstance(obj, dict):
            continue
        kind = str(obj.get("kind", "")).casefold()
        filepath = obj.get("filepath")
        if kind != "import" and isinstance(filepath, str) and filepath.strip():
            raise ValueError(
                f"Object {obj.get('name')!r} filepath is not a supported input. "
                "Supported inputs are PBR images, UDIM tiles, HDRI paths, and self-contained GLB imports."
            )
        for entry in obj.get("geometry_nodes") or []:
            if isinstance(entry, dict):
                _refuse_graph(entry.get("spec"), f"Object {obj.get('name')!r}")


def _refuse_graph(graph: Any, label: str) -> None:
    """Graph image refs are rewritten later; this only rejects non-string image values."""
    if not isinstance(graph, dict):
        return
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict) or "image" not in node or node.get("image") in (None, ""):
            continue
        if not isinstance(node.get("image"), str):
            raise ValueError(f"{label} image reference must be a file path string")


def _bundled(value: str) -> bool:
    return _BLOB_RE.fullmatch(value) is not None or _UDIM_RE.fullmatch(value) is not None


def _require_bundled(value: Any, label: str) -> None:
    if not isinstance(value, str) or not _bundled(value):
        raise ValueError(f"{label} is not a bundle-relative resource path")


def _assert_scene_paths(spec: dict[str, Any]) -> None:
    for name, mat in spec.get("materials", {}).items():
        pbr = mat.get("pbr") if isinstance(mat, dict) else None
        if not isinstance(pbr, dict):
            continue
        for key in scene_ir._PBR_IMAGE_KEYS:
            slot = pbr.get(key)
            if isinstance(slot, str):
                _require_bundled(slot, f"Material {name!r} pbr.{key}")
            elif isinstance(slot, dict) and "path" in slot:
                _require_bundled(slot.get("path"), f"Material {name!r} pbr.{key}")
    lighting = spec.get("lighting")
    if isinstance(lighting, dict) and isinstance(lighting.get("hdri_path"), str) and lighting["hdri_path"].strip():
        _require_bundled(lighting["hdri_path"], "lighting.hdri_path")
    lookdev = spec.get("lookdev")
    if isinstance(lookdev, dict) and isinstance(lookdev.get("world"), dict):
        world = lookdev["world"]
        for key in _LOOKDEV_FILE_KEYS:
            if isinstance(world.get(key), str) and world[key].strip():
                _require_bundled(world[key], f"lookdev.world.{key}")
    for camera in spec.get("cameras") or []:
        if not isinstance(camera, dict):
            continue
        for key in _CAMERA_FILE_KEYS:
            if isinstance(camera.get(key), str) and camera[key].strip():
                _require_bundled(camera[key], f"Camera {camera.get('name')!r} {key}")
    solids = spec.get("solids")
    if isinstance(solids, dict):
        for sketch in solids.get("sketches") or []:
            recipe = sketch.get("recipe") if isinstance(sketch, dict) else None
            if isinstance(recipe, dict) and isinstance(recipe.get("filepath"), str) and recipe["filepath"].strip():
                _require_bundled(recipe["filepath"], f"Sketch {sketch.get('name')!r} filepath")
        for body in list(solids.get("bodies") or []) + list(solids.get("solids") or []):
            recipe = body.get("recipe") if isinstance(body, dict) else None
            if isinstance(recipe, dict) and isinstance(recipe.get("filepath"), str) and recipe["filepath"].strip():
                _require_bundled(recipe["filepath"], f"Solid {body.get('name')!r} filepath")
    for obj in spec.get("objects", []):
        if isinstance(obj, dict) and obj.get("kind") == "import":
            _require_bundled(obj.get("filepath"), f"Import {obj.get('name')!r}")
        if isinstance(obj, dict):
            for key in _CAMERA_FILE_KEYS:
                if obj.get("kind") == "camera" and isinstance(obj.get(key), str) and obj[key].strip():
                    _require_bundled(obj[key], f"Camera object {obj.get('name')!r} {key}")
            for entry in obj.get("geometry_nodes") or []:
                if isinstance(entry, dict):
                    _assert_graph_images(entry.get("spec"), f"Object {obj.get('name')!r}")
    for name, mat in spec.get("materials", {}).items():
        if isinstance(mat, dict):
            _assert_graph_images(mat.get("graph"), f"Material {name!r}")
    groups = spec.get("node_groups") if isinstance(spec.get("node_groups"), dict) else {}
    for name, group in groups.items():
        _assert_graph_images(group, f"Node group {name!r}")


def _assert_manifest_paths(manifest: dict[str, Any]) -> None:
    for item in manifest["resources"]:
        _require_bundled(item.get("path"), "resource path")
    for group in manifest["udim_groups"]:
        _require_bundled(group.get("path"), "UDIM path")
        for tile in group["tiles"]:
            _require_bundled(tile.get("path"), "UDIM tile path")


def _omit_exports(spec: dict[str, Any]) -> list[dict[str, Any]]:
    exports = spec.get("exports") if isinstance(spec.get("exports"), list) else []
    spec["exports"] = []
    if not exports:
        return []
    omission: dict[str, Any] = {"kind": "exports", "count": len(exports), "loss": _EXPORT_LOSS}
    profiles = [item["profile"] for item in exports if isinstance(item, dict) and isinstance(item.get("profile"), str)]
    if profiles:
        omission["profiles"] = profiles
    return [omission]


def _rewrite_materials(spec: dict[str, Any], base: Path, files: _Files, groups: _Groups) -> None:
    for mat_name, mat in spec.get("materials", {}).items():
        if not isinstance(mat, dict) or not isinstance(mat.get("pbr"), dict):
            continue
        pbr = mat["pbr"]
        shared = None
        if pbr.get("udim") is not None:
            shared = api._udim_numbers(pbr["udim"], label=f"Material {mat_name!r} pbr.udim")
        for key in scene_ir._PBR_IMAGE_KEYS:
            if key not in pbr or pbr[key] is None:
                continue
            pbr[key] = _rewrite_image(
                pbr[key], shared, f"Material {mat_name!r} pbr.{key}", base, files, groups,
                _use(key, material=mat_name),
            )


def _rewrite_image(slot: Any, shared: list[int] | None, label: str, base: Path, files: _Files, groups: _Groups,
                   use: dict[str, Any]) -> Any:
    coerced = api._coerce_pbr_image(slot, shared, label=label)
    if coerced is None:
        return None
    if isinstance(coerced, str):
        return files.add(scene_ir._resolve_rel_path(coerced, str(base)), label, use)["path"]
    resolved = scene_ir._resolve_rel_path(coerced["path"], str(base))
    if "<UDIM>" not in os.path.basename(resolved):
        raise ValueError(f"{label} UDIM path must contain <UDIM> in the filename")
    rows: list[tuple[int, str, str]] = []
    exts: set[str] = set()
    for number in coerced["udim"]:
        placed = files.add(resolved.replace("<UDIM>", str(number)), f"{label} tile {number}", {**use, "udim": number})
        exts.add(placed["ext"])
        rows.append((number, placed["sha256"], placed["ext"]))
    if len(exts) != 1:
        raise ValueError(f"{label} UDIM tiles must share one file extension")
    relative = groups.template(rows, use)
    if isinstance(slot, str):
        return relative
    rewritten = {key: value for key, value in slot.items() if key != "filepath"}
    rewritten["path"] = relative
    rewritten["udim"] = list(coerced["udim"])
    return rewritten


def _rewrite_imports(spec: dict[str, Any], base: Path, files: _Files) -> None:
    for obj in spec.get("objects", []):
        if not isinstance(obj, dict) or obj.get("kind") != "import":
            continue
        label = f"Import {obj.get('name')!r}"
        authored = obj.get("filepath")
        if not isinstance(authored, str) or not authored.strip():
            raise ValueError(f"{label} requires a filepath")
        if not authored.lower().endswith(".glb"):
            raise ValueError(
                f"{label} is not a self-contained GLB. "
                "Only a .glb with no external URIs can be bundled; other imports are refused."
            )
        source = scene_ir._resolve_rel_path(authored, str(base))
        if not os.path.isfile(source):
            raise ValueError(f"{label} does not exist or is not a file")
        obj["filepath"] = files.add(source, label, _use("import", object=obj.get("name")))["path"]


def _safe_recipe_file(authored: str, base: Path, label: str) -> str:
    if not isinstance(authored, str) or not authored.strip():
        raise ValueError(f"{label} must be a non-empty file path")
    lowered = authored.strip().casefold()
    if lowered.startswith(("http://", "https://", "data:", "file:")):
        raise ValueError(f"{label} is not a local file path that can be bundled safely")
    resolved = Path(scene_ir._resolve_rel_path(authored, str(base)))
    try:
        resolved = resolved.resolve()
    except OSError as exc:
        raise ValueError(f"{label} could not be resolved: {exc}") from exc
    if not resolved.is_file():
        raise ValueError(
            f"{label} could not be resolved safely from the recipe directory: {authored!r}"
        )
    if not os.path.isabs(authored):
        try:
            resolved.relative_to(base.resolve())
        except ValueError as exc:
            raise ValueError(
                f"{label} resolves outside the recipe directory: {authored!r}"
            ) from exc
    return str(resolved)


def _rewrite_lookdev(spec: dict[str, Any], base: Path, files: _Files) -> None:
    lookdev = spec.get("lookdev")
    if not isinstance(lookdev, dict) or not isinstance(lookdev.get("world"), dict):
        return
    world = lookdev["world"]
    for key in _LOOKDEV_FILE_KEYS:
        authored = world.get(key)
        if not isinstance(authored, str) or not authored.strip():
            continue
        world[key] = files.add(
            _safe_recipe_file(authored, base, f"lookdev.world.{key}"),
            f"lookdev.world.{key}",
            _use("lookdev", material=key),
        )["path"]
        if key != "hdri":
            world["hdri"] = world[key]


def _rewrite_cameras(spec: dict[str, Any], base: Path, files: _Files) -> None:
    for camera in spec.get("cameras") or []:
        if not isinstance(camera, dict):
            continue
        name = camera.get("name")
        for key in _CAMERA_FILE_KEYS:
            authored = camera.get(key)
            if not isinstance(authored, str) or not authored.strip():
                continue
            camera[key] = files.add(
                _safe_recipe_file(authored, base, f"Camera {name!r} {key}"),
                f"Camera {name!r} {key}",
                _use("camera_plate", object=name),
            )["path"]
    for obj in spec.get("objects") or []:
        if not isinstance(obj, dict) or obj.get("kind") != "camera":
            continue
        name = obj.get("name")
        for key in _CAMERA_FILE_KEYS:
            authored = obj.get(key)
            if not isinstance(authored, str) or not authored.strip():
                continue
            obj[key] = files.add(
                _safe_recipe_file(authored, base, f"Camera object {name!r} {key}"),
                f"Camera object {name!r} {key}",
                _use("camera_plate", object=name),
            )["path"]


def _rewrite_solids(spec: dict[str, Any], base: Path, files: _Files) -> None:
    solids = spec.get("solids")
    if not isinstance(solids, dict):
        return
    for sketch in solids.get("sketches") or []:
        if not isinstance(sketch, dict):
            continue
        recipe = sketch.get("recipe")
        if not isinstance(recipe, dict):
            continue
        authored = recipe.get("filepath")
        if not isinstance(authored, str) or not authored.strip():
            continue
        recipe["filepath"] = files.add(
            _safe_recipe_file(authored, base, f"Sketch {sketch.get('name')!r} filepath"),
            f"Sketch {sketch.get('name')!r} filepath",
            _use("solid_sketch", object=sketch.get("name")),
        )["path"]
    bodies = list(solids.get("bodies") or [])
    if isinstance(solids.get("solids"), list):
        bodies.extend(solids["solids"])
    for body in bodies:
        if not isinstance(body, dict):
            continue
        recipe = body.get("recipe")
        if not isinstance(recipe, dict):
            continue
        authored = recipe.get("filepath")
        if not isinstance(authored, str) or not authored.strip():
            continue
        recipe["filepath"] = files.add(
            _safe_recipe_file(authored, base, f"Solid {body.get('name')!r} filepath"),
            f"Solid {body.get('name')!r} filepath",
            _use("solid", object=body.get("name")),
        )["path"]


def _rewrite_graph_images(spec: dict[str, Any], base: Path, files: _Files) -> None:
    materials = spec.get("materials") if isinstance(spec.get("materials"), dict) else {}
    for name, mat in materials.items():
        if isinstance(mat, dict):
            _rewrite_graph(mat.get("graph"), f"Material {name!r}", base, files, material=name)
    groups = spec.get("node_groups") if isinstance(spec.get("node_groups"), dict) else {}
    for name, group in groups.items():
        _rewrite_graph(group, f"Node group {name!r}", base, files, material=name)
    for obj in spec.get("objects") or []:
        if not isinstance(obj, dict):
            continue
        for entry in obj.get("geometry_nodes") or []:
            if isinstance(entry, dict):
                _rewrite_graph(
                    entry.get("spec"),
                    f"Object {obj.get('name')!r}",
                    base,
                    files,
                    object_name=obj.get("name"),
                )


def _rewrite_graph(
    graph: Any,
    label: str,
    base: Path,
    files: _Files,
    *,
    material: str | None = None,
    object_name: str | None = None,
) -> None:
    if not isinstance(graph, dict):
        return
    for node in graph.get("nodes") or []:
        if not isinstance(node, dict):
            continue
        authored = node.get(_GRAPH_IMAGE_KEY)
        if not isinstance(authored, str) or not authored.strip():
            continue
        node[_GRAPH_IMAGE_KEY] = files.add(
            _safe_recipe_file(authored, base, f"{label} image"),
            f"{label} image",
            _use("node_image", material=material, object=object_name),
        )["path"]


def _assert_graph_images(graph: Any, label: str) -> None:
    if not isinstance(graph, dict):
        return
    for node in graph.get("nodes") or []:
        if isinstance(node, dict) and isinstance(node.get("image"), str) and node["image"].strip():
            _require_bundled(node["image"], f"{label} image")


def _rewrite_hdri(spec: dict[str, Any], base: Path, files: _Files) -> None:
    lighting = spec.get("lighting")
    if not isinstance(lighting, dict):
        return
    authored = lighting.get("hdri_path")
    if not isinstance(authored, str) or not authored.strip():
        if lighting.get("preset") == "hdri_environment":
            raise ValueError("hdri_environment requires hdri_path so the bundle can include the environment image")
        return
    lighting["hdri_path"] = files.add(
        scene_ir._resolve_rel_path(authored, str(base)), "lighting.hdri_path", _use("hdri"),
    )["path"]


def _require_self_contained_glb(path: str, label: str) -> None:
    try:
        document = export._read_gltf_document(path)
    except (OSError, RuntimeError, ValueError, UnicodeError) as exc:
        raise ValueError(f"{label} is not a self-contained GLB") from exc
    asset = document.get("asset") if isinstance(document.get("asset"), dict) else {}
    if not str(asset.get("version") or "").startswith("2"):
        raise ValueError(f"{label} is not a self-contained GLB")
    uris: list[str] = []
    _collect_uris(document, uris)
    external = [uri for uri in uris if not uri.startswith("data:")]
    if external:
        shown = ", ".join(repr(uri) for uri in external[:4])
        raise ValueError(
            f"{label} GLB is not self-contained; it references {shown}. External buffers and images are refused."
        )


def _collect_uris(node: Any, found: list[str]) -> None:
    if isinstance(node, dict):
        uri = node.get("uri")
        if isinstance(uri, str):
            found.append(uri)
        for value in node.values():
            _collect_uris(value, found)
    elif isinstance(node, list):
        for value in node:
            _collect_uris(value, found)


def _publish(destination: Path, scene_bytes: bytes, manifest_bytes: bytes, files: _Files, groups: _Groups) -> None:
    destination.parent.mkdir(parents=True, exist_ok=True)
    if destination.exists() or destination.is_symlink():
        raise ValueError("output_dir already exists")
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".blinder-bundle-") as tmp:
        root = Path(tmp)
        (root / "resources").mkdir()
        for blob in files.blobs():
            staged = root / blob["path"]
            staged.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(blob["source"], staged)
            os.chmod(staged, 0o644)
            _check_staged(staged, blob["sha256"], blob["bytes"])
            for use in blob["uses"]:
                if use["role"] == "import":
                    _require_self_contained_glb(str(staged), f"Import {use.get('object')!r}")
                    break
        for group in groups.internal():
            for tile in group["tiles"]:
                link = root / "resources" / "udim" / group["dir"] / f"{tile['tile']}{group['ext']}"
                link.parent.mkdir(parents=True, exist_ok=True)
                blob = root / tile["path"]
                try:
                    os.link(blob, link)
                except OSError:
                    shutil.copyfile(blob, link)
                os.chmod(link, 0o644)
                if export._sha256_file(str(link)) != tile["sha256"]:
                    raise ValueError(f"Staged UDIM tile {tile['tile']} digest does not match")
        for name, payload in ((SCENE_NAME, scene_bytes), (MANIFEST_NAME, manifest_bytes)):
            path = root / name
            path.write_bytes(payload)
            os.chmod(path, 0o644)
        os.rename(tmp, destination)


def _check_staged(path: Path, digest: str, size: int) -> None:
    if export._sha256_file(str(path)) != digest or os.path.getsize(path) != size:
        raise ValueError(f"Staged copy digest does not match {path.name}")


__all__ = ["FORMAT", "bundle"]
