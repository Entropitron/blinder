#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Threshold an asymmetric studio photo through MCP with Python disabled.

The oracle is independent of the fitter: encoded Rec.709 luma, max RGB, or
alpha, foreground at ``value >= threshold`` before inversion, then square
dilation and square erosion. Neighborhoods are clipped to the frame, so an
edge pixel is not required to see samples outside the image. Row 0 of both
the source and the grayscale mask is the top of the picture.
"""

from __future__ import annotations

import json
import struct
import sys
import tempfile
import zlib
from pathlib import Path

from lens_test import _chunk, read_png

WIDTH = 18
HEIGHT = 14
LUMA = (0.2126, 0.7152, 0.0722)


def studio(x, y):
    """Opaque cutout on a clear backdrop. The shape is not a vertical mirror."""
    if (x, y) in {(0, 0), (1, 0), (2, 0), (0, 1), (0, 2), (8, 5), (10, 5), (12, 8)}:
        return (0, 80, 0, 255)
    if (x, y) == (4, 1):
        return (0, 60, 0, 255)
    if (x, y) == (WIDTH - 1, 6):
        return (0, 0, 255, 0)
    if (x, y) == (5, HEIGHT - 1):
        return (255, 255, 255, 10)
    return (0, 0, 0, 0)


def columns(x, y):
    """Two solid columns on the left. Erosion must keep the clipped outer column."""
    if x <= 1:
        return (0, 80, 0, 255)
    return (0, 0, 0, 255)


def flat(pixel):
    def paint(_x, _y):
        return pixel
    return paint


def write_png(path, paint, width=WIDTH, height=HEIGHT):
    rows = bytearray()
    for y in range(height):
        rows.append(0)
        for x in range(width):
            rows.extend(paint(x, y))
    png = b"\x89PNG\r\n\x1a\n" + _chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0))
    png += _chunk(b"IDAT", zlib.compress(bytes(rows), 9)) + _chunk(b"IEND", b"")
    Path(path).write_bytes(png)


def signal(pixel, channel):
    red, green, blue, alpha = (component / 255 for component in pixel)
    if channel == "luma":
        return LUMA[0] * red + LUMA[1] * green + LUMA[2] * blue
    if channel == "max":
        return max(red, green, blue)
    if channel == "alpha":
        return alpha
    raise AssertionError(channel)


def threshold(paint, channel, level, invert, width=WIDTH, height=HEIGHT):
    mask = [[signal(paint(x, y), channel) >= level for x in range(width)] for y in range(height)]
    if invert:
        mask = [[not bit for bit in row] for row in mask]
    return mask


def square(mask, radius, keep_all):
    if radius == 0:
        return [row[:] for row in mask]
    height, width = len(mask), len(mask[0])
    out = []
    for y in range(height):
        y0, y1 = max(0, y - radius), min(height - 1, y + radius)
        row = []
        for x in range(width):
            x0, x1 = max(0, x - radius), min(width - 1, x + radius)
            window = [mask[yy][xx] for yy in range(y0, y1 + 1) for xx in range(x0, x1 + 1)]
            row.append(all(window) if keep_all else any(window))
        out.append(row)
    return out


def predict(paint, *, channel="luma", threshold_value=0.19, invert=False, dilate_px=0, erode_px=0,
            width=WIDTH, height=HEIGHT):
    mask = threshold(paint, channel, threshold_value, invert, width, height)
    mask = square(mask, dilate_px, keep_all=False)
    return square(mask, erode_px, keep_all=True)


def edges(mask):
    names = []
    if any(row[0] for row in mask):
        names.append("left")
    if any(row[-1] for row in mask):
        names.append("right")
    if any(mask[0]):
        names.append("top")
    if any(mask[-1]):
        names.append("bottom")
    return names


def count(mask):
    return sum(bit for row in mask for bit in row)


def assert_gray(path, mask):
    width, height, channels, srgb, pixels = read_png(path)
    if (width, height, channels, srgb) != (len(mask[0]), len(mask), 1, False):
        raise AssertionError(f"grayscale header {(width, height, channels, srgb)} for {path}")
    for y, row in enumerate(mask):
        for x, bit in enumerate(row):
            got = pixels[y * width + x]
            want = (255,) if bit else (0,)
            if got != want:
                raise AssertionError(f"{path} pixel {(x, y)} is {got!r}, expected {want!r}")


def extract(client, image, output, **options):
    payload, _content = client.tool("blinder_extract_mask", {
        "image": str(image), "output": str(output), **options,
    })
    return payload


def expect_error(client, arguments, needle):
    reply = client.call("tools/call", {"name": "blinder_extract_mask", "arguments": arguments})
    result = reply["result"]
    if result.get("isError") is not True:
        raise AssertionError(reply)
    body = json.loads(result["content"][0]["text"])
    if body.get("code") != -32602 or needle not in body.get("error", ""):
        raise AssertionError(body)
    return body["error"]


def check_case(client, image, output, mask, **options):
    if count(mask) in (0, len(mask) * len(mask[0])):
        raise AssertionError("oracle case is empty or full")
    payload = extract(client, image, output, **options)
    if Path(payload["output"]) != Path(output):
        raise AssertionError(payload["output"])
    if payload["resolution"] != [len(mask[0]), len(mask)]:
        raise AssertionError(payload["resolution"])
    if payload["foreground_pixels"] != count(mask) or payload["touched_edges"] != edges(mask):
        raise AssertionError(payload)
    assert_gray(output, mask)
    return payload


def check(client, root):
    photo = root / "studio.png"
    write_png(photo, studio)
    luma = predict(studio)
    if luma == luma[::-1] or luma == [row[::-1] for row in luma]:
        raise AssertionError("studio mask is symmetric, so a flip would still pass")
    if predict(studio, channel="max") == luma or predict(studio, channel="alpha") == luma:
        raise AssertionError("channel controls do not change the mask")
    if edges(luma) != ["left", "top", "bottom"]:
        raise AssertionError(edges(luma))

    check_case(client, photo, root / "luma.png", luma)
    check_case(client, photo, root / "max.png", predict(studio, channel="max"), channel="max")
    check_case(client, photo, root / "alpha.png", predict(studio, channel="alpha"), channel="alpha")
    check_case(client, photo, root / "invert.png", predict(studio, invert=True), invert=True)
    # A one-pixel gap closes; erosion alone would delete the isolated mark.
    closed = predict(studio, dilate_px=1, erode_px=1)
    if closed == luma or closed == predict(studio, erode_px=1):
        raise AssertionError("dilate-then-erode did not change the oracle")
    check_case(client, photo, root / "closed.png", closed, dilate_px=1, erode_px=1)
    check_case(client, photo, root / "strict.png", predict(studio, threshold_value=0.23), threshold=0.23)
    check_case(client, photo, root / "loose.png", predict(studio, threshold_value=0.1), threshold=0.1)

    clip_w, clip_h = 10, 7
    clipped = root / "columns.png"
    write_png(clipped, columns, clip_w, clip_h)
    kept = predict(columns, erode_px=1, width=clip_w, height=clip_h)
    if [bit for row in kept for bit in row] != [x == 0 for _y in range(clip_h) for x in range(clip_w)]:
        raise AssertionError("clipped erosion should preserve only column 0")
    check_case(client, clipped, root / "eroded.png", kept, erode_px=1)

    blank = root / "blank.png"
    write_png(blank, flat((0, 0, 0, 255)))
    missing_out = root / "blank-mask.png"
    expect_error(client, {"image": str(blank), "output": str(missing_out)}, "empty or fills")
    if missing_out.exists():
        raise AssertionError("empty mask wrote a file")
    white = root / "white.png"
    write_png(white, flat((255, 255, 255, 255)))
    full_out = root / "white-mask.png"
    expect_error(client, {"image": str(white), "output": str(full_out)}, "empty or fills")
    if full_out.exists():
        raise AssertionError("full-frame mask wrote a file")

    # Radius 32 is legal and, on this small frame, floods every pixel.
    expect_error(client, {
        "image": str(photo), "output": str(root / "flood.png"), "dilate_px": 32,
    }, "empty or fills")
    expect_error(client, {
        "image": str(photo), "output": str(root / "wide.png"), "dilate_px": 33,
    }, "dilate_px")
    expect_error(client, {
        "image": str(photo), "output": str(root / "narrow.png"), "erode_px": -1,
    }, "erode_px")
    expect_error(client, {
        "image": str(photo), "output": str(root / "hot.png"), "threshold": 1.5,
    }, "threshold")
    expect_error(client, {
        "image": str(photo), "output": str(root / "green.png"), "channel": "green",
    }, "channel")

    kept_bytes = (root / "luma.png").read_bytes()
    expect_error(client, {"image": str(photo), "output": str(root / "luma.png")}, "new .png")
    if (root / "luma.png").read_bytes() != kept_bytes:
        raise AssertionError("rejected overwrite changed the mask")
    occupied = root / "occupied.png"
    occupied.write_bytes(b"keep")
    expect_error(client, {"image": str(photo), "output": str(occupied)}, "new .png")
    if occupied.read_bytes() != b"keep":
        raise AssertionError("existing output was replaced")
    expect_error(client, {"image": str(photo), "output": str(root / "mask.jpg")}, "new .png")
    absent = root / "missing.png"
    reply = client.call("tools/call", {"name": "blinder_extract_mask", "arguments": {
        "image": str(absent), "output": str(root / "nowhere.png"),
    }})
    if reply["result"].get("isError") is not True or str(absent) not in reply["result"]["content"][0]["text"]:
        raise AssertionError(reply)


if __name__ == "__main__":
    from agent_e2e_test import McpClient

    client = McpClient(sys.argv[1], "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        with tempfile.TemporaryDirectory(prefix="photo-mask-") as tmp:
            check(client, Path(tmp))
    finally:
        client.close()
