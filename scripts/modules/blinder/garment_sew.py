# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Parametric garment patterns sewn onto a body.

Shirt, hoodie, pants, skirt, jacket, dress, and cloak panels are sized from a
body mesh or an autorig armature, wrapped around the measured body, stitched
along seam pairs, and relaxed so the cloth stays outside the body.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

_GARMENTS = ("shirt", "hoodie", "pants", "skirt", "jacket", "dress", "cloak")
_EASE = 0.03


def sew(
    output_dir: str,
    *,
    garment: str = "shirt",
    body: str | None = None,
    armature: str | None = None,
    resolution: int = 6,
) -> dict:
    """Size ``garment`` to the character, sew the seams, and export glTF plus USD."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if garment not in _GARMENTS:
        raise ValueError(f"garment must be one of {list(_GARMENTS)}")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 4 <= resolution <= 16:
        raise ValueError("resolution must be an integer from 4 to 16")

    size = _measure(body, armature)
    panels, seams = _pattern(garment, size, resolution)
    points, faces, pairs = _assemble(panels, seams)
    points = _relax(points, pairs, size)
    gap = _seam_gap(points, pairs)
    clearance = _clearance(points, size)

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    pattern_path = out / f"{garment}_pattern.json"
    pattern_path.write_text(
        json.dumps(
            {
                "garment": garment,
                "size": size,
                "panels": [{"name": panel["name"], "width": panel["width"], "height": panel["height"]} for panel in panels],
                "seams": [{"a": seam["a"], "b": seam["b"], "pairs": len(seam["pairs"])} for seam in seams],
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    obj = _mesh(garment, points, faces)
    glb = out / f"{garment}.glb"
    usd = out / f"{garment}.usda"
    blinder.ops.export_scene.gltf(filepath=str(glb), export_format="GLB")
    blinder.ops.wm.usd_export(filepath=str(usd))
    width = float(points[:, 0].max() - points[:, 0].min())
    return {
        "ok": True,
        "garment": garment,
        "object": obj.name,
        "panels": [panel["name"] for panel in panels],
        "seam_pairs": len(pairs),
        "seam_gap": gap,
        "clearance": clearance,
        "width": width,
        "size": size,
        "files": {"pattern": str(pattern_path), "glb": str(glb), "usd": str(usd)},
    }


def _measure(body, armature):
    import blinder

    size = {
        "source": "default",
        "height": 1.7,
        "chest": 0.36,
        "depth": 0.24,
        "radius": 0.18,
        "hip_z": 0.85,
        "chest_z": 1.25,
        "shoulder_z": 1.38,
        "center": [0.0, 0.0],
    }
    if body:
        obj = blinder.data.objects.get(body)
        if obj is None or obj.type != "MESH":
            raise ValueError(f"body mesh {body!r} was not found")
        corners = np.asarray([obj.matrix_world @ vertex.co for vertex in obj.data.vertices], dtype=np.float64)
        if len(corners) == 0:
            raise ValueError("body mesh has no vertices")
        low = corners.min(axis=0)
        high = corners.max(axis=0)
        size.update(
            source="body",
            height=float(high[2] - low[2]),
            chest=float(high[0] - low[0]),
            depth=float(high[1] - low[1]),
            radius=float(0.5 * max(high[0] - low[0], high[1] - low[1])),
            hip_z=float(low[2] + 0.45 * (high[2] - low[2])),
            chest_z=float(low[2] + 0.72 * (high[2] - low[2])),
            shoulder_z=float(low[2] + 0.82 * (high[2] - low[2])),
            center=[float(0.5 * (low[0] + high[0])), float(0.5 * (low[1] + high[1]))],
        )
    if armature:
        obj = blinder.data.objects.get(armature)
        if obj is None or obj.type != "ARMATURE":
            raise ValueError(f"armature {armature!r} was not found")
        bones = obj.data.bones
        needed = ("pelvis", "chest", "shoulder_l", "shoulder_r", "head")
        missing = [name for name in needed if name not in bones]
        if missing:
            raise ValueError(f"armature is missing bones {missing}")

        def head(name):
            return np.asarray(obj.matrix_world @ bones[name].head_local, dtype=np.float64)

        left = head("shoulder_l")
        right = head("shoulder_r")
        pelvis = head("pelvis")
        chest = head("chest")
        crown = head("head")
        span = float(np.linalg.norm(left - right))
        size.update(
            source="armature" if not body else "body+armature",
            height=float(max(crown[2] - pelvis[2], size["height"] * 0.5)),
            chest=span,
            radius=max(size["radius"] if body else span * 0.38, 0.05),
            hip_z=float(pelvis[2]),
            chest_z=float(chest[2]),
            shoulder_z=float(0.5 * (left[2] + right[2])),
            center=[float(0.5 * (left[0] + right[0])), float(0.5 * (left[1] + right[1]))],
        )
        if not body:
            size["depth"] = size["radius"] * 2.0
    size["radius"] = float(size["radius"])
    return size


def _pattern(garment, size, resolution):
    radius = size["radius"] + _EASE
    if garment in ("shirt", "hoodie", "jacket"):
        top = size["shoulder_z"]
        bottom = size["hip_z"] if garment != "jacket" else size["hip_z"] - 0.08 * size["height"]
        panels = [
            _cylinder_panel("front", size, radius, bottom, top, resolution, front=True),
            _cylinder_panel("back", size, radius, bottom, top, resolution, front=False),
            _sleeve("sleeve_l", size, radius, resolution, side=-1.0),
            _sleeve("sleeve_r", size, radius, resolution, side=1.0),
        ]
        seams = [
            _edge_seam("front", "back", panels, "left"),
            _edge_seam("front", "back", panels, "right"),
            _tube_seam("sleeve_l", panels),
            _tube_seam("sleeve_r", panels),
        ]
        if garment == "hoodie":
            panels.append(_hood(size, radius, resolution))
            seams.append(_row_seam("back", "hood", panels, back_row="top", hood_row="bottom"))
        return panels, seams
    if garment == "pants":
        panels = []
        seams = []
        for side, sign in (("l", -1.0), ("r", 1.0)):
            leg_r = radius * 0.35
            center = [size["center"][0] + sign * (size["radius"] + leg_r + _EASE), size["center"][1]]
            panels.append(_leg(f"leg_{side}_front", center, leg_r, size, resolution, front=True))
            panels.append(_leg(f"leg_{side}_back", center, leg_r, size, resolution, front=False))
            seams.append(_edge_seam(f"leg_{side}_front", f"leg_{side}_back", panels, "left"))
            seams.append(_edge_seam(f"leg_{side}_front", f"leg_{side}_back", panels, "right"))
        return panels, seams
    if garment in ("skirt", "dress"):
        top = size["hip_z"] if garment == "skirt" else size["shoulder_z"]
        bottom = size["hip_z"] - 0.28 * size["height"] if garment == "skirt" else size["hip_z"] - 0.22 * size["height"]
        panels = [
            _cylinder_panel("front", size, radius, bottom, top, resolution, front=True),
            _cylinder_panel("back", size, radius, bottom, top, resolution, front=False),
        ]
        seams = [
            _edge_seam("front", "back", panels, "left"),
            _edge_seam("front", "back", panels, "right"),
        ]
        return panels, seams
    panels = [
        _cylinder_panel("cloak_l", size, radius + 0.02, size["hip_z"] - 0.2 * size["height"], size["shoulder_z"], resolution, front=False, half="left"),
        _cylinder_panel("cloak_r", size, radius + 0.02, size["hip_z"] - 0.2 * size["height"], size["shoulder_z"], resolution, front=False, half="right"),
    ]
    seams = [_edge_seam("cloak_l", "cloak_r", panels, "right", other_edge="left")]
    return panels, seams


def _cylinder_panel(name, size, radius, bottom, top, resolution, front, half=None):
    coords = []
    for row in range(resolution):
        v = row / (resolution - 1)
        z = bottom + v * (top - bottom)
        for col in range(resolution):
            u = col / (resolution - 1)
            if half == "left":
                angle = math.pi - u * (math.pi / 2.0)
            elif half == "right":
                angle = math.pi / 2.0 - u * (math.pi / 2.0)
            elif front:
                angle = math.pi + u * math.pi
            else:
                angle = math.pi - u * math.pi
            coords.append(_polar(size, radius, angle, z))
    return _panel(name, coords, resolution, resolution, radius * math.pi, top - bottom)


def _leg(name, center, radius, size, resolution, front):
    local = dict(size)
    local["center"] = center
    return _cylinder_panel(name, local, radius, size["hip_z"] - 0.42 * size["height"], size["hip_z"], resolution, front)


def _sleeve(name, size, radius, resolution, side):
    coords = []
    length = 0.28 * size["height"]
    tube = radius * 0.38
    origin_x = size["center"][0] + side * (size["radius"] + _EASE)
    for step in range(resolution):
        along = step / (resolution - 1)
        x = origin_x + side * along * length
        for ring in range(resolution):
            angle = ring / resolution * math.tau
            coords.append(
                (
                    x,
                    size["center"][1] + tube * math.cos(angle),
                    size["shoulder_z"] + tube * math.sin(angle),
                )
            )
    return _panel(name, coords, resolution, resolution, length, tube * math.tau)


def _hood(size, radius, resolution):
    coords = []
    for row in range(resolution):
        v = row / (resolution - 1)
        z = size["shoulder_z"] + v * 0.16 * size["height"]
        hood_r = radius * (1.0 - 0.35 * v)
        for col in range(resolution):
            u = col / (resolution - 1)
            angle = math.pi - u * math.pi
            coords.append(_polar(size, hood_r, angle, z))
    return _panel("hood", coords, resolution, resolution, radius * math.pi, 0.16 * size["height"])


def _polar(size, radius, angle, z):
    return (
        size["center"][0] + radius * math.cos(angle),
        size["center"][1] + radius * math.sin(angle),
        z,
    )


def _panel(name, coords, cols, rows, width, height):
    faces = []
    for row in range(rows - 1):
        for col in range(cols - 1):
            a = row * cols + col
            faces.append((a, a + 1, a + 1 + cols, a + cols))
    return {
        "name": name,
        "coords": np.asarray(coords, dtype=np.float64),
        "faces": faces,
        "cols": cols,
        "rows": rows,
        "width": float(width),
        "height": float(height),
    }


def _edge_seam(a_name, b_name, panels, edge, other_edge=None):
    a = _panel_named(panels, a_name)
    b = _panel_named(panels, b_name)
    other = other_edge or edge
    pairs = [(_column(a, edge, row), _column(b, other, row)) for row in range(a["rows"])]
    return {"a": a_name, "b": b_name, "pairs": pairs}


def _tube_seam(name, panels):
    panel = _panel_named(panels, name)
    # Sleeve rings store the around-direction in columns, with the last sample
    # left open so the first and last ring vertices can be stitched.
    pairs = []
    cols = panel["cols"]
    for step in range(panel["rows"]):
        pairs.append((step * cols, step * cols + (cols - 1)))
    return {"a": name, "b": name, "pairs": pairs}


def _row_seam(a_name, b_name, panels, back_row, hood_row):
    a = _panel_named(panels, a_name)
    b = _panel_named(panels, b_name)
    a_row = a["rows"] - 1 if back_row == "top" else 0
    b_row = b["rows"] - 1 if hood_row == "top" else 0
    pairs = [(a_row * a["cols"] + col, b_row * b["cols"] + col) for col in range(a["cols"])]
    return {"a": a_name, "b": b_name, "pairs": pairs}


def _column(panel, edge, row):
    col = 0 if edge == "left" else panel["cols"] - 1
    return row * panel["cols"] + col


def _panel_named(panels, name):
    for panel in panels:
        if panel["name"] == name:
            return panel
    raise ValueError(f"panel {name!r} is missing")


def _assemble(panels, seams):
    points = []
    faces = []
    offsets = {}
    cursor = 0
    for panel in panels:
        offsets[panel["name"]] = cursor
        points.append(panel["coords"])
        faces.extend(tuple(index + cursor for index in face) for face in panel["faces"])
        cursor += len(panel["coords"])
    pairs = []
    for seam in seams:
        for a, b in seam["pairs"]:
            pairs.append((a + offsets[seam["a"]], b + offsets[seam["b"]]))
    return np.concatenate(points, axis=0), faces, pairs


def _relax(points, pairs, size):
    out = points.copy()
    for _ in range(6):
        _push_out(out, size)
        _stitch(out, pairs)
    _push_out(out, size)
    _stitch(out, pairs)
    return out


def _stitch(points, pairs):
    for a, b in pairs:
        mid = 0.5 * (points[a] + points[b])
        points[a] = mid
        points[b] = mid


def _push_out(points, size):
    center = np.asarray(size["center"], dtype=np.float64)
    radius = size["radius"] + _EASE * 0.5
    delta = points[:, :2] - center
    dist = np.linalg.norm(delta, axis=1)
    inside = dist < radius
    if not np.any(inside):
        return
    direction = delta[inside]
    flat = np.linalg.norm(direction, axis=1)
    fallback = flat < 1e-8
    direction[fallback] = (1.0, 0.0)
    flat[fallback] = 1.0
    points[inside, 0] = center[0] + direction[:, 0] / flat * radius
    points[inside, 1] = center[1] + direction[:, 1] / flat * radius


def _seam_gap(points, pairs):
    if not pairs:
        return 0.0
    return float(max(np.linalg.norm(points[a] - points[b]) for a, b in pairs))


def _clearance(points, size):
    center = np.asarray(size["center"], dtype=np.float64)
    dist = np.linalg.norm(points[:, :2] - center, axis=1)
    return float(np.min(dist - size["radius"]))


def _mesh(garment, points, faces):
    import blinder

    mesh = blinder.data.meshes.new(f"Garment_{garment}")
    mesh.from_pydata(points.tolist(), [], faces)
    mesh.update()
    obj = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj
