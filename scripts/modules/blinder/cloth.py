# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Drape a cloth mesh onto a collider with XPBD and bake the motion.

The default solver is vectorized NumPy Extended Position Based Dynamics:
structural and shear distance constraints, bending across shared edges,
gravity, wind, pin groups, and BVH collider contact with friction. Optional
``solver="xpbd"`` steps the geometry-nodes XPBD Solver when that node is in
the build, and falls back to NumPy when it is not. Self-collision and
per-group stiffness stay on the NumPy path. Each output frame is stored as a
shape key and keyed from frame 1 so a USD export with ``export_animation``
writes blend-shape weight time samples.
"""

from __future__ import annotations

import math
from typing import Any, Sequence

import blinder
import numpy as np
from mathutils import Vector
from mathutils.bvhtree import BVHTree

from . import api

_PROP = "blinder_cloth_drape"
_DT = 1.0 / 24.0
_MAX_SPEED = 40.0
_MAX_CORRECTION = 0.08
_PIN_THRESHOLD = 0.5

# Compliance is XPBD alpha: smaller values are stiffer. Leather resists
# bending; silk folds finely. Stretch stays comparatively tight for every
# fabric so a drape does not rubber-band.
FABRIC_PRESETS: dict[str, dict[str, float]] = {
    "silk": {
        "stretch_compliance": 4.0e-7,
        "shear_compliance": 2.0e-6,
        "bend_compliance": 4.0e-2,
        "damping": 0.016,
        "mass": 0.05,
        "friction": 0.12,
    },
    "cotton": {
        "stretch_compliance": 6.0e-7,
        "shear_compliance": 2.4e-6,
        "bend_compliance": 2.5e-3,
        "damping": 0.040,
        "mass": 0.14,
        "friction": 0.28,
    },
    "denim": {
        "stretch_compliance": 3.0e-7,
        "shear_compliance": 1.2e-6,
        "bend_compliance": 4.0e-4,
        "damping": 0.055,
        "mass": 0.28,
        "friction": 0.36,
    },
    "wool": {
        "stretch_compliance": 1.2e-6,
        "shear_compliance": 4.0e-6,
        "bend_compliance": 8.0e-4,
        "damping": 0.070,
        "mass": 0.22,
        "friction": 0.40,
    },
    "leather": {
        "stretch_compliance": 5.0e-8,
        "shear_compliance": 2.0e-7,
        "bend_compliance": 1.0e-7,
        "damping": 0.095,
        "mass": 0.45,
        "friction": 0.42,
    },
}


def cloth_drape(
    collider: str,
    *,
    cloth: str | None = None,
    frames: int = 6,
    resolution: int = 8,
    fabric: str = "cotton",
    pin_group: str | None = None,
    pin_threshold: float = _PIN_THRESHOLD,
    wind: Sequence[float] | None = None,
    gravity: Sequence[float] = (0.0, 0.0, -9.81),
    stretch_compliance: float | None = None,
    bend_compliance: float | None = None,
    substeps: int = 6,
    constraint_iters: int = 10,
    offset: float = 0.004,
    friction: float | None = None,
    damping: float | None = None,
    turbulence: float = 0.0,
    solver: str = "numpy",
    self_collision: bool = False,
    self_collision_radius: float = 0.012,
    stiffness_groups: dict[str, float] | None = None,
    other_garments: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Drape ``cloth`` onto ``collider``. When ``cloth`` is omitted, a grid is built above it."""
    if isinstance(frames, bool) or not isinstance(frames, int) or not 2 <= frames <= 32:
        raise ValueError("'frames' must be an integer from 2 to 32")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 2 <= resolution <= 32:
        raise ValueError("'resolution' must be an integer from 2 to 32")
    if fabric not in FABRIC_PRESETS:
        raise ValueError(f"'fabric' must be one of {sorted(FABRIC_PRESETS)}")
    if isinstance(substeps, bool) or not isinstance(substeps, int) or not 1 <= substeps <= 16:
        raise ValueError("'substeps' must be an integer from 1 to 16")
    if (
        isinstance(constraint_iters, bool)
        or not isinstance(constraint_iters, int)
        or not 1 <= constraint_iters <= 32
    ):
        raise ValueError("'constraint_iters' must be an integer from 1 to 32")
    if not isinstance(pin_threshold, (int, float)) or isinstance(pin_threshold, bool):
        raise ValueError("'pin_threshold' must be a number")
    if not 0.0 <= float(pin_threshold) <= 1.0:
        raise ValueError("'pin_threshold' must be between 0 and 1")
    offset = _finite_float(offset, "offset", 0.0, 0.25)
    turbulence = _finite_float(turbulence, "turbulence", 0.0, 20.0)
    if solver not in ("numpy", "xpbd"):
        raise ValueError("'solver' must be 'numpy' or 'xpbd'")
    if not isinstance(self_collision, bool):
        raise TypeError("'self_collision' must be a boolean")
    self_collision_radius = _finite_float(self_collision_radius, "self_collision_radius", 0.0, 0.25)
    if stiffness_groups is not None and not isinstance(stiffness_groups, dict):
        raise ValueError("'stiffness_groups' must be a mapping of vertex-group names to scales")
    if other_garments is not None and (
        isinstance(other_garments, (str, bytes)) or not isinstance(other_garments, Sequence)
    ):
        raise ValueError("'other_garments' must be a sequence of mesh names")
    gravity_vec = _vec3(gravity, "gravity")
    wind_vec = np.zeros(3, dtype=np.float64) if wind is None else _vec3(wind, "wind")
    preset = FABRIC_PRESETS[fabric]
    stretch = preset["stretch_compliance"] if stretch_compliance is None else _finite_float(
        stretch_compliance, "stretch_compliance", 0.0, 1.0
    )
    bend = preset["bend_compliance"] if bend_compliance is None else _finite_float(
        bend_compliance, "bend_compliance", 0.0, 1.0
    )
    shear = preset["shear_compliance"] * (stretch / max(preset["stretch_compliance"], 1e-12))
    damp = preset["damping"] if damping is None else _finite_float(damping, "damping", 0.0, 1.0)
    fric = preset["friction"] if friction is None else _finite_float(friction, "friction", 0.0, 1.0)
    mass = float(preset["mass"])

    collider_obj = api.get_object(collider)
    collider_mesh = api._require_mesh(collider_obj)
    if len(collider_mesh.polygons) == 0:
        raise ValueError(f"{collider_obj.name!r} has no faces")
    if cloth is None:
        cloth_obj = _grid_above(collider_obj, resolution)
    else:
        if not isinstance(cloth, str) or not cloth.strip():
            raise ValueError("'cloth' must be a mesh name")
        cloth_obj = api.get_object(cloth)
        api._require_mesh(cloth_obj)
        if len(cloth_obj.data.polygons) == 0:
            raise ValueError(f"{cloth_obj.name!r} has no faces")

    samples_world = _simulate_drape(
        cloth_obj,
        collider_obj,
        frames=frames,
        pin_group=pin_group,
        pin_threshold=float(pin_threshold),
        gravity=gravity_vec,
        wind=wind_vec,
        turbulence=turbulence,
        stretch_compliance=stretch,
        shear_compliance=shear,
        bend_compliance=bend,
        damping=damp,
        friction=fric,
        mass=mass,
        substeps=substeps,
        constraint_iters=constraint_iters,
        offset=offset,
        solver=solver,
        self_collision=self_collision,
        self_collision_radius=self_collision_radius,
        stiffness_groups=stiffness_groups,
        other_garments=other_garments,
    )
    inverse = cloth_obj.matrix_world.inverted()
    basis = [Vector(vert.co) for vert in cloth_obj.data.vertices]
    local_samples = [
        [inverse @ Vector((float(p[0]), float(p[1]), float(p[2]))) for p in sample]
        for sample in samples_world
    ]
    if cloth_obj.data.shape_keys is None:
        cloth_obj.shape_key_add(name="Basis", from_mix=False)
    names: list[str] = []
    for index, sample in enumerate(local_samples, start=1):
        key_name = f"Drape_{index:02d}"
        key = cloth_obj.shape_key_add(name=key_name, from_mix=False)
        for item, co in zip(key.data, sample):
            item.co = co
        names.append(key.name)
    _keyframe_keys(cloth_obj, names, frames)
    cloth_obj[_PROP] = collider_obj.name
    targets = local_samples[-1]
    moved = sum((end - start).length for start, end in zip(basis, targets)) / max(len(basis), 1)
    return {
        "cloth": cloth_obj.name,
        "collider": collider_obj.name,
        "frames": frames,
        "frame_start": 1,
        "frame_end": frames,
        "shape_keys": ["Basis", *names],
        "mean_travel": round(moved, 6),
        "solver": getattr(_simulate_drape, "last_solver", solver),
        "solver_requested": solver,
    }


