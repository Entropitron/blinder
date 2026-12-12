# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Derive a sibling rigid assembly by sampling each part's posed surface."""

import hashlib
import json
import math
import os
from pathlib import Path
import tempfile

import numpy as np

from . import api, pose_lod, scene_ir

# Built-in mesh domains and hidden editor attributes. Anything else is indexed
# data this pass does not know how to rewrite.
_BUILTIN_ATTRIBUTES = {"position", "sharp_face", "sharp_edge", "material_index", "crease", "UVMap"}
_UNPRESERVED = ("edges", "loops", "colors", "vertex_colors", "attributes", "modifiers", "geometry_nodes",
                "optimize", "remesh", "uv_project", "apply_scale", "collision")
_GROUP_PREFIX = "blinder_group_"


def _triangles(faces):
    return sum(max(len(face) - 2, 0) for face in faces)


def _unknown_attributes(mesh):
    uv_names = {layer.name for layer in mesh.uv_layers}
    unknown = []
    for attr in mesh.attributes:
        name = attr.name
        if (name in _BUILTIN_ATTRIBUTES or name in uv_names or name.startswith(".")
                or name.startswith(_GROUP_PREFIX)):
            continue
        unknown.append(name)
    return unknown


def _live_groups(mesh):
    found = {}
    for attr in mesh.attributes:
        if attr.name.startswith(_GROUP_PREFIX) and attr.domain == "FACE" and attr.data_type == "BOOLEAN":
            found[attr.name[len(_GROUP_PREFIX):]] = [
                index for index in range(len(mesh.polygons)) if bool(attr.data[index].value)
            ]
    return found


def _locks(mesh, protect, threshold):
    locked = np.zeros(len(mesh.vertices), dtype=bool)
    counts = {}
    for poly in mesh.polygons:
        slot = int(poly.material_index)
        counts[slot] = counts.get(slot, 0) + max(len(poly.vertices) - 2, 0)
    if threshold:
        small = {slot for slot, count in counts.items() if 0 < count < threshold}
        for poly in mesh.polygons:
            if int(poly.material_index) in small:
                locked[list(poly.vertices)] = True
    for index in protect:
        locked[int(index)] = True
    return locked


def _group_positions(part, indices):
    found = set()
    for index in indices:
        for vertex in part["faces"][index]:
            found.add(tuple(part["verts"][vertex]))
    return found


def _commit(part, kept, faces, labels, uvs, groups):
    """Rewrite one part, or raise before changing it."""
    original_groups = part.get("groups") or {}
    if set(groups) != set(original_groups):
        raise ValueError(f"{part['name']}: a face group was not preserved")
    kept_list = [int(index) for index in kept]
    new_faces = [[int(index) for index in face] for face in faces.tolist()]
    position_of = [tuple(part["verts"][index]) for index in kept_list]
    for name, indices in original_groups.items():
        remapped = [int(index) for index in groups[name]]
        if indices and not remapped:
            raise ValueError(f"{part['name']}: face group {name} disappeared")
        if any(index < 0 or index >= len(new_faces) for index in remapped):
            raise ValueError(f"{part['name']}: face group {name} left its mesh")
        covered = _group_positions(part, indices)
        for index in remapped:
            for vertex in new_faces[index]:
                if position_of[vertex] not in covered:
                    raise ValueError(f"{part['name']}: face group {name} gained a foreign vertex")
        groups[name] = remapped
    used = set(part.get("face_materials", [0] * len(part["faces"])))
    label_list = [int(slot) for slot in labels]
    if used - set(label_list):
        raise ValueError(f"{part['name']}: a used material disappeared")
    if len(label_list) != len(new_faces):
        raise ValueError(f"{part['name']}: material indices do not match the reduced faces")
    sharp = part.get("sharp_edges")
    mapped_edges = None
    if sharp:
        edge_set = {tuple(sorted((a, b))) for face in new_faces for a, b in zip(face, face[1:] + face[:1])}
        index_of = {old: new for new, old in enumerate(kept_list)}
        mapped_edges = []
        for pair in sharp:
            if pair[0] not in index_of or pair[1] not in index_of:
                raise ValueError(f"{part['name']}: a sharp edge disappeared")
            mapped = tuple(sorted((index_of[pair[0]], index_of[pair[1]])))
            if mapped not in edge_set:
                raise ValueError(f"{part['name']}: a sharp edge disappeared")
            mapped_edges.append([mapped[0], mapped[1]])
    if part.get("uvs") is not None:
        if uvs is None or len(uvs) != 3 * len(new_faces):
            raise ValueError(f"{part['name']}: UV loops were not preserved")
    remap = {old: new for new, old in enumerate(kept_list)}
    morphs = []
    for target in part.get("morph_targets") or []:
        seen = set()
        deltas = []
        for delta in target["deltas"]:
            old = delta["vertex"]
            if old not in remap:
                continue
            new = remap[old]
            if new in seen:
                raise ValueError(f"{part['name']}: morph {target['name']} repeats a vertex")
            seen.add(new)
            deltas.append({"vertex": new, "offset": list(delta["offset"])})
        if target["deltas"] and not deltas:
            raise ValueError(f"{part['name']}: morph {target['name']} lost every delta")
        morphs.append({**target, "deltas": deltas})
    part["verts"] = [part["verts"][index] for index in kept_list]
    part["faces"] = new_faces
    if "face_materials" in part:
        part["face_materials"] = label_list
    if original_groups:
        part["groups"] = groups
    if mapped_edges is not None:
        part["sharp_edges"] = mapped_edges
    if part.get("uvs") is not None:
        part["uvs"] = uvs.tolist()
    elif uvs is not None:
        part["uvs"] = uvs.tolist()
    if morphs:
        part["morph_targets"] = morphs


