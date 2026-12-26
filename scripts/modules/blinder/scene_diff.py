# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Structured Scene IR deltas for agent-readable before/after comparison.

``diff_scene`` compares two Scene IR documents and returns added, removed, and
modified records for objects, materials, cameras, lights, constraints, exports,
solids, animation, rigs, booleans, node groups, runtime, lighting, lookdev,
metadata, frame rate, simulation, motion blur, and assembly. Sources may be
``.blinder.json`` paths, inline Scene IR dicts, or one saved document against
the live scene extracted with ``extract_scene_ir``.
The live scene is read and never written.
"""

from __future__ import annotations

import json
import math
import os
from typing import Any

_MATERIAL_OBJECT_KEYS = ("material", "materials", "material_slots", "face_materials")


def diff_scene(
    before_path: str | None = None,
    after_path: str | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compare two Scene IR sources and return structured, agent-readable deltas.

    Accepted source combinations:
      * ``before_path`` and ``after_path`` — two ``.blinder.json`` files
      * ``before_path`` only — saved document versus the live current scene
      * ``before`` and ``after`` — two inline Scene IR dicts
    """
    before_doc, after_doc, sources = _resolve_sources(
        before_path=before_path,
        after_path=after_path,
        before=before,
        after=after,
    )
    before_parts = _partition(before_doc)
    after_parts = _partition(after_doc)

    objects = _diff_named_records(before_parts["objects"], after_parts["objects"], _object_changes)
    cameras = _diff_named_records(before_parts["cameras"], after_parts["cameras"], _object_changes)
    lights = _diff_named_records(before_parts["lights"], after_parts["lights"], _object_changes)
    materials = _diff_named_records(before_parts["materials"], after_parts["materials"], _material_changes)
    constraints = _diff_named_records(
        before_parts["constraints"], after_parts["constraints"], _generic_changes
    )
    exports = _diff_named_records(before_parts["exports"], after_parts["exports"], _generic_changes)
    solids = _diff_named_records(before_parts["solids"], after_parts["solids"], _generic_changes)
    animation = _diff_named_records(before_parts["animation"], after_parts["animation"], _generic_changes)
    rigs = _diff_named_records(before_parts["rigs"], after_parts["rigs"], _generic_changes)
    booleans = _diff_named_records(before_parts["booleans"], after_parts["booleans"], _generic_changes)
    node_groups = _diff_named_records(before_parts["node_groups"], after_parts["node_groups"], _generic_changes)
    runtime = _diff_named_records(before_parts["runtime"], after_parts["runtime"], _generic_changes)
    lighting = _diff_named_records(before_parts["lighting"], after_parts["lighting"], _generic_changes)
    lookdev = _diff_named_records(before_parts["lookdev"], after_parts["lookdev"], _generic_changes)
    metadata = _diff_named_records(before_parts["metadata"], after_parts["metadata"], _generic_changes)
    frame_rate = _diff_named_records(before_parts["frame_rate"], after_parts["frame_rate"], _generic_changes)
    simulation = _diff_named_records(before_parts["simulation"], after_parts["simulation"], _generic_changes)
    motion_blur = _diff_named_records(before_parts["motion_blur"], after_parts["motion_blur"], _generic_changes)
    assembly = _diff_named_records(before_parts["assembly"], after_parts["assembly"], _generic_changes)

    sections = {
        "objects": objects,
        "materials": materials,
        "cameras": cameras,
        "lights": lights,
        "constraints": constraints,
        "exports": exports,
        "solids": solids,
        "animation": animation,
        "rigs": rigs,
        "booleans": booleans,
        "node_groups": node_groups,
        "runtime": runtime,
        "lighting": lighting,
        "lookdev": lookdev,
        "metadata": metadata,
        "frame_rate": frame_rate,
        "simulation": simulation,
        "motion_blur": motion_blur,
        "assembly": assembly,
    }
    counts_by_section: dict[str, dict[str, int]] = {}
    total_changes = 0
    for name, section in sections.items():
        counts = {
            "added": len(section["added"]),
            "removed": len(section["removed"]),
            "modified": len(section["modified"]),
        }
        counts["total"] = counts["added"] + counts["removed"] + counts["modified"]
        counts_by_section[name] = counts
        total_changes += counts["total"]

    result = {
        "ok": True,
        "sources": sources,
        **sections,
        "summary": {
            "identical": total_changes == 0,
            "total_changes": total_changes,
            "counts_by_section": counts_by_section,
        },
    }
    return _jsonable(result)


def _resolve_sources(
    *,
    before_path: str | None,
    after_path: str | None,
    before: dict[str, Any] | None,
    after: dict[str, Any] | None,
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    has_before_path = isinstance(before_path, str) and bool(before_path.strip())
    has_after_path = isinstance(after_path, str) and bool(after_path.strip())
    has_before = isinstance(before, dict)
    has_after = isinstance(after, dict)

    if has_before_path and has_after_path and not has_before and not has_after:
        before_doc = _load_scene_ir_file(before_path or "")
        after_doc = _load_scene_ir_file(after_path or "")
        return before_doc, after_doc, {
            "before": {"kind": "file", "path": os.path.abspath(before_path or "")},
            "after": {"kind": "file", "path": os.path.abspath(after_path or "")},
        }

    if has_before_path and not has_after_path and not has_before and not has_after:
        before_doc = _load_scene_ir_file(before_path or "")
        after_doc = _extract_live_scene_ir()
        return before_doc, after_doc, {
            "before": {"kind": "file", "path": os.path.abspath(before_path or "")},
            "after": {"kind": "live_scene"},
        }

    if has_before and has_after and not has_before_path and not has_after_path:
        return dict(before or {}), dict(after or {}), {
            "before": {"kind": "inline"},
            "after": {"kind": "inline"},
        }

    raise ValueError(
        "Provide two Scene IR sources: before_path and after_path, "
        "before_path alone (compared against the live scene), or before and after dicts."
    )


def _load_scene_ir_file(path: str) -> dict[str, Any]:
    abs_path = os.path.abspath(path)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"Scene IR file not found: {abs_path}")
    with open(abs_path, encoding="utf-8") as handle:
        loaded = json.load(handle)
    if not isinstance(loaded, dict):
        raise TypeError(f"Scene IR file must contain a JSON object: {abs_path}")
    return loaded


def _extract_live_scene_ir() -> dict[str, Any]:
    from .scene_ir import extract_scene_ir

    extracted = extract_scene_ir()
    if not isinstance(extracted, dict):
        raise TypeError("extract_scene_ir() must return a Scene IR dict")
    return extracted


def _partition(doc: dict[str, Any]) -> dict[str, dict[str, dict[str, Any]]]:
    objects: dict[str, dict[str, Any]] = {}
    cameras: dict[str, dict[str, Any]] = {}
    lights: dict[str, dict[str, Any]] = {}

    for record in _as_record_list(doc.get("objects")):
        name = _record_name(record)
        if not name:
            continue
        kind = str(record.get("kind") or record.get("type") or "").lower()
        if kind == "camera":
            cameras[name] = record
        elif kind == "light":
            lights[name] = record
        else:
            objects[name] = record

    for record in _as_record_list(doc.get("cameras")):
        name = _record_name(record)
        if not name:
            continue
        if name in cameras:
            merged = dict(cameras[name])
            merged.update(record)
            cameras[name] = merged
        else:
            cameras[name] = record
    for record in _as_record_list(doc.get("lights")):
        name = _record_name(record)
        if not name:
            continue
        if name in lights:
            merged = dict(lights[name])
            merged.update(record)
            lights[name] = merged
        else:
            lights[name] = record

    materials = _as_named_map(doc.get("materials"))
    constraints = _index_collection(doc.get("constraints"), prefix="constraint")
    exports = _index_collection(doc.get("exports"), prefix="export", name_keys=("filepath", "name", "id"))
    solids_src = doc.get("solids")
    if solids_src is None and isinstance(doc.get("assembly"), dict):
        assembly = doc["assembly"]
        solids_src = assembly.get("solids", assembly)
    solids = _index_solids(solids_src)
    animation = _index_collection(
        doc.get("animation"), prefix="animation", name_keys=("target", "name", "rig_name", "id")
    )
    rigs = _index_collection(doc.get("rigs"), prefix="rig", name_keys=("name", "rig_name", "id"))
    booleans = _index_collection(doc.get("booleans"), prefix="boolean", name_keys=("target", "name", "id"))
    node_groups = _as_named_map(doc.get("node_groups"))
    runtime = _index_runtime(doc.get("runtime"))
    lighting = _singleton_map(doc.get("lighting"), "lighting")
    lookdev = _singleton_map(doc.get("lookdev"), "lookdev")
    metadata = _singleton_map(doc.get("metadata"), "metadata")
    frame_rate = _singleton_map(doc.get("frame_rate"), "frame_rate")
    simulation = _singleton_map(doc.get("simulation"), "simulation")
    motion_blur = _singleton_map(doc.get("motion_blur"), "motion_blur")
    assembly = _index_assembly(doc.get("assembly"))

    return {
        "objects": objects,
        "cameras": cameras,
        "lights": lights,
        "materials": materials,
        "constraints": constraints,
        "exports": exports,
        "solids": solids,
        "animation": animation,
        "rigs": rigs,
        "booleans": booleans,
        "node_groups": node_groups,
        "runtime": runtime,
        "lighting": lighting,
        "lookdev": lookdev,
        "metadata": metadata,
        "frame_rate": frame_rate,
        "simulation": simulation,
        "motion_blur": motion_blur,
        "assembly": assembly,
    }


