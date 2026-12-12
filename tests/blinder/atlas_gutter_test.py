#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""MCP --no-python gutters for blinder_compose_surface.

Mask red >= 0.5 is mapped. The nearest texel inside an inclusive Euclidean radius
is copied onto all six maps and ORM; ties are the smaller (y, x), with no wrap.
Extended height keeps a flat raised patch's edge normals and AO flat.
"""

import json
import struct
import sys
import tempfile
import zlib
from pathlib import Path

from agent_e2e_test import McpClient
from lens_test import _chunk, read_png

RED, GREEN, YELLOW, BLUE = (255, 0, 0), (0, 255, 0), (255, 255, 0), (0, 0, 255)
MAGENTA, CYAN, FLAT = (255, 0, 255), (0, 255, 255), (128, 128, 255)
ROLES = ("base_color", "metallic", "roughness", "normal", "height", "ao")
ISLE, BG = (RED, 255, 64, 204, 255), (BLUE, 0, 255, 0, 0)
SPECS = {
    (0, 2): (GREEN, 200, 40, 80, 255), (2, 0): (YELLOW, 10, 90, 20, 255),
    (8, 15): (MAGENTA, 70, 50, 60, 255), (15, 9): (CYAN, 180, 30, 140, 128),
    (15, 8): (BLUE, 0, 255, 0, 127),
}

def write_png(path, n, pixels):
    rows = b"".join(b"\x00" + b"".join(bytes(p) for p in pixels[y * n:(y + 1) * n]) for y in range(n))
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", n, n, 8, 2, 0, 0, 0))
    png += _chunk(b"IDAT", zlib.compress(rows, 9)) + _chunk(b"IEND", b"")
    Path(path).write_bytes(png)


def spec(y, x):
    return ISLE if 6 <= y < 9 and 6 <= x < 9 else SPECS.get((y, x), BG)


def images(n, spec_at):
    rows = [spec_at(y, x) for y in range(n) for x in range(n)]
    roles = ("base_color", "metallic", "roughness", "height", "mask")
    return {role: [row[0] if role == "base_color" else (row[i],) * 3 for row in rows]
            for i, role in enumerate(roles)}


def nearest(y, x, mapped, radius):
    best = None
    for sy, sx in mapped:
        score = ((sy - y) ** 2 + (sx - x) ** 2, sy, sx)
        if score[0] <= radius * radius and (best is None or score < best):
            best = score
    return None if best is None else best[1:]


def load(path):
    return read_png(path)[-1]


def compose(client, root, name, n, spec_at, radius):
    made = images(n, spec_at)
    paths = {role: root / f"{name}-{role}.png" for role in made}
    for role, pixels in made.items():
        write_png(paths[role], n, pixels)
    report, _ = client.tool("blinder_compose_surface", {
        "output_dir": str(root / name), "resolution": n, "pack": "orm",
        "layers": [{role: str(paths[role]) for role in ("base_color", "metallic", "roughness", "height")}],
        "gutter": {"mask": str(paths["mask"]), "radius_px": radius},
    })
    return report


def reject(client, root, name, args, text):
    out = root / name
    reply = client.call("tools/call", {"name": "blinder_compose_surface", "arguments": {**args, "output_dir": str(out)}})
    message = json.loads(reply["result"]["content"][0]["text"]).get("error", "")
    assert reply["result"]["isError"] and text in message and not out.exists(), message


def check(client, root):
    n, radius = 16, 2
    mapped = {(y, x) for y in range(n) for x in range(n) if spec(y, x)[-1] >= 128}
    assert (nearest(2, 2, mapped, radius), nearest(2, 1, mapped, radius), nearest(8, 0, mapped, radius),
            nearest(15, 8, mapped, radius)) == ((0, 2), (2, 0), None, (15, 9))
    report = compose(client, root, "atlas", n, spec, radius)
    coords = [(y, x) for y in range(n) for x in range(n)]
    owners = [nearest(y, x, mapped, radius) for y, x in coords]
    padded = sum(owner is not None and xy not in mapped for xy, owner in zip(coords, owners))
    gutter = report["options"]["gutter"]
    assert (gutter["radius_px"], gutter["mapped_texels"], gutter["padded_texels"]) == (radius, len(mapped), padded)
    maps = {role: load(report["files"][role]) for role in ROLES}
    maps["orm"] = load(report["packed"]["path"])
    for i, ((y, x), owner) in enumerate(zip(coords, owners)):
        if (y, x) in mapped and 6 <= y < 9 and 6 <= x < 9:
            assert maps["normal"][i] == FLAT and maps["ao"][i] == (255, 255, 255)
        if owner is None:
            assert maps["base_color"][i] == BLUE
        elif (y, x) not in mapped:
            j = owner[0] * n + owner[1]
            assert all(maps[role][i] == maps[role][j] for role in maps)
            assert maps["orm"][i] == (maps["ao"][i][0], maps["roughness"][i][0], maps["metallic"][i][0])
    wide = compose(client, root, "wide", 32, lambda y, x: ISLE if 8 <= y < 16 and 8 <= x < 16 else BG, 2)
    half, _ = client.tool("blinder_downsample_surface", {
        "output_dir": str(root / "half"), "factor": 2, "files": wide["files"],
    })
    low_color, low_normal = load(half["files"]["base_color"]), load(half["files"]["normal"])
    assert low_color[4 * 16 + 8] == RED and low_normal[4 * 16 + 8] == FLAT and low_color[4 * 16 + 9] == BLUE
    full = compose(client, root, "full", 16, lambda y, x: ISLE if (y, x) == (3, 5) else BG, 32)
    assert tuple(full["options"]["gutter"][key] for key in ("mapped_texels", "padded_texels", "radius_px")) == (1, 255, 32)
    origin = 3 * 16 + 5
    sample = {role: load(full["files"][role]) for role in ("base_color", "normal", "ao")}
    assert sample["normal"][origin] == FLAT and sample["ao"][origin] == (255, 255, 255)
    assert set(sample["base_color"]) == {sample["base_color"][origin]}
    blank = images(16, lambda _y, _x: BG)
    paths = {role: root / f"blank-{role}.png" for role in blank}
    for role, pixels in blank.items():
        write_png(paths[role], 16, pixels)
    base = {"resolution": 16, "layers": [{role: str(paths[role]) for role in ("base_color", "metallic", "roughness", "height")}]}
    mask = {"mask": str(paths["mask"]), "radius_px": 1}
    reject(client, root, "empty", {**base, "gutter": mask}, "no mapped")
    write_png(root / "small.png", 8, [(255, 255, 255)] * 64)
    reject(client, root, "size", {**base, "gutter": {"mask": str(root / "small.png"), "radius_px": 1}}, "16 x 16")
    reject(client, root, "low", {**base, "gutter": {**mask, "radius_px": 0}}, "radius_px")
    reject(client, root, "high", {**base, "gutter": {**mask, "radius_px": 33}}, "radius_px")
    reject(client, root, "tile", {**base, "tileable": True, "gutter": mask}, "tileable")


if __name__ == "__main__":
    client = McpClient(sys.argv[1], "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        with tempfile.TemporaryDirectory() as tmp:
            check(client, Path(tmp))
    finally:
        client.close()
    print("Atlas gutter checks passed.")
