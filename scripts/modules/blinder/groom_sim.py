# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Guide-curve hair and fur dynamics.

Strands keep a pinned root and integrate wind, gravity, root-motion inertia,
stiffness, and damping. When ``deform_surface`` is set, each frame evaluates
that mesh and moves roots with the surface points they were attached to, so
root inertia comes from the animated surface. Otherwise roots follow the
synthetic sine ``motion`` offset. A head or shoulder capsule pushes
penetrating points back out, and an optional ``collision_mesh`` does the same
against the evaluated body. The bake writes animated hair-card shape keys,
glTF, USD cards, and a BasisCurves USDA of the simulated strands.
"""

from __future__ import annotations

import math
from pathlib import Path

import numpy as np

_FRAME_CAP = 120
_MESH_OFFSET = 1e-4
_CARD_HALF_WIDTH = 0.01


def bake(
    name: str,
    output_dir: str,
    *,
    frames: int = 12,
    frame_cap: int = _FRAME_CAP,
    fps: float = 24.0,
    wind: list | None = None,
    wind_strength: float = 1.5,
    gravity: float = 9.81,
    stiffness: float = 12.0,
    damping: float = 0.35,
    inertia: float = 1.0,
    motion: float = 0.04,
    capsule_radius: float = 0.18,
    capsule_center: list | None = None,
    capsule_height: float = 0.4,
    deform_surface: str | None = None,
    collision_mesh: str | None = None,
) -> dict:
    """Simulate groom ``name`` and bake animated card morphs and USD curves."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    frame_cap = _int_at_least(frame_cap, "frame_cap", 2)
    frames = _int(frames, "frames", 2, frame_cap)
    fps = _positive(fps, "fps")
    wind_strength = _nonnegative(wind_strength, "wind_strength")
    gravity = _nonnegative(gravity, "gravity")
    stiffness = _positive(stiffness, "stiffness")
    damping = _nonnegative(damping, "damping")
    inertia = _nonnegative(inertia, "inertia")
    motion = _nonnegative(motion, "motion")
    capsule_radius = _positive(capsule_radius, "capsule_radius")
    capsule_height = _positive(capsule_height, "capsule_height")
    wind_dir = np.asarray(_vec(wind, (1.0, 0.0, 0.0)), dtype=np.float64)
    wind_dir /= max(float(np.linalg.norm(wind_dir)), 1e-8)
    deform_name = _optional_name(deform_surface, "deform_surface")
    collision_name = _optional_name(collision_mesh, "collision_mesh")

    groom = blinder.data.objects.get(name)
    if groom is None or groom.type != "CURVES" or groom.data is None:
        raise ValueError(f"groom {name!r} was not found")

    deform = _require_mesh(deform_name, "deform_surface") if deform_name else None
    collider = _require_mesh(collision_name, "collision_mesh") if collision_name else None
    if deform is not None or collider is not None:
        # Mesh evaluation needs current world matrices. The omitted path keeps
        # the previous rest read so the capsule fixture still lines up.
        _set_frame(1)
    strands = _read_strands(groom)
    if not strands:
        raise ValueError(f"{name!r} has no strands")

    center = np.asarray(_vec(capsule_center, _center(strands)), dtype=np.float64)
    axis_a = center + np.array((0.0, 0.0, -capsule_height * 0.5))
    axis_b = center + np.array((0.0, 0.0, capsule_height * 0.5))

    dt = 1.0 / fps
    state = [strand.copy() for strand in strands]
    velocity = [np.zeros_like(strand) for strand in strands]
    rest = [strand.copy() for strand in strands]
    history = []
    root_prev = [strand[0].copy() for strand in strands]
    clearance = 1e9
    mesh_clearance = 1e9
    tip_travel = 0.0
    tips0 = np.array([strand[-1] for strand in strands])

    scene = blinder.context.scene
    scene.render.fps = int(round(fps))
    scene.frame_start = 1
    scene.frame_end = frames

    binds = None
    rest_tris = None
    if deform is not None:
        _set_frame(1)
        rest_verts, rest_tris = _eval_triangles(deform)
        binds = _bind_roots([strand[0] for strand in rest], rest_verts, rest_tris)

    for frame in range(frames):
        scene_frame = frame + 1
        if deform is not None or collider is not None:
            _set_frame(scene_frame)
        if deform is not None:
            verts, tris = _eval_triangles(deform)
            if rest_tris is None or len(tris) != len(rest_tris):
                raise ValueError(f"deform_surface {deform.name!r} changed topology during the bake")
            roots = [_apply_bind(bind, verts, tris) for bind in binds]
        else:
            phase = frame / max(frames - 1, 1)
            shift = np.array((math.sin(phase * math.tau) * motion, 0.0, 0.0))
            roots = [rest[index][0] + shift for index in range(len(state))]

        mesh_collider = _collision_bvh(collider) if collider is not None else None

        for index, strand in enumerate(state):
            root = roots[index]
            root_vel = (root - root_prev[index]) / dt
            root_prev[index] = root.copy()
            strand[0] = root
            velocity[index][0] = 0.0
            for point in range(1, len(strand)):
                target = strand[point - 1] + (rest[index][point] - rest[index][point - 1])
                accel = (target - strand[point]) * stiffness
                accel += wind_dir * wind_strength
                accel += np.array((0.0, 0.0, -gravity))
                accel -= root_vel * inertia
                velocity[index][point] = (velocity[index][point] + accel * dt) * math.exp(-damping * dt * 8.0)
                strand[point] = strand[point] + velocity[index][point] * dt
                pushed, dist = _capsule(strand[point], axis_a, axis_b, capsule_radius)
                strand[point] = pushed
                clearance = min(clearance, dist)
                if mesh_collider is not None:
                    pushed, mesh_dist = _mesh_push(strand[point], mesh_collider)
                    strand[point] = pushed
                    mesh_clearance = min(mesh_clearance, mesh_dist)
            state[index] = strand
        history.append([strand.copy() for strand in state])
        tips = np.array([strand[-1] for strand in state])
        tip_travel = max(tip_travel, float(np.linalg.norm(tips - tips0, axis=1).max()))

    if deform is not None or collider is not None:
        _set_frame(frames)
    _write_strands(groom, state)
    cards = _card_mesh(history)
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    glb = out / "groom_sim.glb"
    usd = out / "groom_sim.usda"
    curves = out / "groom_sim_curves.usda"
    _write_curves_usda(curves, history, fps)
    blinder.ops.export_scene.gltf(
        filepath=str(glb),
        export_format="GLB",
        export_animations=True,
        export_morph=True,
        export_force_sampling=True,
        export_optimize_animation_size=False,
    )
    blinder.ops.wm.usd_export(filepath=str(usd), export_animation=True, export_shapekeys=True)
    result = {
        "ok": True,
        "groom": groom.name,
        "cards": cards,
        "strands": len(strands),
        "frames": frames,
        "tip_travel_m": tip_travel,
        "capsule_clearance_m": float(clearance),
        "capsule_radius_m": capsule_radius,
        "files": {"glb": str(glb), "usd": str(usd), "curves": str(curves)},
    }
    if deform is not None:
        result["deform_surface"] = deform.name
    if collider is not None:
        result["collision_mesh"] = collider.name
        result["mesh_clearance_m"] = float(mesh_clearance)
    return result


