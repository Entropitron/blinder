#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Layered PBR surfaces: pixel physics, regression hashes, and a runtime material.

Usage:
    python3 tests/blinder/surfaces_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import struct
import subprocess
import tempfile
import textwrap
import zlib

import numpy as np

# 8-bit maps at 32², seed 0, default options. This is a texture change if it moves.
GOLDEN = {
    "chipped_enamel": "f8c1b242882bc9cf336a133bd976e6d7080878b9d6770df4cce68c34f85b48fe",
    "brushed_metal": "65e452815ec8eabdc82271c71ab16983b7b6b341cc0e501d666aefb0535986a9",
    "wood": "2ed9f67a8b17cc49e1fcf53cd71790e71419a08065b219ca52e4147fda84332a",
    "stone": "f47db8f433e0ea1ec16afb327a09c66681c475bd6b1c0de21db356654e74619f",
}
MAPS = ("base_color", "metallic", "roughness", "normal", "height", "ao")
MARKER = "BLINDER_SURFACE_JSON:"


def module_dir() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "scripts", "modules", "blinder"))


def load_surfaces():
    path = os.path.join(module_dir(), "surfaces.py")
    spec = importlib.util.spec_from_file_location("surfaces_under_test", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def read_png(path: str) -> np.ndarray:
    data = open(path, "rb").read()
    if data[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"{path} is not a PNG")
    pos = 8
    width = height = bit = color = None
    idat = b""
    while pos + 8 <= len(data):
        length = struct.unpack(">I", data[pos : pos + 4])[0]
        tag = data[pos + 4 : pos + 8]
        chunk = data[pos + 8 : pos + 8 + length]
        pos += 12 + length
        if tag == b"IHDR":
            width, height, bit, color, comp, _filt, inter = struct.unpack(">IIBBBBB", chunk)
            if (comp, inter) != (0, 0):
                raise AssertionError(f"{path} is compressed or interlaced in an unexpected way")
        elif tag == b"IDAT":
            idat += chunk
        elif tag == b"IEND":
            break
    channels = {0: 1, 2: 3}[color]
    sample = 2 if bit == 16 else 1
    stride = width * channels * sample
    rows = []
    cursor = 0
    raw = zlib.decompress(idat)
    for _ in range(height):
        if raw[cursor] != 0:
            raise AssertionError(f"{path} uses PNG filter {raw[cursor]}")
        cursor += 1
        rows.append(raw[cursor : cursor + stride])
        cursor += stride
    buf = b"".join(rows)
    if bit == 16:
        packed = np.frombuffer(buf, dtype=np.uint8).reshape(height, width, channels, 2)
        samples = (packed[..., 0].astype(np.uint16) << 8) | packed[..., 1]
        return samples.astype(np.float64) / 65535.0
    return np.frombuffer(buf, dtype=np.uint8).reshape(height, width, channels).astype(np.float64) / 255.0


def png_depth(path: str) -> int:
    data = open(path, "rb").read()
    return struct.unpack(">IIBBBBB", data[16:29])[2]


def fingerprint(files: dict[str, str]) -> str:
    digest = hashlib.sha256()
    for name in MAPS:
        data = open(files[name], "rb").read()
        digest.update(name.encode("ascii"))
        digest.update(len(data).to_bytes(8, "little"))
        digest.update(data)
    return digest.hexdigest()


def srgb_to_linear(color: np.ndarray) -> np.ndarray:
    return np.where(color <= 0.04045, color / 12.92, ((color + 0.055) / 1.055) ** 2.4)


def correlation(left: np.ndarray, right: np.ndarray) -> float:
    left = left - left.mean()
    right = right - right.mean()
    denom = np.sqrt((left * left).mean() * (right * right).mean())
    return float((left * right).mean() / max(float(denom), 1e-12))


def expect(fn, exc: type[BaseException], text: str) -> None:
    try:
        fn()
    except exc as err:
        if text not in str(err):
            raise AssertionError(f"{err!r} does not contain {text!r}") from err
        return
    raise AssertionError(f"expected {exc.__name__}")


def test_pure(mod) -> None:
    root = tempfile.mkdtemp(prefix="blinder_surfaces_")
    expect(lambda: mod.generate_surface(root, preset="velvet", resolution=32), ValueError, "preset")
    expect(lambda: mod.generate_surface(root, preset="wood", resolution=32, chip=0.2), TypeError, "unknown options")
    expect(lambda: mod.generate_surface(root, preset="wood", resolution=True), TypeError, "resolution")
    expect(lambda: mod.generate_surface(root, preset="wood", resolution=8), ValueError, "resolution")
    expect(lambda: mod.generate_surface(root, preset="wood", resolution=32, seed=-1), ValueError, "seed")
    expect(lambda: mod.generate_surface(root, preset="wood", resolution=32, pack="unity_mask"), ValueError, "pack")
    expect(lambda: mod.generate_surface(root, preset="wood", resolution=32, color=(1, 0)), TypeError, "color")
    expect(lambda: mod.generate_surface(root, preset="brushed_metal", resolution=32, direction="w"), ValueError, "direction")
    expect(lambda: mod.generate_surface("", preset="wood", resolution=32), TypeError, "output_dir")

    for preset in mod.PRESETS:
        spec = mod.generate_surface(os.path.join(root, preset), preset=preset, resolution=32, seed=0)
        again = mod.generate_surface(os.path.join(root, preset + "_again"), preset=preset, resolution=32, seed=0)
        assert fingerprint(spec["files"]) == GOLDEN[preset], preset
        assert fingerprint(again["files"]) == GOLDEN[preset], preset
        assert spec["surface_version"] == 1
        assert spec["tileable"] is True and spec["normal_convention"] == "OPENGL"
        assert spec["period"] == 31 and spec["packed"] is None
        assert set(spec["pbr"]) == {
            "base_color",
            "metallic",
            "roughness",
            "normal_convention",
            "base_color_image",
            "metallic_image",
            "roughness_image",
            "normal_image",
            "ao_image",
            "height_image",
        }
        images = {name: read_png(spec["files"][name]) for name in MAPS}
        for name, image in images.items():
            assert image.shape == (32, 32, 3), name
            assert np.array_equal(image[0], image[-1]), name
            assert np.array_equal(image[:, 0], image[:, -1]), name
            assert float(image.min()) >= 0.0 and float(image.max()) <= 1.0
            if name not in ("base_color", "normal"):
                assert np.array_equal(image[..., 0], image[..., 1]) and np.array_equal(image[..., 0], image[..., 2])
        height = images["height"][:-1, :-1, 0]
        normal = images["normal"][:-1, :-1]
        dx = np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)
        dy = np.roll(height, 1, axis=0) - np.roll(height, -1, axis=0)
        nx = normal[..., 0] * 2.0 - 1.0
        ny = normal[..., 1] * 2.0 - 1.0
        assert correlation(nx, -dx) > 0.9, preset
        assert correlation(ny, dy) > 0.9, preset
        assert float((normal[..., 2] * 2.0 - 1.0).min()) > 0.0, preset
        assert correlation(images["ao"][:-1, :-1, 0], height) > 0.75, preset
        assert float(height.std()) > 0.04, preset
        linear = srgb_to_linear(images["base_color"])
        assert np.allclose(linear.mean(axis=(0, 1)), spec["stats"]["base_color_mean"], atol=0.01)

    other = mod.generate_surface(os.path.join(root, "seed1"), preset="stone", resolution=32, seed=1)
    assert fingerprint(other["files"]) != GOLDEN["stone"]

    enamel = mod.generate_surface(os.path.join(root, "enamel_phys"), preset="chipped_enamel", resolution=32, seed=0)
    metal = read_png(enamel["files"]["metallic"])[:-1, :-1, 0]
    rough = read_png(enamel["files"]["roughness"])[:-1, :-1, 0]
    height = read_png(enamel["files"]["height"])[:-1, :-1, 0]
    albedo = srgb_to_linear(read_png(enamel["files"]["base_color"])[:-1, :-1])
    exposed = metal > 0.8
    coated = metal < 0.15
    assert float(exposed.mean()) > 0.04 and float(coated.mean()) > 0.5
    assert correlation(metal, height) < -0.7
    assert float(rough[exposed].mean()) < float(rough[coated].mean()) - 0.05
    metal_color = np.array([0.54, 0.55, 0.57])
    enamel_color = np.array([0.03, 0.08, 0.18])
    exposed_metal = np.linalg.norm(albedo[exposed] - metal_color, axis=-1)
    exposed_enamel = np.linalg.norm(albedo[exposed] - enamel_color, axis=-1)
    assert np.all(exposed_metal < exposed_enamel)
    coated_metal = np.linalg.norm(albedo[coated] - metal_color, axis=-1)
    coated_enamel = np.linalg.norm(albedo[coated] - enamel_color, axis=-1)
    assert np.all(coated_enamel < coated_metal)
    low = mod.generate_surface(os.path.join(root, "chip_low"), preset="chipped_enamel", resolution=32, seed=2, chip=0.05)
    high = mod.generate_surface(os.path.join(root, "chip_high"), preset="chipped_enamel", resolution=32, seed=2, chip=0.7)
    assert high["stats"]["metallic_mean"] > low["stats"]["metallic_mean"] + 0.15

    horizontal = mod.generate_surface(os.path.join(root, "brush_u"), preset="brushed_metal", resolution=32, seed=1, direction="u")
    vertical = mod.generate_surface(os.path.join(root, "brush_v"), preset="brushed_metal", resolution=32, seed=1, direction="v")
    for spec, profile_axis in ((horizontal, 0), (vertical, 1)):
        groove = read_png(spec["files"]["height"])[:-1, :-1, 0]
        profile = float(np.mean(np.abs(np.diff(groove, axis=profile_axis))))
        along = float(np.mean(np.abs(np.diff(groove, axis=1 - profile_axis))))
        assert profile > along * 3.0, spec["options"]["direction"]
        metallic = read_png(spec["files"]["metallic"])
        assert float(metallic.min()) == 1.0
    tinted = mod.generate_surface(
        os.path.join(root, "brush_red"),
        preset="brushed_metal",
        resolution=32,
        seed=0,
        color=(0.8, 0.1, 0.1),
    )
    red, green, blue = tinted["stats"]["base_color_mean"]
    assert red > green and red > blue

    worn = mod.generate_surface(os.path.join(root, "wood_worn"), preset="wood", resolution=32, seed=0, wear=1.0)
    fresh = mod.generate_surface(os.path.join(root, "wood_fresh"), preset="wood", resolution=32, seed=0, wear=0.0)
    assert worn["stats"]["roughness_mean"] > fresh["stats"]["roughness_mean"] + 0.15
    assert read_png(fresh["files"]["metallic"]).max() == 0.0
    assert fresh["options"]["rings"] >= 3

    stone = mod.generate_surface(os.path.join(root, "stone_grains"), preset="stone", resolution=32, seed=0, grains=4)
    assert stone["options"]["grains"] == 4
    assert read_png(stone["files"]["metallic"]).max() == 0.0
    assert stone["stats"]["roughness_mean"] > 0.5

    packed = mod.generate_surface(os.path.join(root, "orm"), preset="chipped_enamel", resolution=32, seed=0, pack="orm")
    orm = read_png(packed["packed"]["path"])
    assert packed["packed"]["channels"] == {"R": "ao", "G": "roughness", "B": "metallic"}
    assert np.array_equal(orm[..., 0], read_png(packed["files"]["ao"])[..., 0])
    assert np.array_equal(orm[..., 1], read_png(packed["files"]["roughness"])[..., 0])
    assert np.array_equal(orm[..., 2], read_png(packed["files"]["metallic"])[..., 0])
    assert fingerprint(packed["files"]) == GOLDEN["chipped_enamel"]
    mrao = mod.generate_surface(os.path.join(root, "mrao"), preset="stone", resolution=32, seed=0, pack="mrao")
    mask = read_png(mrao["packed"]["path"])
    assert np.array_equal(mask[..., 0], read_png(mrao["files"]["metallic"])[..., 0])
    assert np.array_equal(mask[..., 1], read_png(mrao["files"]["roughness"])[..., 0])
    assert np.array_equal(mask[..., 2], read_png(mrao["files"]["ao"])[..., 0])

    flat = mod.generate_surface(os.path.join(root, "flat"), preset="wood", resolution=16, seed=0, normal_strength=0)
    normal = np.rint(read_png(flat["files"]["normal"]) * 255.0).astype(np.uint8)
    assert set(map(tuple, normal.reshape(-1, 3))) == {(128, 128, 255)}
    wide = mod.generate_surface(os.path.join(root, "wide"), preset="stone", resolution=16, seed=0, depth=16)
    assert png_depth(wide["files"]["height"]) == 16
    changed = mod.generate_surface(os.path.join(root, "scale"), preset="wood", resolution=32, seed=0, scale=2)
    assert fingerprint(changed["files"]) != GOLDEN["wood"]