def _grid_above(collider: blinder.types.Object, resolution: int) -> blinder.types.Object:
    world = [collider.matrix_world @ vert.co for vert in collider.data.vertices]
    low = Vector((min(co.x for co in world), min(co.y for co in world), min(co.z for co in world)))
    high = Vector((max(co.x for co in world), max(co.y for co in world), max(co.z for co in world)))
    span = high - low
    pad = max(span.x, span.y, 0.1) * 0.05
    z = high.z + max(span.z, 0.1) * 0.35
    verts = []
    for row in range(resolution):
        y = low.y - pad + (span.y + 2 * pad) * row / (resolution - 1)
        for col in range(resolution):
            x = low.x - pad + (span.x + 2 * pad) * col / (resolution - 1)
            verts.append((x, y, z))
    faces = []
    for row in range(resolution - 1):
        for col in range(resolution - 1):
            a = row * resolution + col
            faces.append((a, a + 1, a + resolution + 1, a + resolution))
    mesh = blinder.data.meshes.new(f"{collider.name}_Cloth_Mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(f"{collider.name}_Cloth", mesh)
    collection = collider.users_collection[0] if collider.users_collection else blinder.context.scene.collection
    collection.objects.link(obj)
    return obj


def _simulate_drape(
    cloth: blinder.types.Object,
    collider: blinder.types.Object,
    *,
    frames: int,
    pin_group: str | None,
    pin_threshold: float,
    gravity: np.ndarray,
    wind: np.ndarray,
    turbulence: float,
    stretch_compliance: float,
    shear_compliance: float,
    bend_compliance: float,
    damping: float,
    friction: float,
    mass: float,
    substeps: int,
    constraint_iters: int,
    offset: float,
    solver: str = "numpy",
    self_collision: bool = False,
    self_collision_radius: float = 0.012,
    stiffness_groups: dict[str, float] | None = None,
    other_garments: Sequence[str] | None = None,
) -> list[np.ndarray]:
    api.sync()
    rest = _world_positions(cloth)
    inv = _inverse_masses(cloth, pin_group, pin_threshold, mass)
    pins = inv <= 0.0
    pin_rest = rest[pins].copy()
    used = "numpy"
    if solver == "xpbd":
        native = _try_native_drape(
            cloth,
            collider,
            frames=frames,
            pins=pins,
            gravity=gravity,
            wind=wind,
            stretch_compliance=stretch_compliance,
            mass=mass,
            substeps=substeps,
            constraint_iters=constraint_iters,
            offset=offset,
            friction=friction,
        )
        if native is not None:
            _simulate_drape.last_solver = "xpbd"
            return native
        used = "numpy"
    _simulate_drape.last_solver = used
    stretch_i, stretch_j, stretch_rest = _structural_constraints(cloth.data, rest)
    shear_i, shear_j, shear_rest = _shear_constraints(cloth.data, rest)
    bend_i, bend_j, bend_rest = _bend_constraints(cloth.data, rest)
    stretch_comp = _edge_compliance(cloth, stretch_i, stretch_j, stretch_compliance, stiffness_groups)
    shear_comp = _edge_compliance(cloth, shear_i, shear_j, shear_compliance, stiffness_groups)
    bend_comp = _edge_compliance(cloth, bend_i, bend_j, bend_compliance, stiffness_groups)
    collider_mesh = _collider_mesh(collider)
    neighbors = None
    other_clouds = []
    if self_collision or other_garments:
        from .cloth_collision import neighbor_pairs

        neighbors = neighbor_pairs(cloth.data)
        other_clouds = _garment_clouds(other_garments)
    x = rest.copy()
    v = np.zeros_like(x)
    _collide(x, v, inv, collider_mesh, offset, friction=0.0)
    x[pins] = pin_rest

    # Bake `frames` keys, but run enough 24 fps time for a short clip to settle.
    sim_frames = max(frames, 28)
    samples: list[np.ndarray] = []
    step = _DT / substeps
    damp = max(0.0, min(0.95, damping))
    wind_on = float(np.linalg.norm(wind)) > 0.0 or turbulence > 0.0
    for frame in range(sim_frames):
        time = frame * _DT
        for sub in range(substeps):
            t = time + sub * step
            previous = x.copy()
            force = gravity + wind
            if wind_on and turbulence > 0.0:
                force = force + _turbulence(len(x), t, wind, turbulence)
            free = inv > 0.0
            v[free] += step * force
            v *= 1.0 - damp
            _clamp_vectors(v, _MAX_SPEED)
            x[free] += step * v[free]
            x[pins] = pin_rest
            for _ in range(constraint_iters):
                _project_distance_gs(x, inv, stretch_i, stretch_j, stretch_rest, stretch_comp, step)
                _project_distance_gs(x, inv, shear_i, shear_j, shear_rest, shear_comp, step)
                _project_distance_gs(x, inv, bend_i, bend_j, bend_rest, bend_comp, step)
                # A light Jacobi pass keeps the solve vectorized and damps GS order bias.
                _project_distance(x, inv, stretch_i, stretch_j, stretch_rest, stretch_comp, step, omega=0.35)
                _project_distance(x, inv, bend_i, bend_j, bend_rest, bend_comp, step, omega=0.35)
                _collide(x, v, inv, collider_mesh, offset, friction=0.0)
                if self_collision:
                    from .cloth_collision import self_collide

                    self_collide(x, inv, radius=self_collision_radius, neighbors=neighbors)
                for cloud in other_clouds:
                    from .cloth_collision import collide_meshes

                    collide_meshes(x, inv, cloud, radius=self_collision_radius)
                x[pins] = pin_rest
            v = (x - previous) / step
            v[pins] = 0.0
            _collide(x, v, inv, collider_mesh, offset, friction=friction)
            _collide(x, v, inv, collider_mesh, offset, friction=0.0)
            x[pins] = pin_rest
            _clamp_vectors(v, _MAX_SPEED)
        # Finish the frame outside the collider offset after constraint tug.
        for _ in range(3):
            _collide(x, v, inv, collider_mesh, offset, friction=0.0)
            x[pins] = pin_rest
            if not np.isfinite(x).all() or not np.isfinite(v).all():
                x = previous
                v[:] = 0.0
                x[pins] = pin_rest
        if _sample_frame(frame, frames, sim_frames):
            samples.append(x.copy())
    if len(samples) != frames:
        # Guarantee one sample per requested bake frame even if rounding shifts.
        samples = _resample(samples if samples else [x.copy()], frames, x)
    stacked = np.stack(samples, axis=0)
    if not np.isfinite(stacked).all():
        raise RuntimeError("cloth simulation produced a non-finite position")
    return samples


def _sample_frame(frame: int, frames: int, sim_frames: int) -> bool:
    # Evenly pick `frames` samples from the settled timeline, always including last.
    targets = {int(round(i * (sim_frames - 1) / (frames - 1))) for i in range(frames)}
    return frame in targets


def _resample(samples: list[np.ndarray], frames: int, last: np.ndarray) -> list[np.ndarray]:
    if not samples:
        return [last.copy() for _ in range(frames)]
    if len(samples) == frames:
        return samples
    out = []
    for i in range(frames):
        src = int(round(i * (len(samples) - 1) / (frames - 1)))
        out.append(samples[src].copy())
    out[-1] = last.copy()
    return out


def _world_positions(obj: blinder.types.Object) -> np.ndarray:
    matrix = obj.matrix_world
    coords = np.empty((len(obj.data.vertices), 3), dtype=np.float64)
    for index, vert in enumerate(obj.data.vertices):
        world = matrix @ vert.co
        coords[index] = (world.x, world.y, world.z)
    return coords


def _inverse_masses(
    obj: blinder.types.Object,
    pin_group: str | None,
    pin_threshold: float,
    mass: float,
) -> np.ndarray:
    count = len(obj.data.vertices)
    inv = np.full(count, 1.0 / max(mass, 1e-6), dtype=np.float64)
    if not pin_group:
        return inv
    group = obj.vertex_groups.get(pin_group)
    if group is None:
        raise ValueError(f"pin group {pin_group!r} was not found on {obj.name!r}")
    index = group.index
    for vert in obj.data.vertices:
        weight = 0.0
        for item in vert.groups:
            if item.group == index:
                weight = float(item.weight)
                break
        if weight >= pin_threshold:
            inv[vert.index] = 0.0
        elif weight > 0.0:
            # Soft pin: partial compliance so a painted falloff still holds.
            inv[vert.index] *= max(1.0 - weight, 0.02)
    return inv


def _structural_constraints(mesh: blinder.types.Mesh, rest: np.ndarray):
    edges: set[tuple[int, int]] = set()
    for poly in mesh.polygons:
        verts = list(poly.vertices)
        for i, a in enumerate(verts):
            b = verts[(i + 1) % len(verts)]
            edges.add((a, b) if a < b else (b, a))
    return _constraint_arrays(edges, rest)


def _shear_constraints(mesh: blinder.types.Mesh, rest: np.ndarray):
    pairs: set[tuple[int, int]] = set()
    for poly in mesh.polygons:
        verts = list(poly.vertices)
        if len(verts) == 4:
            a, b, c, d = verts
            pairs.add((a, c) if a < c else (c, a))
            pairs.add((b, d) if b < d else (d, b))
        elif len(verts) > 4:
            for i in range(len(verts)):
                a = verts[i]
                c = verts[(i + 2) % len(verts)]
                if a != c:
                    pairs.add((a, c) if a < c else (c, a))
    return _constraint_arrays(pairs, rest)


def _bend_constraints(mesh: blinder.types.Mesh, rest: np.ndarray):
    """Distance constraints between the two vertices opposite each interior edge."""
    mesh.calc_loop_triangles()
    adjacent: dict[tuple[int, int], list[int]] = {}
    for tri in mesh.loop_triangles:
        verts = (int(tri.vertices[0]), int(tri.vertices[1]), int(tri.vertices[2]))
        for i in range(3):
            a = verts[i]
            b = verts[(i + 1) % 3]
            opp = verts[(i + 2) % 3]
            key = (a, b) if a < b else (b, a)
            adjacent.setdefault(key, []).append(opp)
    pairs: set[tuple[int, int]] = set()
    for opposites in adjacent.values():
        unique = []
        for vertex in opposites:
            if vertex not in unique:
                unique.append(vertex)
        if len(unique) < 2:
            continue
        for i in range(len(unique)):
            for j in range(i + 1, len(unique)):
                a, b = unique[i], unique[j]
                if a != b:
                    pairs.add((a, b) if a < b else (b, a))
    return _constraint_arrays(pairs, rest)


def _constraint_arrays(pairs: set[tuple[int, int]], rest: np.ndarray):
    if not pairs:
        empty = np.zeros(0, dtype=np.int32)
        return empty, empty, np.zeros(0, dtype=np.float64)
    ordered = sorted(pairs)
    i_idx = np.fromiter((p[0] for p in ordered), dtype=np.int32, count=len(ordered))
    j_idx = np.fromiter((p[1] for p in ordered), dtype=np.int32, count=len(ordered))
    lengths = np.linalg.norm(rest[j_idx] - rest[i_idx], axis=1)
    return i_idx, j_idx, lengths


def _project_distance_gs(
    x: np.ndarray,
    inv: np.ndarray,
    i_idx: np.ndarray,
    j_idx: np.ndarray,
    rest: np.ndarray,
    compliance: float,
    dt: float,
) -> None:
    """Sequential Gauss-Seidel XPBD distance projection."""
    if i_idx.size == 0:
        return
    compliance_arr = np.asarray(compliance, dtype=np.float64)
    scalar = compliance_arr.ndim == 0
    for index in range(i_idx.size):
        i = int(i_idx[index])
        j = int(j_idx[index])
        wi = float(inv[i])
        wj = float(inv[j])
        weight = wi + wj
        if weight <= 0.0:
            continue
        dx = float(x[j, 0] - x[i, 0])
        dy = float(x[j, 1] - x[i, 1])
        dz = float(x[j, 2] - x[i, 2])
        dist = math.sqrt(dx * dx + dy * dy + dz * dz)
        if dist < 1e-10:
            continue
        edge_comp = float(compliance_arr if scalar else compliance_arr[index])
        alpha = edge_comp / max(dt * dt, 1e-12)
        scale = (-(dist - float(rest[index])) / (weight + alpha)) / dist
        if wi > 0.0:
            x[i, 0] -= dx * (wi * scale)
            x[i, 1] -= dy * (wi * scale)
            x[i, 2] -= dz * (wi * scale)
        if wj > 0.0:
            x[j, 0] += dx * (wj * scale)
            x[j, 1] += dy * (wj * scale)
            x[j, 2] += dz * (wj * scale)


def _project_distance(
    x: np.ndarray,
    inv: np.ndarray,
    i_idx: np.ndarray,
    j_idx: np.ndarray,
    rest: np.ndarray,
    compliance: float,
    dt: float,
    omega: float = 0.85,
) -> None:
    if i_idx.size == 0:
        return
    xi = x[i_idx]
    xj = x[j_idx]
    diff = xj - xi
    dist = np.linalg.norm(diff, axis=1)
    valid = dist > 1e-10
    normal = np.zeros_like(diff)
    normal[valid] = diff[valid] / dist[valid, None]
    constraint = dist - rest
    wi = inv[i_idx]
    wj = inv[j_idx]
    alpha = np.asarray(compliance, dtype=np.float64) / max(dt * dt, 1e-12)
    denom = wi + wj + alpha
    active = valid & (denom > 0.0)
    delta_lambda = np.zeros_like(dist)
    delta_lambda[active] = -constraint[active] / denom[active]
    corr_i = (-wi * delta_lambda)[:, None] * normal
    corr_j = (wj * delta_lambda)[:, None] * normal
    corr = np.zeros_like(x)
    weight = np.zeros(len(x), dtype=np.float64)
    np.add.at(corr, i_idx, corr_i)
    np.add.at(corr, j_idx, corr_j)
    np.add.at(weight, i_idx, (wi > 0.0).astype(np.float64))
    np.add.at(weight, j_idx, (wj > 0.0).astype(np.float64))
    movable = weight > 0.0
    corr[movable] *= omega / weight[movable, None]
    lengths = np.linalg.norm(corr, axis=1)
    too_far = lengths > _MAX_CORRECTION
    if np.any(too_far):
        corr[too_far] *= (_MAX_CORRECTION / lengths[too_far])[:, None]
    x += corr


def _try_native_drape(
    cloth: blinder.types.Object,
    collider: blinder.types.Object,
    *,
    frames: int,
    pins: np.ndarray,
    gravity: np.ndarray,
    wind: np.ndarray,
    stretch_compliance: float,
    mass: float,
    substeps: int,
    constraint_iters: int,
    offset: float,
    friction: float,
) -> list[np.ndarray] | None:
    from . import xpbd_native

    if not xpbd_native.available():
        return None
    try:
        samples = xpbd_native.simulate_mesh(
            cloth,
            frames=frames,
            pin_mask=pins,
            collider=collider,
            gravity=(float(gravity[0]), float(gravity[1]), float(gravity[2])),
            wind=(float(wind[0]), float(wind[1]), float(wind[2])),
            mass=mass,
            stretch_compliance=stretch_compliance,
            substeps=substeps,
            constraint_iters=constraint_iters,
            offset=offset,
            friction=friction,
        )
    except (RuntimeError, ValueError, TypeError, AttributeError):
        return None
    if len(samples) != frames:
        return None
    return samples


def _edge_compliance(
    cloth: blinder.types.Object,
    i_idx: np.ndarray,
    j_idx: np.ndarray,
    compliance: float,
    stiffness_groups: dict[str, float] | None,
) -> np.ndarray | float:
    if not stiffness_groups:
        return compliance
    from .cloth_collision import apply_group_stiffness, group_weights

    values: np.ndarray | float = compliance
    for name, scale in stiffness_groups.items():
        if not isinstance(name, str) or not name:
            raise ValueError("stiffness group names must be nonempty strings")
        values = apply_group_stiffness(values, i_idx, j_idx, group_weights(cloth, name), float(scale))
    return values


def _garment_clouds(names: Sequence[str] | None) -> list[np.ndarray]:
    if not names:
        return []
    clouds = []
    for name in names:
        if not isinstance(name, str) or not name.strip():
            raise ValueError("other garment names must be nonempty strings")
        obj = api.get_object(name)
        api._require_mesh(obj)
        clouds.append(_world_positions(obj))
    return clouds


def _collider_mesh(collider: blinder.types.Object) -> dict[str, Any]:
    mesh = collider.data
    mesh.calc_loop_triangles()
    matrix = collider.matrix_world
    verts = []
    for vert in mesh.vertices:
        world = matrix @ vert.co
        verts.append((float(world.x), float(world.y), float(world.z)))
    tris = [tuple(int(i) for i in tri.vertices) for tri in mesh.loop_triangles]
    if not tris:
        raise ValueError(f"{collider.name!r} has no faces")
    coords = np.asarray(verts, dtype=np.float64)
    centroid = coords.mean(axis=0)
    return {
        "bvh": BVHTree.FromPolygons(verts, tris, all_triangles=True),
        "centroid": centroid,
    }


def _collide(
    x: np.ndarray,
    v: np.ndarray,
    inv: np.ndarray,
    collider: dict[str, Any],
    offset: float,
    friction: float,
) -> None:
    bvh = collider["bvh"]
    centroid = collider["centroid"]
    for index in range(len(x)):
        if inv[index] <= 0.0:
            continue
        point = (float(x[index, 0]), float(x[index, 1]), float(x[index, 2]))
        found = bvh.find_nearest(point)
        if found is None or found[0] is None:
            continue
        location, normal, _face, _distance = found
        nx, ny, nz = float(normal.x), float(normal.y), float(normal.z)
        nlen = math.sqrt(nx * nx + ny * ny + nz * nz)
        if nlen < 1e-12:
            continue
        nx, ny, nz = nx / nlen, ny / nlen, nz / nlen
        lx, ly, lz = float(location.x), float(location.y), float(location.z)
        # Closed colliders can report inward triangle winding. Flip so the
        # contact normal points away from the mesh centroid.
        if (lx - centroid[0]) * nx + (ly - centroid[1]) * ny + (lz - centroid[2]) * nz < 0.0:
            nx, ny, nz = -nx, -ny, -nz
        dx = point[0] - lx
        dy = point[1] - ly
        dz = point[2] - lz
        signed = dx * nx + dy * ny + dz * nz
        if signed >= offset:
            continue
        # If the query is inside, signed is negative and the push also
        # recovers the vertex through the surface to the offset shell.
        push = offset - signed
        x[index, 0] += nx * push
        x[index, 1] += ny * push
        x[index, 2] += nz * push
        vn = v[index, 0] * nx + v[index, 1] * ny + v[index, 2] * nz
        if vn < 0.0:
            v[index, 0] -= vn * nx
            v[index, 1] -= vn * ny
            v[index, 2] -= vn * nz
        if friction > 0.0:
            vn = v[index, 0] * nx + v[index, 1] * ny + v[index, 2] * nz
            tx = v[index, 0] - vn * nx
            ty = v[index, 1] - vn * ny
            tz = v[index, 2] - vn * nz
            scale = max(0.0, 1.0 - friction)
            v[index, 0] = vn * nx + tx * scale
            v[index, 1] = vn * ny + ty * scale
            v[index, 2] = vn * nz + tz * scale


def _turbulence(count: int, time: float, wind: np.ndarray, strength: float) -> np.ndarray:
    index = np.arange(count, dtype=np.float64)
    phase = index * 0.61803398875 + time * 6.28318530718
    swirl = np.stack(
        (
            np.sin(phase * 1.7),
            np.cos(phase * 1.3 + 0.4),
            np.sin(phase * 0.9 + 1.1),
        ),
        axis=1,
    )
    direction = wind if float(np.linalg.norm(wind)) > 1e-8 else np.array([1.0, 0.0, 0.0])
    direction = direction / max(float(np.linalg.norm(direction)), 1e-8)
    return strength * (0.65 * swirl + 0.35 * direction)


def _clamp_vectors(values: np.ndarray, limit: float) -> None:
    speed = np.linalg.norm(values, axis=1)
    hot = speed > limit
    if np.any(hot):
        values[hot] *= (limit / speed[hot])[:, None]


def _keyframe_keys(cloth: blinder.types.Object, names: list[str], frames: int) -> None:
    scene = blinder.context.scene
    scene.frame_start = 1
    scene.frame_end = frames
    keys = cloth.data.shape_keys.key_blocks
    for frame in range(1, frames + 1):
        scene.frame_set(frame)
        for index, name in enumerate(names, start=1):
            keys[name].value = 1.0 if index == frame else 0.0
            keys[name].keyframe_insert("value", frame=frame)
    scene.frame_set(1)


def _vec3(value: Sequence[float], name: str) -> np.ndarray:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence) or len(value) != 3:
        raise ValueError(f"'{name}' must be a sequence of three numbers")
    out = np.empty(3, dtype=np.float64)
    for i, item in enumerate(value):
        out[i] = _finite_float(item, name, -1.0e6, 1.0e6)
    return out


def _finite_float(value: Any, name: str, low: float, high: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"'{name}' must be a finite number")
    number = float(value)
    if not math.isfinite(number) or not low <= number <= high:
        raise ValueError(f"'{name}' must be a finite number from {low} to {high}")
    return number
