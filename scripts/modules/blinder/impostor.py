# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Prelit orthographic impostor atlas for a far, static mesh.

The card is a distant stand-in for one authored mesh and its static mesh
children, such as a Lumen Lane tree in Scene IR (Z-up metres). It is not a
near-field mesh, not a skinned or wind-driven plant, and not a Y-up glTF bake.

Lighting is baked. A fixed world sun, slightly in front of azimuth 0 and above
the mesh, plus a dim grey world, shades every tile. Display the chosen tile
unlit. A later sun, time of day, or weather change will not match, because the
atlas stores shaded color and has no normals or albedo. ``relightable`` is
false.

Cameras sit on the horizon and orbit +Z. Azimuth 0 puts the camera on -Y,
looking toward +Y, with image right +X and image up +Z. That is the same
azimuth as the headless renderer's front view. The projection is orthographic
and the film is transparent. Framing is one shared square: the larger of the
vertical half-extent and the horizontal diagonal of the world bounds, with no
extra world margin. Texel padding repeats each tile's edge so a bilinear
sample at the tile border stays in that view.

View selection, with the camera position relative to the card center:

    yaw = degrees(atan2(x, -y)) wrapped to [0, 360)
    index = floor(yaw / step + 0.5) mod count

An exact halfway angle selects the next view. ``impostor.json`` carries the
basis, pivot, scale, and tile rectangles. ``atlas.digest`` is the SHA-256 of
``atlas.png``. ``receipt`` is the SHA-256 of the canonical manifest with that
field removed. The tool result's ``manifest_digest`` is the SHA-256 of the
exact ``impostor.json`` bytes, including the trailing newline. Neither digest
nor the receipt is a digital signature. The file stores no absolute
paths. ``output_dir`` must not already exist. The finished package is written
in its own temporary directory beside that path and renamed into place in
one step. A failure removes only that temporary directory. The scene's
objects, materials, world, and render settings are put back before the
rename and before the call returns.
"""

from __future__ import annotations

import errno
import hashlib
import json
import math
import os
import shutil
import tempfile
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from . import api
from . import render as render_mod
from . import textures as textures_mod

VIEW_MIN = 4
VIEW_MAX = 16
RESOLUTION_MIN = 16
RESOLUTION_MAX = 128
PADDING_MIN = 1
PADDING_MAX = 8
SAMPLE_MIN = 1
SAMPLE_MAX = 4
HOLDOUT_MAX = 2
FRAME_PADDING = 0.0
ELEVATION_DEG = 0.0

# Photons travel toward +Y and down, so azimuth 0 (camera on -Y) sees the lit side.
# Unit vector of (0.22, 0.42, -0.88), rounded to 6 decimals.
SUN_TRAVEL = (0.220088, 0.420168, -0.880352)
SUN_ENERGY = 5.0
SUN_COLOR = (1.0, 0.97, 0.92)
WORLD_COLOR = (0.62, 0.68, 0.74, 1.0)
WORLD_STRENGTH = 0.15

SELECTION_FORMULA = (
    "yaw = degrees(atan2(camera_x - center_x, -(camera_y - center_y))) mod 360; "
    "index = floor(yaw / step_degrees + 0.5) mod view_count; "
    "an exact halfway yaw selects the next view"
)

def bake_impostor(
    output_dir: str,
    target: str,
    views: int = 8,
    resolution: int = 64,
    padding: int = 2,
    samples: int = 1,
    holdout_azimuths: Sequence[float] | None = None,
) -> dict[str, Any]:
    """Bake ``target`` into ``output_dir``/atlas.png and impostor.json.

    ``holdout_azimuths`` are extra orthographic renders written beside the atlas
    for measurement. They are not tiles and they are not part of the manifest.
    At most two, and none may match a baked azimuth. ``output_dir`` must not
    already exist. A failed bake removes the staged package and leaves the
    scene as it was.
    """
    view_count = _bounded_int("views", views, VIEW_MIN, VIEW_MAX)
    pixels = _bounded_int("resolution", resolution, RESOLUTION_MIN, RESOLUTION_MAX)
    gutter = _bounded_int("padding", padding, PADDING_MIN, PADDING_MAX)
    sample_count = _bounded_int("samples", samples, SAMPLE_MIN, SAMPLE_MAX)
    azimuths = tuple(i * (360.0 / view_count) for i in range(view_count))
    holdouts = _holdouts(holdout_azimuths, azimuths)
    root = _prepare_dir(output_dir)
    obj, members = _static_members(target)

    import blinder

    scene = blinder.context.scene
    if scene is None:
        raise RuntimeError("No active scene available")
    before = _fingerprint(scene)
    before_images = {image.name for image in blinder.data.images}
    renders: Path | None = None
    snapshot = None
    hidden: list[tuple[str, bool]] = []
    created_names: list[str] = []
    temp_world = None
    try:
        renders = Path(tempfile.mkdtemp(prefix="blinder_impostor_"))
        with tempfile.TemporaryDirectory(dir=root.parent, prefix=f".{root.name}.impostor-stage-") as staged:
            stage = Path(staged)
            try:
                snapshot = _render_snapshot(scene)
                center, scale, bounds = _frame(members)
                origin = _origin(obj)
                _configure(scene, pixels, sample_count)
                _hide_others(members, hidden)
                _sun, camera = _create_rig(scene, center, scale, created_names)
                temp_world = _replace_world(scene)
                tiles = [
                    _render_tile(
                        scene, camera, center, scale, bounds, azimuth, renders / f"view_{index}.png"
                    )
                    for index, azimuth in enumerate(azimuths)
                ]
                holdout_tiles = [
                    _render_tile(
                        scene, camera, center, scale, bounds, azimuth, renders / f"holdout_{index}.png"
                    )
                    for index, azimuth in enumerate(holdouts)
                ]
                atlas, width, height, cols, rows, pitch, rects = _pack(tiles, pixels, gutter)
                atlas_path = stage / "atlas.png"
                textures_mod._write_png(str(atlas_path), atlas, depth=8)
                atlas_digest = hashlib.sha256(atlas_path.read_bytes()).hexdigest()
                holdout_files = []
                for index, tile in enumerate(holdout_tiles):
                    name = f"holdout_{index}.png"
                    textures_mod._write_png(str(stage / name), tile, depth=8)
                    holdout_files.append({"azimuth_deg": _num(holdouts[index]), "file": name})
                manifest = _manifest(
                    target=obj.name,
                    members=[member.name for member in members],
                    bounds=bounds,
                    center=center,
                    origin=origin,
                    scale=scale,
                    azimuths=azimuths,
                    rects=rects,
                    pixels=pixels,
                    gutter=gutter,
                    samples=sample_count,
                    width=width,
                    height=height,
                    cols=cols,
                    rows=rows,
                    pitch=pitch,
                    atlas_digest=atlas_digest,
                )
                manifest_bytes = _canonical(manifest) + b"\n"
                (stage / "impostor.json").write_bytes(manifest_bytes)
                manifest_digest = hashlib.sha256(manifest_bytes).hexdigest()
                _paths_are_portable(manifest)
            finally:
                if snapshot is not None:
                    _cleanup_rig(scene, created_names, temp_world, snapshot)
                _restore_hidden(hidden)
                _drop_new_images(before_images)
            if _fingerprint(scene) != before:
                raise RuntimeError("Impostor bake left scene changes")
            _rename_exclusive(stage, root)
    finally:
        if renders is not None:
            shutil.rmtree(renders, ignore_errors=True)
    return {
        "atlas": "atlas.png",
        "manifest": "impostor.json",
        "views": view_count,
        "resolution": pixels,
        "padding": gutter,
        "samples": sample_count,
        "atlas_digest": atlas_digest,
        "manifest_digest": manifest_digest,
        "receipt": manifest["receipt"],
        "relightable": False,
        "lighting": "prelit",
        "holdouts": holdout_files,
        "scene_unchanged": True,
    }


def _bounded_int(name: str, value: Any, low: int, high: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < low or value > high:
        raise ValueError(f"{name} must be an integer from {low} to {high}, got {value!r}")
    return value


def _holdouts(raw: Sequence[float] | None, azimuths: Sequence[float]) -> tuple[float, ...]:
    if raw is None:
        return ()
    if isinstance(raw, (str, bytes)) or not isinstance(raw, (list, tuple)):
        raise TypeError("holdout_azimuths must be a list of degrees")
    if len(raw) > HOLDOUT_MAX:
        raise ValueError(f"holdout_azimuths accepts at most {HOLDOUT_MAX} views, got {len(raw)}")
    baked = {_wrap(azimuth) for azimuth in azimuths}
    chosen: list[float] = []
    for item in raw:
        if isinstance(item, bool) or not isinstance(item, (int, float)):
            raise TypeError(f"holdout azimuth must be a number, got {item!r}")
        degree = float(item)
        if not math.isfinite(degree):
            raise ValueError(f"holdout azimuth must be finite, got {item!r}")
        wrapped = _wrap(degree)
        if any(abs(wrapped - existing) < 1e-3 or abs(wrapped - existing) > 359.999 for existing in baked):
            raise ValueError(f"holdout azimuth {degree} matches a baked view")
        if any(abs(wrapped - existing) < 1e-3 for existing in chosen):
            raise ValueError(f"duplicate holdout azimuth {degree}")
        chosen.append(wrapped)
    return tuple(chosen)


def _wrap(degrees: float) -> float:
    return float(degrees) % 360.0


def _prepare_dir(output_dir: str) -> Path:
    if not isinstance(output_dir, str) or not output_dir.strip():
        raise ValueError("output_dir must be a non-empty directory path")
    if "\x00" in output_dir:
        raise ValueError("output_dir must not contain NUL")
    root = Path(output_dir)
    if os.path.lexists(root):
        raise ValueError("output_dir must be a new directory and must not already exist")
    parent = root.parent
    if not parent.is_dir():
        raise ValueError("output_dir parent must exist")
    return root


def _rename_exclusive(stage: Path, root: Path) -> None:
    """Rename the staged directory onto ``root`` without replacing it.

    ``os.rename`` publishes the directory in one step on the same filesystem.
    It leaves a non-empty destination in place. An existing path, including a
    symlink, is rejected first so an empty directory or a file is not replaced.
    """
    if os.path.lexists(root):
        raise ValueError("output_dir must be a new directory and must not already exist")
    try:
        os.rename(stage, root)
    except OSError as exc:
        if exc.errno in (errno.EEXIST, errno.ENOTEMPTY):
            raise ValueError("output_dir must be a new directory and must not already exist") from exc
        raise


def _static_members(target: str):
    if not isinstance(target, str) or not target.strip():
        raise ValueError("target must be a mesh object name")
    try:
        root = api.get_object(target)
    except KeyError as exc:
        raise ValueError(str(exc)) from exc
    members = [root, *list(root.children_recursive)]
    for obj in members:
        _require_static_mesh(obj)
    return root, members


def _require_static_mesh(obj) -> None:
    if obj.type != "MESH" or obj.data is None:
        raise ValueError(f"{obj.name} is {obj.type}, not a static mesh")
    if obj.library is not None or getattr(obj, "override_library", None) is not None:
        raise ValueError(f"{obj.name} is linked or overridden and cannot be baked")
    if obj.hide_render:
        raise ValueError(f"{obj.name} is hidden from render")
    if obj.parent is not None and obj.parent.type == "ARMATURE":
        raise ValueError(f"{obj.name} is parented to an armature")
    if len(obj.modifiers) or len(getattr(obj, "particle_systems", ())):
        raise ValueError(f"{obj.name} has modifiers or particles; impostors need a static mesh")
    if len(obj.constraints) or getattr(obj, "rigid_body", None) is not None:
        raise ValueError(f"{obj.name} has constraints or rigid body")
    animation = obj.animation_data
    if animation is not None and (
        animation.action is not None or len(animation.nla_tracks) or len(animation.drivers)
    ):
        raise ValueError(f"{obj.name} is animated; impostors need a static mesh")
    if obj.data.shape_keys is not None:
        raise ValueError(f"{obj.name} has shape keys")
    if len(obj.data.polygons) < 1:
        raise ValueError(f"{obj.name} has no faces")


def _frame(members) -> tuple[list[float], float, dict[str, list[float]]]:
    from mathutils import Vector

    minimum = [math.inf, math.inf, math.inf]
    maximum = [-math.inf, -math.inf, -math.inf]
    for obj in members:
        corners = [obj.matrix_world @ Vector(corner) for corner in obj.bound_box]
        for corner in corners:
            for axis in range(3):
                minimum[axis] = min(minimum[axis], float(corner[axis]))
                maximum[axis] = max(maximum[axis], float(corner[axis]))
    if not all(math.isfinite(value) for value in minimum + maximum):
        raise ValueError("target bounds are not finite")
    center = [(minimum[axis] + maximum[axis]) * 0.5 for axis in range(3)]
    half = [(maximum[axis] - minimum[axis]) * 0.5 for axis in range(3)]
    if max(half) <= 1e-5:
        raise ValueError("target bounds are empty")
    radius = max(math.hypot(half[0], half[1]), half[2])
    scale = 2.0 * radius * (1.0 + FRAME_PADDING)
    bounds = {"min": [_num(value) for value in minimum], "max": [_num(value) for value in maximum]}
    return [_num(value) for value in center], _num(scale), bounds


def _origin(obj) -> list[float]:
    point = obj.matrix_world.translation
    return [_num(point.x), _num(point.y), _num(point.z)]


def _configure(scene, resolution: int, samples: int) -> None:
    render_mod.configure_render(
        device="CPU",
        samples=samples,
        resolution=(resolution, resolution),
        transparent=True,
        use_denoising=False,
        file_format="PNG",
        color_mode="RGBA",
        color_depth="8",
    )
    scene.render.pixel_aspect_x = 1.0
    scene.render.pixel_aspect_y = 1.0
    scene.render.use_sequencer = False
    scene.render.use_compositing = False
    scene.cycles.use_adaptive_sampling = False
    scene.cycles.use_denoising = False
    view = scene.view_settings
    view.view_transform = "Standard"
    view.look = "None"
    view.exposure = 0.0
    view.gamma = 1.0
    if hasattr(view, "use_curve_mapping"):
        view.use_curve_mapping = False


def _hide_others(members, hidden: list[tuple[str, bool]]) -> None:
    keep = {obj.name for obj in members}
    import blinder

    for obj in blinder.data.objects:
        if obj.name in keep or obj.hide_render:
            continue
        hidden.append((obj.name, False))
        obj.hide_render = True


def _restore_hidden(hidden: list[tuple[str, bool]]) -> None:
    import blinder

    for name, flag in hidden:
        obj = blinder.data.objects.get(name)
        if obj is not None:
            obj.hide_render = flag


def _create_rig(scene, center, scale, created_names):
    import blinder
    from mathutils import Vector

    distance = max(scale * 2.0, 1.0)
    camera_data = blinder.data.cameras.new("__blinder_impostor_cam_data")
    camera_data.type = "ORTHO"
    camera_data.ortho_scale = float(scale)
    camera_data.clip_start = 0.01
    camera_data.clip_end = max(distance * 8.0, 100.0)
    camera_data.shift_x = 0.0
    camera_data.shift_y = 0.0
    camera_data.sensor_fit = "AUTO"
    camera = blinder.data.objects.new("__blinder_impostor_cam", camera_data)
    scene.collection.objects.link(camera)
    created_names.append(camera.name)
    scene.camera = camera

    travel = Vector(SUN_TRAVEL)
    sun = api.create_light(
        "__blinder_impostor_sun",
        light_type="SUN",
        energy=SUN_ENERGY,
        color=SUN_COLOR,
        location=(0.0, 0.0, 0.0),
        rotation=tuple(travel.to_track_quat("-Z", "Y").to_euler()),
    )
    created_names.append(sun.name)
    _place_camera(camera, center, scale, 0.0)
    return sun, camera


def _place_camera(camera, center, scale, azimuth: float) -> None:
    from mathutils import Matrix, Vector

    direction, right, up = _basis(azimuth)
    distance = max(float(scale) * 2.0, 1.0)
    camera.location = Vector(
        (
            center[0] + direction[0] * distance,
            center[1] + direction[1] * distance,
            center[2] + direction[2] * distance,
        )
    )
    rotation = Matrix(
        (
            (right[0], up[0], direction[0]),
            (right[1], up[1], direction[1]),
            (right[2], up[2], direction[2]),
        )
    )
    camera.rotation_euler = rotation.to_euler("XYZ")


def _replace_world(scene):
    import blinder

    world = blinder.data.worlds.new("__blinder_impostor_world")
    world.use_nodes = True
    background = next((node for node in world.node_tree.nodes if node.type == "BACKGROUND"), None)
    if background is None:
        raise RuntimeError("Impostor world is missing a background shader")
    background.inputs["Color"].default_value = WORLD_COLOR
    background.inputs["Strength"].default_value = WORLD_STRENGTH
    scene.world = world
    return world


def _render_tile(scene, camera, center, scale, bounds, azimuth: float, path: Path) -> np.ndarray:
    import blinder

    _place_camera(camera, center, scale, azimuth)
    scene.render.filepath = str(path)
    blinder.ops.render.render(write_still=True)
    written = path if path.is_file() else _single_frame(path)
    # Byte pixels stay in their encoded values. The buffer is bottom-up;
    # the atlas PNG and the manifest are top-down, with +Z toward row 0.
    rgba = np.flipud(np.ascontiguousarray(render_mod._load_rgba(str(written), linear=False)))
    _assert_tile(rgba, center, scale, bounds, scene.render.resolution_y)
    return rgba


def _projected_row(z: float, center_z: float, scale: float, height: int) -> int:
    vertical = (float(z) - float(center_z)) / float(scale)
    row = int(round((0.5 - vertical) * height - 0.5))
    return min(height - 1, max(0, row))


def _assert_tile(rgba: np.ndarray, center, scale, bounds, resolution: int) -> None:
    if rgba.ndim != 3 or rgba.shape[2] != 4 or rgba.shape[0] != resolution or rgba.shape[1] != resolution:
        raise RuntimeError(f"Impostor tile is {getattr(rgba, 'shape', None)}, expected {resolution}x{resolution} RGBA")
    alpha = rgba[:, :, 3]
    if float(alpha.max()) < 0.5:
        raise RuntimeError("Impostor tile has no opaque coverage")
    if float(alpha.min()) > 0.02:
        raise RuntimeError("Impostor tile has no transparent background")
    opaque_rows = np.where(alpha.max(axis=1) >= 0.5)[0]
    if opaque_rows.size == 0:
        raise RuntimeError("Impostor tile has no opaque coverage")
    high_row = _projected_row(bounds["max"][2], center[2], scale, resolution)
    low_row = _projected_row(bounds["min"][2], center[2], scale, resolution)
    if abs(int(opaque_rows[0]) - high_row) > 3 or abs(int(opaque_rows[-1]) - low_row) > 3:
        raise RuntimeError(
            "Impostor tile does not keep +Z toward the top of the image "
            f"(opaque rows {int(opaque_rows[0])}..{int(opaque_rows[-1])}, expected {high_row}..{low_row})"
        )


def _single_frame(path: Path) -> Path:
    matches = sorted(path.parent.glob(path.stem + "*" + path.suffix))
    if len(matches) == 1:
        return matches[0]
    raise RuntimeError(f"Render did not write {path.name}")


def _basis(azimuth: float) -> tuple[tuple[float, float, float], tuple[float, float, float], tuple[float, float, float]]:
    radians = math.radians(azimuth)
    direction = (math.sin(radians), -math.cos(radians), 0.0)
    forward = (-direction[0], -direction[1], -direction[2])
    right = _norm(_cross(forward, (0.0, 0.0, 1.0)))
    up = _norm(_cross(right, forward))
    return direction, right, up


def _cross(left, right):
    return (
        left[1] * right[2] - left[2] * right[1],
        left[2] * right[0] - left[0] * right[2],
        left[0] * right[1] - left[1] * right[0],
    )


def _norm(vector):
    length = math.sqrt(vector[0] * vector[0] + vector[1] * vector[1] + vector[2] * vector[2])
    if length <= 1e-12:
        raise ValueError("camera basis is degenerate")
    return (vector[0] / length, vector[1] / length, vector[2] / length)


def _pack(tiles: list[np.ndarray], resolution: int, padding: int):
    count = len(tiles)
    columns = math.ceil(math.sqrt(count))
    rows = math.ceil(count / columns)
    pitch = resolution + 2 * padding
    width = columns * pitch
    height = rows * pitch
    if width > 2048 or height > 2048:
        raise ValueError(f"atlas {width}x{height} exceeds the 2048 pixel bound")
    atlas = np.zeros((height, width, 4), dtype=np.float64)
    rects = []
    for index, tile in enumerate(tiles):
        if tile.shape != (resolution, resolution, 4):
            raise RuntimeError(f"Impostor tile is {tile.shape}, expected {resolution}x{resolution} RGBA")
        padded = np.pad(tile, ((padding, padding), (padding, padding), (0, 0)), mode="edge")
        column = index % columns
        row = index // columns
        y0 = row * pitch
        x0 = column * pitch
        atlas[y0 : y0 + pitch, x0 : x0 + pitch] = padded
        rects.append({"x": x0 + padding, "y": y0 + padding, "width": resolution, "height": resolution})
    return atlas, width, height, columns, rows, pitch, rects


def _manifest(
    *,
    target,
    members,
    bounds,
    center,
    origin,
    scale,
    azimuths,
    rects,
    pixels,
    gutter,
    samples,
    width,
    height,
    cols,
    rows,
    pitch,
    atlas_digest,
) -> dict[str, Any]:
    views = []
    for index, azimuth in enumerate(azimuths):
        direction, right, up = _basis(azimuth)
        rect = rects[index]
        views.append(
            {
                "index": index,
                "azimuth_deg": _num(azimuth),
                "elevation_deg": ELEVATION_DEG,
                "camera_direction": [_num(value) for value in direction],
                "image_right": [_num(value) for value in right],
                "image_up": [_num(value) for value in up],
                "rect": rect,
                "uv": {
                    "u0": _fine(rect["x"] / width),
                    "v0": _fine(rect["y"] / height),
                    "u1": _fine((rect["x"] + rect["width"]) / width),
                    "v1": _fine((rect["y"] + rect["height"]) / height),
                    "origin": "top_left",
                    "v": "down",
                },
            }
        )
    body: dict[str, Any] = {
        "version": 1,
        "kind": "vegetation_impostor",
        "units": "meters",
        "up": "Z",
        "space": "Scene IR Z-up metres. Not a Y-up glTF bake.",
        "use": (
            "Far stand-in for one static mesh, such as a Lumen Lane tree. "
            "Draw the selected tile unlit on a vertical card when the camera is far. "
            "Do not use it up close, for wind or skinning, or under a moving sun."
        ),
        "target": target,
        "members": members,
        "lighting": {
            "baked": "prelit",
            "relightable": False,
            "display": "unlit",
            "sun_direction": list(SUN_TRAVEL),
            "sun_energy": SUN_ENERGY,
            "sun_color": list(SUN_COLOR),
            "world_color": list(WORLD_COLOR),
            "world_strength": WORLD_STRENGTH,
            "note": (
                "The sun is fixed in the world and does not follow the camera. "
                "Photons travel toward +Y and down, so azimuth 0 is the lit side. "
                "Shaded color is in the texels. There is no normal or albedo map."
            ),
        },
        "renderer": {
            "engine": "cycles",
            "camera": "orthographic",
            "device": "CPU",
            "samples": samples,
            "denoising": False,
            "transparent": True,
            "elevation_deg": ELEVATION_DEG,
        },
        "basis": {
            "up": [0, 0, 1],
            "azimuth_zero_camera": [0, -1, 0],
            "image_right_at_zero": [1, 0, 0],
            "image_up": [0, 0, 1],
            "handedness": "right",
        },
        "pivot": {
            "mesh_origin": origin,
            "card_center": center,
            "origin_in_card": [_num(origin[axis] - center[axis]) for axis in range(3)],
        },
        "scale": {"width_m": scale, "height_m": scale},
        "frame_padding": FRAME_PADDING,
        "texel_padding": gutter,
        "padding": (
            "Each tile repeats its edge texels into its own gutter. "
            "Sample inside rect. Neighbors do not share texels."
        ),
        "bounds": bounds,
        "selection": {
            "step_degrees": _num(360.0 / len(azimuths)),
            "azimuths": [_num(azimuth) for azimuth in azimuths],
            "formula": SELECTION_FORMULA,
        },
        "grid": {"columns": cols, "rows": rows, "pitch": pitch},
        "views": views,
        "atlas": {
            "file": "atlas.png",
            "width": width,
            "height": height,
            "digest": atlas_digest,
            "algorithm": "sha256",
        },
    }
    body["receipt"] = hashlib.sha256(
        _canonical({key: value for key, value in body.items() if key != "receipt"})
    ).hexdigest()
    return body


def _paths_are_portable(value: Any) -> None:
    if isinstance(value, dict):
        for item in value.values():
            _paths_are_portable(item)
        return
    if isinstance(value, list):
        for item in value:
            _paths_are_portable(item)
        return
    if isinstance(value, str) and (value.startswith("/") or value.startswith("\\") or ":" in value[1:3]):
        raise RuntimeError("Impostor manifest contains a filesystem path")


def _canonical(value: dict[str, Any]) -> bytes:
    return json.dumps(value, sort_keys=True, allow_nan=False, separators=(",", ":")).encode()


def _num(value: float) -> float:
    rounded = round(float(value), 6)
    if rounded == 0:
        return 0.0
    return rounded


def _fine(value: float) -> float:
    rounded = round(float(value), 8)
    if rounded == 0:
        return 0.0
    return rounded


def _cleanup_rig(scene, names, world, snapshot) -> None:
    import blinder

    scene.camera = None
    for name in names:
        obj = blinder.data.objects.get(name)
        if obj is not None:
            api.delete(obj, purge_data=True)
    if world is not None:
        try:
            if scene.world == world:
                scene.world = None
            if world.users == 0:
                blinder.data.worlds.remove(world)
        except ReferenceError:
            pass
    _restore_render(scene, snapshot)


def _render_snapshot(scene) -> dict[str, Any]:
    render = scene.render
    images = render.image_settings
    cycles = scene.cycles
    view = scene.view_settings
    curve = view.use_curve_mapping if hasattr(view, "use_curve_mapping") else None
    return {
        "engine": render.engine,
        "camera": scene.camera,
        "world": scene.world,
        "res": (render.resolution_x, render.resolution_y, render.resolution_percentage),
        "pixel": (render.pixel_aspect_x, render.pixel_aspect_y),
        "sequencer": render.use_sequencer,
        "compositing": render.use_compositing,
        "filepath": render.filepath,
        "film": render.film_transparent,
        "format": images.file_format,
        "color_mode": images.color_mode,
        "color_depth": images.color_depth,
        "samples": cycles.samples,
        "device": cycles.device,
        "denoising": cycles.use_denoising,
        "adaptive": cycles.use_adaptive_sampling,
        "view_transform": view.view_transform,
        "look": view.look,
        "exposure": view.exposure,
        "gamma": view.gamma,
        "curve": curve,
        "prefs": render_mod._snapshot_cycles_prefs(),
    }


def _restore_render(scene, snapshot) -> None:
    render = scene.render
    images = render.image_settings
    render.engine = snapshot["engine"]
    render.resolution_x, render.resolution_y, render.resolution_percentage = snapshot["res"]
    render.pixel_aspect_x, render.pixel_aspect_y = snapshot["pixel"]
    render.use_sequencer = snapshot["sequencer"]
    render.use_compositing = snapshot["compositing"]
    render.filepath = snapshot["filepath"]
    render.film_transparent = snapshot["film"]
    images.file_format = snapshot["format"]
    images.color_mode = snapshot["color_mode"]
    images.color_depth = snapshot["color_depth"]
    scene.cycles.samples = snapshot["samples"]
    scene.cycles.device = snapshot["device"]
    scene.cycles.use_denoising = snapshot["denoising"]
    scene.cycles.use_adaptive_sampling = snapshot["adaptive"]
    view = scene.view_settings
    view.view_transform = snapshot["view_transform"]
    view.look = snapshot["look"]
    view.exposure = snapshot["exposure"]
    view.gamma = snapshot["gamma"]
    if snapshot["curve"] is not None and hasattr(view, "use_curve_mapping"):
        view.use_curve_mapping = snapshot["curve"]
    world = snapshot["world"]
    import blinder

    try:
        if world is None or world.name in blinder.data.worlds:
            scene.world = world
    except ReferenceError:
        scene.world = None
    camera = snapshot["camera"]
    try:
        scene.camera = camera if camera is not None and camera.name in blinder.data.objects else None
    except ReferenceError:
        scene.camera = None
    render_mod._restore_cycles_prefs(snapshot["prefs"])


def _fingerprint(scene) -> tuple:
    import blinder

    rows = []
    for obj in blinder.data.objects:
        parent = obj.parent.name if obj.parent is not None else None
        rows.append(
            (
                obj.name,
                obj.type,
                tuple(round(float(value), 5) for value in obj.location),
                tuple(round(float(value), 5) for value in obj.rotation_euler),
                tuple(round(float(value), 5) for value in obj.scale),
                bool(obj.hide_render),
                bool(obj.hide_viewport),
                parent,
            )
        )
    view = scene.view_settings
    render = scene.render
    return (
        tuple(sorted(rows)),
        tuple(sorted(material.name for material in blinder.data.materials)),
        tuple(sorted(world.name for world in blinder.data.worlds)),
        tuple(sorted(image.name for image in blinder.data.images)),
        tuple(sorted(camera.name for camera in blinder.data.cameras)),
        tuple(sorted(light.name for light in blinder.data.lights)),
        scene.world.name if scene.world is not None else None,
        scene.camera.name if scene.camera is not None else None,
        render.engine,
        render.resolution_x,
        render.resolution_y,
        bool(render.film_transparent),
        render.filepath,
        scene.cycles.samples,
        bool(scene.cycles.use_denoising),
        view.view_transform,
        view.look,
        round(float(view.exposure), 5),
        round(float(view.gamma), 5),
    )


def _drop_new_images(keep: set[str]) -> None:
    import blinder

    for image in list(blinder.data.images):
        if image.name not in keep:
            blinder.data.images.remove(image)
