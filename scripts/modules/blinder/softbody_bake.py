# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bake a soft-body character into game clips, runtime springs, or a VAT.

Pre-roll settles the simulation before the recorded clip. ``baked_bones``
writes jiggle keys and removes the temporary proxies. ``runtime_rig``
exports the rest rig with engine spring metadata. ``vat`` and
``point_cache`` write a cloth-compatible vertex animation texture.
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import numpy as np

_MODES = ("baked_bones", "runtime_rig", "vat", "point_cache")


def bake(
    output_dir: str,
    *,
    mesh: str,
    armature: str | None = None,
    mode: str = "baked_bones",
    frames: int = 12,
    preroll: int = 8,
    loop: bool = True,
) -> dict:
    """Evaluate the soft-body rig and export a game-ready clip or runtime asset."""
    import blinder
    from blinder.usd_package import package_usdz

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if mode not in _MODES:
        raise ValueError(f"mode must be one of {list(_MODES)}")
    if not isinstance(loop, bool):
        raise TypeError("loop must be a boolean")
    frames = _int(frames, "frames", 4, 48)
    preroll = _int(preroll, "preroll", 0, 48)
    obj = _mesh(mesh)
    arm = _armature(obj, armature)
    jiggle = _jiggle_bones(arm)
    if not jiggle and obj.vertex_groups.get("softbody_goal") is None:
        from blinder.softbody_rig import setup

        setup(str(Path(output_dir) / "rig"), mesh=obj.name, armature=arm.name, frames=max(frames, 4))
        jiggle = _jiggle_bones(arm)

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    files: dict[str, str] = {}
    samples = None
    seam = 0.0
    bounds = {"min": [0.0, 0.0, 0.0], "max": [0.0, 0.0, 0.0]}

    if mode == "runtime_rig":
        _rest_pose(arm)
        springs = _runtime_metadata(arm, jiggle)
        meta_path = out / "softbody_runtime.json"
        meta_path.write_text(json.dumps(springs, indent=2), encoding="utf-8")
        arm["blinder_softbody_rig"] = json.dumps(springs)
        files["metadata"] = str(meta_path)
        bounds = _bounds(_mesh_points(obj))
    else:
        samples = _simulate(obj, arm, jiggle, frames, preroll, loop)
        seam = _seam(samples)
        if loop and len(samples) > 1:
            samples[-1] = samples[0].copy()
        bounds = _bounds(samples.reshape(-1, 3))
        if mode == "baked_bones":
            _bake_bones(arm, jiggle, frames, preroll, loop)
            _strip_temps(obj, arm)
        if mode in {"vat", "point_cache"}:
            vat = _write_vat(out, samples)
            cache = out / "softbody_cache.usda"
            _write_cache(cache, samples, obj)
            files["vat"] = vat["path"]
            files["vat_meta"] = str(Path(vat["path"]).with_suffix(".json"))
            files["cache"] = str(cache)

    glb = out / "softbody_bake.glb"
    usda = out / "softbody_bake.usda"
    _export_character(glb, obj, arm, animated=mode == "baked_bones")
    _select_character(obj, arm)
    blinder.ops.wm.usd_export(filepath=str(usda), export_animation=mode == "baked_bones", selected_objects_only=True)
    packaged = package_usdz(str(usda), str(out / "usdz"))
    files.update({"glb": str(glb), "usd": str(usda), "usdz": packaged["filepath"]})
    return {
        "ok": True,
        "mesh": obj.name,
        "armature": arm.name,
        "mode": mode,
        "frames": frames,
        "preroll": preroll,
        "loop": loop,
        "jiggle_bones": jiggle,
        "loop_seam_delta": seam,
        "bounds": bounds,
        "vertices": int(samples.shape[1]) if samples is not None else len(obj.data.vertices),
        "files": files,
    }


def _mesh(name: str):
    import blinder

    if not isinstance(name, str) or not name:
        raise ValueError("mesh must be a nonempty object name")
    obj = blinder.data.objects.get(name)
    if obj is None or obj.type != "MESH":
        raise ValueError(f"mesh {name!r} was not found")
    return obj


def _armature(obj, name: str | None):
    import blinder

    if name:
        arm = blinder.data.objects.get(name)
        if arm is None or arm.type != "ARMATURE":
            raise ValueError(f"armature {name!r} was not found")
        return arm
    for mod in obj.modifiers:
        if mod.type == "ARMATURE" and mod.object is not None:
            return mod.object
    if obj.parent is not None and obj.parent.type == "ARMATURE":
        return obj.parent
    raise ValueError("armature is required when the mesh has no armature modifier")


