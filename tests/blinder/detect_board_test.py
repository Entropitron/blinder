#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Recover checkerboard marks from rough hints and fit the known cameras."""

import math
import random
import struct
import sys
import tempfile
import zlib
from pathlib import Path

from agent_e2e_test import McpClient

WIDTH, HEIGHT, FOCAL = 280, 200, 210.0
SQUARE = 1.0
COLS, ROWS = 5, 4
PRINCIPAL = (WIDTH / 2, HEIGHT / 2)
EYES = ((2.0, -1.5, 7.5), (5.2, 1.2, 6.5), (-0.6, 5.5, 7.2))
HIDDEN = (7, 12, 13)  # interior row-major indices on the first view


def _sub(a, b):
    return tuple(x - y for x, y in zip(a, b))


def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross(a, b):
    return (a[1] * b[2] - a[2] * b[1], a[2] * b[0] - a[0] * b[2], a[0] * b[1] - a[1] * b[0])


def _norm(v):
    return tuple(x / math.sqrt(_dot(v, v)) for x in v)


def camera(eye):
    """Pinhole looking at the board, +Z forward, image y downward."""
    center = ((COLS - 1) * SQUARE / 2, (ROWS - 1) * SQUARE / 2, 0.0)
    forward = _norm(_sub(center, eye))
    right = _norm(_cross(forward, (0.0, 1.0, 0.0)))
    down = _cross(forward, right)

    def project(point):
        delta = _sub(point, eye)
        depth = _dot(delta, forward)
        return (PRINCIPAL[0] + FOCAL * _dot(delta, right) / depth,
                PRINCIPAL[1] + FOCAL * _dot(delta, down) / depth)

    def shade(u, v):
        direction = tuple((u - PRINCIPAL[0]) / FOCAL * right[k]
                          + (v - PRINCIPAL[1]) / FOCAL * down[k] + forward[k] for k in range(3))
        if direction[2] >= -1e-8:
            return 0.45
        t = -eye[2] / direction[2]
        x, y = eye[0] + t * direction[0], eye[1] + t * direction[1]
        if not (-SQUARE <= x <= COLS * SQUARE and -SQUARE <= y <= ROWS * SQUARE):
            return 0.45
        return 0.93 if (math.floor(x / SQUARE) + math.floor(y / SQUARE)) % 2 == 0 else 0.07

    return project, shade


def _srgb(linear):
    linear = min(1.0, max(0.0, linear))
    coded = 12.92 * linear if linear <= 0.0031308 else 1.055 * linear ** (1 / 2.4) - 0.055
    return int(round(coded * 255))


def _png(path, rgba):
    def chunk(tag, payload):
        return struct.pack(">I", len(payload)) + tag + payload + struct.pack(">I", zlib.crc32(tag + payload) & 0xFFFFFFFF)

    stride = WIDTH * 4
    raw = b"".join(b"\x00" + rgba[row * stride:(row + 1) * stride] for row in range(HEIGHT))
    header = struct.pack(">IIBBBBB", WIDTH, HEIGHT, 8, 6, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(raw, 1))
                     + chunk(b"IEND", b""))


def render(shade, disks=()):
    samples = 4
    rgba = bytearray(WIDTH * HEIGHT * 4)
    for row in range(HEIGHT):
        for col in range(WIDTH):
            total = 0.0
            for oy in range(samples):
                for ox in range(samples):
                    total += shade(col + (ox + 0.5) / samples, row + (oy + 0.5) / samples)
            tone = _srgb(total / samples**2)
            rgba[(row * WIDTH + col) * 4:(row * WIDTH + col) * 4 + 4] = bytes((tone, tone, tone, 255))
    gray = bytes((_srgb(0.5),) * 3 + (255,))
    for u, v, radius in disks:
        for row in range(max(0, int(v - radius)), min(HEIGHT, int(v + radius) + 1)):
            for col in range(max(0, int(u - radius)), min(WIDTH, int(u + radius) + 1)):
                if (col + 0.5 - u)**2 + (row + 0.5 - v)**2 <= radius**2:
                    rgba[(row * WIDTH + col) * 4:(row * WIDTH + col) * 4 + 4] = gray
    return bytes(rgba)


def hints(project, name, order=((0, 0), (COLS - 1, 0), (COLS - 1, ROWS - 1), (0, ROWS - 1))):
    rng = random.Random(name)
    shifted = []
    for col, row in order:
        u, v = project((col * SQUARE, row * SQUARE, 0.0))
        angle = rng.random() * math.tau
        distance = 2.0 + 2.0 * rng.random()
        shifted.append([u + distance * math.cos(angle), v + distance * math.sin(angle)])
    return shifted