def _read_strands(groom) -> list[np.ndarray]:
    data = groom.data
    strands = []
    world = groom.matrix_world
    for curve in data.curves:
        points = []
        for point in curve.points:
            co = world @ point.position
            points.append((co.x, co.y, co.z))
        if len(points) >= 2:
            strands.append(np.asarray(points, dtype=np.float64))
    return strands


def _write_strands(groom, strands) -> None:
    from mathutils import Vector

    inverse = groom.matrix_world.inverted()
    flat = []
    for strand in strands:
        for point in strand:
            local = inverse @ Vector(tuple(float(v) for v in point))
            flat.extend((local.x, local.y, local.z))
    groom.data.points.foreach_set("position", flat)
    groom.data.update_tag()


def _card_mesh(history) -> str:
    import blinder

    first = history[0]
    verts, faces = _ribbons(first)
    mesh = blinder.data.meshes.new("GroomSimCards")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    obj.shape_key_add(name="Basis")
    keys = []
    for frame, strands in enumerate(history, start=1):
        frame_verts, _ = _ribbons(strands)
        key = obj.shape_key_add(name=f"Frame{frame:02d}")
        for index, co in enumerate(frame_verts):
            key.data[index].co = co
        keys.append(key)
    for frame in range(1, len(history) + 1):
        for index, key in enumerate(keys, start=1):
            key.value = 1.0 if index == frame else 0.0
            key.keyframe_insert("value", frame=frame)
    return obj.name


