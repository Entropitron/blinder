#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Recover varying dielectric roughness from isolated specular exposures."""

import math
from pathlib import Path
import sys
import tempfile

from agent_e2e_test import McpClient
from impostor_capture_test import write_png
from leather_test import decode_png
from phase4_test import read_png


N = 32
SPAN = .08
AMPLITUDE = .00045
STRIP = 4
FALLBACK = .72
# Near-axis lights stay dim so the tight lobe is unclipped; wider lights use more gain.
SPEC = ((6, 20, .16), (9, 110, .16), (11, 200, .15), (14, 290, .14),
        (28, 45, .35), (36, 135, .55), (48, 225, .8), (62, 315, 1.1))
HELD = (18, 70, .18)


def unit(v):
    length = math.hypot(*v)
    return tuple(x / length for x in v)


def direction(theta, phi):
    theta, phi = math.radians(theta), math.radians(phi)
    return (math.sin(theta) * math.cos(phi), math.sin(theta) * math.sin(phi), math.cos(theta))


def sample(col, row):
    x = math.tau * ((col + .5) / N - .5)
    y = math.tau * (.5 - (row + .5) / N)
    slope = AMPLITUDE * math.tau / SPAN
    normal = unit((-slope * math.cos(x) * math.sin(y), -slope * math.sin(x) * math.cos(y), 1))
    pigment = (.425 + .225 * math.sin(x), .26 + .14 * math.cos(y), .19 + .11 * math.sin(x + y))
    wave = .5 + .5 * math.sin(math.tau * (row + .5) / N)
    if col < STRIP:
        rough = .34 + .05 * wave
    else:
        across = (col - STRIP + .5) / (N - STRIP - .5)
        rough = .30 + .49 * across * (.2 + .8 * wave)
    return pigment, normal, rough


def g1(cosine, alpha2):
    return 2 * cosine / (cosine + math.sqrt(alpha2 + (1 - alpha2) * cosine * cosine))


def specular(normal, light, rough):
    """Linear response for unit Lambertian white at normal incidence. V is +Z."""
    ndotl = sum(a * b for a, b in zip(normal, light))
    if ndotl <= 0:
        return 0.
    half = unit((light[0], light[1], light[2] + 1))
    ndoth = sum(a * b for a, b in zip(normal, half))
    ndotv = normal[2]
    alpha2 = rough ** 4
    dist = alpha2 / (math.pi * (ndoth * ndoth * (alpha2 - 1) + 1) ** 2)
    fresnel = .04 + .96 * (1 - half[2]) ** 5
    return math.pi * dist * fresnel * g1(ndotl, alpha2) * g1(ndotv, alpha2) / (4 * ndotv)


def encode(linear):
    curve = 12.92 * linear if linear <= .0031308 else 1.055 * linear ** (1 / 2.4) - .055
    return round(255 * curve)


def rgb(pixel):
    values = [c / 255 for c in pixel]
    return tuple(v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in values)


def capture(path, truth, light, gain, gloss, clip):
    pixels = []
    for index, (pigment, normal, rough) in enumerate(truth):
        if clip and index % N < STRIP:
            pixels.append((255, 255, 255))
            continue
        if gloss:
            linear = (gain * specular(normal, light, rough),) * 3
        else:
            cosine = max(0., sum(a * b for a, b in zip(normal, light)))
            linear = tuple(gain * cosine * channel for channel in pigment)
        pixels.append(tuple(encode(channel) for channel in linear))
    write_png(path, N, N, pixels, color_type=2)
    return {"image": str(path), "direction": light, "intensity": gain}


def relight_mae(surface, light, gain, image):
    target = read_png(image)[-1]
    errors = []
    for index, (normal, rough) in enumerate(surface):
        if index % N < STRIP:
            continue
        predicted = specular(normal, light, rough)
        errors.extend(abs(predicted - channel / gain) for channel in rgb(target[index]))
    return sum(errors) / len(errors)


