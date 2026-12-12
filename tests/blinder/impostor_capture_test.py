#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Repack a Cycles impostor from external captures through MCP with Python disabled."""

import argparse
import hashlib
import json
import struct
import sys
import tempfile
import zlib
from pathlib import Path

from agent_e2e_test import McpClient
from impostor_test import (
    CANOPY,
    PADDING,
    RESOLUTION,
    TRUNK,
    VIEWS,
    canonical,
    compile_scene,
    cube,
    scene_key,
    stage_leftovers,
)
from lens_test import _chunk, read_png


COLORS = (
    (210, 32, 32),
    (32, 168, 48),
    (36, 72, 210),
    (220, 176, 32),
    (176, 32, 176),
    (32, 176, 176),
    (224, 112, 32),
    (72, 72, 96),
)


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def write_png(path, width, height, pixels, *, color_type=6):
    channels = 4 if color_type == 6 else 3
    rows = b"".join(
        b"\x00" + b"".join(bytes(pixels[y * width + x][:channels]) for x in range(width))
        for y in range(height)
    )
    png = b"\x89PNG\r\n\x1a\n"
    png += _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0))
    png += _chunk(b"sRGB", b"\x00")
    png += _chunk(b"IDAT", zlib.compress(rows, 9)) + _chunk(b"IEND", b"")
    Path(path).write_bytes(png)


def cut_tile(pixels, width, rect):
    tile = []
    for y in range(rect["height"]):
        for x in range(rect["width"]):
            tile.append(pixels[(rect["y"] + y) * width + rect["x"] + x])
    return tile


def recolor(tile, rgb):
    return [(*rgb, alpha) if alpha >= 128 else (0, 0, 0, 0) for _r, _g, _b, alpha in tile]


def capture(azimuth, path):
    return {"azimuth_deg": azimuth, "filepath": str(path), "sha256": sha256(path)}


def reject(client, arguments, output, text):
    response = client.call("tools/call", {"name": "blinder_repack_impostor", "arguments": arguments})
    result = response["result"]
    assert result["isError"], result
    message = json.loads(result["content"][0]["text"])["error"]
    assert text in message, message
    assert not output.exists() and stage_leftovers(output) == [], (output, stage_leftovers(output), message)
    return message