def _prepare(spec, name, protect, frames, threshold):
    part = next((obj for obj in spec["objects"] if obj.get("name") == name), None)
    if part is None or part.get("kind") != "mesh":
        raise ValueError(f"{name}: expected a mesh in the loaded recipe")
    blocked = [key for key in _UNPRESERVED if part.get(key)]
    if blocked:
        raise ValueError(f"{name}: cannot preserve {blocked}")
    if any(op.get("target") == name or name in op.get("cutters", []) for op in spec.get("booleans") or []):
        raise ValueError(f"{name}: boolean operands cannot be reduced in place")
    if any(binding.get("mesh") == name for rig in spec.get("rigs") or [] for binding in rig.get("bindings") or []):
        raise ValueError(f"{name}: rigid LOD does not rewrite skin weights")
    if len(protect) != len(set(protect)) or any(index >= len(part["verts"]) for index in protect):
        raise ValueError(f"{name}: protected vertices must be unique indices of this mesh")
    obj = api.get_object(name)
    mesh = obj.data
    if (obj.type != "MESH" or obj.modifiers or obj.vertex_groups or not mesh.loop_triangles):
        raise ValueError(f"{name}: expected one unmodified rigid mesh")
    unknown = _unknown_attributes(mesh)
    if unknown:
        raise ValueError(f"{name}: cannot preserve attributes {unknown}")
    positions = pose_lod._positions(mesh)
    recipe_count = _triangles(part["faces"])
    if (len(mesh.loop_triangles) != recipe_count
            or not np.array_equal(positions, np.asarray(part["verts"], dtype=np.float32))
            or [list(poly.vertices) for poly in mesh.polygons] != part["faces"]):
        raise ValueError(f"{name}: live topology differs from source")
    slots = [slot.name for slot in obj.material_slots]
    expected = part.get("material_slots", [part["material"]] if part.get("material") else [])
    face_slots = part.get("face_materials", [0] * len(mesh.polygons))
    if slots != expected or [poly.material_index for poly in mesh.polygons] != face_slots:
        raise ValueError(f"{name}: live materials differ from source")
    if _live_groups(mesh) != (part.get("groups") or {}):
        raise ValueError(f"{name}: live face groups differ from source")
    live_morphs = [] if mesh.shape_keys is None else [key.name for key in mesh.shape_keys.key_blocks[1:]]
    if live_morphs != [target["name"] for target in part.get("morph_targets") or []]:
        raise ValueError(f"{name}: live morphs differ from source")
    materials = spec.get("materials", {})
    textured = any(any(key.endswith("_image") for key in materials.get(slot, {}).get("pbr", {}))
                   or "graph" in materials.get(slot, {}) for slot in slots)
    preserve_uv = bool(part.get("uvs") or textured)
    if preserve_uv and (not mesh.uv_layers.active or (part.get("uvs") is not None and len(part["uvs"]) != len(mesh.loops))):
        raise ValueError(f"{name}: UV loops cannot be preserved")
    if part.get("uvs"):
        current = np.empty((len(mesh.loops), 2), dtype=np.float32)
        mesh.uv_layers.active.data.foreach_get("uv", current.ravel())
        if not np.array_equal(current, np.asarray(part["uvs"], dtype=np.float32)):
            raise ValueError(f"{name}: live UVs differ from source")
    if part.get("sharp_edges"):
        for pair in part["sharp_edges"]:
            if pair[0] >= len(part["verts"]) or pair[1] >= len(part["verts"]):
                raise ValueError(f"{name}: a sharp edge cannot be preserved")
    locked = _locks(mesh, protect, threshold)
    if part.get("sharp_edges"):
        locked[np.asarray(part["sharp_edges"])] = True
    motion = pose_lod._motion(obj, positions, frames)
    extent = float(np.ptp(positions, axis=0).max())
    span = round(float(np.max(np.abs(motion)) * extent), 6)
    return part, obj, mesh, positions, motion, locked, preserve_uv, recipe_count, span


