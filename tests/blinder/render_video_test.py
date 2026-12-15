#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Render a turntable and an arc to MP4 through blinder_render_video.

The tribble is built the same way as tribble_fur_test.py: groom, clump cards,
fur shells, and an armature. Raw curves stay hidden. Frames are tiny so the
render stays cheap. The probe is blinder.movie.probe. Faststart is the
top-level MP4 box order. This test does not spawn ffmpeg or ffprobe.

    python3 tests/blinder/render_video_test.py /path/to/install_agent
"""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

MARKER = "BLINDER_RENDER_VIDEO_JSON:"


def _top_level_boxes(path: Path) -> list[tuple[str, int]]:
    boxes: list[tuple[str, int]] = []
    with path.open("rb") as handle:
        while True:
            offset = handle.tell()
            header = handle.read(8)
            if len(header) < 8:
                break
            size, kind = struct.unpack(">I4s", header)
            name = kind.decode("latin1")
            if size == 1:
                large = handle.read(8)
                if len(large) < 8:
                    break
                size = struct.unpack(">Q", large)[0]
            elif size == 0:
                handle.seek(0, os.SEEK_END)
                size = handle.tell() - offset
            boxes.append((name, offset))
            if size < 8:
                break
            handle.seek(offset + size)
    return boxes


def _assert_faststart(path: Path) -> str:
    boxes = _top_level_boxes(path)
    order = ",".join(f"{name}@{offset}" for name, offset in boxes)
    print(f"mp4_boxes[{path.name}]={order}")
    offsets = {name: offset for name, offset in boxes}
    if "moov" not in offsets or "mdat" not in offsets:
        raise SystemExit(f"{path.name} is missing moov or mdat: {boxes}")
    if offsets["moov"] > offsets["mdat"]:
        raise SystemExit(f"moov follows mdat in {path.name}: {boxes}")
    return order


def _expect_bt709(info: dict, *, frames: int, width: int, height: int) -> None:
    if info.get("codec") != "h264":
        raise SystemExit(f"codec is {info.get('codec')!r}, expected h264")
    if info.get("format") != "mp4":
        raise SystemExit(f"format is {info.get('format')!r}, expected mp4")
    for key in ("color_primaries", "color_transfer", "color_matrix"):
        if info.get(key) != "bt709":
            raise SystemExit(f"{key} is {info.get(key)!r}, expected bt709")
    if info.get("frame_count") != frames:
        raise SystemExit(f"frame_count is {info.get('frame_count')}, expected {frames}")
    if info.get("width") != width or info.get("height") != height:
        raise SystemExit(f"size is {info.get('width')}x{info.get('height')}, expected {width}x{height}")


def run_inside() -> None:
    import blinder
    from blinder.groom import fur_shells, groom_on_surface, hair_cards
    from blinder.protocol import ERR_INVALID_PARAMS, RpcError
    from blinder.rigging import bind_skinned, create_armature
    from blinder.worker import BlinderWorker, WorkerConfig

    out = os.environ["BLINDER_RENDER_VIDEO_DIR"]
    worker = BlinderWorker(WorkerConfig())

    blinder.ops.wm.read_factory_settings(use_empty=True)
    try:
        worker.dispatch("render.video", {"filepath": os.path.join(out, "nope.mp4"), "nope": 1})
        raise SystemExit("render.video accepted an unknown parameter")
    except RpcError as exc:
        if exc.code != ERR_INVALID_PARAMS or "Unknown render.video params" not in exc.message:
            raise SystemExit(f"unexpected unknown-param error: {exc.code} {exc.message}")

    blinder.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    cube = blinder.context.active_object
    cube.name = "ArcCube"
    arc_path = os.path.join(out, "arc.mp4")
    arc = worker.dispatch(
        "render.video",
        {
            "filepath": arc_path,
            "move": "arc",
            "frames": 2,
            "fps": 24,
            "targets": ["ArcCube"],
            "azimuth_deg": 10.0,
            "elevation_deg": 15.0,
            "azimuth_end_deg": 70.0,
            "elevation_end_deg": 40.0,
            "resolution": [64, 64],
            "samples": 1,
            "device": "CPU",
            "auto_light": True,
            "lens": 50.0,
            "margin": 1.18,
            "use_denoising": False,
        },
    )
    if arc.get("move") != "arc" or arc.get("frames") != 2:
        raise SystemExit(f"arc tool returned {arc.get('move')!r} frames={arc.get('frames')}")
    records = arc.get("frame_records") or []
    if len(records) != 2:
        raise SystemExit(f"arc frame_records={records}")
    if records[0]["azimuth_deg"] == records[1]["azimuth_deg"]:
        raise SystemExit(f"arc azimuth did not change: {records}")
    if records[0]["elevation_deg"] == records[1]["elevation_deg"]:
        raise SystemExit(f"arc elevation did not change: {records}")
    if records[0]["camera_location"] == records[1]["camera_location"]:
        raise SystemExit(f"arc camera did not move: {records}")
    if arc.get("device") != "CPU":
        raise SystemExit(f"arc device is {arc.get('device')!r}, expected CPU")

    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.ops.mesh.primitive_uv_sphere_add(
        segments=32, ring_count=16, radius=0.5, location=(0.0, 0.0, 0.0)
    )
    body = blinder.context.active_object
    body.name = "Tribble"
    body.data.name = "TribbleMesh"
    body.data.shade_smooth()
    body_mat = blinder.data.materials.new("TribbleBody")
    body_mat.use_nodes = True
    bsdf = body_mat.node_tree.nodes.get("Principled BSDF")
    bsdf.inputs["Base Color"].default_value = (0.45, 0.28, 0.16, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.72
    body.data.materials.append(body_mat)

    arm = create_armature(
        "TribbleArm",
        [
            {"name": "Root", "head": [0.0, 0.0, -0.2], "tail": [0.0, 0.0, 0.15]},
            {"name": "Tuft", "head": [0.0, 0.0, 0.15], "tail": [0.0, 0.0, 0.75], "parent": "Root", "connected": True},
        ],
    )
    bind_skinned(body.name, arm["armature"], method="nearest_bone")
    groom = groom_on_surface(
        body.name,
        count=96,
        length=0.28,
        seed=5,
        points=5,
        groom_name="TribbleGroom",
        taper=0.55,
        gravity=(0.0, 0.0, -1.0),
        fall=0.35,
        clump_strength=0.8,
        clump_count=24,
        frizz=0.03,
        deform_surface=body.name,
    )
    cards = hair_cards(
        groom["groom"],
        width=0.006,
        atlas_path=os.path.join(out, "tribble_atlas.png"),
        card_name="TribbleCards",
        lod_levels=2,
    )
    shells = fur_shells(
        groom["groom"],
        layers=4,
        thickness=0.12,
        atlas_path=os.path.join(out, "tribble_shells.png"),
        shell_name="TribbleShells",
    )
    if cards.get("mode") != "clump" or int(cards.get("clumps") or 0) < 1:
        raise SystemExit(f"tribble cards are not clumped: {cards.get('mode')} clumps={cards.get('clumps')}")
    if int(shells.get("layers") or 0) < 2:
        raise SystemExit(f"tribble shells did not build: {shells}")
    if not arm.get("armature"):
        raise SystemExit(f"tribble armature missing: {arm}")

    groom_obj = blinder.data.objects[groom["groom"]]
    for lod_name in cards["lods"]:
        blinder.data.objects[lod_name].hide_render = True
    groom_obj.hide_render = True
    body.hide_render = True
    if not groom_obj.hide_render:
        raise SystemExit("raw groom curves are still renderable")

    tribble_path = os.path.join(out, "tribble-turntable.mp4")
    tribble = worker.dispatch(
        "render.video",
        {
            "filepath": tribble_path,
            "move": "turntable",
            "frames": 8,
            "fps": 24,
            "targets": [cards["cards"], shells["shells"]],
            "view": "iso",
            "azimuth_deg": 0.0,
            "elevation_deg": 20.0,
            "resolution": [64, 64],
            "samples": 1,
            "device": "CPU",
            "auto_light": True,
            "lens": 50.0,
            "margin": 1.3,
            "use_denoising": False,
        },
    )
    if tribble.get("move") != "turntable" or tribble.get("frames") != 8:
        raise SystemExit(f"turntable tool returned {tribble.get('move')!r} frames={tribble.get('frames')}")
    if tribble.get("targets") != [cards["cards"], shells["shells"]]:
        raise SystemExit(f"turntable targets are {tribble.get('targets')!r}")
    turned = tribble.get("frame_records") or []
    if len(turned) != 8:
        raise SystemExit(f"turntable frame_records={len(turned)}")
    if turned[0]["azimuth_deg"] == turned[1]["azimuth_deg"]:
        raise SystemExit(f"turntable azimuth did not orbit: {turned[0]} {turned[1]}")
    if any(record["elevation_deg"] != turned[0]["elevation_deg"] for record in turned):
        raise SystemExit(f"turntable elevation changed: {turned}")
    if not groom_obj.hide_render:
        raise SystemExit("render_video unhid the raw groom curves")

    payload = {
        "arc": {
            "frames": arc["frames"],
            "resolution": arc["resolution"],
            "samples": arc["samples"],
            "render_seconds": arc["render_seconds"],
            "encode_seconds": arc["encode_seconds"],
            "bytes": arc["bytes"],
            "codec": arc["codec"],
            "color_primaries": arc["color_primaries"],
            "color_transfer": arc["color_transfer"],
            "color_matrix": arc["color_matrix"],
            "probe": arc["probe"],
            "device": arc["device"],
            "azimuth": [record["azimuth_deg"] for record in records],
            "elevation": [record["elevation_deg"] for record in records],
        },
        "tribble": {
            "frames": tribble["frames"],
            "resolution": tribble["resolution"],
            "samples": tribble["samples"],
            "render_seconds": tribble["render_seconds"],
            "encode_seconds": tribble["encode_seconds"],
            "bytes": tribble["bytes"],
            "codec": tribble["codec"],
            "color_primaries": tribble["color_primaries"],
            "color_transfer": tribble["color_transfer"],
            "color_matrix": tribble["color_matrix"],
            "probe": tribble["probe"],
            "device": tribble["device"],
            "targets": tribble["targets"],
            "cards": cards["cards"],
            "shells": shells["shells"],
            "clumps": cards["clumps"],
            "armature": arm["armature"],
            "curves_hidden": True,
        },
    }
    print(MARKER + json.dumps(payload))
    print(
        "arc_render_seconds={render_seconds:.6f} arc_encode_seconds={encode_seconds:.6f} "
        "tribble_render_seconds={tribble_render:.6f} tribble_encode_seconds={tribble_encode:.6f}".format(
            render_seconds=arc["render_seconds"],
            encode_seconds=arc["encode_seconds"],
            tribble_render=tribble["render_seconds"],
            tribble_encode=tribble["encode_seconds"],
        )
    )


def _binary(path: Path) -> Path:
    binary = path / "blinder" if path.is_dir() else path
    if not binary.is_file():
        raise SystemExit(f"blinder binary not found at {binary}")
    return binary


def main() -> None:
    if os.environ.get("BLINDER_RENDER_VIDEO_INSIDE") == "1":
        run_inside()
        return
    if len(sys.argv) != 2:
        raise SystemExit("usage: render_video_test.py /path/to/blinder")
    binary = _binary(Path(sys.argv[1]))
    with tempfile.TemporaryDirectory(prefix="blinder_render_video_") as tmp:
        env = os.environ.copy()
        env["BLINDER_RENDER_VIDEO_INSIDE"] = "1"
        env["BLINDER_RENDER_VIDEO_DIR"] = tmp
        started = time.monotonic()
        proc = subprocess.run(
            [str(binary), "--python", os.path.abspath(__file__)],
            capture_output=True,
            text=True,
            timeout=1200,
            env=env,
        )
        elapsed = time.monotonic() - started
        if proc.returncode != 0:
            raise SystemExit(
                f"render video failed ({proc.returncode}) in {elapsed:.3f}s\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        payload = None
        for line in proc.stdout.splitlines():
            if line.startswith(MARKER):
                payload = json.loads(line[len(MARKER):])
        if payload is None:
            raise SystemExit(f"missing marker\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        print(proc.stdout.strip())
        arc_path = Path(tmp) / "arc.mp4"
        tribble_path = Path(tmp) / "tribble-turntable.mp4"
        if not arc_path.is_file() or not tribble_path.is_file():
            raise SystemExit(f"missing movies in {tmp}")
        arc_boxes = _assert_faststart(arc_path)
        tribble_boxes = _assert_faststart(tribble_path)
        _expect_bt709(payload["arc"]["probe"], frames=2, width=64, height=64)
        _expect_bt709(payload["tribble"]["probe"], frames=8, width=64, height=64)
        if not payload["tribble"].get("curves_hidden"):
            raise SystemExit("tribble path did not hide the raw curves")
        if payload["tribble"].get("cards") != "TribbleCards" or payload["tribble"].get("shells") != "TribbleShells":
            raise SystemExit(f"tribble path did not render cards and shells: {payload['tribble']}")
        # The in-process Blender run re-executes this file and does not copy the demo.
        from demo_artifact import demo_path

        artifact = Path(demo_path("tribble-turntable.mp4"))
        artifact.write_bytes(tribble_path.read_bytes())
        tribble = payload["tribble"]
        arc = payload["arc"]
        print(
            "render_video tribble frames={frames} resolution={width}x{height} samples={samples} "
            "render_seconds={render_seconds:.6f} encode_seconds={encode_seconds:.6f} "
            "codec={codec} color_primaries={color_primaries} color_transfer={color_transfer} "
            "color_matrix={color_matrix} boxes={boxes} bytes={bytes} elapsed={elapsed:.3f}".format(
                frames=tribble["frames"],
                width=tribble["resolution"][0],
                height=tribble["resolution"][1],
                samples=tribble["samples"],
                render_seconds=tribble["render_seconds"],
                encode_seconds=tribble["encode_seconds"],
                codec=tribble["codec"],
                color_primaries=tribble["color_primaries"],
                color_transfer=tribble["color_transfer"],
                color_matrix=tribble["color_matrix"],
                boxes=tribble_boxes,
                bytes=tribble["bytes"],
                elapsed=elapsed,
            )
        )
        print(
            "render_video arc frames={frames} resolution={width}x{height} samples={samples} "
            "render_seconds={render_seconds:.6f} encode_seconds={encode_seconds:.6f} "
            "codec={codec} color_primaries={color_primaries} color_transfer={color_transfer} "
            "color_matrix={color_matrix} boxes={boxes} bytes={bytes} "
            "azimuth={azimuth} elevation={elevation}".format(
                frames=arc["frames"],
                width=arc["resolution"][0],
                height=arc["resolution"][1],
                samples=arc["samples"],
                render_seconds=arc["render_seconds"],
                encode_seconds=arc["encode_seconds"],
                codec=arc["codec"],
                color_primaries=arc["color_primaries"],
                color_transfer=arc["color_transfer"],
                color_matrix=arc["color_matrix"],
                boxes=arc_boxes,
                bytes=arc["bytes"],
                azimuth=arc["azimuth"],
                elevation=arc["elevation"],
            )
        )


if __name__ == "__main__":
    main()
