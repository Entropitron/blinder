# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Benchmark driver: a smaller Sable tier from the loaded courier scene.

This is not a core module. It samples the live parts, then calls
``pose_lod._reduce`` (and through it ``pose_lod._simplifier``). Eyes keep
both morphs, footwear keeps its sole vertices, and tiny material islands
stay locked so buttons and hinges are not the thing that disappears.

``target_met`` is the requested triangle ratio. ``shrunk`` only means the
result has fewer triangles than the source.
"""

from __future__ import annotations

import math

SHELLS = {
    "Pelvis", "Spine", "Chest", "Hair", "Cap", "Bag", "Scarf",
    "Hip_L", "Hip_R", "Knee_L", "Knee_R", "Shoulder_L", "Shoulder_R",
    "Elbow_L", "Elbow_R",
}
FOOTWEAR = {"Ankle_L", "Ankle_R", "Ball_L", "Ball_R"}
# Attempted per-part ratios. The tier's requested_ratio is a separate budget.
ATTEMPT = {"shell": 0.35, "detail": 0.55, "footwear": 0.72, "face": 0.7, "parcel": 0.75}
ERROR = {"shell": 0.06, "detail": 0.04, "footwear": 0.02, "face": 0.025, "parcel": 0.03}
TINY = 24


def _kind(name):
    if name == "Eyes":
        return "face"
    if name == "Parcel":
        return "parcel"
    if name in FOOTWEAR:
        return "footwear"
    if name in SHELLS:
        return "shell"
    return "detail"


def _triangles(faces):
    return sum(max(len(face) - 2, 0) for face in faces)


def _locks(obj, part, kind):
    import numpy as np

    locked = np.zeros(len(part["verts"]), dtype=bool)
    counts = {}
    for poly in obj.data.polygons:
        slot = int(poly.material_index)
        counts[slot] = counts.get(slot, 0) + max(len(poly.vertices) - 2, 0)
    small = {slot for slot, count in counts.items() if count < TINY}
    for poly in obj.data.polygons:
        if int(poly.material_index) in small:
            locked[list(poly.vertices)] = True
    if kind == "footwear":
        floor = min(vert[2] for vert in part["verts"])
        for index, vert in enumerate(part["verts"]):
            if vert[2] <= floor + 1e-5:
                locked[index] = True
    return locked


def _pose_span(positions, motion):
    import numpy as np

    extent = float(np.ptp(positions, axis=0).max())
    return float(np.max(np.abs(motion)) * extent)


def _apply(part, kept, faces, labels):
    remap = {int(old): new for new, old in enumerate(kept)}
    morphs = []
    for target in part.get("morph_targets") or []:
        present = {int(delta["vertex"]) for delta in target["deltas"]}
        if not set(remap) <= present:
            raise ValueError(f"{part['name']} morph {target['name']} does not cover the reduced vertices")
        deltas = [{**delta, "vertex": remap[int(delta["vertex"])]} for delta in target["deltas"]
                  if int(delta["vertex"]) in remap]
        if len(deltas) != len(remap):
            raise ValueError(f"{part['name']} morph {target['name']} would drop a surviving vertex")
        morphs.append({**target, "deltas": deltas})
    part["verts"] = [part["verts"][int(index)] for index in kept]
    part["faces"] = [[int(index) for index in face] for face in faces.tolist()]
    if "face_materials" in part:
        part["face_materials"] = [int(slot) for slot in labels]
    if morphs:
        part["morph_targets"] = morphs


def build_mobile(spec, *, ratio=0.6, frames=(1, 10, 13, 19, 31, 43)):
    """Simplify the loaded Sable document. ``spec`` is not mutated."""
    import json

    import blinder
    from blinder import pose_lod

    if not isinstance(spec, dict) or not isinstance(spec.get("objects"), list):
        raise ValueError("Expected a Scene IR document")
    frames = tuple(int(frame) for frame in frames)
    if not 1 <= len(set(frames)) == len(frames) <= 8:
        raise ValueError("Expected 1–8 distinct pose frames")
    if not 0 < ratio < 1:
        raise ValueError("Requested ratio must be between 0 and 1")
    document = json.loads(json.dumps(spec))
    live = {obj.name: obj for obj in blinder.data.objects}
    parts = []
    limitations = []
    for part in document["objects"]:
        name = part.get("name")
        if part.get("kind") != "mesh":
            parts.append({
                "name": name, "action": "kept", "triangles_before": 0, "triangles_after": 0,
                "requested_ratio": None, "part_target_met": None, "pose_span_m": 0,
            })
            continue
        unsupported = [key for key in ("uvs", "sharp_edges", "groups", "edges", "modifiers", "geometry_nodes")
                       if part.get(key)]
        if unsupported:
            raise ValueError(f"{name} has indexed data this driver does not rewrite: {unsupported}")
        obj = live.get(name)
        if obj is None or obj.type != "MESH":
            raise ValueError(f"Load {name} before building the mobile tier")
        if len(obj.data.vertices) != len(part["verts"]):
            raise ValueError(f"{name} live vertex count differs from the recipe")
        for index, vert in enumerate(part["verts"]):
            co = obj.data.vertices[index].co
            if max(abs(co.x - vert[0]), abs(co.y - vert[1]), abs(co.z - vert[2])) > 1e-5:
                raise ValueError(f"{name} live positions differ from the recipe")
        kind = _kind(name)
        before = _triangles(part["faces"])
        attempt = ATTEMPT[kind]
        positions = pose_lod._positions(obj.data)
        motion = pose_lod._motion(obj, positions, frames)
        span = round(_pose_span(positions, motion), 6)
        try:
            kept, faces, labels, _uvs, _errors, _groups = pose_lod._reduce(
                obj.data, positions, motion, attempt, _locks(obj, part, kind),
                False, ERROR[kind], None, part.get("groups") or {})
        except ValueError as exc:
            limitations.append(f"{name} copied: {exc}")
            parts.append({
                "name": name, "kind": kind, "action": "copied",
                "triangles_before": before, "triangles_after": before,
                "requested_ratio": attempt, "part_target_met": False, "pose_span_m": span,
            })
            continue
        after = len(faces)
        if after >= before:
            limitations.append(f"{name} did not shrink at ratio {attempt}")
            parts.append({
                "name": name, "kind": kind, "action": "copied",
                "triangles_before": before, "triangles_after": before,
                "requested_ratio": attempt, "part_target_met": False, "pose_span_m": span,
            })
            continue
        _apply(part, kept, faces, labels)
        budget = math.ceil(attempt * before)
        parts.append({
            "name": name, "kind": kind, "action": "simplified",
            "triangles_before": before, "triangles_after": after,
            "requested_ratio": attempt, "part_target_met": after <= budget, "pose_span_m": span,
        })
    source = sum(item["triangles_before"] for item in parts)
    reduced = sum(item["triangles_after"] for item in parts)
    budget = math.ceil(ratio * source) if source else 0
    if not any(item["name"] == "Eyes" and item["pose_span_m"] > 0 for item in parts):
        limitations.append("Eye poses did not deform; morph sampling failed")
    return {
        "document": document,
        "report": {
            "source_triangles": source,
            "triangles": reduced,
            "requested_ratio": ratio,
            "budget_triangles": budget,
            "target_met": reduced <= budget,
            "shrunk": reduced < source,
            "frames": list(frames),
            "parts": parts,
            "limitations": limitations,
        },
    }
