# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Typed runtime metadata for glTF and USD assets.

Scene and node records carry a stable id and namespaced arbitrary JSON
components (``engine:socket``, ``engine:event``, and anything else of that
shape). :func:`annotate` embeds that object in the asset and writes a
versioned ``.runtime.json`` sidecar bound to the file's SHA-256 and those
ids. :func:`verify` reports ``ok``, ``missing``, ``stale``, ``mismatch``,
``invalid``, or ``unsupported``.

Metadata object::

    {
      "scene": {"id": "scene_main", "components": {"engine:event": {...}}},
      "nodes": [{"name": "Socket", "id": "node_socket", "components": {"engine:socket": {...}}}]
    }

``annotate(filepath, metadata, *, sidecar_path=None) -> dict``
    Rewrite ``filepath`` and write the sidecar. ``sidecar_path`` defaults to
    ``filepath + ".runtime.json"`` (see :func:`default_sidecar_path`).

    Returns:
        filepath, sidecar_path, kind (``gltf``, ``glb``, ``usd``, ``usda``,
        ``usdc``), sha256, version, scene_id, node_ids (name to id),
        embedded (``gltf_extras`` or ``usd_custom_data``), unsupported
        (list of ``{feature, path, reason}``). ``.usdz`` raises
        ``UnsupportedFeature`` with ``feature == "usdz"``.

    Raises:
        MetadataValidationError: metadata is not the object above.
        UnsupportedFeature: format or glTF/USD feature this module will not
        guess at (``.usdz`` packages, non-2.x glTF, non-object ``extras``,
        missing ``pxr``). ``feature`` is the machine-readable name.
        RuntimeMetadataError: missing file, corrupt container, unknown node
        name, or an ambiguous node/prim name.

``verify(filepath, sidecar_path=None) -> dict``
    Never raises for a missing, stale, mismatched, invalid, or unsupported
    asset. Returns ok, status, filepath, sidecar_path, kind, errors, sha256,
    expected_sha256, metadata. ``kind`` is ``gltf``, ``glb``, ``usd``,
    ``usda``, ``usdc``, or ``usdz`` when the extension is recognized.
    ``.usdz`` uses the same pxr read path as the other USD kinds and is not
    written by :func:`annotate`. ``metadata`` is the embedded object when it
    was read, otherwise ``None``. ``status == "stale"`` means the asset
    bytes no longer match ``asset.sha256``. ``status == "missing"`` means
    the asset, the sidecar, or the embedded block is absent.

Embedding:
    glTF/GLB: ``extras.blinder_runtime`` on the default scene and on each
    named node, ``{version, id, components}``. Other extras keys and binary
    chunks are kept. JSON is rewritten without pretty-print whitespace.
    USD/USDA/USDC via ``pxr``: layer ``customLayerData`` plus uniform custom
    attributes and custom data on the default prim and on each node prim.
    The ``blinder:runtime:components`` string is the lossless JSON. Typed
    custom data and ``blinder:runtime:component:*`` attributes mirror values
    USD can represent. JSON null, empty arrays, mixed arrays, and integers
    outside int64 are listed in ``unsupported`` and kept only in that JSON.
    ``.usdz`` is verified through that same read path. Packages are not
    rewritten here.

Sidecar (``format`` ``blinder.runtime``, ``version`` 1)::

    {
      "format": "blinder.runtime",
      "version": 1,
      "asset": {"sha256": "<hex of the annotated file>", "kind": "glb"},
      "scene": {...},
      "nodes": [...]
    }

The sidecar stores no filesystem path. Relative ``filepath`` values are
resolved against the process working directory.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import struct
from typing import Any

SIDECAR_VERSION = 1
FORMAT_ID = "blinder.runtime"
GLTF_EXTRAS_KEY = "blinder_runtime"
USD_PREFIX = "blinder:runtime"

_GLB_MAGIC = b"glTF"
_GLB_JSON = 0x4E4F534A
_GLB_VERSION = 2
_KIND_EMBEDDED = {
    "gltf": "gltf_extras",
    "glb": "gltf_extras",
    "usd": "usd_custom_data",
    "usda": "usd_custom_data",
    "usdc": "usd_custom_data",
}
_COMPONENT_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(:[A-Za-z_][A-Za-z0-9_]*)+$")
_FIELD_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_MAX_DEPTH = 32
_INT32_MIN, _INT32_MAX = -2**31, 2**31 - 1
_INT64_MIN, _INT64_MAX = -2**63, 2**63 - 1
_OMIT = object()

__all__ = [
    "FORMAT_ID",
    "GLTF_EXTRAS_KEY",
    "SIDECAR_VERSION",
    "MetadataValidationError",
    "RuntimeMetadataError",
    "UnsupportedFeature",
    "annotate",
    "default_sidecar_path",
    "verify",
]


class RuntimeMetadataError(Exception):
    """The asset could not be annotated, or an embedded block is corrupt."""


class MetadataValidationError(RuntimeMetadataError):
    """``metadata`` does not match the scene/nodes object."""


class UnsupportedFeature(RuntimeMetadataError):
    """A container feature this module refuses to rewrite."""

    def __init__(self, feature: str, detail: str):
        self.feature = feature
        self.detail = detail
        super().__init__(f"unsupported {feature}: {detail}")


def default_sidecar_path(filepath: str | os.PathLike[str]) -> str:
    """Return ``abspath(filepath) + ".runtime.json"``."""
    return _abspath(filepath) + ".runtime.json"