def _jiggle_bones(arm) -> list[str]:
    return [bone.name for bone in arm.data.bones if bone.name.startswith("jiggle_")]


def _simulate(obj, arm, jiggle, frames, preroll, loop) -> np.ndarray:
    import blinder

    period = max(frames - 1, 1)
    warmup = preroll
    if loop:
        warmup = max(preroll, period * 6)
        warmup = ((warmup + period - 1) // period) * period
    total = warmup + frames
    _ensure_sim(obj, arm, jiggle, total)
    scene = blinder.context.scene
    scene.frame_start = 1
    scene.frame_end = total
    rest_z = float(arm.location.z)
    recorded = []
    for frame in range(1, total + 1):
        if loop:
            phase = ((frame - 1) % period) / float(period)
            arm.location.z = rest_z + 0.05 * math.sin(phase * math.tau)
        scene.frame_set(frame)
        if loop:
            phase = ((frame - 1) % period) / float(period)
            arm.location.z = rest_z + 0.05 * math.sin(phase * math.tau)
        blinder.context.view_layer.update()
        if frame > warmup:
            recorded.append(_mesh_points(obj))
            if jiggle:
                _key_pose(arm, jiggle, frame - warmup)
    arm.location.z = rest_z
    if not recorded:
        recorded.append(_mesh_points(obj))
    return np.stack(recorded, axis=0)


def _ensure_sim(obj, arm, jiggle, total) -> None:
    from blinder import softbody_rig

    _strip_temps(obj, arm, keep_constraints=False)
    if jiggle:
        pull, push, mass = 0.45, 0.35, 0.8
        raw = arm.get("blinder_softbody_rig")
        if isinstance(raw, str):
            try:
                springs = json.loads(raw).get("springs") or []
                if springs:
                    pull = float(springs[0].get("stiffness", pull))
                    push = float(springs[0].get("drag", push))
                    mass = float(springs[0].get("mass", mass))
            except json.JSONDecodeError:
                pass
        for name in jiggle:
            _stable_proxy(arm, name, pull, push, mass, total)
        return
    softbody_rig._mesh_softbody(obj, 0.22, 0.18, 0.45, total)
    for mod in obj.modifiers:
        if mod.type == "SOFT_BODY":
            mod.settings.goal_default = 0.85
            mod.settings.goal_spring = 0.7
            mod.settings.goal_friction = 0.5
            mod.settings.damping = 1.0


def _stable_proxy(arm, bone_name, pull, push, mass, frames) -> None:
    import blinder

    bone = arm.pose.bones[bone_name]
    head = arm.matrix_world @ bone.head
    tail = arm.matrix_world @ bone.tail
    side = (tail - head).cross(arm.matrix_world.to_3x3() @ bone.z_axis)
    if side.length < 1e-5:
        side = (tail - head).orthogonal()
    side.normalize()
    side *= 0.03
    lift = (tail - head).normalized() * 0.01 if (tail - head).length > 1e-5 else side
    verts = [
        tuple(head),
        tuple(head + side),
        tuple(head - side + lift),
        tuple(tail),
    ]
    faces = [(0, 1, 2), (0, 1, 3), (0, 2, 3), (1, 2, 3)]
    mesh = blinder.data.meshes.new(f"SoftbodyProxy_{bone_name}")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    proxy = blinder.data.objects.new(mesh.name, mesh)
    blinder.context.scene.collection.objects.link(proxy)
    group = proxy.vertex_groups.new(name="softbody_goal")
    group.add([0, 1, 2], 1.0, "REPLACE")
    group.add([3], 0.35, "REPLACE")
    mod = proxy.modifiers.new("Softbody", "SOFT_BODY")
    settings = mod.settings
    settings.use_goal = True
    settings.vertex_group_goal = "softbody_goal"
    settings.goal_min = 0.0
    settings.goal_max = 1.0
    settings.goal_default = 0.9
    settings.goal_spring = 0.7
    settings.goal_friction = 0.5
    settings.damping = 1.0
    settings.pull = pull
    settings.push = push
    settings.mass = mass
    settings.use_edges = True
    mod.point_cache.frame_start = 1
    mod.point_cache.frame_end = frames
    proxy.hide_render = True
    proxy.hide_set(True)
    proxy["blinder_softbody_proxy"] = True
    world = proxy.matrix_world.copy()
    proxy.parent = arm
    proxy.matrix_parent_inverse = arm.matrix_world.inverted()
    proxy.matrix_world = world

    tip = blinder.data.objects.new(f"SoftbodyTip_{bone_name}", None)
    blinder.context.scene.collection.objects.link(tip)
    tip.parent = proxy
    tip.parent_type = "VERTEX"
    tip.parent_vertices = [3, 0, 0]
    tip.hide_render = True
    tip.hide_set(True)
    tip["blinder_softbody_proxy"] = True
    pose = arm.pose.bones[bone_name]
    for constraint in list(pose.constraints):
        if constraint.name.startswith("Softbody"):
            pose.constraints.remove(constraint)
    constraint = pose.constraints.new("STRETCH_TO")
    constraint.name = "SoftbodySpring"
    constraint.target = tip
    constraint.volume = "NO_VOLUME"
    blinder.context.view_layer.update()


def _key_pose(arm, jiggle, frame) -> None:
    import blinder

    if arm.animation_data is None:
        arm.animation_data_create()
    if arm.animation_data.action is None:
        arm.animation_data.action = blinder.data.actions.new(f"{arm.name}_softbody")
    for name in jiggle:
        bone = arm.pose.bones[name]
        bone.rotation_mode = "QUATERNION"
        bone.keyframe_insert("location", frame=frame)
        bone.keyframe_insert("rotation_quaternion", frame=frame)
        bone.keyframe_insert("scale", frame=frame)


def _bake_bones(arm, jiggle, frames, preroll, loop) -> None:
    import blinder

    scene = blinder.context.scene
    if loop and frames > 1 and jiggle:
        scene.frame_set(1)
        blinder.context.view_layer.update()
        start = {
            name: (
                arm.pose.bones[name].location.copy(),
                arm.pose.bones[name].rotation_quaternion.copy(),
                arm.pose.bones[name].scale.copy(),
            )
            for name in jiggle
        }
        for name, (location, rotation, scale) in start.items():
            bone = arm.pose.bones[name]
            bone.location = location
            bone.rotation_quaternion = rotation
            bone.scale = scale
            bone.keyframe_insert("location", frame=frames)
            bone.keyframe_insert("rotation_quaternion", frame=frames)
            bone.keyframe_insert("scale", frame=frames)
    scene.frame_start = 1
    scene.frame_end = frames
    _ = preroll


def _strip_temps(obj, arm, keep_constraints: bool = False) -> None:
    import blinder

    if not keep_constraints:
        for bone in arm.pose.bones:
            for constraint in list(bone.constraints):
                if constraint.name.startswith("Softbody"):
                    bone.constraints.remove(constraint)
    for item in list(blinder.data.objects):
        if item.get("blinder_softbody_proxy"):
            blinder.data.objects.remove(item, do_unlink=True)
    if not keep_constraints:
        for mod in list(obj.modifiers):
            if mod.type == "SOFT_BODY":
                obj.modifiers.remove(mod)


def _rest_pose(arm) -> None:
    import blinder

    for bone in arm.pose.bones:
        for constraint in bone.constraints:
            if constraint.name.startswith("Softbody"):
                constraint.mute = True
        bone.matrix_basis.identity()
    blinder.context.scene.frame_set(1)
    blinder.context.view_layer.update()


def _runtime_metadata(arm, jiggle) -> dict:
    springs = []
    raw = arm.get("blinder_softbody_rig")
    if isinstance(raw, str):
        try:
            springs = list(json.loads(raw).get("springs") or [])
        except json.JSONDecodeError:
            springs = []
    if not springs:
        for name in jiggle:
            bone = arm.data.bones[name]
            springs.append(
                {
                    "bone": name,
                    "parent": bone.parent.name if bone.parent else None,
                    "stiffness": 0.45,
                    "drag": 0.35,
                    "mass": 0.8,
                    "hit_radius": 0.03,
                }
            )
    joints = [
        {
            "node": item["bone"],
            "hitRadius": item.get("hit_radius", 0.03),
            "stiffness": item.get("stiffness", 0.45),
            "dragForce": item.get("drag", 0.35),
            "gravityPower": 1.0,
        }
        for item in springs
    ]
    return {
        "version": 1,
        "armature": arm.name,
        "springs": springs,
        "engines": {
            "vrm": {"specVersion": "1.0", "springs": [{"name": item["bone"], "joints": [joint]} for item, joint in zip(springs, joints)]},
            "unreal": {
                "type": "AnimDynamics",
                "bodies": [
                    {
                        "bone": item["bone"],
                        "boundBone": item.get("parent"),
                        "linearDamping": item.get("drag", 0.35),
                        "angularDamping": item.get("drag", 0.35),
                    }
                    for item in springs
                ],
            },
            "unity": {
                "type": "SpringBone",
                "bones": [
                    {
                        "bone": item["bone"],
                        "stiffness": item.get("stiffness", 0.45),
                        "drag": item.get("drag", 0.35),
                        "radius": item.get("hit_radius", 0.03),
                    }
                    for item in springs
                ],
            },
            "godot": {
                "type": "SpringBoneSimulator3D",
                "bones": [
                    {
                        "bone": item["bone"],
                        "stiffness": item.get("stiffness", 0.45),
                        "drag": item.get("drag", 0.35),
                        "radius": item.get("hit_radius", 0.03),
                    }
                    for item in springs
                ],
            },
        },
    }


def _mesh_points(obj) -> np.ndarray:
    import blinder

    deps = blinder.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(deps)
    matrix = np.array(evaluated.matrix_world, dtype=np.float64)
    local = np.array([vert.co[:] for vert in evaluated.data.vertices], dtype=np.float64)
    if local.size == 0:
        return np.zeros((0, 3))
    homo = np.concatenate([local, np.ones((len(local), 1))], axis=1)
    return (homo @ matrix.T)[:, :3]


def _seam(samples: np.ndarray) -> float:
    if len(samples) < 2:
        return 0.0
    return float(np.max(np.linalg.norm(samples[0] - samples[-1], axis=1)))


def _bounds(points: np.ndarray) -> dict:
    if points.size == 0 or not np.isfinite(points).all():
        raise ValueError("soft-body samples must be finite")
    return {"min": points.min(axis=0).tolist(), "max": points.max(axis=0).tolist()}


def _write_vat(out: Path, samples: np.ndarray) -> dict:
    rest = samples[0]
    offsets = samples - rest
    bounds = np.stack([offsets.reshape(-1, 3).min(axis=0), offsets.reshape(-1, 3).max(axis=0)])
    span = np.maximum(bounds[1] - bounds[0], 1e-8)
    encoded = (offsets - bounds[0]) / span
    path = out / "softbody_vat.exr"
    _write_exr(path, encoded)
    meta = {
        "frames": int(samples.shape[0]),
        "vertices": int(samples.shape[1]),
        "min": bounds[0].tolist(),
        "max": bounds[1].tolist(),
    }
    path.with_suffix(".json").write_text(json.dumps(meta), encoding="utf-8")
    return {"path": str(path), "bounds": meta}


def _write_exr(path: Path, rgb: np.ndarray) -> None:
    import blinder

    height, width = rgb.shape[:2]
    image = blinder.data.images.new(path.stem, width, height, alpha=False, float_buffer=True)
    try:
        image.colorspace_settings.name = "Non-Color"
        pixels = np.ones((height, width, 4), dtype=np.float32)
        pixels[..., :3] = np.clip(rgb, 0.0, 1.0).astype(np.float32)
        image.pixels.foreach_set(np.ascontiguousarray(pixels).ravel())
        image.filepath_raw = str(path)
        image.file_format = "OPEN_EXR"
        image.save()
    finally:
        blinder.data.images.remove(image)


def _write_cache(path: Path, samples: np.ndarray, obj) -> None:
    faces = [tuple(poly.vertices) for poly in obj.data.polygons]
    counts = ", ".join(str(len(face)) for face in faces)
    indices = ", ".join(str(index) for face in faces for index in face)
    frames = []
    for frame, points in enumerate(samples):
        body = ", ".join(f"({p[0]:.5f}, {p[1]:.5f}, {p[2]:.5f})" for p in points)
        frames.append(f"        {frame}: [{body}]")
    text = "\n".join(
        [
            "#usda 1.0",
            "(",
            '    defaultPrim = "SoftBody"',
            "    startTimeCode = 0",
            f"    endTimeCode = {len(samples) - 1}",
            "    timeCodesPerSecond = 24",
            "    metersPerUnit = 1",
            '    upAxis = "Z"',
            ")",
            'def Mesh "SoftBody" {',
            f"    int[] faceVertexCounts = [{counts}]",
            f"    int[] faceVertexIndices = [{indices}]",
            "    point3f[] points.timeSamples = {",
            *frames,
            "    }",
            "}",
            "",
        ]
    )
    path.write_text(text, encoding="utf-8")


def _select_character(mesh, arm) -> None:
    import blinder

    view = blinder.context.view_layer
    for item in view.objects:
        item.select_set(False)
    mesh.select_set(True)
    arm.select_set(True)
    view.objects.active = arm


def _export_character(path: Path, mesh, arm, *, animated: bool) -> None:
    import blinder

    _select_character(mesh, arm)
    blinder.ops.export_scene.gltf(
        filepath=str(path),
        export_format="GLB",
        export_extras=True,
        export_skins=True,
        export_animations=animated,
        use_selection=True,
    )


def _int(value, name, low, high) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not low <= value <= high:
        raise ValueError(f"{name} must be an integer from {low} to {high}")
    return value