def _ribbons(strands):
    verts = []
    faces = []
    for strand in strands:
        base = len(verts)
        sides = _strand_sides(strand)
        for point, side in zip(strand, sides):
            verts.append(tuple(float(v) for v in point - side))
            verts.append(tuple(float(v) for v in point + side))
        for index in range(len(strand) - 1):
            a = base + index * 2
            faces.append((a, a + 1, a + 3, a + 2))
    return verts, faces


def _strand_sides(strand) -> list[np.ndarray]:
    """Camera-independent ribbon offsets in each sample's strand frame."""
    count = len(strand)
    sides = []
    previous = None
    for index in range(count):
        if index == 0:
            tangent = strand[1] - strand[0]
        elif index == count - 1:
            tangent = strand[-1] - strand[-2]
        else:
            tangent = strand[index + 1] - strand[index - 1]
        side = _ribbon_side(tangent, previous)
        sides.append(side)
        previous = side
    return sides


def _ribbon_side(tangent, previous) -> np.ndarray:
    length = float(np.linalg.norm(tangent))
    direction = tangent / length if length > 1e-8 else np.array((0.0, 0.0, 1.0))
    helper = np.array((0.0, 0.0, 1.0))
    if abs(float(np.dot(direction, helper))) > 0.9:
        helper = np.array((0.0, 1.0, 0.0))
    side = np.cross(direction, helper)
    side_length = float(np.linalg.norm(side))
    if side_length < 1e-8:
        helper = np.array((1.0, 0.0, 0.0))
        side = np.cross(direction, helper)
        side_length = float(np.linalg.norm(side))
    side = side / max(side_length, 1e-8)
    if previous is not None and float(np.dot(side, previous)) < 0.0:
        side = -side
    return side * _CARD_HALF_WIDTH


def _capsule(point, axis_a, axis_b, radius):
    segment = axis_b - axis_a
    length2 = float(np.dot(segment, segment)) or 1e-8
    t = float(np.clip(np.dot(point - axis_a, segment) / length2, 0.0, 1.0))
    closest = axis_a + segment * t
    delta = point - closest
    dist = float(np.linalg.norm(delta))
    if dist < radius:
        normal = delta / dist if dist > 1e-8 else np.array((1.0, 0.0, 0.0))
        point = closest + normal * radius
        dist = radius
    return point, dist


def _center(strands) -> tuple[float, float, float]:
    roots = np.array([strand[0] for strand in strands])
    mean = roots.mean(axis=0)
    return (float(mean[0]), float(mean[1]), float(mean[2]))


def _vec(value, fallback):
    if value is None:
        return tuple(float(v) for v in fallback)
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError("expected a 3-vector")
    out = tuple(float(v) for v in value)
    if not all(math.isfinite(v) for v in out):
        raise ValueError("vector must be finite")
    return out


def _int(value, name, low, high) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return value


def _int_at_least(value, name, low) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < low:
        raise ValueError(f"{name} must be an integer >= {low}")
    return value


def _positive(value, name) -> float:
    number = float(value)
    if not math.isfinite(number) or number <= 0.0:
        raise ValueError(f"{name} must be a finite number > 0")
    return number


def _nonnegative(value, name) -> float:
    number = float(value)
    if not math.isfinite(number) or number < 0.0:
        raise ValueError(f"{name} must be a finite number >= 0")
    return number


def _optional_name(value, name) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty mesh name")
    return value.strip()


def _require_mesh(name: str, label: str):
    import blinder

    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "MESH" or obj.data is None:
        raise ValueError(f"{label} {name!r} was not found")
    if len(obj.data.polygons) == 0:
        raise ValueError(f"{label} {name!r} has no faces")
    return obj


def _set_frame(frame: int) -> None:
    import blinder

    scene = blinder.context.scene
    scene.frame_set(int(frame))
    blinder.context.view_layer.update()


def _eval_triangles(obj):
    import blinder

    depsgraph = blinder.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    mesh = evaluated.to_mesh()
    try:
        mesh.calc_loop_triangles()
        world = evaluated.matrix_world
        verts = []
        for vert in mesh.vertices:
            co = world @ vert.co
            verts.append(np.array((float(co.x), float(co.y), float(co.z)), dtype=np.float64))
        tris = [tuple(int(index) for index in tri.vertices) for tri in mesh.loop_triangles]
        if not tris:
            raise ValueError(f"{obj.name!r} evaluated to a mesh with no faces")
        return verts, tris
    finally:
        evaluated.to_mesh_clear()