def test_binary(blinder_bin: str) -> None:
    root = tempfile.mkdtemp(prefix="blinder_surfaces_bin_")
    script = os.path.join(root, "run.py")
    out = os.path.join(root, "maps")
    source = textwrap.dedent(
        f"""
        import json
        import os
        import blinder
        blinder.__path__.insert(0, {module_dir()!r})
        from blinder.surfaces import PRESETS, generate_surface
        out = {out!r}
        for preset in PRESETS:
            generate_surface(os.path.join(out, preset), preset=preset, resolution=32, seed=0)
        spec = generate_surface(os.path.join(out, "enamel"), preset="chipped_enamel", resolution=32, seed=0, pack="orm")
        mat = blinder.create_pbr_material("Enamel", **spec["pbr"])
        linked = sorted({{node.label for node in mat.node_tree.nodes if getattr(node, "image", None) is not None}})
        print({MARKER!r} + json.dumps({{"linked": linked}}))
        """
    )
    with open(script, "w", encoding="utf-8") as handle:
        handle.write(source)
    proc = subprocess.run([blinder_bin, "--python", script], capture_output=True, text=True, timeout=180)
    if proc.returncode != 0:
        raise AssertionError(f"runtime failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER) :])
    if payload is None:
        raise AssertionError(f"missing marker\nSTDOUT:\n{proc.stdout}")
    for label in ("Base Color", "Metallic", "Roughness", "Normal", "AO", "Height"):
        assert label in payload["linked"], payload
    for preset, digest in GOLDEN.items():
        files = {name: os.path.join(out, preset, f"{name}.png") for name in MAPS}
        assert fingerprint(files) == digest, preset


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    test_pure(load_surfaces())
    test_binary(args.blinder)
    print("ok")


if __name__ == "__main__":
    main()
