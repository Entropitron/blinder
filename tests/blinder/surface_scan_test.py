#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Recover a two-axis relief and predict a withheld light from the written maps."""

import math
from pathlib import Path
import statistics
import sys
import tempfile

from agent_e2e_test import McpClient
from impostor_capture_test import write_png
from phase4_test import read_png


N = 32
SPAN = .08
AMPLITUDE = .004


def unit(v):
    length = math.hypot(*v)
    return tuple(x / length for x in v)


def sample(col, row):
    x = math.tau * ((col + .5) / N - .5)
    y = math.tau * (.5 - (row + .5) / N)
    height = AMPLITUDE * math.sin(x) * math.sin(y)
    slope = AMPLITUDE * math.tau / SPAN
    normal = unit((-slope * math.cos(x) * math.sin(y), -slope * math.sin(x) * math.cos(y), 1))
    pigment = (.425 + .225 * math.sin(x), .26 + .14 * math.cos(y), .19 + .11 * math.sin(x + y))
    return pigment, normal, height


def shade(pigment, normal, light):
    cosine = max(0, sum(a * b for a, b in zip(normal, light)))
    return tuple(c * cosine for c in pigment)


def capture(root, index, azimuth, elevation, truth):
    angle = math.radians(azimuth)
    direction = unit((math.cos(angle), math.sin(angle), math.tan(math.radians(elevation))))
    pixels = []
    for i, (pigment, normal, _) in enumerate(truth):
        row, col = divmod(i, N)
        linear = shade(pigment, normal, direction)
        if index == 6:
            linear = (.15, .55, .25)  # Entire image unrelated to the surface.
        if (index == 1 and col < N // 5) or (index == 4 and row < N // 8):
            linear = (0, 0, 0)
        pixels.append(tuple(round(255 * (12.92 * c if c <= .0031308 else 1.055 * c ** (1 / 2.4) - .055))
                            for c in linear))
    image = root / f"light{index}.png"
    write_png(image, N, N, pixels, color_type=2)
    return {"image": str(image), "direction": direction}


def rgb(pixel, maximum):
    values = [c / maximum for c in pixel]
    return tuple(v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in values)


def check(client, root):
    truth = [sample(x, y) for y in range(N) for x in range(N)]
    views = [capture(root, i, 45 * i, 52, truth) for i in range(8)]
    held = capture(root, 8, 18, 68, truth)
    args = {"span_m": SPAN, "roughness": .6, "pack": "orm", "views": views, "holdout": held,
            "output_dir": str(root / "master")}
    write_png(root / "small.png", 16, 16, [(1, 2, 3)] * 256, color_type=2)
    for change in ({"direction": [2, 0, 0]}, {"image": str(root / "small.png")}, views[1]):
        bad = dict(args, views=[{**views[0], **change}, *views[1:]])
        reply = client.call("tools/call", {"name": "blinder_scan_surface", "arguments": bad})
        assert reply["result"]["isError"] and not Path(args["output_dir"]).exists()
    result, _ = client.tool("blinder_scan_surface", args)
    assert result["coverage"] == result["holdout"]["coverage"] == 1
    maps = {}
    for role, path in {**result["files"], "orm": result["packed"]["path"]}.items():
        w, h, bits, mode, maps[role] = read_png(path)
        assert (w, h, bits, mode) == (N, N, 16, 2)
    target = read_png(held["image"])[-1]
    angles, diffuse, errors, heights = [], [], [], []
    for i, (pigment, normal, height) in enumerate(truth):
        recovered = unit(tuple(2 * c / 65535 - 1 for c in maps["normal"][i]))
        angles.append(math.degrees(math.acos(min(1., sum(a*b for a, b in zip(recovered, normal))))))
        albedo = rgb(maps["base_color"][i], 65535)
        diffuse.extend(abs(a-b) for a, b in zip(pigment, albedo))
        estimated = shade(albedo, recovered, held["direction"])
        errors.extend(abs(a-b) for a, b in zip(estimated, rgb(target[i], 255)))
        z = (maps["height"][i][0] / 65535 - .5) * result["pbr"]["height_scale"]
        heights.append((z - height)**2)
        assert maps["orm"][i] == (maps["ao"][i][0], round(.6 * 65535), 0)
    p95 = sorted(angles)[int(.95 * len(angles))]
    rmse = math.sqrt(statistics.mean(heights))
    mae = statistics.mean(errors)
    print("Normal p95 (degrees), height RMS (m), diffuse and held-out MAE:", p95, rmse, statistics.mean(diffuse), mae)
    assert p95 < .5 and rmse < .00003 and statistics.mean(diffuse) < .001 and mae < .003
    assert abs(mae - result["holdout"]["linear_rgb_mae"]) < .00002


if __name__ == "__main__":
    client = McpClient(sys.argv[1], "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        with tempfile.TemporaryDirectory() as tmp:
            check(client, Path(tmp))
    finally:
        client.close()