def _as_record_list(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, dict)]


def _singleton_map(value: Any, name: str) -> dict[str, dict[str, Any]]:
    if value is None:
        return {}
    if isinstance(value, dict):
        record = dict(value)
        record.setdefault("name", name)
        return {name: record}
    return {name: {"name": name, "value": value}}


def _index_runtime(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict):
        return {}
    indexed: dict[str, dict[str, Any]] = {}
    scene = value.get("scene")
    if isinstance(scene, dict):
        record = dict(scene)
        record.setdefault("name", "scene")
        indexed["scene"] = record
    for name, record in _index_collection(
        value.get("nodes"), prefix="node", name_keys=("id", "name")
    ).items():
        indexed[f"node:{name}"] = record
    return indexed


def _index_assembly(value: Any) -> dict[str, dict[str, Any]]:
    if not isinstance(value, dict):
        return {}
    indexed: dict[str, dict[str, Any]] = {}
    datums = value.get("datums")
    if isinstance(datums, dict):
        for solid_name, named in datums.items():
            if isinstance(named, dict):
                for datum_name, datum in named.items():
                    key = f"datum:{solid_name}.{datum_name}"
                    if isinstance(datum, dict):
                        record = dict(datum)
                    else:
                        record = {"value": datum}
                    record.setdefault("name", key)
                    indexed[key] = record
    for name, record in _index_collection(value.get("mates"), prefix="mate").items():
        indexed[f"mate:{name}"] = record
    extras = {
        key: item
        for key, item in value.items()
        if key not in {"datums", "mates", "solids", "units", "socket_pairs"}
    }
    if extras:
        indexed["assembly"] = {"name": "assembly", **extras}
    units = value.get("units")
    if units is not None:
        indexed["units"] = {"name": "units", "value": units}
    socket_pairs = value.get("socket_pairs")
    if socket_pairs is not None:
        indexed["socket_pairs"] = {"name": "socket_pairs", "value": socket_pairs}
    return indexed


def _index_solids(value: Any) -> dict[str, dict[str, Any]]:
    if value is None:
        return {}
    if isinstance(value, dict) and any(key in value for key in ("bodies", "sketches", "mates", "solids")):
        indexed: dict[str, dict[str, Any]] = {}
        for section, prefix in (("bodies", "body"), ("solids", "solid"), ("sketches", "sketch"), ("mates", "mate")):
            for name, record in _index_collection(value.get(section), prefix=prefix).items():
                key = f"{prefix}:{name}"
                indexed[key] = record
        return indexed
    if isinstance(value, dict):
        return _as_named_map(value)
    return _index_collection(value, prefix="solid")


