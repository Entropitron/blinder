# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Fit a garment to an autorig body.

Bone weights are copied from the nearest body vertices and smoothed across
the garment. Vertices that sit inside the body or a bent joint are pushed
out. The torso stays skinned, and a hem, skirt, or cape band is marked for
simulation. The hybrid rig is exported as GLB and USD.
"""

from __future__ import annotations

from pathlib import Path

import numpy as np

_SIM = ("hem", "skirt", "cape")


def fit(
    output_dir: str,
    *,
    garment: str,
    body: str,
    armature: str,
    simulated: str = "hem",
    margin: float = 0.01,
) -> dict:
    """Transfer body weights onto ``garment``, push out poke-through, and export."""
    import blinder

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if simulated not in _SIM:
        raise ValueError(f"simulated must be one of {list(_SIM)}")
    if not isinstance(margin, (int, float)) or isinstance(margin, bool) or not 0.0 <= float(margin) <= 0.1:
        raise ValueError("margin must be a number from 0 to 0.1")
    garment_obj = _mesh(garment, "garment")
    body_obj = _mesh(body, "body")
    arm = blinder.data.objects.get(armature)
    if arm is None or arm.type != "ARMATURE":
        raise ValueError(f"armature {armature!r} was not found")
    if not body_obj.vertex_groups:
        raise ValueError("body mesh has no bone weights")

    bones = [group.name for group in body_obj.vertex_groups]
    body_points = _points(body_obj)
    garment_points = _points(garment_obj)
    body_weights = _read_weights(body_obj, bones)
    weights = _transfer(garment_points, body_points, body_weights)
    weights = _smooth(garment_obj, weights, iterations=4)
    _write_weights(garment_obj, bones, weights)

    pushed = _push_out(garment_obj, body_obj, arm, float(margin))
    sim_count, skin_count = _hybrid(garment_obj, simulated)
    _bind(garment_obj, arm)

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    glb = out / "garment_rig.glb"
    usd = out / "garment_rig.usda"
    blinder.ops.export_scene.gltf(filepath=str(glb), export_format="GLB", export_skins=True)
    blinder.ops.wm.usd_export(filepath=str(usd))
    return {
        "ok": True,
        "garment": garment_obj.name,
        "body": body_obj.name,
        "armature": arm.name,
        "bones": bones,
        "pushed": pushed,
        "simulated": sim_count,
        "skinned": skin_count,
        "weight_sum_error": _sum_error(garment_obj, bones),
        "smoothness": _smoothness(garment_obj, bones),
        "clearance": _clearance(garment_obj, body_obj),
        "files": {"glb": str(glb), "usd": str(usd)},
        "groups": {"sim": "sim", "skinned": "skinned"},
    }


def simulate(
    garment: str,
    body: str,
    *,
    frames: int = 6,
    solver: str = "numpy",
    other_garments: list | None = None,
    self_collision: bool = True,
    stiffness_groups: dict | None = None,
) -> dict:
    """Simulate the hybrid garment. ``skinned`` vertices stay pinned, ``sim`` vertices drape."""
    import blinder
    from .cloth import cloth_drape
    from .cloth_collision import group_weights

    garment_obj = _mesh(garment, "garment")
    body_obj = _mesh(body, "body")
    if garment_obj.vertex_groups.get("sim") is None or garment_obj.vertex_groups.get("skinned") is None:
        raise ValueError("garment needs sim and skinned vertex groups from fit()")
    if solver not in ("numpy", "xpbd"):
        raise ValueError("solver must be 'numpy' or 'xpbd'")
    if isinstance(frames, bool) or not isinstance(frames, int) or not 2 <= frames <= 32:
        raise ValueError("frames must be an integer from 2 to 32")
    scales = {"sim": 2.5, "skinned": 0.35}
    if stiffness_groups:
        scales.update(stiffness_groups)
    report = cloth_drape(
        body_obj.name,
        cloth=garment_obj.name,
        frames=frames,
        pin_group="skinned",
        pin_threshold=0.5,
        solver=solver,
        self_collision=self_collision,
        stiffness_groups=scales,
        other_garments=other_garments,
        gravity=(0.0, 0.0, -9.81),
    )
    sim_w = group_weights(garment_obj, "sim")
    skin_w = group_weights(garment_obj, "skinned")
    report.update({
        "ok": True,
        "garment": garment_obj.name,
        "body": body_obj.name,
        "sim_vertices": int(np.count_nonzero(sim_w >= 0.5)),
        "skinned_vertices": int(np.count_nonzero(skin_w >= 0.5)),
        "other_garments": list(other_garments or []),
    })
    _ = blinder
    return report


def _mesh(name, role):
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError(f"{role} must name a mesh")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise ValueError(f"{role} mesh {name!r} was not found")
    return obj


def _points(obj):
    return np.asarray([obj.matrix_world @ vertex.co for vertex in obj.data.vertices], dtype=np.float64)


def _read_weights(obj, bones):
    columns = {name: index for index, name in enumerate(bones)}
    groups = {group.index: group.name for group in obj.vertex_groups}
    weights = np.zeros((len(obj.data.vertices), len(bones)), dtype=np.float64)
    for vertex in obj.data.vertices:
        for assignment in vertex.groups:
            name = groups.get(assignment.group)
            if name in columns:
                weights[vertex.index, columns[name]] = float(assignment.weight)
    return weights


def _transfer(garment_points, body_points, body_weights):
    delta = garment_points[:, None, :] - body_points[None, :, :]
    nearest = np.argmin(np.sum(delta * delta, axis=2), axis=1)
    return body_weights[nearest].copy()


def _smooth(obj, weights, iterations):
    neighbors = [[] for _ in obj.data.vertices]
    for edge in obj.data.edges:
        a, b = edge.vertices
        neighbors[a].append(b)
        neighbors[b].append(a)
    out = weights.copy()
    for _ in range(iterations):
        nxt = out.copy()
        for index, linked in enumerate(neighbors):
            if not linked:
                continue
            nxt[index] = 0.5 * out[index] + 0.5 * out[linked].mean(axis=0)
        out = nxt
    totals = out.sum(axis=1, keepdims=True)
    totals[totals < 1e-8] = 1.0
    return out / totals


def _write_weights(obj, bones, weights):
    groups = []
    for name in bones:
        group = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
        groups.append(group)
    for vertex_index, row in enumerate(weights):
        for column, group in enumerate(groups):
            weight = float(row[column])
            if weight > 1e-5:
                group.add([vertex_index], weight, "REPLACE")


def _push_out(garment, body, arm, margin):
    body_points = _points(body)
    center = body_points[:, :2].mean(axis=0)
    body_radius = float(np.median(np.linalg.norm(body_points[:, :2] - center, axis=1)))
    pushed = 0
    inverse = garment.matrix_world.inverted()
    for vertex in garment.data.vertices:
        world = np.asarray(garment.matrix_world @ vertex.co, dtype=np.float64)
        radial = world[:2] - center
        dist = float(np.linalg.norm(radial))
        target = body_radius + margin
        moved = False
        if dist < target:
            if dist < 1e-8:
                radial = np.array([1.0, 0.0])
                dist = 1.0
            world[0] = center[0] + radial[0] / dist * target
            world[1] = center[1] + radial[1] / dist * target
            moved = True
        world, joint_moved = _joint_push(world, arm, body_radius * 0.45 + margin)
        if moved or joint_moved:
            vertex.co = inverse @ _vector(world)
            pushed += 1
    garment.data.update()
    return pushed


def _joint_push(world, arm, radius):
    moved = False
    for bone in arm.data.bones:
        if bone.name not in ("forearm_l", "forearm_r", "shin_l", "shin_r"):
            continue
        head = np.asarray(arm.matrix_world @ bone.head_local, dtype=np.float64)
        tail = np.asarray(arm.matrix_world @ bone.tail_local, dtype=np.float64)
        closest = _closest(world, head, tail)
        delta = world - closest
        dist = float(np.linalg.norm(delta))
        if dist < radius:
            if dist < 1e-8:
                delta = np.array([1.0, 0.0, 0.0])
                dist = 1.0
            world = closest + delta / dist * radius
            moved = True
    return world, moved


def _closest(point, head, tail):
    axis = tail - head
    length2 = float(np.dot(axis, axis))
    if length2 < 1e-12:
        return head
    t = float(np.clip(np.dot(point - head, axis) / length2, 0.0, 1.0))
    return head + t * axis


def _vector(values):
    from mathutils import Vector

    return Vector((float(values[0]), float(values[1]), float(values[2])))


def _hybrid(garment, simulated):
    points = _points(garment)
    low = float(points[:, 2].min())
    high = float(points[:, 2].max())
    span = max(high - low, 1e-6)
    if simulated == "hem":
        mask = points[:, 2] <= low + 0.25 * span
    elif simulated == "skirt":
        mask = points[:, 2] <= low + 0.45 * span
    else:
        mask = points[:, 2] >= high - 0.35 * span
    sim = garment.vertex_groups.get("sim") or garment.vertex_groups.new(name="sim")
    skin = garment.vertex_groups.get("skinned") or garment.vertex_groups.new(name="skinned")
    for index, flag in enumerate(mask):
        if flag:
            sim.add([index], 1.0, "REPLACE")
        else:
            skin.add([index], 1.0, "REPLACE")
    return int(np.count_nonzero(mask)), int(np.count_nonzero(~mask))


def _bind(garment, arm):
    modifier = garment.modifiers.get("Armature") or garment.modifiers.new("Armature", "ARMATURE")
    modifier.object = arm
    garment.parent = arm


def _sum_error(obj, bones):
    weights = _read_weights(obj, bones)
    return float(np.max(np.abs(weights.sum(axis=1) - 1.0)))


def _smoothness(obj, bones):
    weights = _read_weights(obj, bones)
    worst = 0.0
    for edge in obj.data.edges:
        a, b = edge.vertices
        worst = max(worst, float(np.max(np.abs(weights[a] - weights[b]))))
    return worst


def _clearance(garment, body):
    body_points = _points(body)
    center = body_points[:, :2].mean(axis=0)
    body_radius = float(np.min(np.linalg.norm(body_points[:, :2] - center, axis=1)))
    garment_points = _points(garment)
    radial = np.linalg.norm(garment_points[:, :2] - center, axis=1)
    return float(np.min(radial - body_radius))
