# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Re-open a published delivery directory without modifying it.

``manifest_sha256`` is the SHA-256 of the raw ``delivery.json`` bytes. Publish
returns that digest and does not write it into the file. A mismatched
``expected_manifest_sha256`` returns before any asset is opened. Inventory or
hash failures skip USD and glTF readers. Use trusted, bounded deliveries:
this does not sign packages or isolate OpenUSD dependency resolution.
"""

from __future__ import annotations

import hashlib
import json
import stat
from pathlib import Path
from urllib.parse import unquote, urlsplit


_FEATURES = ("animation", "cameras", "lights", "morphs")
_HASH = r"0123456789abcdef"


def blinder_verify_delivery(output_dir, expected_manifest_sha256=None, budgets=None, profile=None, limits=None):
    """Return ``{ok, errors, manifest_sha256, ...}`` for one published directory."""
    if not isinstance(output_dir, str) or output_dir.strip() == "":
        raise TypeError("output_dir must be a non-empty string")
    if expected_manifest_sha256 is not None and not isinstance(expected_manifest_sha256, str):
        raise TypeError("expected_manifest_sha256 must be a string or omitted")
    if budgets is not None and not isinstance(budgets, dict):
        raise TypeError("budgets must be an object or omitted")
    from .delivery_profiles import PROFILE_REALITYKIT, resolve_profile

    canonical = resolve_profile(profile)
    if canonical is None and limits is not None:
        raise ValueError("limits require a RealityKit delivery profile")

    result = _blank()
    if canonical is not None and not (Path(output_dir) / "delivery.json").is_file():
        if canonical == PROFILE_REALITYKIT:
            return _verify_realitykit_package(output_dir, canonical, limits, result)
        return _verify_profile_package(output_dir, canonical, limits, result)
    root = Path(output_dir)
    if root.is_symlink():
        result["errors"].append("delivery directory is a symlink")
        return _finish(result, budgets)
    if not root.is_dir():
        result["errors"].append("delivery directory is missing" if not root.exists() else "delivery directory is not a directory")
        return _finish(result, budgets)

    manifest_path = root / "delivery.json"
    if manifest_path.is_symlink():
        result["errors"].append("delivery.json is a symlink")
        return _finish(result, budgets)
    if not manifest_path.is_file():
        result["errors"].append("delivery.json is missing")
        return _finish(result, budgets)

    try:
        raw = manifest_path.read_bytes()
    except OSError:
        result["errors"].append("delivery.json could not be read")
        return _finish(result, budgets)
    digest = hashlib.sha256(raw).hexdigest()
    result["manifest_sha256"] = digest
    if expected_manifest_sha256 is not None and expected_manifest_sha256 != digest:
        result["errors"].append("manifest sha256 does not match")
        return _finish(result, budgets)

    try:
        manifest = json.loads(raw.decode("utf-8"))
    except (UnicodeError, json.JSONDecodeError):
        result["errors"].append("delivery.json is not JSON")
        return _finish(result, budgets)
    if not isinstance(manifest, dict):
        result["errors"].append("delivery.json is not an object")
        return _finish(result, budgets)

    artifact = _remember_identity(manifest, result)
    listed = _listed(manifest, result["errors"])
    _hash_tree(root, listed, result)
    if result["errors"]:
        return _finish(result, budgets)
    _content(root, manifest, artifact, listed, budgets, result)
    if canonical is not None and not result["errors"]:
        if canonical == PROFILE_REALITYKIT:
            _apply_realitykit(root, artifact, canonical, limits, result)
        else:
            _apply_delivery_profile(root, canonical, limits, result)
    return _finish(result, budgets)


def _blank():
    return {
        "ok": False, "errors": [], "manifest_sha256": None, "profile": None, "file": None,
        "files": {"checked": 0, "missing": [], "extra": [], "mismatched": []},
        "features": None, "clips": None, "runtime": None, "budgets": None, "external_resources": [],
    }


def _verify_realitykit_package(output_dir, profile, limits, result):
    """Verify a package_usdz directory that has no delivery.json."""
    from .realitykit_profile import find_usdz, validate_realitykit_usdz

    root = Path(output_dir)
    result["profile"] = profile
    if root.is_symlink() or not root.is_dir():
        result["errors"].append("delivery directory is missing" if not root.exists() else "delivery directory is not a directory")
        return _finish(result, None)
    try:
        package = find_usdz(root)
    except ValueError as exc:
        result["errors"].append(str(exc))
        return _finish(result, None)
    result["file"] = package.name
    report = validate_realitykit_usdz(str(package), limits)
    result["realitykit"] = report
    if not report["ok"]:
        result["errors"].extend(
            f"{item['id']}: {item['message']}. {item['hint']}" for item in report["errors"]
        )
    return _finish(result, None)


def _verify_profile_package(output_dir, profile, limits, result):
    """Verify a directory of delivered assets that has no delivery.json."""
    from .delivery_profiles import validate_profile_directory

    root = Path(output_dir)
    result["profile"] = profile
    if root.is_symlink() or not root.is_dir():
        result["errors"].append("delivery directory is missing" if not root.exists() else "delivery directory is not a directory")
        return _finish(result, None)
    report = validate_profile_directory(root, profile, limits)
    result[profile] = report
    result["file"] = report["files"][0] if report.get("files") else None
    if not report["ok"]:
        result["errors"].extend(
            f"{item['id']}: {item['message']}. {item['hint']}" for item in report["errors"]
        )
    return _finish(result, None)


def _apply_delivery_profile(root, profile, limits, result):
    from .delivery_profiles import validate_profile_directory

    result["profile"] = result["profile"] or profile
    report = validate_profile_directory(root, profile, limits)
    result[profile] = report
    result["delivery_profile"] = profile
    if not report["ok"]:
        result["errors"].extend(
            f"{item['id']}: {item['message']}. {item['hint']}" for item in report["errors"]
        )


def _apply_realitykit(root, artifact, profile, limits, result):
    from .realitykit_profile import validate_realitykit_usdz

    result["profile"] = result["profile"] or profile
    if not artifact or not str(artifact).lower().endswith(".usdz"):
        result["errors"].append("RealityKit verification requires a USDZ delivery")
        return
    path = root.joinpath(*Path(artifact).parts)
    report = validate_realitykit_usdz(str(path), limits)
    result["realitykit"] = report
    result["realitykit_profile"] = profile
    if not report["ok"]:
        result["errors"].extend(
            f"{item['id']}: {item['message']}. {item['hint']}" for item in report["errors"]
        )


def _finish(result, budgets):
    files = result["files"]
    for key in ("missing", "extra", "mismatched"):
        files[key] = sorted(set(files[key]))
    result["external_resources"] = sorted(set(result["external_resources"]))
    if budgets is not None and result["budgets"] is None:
        result["budgets"] = {"ok": False, "requested": dict(budgets), "violations": ["not rechecked"]}
    result["ok"] = not result["errors"]
    return result


def _unsafe(rel) -> bool:
    if not isinstance(rel, str) or rel == "" or "\x00" in rel or "\\" in rel:
        return True
    if rel.startswith(("/", "\\")) or ":" in rel or any(mark in rel for mark in "?#"):
        return True
    return any(part in ("", ".", "..") for part in rel.split("/"))


def _remember_identity(manifest, result):
    profile = manifest.get("profile")
    filename = manifest.get("file")
    artifact = None if _unsafe(filename) or "/" in filename else filename
    if isinstance(profile, str) and profile:
        result["profile"] = profile
    else:
        result["errors"].append("delivery profile is missing")
    if artifact is None:
        result["errors"].append("delivery filename is missing or unsafe")
        return None
    result["file"] = artifact
    from .export import EXPORT_PROFILES

    extension = EXPORT_PROFILES.get(profile, {}).get("extension", "").lower() if isinstance(profile, str) else ""
    if not extension or Path(artifact).suffix.lower() != extension:
        result["errors"].append("profile does not match filename")
    return artifact


def _listed(manifest, errors):
    raw = manifest.get("sha256")
    if not isinstance(raw, dict) or not raw:
        errors.append("manifest file list is missing")
        return {}
    listed = {}
    for key, digest in raw.items():
        if _unsafe(key):
            errors.append("manifest path is unsafe")
            continue
        rel = Path(key).as_posix()
        if rel in listed:
            errors.append(f"duplicate manifest path: {rel}")
            continue
        if not isinstance(digest, str) or len(digest) != 64 or any(ch not in _HASH for ch in digest):
            errors.append(f"manifest hash for {rel} is unusable")
            listed[rel] = None
        else:
            listed[rel] = digest
    return listed


def _classify(root: Path, rel: str) -> str:
    path = root
    parts = Path(rel).parts
    for index, part in enumerate(parts):
        path = path / part
        try:
            path.relative_to(root)
        except ValueError:
            return "unsafe"
        if path.is_symlink():
            return "symlink"
        try:
            mode = path.lstat().st_mode
        except FileNotFoundError:
            return "missing"
        except OSError:
            return "blocked"
        last = index == len(parts) - 1
        if not last and not stat.S_ISDIR(mode):
            return "blocked"
        if last and not stat.S_ISREG(mode):
            return "blocked"
    return "file"


def _hash_tree(root: Path, listed, result):
    from .export import _sha256_file

    errors = result["errors"]
    files, blocked = set(), set()
    for path in root.rglob("*"):
        rel = path.relative_to(root).as_posix()
        if path.is_symlink():
            blocked.add(rel)
        elif path.is_dir():
            continue
        elif path.is_file():
            files.add(rel)
        else:
            blocked.add(rel)
    allowed = set(listed) | {"delivery.json"}
    for rel in sorted(files | blocked):
        if rel not in allowed:
            result["files"]["extra"].append(rel)
            errors.append(f"extra file: {rel}")
    checked = 0
    for rel, expected in sorted(listed.items()):
        kind = _classify(root, rel)
        if kind != "file":
            result["files"]["missing"].append(rel)
            errors.append("symlink not followed: " + rel if kind == "symlink" else f"missing file: {rel}")
            continue
        if expected is None:
            continue
        try:
            actual = _sha256_file(str(root / rel))
        except OSError:
            errors.append(f"could not read file: {rel}")
            continue
        checked += 1
        if actual != expected:
            result["files"]["mismatched"].append(rel)
            errors.append(f"sha256 mismatch for {rel}: expected {expected}, got {actual}")
    artifact = result["file"]
    if artifact and artifact not in listed:
        errors.append("artifact is not listed in the manifest")
    result["files"]["checked"] = checked


def _content(root, manifest, artifact, listed, budgets, result):
    if not artifact:
        return
    path = root.joinpath(*Path(artifact).parts)
    suffix = path.suffix.lower()
    _features(path, manifest, result)
    document = _gltf(path, manifest, listed, result) if suffix in {".gltf", ".glb"} else None
    if suffix not in {".gltf", ".glb"}:
        recorded = _clip_names(manifest, result["errors"])
        result["clips"] = {"recorded": recorded, "actual": None}
        if recorded is not None:
            result["errors"].append("named clips require a glTF delivery")
    if result["errors"]:
        return
    _runtime(path, manifest, listed, document, result)
    if budgets is not None:
        _budgets(path, suffix, manifest, budgets, result)


def _features(path, manifest, result):
    recorded_raw = manifest.get("features_written")
    recorded = {}
    if not isinstance(recorded_raw, dict):
        result["errors"].append("recorded features are missing")
    else:
        for key in _FEATURES:
            value = recorded_raw.get(key)
            if isinstance(value, bool) or not isinstance(value, int):
                result["errors"].append(f"recorded {key} is missing")
            else:
                recorded[key] = value
    try:
        from .delivery import inspect_delivery

        actual_raw = inspect_delivery(str(path))
    except Exception:
        result["errors"].append("could not recount features")
        return
    actual = {}
    for key in _FEATURES:
        value = actual_raw.get(key) if isinstance(actual_raw, dict) else None
        if isinstance(value, bool) or not isinstance(value, int):
            result["errors"].append(f"recounted {key} is missing")
        else:
            actual[key] = value
    if len(recorded) == len(_FEATURES) and len(actual) == len(_FEATURES):
        result["features"] = {"recorded": recorded, "actual": actual}
        for key in _FEATURES:
            if recorded[key] != actual[key]:
                result["errors"].append(f"feature {key} does not match")


def _clip_names(manifest, errors):
    if "clips" not in manifest or manifest["clips"] is None:
        return None
    clips = manifest["clips"]
    if not isinstance(clips, list):
        errors.append("recorded clips are unusable")
        return None
    names = []
    for clip in clips:
        if not isinstance(clip, dict) or not isinstance(clip.get("name"), str):
            errors.append("recorded clips are unusable")
            return None
        names.append(clip["name"])
    return names


def _gltf(path, manifest, listed, result):
    try:
        from .export import _read_gltf_document

        document = _read_gltf_document(str(path))
    except Exception:
        result["errors"].append("could not read glTF")
        result["clips"] = {"recorded": _clip_names(manifest, result["errors"]), "actual": None}
        return None
    if not isinstance(document, dict):
        result["errors"].append("could not read glTF")
        return None
    recorded = _clip_names(manifest, result["errors"])
    actual = []
    animations = document.get("animations", [])
    if not isinstance(animations, list):
        result["errors"].append("glTF animations are unusable")
        actual = None
    else:
        for clip in animations:
            name = clip.get("name") if isinstance(clip, dict) else None
            actual.append(name if isinstance(name, str) else None)
    result["clips"] = {"recorded": recorded, "actual": actual}
    if recorded is not None and actual != recorded:
        result["errors"].append("clip names do not match")
    for rel in _resource_paths(document, result["errors"]):
        result["external_resources"].append(rel)
        if rel not in listed:
            result["errors"].append(f"glTF resource {rel} is not in the manifest")
    return document


def _resource_paths(document, errors):
    found = []
    for key in ("buffers", "images"):
        items = document.get(key, [])
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            uri = item.get("uri")
            if not isinstance(uri, str) or uri.startswith("data:"):
                continue
            try:
                parts = urlsplit(uri)
            except ValueError:
                errors.append("malformed glTF URI")
                continue
            if parts.scheme or parts.netloc or parts.query or parts.fragment or "\\" in uri or "\x00" in uri:
                errors.append("glTF URI is not a package file")
                continue
            rel = unquote(parts.path)
            if _unsafe(rel):
                errors.append("glTF URI escapes the package")
                continue
            found.append(Path(rel).as_posix())
    return found


def _runtime(path, manifest, listed, document, result):
    scene_id = manifest.get("runtime_scene_id")
    block = manifest.get("runtime")
    if scene_id in (None, "") and block in (None, {}):
        return
    if not isinstance(scene_id, str) or not isinstance(block, dict):
        result["errors"].append("runtime metadata is incomplete")
        return
    side_rel = path.name + ".runtime.json"
    result["runtime"] = {"scene_id": scene_id, "sidecar": side_rel, "ok": False}
    if block.get("sidecar") != side_rel or side_rel not in listed:
        result["errors"].append("runtime sidecar is unlisted or does not match the artifact")
        return
    try:
        from .delivery import _runtime_bindings
        from .runtime_metadata import verify

        verification = verify(path)
        if not verification["ok"]:
            result["errors"].append(f"runtime verification failed: {verification['status']}")
            return
        metadata = verification["metadata"]
        found = _runtime_bindings(path, document)
    except Exception:
        result["errors"].append("could not read runtime metadata")
        return
    if set(found) != {node["id"] for node in metadata["nodes"]} or found != block.get("bindings"):
        result["errors"].append("runtime bindings do not match the sidecar")
    if metadata["scene"]["id"] != scene_id:
        result["errors"].append("runtime scene id does not match")
    result["runtime"]["ok"] = not result["errors"]


def _budgets(path, suffix, manifest, budgets, result):
    from . import realtime

    violations = []
    recorded = manifest.get("budgets") if isinstance(manifest.get("budgets"), dict) else {}
    for key, limit in budgets.items():
        if key not in realtime.BUDGET_KEYS or type(limit) is not int or limit < 0:
            violations.append(f"invalid budget: {key}")
            continue
        previous = recorded.get(key)
        if isinstance(previous, int) and not isinstance(previous, bool) and limit > previous:
            violations.append(f"{key} recheck limit {limit} is looser than recorded {previous}")
    if suffix not in {".gltf", ".glb"}:
        violations.append("realtime budgets require a glTF delivery")
    elif not violations:
        try:
            costs = realtime.analyze(str(path), budgets=budgets, basis_target=manifest.get("basis_target"))
        except (OSError, ValueError, TypeError, RuntimeError):
            violations.append("realtime recheck failed")
        else:
            if not costs["ok"]:
                details = [item["detail"] for item in costs["budget_errors"] + costs["errors"] if item.get("detail")]
                violations.extend(details or ["realtime budget exceeded"])
    result["errors"].extend(violations)
    result["budgets"] = {"ok": not violations, "requested": dict(budgets), "violations": violations}
    if "basis_target" in manifest:
        result["budgets"]["basis_target"] = manifest["basis_target"]