def _as_named_map(value: Any) -> dict[str, dict[str, Any]]:
    if isinstance(value, dict):
        out: dict[str, dict[str, Any]] = {}
        for key, item in value.items():
            if isinstance(item, dict):
                record = dict(item)
                record.setdefault("name", str(key))
                out[str(key)] = record
            else:
                out[str(key)] = {"name": str(key), "value": item}
        return out
    return _index_collection(value, prefix="item")


def _index_collection(
    value: Any,
    *,
    prefix: str,
    name_keys: tuple[str, ...] = ("name", "id", "filepath"),
) -> dict[str, dict[str, Any]]:
    out: dict[str, dict[str, Any]] = {}
    if isinstance(value, dict):
        return _as_named_map(value)
    if not isinstance(value, list):
        return out
    used: dict[str, int] = {}
    for index, item in enumerate(value):
        if isinstance(item, dict):
            record = dict(item)
            name = ""
            for key in name_keys:
                raw = record.get(key)
                if isinstance(raw, str) and raw:
                    name = raw
                    break
            if not name:
                name = f"{prefix}_{index}"
        else:
            record = {"value": item}
            name = f"{prefix}_{index}"
        if name in used:
            used[name] += 1
            name = f"{name}#{used[name]}"
        else:
            used[name] = 0
        record.setdefault("name", name)
        out[name] = record
    return out


def _record_name(record: dict[str, Any]) -> str:
    name = record.get("name")
    return name if isinstance(name, str) else ""


def _diff_named_records(
    before_map: dict[str, dict[str, Any]],
    after_map: dict[str, dict[str, Any]],
    change_fn,
) -> dict[str, list[Any]]:
    before_names = set(before_map)
    after_names = set(after_map)
    added = [_public_record(after_map[name]) for name in sorted(after_names - before_names)]
    removed = [_public_record(before_map[name]) for name in sorted(before_names - after_names)]
    modified: list[dict[str, Any]] = []
    for name in sorted(before_names & after_names):
        changes = change_fn(before_map[name], after_map[name])
        if changes:
            modified.append({"name": name, "changes": changes})
    return {"added": added, "removed": removed, "modified": modified}


def _public_record(record: dict[str, Any]) -> dict[str, Any]:
    return {key: _jsonable(value) for key, value in record.items()}


