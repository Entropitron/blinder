# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Build a GNM head from a finished prediction job.

The provider writes parameters only. This module runs on the scene thread
when job status first sees a completed fit with import_to_scene set.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from . import builder, math_core, model, registry

_IMAGE_TASKS = {"fit_image", "fit_images"}


def import_prediction(directory: str | Path, parameters: dict) -> dict:
    """Create the head, optional cameras, and video keys. Returns object names."""
    root = Path(directory)
    archive_path = root / "gnm_params.npz"
    if not archive_path.is_file():
        raise FileNotFoundError(f"Prediction archive is missing: {archive_path}")
    with np.load(archive_path, allow_pickle=False) as archive:
        payload = {key: archive[key] for key in archive.files}
    task = _text(payload.get("task")) or "fit_image"
    if task == "predict_landmarks":
        return {"objects": [], "cameras": [], "task": task}
    variant = _text(payload.get("variant"))
    model_path = registry.resolve_model(None, variant if variant in ("head", "openxr_head") else None)
    head = model.load_model(model_path)
    identity = np.asarray(payload["identity"], dtype=np.float64).reshape(-1)
    if identity.shape != (head.identity_dim,):
        raise ValueError(
            f"Fitted identity has length {identity.shape[0]}, model expects {head.identity_dim}"
        )
    expression = _frames(payload["expression"], head.expression_dim, "expression")
    openxr = payload.get("openxr_weights")
    if openxr is not None:
        openxr_rows = np.asarray(openxr, dtype=np.float64)
        if openxr_rows.ndim == 1:
            openxr_rows = openxr_rows.reshape(1, -1)
        if openxr_rows.shape[-1] == head.expression_dim:
            expression = openxr_rows
    rotations = np.asarray(payload["rotations"], dtype=np.float64)
    if rotations.ndim == 2:
        rotations = rotations.reshape(1, rotations.shape[0], 3)
    if rotations.shape[1:] != (head.joint_count, 3):
        raise ValueError(
            f"Fitted rotations have shape {rotations.shape}, model expects (T, {head.joint_count}, 3)"
        )
    translation = np.asarray(payload["translation"], dtype=np.float64).reshape(-1, 3)
    frames = int(expression.shape[0])
    if rotations.shape[0] != frames or translation.shape[0] != frames:
        raise ValueError("Expression, rotation, and translation frame counts differ")
    name = str(parameters.get("name") or "GNMHead")
    blendshapes = str(parameters.get("blendshapes") or "auto")
    build_rig = bool(parameters.get("build_rig", True))
    materials = bool(parameters.get("materials", True))
    created = builder.create_head(
        name=name,
        model=str(model_path),
        identity=identity.tolist(),
        expression=expression[0].tolist(),
        rotations=rotations[0].reshape(-1).tolist(),
        translation=translation[0].tolist(),
        blendshapes=blendshapes,
        build_rig=build_rig,
        materials=materials,
    )
    if not created.get("ok"):
        raise RuntimeError(created.get("message") or "GNM head was not created")
    cameras = []
    if task in _IMAGE_TASKS and parameters.get("create_cameras", True):
        cameras = _create_cameras(name, payload, frames)
    if task == "fit_video" and frames > 1 and build_rig:
        fps = float(np.asarray(payload.get("fps", 24.0)).reshape(-1)[0] or 24.0)
        _keyframe_video(name, created.get("armature") or "", head, expression, rotations, translation, fps)
    objects = [created["name"]]
    if created.get("armature"):
        objects.append(created["armature"])
    objects.extend(cameras)
    return {"objects": objects, "cameras": cameras, "task": task, "frames": frames, "name": created["name"]}


def _text(value) -> str:
    if value is None:
        return ""
    array = np.asarray(value).reshape(-1)
    if array.size == 0:
        return ""
    return str(array[0])


def _frames(values, width: int, label: str) -> np.ndarray:
    array = np.asarray(values, dtype=np.float64)
    if array.ndim == 1:
        array = array.reshape(1, -1)
    if array.ndim != 2 or array.shape[1] != width:
        raise ValueError(f"Fitted {label} has shape {array.shape}, model expects (T, {width})")
    return array