def annotate(
    filepath: str | os.PathLike[str],
    metadata: dict[str, Any],
    *,
    sidecar_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Embed ``metadata`` and write the versioned sidecar. See the module docstring."""
    normalized = _normalize_metadata(metadata)
    path = _abspath(filepath)
    if not os.path.isfile(path):
        raise RuntimeMetadataError(f"asset file not found: {path}")
    kind = _kind(path)
    if kind == "usdz":
        raise UnsupportedFeature(
            "usdz",
            "USDZ is not updated in place; annotate a .usd, .usda, or .usdc layer",
        )
    side = default_sidecar_path(path) if sidecar_path is None else _abspath(sidecar_path)
    parent = os.path.dirname(side)
    if parent and not os.path.isdir(parent):
        raise RuntimeMetadataError(f"sidecar directory does not exist: {parent}")

    if kind in ("gltf", "glb"):
        _write_gltf(path, normalized, binary=kind == "glb")
        unsupported: list[dict[str, str]] = []
    else:
        unsupported = _write_usd(path, normalized)

    digest = _sha256(path)
    _write_json_atomic(side, _sidecar_document(normalized, digest, kind))
    return {
        "filepath": path,
        "sidecar_path": side,
        "kind": kind,
        "sha256": digest,
        "version": SIDECAR_VERSION,
        "scene_id": normalized["scene"]["id"],
        "node_ids": {node["name"]: node["id"] for node in normalized["nodes"]},
        "embedded": _KIND_EMBEDDED[kind],
        "unsupported": unsupported,
    }


def verify(
    filepath: str | os.PathLike[str],
    sidecar_path: str | os.PathLike[str] | None = None,
) -> dict[str, Any]:
    """Check the sidecar hash, embedded block, and stable ids. See the module docstring."""
    path = _abspath(filepath)
    side = default_sidecar_path(path) if sidecar_path is None else _abspath(sidecar_path)
    report: dict[str, Any] = {
        "ok": False,
        "status": "missing",
        "filepath": path,
        "sidecar_path": side,
        "kind": None,
        "errors": [],
        "sha256": None,
        "expected_sha256": None,
        "metadata": None,
    }
    if not os.path.isfile(path):
        report["errors"].append("asset file is missing")
        return report
    report["sha256"] = _sha256(path)
    try:
        kind = _kind(path)
    except UnsupportedFeature as exc:
        report["status"] = "unsupported"
        report["errors"].append(str(exc))
        return report
    report["kind"] = kind
    if not os.path.isfile(side):
        report["errors"].append("runtime sidecar is missing")
        return report

    loaded = _load_sidecar(side)
    if loaded[0] != "ok":
        report["status"] = loaded[0]
        report["errors"].extend(loaded[1])
        return report
    document = loaded[2]
    expected = document["asset"]["sha256"]
    report["expected_sha256"] = expected
    if report["sha256"] != expected:
        report["status"] = "stale"
        report["errors"].append("asset sha256 does not match the sidecar; the sidecar is stale")
        return report
    if document["asset"]["kind"] != kind:
        report["status"] = "mismatch"
        report["errors"].append(
            f"sidecar kind {document['asset']['kind']!r} does not match file kind {kind!r}"
        )
        return report

    try:
        embedded = _read_embedded(path, kind)
    except UnsupportedFeature as exc:
        report["status"] = "unsupported"
        report["errors"].append(str(exc))
        return report
    except (RuntimeMetadataError, OSError, ValueError) as exc:
        report["status"] = "invalid"
        report["errors"].append(str(exc))
        return report
    if embedded is None:
        report["errors"].append("embedded runtime metadata is missing")
        return report

    report["metadata"] = embedded
    errors = _compare_metadata(document, embedded)
    if errors:
        report["status"] = "mismatch"
        report["errors"].extend(errors)
        return report
    report["ok"] = True
    report["status"] = "ok"
    return report


def transfer_usd_sidecar(source, destination):
    """Rebind a verified runtime sidecar after a lossless USD layer edit.

    Preserve inherited opinions. Re-annotating would put unnecessary local
    overrides on the new stage. The digest covers the root file only.
    """
    if not os.path.lexists(default_sidecar_path(source)):
        return False
    original = verify(source)
    if not original["ok"]:
        raise RuntimeMetadataError(f"Invalid runtime sidecar: {original['errors']}")
    path = _abspath(destination)
    document = _sidecar_document(original["metadata"], _sha256(path), _kind(path))
    embedded = _read_usd_embedded(path)
    if not embedded or _compare_metadata(document, embedded):
        raise RuntimeMetadataError("Derived stage does not preserve embedded runtime metadata")
    _write_json_atomic(default_sidecar_path(path), document)
    return True


def _abspath(filepath: str | os.PathLike[str]) -> str:
    if isinstance(filepath, os.PathLike):
        filepath = os.fspath(filepath)
    if not isinstance(filepath, str) or filepath.strip() == "":
        raise RuntimeMetadataError("filepath must be a non-empty path")
    return os.path.abspath(filepath)


def _kind(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    if ext in (".gltf", ".glb", ".usd", ".usda", ".usdc", ".usdz"):
        return ext[1:]
    label = ext or "(none)"
    raise UnsupportedFeature(
        "format",
        f"extension {label} is not supported; use .gltf, .glb, .usd, .usda, .usdc, or .usdz",
    )


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 16), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _dump(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def _write_json_atomic(path: str, value: Any) -> None:
    payload = (_dump(value) + "\n").encode("utf-8")
    _write_bytes_atomic(path, payload)


def _write_bytes_atomic(path: str, payload: bytes) -> None:
    directory = os.path.dirname(path)
    tmp = os.path.join(directory, f".{os.path.basename(path)}.runtime.tmp")
    try:
        with open(tmp, "wb") as handle:
            handle.write(payload)
        os.replace(tmp, path)
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _normalize_metadata(metadata: Any) -> dict[str, Any]:
    _validate_metadata(metadata)
    return json.loads(_dump(metadata))


def _validate_metadata(metadata: Any, *, label: str = "metadata") -> None:
    if not isinstance(metadata, dict):
        raise MetadataValidationError(f"{label} must be an object")
    extra = set(metadata) - {"scene", "nodes"}
    if extra:
        raise MetadataValidationError(f"{label} has unknown keys: {sorted(extra)}")
    if "scene" not in metadata or "nodes" not in metadata:
        raise MetadataValidationError(f"{label} requires scene and nodes")
    scene = metadata["scene"]
    if not isinstance(scene, dict):
        raise MetadataValidationError(f"{label}.scene must be an object")
    scene_extra = set(scene) - {"id", "components"}
    if scene_extra or "id" not in scene or "components" not in scene:
        raise MetadataValidationError(f"{label}.scene requires id and components only")
    _validate_id(scene["id"], f"{label}.scene.id")
    _validate_components(scene["components"], f"{label}.scene.components")
    nodes = metadata["nodes"]
    if not isinstance(nodes, list):
        raise MetadataValidationError(f"{label}.nodes must be an array")
    seen_names: set[str] = set()
    seen_ids = {scene["id"]}
    for index, node in enumerate(nodes):
        where = f"{label}.nodes[{index}]"
        if not isinstance(node, dict):
            raise MetadataValidationError(f"{where} must be an object")
        node_extra = set(node) - {"name", "id", "components"}
        if node_extra or not {"name", "id", "components"} <= set(node):
            raise MetadataValidationError(f"{where} requires name, id, and components only")
        name = node["name"]
        if not isinstance(name, str) or name == "" or "\x00" in name or len(name) > 1024:
            raise MetadataValidationError(f"{where}.name must be a non-empty string up to 1024 characters")
        if name in seen_names:
            raise MetadataValidationError(f"duplicate node name {name!r}")
        seen_names.add(name)
        _validate_id(node["id"], f"{where}.id")
        if node["id"] in seen_ids:
            raise MetadataValidationError(f"duplicate id {node['id']!r}")
        seen_ids.add(node["id"])
        _validate_components(node["components"], f"{where}.components")


def _validate_id(value: Any, label: str) -> None:
    if not isinstance(value, str) or _ID_RE.fullmatch(value) is None:
        raise MetadataValidationError(
            f"{label} must be 1-128 characters of letters, digits, and . _ : -"
        )


def _validate_components(components: Any, label: str) -> None:
    if not isinstance(components, dict):
        raise MetadataValidationError(f"{label} must be an object")
    for key, value in components.items():
        if not isinstance(key, str) or _COMPONENT_KEY_RE.fullmatch(key) is None:
            raise MetadataValidationError(
                f"{label} key {key!r} must be a namespaced identifier such as engine:socket"
            )
        _validate_json(value, f"{label}.{key}", 1)


def _validate_json(value: Any, label: str, depth: int) -> None:
    if depth > _MAX_DEPTH:
        raise MetadataValidationError(f"{label} is nested deeper than {_MAX_DEPTH} levels")
    if value is None or isinstance(value, str):
        return
    if isinstance(value, bool):
        return
    if isinstance(value, int):
        return
    if isinstance(value, float):
        if not math.isfinite(value):
            raise MetadataValidationError(f"{label} is not a finite number")
        return
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise MetadataValidationError(f"{label} has a non-string key")
            _validate_json(item, f"{label}.{key}", depth + 1)
        return
    if isinstance(value, list):
        for index, item in enumerate(value):
            _validate_json(item, f"{label}[{index}]", depth + 1)
        return
    raise MetadataValidationError(f"{label} has unsupported JSON type {type(value).__name__}")


def _sidecar_document(metadata: dict[str, Any], digest: str, kind: str) -> dict[str, Any]:
    return {
        "format": FORMAT_ID,
        "version": SIDECAR_VERSION,
        "asset": {"sha256": digest, "kind": kind},
        "scene": metadata["scene"],
        "nodes": metadata["nodes"],
    }


def _load_sidecar(path: str) -> tuple[str, list[str], dict[str, Any]]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            document = json.load(handle)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        return "invalid", [f"runtime sidecar is not valid JSON: {exc}"], {}
    if not isinstance(document, dict):
        return "invalid", ["runtime sidecar must be a JSON object"], {}
    if document.get("format") != FORMAT_ID:
        return "invalid", [f"runtime sidecar format {document.get('format')!r} is not {FORMAT_ID}"], {}
    if "version" not in document:
        return "invalid", ["runtime sidecar is missing version"], {}
    if document["version"] != SIDECAR_VERSION:
        return "unsupported", [f"sidecar version {document['version']!r} is not supported"], document
    extra = set(document) - {"format", "version", "asset", "scene", "nodes"}
    if extra:
        return "invalid", [f"runtime sidecar has unknown keys: {sorted(extra)}"], {}
    asset = document.get("asset")
    if not isinstance(asset, dict) or set(asset) != {"sha256", "kind"}:
        return "invalid", ["runtime sidecar asset must contain sha256 and kind only"], {}
    sha = asset["sha256"]
    if not isinstance(sha, str) or re.fullmatch(r"[0-9a-f]{64}", sha) is None:
        return "invalid", ["runtime sidecar asset.sha256 must be 64 lowercase hex characters"], {}
    if not isinstance(asset["kind"], str):
        return "invalid", ["runtime sidecar asset.kind must be a string"], {}
    try:
        _validate_metadata({"scene": document.get("scene"), "nodes": document.get("nodes")}, label="sidecar")
    except MetadataValidationError as exc:
        return "invalid", [str(exc)], {}
    return "ok", [], document


def _compare_metadata(sidecar: dict[str, Any], embedded: dict[str, Any]) -> list[str]:
    errors: list[str] = []
    if sidecar["scene"]["id"] != embedded["scene"]["id"]:
        errors.append(
            f"scene id mismatch: sidecar {sidecar['scene']['id']!r}, embedded {embedded['scene']['id']!r}"
        )
    side_nodes = {node["name"]: node for node in sidecar["nodes"]}
    file_nodes = {node["name"]: node for node in embedded["nodes"]}
    for name in sorted(set(side_nodes) | set(file_nodes)):
        side = side_nodes.get(name)
        found = file_nodes.get(name)
        if side is None:
            errors.append(f"embedded node {name!r} is not in the sidecar")
            continue
        if found is None:
            errors.append(f"sidecar node {name!r} is missing from the asset")
            continue
        if side["id"] != found["id"]:
            errors.append(f"node {name!r} id mismatch: sidecar {side['id']!r}, embedded {found['id']!r}")
    if _dump(sidecar["scene"]["components"]) != _dump(embedded["scene"]["components"]):
        errors.append("scene components do not match the sidecar")
    for name, side in side_nodes.items():
        found = file_nodes.get(name)
        if found is None:
            continue
        if _dump(side["components"]) != _dump(found["components"]):
            errors.append(f"node {name!r} components do not match the sidecar")
    return errors


def _runtime_block(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "version": SIDECAR_VERSION,
        "id": record["id"],
        "components": record["components"],
    }


def _write_gltf(path: str, metadata: dict[str, Any], *, binary: bool) -> None:
    if binary:
        with open(path, "rb") as handle:
            data = handle.read()
        document, rest = _parse_glb(data)
    else:
        document = _parse_gltf_json(path)
        rest = []
    _apply_gltf(document, metadata)
    if binary:
        _write_bytes_atomic(path, _pack_glb(document, rest))
    else:
        _write_bytes_atomic(path, _dump_gltf(document))


def _dump_gltf(document: dict[str, Any]) -> bytes:
    try:
        text = json.dumps(document, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    except (TypeError, ValueError) as exc:
        raise RuntimeMetadataError(f"glTF JSON could not be written: {exc}") from exc
    return text.encode("utf-8")


def _parse_gltf_json(path: str) -> dict[str, Any]:
    try:
        with open(path, "rb") as handle:
            data = handle.read()
    except OSError as exc:
        raise RuntimeMetadataError(f"could not read glTF: {exc}") from exc
    if data.startswith(_GLB_MAGIC):
        raise UnsupportedFeature("gltf", "file extension is .gltf but the contents are GLB")
    try:
        document = json.loads(data.decode("utf-8"))
    except UnicodeError as exc:
        raise RuntimeMetadataError("glTF file is not UTF-8") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeMetadataError(f"glTF file is not valid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise RuntimeMetadataError("glTF JSON root must be an object")
    return document


def _parse_glb(data: bytes) -> tuple[dict[str, Any], list[tuple[int, bytes]]]:
    if len(data) < 12:
        raise RuntimeMetadataError("GLB header is truncated")
    magic, version, length = struct.unpack_from("<4sII", data, 0)
    if magic != _GLB_MAGIC:
        raise RuntimeMetadataError("file extension is .glb but the contents are not GLB")
    if version != _GLB_VERSION:
        raise UnsupportedFeature("glb_version", f"GLB version {version} is not supported; only version 2")
    if length != len(data):
        raise RuntimeMetadataError(f"GLB length prefix {length} does not match file size {len(data)}")
    offset = 12
    chunks: list[tuple[int, bytes]] = []
    while offset < len(data):
        if offset + 8 > len(data):
            raise RuntimeMetadataError("GLB chunk header is truncated")
        chunk_length, chunk_type = struct.unpack_from("<II", data, offset)
        offset += 8
        end = offset + chunk_length
        if chunk_length % 4 != 0 or end > len(data):
            raise RuntimeMetadataError("GLB chunk length is out of range or not 4-byte aligned")
        chunks.append((chunk_type, data[offset:end]))
        offset = end
    if not chunks or chunks[0][0] != _GLB_JSON:
        raise UnsupportedFeature("glb_json_chunk", "GLB JSON chunk is missing or is not first")
    try:
        document = json.loads(chunks[0][1].decode("utf-8"))
    except UnicodeError as exc:
        raise RuntimeMetadataError("GLB JSON chunk is not UTF-8") from exc
    except json.JSONDecodeError as exc:
        raise RuntimeMetadataError(f"GLB JSON chunk is not valid JSON: {exc}") from exc
    if not isinstance(document, dict):
        raise RuntimeMetadataError("GLB JSON root must be an object")
    return document, chunks[1:]


def _pack_glb(document: dict[str, Any], rest: list[tuple[int, bytes]]) -> bytes:
    payload = _dump_gltf(document)
    payload += b" " * ((4 - (len(payload) % 4)) % 4)
    parts = [struct.pack("<II", len(payload), _GLB_JSON) + payload]
    for chunk_type, chunk in rest:
        parts.append(struct.pack("<II", len(chunk), chunk_type) + chunk)
    body = b"".join(parts)
    return struct.pack("<4sII", _GLB_MAGIC, _GLB_VERSION, 12 + len(body)) + body


def _require_gltf2(document: dict[str, Any]) -> None:
    asset = document.get("asset")
    version = asset.get("version") if isinstance(asset, dict) else None
    if not isinstance(version, str) or not version.startswith("2."):
        raise UnsupportedFeature(
            "gltf_version",
            f"glTF asset.version {version!r} is not supported; only 2.x",
        )


def _apply_gltf(document: dict[str, Any], metadata: dict[str, Any]) -> None:
    _require_gltf2(document)
    scenes = document.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise UnsupportedFeature("gltf_scene", "glTF has no scenes array to attach scene metadata")
    index = document.get("scene", 0)
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(scenes):
        raise RuntimeMetadataError(f"glTF scene index {index!r} is out of range")
    scene = scenes[index]
    if not isinstance(scene, dict):
        raise RuntimeMetadataError("glTF default scene is not an object")
    _set_gltf_extras(scene, metadata["scene"], "default scene")
    nodes = document.get("nodes", [])
    if not isinstance(nodes, list):
        raise RuntimeMetadataError("glTF nodes is not an array")
    by_name: dict[str, list[dict[str, Any]]] = {}
    for node in nodes:
        if not isinstance(node, dict):
            raise RuntimeMetadataError("glTF nodes array contains a non-object")
        name = node.get("name")
        if isinstance(name, str):
            by_name.setdefault(name, []).append(node)
    for entry in metadata["nodes"]:
        matches = by_name.get(entry["name"], [])
        if not matches:
            raise RuntimeMetadataError(f"glTF has no node named {entry['name']!r}")
        if len(matches) > 1:
            raise RuntimeMetadataError(
                f"glTF node name {entry['name']!r} is ambiguous ({len(matches)} nodes)"
            )
        _set_gltf_extras(matches[0], entry, f"node {entry['name']!r}")


def _set_gltf_extras(obj: dict[str, Any], record: dict[str, Any], label: str) -> None:
    extras = obj.get("extras")
    if extras is None:
        extras = {}
        obj["extras"] = extras
    elif not isinstance(extras, dict):
        raise UnsupportedFeature("gltf_extras", f"{label} extras is not a JSON object; refusing to overwrite it")
    extras[GLTF_EXTRAS_KEY] = _runtime_block(record)


def _read_gltf_embedded(path: str, *, binary: bool) -> dict[str, Any] | None:
    if binary:
        with open(path, "rb") as handle:
            document, _rest = _parse_glb(handle.read())
    else:
        document = _parse_gltf_json(path)
    _require_gltf2(document)
    scenes = document.get("scenes")
    if not isinstance(scenes, list) or not scenes:
        raise UnsupportedFeature("gltf_scene", "glTF has no scenes array")
    index = document.get("scene", 0)
    if isinstance(index, bool) or not isinstance(index, int) or not 0 <= index < len(scenes):
        raise RuntimeMetadataError(f"glTF scene index {index!r} is out of range")
    scene = scenes[index]
    if not isinstance(scene, dict):
        raise RuntimeMetadataError("glTF default scene is not an object")
    scene_block = _extras_block(scene)
    nodes_in = document.get("nodes", [])
    if not isinstance(nodes_in, list):
        raise RuntimeMetadataError("glTF nodes is not an array")
    nodes: list[dict[str, Any]] = []
    for node in nodes_in:
        if not isinstance(node, dict):
            raise RuntimeMetadataError("glTF nodes array contains a non-object")
        block = _extras_block(node)
        if block is None:
            continue
        name = node.get("name")
        if not isinstance(name, str) or name == "":
            raise RuntimeMetadataError("embedded glTF node metadata is on a node without a name")
        record = _parse_runtime_block(block, f"node {name!r}")
        nodes.append({"name": name, "id": record["id"], "components": record["components"]})
    if scene_block is None and not nodes:
        return None
    if scene_block is None:
        raise RuntimeMetadataError("embedded scene metadata is missing")
    scene_record = _parse_runtime_block(scene_block, "default scene")
    metadata = {
        "scene": {"id": scene_record["id"], "components": scene_record["components"]},
        "nodes": nodes,
    }
    _validate_metadata(metadata, label="embedded")
    return metadata


def _extras_block(obj: dict[str, Any]) -> Any:
    extras = obj.get("extras")
    if extras is None:
        return None
    if not isinstance(extras, dict):
        raise UnsupportedFeature("gltf_extras", "extras is not a JSON object")
    return extras.get(GLTF_EXTRAS_KEY)


def _parse_runtime_block(block: Any, label: str) -> dict[str, Any]:
    if not isinstance(block, dict):
        raise RuntimeMetadataError(f"{label} runtime metadata is not an object")
    version = block.get("version")
    if version != SIDECAR_VERSION:
        raise UnsupportedFeature("runtime_version", f"{label} embedded version {version!r} is not supported")
    if not isinstance(block.get("id"), str) or not isinstance(block.get("components"), dict):
        raise RuntimeMetadataError(f"{label} runtime metadata is missing id or components")
    return {"id": block["id"], "components": block["components"]}


def _pxr() -> tuple[Any, Any, Any]:
    try:
        from pxr import Sdf, Usd, Vt
    except ImportError as exc:
        raise UnsupportedFeature(
            "usd_python",
            "pxr is unavailable; USD annotation requires Blinder's OpenUSD Python bindings",
        ) from exc
    return Sdf, Usd, Vt


def _write_usd(path: str, metadata: dict[str, Any]) -> list[dict[str, str]]:
    _Sdf, Usd, _Vt = _pxr()
    try:
        stage = Usd.Stage.Open(path)
    except Exception as exc:
        raise RuntimeMetadataError(f"USD stage did not open: {path}") from exc
    if stage is None:
        raise RuntimeMetadataError(f"USD stage did not open: {path}")
    prims = _prims_by_name(stage)
    resolved = []
    missing = []
    for entry in metadata["nodes"]:
        matches = prims.get(entry["name"], [])
        if not matches:
            missing.append(entry["name"])
        else:
            resolved.append((entry, matches))
    if missing:
        try:
            stage.Load()
        except Exception as exc:
            raise RuntimeMetadataError(f"USD payloads could not be loaded: {exc}") from exc
        prims = _prims_by_name(stage)
        resolved = []
        for entry in metadata["nodes"]:
            matches = prims.get(entry["name"], [])
            if not matches:
                raise RuntimeMetadataError(
                    f"USD stage has no active prim named {entry['name']!r} after loading payloads. "
                    "Inactive prims and instance prototypes are not annotated."
                )
            resolved.append((entry, matches))
    chosen = []
    for entry, matches in resolved:
        if len(matches) != 1:
            paths = ", ".join(str(prim.GetPath()) for prim in matches)
            raise RuntimeMetadataError(f"USD prim name {entry['name']!r} is ambiguous: {paths}")
        chosen.append((entry, matches[0]))

    unsupported: list[dict[str, str]] = []
    scene_typed = _to_usd_typed(metadata["scene"]["components"], "scene.components", unsupported)
    node_typed = []
    for entry, prim in chosen:
        node_typed.append(
            (entry, prim, _to_usd_typed(entry["components"], f"nodes.{entry['name']}.components", unsupported))
        )

    default = stage.GetDefaultPrim()
    reset = []
    seen: set[str] = set()
    ordered = [prim for _entry, prim in chosen]
    if default and default.IsValid() and str(default.GetPath()) not in {str(prim.GetPath()) for _e, prim in chosen}:
        ordered.append(default)
    elif not default or not default.IsValid():
        unsupported.append({
            "feature": "usd_default_prim",
            "path": "",
            "reason": "stage has no default prim; scene metadata is stored in customLayerData only",
        })
    for prim in ordered:
        identity = str(prim.GetPath())
        if identity in seen:
            continue
        seen.add(identity)
        reset.append(prim)
    for prim in reset:
        _strip_usd_runtime(prim)

    for entry, prim, typed in node_typed:
        _write_usd_record(
            prim,
            entry["id"],
            entry["components"],
            typed if typed is not _OMIT else {},
            attribute_prefix=f"{USD_PREFIX}:component",
            custom_data_key=f"{USD_PREFIX}:typed",
            component_path=f"nodes.{entry['name']}.components",
            unsupported=unsupported,
        )
    if default and default.IsValid():
        _write_scene_prim(
            default,
            metadata["scene"],
            scene_typed if scene_typed is not _OMIT else {},
            unsupported,
        )
    _write_scene_layer(stage, metadata["scene"], scene_typed if scene_typed is not _OMIT else {})
    _export_layer(stage, path)
    return unsupported


def _prims_by_name(stage: Any) -> dict[str, list[Any]]:
    found: dict[str, list[Any]] = {}
    for prim in stage.Traverse():
        found.setdefault(prim.GetName(), []).append(prim)
    return found


def _strip_usd_runtime(prim: Any) -> None:
    for prop in list(prim.GetProperties()):
        if prop.GetName().startswith(f"{USD_PREFIX}:"):
            prim.RemoveProperty(prop.GetName())
    for key in (
        f"{USD_PREFIX}:id",
        f"{USD_PREFIX}:components",
        f"{USD_PREFIX}:typed",
        f"{USD_PREFIX}:scene",
    ):
        if prim.GetCustomDataByKey(key) is not None:
            prim.ClearCustomDataByKey(key)


def _write_usd_record(
    prim: Any,
    stable_id: str,
    components: dict[str, Any],
    typed: Any,
    *,
    attribute_prefix: str,
    custom_data_key: str,
    component_path: str,
    unsupported: list[dict[str, str]],
) -> None:
    Sdf, _Usd, Vt = _pxr()
    encoded = _dump(components)
    _set_uniform(prim, f"{USD_PREFIX}:id", Sdf.ValueTypeNames.String, stable_id, Sdf)
    _set_uniform(prim, f"{USD_PREFIX}:components", Sdf.ValueTypeNames.String, encoded, Sdf)
    prim.SetCustomDataByKey(f"{USD_PREFIX}:id", stable_id)
    prim.SetCustomDataByKey(f"{USD_PREFIX}:components", encoded)
    prim.SetCustomDataByKey(custom_data_key, typed)
    _write_component_attributes(prim, components, attribute_prefix, component_path, unsupported, Sdf, Vt)


def _write_scene_prim(
    prim: Any,
    scene: dict[str, Any],
    typed: Any,
    unsupported: list[dict[str, str]],
) -> None:
    Sdf, _Usd, Vt = _pxr()
    encoded = _dump(scene["components"])
    _set_uniform(prim, f"{USD_PREFIX}:scene:id", Sdf.ValueTypeNames.String, scene["id"], Sdf)
    _set_uniform(prim, f"{USD_PREFIX}:scene:components", Sdf.ValueTypeNames.String, encoded, Sdf)
    prim.SetCustomDataByKey(f"{USD_PREFIX}:scene", {"id": scene["id"], "components": encoded, "typed": typed})
    _write_component_attributes(
        prim,
        scene["components"],
        f"{USD_PREFIX}:scene:component",
        "scene.components",
        unsupported,
        Sdf,
        Vt,
    )


def _write_scene_layer(stage: Any, scene: dict[str, Any], typed: Any) -> None:
    layer = stage.GetRootLayer()
    data = dict(layer.customLayerData)
    for key in list(data):
        if str(key).startswith(f"{USD_PREFIX}:"):
            del data[key]
    data[f"{USD_PREFIX}:version"] = SIDECAR_VERSION
    data[f"{USD_PREFIX}:scene:id"] = scene["id"]
    data[f"{USD_PREFIX}:scene:components"] = _dump(scene["components"])
    data[f"{USD_PREFIX}:scene:typed"] = typed
    layer.customLayerData = data


def _set_uniform(prim: Any, name: str, type_name: Any, value: Any, Sdf: Any) -> None:
    attribute = prim.CreateAttribute(name, type_name, custom=True, variability=Sdf.VariabilityUniform)
    attribute.Set(value)


def _write_component_attributes(
    prim: Any,
    components: dict[str, Any],
    prefix: str,
    path: str,
    unsupported: list[dict[str, str]],
    Sdf: Any,
    Vt: Any,
) -> None:
    for key, value in components.items():
        if isinstance(value, dict):
            for field, field_value in value.items():
                if _FIELD_RE.fullmatch(field) is None:
                    unsupported.append({
                        "feature": "usd_attribute_name",
                        "path": f"{path}.{key}.{field}",
                        "reason": (
                            "field name is not a USD attribute identifier; "
                            "value remains in typed custom data and the components JSON string"
                        ),
                    })
                    continue
                spec = _sdf_value(field_value, Sdf, Vt)
                if spec is None:
                    continue
                type_name, usd_value = spec
                _set_uniform(prim, f"{prefix}:{key}:{field}", type_name, usd_value, Sdf)
            continue
        spec = _sdf_value(value, Sdf, Vt)
        if spec is None:
            continue
        type_name, usd_value = spec
        _set_uniform(prim, f"{prefix}:{key}", type_name, usd_value, Sdf)


def _sdf_value(value: Any, Sdf: Any, Vt: Any) -> tuple[Any, Any] | None:
    if isinstance(value, bool):
        return Sdf.ValueTypeNames.Bool, value
    if isinstance(value, int):
        if _INT32_MIN <= value <= _INT32_MAX:
            return Sdf.ValueTypeNames.Int, value
        if _INT64_MIN <= value <= _INT64_MAX:
            return Sdf.ValueTypeNames.Int64, value
        return None
    if isinstance(value, float):
        return Sdf.ValueTypeNames.Double, value
    if isinstance(value, str):
        return Sdf.ValueTypeNames.String, value
    if isinstance(value, list):
        kind = _array_kind(value)
        if kind is None:
            return None
        if kind == "bool":
            return Sdf.ValueTypeNames.BoolArray, Vt.BoolArray(value)
        if kind == "int":
            if any(item < _INT32_MIN or item > _INT32_MAX for item in value):
                return Sdf.ValueTypeNames.Int64Array, Vt.Int64Array(value)
            return Sdf.ValueTypeNames.IntArray, Vt.IntArray(value)
        if kind == "float":
            return Sdf.ValueTypeNames.DoubleArray, Vt.DoubleArray([float(item) for item in value])
        return Sdf.ValueTypeNames.StringArray, Vt.StringArray(value)
    return None


def _array_kind(values: list[Any]) -> str | None:
    if not values:
        return None
    kinds = set()
    for item in values:
        if isinstance(item, bool):
            kinds.add("bool")
        elif isinstance(item, int):
            kinds.add("int")
        elif isinstance(item, float):
            kinds.add("float")
        elif isinstance(item, str):
            kinds.add("str")
        else:
            return None
    if kinds == {"int", "float"}:
        return "float"
    if len(kinds) == 1:
        return next(iter(kinds))
    return None


def _to_usd_typed(value: Any, path: str, unsupported: list[dict[str, str]]) -> Any:
    if value is None:
        unsupported.append({
            "feature": "usd_null",
            "path": path,
            "reason": "JSON null has no USD value type; preserved in the components JSON string",
        })
        return _OMIT
    if isinstance(value, bool) or isinstance(value, str):
        return value
    if isinstance(value, int):
        if value < _INT64_MIN or value > _INT64_MAX:
            unsupported.append({
                "feature": "usd_int64",
                "path": path,
                "reason": "integer does not fit in int64; preserved in the components JSON string",
            })
            return _OMIT
        return value
    if isinstance(value, float):
        return value
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            converted = _to_usd_typed(item, f"{path}.{key}", unsupported)
            if converted is _OMIT:
                continue
            out[key] = converted
        return out
    if isinstance(value, list):
        kind = _array_kind(value)
        if kind is None:
            feature = "usd_empty_array" if not value else "usd_mixed_array"
            reason = (
                "empty arrays have no USD element type; preserved in the components JSON string"
                if not value
                else "array is not a uniform bool, int, float, or string array; preserved in the components JSON string"
            )
            if any(isinstance(item, (dict, list)) or item is None for item in value):
                feature = "usd_mixed_array"
                reason = "nested or null array elements have no single USD array type; preserved in the components JSON string"
            unsupported.append({"feature": feature, "path": path, "reason": reason})
            return _OMIT
        _Sdf, _Usd, Vt = _pxr()
        if kind == "bool":
            return Vt.BoolArray(value)
        if kind == "int":
            if any(item < _INT64_MIN or item > _INT64_MAX for item in value):
                unsupported.append({
                    "feature": "usd_int64",
                    "path": path,
                    "reason": "integer does not fit in int64; preserved in the components JSON string",
                })
                return _OMIT
            if any(item < _INT32_MIN or item > _INT32_MAX for item in value):
                return Vt.Int64Array(value)
            return Vt.IntArray(value)
        if kind == "float":
            return Vt.DoubleArray([float(item) for item in value])
        return Vt.StringArray(value)
    unsupported.append({
        "feature": "usd_type",
        "path": path,
        "reason": f"type {type(value).__name__} has no USD value; preserved in the components JSON string",
    })
    return _OMIT


def _export_layer(stage: Any, path: str) -> None:
    root, ext = os.path.splitext(path)
    tmp = f"{root}.runtime-write{ext}"
    try:
        if os.path.exists(tmp):
            os.remove(tmp)
        stage.GetRootLayer().Export(tmp)
        os.replace(tmp, path)
    except Exception as exc:
        raise RuntimeMetadataError(f"USD layer could not be written: {path}") from exc
    finally:
        if os.path.exists(tmp):
            os.remove(tmp)


def _read_embedded(path: str, kind: str) -> dict[str, Any] | None:
    if kind in ("gltf", "glb"):
        return _read_gltf_embedded(path, binary=kind == "glb")
    if kind in ("usd", "usda", "usdc", "usdz"):
        return _read_usd_embedded(path)
    raise UnsupportedFeature("format", f"kind {kind!r} cannot be read")


def _read_usd_embedded(path: str) -> dict[str, Any] | None:
    _Sdf, Usd, _Vt = _pxr()
    try:
        stage = Usd.Stage.Open(path)
    except Exception as exc:
        raise RuntimeMetadataError(f"USD stage did not open: {path}") from exc
    if stage is None:
        raise RuntimeMetadataError(f"USD stage did not open: {path}")
    layer = stage.GetRootLayer()
    layer.Reload(True)
    data = dict(layer.customLayerData)
    version = data.get(f"{USD_PREFIX}:version")
    scene_id = data.get(f"{USD_PREFIX}:scene:id")
    encoded = data.get(f"{USD_PREFIX}:scene:components")
    nodes: list[dict[str, Any]] = []
    seen: set[str] = set()
    for prim in stage.Traverse():
        attribute = prim.GetAttribute(f"{USD_PREFIX}:id")
        if not attribute or not attribute.IsValid():
            continue
        stable_id = attribute.Get()
        if stable_id is None:
            continue
        name = prim.GetName()
        if name in seen:
            raise RuntimeMetadataError(f"embedded USD prim name {name!r} is ambiguous")
        seen.add(name)
        component_attr = prim.GetAttribute(f"{USD_PREFIX}:components")
        component_text = component_attr.Get() if component_attr and component_attr.IsValid() else None
        if not isinstance(component_text, str):
            raise RuntimeMetadataError(f"prim {name!r} is missing blinder:runtime:components")
        try:
            components = json.loads(component_text)
        except json.JSONDecodeError as exc:
            raise RuntimeMetadataError(f"prim {name!r} components JSON is invalid: {exc}") from exc
        if not isinstance(stable_id, str):
            raise RuntimeMetadataError(f"prim {name!r} runtime id is not a string")
        nodes.append({"name": name, "id": stable_id, "components": components})
    if version is None and scene_id is None and not nodes:
        return None
    if version != SIDECAR_VERSION:
        raise UnsupportedFeature("runtime_version", f"USD embedded version {version!r} is not supported")
    if not isinstance(scene_id, str) or not isinstance(encoded, str):
        raise RuntimeMetadataError("embedded USD scene id or components are missing")
    try:
        scene_components = json.loads(encoded)
    except json.JSONDecodeError as exc:
        raise RuntimeMetadataError(f"USD scene components JSON is invalid: {exc}") from exc
    metadata = {"scene": {"id": scene_id, "components": scene_components}, "nodes": nodes}
    _validate_metadata(metadata, label="embedded")
    return metadata