def mark(index):
    return (index % COLS) * SQUARE, (index // COLS) * SQUARE


def detect(client, image, name, corners):
    report, _ = client.tool("blinder_detect_board", {
        "image": str(image), "name": name, "grid": [COLS, ROWS],
        "square_size": SQUARE, "corners": corners,
    })
    return report


def refuse(client, **arguments):
    reply = client.call("tools/call", {"name": "blinder_detect_board", "arguments": arguments})
    assert reply["result"]["isError"], reply
    return reply["result"]["content"][0]["text"]


def check(client, root):
    views = []
    worst = 0.0
    for number, eye in enumerate(EYES):
        project, shade = camera(eye)
        disks = []
        if number == 0:
            pitch = math.dist(project((0, 0, 0)), project((SQUARE, 0, 0)))
            disks = [(*project((mark(index)[0], mark(index)[1], 0)), 0.42 * pitch) for index in HIDDEN]
        path = root / f"board-{number}.png"
        _png(path, render(shade, disks))
        report = detect(client, path.resolve(), f"cam-{number}", hints(project, f"cam-{number}"))
        assert report["resolution"] == [WIDTH, HEIGHT]
        view = report["view"]
        assert view["name"] == f"cam-{number}"
        found = set(report["indices"])
        missing = set(report["rejected_indices"])
        assert found.isdisjoint(missing) and found | missing == set(range(COLS * ROWS))
        assert missing == (set(HIDDEN) if number == 0 else set()), (number, sorted(missing))
        for index, xy, pixel in zip(report["indices"], view["board_xy"], view["pixels"]):
            assert xy == [mark(index)[0], mark(index)[1]]
            worst = max(worst, math.dist(pixel, project((xy[0], xy[1], 0.0))))
        views.append(view)
        if number == 0:
            reflected = hints(project, "axis", order=((0, 0), (0, ROWS - 1), (COLS - 1, ROWS - 1), (COLS - 1, 0)))
            text = refuse(client, image=str(path.resolve()), name="reflected", grid=[COLS, ROWS],
                          square_size=SQUARE, corners=reflected)
            assert "majority" in text, text
            turned = detect(client, path.resolve(), "turned", hints(
                project, "turned", order=((COLS - 1, ROWS - 1), (0, ROWS - 1), (0, 0), (COLS - 1, 0))))
            step = turned["view"]["pixels"][turned["indices"].index(1)]
            along = project(((COLS - 2) * SQUARE, (ROWS - 1) * SQUARE, 0.0))
            across = project(((COLS - 1) * SQUARE, (ROWS - 2) * SQUARE, 0.0))
            assert math.dist(step, along) < 0.30 and math.dist(step, along) < math.dist(step, across)
    assert worst < 0.30, worst
    print(f"marks within {worst:.3f} px")

    blank = root / "uniform.png"
    _png(blank, bytes((_srgb(0.5),) * 3 + (255,)) * (WIDTH * HEIGHT))
    text = refuse(client, image=str(blank.resolve()), name="flat", grid=[COLS, ROWS],
                  square_size=SQUARE, corners=[[40, 40], [200, 45], [190, 150], [50, 140]])
    assert "majority" in text or "contrast" in text, text
    project, _ = camera(EYES[0])
    ordered = hints(project, "cam-0")
    text = refuse(client, image=str((root / "board-0.png").resolve()), name="bowtie", grid=[COLS, ROWS],
                  square_size=SQUARE, corners=[ordered[0], ordered[2], ordered[1], ordered[3]])
    assert "convex" in text, text

    fit, _ = client.tool("blinder_fit_board", {"views": views, "resolution": [WIDTH, HEIGHT], "sigma_px": 0.25})
    assert not fit["rejected_views"], fit["rejected_views"]
    assert abs(fit["focal_px"] - FOCAL) < 1, fit["focal_px"]
    assert 0 < fit["sigma_focal_px"] < 3, fit["sigma_focal_px"]
    assert fit["rms_px"] < 0.2, fit["rms_px"]
    print(f"focal {fit['focal_px']:.2f} px (sigma {fit['sigma_focal_px']:.3f}), rms {fit['rms_px']:.3f} px")


def main():
    client = McpClient(sys.argv[1], "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        with tempfile.TemporaryDirectory(prefix="checker-photo-") as tmp:
            check(client, Path(tmp))
    finally:
        client.close()


if __name__ == "__main__":
    main()
