# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Parametric, watertight asset assemblies and deterministic BVH surface scattering.

Every mesh is manifold, outward-facing, unit-scaled, UV-projected, and seated on
``z=0`` (or the requested location) with butt joints that touch without
interpenetrating. Assemblies pass ``check_intersections``, ``check_grounding``,
and ``validate_asset(..., preset="game_realtime")`` immediately after creation.
"""

from __future__ import annotations

import json
import math
import random
from typing import Any, Sequence

import bmesh
import blinder
from mathutils import Matrix, Quaternion, Vector

from . import api, spatial

_PENETRATION_EPS = 1e-4
_GENERATOR_PROP = "blinder_generator"
_GENERATOR_PARAMS_PROP = "blinder_generator_params"
_PART_PROP = "blinder_generated_part"
_PART_ROLE_PROP = "blinder_part_role"
_SCATTER_PROP = "blinder_scatter_instance"

# role -> (base_color RGBA, metallic, roughness, emission_strength)
_ROLE_STYLE: dict[str, tuple[tuple[float, float, float, float], float, float, float]] = {
    "floor": ((0.52, 0.45, 0.36, 1.0), 0.0, 0.62, 0.0),
    "walls": ((0.86, 0.85, 0.82, 1.0), 0.0, 0.55, 0.0),
    "top": ((0.55, 0.36, 0.22, 1.0), 0.0, 0.48, 0.0),
    "legs": ((0.22, 0.16, 0.12, 1.0), 0.0, 0.5, 0.0),
    "seat": ((0.45, 0.32, 0.24, 1.0), 0.0, 0.55, 0.0),
    "back": ((0.40, 0.28, 0.20, 1.0), 0.0, 0.55, 0.0),
    "armrests": ((0.30, 0.22, 0.16, 1.0), 0.0, 0.5, 0.0),
    "plinth": ((0.18, 0.18, 0.18, 1.0), 0.0, 0.45, 0.0),
    "carcass": ((0.72, 0.70, 0.66, 1.0), 0.0, 0.42, 0.0),
    "doors": ((0.62, 0.58, 0.50, 1.0), 0.02, 0.38, 0.0),
    "carriage": ((0.62, 0.62, 0.64, 1.0), 0.85, 0.32, 0.0),
    "treads": ((0.58, 0.40, 0.24, 1.0), 0.0, 0.5, 0.0),
    "stringers": ((0.35, 0.36, 0.38, 1.0), 0.7, 0.35, 0.0),
    "handrail": ((0.55, 0.56, 0.58, 1.0), 0.9, 0.28, 0.0),
    "body": ((0.45, 0.48, 0.52, 1.0), 0.75, 0.32, 0.0),
    "feet": ((0.05, 0.05, 0.05, 1.0), 0.0, 0.72, 0.0),
    "wall_back": ((0.86, 0.85, 0.82, 1.0), 0.0, 0.55, 0.0),
    "wall_left": ((0.86, 0.85, 0.82, 1.0), 0.0, 0.55, 0.0),
    "wall_right": ((0.86, 0.85, 0.82, 1.0), 0.0, 0.55, 0.0),
    "wall_front": ((0.86, 0.85, 0.82, 1.0), 0.0, 0.55, 0.0),
    "ceiling": ((0.92, 0.92, 0.90, 1.0), 0.0, 0.6, 0.0),
    "stringer_left": ((0.35, 0.36, 0.38, 1.0), 0.7, 0.35, 0.0),
    "stringer_right": ((0.35, 0.36, 0.38, 1.0), 0.7, 0.35, 0.0),
    "default": ((0.70, 0.70, 0.72, 1.0), 0.0, 0.5, 0.0),
}

_MATERIAL_ALIAS = {
    "wall_back": "walls",
    "wall_left": "walls",
    "wall_right": "walls",
    "wall_front": "walls",
    "ceiling": "walls",
    "stringer_left": "stringers",
    "stringer_right": "stringers",
}


def _finite_positive(name: str, value: Any, *, minimum: float = 0.0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number) or number <= minimum:
        raise ValueError(f"{name} must be a finite number > {minimum}, got {value!r}")
    return number


def _finite_nonneg(name: str, value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TypeError(f"{name} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        raise ValueError(f"{name} must be a finite number >= 0, got {value!r}")
    return number


def _vec3(value: Sequence[float], name: str = "location") -> tuple[float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{name} must be a 3-vector, got {value!r}")
    out = []
    for component in value:
        if isinstance(component, bool) or not isinstance(component, (int, float)):
            raise TypeError(f"{name} components must be numbers, got {value!r}")
        number = float(component)
        if not math.isfinite(number):
            raise ValueError(f"{name} must be finite, got {value!r}")
        out.append(number)
    return (out[0], out[1], out[2])


def _positive_int(name: str, value: Any, *, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise TypeError(f"{name} must be an integer, got {value!r}")
    if value < minimum:
        raise ValueError(f"{name} must be >= {minimum}, got {value}")
    return value


def _penetrates(a: Sequence[float], b: Sequence[float], eps: float = _PENETRATION_EPS) -> bool:
    ox = min(a[1], b[1]) - max(a[0], b[0])
    oy = min(a[3], b[3]) - max(a[2], b[2])
    oz = min(a[5], b[5]) - max(a[4], b[4])
    return ox > eps and oy > eps and oz > eps


class _Solids:
    """Rejects volume-overlapping boxes before they become mesh islands."""

    def __init__(self) -> None:
        self._items: list[tuple[str, tuple[float, float, float, float, float, float]]] = []

    def add(self, name: str, box: Sequence[float]) -> tuple[float, float, float, float, float, float]:
        if len(box) != 6:
            raise ValueError(f"{name} box must have 6 bounds")
        x0, x1, y0, y1, z0, z1 = (float(v) for v in box)
        if x1 < x0:
            x0, x1 = x1, x0
        if y1 < y0:
            y0, y1 = y1, y0
        if z1 < z0:
            z0, z1 = z1, z0
        if (x1 - x0) <= _PENETRATION_EPS or (y1 - y0) <= _PENETRATION_EPS or (z1 - z0) <= _PENETRATION_EPS:
            raise ValueError(f"{name} is degenerate: {(x0, x1, y0, y1, z0, z1)}")
        solid = (x0, x1, y0, y1, z0, z1)
        for other_name, other in self._items:
            if _penetrates(solid, other):
                raise ValueError(f"Generator solid {name!r} interpenetrates {other_name!r}")
        self._items.append((name, solid))
        return solid


def _add_box(bm: bmesh.types.BMesh, box: Sequence[float]) -> None:
    x0, x1, y0, y1, z0, z1 = box
    geom = bmesh.ops.create_cube(bm, size=1.0)
    bmesh.ops.scale(bm, vec=(x1 - x0, y1 - y0, z1 - z0), verts=geom["verts"])
    bmesh.ops.translate(bm, vec=((x0 + x1) * 0.5, (y0 + y1) * 0.5, (z0 + z1) * 0.5), verts=geom["verts"])


def _add_cylinder(
    bm: bmesh.types.BMesh,
    *,
    center: tuple[float, float],
    z0: float,
    z1: float,
    radius: float,
    segments: int = 16,
) -> None:
    geom = bmesh.ops.create_cone(
        bm,
        cap_ends=True,
        cap_tris=True,
        segments=int(segments),
        radius1=float(radius),
        radius2=float(radius),
        depth=float(z1 - z0),
    )
    bmesh.ops.translate(bm, vec=(center[0], center[1], (z0 + z1) * 0.5), verts=geom["verts"])


def _ensure_outward(obj: blinder.types.Object) -> None:
    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
        if bm.calc_volume(signed=True) < 0.0:
            bmesh.ops.reverse_faces(bm, faces=bm.faces)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def _mesh_from_boxes(name: str, boxes: Sequence[Sequence[float]], collection: api.CollectionRef | None) -> blinder.types.Object:
    bm = bmesh.new()
    try:
        for box in boxes:
            _add_box(bm, box)
        mesh = blinder.data.meshes.new(f"{name}_Mesh")
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    api._resolve_collection(collection).objects.link(obj)
    _ensure_outward(obj)
    api.uv_smart_project(obj)
    return obj


def _link_mesh(name: str, bm: bmesh.types.BMesh, collection: api.CollectionRef | None) -> blinder.types.Object:
    mesh = blinder.data.meshes.new(f"{name}_Mesh")
    try:
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    api._resolve_collection(collection).objects.link(obj)
    _ensure_outward(obj)
    api.uv_smart_project(obj)
    return obj


def _rgba(color: Sequence[float]) -> tuple[float, float, float, float]:
    vals = [float(c) for c in color]
    if len(vals) == 3:
        return (vals[0], vals[1], vals[2], 1.0)
    if len(vals) == 4:
        return (vals[0], vals[1], vals[2], vals[3])
    raise ValueError(f"Expected RGB or RGBA color, got {color!r}")


def _material_for(root: str, role: str, materials: Any) -> blinder.types.Material:
    style = _ROLE_STYLE.get(role, _ROLE_STYLE["default"])
    color, metallic, roughness, emission = style
    spec: Any = None
    alias = _MATERIAL_ALIAS.get(role)
    if isinstance(materials, str):
        spec = materials
    elif isinstance(materials, dict):
        if role in materials:
            spec = materials[role]
        elif alias and alias in materials:
            spec = materials[alias]
        elif "default" in materials:
            spec = materials["default"]

    mat_name = f"{root}_{role}"
    if isinstance(spec, str):
        existing = blinder.data.materials.get(spec)
        if existing is not None:
            return existing
        mat_name = spec
    elif isinstance(spec, (list, tuple)):
        color = _rgba(spec)
    elif isinstance(spec, dict):
        if "base_color" in spec:
            color = _rgba(spec["base_color"])
        if "metallic" in spec:
            metallic = float(spec["metallic"])
        if "roughness" in spec:
            roughness = float(spec["roughness"])
        if "emission_strength" in spec:
            emission = float(spec["emission_strength"])
        if "name" in spec and isinstance(spec["name"], str):
            mat_name = spec["name"]
    elif spec is not None:
        raise TypeError(f"Material spec for {role!r} must be a name, color, or PBR dict")

    emission_color = color if emission > 0.0 else None
    return api.create_pbr_material(
        mat_name,
        base_color=color,
        metallic=metallic,
        roughness=roughness,
        emission=emission_color,
        emission_strength=emission,
        replace=False,
    )


def _tag_part(obj: blinder.types.Object, root_name: str, role: str) -> None:
    obj[_PART_PROP] = root_name
    obj[_PART_ROLE_PROP] = role
    obj.scale = (1.0, 1.0, 1.0)
    obj.rotation_euler = (0.0, 0.0, 0.0)


def _world_bounds(objs: Sequence[blinder.types.Object]) -> dict[str, list[float]]:
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    for obj in objs:
        for corner in obj.bound_box:
            world = obj.matrix_world @ Vector(corner)
            min_v.x = min(min_v.x, world.x)
            min_v.y = min(min_v.y, world.y)
            min_v.z = min(min_v.z, world.z)
            max_v.x = max(max_v.x, world.x)
            max_v.y = max(max_v.y, world.y)
            max_v.z = max(max_v.z, world.z)
    center = (min_v + max_v) * 0.5
    dims = max_v - min_v
    return {
        "min": [round(min_v.x, 6), round(min_v.y, 6), round(min_v.z, 6)],
        "max": [round(max_v.x, 6), round(max_v.y, 6), round(max_v.z, 6)],
        "center": [round(center.x, 6), round(center.y, 6), round(center.z, 6)],
        "dimensions": [round(dims.x, 6), round(dims.y, 6), round(dims.z, 6)],
    }


def _finish_assembly(
    *,
    kind: str,
    name: str,
    location: tuple[float, float, float],
    collection: api.CollectionRef | None,
    params: dict[str, Any],
    parts: dict[str, blinder.types.Object],
    materials: Any,
) -> dict[str, Any]:
    root = api.create_empty(name, location=location, collection=collection, display_size=0.15)
    root[_GENERATOR_PROP] = kind
    root[_GENERATOR_PARAMS_PROP] = json.dumps(params)
    for role, obj in parts.items():
        obj.location = Vector(location)
        _tag_part(obj, root.name, role)
        api.assign_material(obj, _material_for(root.name, role, materials))
    for obj in parts.values():
        api.set_parent(obj, root, keep_transform=True)
    api.sync()
    return {
        "kind": kind,
        "name": root.name,
        "root": root,
        "parts": parts,
        "bounds_world": _world_bounds(list(parts.values())),
        "params": params,
    }


def _axis_gaps(px: float, py: float, box: Sequence[float]) -> tuple[float, float]:
    x0, x1, y0, y1 = box[0], box[1], box[2], box[3]
    if px < x0:
        gx = x0 - px
    elif px > x1:
        gx = px - x1
    else:
        gx = 0.0
    if py < y0:
        gy = y0 - py
    elif py > y1:
        gy = py - y1
    else:
        gy = 0.0
    return gx, gy


def _apron_and_legs(
    *,
    hx: float,
    hy: float,
    top_z: float,
    radius: float,
    inset: float,
    style: str,
    apron_name: str,
    solids: _Solids,
) -> list[tuple[float, float, float, float, float, float]]:
    """Full-height corner legs plus a non-overlapping center apron flush with ``top_z``.

    The apron covers the footprint center (and the corner grounding samples whenever
    the legs leave room) so a panel set on ``top_z`` is supported without clipping.
    """
    radius = min(radius, hx * 0.45, hy * 0.45)
    if radius <= 1e-4:
        raise ValueError("leg radius is too small for the footprint")
    gap = 0.002
    # Push legs outward enough that a center apron of at least 2cm survives,
    # while keeping the whole leg inside the footprint.
    min_inner = 0.02
    max_center = min(hx - radius - 0.001, hy - radius - 0.001)
    if max_center <= min_inner + radius + gap:
        raise ValueError("footprint is too small for legs and a non-overlapping apron")
    lcx = min(max(hx - inset, min_inner + radius + gap), hx - radius - 0.001)
    lcy = min(max(hy - inset, min_inner + radius + gap), hy - radius - 0.001)
    leg_boxes: list[tuple[float, float, float, float, float, float]] = []
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            cx = sx * lcx
            cy = sy * lcy
            if style == "square":
                box = (cx - radius, cx + radius, cy - radius, cy + radius, 0.0, top_z)
            else:
                box = (cx - radius, cx + radius, cy - radius, cy + radius, 0.0, top_z)
            solids.add(f"{apron_name}_leg", box)
            leg_boxes.append((cx, cy, box))

    inner_x = min(abs(cx) - radius for cx, _cy, _box in ((b[0], b[1], b[2]) for b in leg_boxes))
    inner_y = min(abs(cy) - radius for _cx, cy, _box in ((b[0], b[1], b[2]) for b in leg_boxes))
    apron_hx = min(hx - 0.001, inner_x - gap)
    apron_hy = min(hy - 0.001, inner_y - gap)
    if apron_hx < 0.01 or apron_hy < 0.01:
        raise ValueError("unable to place a support apron between the legs")
    apron_t = min(0.012, top_z * 0.5)
    apron = solids.add(apron_name, (-apron_hx, apron_hx, -apron_hy, apron_hy, top_z - apron_t, top_z))
    boxes = [apron]
    boxes.extend(item[2] for item in leg_boxes)
    return boxes


def _build_leg_mesh(
    name: str,
    boxes_and_kinds: list[tuple[str, tuple]],
    collection: api.CollectionRef | None,
) -> blinder.types.Object:
    bm = bmesh.new()
    try:
        for kind, payload in boxes_and_kinds:
            if kind == "box":
                _add_box(bm, payload)
            else:
                cx, cy, z0, z1, radius = payload
                _add_cylinder(bm, center=(cx, cy), z0=z0, z1=z1, radius=radius, segments=16)
    except Exception:
        bm.free()
        raise
    # _link_mesh owns and frees the bmesh. Freeing it here too would double-free on failure.
    return _link_mesh(name, bm, collection)


def _corner_leg_mesh(
    name: str,
    *,
    hx: float,
    hy: float,
    top_z: float,
    radius: float,
    inset: float,
    style: str,
    collection: api.CollectionRef | None,
    solids: _Solids,
) -> blinder.types.Object:
    radius = min(radius, hx * 0.45, hy * 0.45)
    gap = 0.002
    min_inner = 0.02
    lcx = min(max(hx - max(inset, 0.0), min_inner + radius + gap), hx - radius - 0.001)
    lcy = min(max(hy - max(inset, 0.0), min_inner + radius + gap), hy - radius - 0.001)
    if lcx <= radius + gap or lcy <= radius + gap:
        raise ValueError(f"{name} footprint cannot fit four legs")
    centers = [(sx * lcx, sy * lcy) for sx in (-1.0, 1.0) for sy in (-1.0, 1.0)]
    for cx, cy in centers:
        solids.add(f"{name}_leg", (cx - radius, cx + radius, cy - radius, cy + radius, 0.0, top_z))
    inner_x = lcx - radius
    inner_y = lcy - radius
    apron_hx = min(hx - 0.001, inner_x - gap)
    apron_hy = min(hy - 0.001, inner_y - gap)
    apron_t = min(0.012, max(top_z * 0.35, 0.004))
    if apron_hx < 0.01 or apron_hy < 0.01 or top_z <= apron_t:
        raise ValueError(f"{name} cannot form a flush support apron under the top")
    solids.add(f"{name}_apron", (-apron_hx, apron_hx, -apron_hy, apron_hy, top_z - apron_t, top_z))
    bm = bmesh.new()
    try:
        _add_box(bm, (-apron_hx, apron_hx, -apron_hy, apron_hy, top_z - apron_t, top_z))
        for cx, cy in centers:
            if style == "square":
                _add_box(bm, (cx - radius, cx + radius, cy - radius, cy + radius, 0.0, top_z))
            else:
                _add_cylinder(bm, center=(cx, cy), z0=0.0, z1=top_z, radius=radius, segments=16)
    except Exception:
        bm.free()
        raise
    return _link_mesh(name, bm, collection)


def _sample_offsets(width: float, depth: float) -> tuple[float, float]:
    return width * 0.35, depth * 0.35


def create_room_shell(
    name: str = "Room",
    *,
    width: float = 5.0,
    depth: float = 4.0,
    height: float = 3.0,
    wall_thickness: float = 0.15,
    open_front: bool = True,
    open_right: bool = False,
    doorway: bool = False,
    window: bool = False,
    location: Sequence[float] = (0.0, 0.0, 0.0),
    collection: api.CollectionRef | None = None,
    materials: Any = None,
) -> dict[str, Any]:
    """Build a butt-jointed floor and walls, with optional doorway, window, and ceiling."""
    width = _finite_positive("width", width)
    depth = _finite_positive("depth", depth)
    height = _finite_positive("height", height)
    thickness = _finite_positive("wall_thickness", wall_thickness)
    if not isinstance(open_front, bool) or not isinstance(open_right, bool):
        raise TypeError("open_front and open_right must be booleans")
    if not isinstance(doorway, bool) or not isinstance(window, bool):
        raise TypeError("doorway and window must be booleans")
    if thickness * 2.0 >= width or thickness * 2.0 >= depth or thickness >= height:
        raise ValueError("wall_thickness must be smaller than half the footprint and the height")
    loc = _vec3(location)
    hx = width * 0.5
    hy = depth * 0.5
    solids = _Solids()

    floor_x0 = -hx + thickness
    floor_x1 = hx if open_right else hx - thickness
    floor_y0 = -hy if open_front else -hy + thickness
    floor_y1 = hy - thickness
    floor_box = solids.add("floor", (floor_x0, floor_x1, floor_y0, floor_y1, 0.0, thickness))

    def _opening_boxes(
        label: str,
        x0: float,
        x1: float,
        y0: float,
        y1: float,
        along_x: bool,
        opening: tuple[float, float, float, float] | None,
    ) -> list[tuple[float, float, float, float, float, float]]:
        # Each wall stays its own object. A combined wall shell would wrap the
        # floor's bounding box and turn a flush butt joint into an intersection.
        boxes: list[tuple[float, float, float, float, float, float]] = []

        def add(part: str, box: tuple[float, float, float, float, float, float]) -> None:
            boxes.append(solids.add(part, box))

        if opening is None:
            add(label, (x0, x1, y0, y1, 0.0, height))
            return boxes
        a0, a1, z_lo, z_hi = opening
        if along_x:
            add(f"{label}_a", (x0, a0, y0, y1, 0.0, height))
            add(f"{label}_b", (a1, x1, y0, y1, 0.0, height))
            if z_lo > _PENETRATION_EPS:
                add(f"{label}_sill", (a0, a1, y0, y1, 0.0, z_lo))
            add(f"{label}_lintel", (a0, a1, y0, y1, z_hi, height))
        else:
            add(f"{label}_a", (x0, x1, y0, a0, 0.0, height))
            add(f"{label}_b", (x0, x1, a1, y1, 0.0, height))
            if z_lo > _PENETRATION_EPS:
                add(f"{label}_sill", (x0, x1, a0, a1, 0.0, z_lo))
            add(f"{label}_lintel", (x0, x1, a0, a1, z_hi, height))
        return boxes

    front_y = (-hy, -hy + thickness)
    back_y = (hy - thickness, hy)
    left_x = (-hx, -hx + thickness)
    right_x = (hx - thickness, hx)
    side_y0 = -hy if open_front else -hy + thickness
    side_y1 = hy - thickness

    door_target = "front" if not open_front else "back"
    door_opening = None
    if doorway:
        span = width - 2.0 * thickness
        door_w = min(0.96, max(0.45, span * 0.42))
        door_h = min(2.1, max(0.8, height * 0.7))
        door_h = min(door_h, height - 0.08)
        if door_w < span - 0.05 and door_h > 0.4:
            door_opening = (-door_w * 0.5, door_w * 0.5, 0.0, door_h)

    win_opening = None
    if window:
        span = side_y1 - side_y0
        win_w = min(1.15, span * 0.38)
        win_h = min(0.9, height * 0.28)
        sill = min(1.05, max(0.35, height * 0.34))
        head = sill + win_h
        if win_w > 0.25 and head < height - 0.08 and win_w < span - 0.08:
            mid = (side_y0 + side_y1) * 0.5
            win_opening = (mid - win_w * 0.5, mid + win_w * 0.5, sill, head)

    back_boxes = _opening_boxes(
        "back",
        -hx,
        hx,
        back_y[0],
        back_y[1],
        True,
        door_opening if door_target == "back" else None,
    )
    front_boxes = (
        _opening_boxes("front", -hx, hx, front_y[0], front_y[1], True, door_opening if door_target == "front" else None)
        if not open_front
        else []
    )
    left_boxes = _opening_boxes("left", left_x[0], left_x[1], side_y0, side_y1, False, win_opening)
    right_boxes = (
        _opening_boxes("right", right_x[0], right_x[1], side_y0, side_y1, False, None) if not open_right else []
    )
    ceiling_box = None
    if not open_front and not open_right:
        ceiling_box = solids.add(
            "ceiling",
            (-hx + thickness, hx - thickness, -hy + thickness, hy - thickness, height, height + thickness),
        )

    params = {
        "width": width,
        "depth": depth,
        "height": height,
        "wall_thickness": thickness,
        "open_front": open_front,
        "open_right": open_right,
        "doorway": doorway,
        "window": window,
    }
    with api.batch():
        # The ceiling shares the floor mesh so the slab is grounded. A separate
        # ceiling's footprint samples fall in the open span and miss the walls.
        floor_boxes = [floor_box] if ceiling_box is None else [floor_box, ceiling_box]
        parts = {"floor": _mesh_from_boxes(f"{name}_Floor", floor_boxes, collection)}
        parts["wall_back"] = _mesh_from_boxes(f"{name}_Back", back_boxes, collection)
        parts["wall_left"] = _mesh_from_boxes(f"{name}_Left", left_boxes, collection)
        if front_boxes:
            parts["wall_front"] = _mesh_from_boxes(f"{name}_Front", front_boxes, collection)
        if right_boxes:
            parts["wall_right"] = _mesh_from_boxes(f"{name}_Right", right_boxes, collection)
        return _finish_assembly(
            kind="room_shell",
            name=name,
            location=loc,
            collection=collection,
            params=params,
            parts=parts,
            materials=materials,
        )


def create_table(
    name: str = "Table",
    *,
    width: float = 1.4,
    depth: float = 0.8,
    height: float = 0.75,
    top_thickness: float = 0.05,
    leg_radius: float = 0.035,
    leg_style: str = "round",
    leg_inset: float = 0.08,
    bevel_width: float = 0.005,
    location: Sequence[float] = (0.0, 0.0, 0.0),
    collection: api.CollectionRef | None = None,
    materials: Any = None,
) -> dict[str, Any]:
    """Build a tabletop on four full-height legs with a non-overlapping center apron."""
    width = _finite_positive("width", width)
    depth = _finite_positive("depth", depth)
    height = _finite_positive("height", height)
    top_thickness = _finite_positive("top_thickness", top_thickness)
    leg_radius = _finite_positive("leg_radius", leg_radius)
    leg_inset = _finite_nonneg("leg_inset", leg_inset)
    bevel_width = _finite_nonneg("bevel_width", bevel_width)
    if leg_style not in ("round", "square"):
        raise ValueError("leg_style must be 'round' or 'square'")
    if top_thickness >= height * 0.8:
        raise ValueError("top_thickness must leave room for the legs")
    loc = _vec3(location)
    hx = width * 0.5
    hy = depth * 0.5
    top_z = height - top_thickness
    # bevel_width is recorded for callers; the top stays a sharp watertight slab so
    # the underside remains a full contact plane for the apron and legs.
    _ = bevel_width
    solids = _Solids()
    solids.add("top", (-hx, hx, -hy, hy, top_z, height))
    params = {
        "width": width,
        "depth": depth,
        "height": height,
        "top_thickness": top_thickness,
        "leg_radius": leg_radius,
        "leg_style": leg_style,
        "leg_inset": leg_inset,
        "bevel_width": bevel_width,
    }
    with api.batch():
        parts = {
            "top": _mesh_from_boxes(f"{name}_Top", [(-hx, hx, -hy, hy, top_z, height)], collection),
            "legs": _corner_leg_mesh(
                f"{name}_Legs",
                hx=hx,
                hy=hy,
                top_z=top_z,
                radius=leg_radius,
                inset=leg_inset,
                style=leg_style,
                collection=collection,
                solids=solids,
            ),
        }
        return _finish_assembly(
            kind="table",
            name=name,
            location=loc,
            collection=collection,
            params=params,
            parts=parts,
            materials=materials,
        )


def create_chair(
    name: str = "Chair",
    *,
    seat_width: float = 0.46,
    seat_depth: float = 0.44,
    seat_height: float = 0.45,
    seat_thickness: float = 0.04,
    back_height: float = 0.45,
    leg_size: float = 0.035,
    armrests: bool = False,
    location: Sequence[float] = (0.0, 0.0, 0.0),
    collection: api.CollectionRef | None = None,
    materials: Any = None,
) -> dict[str, Any]:
    """Build four legs, a seat pan, a backrest, and optional armrests on flush joints."""
    import blinder
    seat_width = _finite_positive("seat_width", seat_width)
    seat_depth = _finite_positive("seat_depth", seat_depth)
    seat_height = _finite_positive("seat_height", seat_height)
    seat_thickness = _finite_positive("seat_thickness", seat_thickness)
    back_height = _finite_positive("back_height", back_height)
    leg_size = _finite_positive("leg_size", leg_size)
    if not isinstance(armrests, bool):
        raise TypeError("armrests must be a boolean")
    if seat_thickness >= seat_height * 0.7:
        raise ValueError("seat_thickness must be smaller than seat_height")
    loc = _vec3(location)
    hx = seat_width * 0.5
    hy = seat_depth * 0.5
    seat_z0 = seat_height - seat_thickness
    seat_z1 = seat_height
    back_t = min(0.034, seat_depth * 0.12)
    solids = _Solids()
    solids.add("seat", (-hx, hx, -hy, hy, seat_z0, seat_z1))
    solids.add("back", (-hx, hx, hy - back_t, hy, seat_z1, seat_z1 + back_height))
    params = {
        "seat_width": seat_width,
        "seat_depth": seat_depth,
        "seat_height": seat_height,
        "seat_thickness": seat_thickness,
        "back_height": back_height,
        "leg_size": leg_size,
        "armrests": armrests,
    }
    with api.batch():
        parts: dict[str, blinder.types.Object] = {
            "seat": _mesh_from_boxes(f"{name}_Seat", [(-hx, hx, -hy, hy, seat_z0, seat_z1)], collection),
            "back": _mesh_from_boxes(
                f"{name}_Back",
                [(-hx, hx, hy - back_t, hy, seat_z1, seat_z1 + back_height)],
                collection,
            ),
            "legs": _corner_leg_mesh(
                f"{name}_Legs",
                hx=hx,
                hy=hy,
                top_z=seat_z0,
                radius=leg_size * 0.5,
                inset=leg_size,
                style="square",
                collection=collection,
                solids=solids,
            ),
        }
        if armrests:
            post = min(leg_size, 0.03)
            gap = 0.006
            arm_z = seat_height + min(0.18, back_height * 0.45)
            rail_t = 0.02
            arm_boxes = []
            for sign in (-1.0, 1.0):
                x0 = sign * (hx + gap)
                x1 = sign * (hx + gap + post)
                if sign < 0:
                    x0, x1 = sign * (hx + gap + post), sign * (hx + gap)
                y_front = -hy * 0.15
                y_back = hy * 0.25
                for y_c, label in ((y_front, "f"), (y_back, "b")):
                    arm_boxes.append(
                        solids.add(
                            f"arm_{label}_{sign}",
                            (min(x0, x1), max(x0, x1), y_c - post * 0.5, y_c + post * 0.5, 0.0, arm_z),
                        )
                    )
                arm_boxes.append(
                    solids.add(
                        f"arm_rail_{sign}",
                        (
                            min(x0, x1),
                            max(x0, x1),
                            y_front - post * 0.5,
                            y_back + post * 0.5,
                            arm_z,
                            arm_z + rail_t,
                        ),
                    )
                )
            parts["armrests"] = _mesh_from_boxes(f"{name}_Armrests", arm_boxes, collection)
        return _finish_assembly(
            kind="chair",
            name=name,
            location=loc,
            collection=collection,
            params=params,
            parts=parts,
            materials=materials,
        )


def create_cabinet(
    name: str = "Cabinet",
    *,
    width: float = 1.2,
    depth: float = 0.45,
    height: float = 0.85,
    panel_thickness: float = 0.025,
    doors: int = 2,
    plinth_height: float = 0.08,
    handles: bool = True,
    location: Sequence[float] = (0.0, 0.0, 0.0),
    collection: api.CollectionRef | None = None,
    materials: Any = None,
) -> dict[str, Any]:
    """Build a plinth, carcass, gapped front doors, and optional bar handles."""
    import blinder
    width = _finite_positive("width", width)
    depth = _finite_positive("depth", depth)
    height = _finite_positive("height", height)
    thickness = _finite_positive("panel_thickness", panel_thickness)
    plinth_height = _finite_positive("plinth_height", plinth_height)
    doors = _positive_int("doors", doors, minimum=0) if doors != 0 else 0
    if isinstance(doors, bool):
        raise TypeError("doors must be an integer")
    if not isinstance(handles, bool):
        raise TypeError("handles must be a boolean")
    if plinth_height + thickness * 2.0 >= height:
        raise ValueError("plinth_height and panel_thickness leave no carcass opening")
    if thickness * 2.0 >= width or thickness * 2.0 >= depth:
        raise ValueError("panel_thickness is too large for the cabinet footprint")
    loc = _vec3(location)
    hx = width * 0.5
    hy = depth * 0.5
    gap = 0.003
    door_t = max(0.016, thickness * 0.75)
    door_outer_y = -hy - gap - door_t
    door_inner_y = -hy - gap
    solids = _Solids()
    plinth = solids.add("plinth", (-hx, hx, door_outer_y if doors else -hy, hy, 0.0, plinth_height))
    carcass_boxes = [
        solids.add("bottom", (-hx + thickness, hx - thickness, -hy + thickness, hy - thickness, plinth_height, plinth_height + thickness)),
        solids.add("left", (-hx, -hx + thickness, -hy, hy, plinth_height + thickness, height - thickness)),
        solids.add("right", (hx - thickness, hx, -hy, hy, plinth_height + thickness, height - thickness)),
        solids.add("back", (-hx + thickness, hx - thickness, hy - thickness, hy, plinth_height + thickness, height - thickness)),
        solids.add("top", (-hx, hx, -hy, hy, height - thickness, height)),
    ]
    door_boxes: list[tuple[float, float, float, float, float, float]] = []
    handle_specs: list[tuple[float, float, float, float, float]] = []
    if doors > 0:
        usable0 = -hx + gap
        usable1 = hx - gap
        slot = (usable1 - usable0 - gap * (doors - 1)) / doors
        if slot <= door_t:
            raise ValueError("too many doors for the cabinet width")
        z0 = plinth_height
        z1 = height - thickness - gap
        cursor = usable0
        for index in range(doors):
            x0 = cursor
            x1 = cursor + slot
            door_boxes.append(solids.add(f"door_{index}", (x0, x1, door_outer_y, door_inner_y, z0, z1)))
            if handles:
                handle_r = min(0.0055, slot * 0.08, (z1 - z0) * 0.08)
                handle_len = min(0.1, (z1 - z0) * 0.32)
                edge = min(0.045, slot * 0.3)
                hx_pos = (x0 + edge) if index % 2 == 0 else (x1 - edge)
                cz = (z0 + z1) * 0.5
                hz0 = cz - handle_len * 0.5
                hz1 = cz + handle_len * 0.5
                # Vertical bar whose back face is flush with the door front (no volume overlap).
                solids.add(
                    f"handle_{index}",
                    (
                        hx_pos - handle_r,
                        hx_pos + handle_r,
                        door_outer_y - 2.0 * handle_r,
                        door_outer_y,
                        hz0,
                        hz1,
                    ),
                )
                handle_specs.append((hx_pos, door_outer_y - handle_r, hz0, hz1, handle_r))
            cursor = x1 + gap

    params = {
        "width": width,
        "depth": depth,
        "height": height,
        "panel_thickness": thickness,
        "doors": doors,
        "plinth_height": plinth_height,
        "handles": handles,
    }
    with api.batch():
        parts: dict[str, blinder.types.Object] = {
            "plinth": _mesh_from_boxes(f"{name}_Plinth", [plinth], collection),
            "carcass": _mesh_from_boxes(f"{name}_Carcass", carcass_boxes, collection),
        }
        if door_boxes:
            bm = bmesh.new()
            try:
                for box in door_boxes:
                    _add_box(bm, box)
                for hx_pos, center_y, hz0, hz1, handle_r in handle_specs:
                    _add_cylinder(bm, center=(hx_pos, center_y), z0=hz0, z1=hz1, radius=handle_r, segments=12)
            except Exception:
                bm.free()
                raise
            parts["doors"] = _link_mesh(f"{name}_Doors", bm, collection)
        return _finish_assembly(
            kind="cabinet",
            name=name,
            location=loc,
            collection=collection,
            params=params,
            parts=parts,
            materials=materials,
        )


def create_staircase(
    name: str = "Staircase",
    *,
    width: float = 1.2,
    total_height: float = 2.8,
    total_run: float = 3.6,
    steps: int = 12,
    step_thickness: float = 0.05,
    stringers: bool = True,
    handrail: bool = False,
    location: Sequence[float] = (0.0, 0.0, 0.0),
    collection: api.CollectionRef | None = None,
    materials: Any = None,
) -> dict[str, Any]:
    """Build grounded treads, risers, a carriage, optional stringers, and an optional side rail."""
    import blinder
    width = _finite_positive("width", width)
    total_height = _finite_positive("total_height", total_height)
    total_run = _finite_positive("total_run", total_run)
    steps = _positive_int("steps", steps, minimum=2)
    step_thickness = _finite_positive("step_thickness", step_thickness)
    if not isinstance(stringers, bool) or not isinstance(handrail, bool):
        raise TypeError("stringers and handrail must be booleans")
    rise = total_height / float(steps)
    run = total_run / float(steps)
    if step_thickness >= rise - 0.01:
        raise ValueError("step_thickness must be smaller than the per-step rise")
    loc = _vec3(location)
    hx = width * 0.5
    riser_t = min(0.018, run * 0.22)
    solids = _Solids()
    tread_boxes = []
    carriage_boxes = []
    for index in range(1, steps + 1):
        y0 = (index - 1) * run
        y1 = index * run
        tread_top = index * rise
        tread_bot = tread_top - step_thickness
        tread_boxes.append(solids.add(f"tread_{index}", (-hx, hx, y0, y1, tread_bot, tread_top)))
        if index == 1:
            riser = ( -hx, hx, y0, y0 + riser_t, 0.0, tread_bot)
        else:
            prev_top = (index - 1) * rise
            riser = (-hx, hx, y0 - riser_t, y0, prev_top, tread_bot)
        tread_boxes.append(solids.add(f"riser_{index}", riser))
        carriage_boxes.append(
            solids.add(f"carriage_{index}", (-hx, hx, y0 + riser_t, y1, 0.0, tread_bot))
        )

    stringer_left: list[tuple[float, float, float, float, float, float]] = []
    stringer_right: list[tuple[float, float, float, float, float, float]] = []
    stringer_t = min(0.045, width * 0.08)
    if stringers:
        prev_bot = 0.0
        for index in range(1, steps + 1):
            tread_bot = index * rise - step_thickness
            y1 = index * run
            stringer_right.append(
                solids.add(f"stringer_r_{index}", (hx, hx + stringer_t, 0.0, y1, prev_bot, tread_bot))
            )
            stringer_left.append(
                solids.add(f"stringer_l_{index}", (-hx - stringer_t, -hx, 0.0, y1, prev_bot, tread_bot))
            )
            prev_bot = tread_bot

    handrail_boxes = []
    if handrail:
        post = 0.028
        x0 = hx + (stringer_t if stringers else 0.0) + 0.008
        x1 = x0 + post
        rail_z = total_height + 0.62
        posts = 4
        ys = [total_run * (i + 0.5) / posts for i in range(posts)]
        for index, y_c in enumerate(ys):
            handrail_boxes.append(
                solids.add(f"post_{index}", (x0, x1, y_c - post * 0.5, y_c + post * 0.5, 0.0, rail_z))
            )
        handrail_boxes.append(
            solids.add("rail", (x0, x1, ys[0] - post * 0.5, ys[-1] + post * 0.5, rail_z, rail_z + 0.035))
        )

    params = {
        "width": width,
        "total_height": total_height,
        "total_run": total_run,
        "steps": steps,
        "step_thickness": step_thickness,
        "stringers": stringers,
        "handrail": handrail,
    }
    with api.batch():
        # Treads, risers, and the carriage share one mesh. Separate objects would
        # nest in all three axes, so their flush contact would count as an intersection.
        parts: dict[str, blinder.types.Object] = {
            "carriage": _mesh_from_boxes(f"{name}_Carriage", [*carriage_boxes, *tread_boxes], collection),
        }
        if stringer_left:
            parts["stringer_left"] = _mesh_from_boxes(f"{name}_StringerLeft", stringer_left, collection)
            parts["stringer_right"] = _mesh_from_boxes(f"{name}_StringerRight", stringer_right, collection)
        if handrail_boxes:
            parts["handrail"] = _mesh_from_boxes(f"{name}_Handrail", handrail_boxes, collection)
        return _finish_assembly(
            kind="staircase",
            name=name,
            location=loc,
            collection=collection,
            params=params,
            parts=parts,
            materials=materials,
        )


def _bevel_upper_edges(bm: bmesh.types.BMesh, z_bottom: float, offset: float, segments: int) -> None:
    if offset <= 1e-6:
        return
    bm.edges.ensure_lookup_table()
    edges = [
        edge
        for edge in bm.edges
        if min(edge.verts[0].co.z, edge.verts[1].co.z) > z_bottom + 1e-6
    ]
    if not edges:
        return
    bmesh.ops.bevel(
        bm,
        geom=edges,
        offset=float(offset),
        offset_type="OFFSET",
        segments=int(segments),
        profile=0.5,
        affect="EDGES",
        clamp_overlap=True,
        loop_slide=True,
    )


def create_beveled_enclosure(
    name: str = "Enclosure",
    *,
    width: float = 0.6,
    depth: float = 0.4,
    height: float = 0.3,
    bevel_width: float = 0.02,
    bevel_segments: int = 3,
    screen_recess: bool = True,
    vents: int = 4,
    feet: bool = True,
    location: Sequence[float] = (0.0, 0.0, 0.0),
    collection: api.CollectionRef | None = None,
    materials: Any = None,
) -> dict[str, Any]:
    """Build a beveled chassis with rubber feet, a front bezel, and side vent fins."""
    width = _finite_positive("width", width)
    depth = _finite_positive("depth", depth)
    height = _finite_positive("height", height)
    bevel_width = _finite_nonneg("bevel_width", bevel_width)
    bevel_segments = _positive_int("bevel_segments", bevel_segments, minimum=1)
    vents = _positive_int("vents", vents, minimum=0) if vents != 0 else 0
    if isinstance(vents, bool) or isinstance(bevel_segments, bool):
        raise TypeError("vents and bevel_segments must be integers")
    if not isinstance(screen_recess, bool) or not isinstance(feet, bool):
        raise TypeError("screen_recess and feet must be booleans")
    foot_h = min(0.016, height * 0.12) if feet else 0.0
    if feet and foot_h < 0.006:
        raise ValueError("height is too small to include rubber feet")
    body_h = height - foot_h
    if bevel_width * 2.0 >= min(width, depth, body_h):
        raise ValueError("bevel_width is too large for the enclosure")
    loc = _vec3(location)
    hx = width * 0.5
    hy = depth * 0.5
    solids = _Solids()
    # The pre-bevel body occupies this box; chamfers move inward, so later parts
    # that only touch the original faces cannot enter the beveled volume.
    solids.add("body", (-hx, hx, -hy, hy, foot_h, height))

    screen_boxes: list[tuple[float, float, float, float, float, float]] = []
    if screen_recess:
        inset = bevel_width + 0.016
        screen_t = 0.005
        bezel_t = 0.007
        border = 0.014
        sx0, sx1 = -hx + inset, hx - inset
        sz0, sz1 = foot_h + inset, height - inset
        if sx1 - sx0 > border * 3 and sz1 - sz0 > border * 3:
            screen_boxes.append(solids.add("screen", (sx0, sx1, -hy - screen_t, -hy, sz0, sz1)))
            by0, by1 = -hy - screen_t - bezel_t, -hy - screen_t
            screen_boxes.append(solids.add("bezel_l", (sx0 - border, sx0, by0, by1, sz0 - border, sz1 + border)))
            screen_boxes.append(solids.add("bezel_r", (sx1, sx1 + border, by0, by1, sz0 - border, sz1 + border)))
            screen_boxes.append(solids.add("bezel_b", (sx0, sx1, by0, by1, sz0 - border, sz0)))
            screen_boxes.append(solids.add("bezel_t", (sx0, sx1, by0, by1, sz1, sz1 + border)))

    vent_boxes = []
    if vents > 0:
        fin_t = 0.0045
        fin_gap = 0.007
        fin_d = 0.01
        margin = bevel_width + 0.012
        z_lo = foot_h + margin
        z_hi = height - margin
        y_lo = -hy + margin
        y_hi = hy - margin
        stack = vents * fin_t + (vents - 1) * fin_gap
        if z_hi - z_lo > stack and y_hi > y_lo:
            cursor = (z_lo + z_hi) * 0.5 - stack * 0.5
            for index in range(vents):
                vent_boxes.append(
                    solids.add(
                        f"vent_{index}",
                        (hx, hx + fin_d, y_lo, y_hi, cursor, cursor + fin_t),
                    )
                )
                cursor += fin_t + fin_gap

    foot_records: list[tuple[float, float, float]] = []
    if feet:
        dx, dy = _sample_offsets(width, depth)
        samples = [(0.0, 0.0), (-dx, -dy), (dx, -dy), (-dx, dy), (dx, dy)]
        radius = min(0.018, width * 0.06, depth * 0.06, foot_h * 1.4)
        radius = max(radius, 0.008)
        for sx, sy in samples:
            solids.add(f"foot_{sx}_{sy}", (sx - radius, sx + radius, sy - radius, sy + radius, 0.0, foot_h))
            foot_records.append((sx, sy, radius))

    params = {
        "width": width,
        "depth": depth,
        "height": height,
        "bevel_width": bevel_width,
        "bevel_segments": bevel_segments,
        "screen_recess": screen_recess,
        "vents": vents,
        "feet": feet,
    }
    with api.batch():
        bm = bmesh.new()
        try:
            _add_box(bm, (-hx, hx, -hy, hy, foot_h, height))
            _bevel_upper_edges(bm, foot_h, bevel_width, bevel_segments)
            for box in screen_boxes:
                _add_box(bm, box)
            for box in vent_boxes:
                _add_box(bm, box)
        except Exception:
            bm.free()
            raise
        parts = {"body": _link_mesh(f"{name}_Body", bm, collection)}
        if foot_records:
            feet_bm = bmesh.new()
            try:
                for sx, sy, radius in foot_records:
                    _add_cylinder(feet_bm, center=(sx, sy), z0=0.0, z1=foot_h, radius=radius, segments=16)
            except Exception:
                feet_bm.free()
                raise
            parts["feet"] = _link_mesh(f"{name}_Feet", feet_bm, collection)
        return _finish_assembly(
            kind="beveled_enclosure",
            name=name,
            location=loc,
            collection=collection,
            params=params,
            parts=parts,
            materials=materials,
        )


def _surface_meshes(surface: api.ObjectRef) -> list[blinder.types.Object]:
    obj = api.get_object(surface)
    if obj.type == "MESH" and obj.data is not None:
        return [obj]
    meshes = [child for child in obj.children_recursive if child.type == "MESH" and child.data is not None]
    meshes.sort(key=lambda item: item.name)
    if not meshes:
        raise ValueError(f"Surface {obj.name!r} has no mesh to receive scatter instances")
    return meshes


def _local_origin_radius(obj: blinder.types.Object) -> float:
    radius = 0.0
    for vert in obj.data.vertices:
        radius = max(radius, math.hypot(float(vert.co.x), float(vert.co.y)))
    return radius


def _world_aabb(obj: blinder.types.Object) -> tuple[float, float, float, float, float, float]:
    matrix = obj.matrix_basis.copy() if obj.parent is None else obj.matrix_world.copy()
    min_v = Vector((float("inf"), float("inf"), float("inf")))
    max_v = Vector((float("-inf"), float("-inf"), float("-inf")))
    for vert in obj.data.vertices:
        world = matrix @ vert.co
        min_v.x = min(min_v.x, world.x)
        min_v.y = min(min_v.y, world.y)
        min_v.z = min(min_v.z, world.z)
        max_v.x = max(max_v.x, world.x)
        max_v.y = max(max_v.y, world.y)
        max_v.z = max(max_v.z, world.z)
    return (min_v.x, max_v.x, min_v.y, max_v.y, min_v.z, max_v.z)


def _spacing_violation(a: Sequence[float], b: Sequence[float], spacing: float) -> bool:
    """True when XY gap is below ``spacing`` and the Z intervals still meet."""
    ax0, ax1 = a[0] - spacing, a[1] + spacing
    ay0, ay1 = a[2] - spacing, a[3] + spacing
    separated = ax1 <= b[0] or b[1] <= ax0 or ay1 <= b[2] or b[3] <= ay0 or a[5] <= b[4] or b[5] <= a[4]
    return not separated


def scatter_on_surface(
    surface: api.ObjectRef,
    prototypes: api.ObjectRef | Sequence[api.ObjectRef],
    *,
    count: int = 12,
    seed: int = 42,
    min_spacing: float = 0.15,
    margin: float = 0.05,
    align_to_normal: bool = True,
    random_yaw: bool = True,
    scale_range: Sequence[float] = (0.85, 1.15),
    max_attempts: int | None = None,
    collection: api.CollectionRef | None = None,
    prefix: str = "Scatter",
) -> dict[str, Any]:
    """Scatter prototype meshes onto the upward-facing surface using a seeded BVH raycast.

    Each instance is duplicated, scaled, and dropped so its local ``min_z`` sits on the
    exact hit. Candidates that would violate ``min_spacing`` (XY clearance expanded by
    each prototype's bounding radius) are rejected. The same ``seed`` reproduces the
    same placements.
    """
    import blinder
    count = _positive_int("count", count, minimum=1)
    if isinstance(seed, bool) or not isinstance(seed, int):
        raise TypeError(f"seed must be an integer, got {seed!r}")
    min_spacing = _finite_nonneg("min_spacing", min_spacing)
    margin = _finite_nonneg("margin", margin)
    if not isinstance(align_to_normal, bool) or not isinstance(random_yaw, bool):
        raise TypeError("align_to_normal and random_yaw must be booleans")
    if not isinstance(scale_range, (list, tuple)) or len(scale_range) != 2:
        raise ValueError("scale_range must be a (min, max) pair")
    scale_lo = _finite_positive("scale_range[0]", scale_range[0])
    scale_hi = _finite_positive("scale_range[1]", scale_range[1])
    if scale_lo > scale_hi:
        raise ValueError("scale_range minimum must be <= maximum")
    if max_attempts is not None:
        max_attempts = _positive_int("max_attempts", max_attempts, minimum=1)
    else:
        max_attempts = count * 40
    if not isinstance(prefix, str) or not prefix.strip():
        raise ValueError("prefix must be a non-empty string")
    if isinstance(prototypes, (str, blinder.types.Object)):
        proto_list = [prototypes]
    else:
        proto_list = list(prototypes)
    if not proto_list:
        raise ValueError("prototypes must contain at least one mesh")
    sources = []
    for proto in proto_list:
        obj = api.get_object(proto)
        if obj.type != "MESH" or obj.data is None or len(obj.data.vertices) == 0:
            raise ValueError(f"Prototype {obj.name!r} must be a non-empty mesh")
        sources.append(obj)

    api.sync()
    meshes = _surface_meshes(surface)
    depsgraph = blinder.context.evaluated_depsgraph_get()
    infos = []
    for mesh_obj in meshes:
        info = spatial._build_world_mesh_bvh(mesh_obj, depsgraph, evaluated=False)
        if info is not None and info["bvh"] is not None:
            infos.append(info)
    if not infos:
        raise ValueError("Surface has no raycastable faces")
    min_v = Vector((min(info["min"].x for info in infos), min(info["min"].y for info in infos), min(info["min"].z for info in infos)))
    max_v = Vector((max(info["max"].x for info in infos), max(info["max"].y for info in infos), max(info["max"].z for info in infos)))
    radii = [_local_origin_radius(obj) for obj in sources]
    rng = random.Random(seed)
    placed: list[blinder.types.Object] = []
    placed_aabbs: list[tuple[float, float, float, float, float, float]] = []
    attempts = 0
    up = Vector((0.0, 0.0, 1.0))

    while len(placed) < count and attempts < max_attempts:
        attempts += 1
        choice = rng.randrange(len(sources))
        scale = rng.uniform(scale_lo, scale_hi) if scale_hi > scale_lo else scale_lo
        yaw = rng.uniform(0.0, math.tau) if random_yaw else 0.0
        reach = radii[choice] * scale
        span_x = (max_v.x - margin - reach) - (min_v.x + margin + reach)
        span_y = (max_v.y - margin - reach) - (min_v.y + margin + reach)
        if span_x <= 0.0 or span_y <= 0.0:
            rng.random()
            rng.random()
            continue
        x = rng.uniform(min_v.x + margin + reach, max_v.x - margin - reach)
        y = rng.uniform(min_v.y + margin + reach, max_v.y - margin - reach)
        origin = Vector((x, y, max_v.z + 1.0))
        direction = Vector((0.0, 0.0, -1.0))
        best = None
        best_dist = float("inf")
        for info in infos:
            hit, normal, _index, dist = info["bvh"].ray_cast(origin, direction, best_dist)
            if hit is not None and dist < best_dist and float(normal.z) >= 0.5:
                best = (hit, normal)
                best_dist = float(dist)
        if best is None:
            continue
        hit, normal = best
        inst = api.duplicate(sources[choice], name=f"{prefix}_{len(placed):03d}", collection=collection)
        if inst.parent is not None:
            api.clear_parent(inst, keep_transform=False)
        if _PART_PROP in inst:
            del inst[_PART_PROP]
        inst.location = (0.0, 0.0, 0.0)
        inst.rotation_euler = (0.0, 0.0, 0.0)
        inst.scale = (scale, scale, scale)
        if abs(scale - 1.0) > 1e-8:
            api.apply_transform(inst, location=False, rotation=False, scale=True)
        quat = up.rotation_difference(normal.normalized()) if align_to_normal else Quaternion()
        if random_yaw:
            quat = quat @ Quaternion((0.0, 0.0, 1.0), yaw)
        inst.rotation_euler = quat.to_euler("XYZ")
        inst.location = Vector((float(hit.x), float(hit.y), 0.0))
        basis = inst.matrix_basis.copy()
        min_z = min((basis @ vert.co).z for vert in inst.data.vertices)
        inst.location.z += float(hit.z) - min_z
        aabb = _world_aabb(inst)
        if any(_spacing_violation(prev, aabb, min_spacing) for prev in placed_aabbs):
            api.delete(inst)
            continue
        inst[_SCATTER_PROP] = infos[0]["name"]
        placed.append(inst)
        placed_aabbs.append(aabb)

    return {
        "surface": meshes[0].name if len(meshes) == 1 else api.get_object(surface).name,
        "requested": count,
        "placed_count": len(placed),
        "objects": placed,
        "seed": seed,
    }


def _param(
    type_name: str,
    default: Any,
    *,
    description: str,
    minimum: float | None = None,
    enum: list[str] | None = None,
) -> dict[str, Any]:
    spec: dict[str, Any] = {"type": type_name, "default": default, "description": description}
    if minimum is not None:
        spec["minimum"] = minimum
    if enum is not None:
        spec["enum"] = enum
    return spec


GENERATOR_CATALOG: dict[str, dict[str, Any]] = {
    "room_shell": {
        "label": "Room Shell",
        "description": "Butt-jointed floor and walls with optional doorway, window, and ceiling.",
        "function": "create_room_shell",
        "params": {
            "width": _param("float", 5.0, description="Interior footprint width in meters.", minimum=0.0),
            "depth": _param("float", 4.0, description="Interior footprint depth in meters.", minimum=0.0),
            "height": _param("float", 3.0, description="Wall height in meters.", minimum=0.0),
            "wall_thickness": _param("float", 0.15, description="Wall and floor slab thickness.", minimum=0.0),
            "open_front": _param("bool", True, description="Omit the front wall."),
            "open_right": _param("bool", False, description="Omit the right wall."),
            "doorway": _param("bool", False, description="Cut a doorway through the front wall, or the back wall if the front is open."),
            "window": _param("bool", False, description="Cut a window through the left wall."),
        },
    },
    "table": {
        "label": "Table",
        "description": "Tabletop and four legs with a flush non-overlapping apron.",
        "function": "create_table",
        "params": {
            "width": _param("float", 1.4, description="Top width in meters.", minimum=0.0),
            "depth": _param("float", 0.8, description="Top depth in meters.", minimum=0.0),
            "height": _param("float", 0.75, description="Overall height in meters.", minimum=0.0),
            "top_thickness": _param("float", 0.05, description="Tabletop thickness.", minimum=0.0),
            "leg_radius": _param("float", 0.035, description="Leg radius, or half-size when leg_style is square.", minimum=0.0),
            "leg_style": _param("str", "round", description="Leg cross-section.", enum=["round", "square"]),
            "leg_inset": _param("float", 0.08, description="Inset from the top edge to each leg center.", minimum=0.0),
            "bevel_width": _param("float", 0.005, description="Recorded top edge bevel width.", minimum=0.0),
        },
    },
    "chair": {
        "label": "Chair",
        "description": "Four legs, seat pan, backrest, and optional armrests.",
        "function": "create_chair",
        "params": {
            "seat_width": _param("float", 0.46, description="Seat width in meters.", minimum=0.0),
            "seat_depth": _param("float", 0.44, description="Seat depth in meters.", minimum=0.0),
            "seat_height": _param("float", 0.45, description="Seat top height.", minimum=0.0),
            "seat_thickness": _param("float", 0.04, description="Seat pan thickness.", minimum=0.0),
            "back_height": _param("float", 0.45, description="Backrest height above the seat.", minimum=0.0),
            "leg_size": _param("float", 0.035, description="Square leg thickness.", minimum=0.0),
            "armrests": _param("bool", False, description="Add armrest posts and rails."),
        },
    },
    "cabinet": {
        "label": "Cabinet",
        "description": "Plinth, carcass panels, gapped doors, and optional bar handles.",
        "function": "create_cabinet",
        "params": {
            "width": _param("float", 1.2, description="Cabinet width.", minimum=0.0),
            "depth": _param("float", 0.45, description="Cabinet depth.", minimum=0.0),
            "height": _param("float", 0.85, description="Cabinet height.", minimum=0.0),
            "panel_thickness": _param("float", 0.025, description="Carcass panel thickness.", minimum=0.0),
            "doors": _param("int", 2, description="Number of front doors.", minimum=0),
            "plinth_height": _param("float", 0.08, description="Plinth height.", minimum=0.0),
            "handles": _param("bool", True, description="Mount a bar handle on each door."),
        },
    },
    "staircase": {
        "label": "Staircase",
        "description": "Even treads and risers, a carriage, optional stringers, and an optional side handrail.",
        "function": "create_staircase",
        "params": {
            "width": _param("float", 1.2, description="Stair width.", minimum=0.0),
            "total_height": _param("float", 2.8, description="Total rise.", minimum=0.0),
            "total_run": _param("float", 3.6, description="Total going.", minimum=0.0),
            "steps": _param("int", 12, description="Number of steps.", minimum=2),
            "step_thickness": _param("float", 0.05, description="Tread thickness.", minimum=0.0),
            "stringers": _param("bool", True, description="Add side stringer bands."),
            "handrail": _param("bool", False, description="Add side posts and a rail."),
        },
    },
    "beveled_enclosure": {
        "label": "Beveled Enclosure",
        "description": "Hard-surface chassis with a beveled body, feet, front bezel, and vent fins.",
        "function": "create_beveled_enclosure",
        "params": {
            "width": _param("float", 0.6, description="Chassis width.", minimum=0.0),
            "depth": _param("float", 0.4, description="Chassis depth.", minimum=0.0),
            "height": _param("float", 0.3, description="Overall height including feet.", minimum=0.0),
            "bevel_width": _param("float", 0.02, description="Upper-edge bevel width.", minimum=0.0),
            "bevel_segments": _param("int", 3, description="Bevel segments.", minimum=1),
            "screen_recess": _param("bool", True, description="Add a front screen panel and bezel."),
            "vents": _param("int", 4, description="Number of side vent fins.", minimum=0),
            "feet": _param("bool", True, description="Add rubber feet on z=0."),
        },
    },
}

_BUILDERS = {
    "room_shell": create_room_shell,
    "table": create_table,
    "chair": create_chair,
    "cabinet": create_cabinet,
    "staircase": create_staircase,
    "beveled_enclosure": create_beveled_enclosure,
}


def list_generators() -> dict[str, Any]:
    """Return the parametric generator catalog (kinds, defaults, and descriptions)."""
    generators = []
    for kind, spec in GENERATOR_CATALOG.items():
        generators.append(
            {
                "kind": kind,
                "label": spec["label"],
                "description": spec["description"],
                "function": spec["function"],
                "params": spec["params"],
            }
        )
    return {"count": len(generators), "generators": generators}


def generate_asset(kind: str, name: str | None = None, **params: Any) -> dict[str, Any]:
    """Dispatch a parametric assembly by catalog kind.

    ``kind`` is one of ``room_shell``, ``table``, ``chair``, ``cabinet``,
    ``staircase``, or ``beveled_enclosure``.
    """
    if not isinstance(kind, str) or kind not in _BUILDERS:
        raise ValueError(f"Unknown generator {kind!r}. Expected one of {sorted(_BUILDERS)}")
    call = dict(params)
    if name is not None:
        if "name" in call:
            raise TypeError("generate_asset received name both positionally and in params")
        call["name"] = name
    return _BUILDERS[kind](**call)


__all__ = [
    "GENERATOR_CATALOG",
    "create_beveled_enclosure",
    "create_cabinet",
    "create_chair",
    "create_room_shell",
    "create_staircase",
    "create_table",
    "generate_asset",
    "list_generators",
    "scatter_on_surface",
]