def _bind_roots(roots, verts, tris):
    from mathutils.bvhtree import BVHTree

    tree = BVHTree.FromPolygons([tuple(float(c) for c in vert) for vert in verts], tris, all_triangles=True)
    binds = []
    for root in roots:
        found = tree.find_nearest(tuple(float(v) for v in root))
        if found is None or found[0] is None or found[2] is None:
            raise ValueError("could not attach a strand root to the deform surface")
        location, _normal, face, _distance = found
        i, j, k = tris[int(face)]
        point = np.array((float(location.x), float(location.y), float(location.z)), dtype=np.float64)
        binds.append((int(face), _barycentric(point, verts[i], verts[j], verts[k])))
    return binds


def _apply_bind(bind, verts, tris) -> np.ndarray:
    face, bary = bind
    i, j, k = tris[face]
    u, v, w = bary
    return verts[i] * u + verts[j] * v + verts[k] * w


def _barycentric(point, a, b, c) -> tuple[float, float, float]:
    v0 = b - a
    v1 = c - a
    v2 = point - a
    d00 = float(np.dot(v0, v0))
    d01 = float(np.dot(v0, v1))
    d11 = float(np.dot(v1, v1))
    d20 = float(np.dot(v2, v0))
    d21 = float(np.dot(v2, v1))
    denom = d00 * d11 - d01 * d01
    if abs(denom) <= 1e-16:
        return (1.0, 0.0, 0.0)
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = 1.0 - v - w
    total = u + v + w
    if abs(total) <= 1e-16:
        return (1.0, 0.0, 0.0)
    return (u / total, v / total, w / total)


def _collision_bvh(obj) -> dict:
    from mathutils.bvhtree import BVHTree

    verts, tris = _eval_triangles(obj)
    coords = np.asarray(verts, dtype=np.float64)
    tree = BVHTree.FromPolygons([tuple(float(c) for c in vert) for vert in verts], tris, all_triangles=True)
    return {"bvh": tree, "centroid": coords.mean(axis=0)}


def _mesh_push(point, collider) -> tuple[np.ndarray, float]:
    found = collider["bvh"].find_nearest(tuple(float(v) for v in point))
    if found is None or found[0] is None:
        return point, 1e9
    location, normal, _face, _distance = found
    closest = np.array((float(location.x), float(location.y), float(location.z)), dtype=np.float64)
    outward = np.array((float(normal.x), float(normal.y), float(normal.z)), dtype=np.float64)
    nlen = float(np.linalg.norm(outward))
    delta = point - closest
    dist = float(np.linalg.norm(delta))
    if nlen <= 1e-12:
        outward = delta / dist if dist > 1e-8 else np.array((1.0, 0.0, 0.0))
    else:
        outward = outward / nlen
        centroid = collider["centroid"]
        if float(np.dot(closest - centroid, outward)) < 0.0:
            outward = -outward
    signed = float(np.dot(point - closest, outward))
    if signed < _MESH_OFFSET:
        point = closest + outward * _MESH_OFFSET
        signed = _MESH_OFFSET
    return point, signed


def _write_curves_usda(path: Path, history, fps: float) -> None:
    first = history[0]
    counts = ", ".join(str(len(strand)) for strand in first)
    samples = []
    for frame, strands in enumerate(history, start=1):
        body = ", ".join(
            f"({float(point[0]):.6f}, {float(point[1]):.6f}, {float(point[2]):.6f})"
            for strand in strands
            for point in strand
        )
        samples.append(f"        {frame}: [{body}]")
    default_points = ", ".join(
        f"({float(point[0]):.6f}, {float(point[1]):.6f}, {float(point[2]):.6f})"
        for strand in first
        for point in strand
    )
    text = "\n".join(
        [
            "#usda 1.0",
            "(",
            '    defaultPrim = "GroomSimCurves"',
            "    startTimeCode = 1",
            f"    endTimeCode = {len(history)}",
            f"    timeCodesPerSecond = {float(fps):.6g}",
            "    metersPerUnit = 1",
            '    upAxis = "Z"',
            ")",
            'def BasisCurves "GroomSimCurves"',
            "{",
            '    uniform token type = "linear"',
            '    uniform token wrap = "nonperiodic"',
            f"    int[] curveVertexCounts = [{counts}]",
            f"    point3f[] points = [{default_points}]",
            "    point3f[] points.timeSamples = {",
            *samples,
            "    }",
            "}",
            "",
        ]
    )
    path.write_text(text, encoding="utf-8")
