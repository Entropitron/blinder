#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Timeline animation, camera paths, depth of field, and motion blur.

    python3 tests/blinder/render_video_anim_test.py /path/to/blinder
"""

from __future__ import annotations

import math
import struct
import subprocess
import sys
import tempfile
import wave
from pathlib import Path


def _binary(path: Path) -> Path:
    binary = path / "blinder" if path.is_dir() else path
    if not binary.is_file():
        raise SystemExit(f"blinder binary not found at {binary}")
    return binary


def write_tone(path: Path, *, seconds: float = 0.4, rate: int = 48000) -> None:
    frames = int(seconds * rate)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        samples = bytearray()
        for index in range(frames):
            value = int(0.35 * 32767.0 * math.sin(2.0 * math.pi * 440.0 * index / rate))
            samples.extend(struct.pack("<h", value))
        handle.writeframes(samples)


SCRIPT = r'''
import json
import os

import blinder
from blinder.movie import probe
from blinder.render import render_video, render_view

root = ROOT
errors = []


def expect_error(label, fn):
    try:
        fn()
    except (ValueError, TypeError) as exc:
        errors.append({"label": label, "message": str(exc)})
        return
    raise SystemExit(f"{label} did not raise")


def _png_chunks(data):
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise SystemExit("movie is not a PNG/APNG")
    offset = 8
    chunks = []
    while offset + 12 <= len(data):
        length = int.from_bytes(data[offset:offset + 4], "big")
        kind = data[offset + 4:offset + 8]
        payload = data[offset + 8:offset + 8 + length]
        raw = data[offset:offset + 12 + length]
        chunks.append((kind, payload, raw))
        offset += 12 + length
        if kind == b"IEND":
            break
    return chunks


def movie_frame_bytes(path, frame_index):
    chunks = _png_chunks(open(path, "rb").read())
    frames = []
    current = None
    ihdr = None
    shared = []
    for kind, payload, raw in chunks:
        if kind == b"IHDR":
            ihdr = raw
            shared.append(raw)
        elif kind == b"fcTL":
            if current is not None:
                frames.append(current)
            current = []
        elif kind == b"IDAT":
            if current is None:
                current = []
            current.append(payload)
        elif kind == b"fdAT":
            if current is None:
                current = []
            current.append(payload[4:])
        elif kind not in (b"acTL", b"IEND", b"fcTL"):
            if ihdr is not None and not frames and current is None:
                shared.append(raw)
    if current is not None:
        frames.append(current)
    if frame_index < 0 or frame_index >= len(frames):
        raise SystemExit(f"{path} has {len(frames)} frames, cannot read {frame_index}")
    png = bytearray(b"\x89PNG\r\n\x1a\n")
    png.extend(ihdr)
    for raw in shared:
        if raw != ihdr:
            png.extend(raw)
    for payload in frames[frame_index]:
        png.extend(len(payload).to_bytes(4, "big"))
        png.extend(b"IDAT")
        png.extend(payload)
        crc = __import__("zlib").crc32(b"IDAT" + payload) & 0xFFFFFFFF
        png.extend(crc.to_bytes(4, "big"))
    png.extend((0).to_bytes(4, "big"))
    png.extend(b"IEND")
    png.extend((__import__("zlib").crc32(b"IEND") & 0xFFFFFFFF).to_bytes(4, "big"))
    frame_path = path + f".frame{frame_index}.png"
    open(frame_path, "wb").write(png)
    image = blinder.data.images.load(frame_path, check_existing=False)
    try:
        pixels = list(image.pixels)
        if not pixels:
            raise SystemExit(f"{path} frame {frame_index} has no pixels")
        return pixels
    finally:
        blinder.data.images.remove(image)


def reset_scene():
    blinder.ops.wm.read_factory_settings(use_empty=True)
    scene = blinder.context.scene
    scene.frame_start = 1
    scene.frame_end = 4
    scene.frame_set(1)
    return scene


scene = reset_scene()
blinder.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
cube = blinder.context.active_object
cube.name = "AnimCube"
cube.keyframe_insert(data_path="location", frame=1)
cube.location = (2.0, 0.0, 0.0)
cube.keyframe_insert(data_path="location", frame=4)
cam_data = blinder.data.cameras.new("AnimCamData")
cam = blinder.data.objects.new("AnimCam", cam_data)
scene.collection.objects.link(cam)
cam.location = (0.0, -4.0, 1.2)
cam.rotation_euler = (1.2, 0.0, 0.0)
scene.camera = cam
scene.frame_set(2)
before_camera = scene.camera
before_blur = bool(scene.render.use_motion_blur)
before_shutter = float(scene.render.motion_blur_shutter)
before_dof = bool(cam.data.dof.use_dof)

anim_path = os.path.join(root, "anim.apng")
anim = render_video(
    anim_path,
    move="scene",
    camera="AnimCam",
    frames=4,
    fps=24,
    format="apng",
    resolution=(64, 64),
    samples=1,
    device="CPU",
    use_denoising=False,
    use_scene_animation=True,
    frame_start=1,
    frame_end=4,
)
if anim["frames"] != 4 or anim["probe"]["frame_count"] != 4:
    raise SystemExit(f"animated frame count {anim['frames']} probe={anim['probe']}")
if [record.get("frame") for record in anim["frame_records"]] != [1, 2, 3, 4]:
    raise SystemExit(f"animated frames {anim['frame_records']}")
first = movie_frame_bytes(anim_path, 0)
last = movie_frame_bytes(anim_path, 3)
if first == last:
    raise SystemExit("animated movie frames are identical")
if int(scene.frame_current) != 2:
    raise SystemExit(f"scene frame was not restored: {scene.frame_current}")
if scene.camera != before_camera:
    raise SystemExit("scene camera was not restored")
if bool(scene.render.use_motion_blur) != before_blur or float(scene.render.motion_blur_shutter) != before_shutter:
    raise SystemExit("motion blur settings were not restored")
if bool(cam.data.dof.use_dof) != before_dof:
    raise SystemExit("camera depth of field was not restored")

path_movie = os.path.join(root, "path.mp4")
path_result = render_video(
    path_movie,
    targets=["AnimCube"],
    move="path",
    frames=3,
    resolution=(64, 64),
    samples=1,
    device="CPU",
    use_denoising=False,
    camera_path=[
        {"t": 0.0, "location": [0.0, -4.0, 1.5], "look_at": [0.0, 0.0, 0.0], "lens": 35.0, "fstop": 2.8},
        {"t": 0.5, "location": [2.0, -3.5, 1.8], "look_at": [0.5, 0.0, 0.0], "lens": 50.0, "fstop": 4.0},
        {"t": 1.0, "location": [4.0, -3.0, 2.0], "look_at": [1.0, 0.0, 0.0], "lens": 70.0, "fstop": 5.6},
    ],
)
path_records = path_result["frame_records"]
if path_records[0]["camera_location"] == path_records[-1]["camera_location"]:
    raise SystemExit(f"path camera did not move: {path_records}")
if path_records[0].get("lens") == path_records[-1].get("lens"):
    raise SystemExit(f"path lens did not change: {path_records}")
if path_records[0].get("fstop") == path_records[-1].get("fstop"):
    raise SystemExit(f"path fstop did not change: {path_records}")

reset_scene()
blinder.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
subject = blinder.context.active_object
subject.name = "SceneCube"
cam_data = blinder.data.cameras.new("ShotCamData")
cam = blinder.data.objects.new("ShotCam", cam_data)
blinder.context.scene.collection.objects.link(cam)
cam.location = (0.0, -4.0, 1.2)
cam.rotation_euler = (1.2, 0.0, 0.0)
cam.keyframe_insert(data_path="location", frame=1)
cam.location = (1.5, -4.0, 1.2)
cam.keyframe_insert(data_path="location", frame=3)
blinder.context.scene.camera = cam
scene_movie = render_video(
    os.path.join(root, "scene.mp4"),
    move="scene",
    camera="ShotCam",
    frames=3,
    frame_start=1,
    frame_end=3,
    resolution=(64, 64),
    samples=1,
    device="CPU",
    use_denoising=False,
)
scene_records = scene_movie["frame_records"]
if scene_records[0]["camera_location"] == scene_records[-1]["camera_location"]:
    raise SystemExit(f"scene camera did not animate: {scene_records}")
if blinder.context.scene.camera != cam:
    raise SystemExit("move=scene did not restore the scene camera")

dof_view = os.path.join(root, "dof_view.png")
cam.data.dof.use_dof = False
render_view(
    dof_view,
    camera="ShotCam",
    resolution=(64, 64),
    samples=1,
    device="CPU",
    use_denoising=False,
    dof={"enabled": True, "fstop": 2.8, "focus_target": "SceneCube", "blades": 6, "ratio": 1.0},
    motion_blur=True,
    shutter=0.5,
    sensor_width=36.0,
    shift_x=0.0,
    shift_y=0.0,
)
if not os.path.isfile(dof_view):
    raise SystemExit("dof render_view wrote no PNG")
if cam.data.dof.use_dof:
    raise SystemExit("render_view left depth of field enabled on the scene camera")

dof_point = os.path.join(root, "dof_point.mp4")
point_movie = render_video(
    dof_point,
    targets=["SceneCube"],
    move="turntable",
    frames=2,
    resolution=(64, 64),
    samples=1,
    device="CPU",
    use_denoising=False,
    dof={"enabled": True, "fstop": 1.8, "focus_target": [0.0, 0.0, 0.0]},
    motion_blur=True,
    shutter=0.25,
)
if point_movie["probe"]["frame_count"] != 2:
    raise SystemExit(f"dof video probe {point_movie['probe']}")
distance_movie = render_video(
    os.path.join(root, "dof_distance.mp4"),
    targets=["SceneCube"],
    frames=2,
    resolution=(64, 64),
    samples=1,
    device="CPU",
    use_denoising=False,
    dof={"enabled": True, "fstop": 4.0, "focus_distance": 4.0},
)
if distance_movie["frames"] != 2:
    raise SystemExit("focus_distance render failed")
if bool(blinder.context.scene.render.use_motion_blur):
    raise SystemExit("render_video left motion blur enabled")

tone = os.path.join(root, "tone.wav")
# The outer process writes the tone before Blinder starts.
audio_movie = render_video(
    os.path.join(root, "anim_audio.mp4"),
    targets=["SceneCube"],
    move="scene",
    frames=3,
    frame_start=1,
    frame_end=3,
    fps=24,
    resolution=(64, 64),
    samples=1,
    device="CPU",
    use_denoising=False,
    use_scene_animation=True,
    audio=tone,
)
audio_probe = probe(audio_movie["filepath"])
if not audio_probe.get("has_audio") or audio_probe.get("audio_codec") != "aac":
    raise SystemExit(f"animated audio probe {audio_probe}")
if audio_probe.get("audio_sample_rate") != 48000 or audio_probe.get("audio_channels") != 2:
    raise SystemExit(f"animated audio format {audio_probe}")

expect_error("fstop", lambda: render_view(
    os.path.join(root, "bad_fstop.png"),
    resolution=(64, 64),
    samples=1,
    device="CPU",
    dof={"enabled": True, "fstop": 0.0, "focus_distance": 2.0},
))
expect_error("path", lambda: render_video(
    os.path.join(root, "bad_path.mp4"),
    move="path",
    frames=2,
    resolution=(64, 64),
    samples=1,
    device="CPU",
    camera_path=[{"t": 0.0, "location": [0.0, -4.0, 1.0]}],
))
expect_error("focus", lambda: render_view(
    os.path.join(root, "bad_focus.png"),
    resolution=(64, 64),
    samples=1,
    device="CPU",
    dof={"enabled": True, "fstop": 2.8, "focus_target": "MissingFocus"},
))
expect_error("range", lambda: render_video(
    os.path.join(root, "bad_range.mp4"),
    frames=2,
    resolution=(64, 64),
    samples=1,
    device="CPU",
    use_scene_animation=True,
    frame_start=4,
    frame_end=1,
))

print("BLINDER_ANIM_JSON:" + json.dumps({
    "anim_frames": anim["probe"]["frame_count"],
    "path_frames": path_result["probe"]["frame_count"],
    "scene_frames": scene_movie["probe"]["frame_count"],
    "audio": audio_probe,
    "errors": [item["label"] for item in errors],
}))
'''


def main() -> None:
    if len(sys.argv) != 2:
        raise SystemExit("usage: render_video_anim_test.py /path/to/blinder")
    binary = _binary(Path(sys.argv[1]))
    with tempfile.TemporaryDirectory(prefix="blinder_render_video_anim_") as tmp:
        write_tone(Path(tmp) / "tone.wav")
        script = Path(tmp) / "render_video_anim_inner.py"
        script.write_text("ROOT = " + repr(tmp) + "\n" + SCRIPT, encoding="utf-8")
        proc = subprocess.run(
            [str(binary), "--python", str(script)],
            capture_output=True,
            text=True,
            timeout=600,
        )
        if proc.returncode != 0:
            raise SystemExit(
                f"render video anim test failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        marker = "BLINDER_ANIM_JSON:"
        payload = None
        for line in proc.stdout.splitlines():
            if line.startswith(marker):
                payload = line[len(marker) :]
        if payload is None:
            raise SystemExit(f"render video anim test printed no result\n{proc.stdout}\n{proc.stderr}")
        print(proc.stdout.strip())


if __name__ == "__main__":
    main()
