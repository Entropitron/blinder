# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Prelit directional cards for static meshes in Scene IR Z-up metres.

The camera orbits +Z from -Y. Render only the target subtree in an
isolated scene with a fixed sun and transparent film. Display the nearest
view unlit; this is neither a relightable material nor an animated mesh.
"""

from __future__ import annotations

from contextlib import contextmanager
import errno
import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from . import api
from . import render as render_mod
from . import textures as textures_mod
from .worker import check_request_timeout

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

    center, scale, bounds = _frame(members)
    with tempfile.TemporaryDirectory(dir=root.parent, prefix=f".{root.name}.impostor-stage-") as staged:
        stage = Path(staged)
        with _studio(members, pixels, sample_count, scale) as scene, tempfile.TemporaryDirectory() as tmp:
            tiles = [
                _render_tile(scene, center, scale, angle, Path(tmp) / f"tile_{i}.png")
                for i, angle in enumerate((*azimuths, *holdouts))
            ]
        atlas, width, height, cols, rows, pitch, rects = _pack(tiles[:view_count], pixels, gutter)
        atlas_digest = _write_atlas(stage, atlas)
        holdout_files = []
        for index, angle in enumerate(holdouts):
            name = f"holdout_{index}.png"
            textures_mod._write_png(str(stage / name), tiles[view_count + index], depth=8, srgb=True)
            holdout_files.append({"azimuth_deg": _num(angle), "file": name})
        manifest = _manifest(
            target=obj.name, members=[member.name for member in members], bounds=bounds, center=center,
            origin=_origin(obj), scale=scale, azimuths=azimuths, rects=rects, pixels=pixels, gutter=gutter,
            samples=sample_count, width=width, height=height, cols=cols, rows=rows, pitch=pitch,
            atlas_digest=atlas_digest,
        )
        published = _publish(stage, root, manifest)
    return {
        **published,
        "samples": sample_count,
        "holdouts": holdout_files,
    }


def _write_atlas(stage, atlas):
    path = stage / "atlas.png"
    textures_mod._write_png(str(path), atlas, depth=8, srgb=True)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _publish(stage, root, manifest):
    _paths_are_portable(manifest)
    manifest["receipt"] = hashlib.sha256(_canonical(manifest)).hexdigest()
    payload = _canonical(manifest) + b"\n"
    (stage / "impostor.json").write_bytes(payload)
    check_request_timeout()
    _rename_exclusive(stage, root)
    return {
        "atlas": "atlas.png",
        "manifest": "impostor.json",
        "views": len(manifest["views"]),
        "resolution": manifest["views"][0]["rect"]["width"],
        "padding": manifest["texel_padding"],
        "atlas_digest": manifest["atlas"]["digest"],
        "manifest_digest": hashlib.sha256(payload).hexdigest(),
        "receipt": manifest["receipt"],
        "relightable": False,
        "lighting": "prelit",
        "scene_unchanged": True,
    }


def _snapshot(path, digest):
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"SHA-256 mismatch for {path.name}")
    return data


def repack_impostor(source_dir, manifest_digest, output_dir, captures, min_iou=.8):
    """Replace a Cycles bake's tiles with the target renderer's registered captures."""
    source, root = Path(source_dir), _prepare_dir(output_dir)
    body = json.loads(_snapshot(source / "impostor.json", manifest_digest))
    receipt = body.pop("receipt", None)
    if receipt != hashlib.sha256(_canonical(body)).hexdigest():
        raise ValueError("Invalid source impostor receipt")
    if (body["version"] != 1 or body["kind"] != "vegetation_impostor"
            or body["renderer"]["engine"] != "cycles"):
        raise ValueError("Expected an original Cycles impostor package")
    views = body["views"]
    count = _bounded_int("views", len(views), VIEW_MIN, VIEW_MAX)
    pixels = _bounded_int("resolution", views[0]["rect"]["width"], RESOLUTION_MIN, RESOLUTION_MAX)
    gutter = _bounded_int("padding", body["texel_padding"], PADDING_MIN, PADDING_MAX)
    by_angle = {item["azimuth_deg"]: item for item in captures}
    if len(captures) != count or set(by_angle) != {v["azimuth_deg"] for v in views}:
        raise ValueError("Supply exactly one capture for each manifest azimuth_deg")
    tiles, digests = [], []
    for view in views:
        check_request_timeout()
        capture = by_angle[view["azimuth_deg"]]
        path = Path(capture["filepath"])
        data = _snapshot(path, capture["sha256"])
        tiles.append(textures_mod._decode_png(data, path.name, rgba8_size=(pixels, pixels)))
        digests.append(capture["sha256"])
    atlas, width, height, columns, rows, pitch, rects = _pack(tiles, pixels, gutter)
    original = body["atlas"]["digest"]
    expected = _manifest(
        target=body["target"], members=body["members"], bounds=body["bounds"],
        center=body["pivot"]["card_center"], origin=body["pivot"]["mesh_origin"],
        scale=body["scale"]["width_m"], azimuths=[i * (360.0 / count) for i in range(count)],
        rects=rects, pixels=pixels, gutter=gutter, samples=body["renderer"]["samples"],
        width=width, height=height, cols=columns, rows=rows, pitch=pitch, atlas_digest=original,
    )
    if expected != body:
        raise ValueError("Unexpected source impostor layout")
    reference = textures_mod._decode_png(_snapshot(source / "atlas.png", original),
                                         "atlas.png", rgba8_size=(width, height))
    scores = []
    for view, tile in zip(views, tiles):
        x, y = view["rect"]["x"], view["rect"]["y"]
        before = reference[y:y + pixels, x:x + pixels, 3] >= .5
        after = tile[:, :, 3] >= .5
        iou = np.count_nonzero(before & after) / max(1, np.count_nonzero(before | after))
        if not after.any() or iou < min_iou:
            raise ValueError(f"Capture at {view['azimuth_deg']}° has silhouette IoU {iou:.4f}; check registration")
        scores.append(iou)
    body["lighting"] = {"baked": "prelit", "relightable": False, "display": "unlit"}
    body["renderer"] = {"engine": "external", "camera": "orthographic", "transparent": True,
                        "elevation_deg": ELEVATION_DEG, "source_manifest_sha256": manifest_digest,
                        "capture_sha256": digests, "silhouette_iou": scores}
    with tempfile.TemporaryDirectory(dir=root.parent, prefix=f".{root.name}.impostor-stage-") as staged:
        stage = Path(staged)
        body["atlas"]["digest"] = _write_atlas(stage, atlas)
        published = _publish(stage, root, body)
    return {**published, "silhouette_iou": scores}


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
    ancestor = root.parent
    while ancestor is not None:
        _require_static_transform(ancestor)
        ancestor = ancestor.parent
    members = [root, *root.children_recursive]
    for obj in members:
        _require_static_mesh(obj)
    return root, members


def _reject_animation(block) -> None:
    animation = block.animation_data
    if animation and (animation.action or animation.nla_tracks or animation.drivers):
        raise ValueError(f"{block.name} is animated; impostors need a static mesh")


def _require_static_transform(obj) -> None:
    _reject_animation(obj)
    if obj.constraints or obj.rigid_body:
        raise ValueError(f"{obj.name} has constraints or rigid body")
    if obj.parent is not None and obj.parent.type == "ARMATURE":
        raise ValueError(f"{obj.name} is parented to an armature")


def _require_static_mesh(obj) -> None:
    if obj.type != "MESH" or obj.data is None:
        raise ValueError(f"{obj.name} is {obj.type}, not a static mesh")
    if obj.library is not None or getattr(obj, "override_library", None) is not None:
        raise ValueError(f"{obj.name} is linked or overridden and cannot be baked")
    if obj.hide_render:
        raise ValueError(f"{obj.name} is hidden from render")
    _require_static_transform(obj)
    _reject_animation(obj.data)
    for slot in obj.material_slots:
        material = slot.material
        if material is not None:
            _reject_animation(material)
            if material.node_tree is not None:
                _reject_animation(material.node_tree)
    if len(obj.modifiers) or len(getattr(obj, "particle_systems", ())):
        raise ValueError(f"{obj.name} has modifiers or particles; impostors need a static mesh")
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


@contextmanager
def _studio(members, resolution, samples, scale):
    """Link the selected objects into a temporary scene, never edit the user's rig."""
    import blinder
    from mathutils import Vector

    data = blinder.data
    owned = []

    def create(collection, *args):
        item = collection.new("__blinder_impostor", *args)
        owned.append(item)
        return item

    try:
        scene = create(data.scenes)
        for obj in members:
            scene.collection.objects.link(obj)
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = samples
        scene.cycles.use_adaptive_sampling = scene.cycles.use_denoising = False
        scene.render.film_transparent = True
        scene.render.resolution_x = scene.render.resolution_y = resolution
        scene.render.resolution_percentage = 100
        scene.render.image_settings.file_format = "PNG"
        scene.render.image_settings.color_mode = "RGBA"
        scene.render.image_settings.color_depth = "8"
        scene.view_settings.view_transform = "Standard"
        scene.view_settings.look = "None"

        camera = create(data.cameras)
        camera.type = "ORTHO"
        camera.ortho_scale = scale
        camera.clip_start = .01
        camera.clip_end = max(16 * scale, 100)
        scene.camera = create(data.objects, camera)
        scene.collection.objects.link(scene.camera)
        light = create(data.lights, "SUN")
        light.energy, light.color = SUN_ENERGY, SUN_COLOR
        sun = create(data.objects, light)
        sun.rotation_euler = Vector(SUN_TRAVEL).to_track_quat("-Z", "Y").to_euler()
        scene.collection.objects.link(sun)
        scene.world = create(data.worlds)
        scene.world.use_nodes = True
        background = next(node for node in scene.world.node_tree.nodes if node.type == "BACKGROUND")
        background.inputs["Color"].default_value = WORLD_COLOR
        background.inputs["Strength"].default_value = WORLD_STRENGTH
        yield scene
    finally:
        data.batch_remove(ids=owned)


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


def _render_tile(scene, center, scale, azimuth, path):
    import blinder

    _place_camera(scene.camera, center, scale, azimuth)
    scene.render.filepath = str(path)
    status = blinder.ops.render.render(scene=scene.name, write_still=True)
    check_request_timeout()
    if "FINISHED" not in status:
        raise RuntimeError(f"Could not render impostor view at {azimuth} degrees")
    # Byte pixels stay encoded. The atlas and its UV rectangles are top-down.
    rgba = np.flipud(render_mod._load_rgba(str(path), linear=False))
    if rgba.shape != (scene.render.resolution_y, scene.render.resolution_x, 4):
        raise RuntimeError("Unexpected impostor tile dimensions")
    if rgba[..., 3].max() < .5:
        raise RuntimeError("Impostor tile has no opaque coverage")
    return rgba


def _basis(azimuth):
    angle = math.radians(azimuth)
    x, y = math.sin(angle), math.cos(angle)
    return (x, -y, 0.), (y, x, 0.), (0., 0., 1.)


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