def _create_cameras(head_name: str, payload: dict, frames: int) -> list[str]:
    import blinder
    from mathutils import Matrix

    intrinsics = np.asarray(payload["camera_intrinsics"], dtype=np.float64).reshape(frames, 3, 3)
    sizes = np.asarray(payload["image_sizes"], dtype=np.float64).reshape(frames, 2)
    rotations = np.asarray(payload.get("camera_rotation", np.zeros((frames, 3))), dtype=np.float64).reshape(frames, 3)
    positions = np.asarray(payload.get("camera_position", np.zeros((frames, 3))), dtype=np.float64).reshape(frames, 3)
    names = []
    for index in range(frames):
        width = max(float(sizes[index, 0]), 1.0)
        height = max(float(sizes[index, 1]), 1.0)
        fx = float(intrinsics[index, 0, 0]) or width
        fy = float(intrinsics[index, 1, 1]) or fx
        cx = float(intrinsics[index, 0, 2])
        cy = float(intrinsics[index, 1, 2])
        cam_name = f"{head_name}Camera" if frames == 1 else f"{head_name}Camera{index + 1}"
        data = blinder.data.cameras.new(f"{cam_name}_Data")
        data.sensor_fit = "HORIZONTAL"
        data.sensor_width = 36.0
        data.lens = fx * data.sensor_width / width
        data.shift_x = (cx - width * 0.5) / width
        # Image Y grows downward. Blender shift Y grows upward.
        data.shift_y = (height * 0.5 - cy) / width
        data.clip_start = 0.01
        data.clip_end = 100.0
        obj = blinder.data.objects.new(cam_name, data)
        blinder.context.scene.collection.objects.link(obj)
        obj.matrix_world = Matrix(_camera_matrix(rotations[index], positions[index]).tolist())
        obj["blinder_gnm_camera"] = json.dumps(
            {
                "intrinsics": intrinsics[index].tolist(),
                "image_size": [width, height],
                "rotation": rotations[index].tolist(),
                "position": positions[index].tolist(),
                "fy": fy,
            }
        )
        if index == 0:
            blinder.context.scene.camera = obj
        names.append(obj.name)
    return names


def _camera_matrix(rotation_aa: np.ndarray, position: np.ndarray) -> np.ndarray:
    """Place a Blender camera from a GNM world-to-camera pose.

    GNM stores an OpenCV camera: +Z forward, +Y down, in the Y-up head frame.
    Blender looks down local -Z with +Y up, in Z-up metres.
    """
    world_to_camera = math_core.axis_angle_to_matrix(rotation_aa)
    opencv_to_blender = np.diag([1.0, -1.0, -1.0])
    rotation = math_core.TO_BLENDER @ world_to_camera.T @ opencv_to_blender
    matrix = np.eye(4, dtype=np.float64)
    matrix[:3, :3] = rotation
    matrix[:3, 3] = math_core.to_blender(position)
    return matrix


def _keyframe_video(name, armature_name, head, expression, rotations, translation, fps: float) -> None:
    import blinder

    scene = blinder.context.scene
    scene.render.fps = max(1, int(round(fps)))
    scene.frame_start = 1
    scene.frame_end = int(expression.shape[0])
    obj = blinder.data.objects.get(name)
    arm = blinder.data.objects.get(armature_name) if armature_name else None
    if obj is None:
        raise ValueError(f"GNM head {name!r} is missing")
    for frame in range(1, int(expression.shape[0]) + 1):
        scene.frame_set(frame)
        builder.update_head(
            name,
            expression=expression[frame - 1].tolist(),
            rotations=rotations[frame - 1].reshape(-1).tolist(),
            translation=translation[frame - 1].tolist(),
        )
        blocks = obj.data.shape_keys.key_blocks if obj.data.shape_keys is not None else None
        if blocks is not None:
            for key_name in head.expression_names:
                if key_name in blocks:
                    blocks[key_name].keyframe_insert(data_path="value", frame=frame)
        if arm is not None:
            arm.keyframe_insert(data_path="location", frame=frame)
            for bone in arm.pose.bones:
                bone.rotation_mode = "QUATERNION"
                bone.keyframe_insert(data_path="rotation_quaternion", frame=frame)
                bone.keyframe_insert(data_path="location", frame=frame)
    scene.frame_set(1)
