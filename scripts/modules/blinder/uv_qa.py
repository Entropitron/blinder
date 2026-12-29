# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""UV QA: checker sheet from fixed views, plus per-region stretch, angle, and density.

The sheet is composed by ``contact_sheet`` in ``uv_checker`` mode. That path
restores render settings. This tool does not assign a checker material to the
user's objects.
"""

from __future__ import annotations

import math
import os
from typing import Any

import numpy as np

from .uv_metric import _mesh_arrays, _require_positive, _uv_array, _world_face_area, _world_vertices
DESCRIPTION = (
    "Render a UV checker from fixed views (hero, front, back, top, low 3/4, side) "
    "and compose one sheet with blinder_contact_sheet. "
    "Report per-region stretch, angle distortion, and density median, p15, and p85. "
    "The checker material and render settings are not left changed on the scene."
)

_VIEWS = (
    {"name": "hero", "azimuth_deg": 38.0, "elevation_deg": 20.0},
    {"name": "front", "azimuth_deg": 0.0, "elevation_deg": 0.0},
    {"name": "back", "azimuth_deg": 180.0, "elevation_deg": 0.0},
    {"name": "top", "azimuth_deg": 0.0, "elevation_deg": 89.0},
    {"name": "low_three_quarter", "azimuth_deg": 38.0, "elevation_deg": -12.0},
    {"name": "side", "azimuth_deg": 90.0, "elevation_deg": 0.0},
)


def _percentile(values: np.ndarray, q: float) -> float:
    if values.size == 0:
        return 0.0
    return float(np.percentile(values, q))


def _face_stats(world, uvs, loop_verts, loop_start, loop_total, faces, texture_size: float) -> dict[str, Any]:
    stretches = []
    angles = []
    densities = []
    areas = []
    for face_index in faces:
        start = int(loop_start[int(face_index)])
        count = int(loop_total[int(face_index)])
        if count < 3:
            continue
        loops = list(range(start, start + count))
        pts = world[loop_verts[loops]]
        uv = uvs[loops]
        world_area = _world_face_area(pts)
        uv_area = abs(_poly_area(uv))
        if world_area <= 1e-12 or uv_area <= 1e-12:
            stretches.append(0.0)
            areas.append(world_area)
            continue
        areas.append(world_area)
        stretches.append(uv_area / world_area)
        densities.append(texture_size * math.sqrt(uv_area / world_area))
        angles.append(_angle_distortion(pts, uv))
    stretch_arr = np.asarray(stretches, dtype=np.float64)
    positive = stretch_arr[stretch_arr > 0.0]
    median_stretch = float(np.median(positive)) if positive.size else 0.0
    # A collapsed pole or seam face keeps a tiny UV area, not always a zero area.
    if median_stretch > 0.0:
        pinched = int(np.count_nonzero(stretch_arr < median_stretch * 0.05))
    else:
        pinched = int(stretch_arr.size)
    if median_stretch > 0.0 and positive.size:
        relative = positive / median_stretch
    else:
        relative = positive
    density_arr = np.asarray(densities, dtype=np.float64)
    angle_arr = np.asarray(angles, dtype=np.float64)
    return {
        "faces": int(len(faces)),
        "pinched_faces": pinched,
        "stretch": {
            "median": median_stretch,
            "p95_over_median": float(np.percentile(relative, 95)) if relative.size else 0.0,
            "max_over_median": float(relative.max()) if relative.size else 0.0,
        },
        "angle_distortion_deg": {
            "median": float(np.median(angle_arr)) if angle_arr.size else 0.0,
            "p95": float(np.percentile(angle_arr, 95)) if angle_arr.size else 0.0,
            "max": float(angle_arr.max()) if angle_arr.size else 0.0,
        },
        "density": {
            "median": _percentile(density_arr, 50),
            "p15": _percentile(density_arr, 15),
            "p85": _percentile(density_arr, 85),
        },
    }


def _poly_area(uv: np.ndarray) -> float:
    x = uv[:, 0]
    y = uv[:, 1]
    return 0.5 * float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1)))


def _angle_distortion(points: np.ndarray, uv: np.ndarray) -> float:
    """Mean absolute corner-angle difference between the 3D face and its UV, in degrees."""
    count = len(points)
    total = 0.0
    used = 0
    for index in range(count):
        prev_p = points[(index - 1) % count] - points[index]
        next_p = points[(index + 1) % count] - points[index]
        prev_u = uv[(index - 1) % count] - uv[index]
        next_u = uv[(index + 1) % count] - uv[index]
        a3 = _angle(prev_p, next_p)
        a2 = _angle(prev_u, next_u)
        if a3 is None or a2 is None:
            continue
        total += abs(a3 - a2)
        used += 1
    if used == 0:
        return 0.0
    return math.degrees(total / used)


def _angle(a: np.ndarray, b: np.ndarray) -> float | None:
    na = float(np.linalg.norm(a))
    nb = float(np.linalg.norm(b))
    if na <= 1e-12 or nb <= 1e-12:
        return None
    cosine = float(np.clip(np.dot(a, b) / (na * nb), -1.0, 1.0))
    return math.acos(cosine)


def _snapshot_materials(obj) -> list:
    return [slot.material for slot in obj.material_slots]


def _snapshot_render(scene) -> dict[str, Any]:
    render = scene.render
    return {
        "engine": scene.render.engine,
        "resolution_x": render.resolution_x,
        "resolution_y": render.resolution_y,
        "filepath": render.filepath,
        "film_transparent": render.film_transparent,
    }


def uv_qa_object(
    obj,
    *,
    regions: list[dict[str, Any]] | None = None,
    output_path: str | None = None,
    texture_size: float = 1024.0,
    cell_px: int = 96,
    samples: int = 2,
) -> dict[str, Any]:
    size = _require_positive("texture_size", texture_size)
    if isinstance(cell_px, bool) or not isinstance(cell_px, int) or cell_px < 16:
        raise ValueError("cell_px must be an integer >= 16")
    if isinstance(samples, bool) or not isinstance(samples, int) or samples < 1:
        raise ValueError("samples must be an integer >= 1")
    mesh = obj.data
    if not mesh.uv_layers:
        raise ValueError(f"mesh {obj.name!r} has no UV map")
    import blinder
    from .render import contact_sheet

    scene = blinder.context.scene
    materials_before = _snapshot_materials(obj)
    render_before = _snapshot_render(scene)
    local, loop_verts, loop_start, loop_total = _mesh_arrays(mesh)
    world = _world_vertices(obj, local)
    layer = mesh.uv_layers.active
    uvs = _uv_array(layer, len(mesh.loops))
    if regions is None:
        region_specs = [{"name": "mesh", "label": "mesh", "faces": list(range(len(loop_start)))}]
    else:
        region_specs = []
        for index, item in enumerate(regions):
            if not isinstance(item, dict) or "faces" not in item:
                raise ValueError(f"regions[{index}] must include faces")
            region_specs.append({
                "name": str(item.get("name") or item.get("label") or f"region_{index}"),
                "label": str(item.get("label") or item.get("name") or f"region_{index}"),
                "faces": list(item["faces"]),
            })
    stats = []
    for region in region_specs:
        stats.append({
            "name": region["name"],
            "label": region["label"],
            **_face_stats(world, uvs, loop_verts, loop_start, loop_total, region["faces"], size),
        })
    sheet_path = output_path or os.path.join("/tmp", f"blinder_uv_qa_{obj.name}.png")
    sheet = contact_sheet(
        items=[obj.name],
        views=list(_VIEWS),
        layout={"columns": 3, "cell_px": [cell_px, cell_px], "gap_px": 4, "margin_px": 4},
        shading={"mode": "uv_checker"},
        samples=samples,
        output={"path": sheet_path},
    )
    materials_after = _snapshot_materials(obj)
    render_after = _snapshot_render(scene)
    if materials_after != materials_before:
        raise RuntimeError("UV QA left the object materials changed")
    if render_after != render_before:
        raise RuntimeError("UV QA left render settings changed")
    if not sheet.get("ok"):
        raise RuntimeError(f"contact sheet failed: {sheet}")
    path = (sheet.get("paths") or {}).get("sheet") or sheet_path
    return {
        "object": obj.name,
        "uv_layer": layer.name,
        "views": [view["name"] for view in _VIEWS],
        "sheet": path,
        "sheet_ok": bool(sheet.get("ok")),
        "regions": stats,
        "materials_unchanged": True,
        "render_settings_unchanged": True,
    }


def uv_qa(
    object: str,
    *,
    regions: list[dict[str, Any]] | None = None,
    output_path: str | None = None,
    texture_size: float = 1024.0,
    cell_px: int = 96,
    samples: int = 2,
    request_id: str | None = None,
) -> dict[str, Any]:
    """MCP entry for ``blinder_uv_qa``."""
    import blinder

    obj = blinder.data.objects.get(str(object))
    if obj is None or obj.type != "MESH":
        raise ValueError(f"mesh {object!r} was not found")
    report = uv_qa_object(
        obj,
        regions=regions,
        output_path=output_path,
        texture_size=texture_size,
        cell_px=cell_px,
        samples=samples,
    )
    result = {"ok": True, **report}
    if request_id is not None:
        result["request_id"] = request_id
    return result
