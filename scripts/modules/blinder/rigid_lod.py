# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Derive a sibling rigid assembly by sampling each part's posed surface."""

import math

import numpy as np

from . import api, pose_lod, scene_ir, shape_keys

# Built-in mesh domains and hidden editor attributes. Anything else is indexed
# data this pass does not know how to rewrite.
_BUILTIN_ATTRIBUTES = {"position", "sharp_face", "sharp_edge", "material_index", "crease", "UVMap"}
_UNPRESERVED = ("edges", "loops", "colors", "vertex_colors", "attributes", "modifiers", "geometry_nodes",
                "optimize", "remesh", "uv_project", "apply_scale", "collision")


def _unknown_attributes(mesh):
    uv_names = {layer.name for layer in mesh.uv_layers}
    unknown = []
    for attr in mesh.attributes:
        name = attr.name
        if (name in _BUILTIN_ATTRIBUTES or name in uv_names or name.startswith(".")
                or name.startswith(scene_ir._GROUP_ATTR_PREFIX)):
            continue
        unknown.append(name)
    return unknown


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


def _check_morphs(mesh, part, positions):
    """A live edit must not silently change collapse costs for the stored recipe."""
    targets = part.get("morph_targets") or []
    live = shape_keys.extract_targets(mesh) if mesh.shape_keys else []
    if [t["name"] for t in live] != [t["name"] for t in targets]:
        raise ValueError(f"{part['name']}: live morphs differ from source")
    if not targets:
        return
    basis = np.empty_like(positions)
    mesh.shape_keys.reference_key.data.foreach_get("co", basis.ravel())
    if not np.array_equal(basis, positions):
        raise ValueError(f"{part['name']}: live morph basis differs from source")
    for target, actual in zip(targets, live):
        # Match float32 addition during compilation, including offsets that
        # round to zero at the vertex's original coordinate.
        expected = basis.copy()
        for delta in target["deltas"]:
            expected[delta["vertex"]] += np.asarray(delta["offset"], dtype=np.float32)
        offsets = np.zeros_like(basis)
        for delta in actual["deltas"]:
            offsets[delta["vertex"]] = delta["offset"]
        if not np.array_equal(expected - basis, offsets):
            raise ValueError(f"{part['name']}: live morph offsets differ from source")
        keys = target.get("keyframes", [])
        track = [{"frame": k["frame"], "value": float(np.float32(k["value"]))} for k in keys]
        if (track != actual.get("keyframes", [])
                or (keys and target.get("interpolation", "LINEAR").upper() != actual["interpolation"])
                or (not keys and np.float32(target.get("value", 0)) != actual["value"])):
            raise ValueError(f"{part['name']}: live morph weights differ from source")


def _remap_morphs(part, kept):
    if not part.get("morph_targets"):
        return
    remap = {int(old): new for new, old in enumerate(kept)}
    for target in part["morph_targets"]:
        deltas = [{**d, "vertex": remap[d["vertex"]]} for d in target["deltas"] if d["vertex"] in remap]
        if target["deltas"] and not deltas:
            raise ValueError(f"{part['name']}: morph {target['name']} lost every delta")
        target["deltas"] = deltas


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
    if len(protect) != len(set(protect)) or any(
            type(index) is not int or not 0 <= index < len(part["verts"]) for index in protect):
        raise ValueError(f"{name}: protected vertices must be unique indices of this mesh")
    obj = api.get_object(name)
    mesh = obj.data
    if (obj.type != "MESH" or obj.modifiers or obj.vertex_groups or not mesh.loop_triangles):
        raise ValueError(f"{name}: expected one unmodified rigid mesh")
    unknown = _unknown_attributes(mesh)
    if unknown:
        raise ValueError(f"{name}: cannot preserve attributes {unknown}")
    positions, _, preserve_uv = pose_lod._mesh_inputs(obj, part, spec.get("materials", {}))
    surface = scene_ir._extract_mesh_surface(mesh)
    groups = {name: sorted(set(indices)) for name, indices in part.get("groups", {}).items()}
    if surface.get("groups", {}) != groups:
        raise ValueError(f"{name}: live face groups differ from source")
    if "sharp_angle_deg" in part or "sharp_angle_deg" in surface:
        if ("sharp_angle_deg" not in part or "sharp_angle_deg" not in surface
                or not math.isclose(part["sharp_angle_deg"], surface["sharp_angle_deg"], abs_tol=1e-5)):
            raise ValueError(f"{name}: live sharp angle differs from source")
    elif ({tuple(sorted(edge.vertices)) for edge in mesh.edges if edge.use_edge_sharp}
          != {tuple(sorted(pair)) for pair in part.get("sharp_edges", [])}):
        raise ValueError(f"{name}: live sharp edges differ from source")
    _check_morphs(mesh, part, positions)
    if "uv_layers" in part:
        expected_uv = len(part["uv_layers"])
    elif part.get("uvs"):
        expected_uv = 1
    else:
        expected_uv = int(bool(part.get("auto_uv", spec.get("auto_uv", True))))
    if len(mesh.uv_layers) != expected_uv:
        raise ValueError(f"{name}: live UV layers differ from source")
    locked = _locks(mesh, protect, threshold)
    if part.get("sharp_edges"):
        locked[np.asarray(part["sharp_edges"])] = True
    # Rigid object/parent animation cannot affect local surface error.
    # Only shape keys need dependency-graph updates for each frame.
    motion = pose_lod._motion(obj, positions, frames) if mesh.shape_keys else np.zeros_like(positions)
    return part, mesh, positions, motion, locked, preserve_uv


def derive(filepath, output, frames, parts, *, small_material_triangles=24):
    src, dst, raw, spec = pose_lod._source(filepath, output, frames)
    if isinstance(small_material_triangles, bool) or not isinstance(small_material_triangles, int) or small_material_triangles < 0:
        raise ValueError("small_material_triangles must be an integer >= 0")
    names = [part.get("name") for part in parts]
    if not names or len(names) != len(set(names)) or any(not isinstance(name, str) or not name for name in names):
        raise ValueError("Parts must name distinct meshes")
    rows = []
    for request in parts:
        name = request["name"]
        ratio, error_limit = request["ratio"], request["error_limit"]
        deviation = request.get("max_deviation")
        if deviation is not None and (not math.isfinite(deviation) or deviation <= 0):
            raise ValueError(f"{name}: max_deviation must be positive and finite")
        protect = list(request.get("protect") or [])
        if not 0 < ratio < 1 or not 0 < error_limit <= 1:
            raise ValueError(f"{name}: ratio and error_limit must request a reduction")
        part, mesh, positions, motion, locked, preserve_uv = _prepare(
            spec, name, protect, frames, small_material_triangles)
        kept, faces, labels, uvs, errors, groups = pose_lod._reduce(
            mesh, positions, motion, ratio, locked, preserve_uv, error_limit, deviation, part.get("groups") or {})
        before, after = len(mesh.loop_triangles), len(faces)
        if after < before:
            _remap_morphs(part, kept)
            pose_lod._write_mesh(part, kept, faces, labels, uvs, groups)
        budget = math.ceil(ratio * before)
        span = float(np.max(np.abs(motion)) * np.ptp(positions, axis=0).max())
        rows.append({
            "name": name, "triangles_before": before, "triangles": after, "ratio": ratio,
            "error_limit": error_limit, "max_deviation": deviation,
            "budget_triangles": budget, "target_met": after <= budget,
            "shrunk": after < before, "protected_vertices": int(locked.sum()), "pose_span_m": span,
            "action": "reduced" if after < before else "unchanged", "slot_errors": errors,
        })
    source = sum(row["triangles_before"] for row in rows)
    reduced = sum(row["triangles"] for row in rows)
    return {
        **pose_lod._publish(src, dst, raw, spec),
        "source_triangles": source, "triangles": reduced,
        "target_met": all(row["target_met"] for row in rows), "shrunk": reduced < source,
        "frames": list(frames), "small_material_triangles": small_material_triangles, "parts": rows,
        "limitations": "target_met is each part's requested triangle ratio, not merely a smaller mesh. "
                       "Meshoptimizer error includes pose attributes and is not a world-space drift bound. "
                       "Loose anchors survive in the recipe, not necessarily in exported triangles. "
                       "Recheck contacts after export. Locked borders and small materials can miss the ratio.",
    }