def main():
    assert len(COLORS) == VIEWS and "numpy" not in sys.modules
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_impostor_capture_") as tmp:
        root = Path(tmp)
        client = McpClient(args.binary, "--no-python")
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            names = {tool["name"] for tool in client.call("tools/list")["result"]["tools"]}
            assert "blinder_run_python" not in names and "blinder_repack_impostor" in names
            compile_scene(
                client,
                "Tree",
                [
                    cube("Tree", TRUNK[0], TRUNK[1], "Bark"),
                    cube("Canopy", CANOPY[0], CANOPY[1], "Leaf", parent="Tree"),
                ],
            )
            before = scene_key(client.tool("blinder_inspect_scene")[0])
            source = root / "baked"
            baked, _ = client.tool(
                "blinder_bake_impostor",
                {
                    "output_dir": str(source),
                    "target": "Tree",
                    "views": VIEWS,
                    "resolution": RESOLUTION,
                    "padding": PADDING,
                    "samples": 1,
                    "timeout_s": 300,
                },
            )
            source_files = {path.name: path.read_bytes() for path in source.iterdir()}
            body = json.loads(source_files["impostor.json"])
            assert body["renderer"]["engine"] == "cycles" and "sun_direction" in body["lighting"]
            digest = sha256(source / "impostor.json")
            assert digest == baked["manifest_digest"]
            _width, _height, _channels, _srgb, pixels = read_png(source / "atlas.png")
            assert (_width, _height, _channels) == (
                body["atlas"]["width"],
                body["atlas"]["height"],
                4,
            )
            tiles = root / "tiles"
            tiles.mkdir()
            ordered = []
            painted = []
            for view, rgb in zip(body["views"], COLORS):
                tile = recolor(cut_tile(pixels, _width, view["rect"]), rgb)
                path = tiles / f"az-{view['azimuth_deg']}.png"
                write_png(path, view["rect"]["width"], view["rect"]["height"], tile)
                ordered.append(capture(view["azimuth_deg"], path))
                painted.append(tile)
            mixed = list(reversed(ordered))
            assert mixed[0]["azimuth_deg"] != body["views"][0]["azimuth_deg"]

            def call(output, captures, **extra):
                return {
                    "source_dir": str(source),
                    "manifest_digest": digest,
                    "output_dir": str(output),
                    "captures": captures,
                    **extra,
                }

            def refused(captures, message, **extra):
                path = root / "refused"
                reject(client, call(path, captures, **extra), path, message)

            refused(mixed, "SHA-256 mismatch for impostor.json", manifest_digest="0" * 64)
            refused([dict(ordered[0], sha256="0" * 64), *ordered[1:]], "SHA-256 mismatch")
            refused(ordered[:-1], "exactly one capture")
            refused([ordered[1], *ordered[1:]], "exactly one capture")
            refused([capture(0, ordered[4]["filepath"]), *ordered[1:]], "silhouette IoU")
            corrupt = tiles / "corrupt.png"
            corrupt.write_bytes(b"not a png")
            refused([capture(0, corrupt), *ordered[1:]], "not a PNG")
            corrupt.write_bytes(Path(ordered[0]["filepath"]).read_bytes()[:-1] + b"\0")
            refused([capture(0, corrupt), *ordered[1:]], "checksum")
            small = tiles / "small.png"
            write_png(small, RESOLUTION - 1, RESOLUTION, painted[0][: (RESOLUTION - 1) * RESOLUTION])
            refused([capture(0, small), *ordered[1:]], "8-bit RGBA")
            rgb_path = tiles / "rgb.png"
            write_png(rgb_path, RESOLUTION, RESOLUTION, painted[0], color_type=2)
            refused([capture(0, rgb_path), *ordered[1:]], "8-bit RGBA")
            blank = [(0, 0, 0, 0)] * (RESOLUTION * RESOLUTION)
            blank_path = tiles / "blank.png"
            write_png(blank_path, RESOLUTION, RESOLUTION, blank)
            refused([capture(0, blank_path), *ordered[1:]], "silhouette IoU", min_iou=0)
            output = root / "repacked"
            report, _ = client.tool("blinder_repack_impostor", call(output, mixed))
            assert scene_key(client.tool("blinder_inspect_scene")[0]) == before
            assert {path.name: path.read_bytes() for path in source.iterdir()} == source_files
            assert sorted(path.name for path in output.iterdir()) == ["atlas.png", "impostor.json"]
            assert stage_leftovers(output) == []
            packed = json.loads((output / "impostor.json").read_text(encoding="utf-8"))
            assert packed["lighting"] == {"baked": "prelit", "relightable": False, "display": "unlit"}
            assert packed["renderer"]["engine"] == "external"
            assert packed["renderer"]["source_manifest_sha256"] == digest
            assert packed["renderer"]["capture_sha256"] == [item["sha256"] for item in ordered]
            assert report["silhouette_iou"] == packed["renderer"]["silhouette_iou"]
            assert report["silhouette_iou"] == [1.] * VIEWS
            receipt = packed.pop("receipt")
            raw = (output / "impostor.json").read_bytes()
            assert raw.endswith(b"\n")
            assert receipt == report["receipt"] == hashlib.sha256(canonical(packed)).hexdigest()
            assert report["manifest_digest"] == hashlib.sha256(raw).hexdigest() != receipt
            assert report["atlas_digest"] == sha256(output / "atlas.png") == packed["atlas"]["digest"]
            width, height, channels, _srgb, atlas = read_png(output / "atlas.png")
            assert (width, height, channels) == (_width, _height, 4)
            for view, tile in zip(packed["views"], painted):
                assert cut_tile(atlas, width, view["rect"]) == tile
        finally:
            client.close()
    assert "numpy" not in sys.modules
    print(
        "impostor capture ok "
        f"views={VIEWS} min_iou={min(report['silhouette_iou']):.3f} "
        f"atlas_digest={report['atlas_digest']} "
        f"manifest_digest={report['manifest_digest']} "
        f"receipt={report['receipt']}"
    )


if __name__ == "__main__":
    main()