def check(client, root):
    truth = [sample(col, row) for row in range(N) for col in range(N)]
    views = []
    for index in range(8):
        angle = math.radians(45 * index)
        light = unit((math.cos(angle), math.sin(angle), math.tan(math.radians(52))))
        views.append(capture(root / f"diffuse{index}.png", truth, light, 1, False, False))
    spec = [capture(root / f"spec{index}.png", truth, direction(theta, phi), gain, True, True)
            for index, (theta, phi, gain) in enumerate(SPEC)]
    theta, phi, gain = HELD
    held = capture(root / "held.png", truth, direction(theta, phi), gain, True, False)
    args = {"span_m": SPAN, "roughness": FALLBACK, "pack": "orm", "views": views,
            "specular_views": spec, "specular_holdout": held, "output_dir": str(root / "master")}
    for broken in ({"direction": spec[0]["direction"]}, {"image": spec[0]["image"]}):
        bad = dict(args, specular_holdout={**held, **broken}, output_dir=str(root / "bad"))
        reply = client.call("tools/call", {"name": "blinder_scan_surface", "arguments": bad})
        assert reply["result"]["isError"] and not (root / "bad").exists() and not list(root.glob(".scan-*"))
    result, _ = client.tool("blinder_scan_surface", args)
    assert result["coverage"] == 1
    assert result["roughness_coverage"] == result["specular_holdout"]["coverage"] == (N - STRIP) / N
    bit, width, height, channels, rows = decode_png(result["roughness_observed"])
    assert (bit, width, height, channels) == (8, N, N, 1)
    assert all(row == bytes([0] * STRIP + [255] * (N - STRIP)) for row in rows)
    maps = {}
    for role, path in (("roughness", result["files"]["roughness"]), ("ao", result["files"]["ao"]),
                       ("normal", result["files"]["normal"]),
                       ("orm", result["packed"]["path"])):
        w, h, bits, mode, maps[role] = read_png(path)
        assert (w, h, bits, mode) == (N, N, 16, 2)
    fallback = round(FALLBACK * 65535)
    gaps, errors = [], []
    for index, (_pigment, _normal, rough) in enumerate(truth):
        code = maps["roughness"][index][0]
        assert maps["roughness"][index] == (code,) * 3
        assert maps["orm"][index] == (maps["ao"][index][0], code, 0)
        if index % N < STRIP:
            assert code == fallback
            gaps.append(abs(rough - FALLBACK))
        else:
            errors.append(abs(code / 65535 - rough))
    written = [(unit(tuple(2*c/65535 - 1 for c in normal)), packed[1] / 65535)
               for normal, packed in zip(maps["normal"], maps["orm"], strict=True)]
    oracle = relight_mae(written, held["direction"], gain, held["image"])
    control = relight_mae([(n, FALLBACK) for n, _ in written], held["direction"], gain, held["image"])
    reported = result["specular_holdout"]["linear_rgb_mae"]
    assert min(gaps) > .3 and max(errors) < .01
    assert reported < .005 and abs(reported - oracle) < .00005 and control > .03 and reported * 8 < control
    flat = root / "flat.png"
    write_png(flat, N, N, [(128, 128, 128)] * (N * N), color_type=2)
    other, _ = client.tool("blinder_scan_surface", dict(
        args, specular_holdout={**held, "image": str(flat)}, output_dir=str(root / "decoy")))
    assert Path(result["files"]["roughness"]).read_bytes() == Path(other["files"]["roughness"]).read_bytes()
    assert Path(result["packed"]["path"]).read_bytes() == Path(other["packed"]["path"]).read_bytes()
    assert Path(result["roughness_observed"]).read_bytes() == Path(other["roughness_observed"]).read_bytes()
    assert other["specular_holdout"]["linear_rgb_mae"] > .2
    print("Roughness max abs, held-out MAE, decoded maps, uniform .72 MAE:", max(errors), reported, oracle, control)


if __name__ == "__main__":
    client = McpClient(sys.argv[1], "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        with tempfile.TemporaryDirectory() as tmp:
            check(client, Path(tmp))
    finally:
        client.close()