def derive(filepath, output, frames, parts, *, small_material_triangles=24):
    src, dst = Path(filepath).absolute(), Path(output).absolute()
    if src.parent != dst.parent or not dst.name.endswith(".blinder.json") or dst.exists():
        raise ValueError("Choose a new sibling .blinder.json to retain relative dependencies")
    frames = tuple(int(frame) for frame in frames)
    if not 1 <= len(set(frames)) == len(frames) <= 10:
        raise ValueError("Expected 1–10 distinct pose frames")
    if isinstance(small_material_triangles, bool) or not isinstance(small_material_triangles, int) or small_material_triangles < 0:
        raise ValueError("small_material_triangles must be an integer >= 0")
    names = [part.get("name") for part in parts]
    if len(names) != len(set(names)) or any(not isinstance(name, str) or not name for name in names):
        raise ValueError("Parts must name distinct meshes")
    raw = src.read_bytes()
    spec = json.loads(raw)
    if scene_ir.validate_scene_ir(spec) != scene_ir._stored_scene_ir():
        raise ValueError("Load this exact recipe before deriving a rigid LOD")
    rows = []
    for request in parts:
        name = request["name"]
        ratio, error_limit = request["ratio"], request["error_limit"]
        protect = list(request.get("protect") or [])
        if not 0 < ratio < 1 or not 0 < error_limit <= 1:
            raise ValueError(f"{name}: ratio and error_limit must request a reduction")
        part, _obj, mesh, positions, motion, locked, preserve_uv, before, span = _prepare(
            spec, name, protect, frames, small_material_triangles)
        kept, faces, labels, uvs, errors, groups = pose_lod._reduce(
            mesh, positions, motion, ratio, locked, preserve_uv, error_limit, None, part.get("groups") or {})
        after = len(faces)
        budget = math.ceil(ratio * before)
        if after >= before:
            rows.append({
                "name": name, "triangles_before": before, "triangles": before, "ratio": ratio,
                "error_limit": error_limit, "budget_triangles": budget, "target_met": before <= budget,
                "shrunk": False, "protected_vertices": int(locked.sum()), "pose_span_m": span,
                "action": "unchanged",
            })
            continue
        _commit(part, kept, faces, labels, uvs, groups)
        rows.append({
            "name": name, "triangles_before": before, "triangles": after, "ratio": ratio,
            "error_limit": error_limit, "budget_triangles": budget, "target_met": after <= budget,
            "shrunk": True, "protected_vertices": int(locked.sum()), "pose_span_m": span,
            "action": "reduced", "slot_errors": {key: float(value) for key, value in errors.items()},
        })
    scene_ir.validate_scene_ir(spec)
    source = sum(row["triangles_before"] for row in rows)
    reduced = sum(row["triangles"] for row in rows)
    encoded = json.dumps(spec, allow_nan=False, separators=(",", ":")).encode()
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        staged = Path(tmp) / dst.name
        staged.write_bytes(encoded)
        if src.read_bytes() != raw:
            raise ValueError("Source changed during reduction")
        os.link(staged, dst)
    return {
        "filepath": str(dst), "sha256": hashlib.sha256(encoded).hexdigest(),
        "source_triangles": source, "triangles": reduced,
        "target_met": all(row["target_met"] for row in rows), "shrunk": reduced < source,
        "frames": list(frames), "small_material_triangles": small_material_triangles, "parts": rows,
        "limitations": "target_met is each part's requested triangle ratio, not merely a smaller mesh. "
                       "Meshoptimizer error includes pose attributes and is not a world-space drift bound. "
                       "Recheck contacts after export. Locked borders and small materials can miss the ratio.",
    }