def _object_changes(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    changes: dict[str, Any] = {}

    loc_before = _vec3(before.get("location"), (0.0, 0.0, 0.0))
    loc_after = _vec3(after.get("location"), (0.0, 0.0, 0.0))
    if loc_before is not None and loc_after is not None and not _vec_equal(loc_before, loc_after):
        delta = [loc_after[i] - loc_before[i] for i in range(3)]
        changes["location"] = {
            "before": loc_before,
            "after": loc_after,
            "delta": delta,
            "distance": math.sqrt(sum(component * component for component in delta)),
        }

    rot_before = _rotation_of(before)
    rot_after = _rotation_of(after)
    if rot_before is not None or rot_after is not None:
        left = rot_before if rot_before is not None else [0.0, 0.0, 0.0]
        right = rot_after if rot_after is not None else [0.0, 0.0, 0.0]
        if not _vec_equal(left, right):
            changes["rotation_euler"] = {
                "before": left,
                "after": right,
                "delta": [right[i] - left[i] for i in range(3)],
            }

    scale_before = _vec3(before.get("scale"), (1.0, 1.0, 1.0))
    scale_after = _vec3(after.get("scale"), (1.0, 1.0, 1.0))
    if scale_before is not None and scale_after is not None and not _vec_equal(scale_before, scale_after):
        changes["scale"] = {
            "before": scale_before,
            "after": scale_after,
            "delta": [scale_after[i] - scale_before[i] for i in range(3)],
        }

    mat_before = _object_materials(before)
    mat_after = _object_materials(after)
    if mat_before != mat_after:
        changes["materials"] = {"before": mat_before, "after": mat_after}

    kind_before = before.get("kind", before.get("type"))
    kind_after = after.get("kind", after.get("type"))
    if kind_before != kind_after:
        changes["type"] = {"before": kind_before, "after": kind_after}

    params_before = before.get("params")
    params_after = after.get("params")
    if not _values_equal(params_before, params_after):
        changes["primitive"] = {"before": params_before, "after": params_after}

    mesh_before = _mesh_counts(before)
    mesh_after = _mesh_counts(after)
    if mesh_before != mesh_after:
        changes["mesh"] = {
            "before": mesh_before,
            "after": mesh_after,
            "vertex_count_delta": mesh_after["vertex_count"] - mesh_before["vertex_count"],
            "face_count_delta": mesh_after["face_count"] - mesh_before["face_count"],
        }

    parent_before = before.get("parent")
    parent_after = after.get("parent")
    if parent_before != parent_after:
        changes["parent"] = {"before": parent_before, "after": parent_after}

    skip = {
        "name",
        "location",
        "rotation",
        "rotation_euler",
        "scale",
        "material",
        "materials",
        "material_slots",
        "face_materials",
        "kind",
        "type",
        "params",
        "verts",
        "faces",
        "parent",
    }
    extra = _generic_changes(
        {key: value for key, value in before.items() if key not in skip},
        {key: value for key, value in after.items() if key not in skip},
    )
    if extra:
        changes["fields"] = extra
    return changes


def _material_changes(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    flat_before = _flatten_material(before)
    flat_after = _flatten_material(after)
    keys = sorted(set(flat_before) | set(flat_after))
    changed: dict[str, Any] = {}
    for key in keys:
        if key == "name":
            continue
        left = flat_before.get(key)
        right = flat_after.get(key)
        if not _values_equal(left, right):
            changed[key] = {"before": left, "after": right}
    return changed


def _generic_changes(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    keys = sorted(set(before) | set(after))
    changed: dict[str, Any] = {}
    for key in keys:
        if key == "name":
            continue
        left = before.get(key)
        right = after.get(key)
        if not _values_equal(left, right):
            changed[key] = {"before": _jsonable(left), "after": _jsonable(right)}
    return changed


def _flatten_material(record: dict[str, Any], prefix: str = "") -> dict[str, Any]:
    flat: dict[str, Any] = {}
    for key, value in record.items():
        path = f"{prefix}.{key}" if prefix else str(key)
        if isinstance(value, dict):
            flat.update(_flatten_material(value, path))
        else:
            flat[path] = _jsonable(value)
    return flat


def _object_materials(record: dict[str, Any]) -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for key in _MATERIAL_OBJECT_KEYS:
        if key in record:
            payload[key] = _jsonable(record[key])
    return payload


def _mesh_counts(record: dict[str, Any]) -> dict[str, int]:
    verts = record.get("verts")
    faces = record.get("faces")
    vertex_count = len(verts) if isinstance(verts, list) else 0
    face_count = len(faces) if isinstance(faces, list) else 0
    return {"vertex_count": vertex_count, "face_count": face_count}


def _rotation_of(record: dict[str, Any]) -> list[float] | None:
    if "rotation_euler" in record:
        return _vec3(record.get("rotation_euler"), (0.0, 0.0, 0.0))
    if "rotation" in record:
        return _vec3(record.get("rotation"), (0.0, 0.0, 0.0))
    return None


def _vec3(value: Any, default: tuple[float, float, float]) -> list[float] | None:
    if value is None:
        return [float(default[0]), float(default[1]), float(default[2])]
    if not isinstance(value, (list, tuple)) or len(value) < 3:
        return None
    try:
        return [float(value[0]), float(value[1]), float(value[2])]
    except (TypeError, ValueError):
        return None


def _vec_equal(left: list[float], right: list[float]) -> bool:
    return all(abs(left[i] - right[i]) <= 1e-6 for i in range(3))


def _values_equal(left: Any, right: Any) -> bool:
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return abs(float(left) - float(right)) <= 1e-6
    if isinstance(left, (list, tuple)) and isinstance(right, (list, tuple)):
        if len(left) != len(right):
            return False
        return all(_values_equal(a, b) for a, b in zip(left, right))
    if isinstance(left, dict) and isinstance(right, dict):
        if set(left) != set(right):
            return False
        return all(_values_equal(left[key], right[key]) for key in left)
    return left == right


def _jsonable(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    if isinstance(value, bool) or value is None:
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return 0.0
        return float(value)
    if hasattr(value, "item") and callable(value.item):
        try:
            return _jsonable(value.item())
        except Exception:
            return str(value)
    if isinstance(value, str):
        return value
    return value
