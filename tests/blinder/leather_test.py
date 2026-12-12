#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pebbled leather, run with the stdlib only. Numeric work uses Blender's Python.

Usage:
    python3 -S tests/blinder/leather_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib

MAPS = ("base_color", "metallic", "roughness", "normal", "height", "ao")
# 8-bit rounding versus 16-bit rounding of the same sample.
_QUANT = 0.5 / 255.0 + 0.5 / 65535.0


def decode_png(path: str) -> tuple[int, int, int, int, list[bytes]]:
    """Return bit depth, size, channels and unfiltered sample rows. Stdlib only."""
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
            width, height, bit, color, _comp, _filt, inter = struct.unpack(">IIBBBBB", chunk)
            if inter != 0:
                raise AssertionError(f"{path} is interlaced")
        elif tag == b"IDAT":
            idat += chunk
        elif tag == b"IEND":
            break
    channels = {0: 1, 2: 3}[color]
    stride = width * channels * (2 if bit == 16 else 1)
    rows = []
    cursor = 0
    raw = zlib.decompress(idat)
    for _ in range(height):
        if raw[cursor] != 0:
            raise AssertionError(f"{path} uses PNG filter {raw[cursor]}")
        cursor += 1
        rows.append(raw[cursor : cursor + stride])
        cursor += stride
    return bit, width, height, channels, rows


def assert_tiled(path: str) -> int:
    bit, _width, _height, channels, rows = decode_png(path)
    step = channels * (2 if bit == 16 else 1)
    assert rows[0] == rows[-1], path
    assert all(row[:step] == row[-step:] for row in rows), path
    return bit


def sample_digest(files: dict[str, str]) -> str:
    """Hash decoded sample bytes, not the compressed PNG."""
    digest = hashlib.sha256()
    for name in MAPS:
        _bit, _w, _h, _ch, rows = decode_png(files[name])
        payload = b"".join(rows)
        digest.update(name.encode("ascii"))
        digest.update(len(payload).to_bytes(8, "little"))
        digest.update(payload)
    return digest.hexdigest()


def test_leather(mod, root: str) -> None:
    import numpy as np

    def read_png(path: str) -> np.ndarray:
        bit, width, height, channels, rows = decode_png(path)
        buf = b"".join(rows)
        if bit == 16:
            packed = np.frombuffer(buf, dtype=np.uint8).reshape(height, width, channels, 2)
            samples = (packed[..., 0].astype(np.uint16) << 8) | packed[..., 1]
            return samples.astype(np.float64) / 65535.0
        return np.frombuffer(buf, dtype=np.uint8).reshape(height, width, channels).astype(np.float64) / 255.0

    def interior(path: str) -> np.ndarray:
        image = read_png(path)
        assert np.array_equal(image[0], image[-1]) and np.array_equal(image[:, 0], image[:, -1])
        return image[:-1, :-1]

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

    def isolated_pits(height: np.ndarray) -> np.ndarray:
        is_min = np.ones(height.shape, dtype=bool)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dx or dy:
                    is_min &= height < np.roll(np.roll(height, dy, 0), dx, 1)
        neighbors = np.zeros(height.shape)
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dx or dy:
                    neighbors += np.roll(np.roll(is_min, dy, 0), dx, 1)
        return is_min & (neighbors <= 2)

    def assert_slope(files: dict[str, str], strength: float) -> None:
        height = interior(files["height"])[..., 0]
        normal = interior(files["normal"])
        dx = (np.roll(height, -1, axis=1) - np.roll(height, 1, axis=1)) * strength
        dy = (np.roll(height, 1, axis=0) - np.roll(height, -1, axis=0)) * strength
        nx = normal[..., 0] * 2.0 - 1.0
        ny = normal[..., 1] * 2.0 - 1.0
        nz = normal[..., 2] * 2.0 - 1.0
        assert np.allclose(nx, -dx * nz, atol=5e-4)
        assert np.allclose(ny, -dy * nz, atol=5e-4)

    expect(lambda: mod.generate_surface(root, preset="pebbled_leather", resolution=32, chip=0.2), TypeError, "unknown options")
    expect(lambda: mod.generate_surface(root, preset="pebbled_leather", resolution=32, grain="w"), ValueError, "grain")
    expect(lambda: mod.generate_surface(root, preset="pebbled_leather", resolution=32, span_mm=True), TypeError, "millimetres")
    expect(lambda: mod.generate_surface(root, preset="pebbled_leather", resolution=32, pore_mm=3), ValueError, "pore_mm")
    expect(lambda: mod.generate_surface(root, preset="pebbled_leather", resolution=32, pebble_mm=30), ValueError, "too coarse")
    expect(lambda: mod.generate_surface(root, preset="pebbled_leather", resolution=32, pebble_mm=3.5), ValueError, "too coarse")
    expect(lambda: mod.generate_surface(root, preset="pebbled_leather", resolution=32, normal_strength=True), TypeError, "normal_strength")
    expect(lambda: mod.generate_surface(root, preset="pebbled_leather", resolution=32, normal_strength="flat"), TypeError, "normal_strength")
    expect(lambda: mod.generate_surface(root, preset="pebbled_leather", resolution=32, normal_strength=-0.1), ValueError, "finite")
    expect(lambda: mod.generate_surface(root, preset="pebbled_leather", resolution=32, normal_strength=float("nan")), ValueError, "finite")
    expect(lambda: mod.generate_surface(root, preset="pebbled_leather", resolution=32, normal_strength=float("inf")), ValueError, "finite")
    expect(
        lambda: mod.compose_surface(os.path.join(root, "bad-strength"), layers=[{"base_color": [1, 0, 0]}], normal_strength=True),
        TypeError,
        "normal_strength",
    )
    expect(
        lambda: mod.compose_surface(os.path.join(root, "bad-strength"), layers=[{"base_color": [1, 0, 0]}], normal_strength=float("nan")),
        ValueError,
        "finite",
    )

    spec = mod.generate_surface(os.path.join(root, "default"), preset="pebbled_leather", resolution=32, seed=0)
    again = mod.generate_surface(os.path.join(root, "default-again"), preset="pebbled_leather", resolution=32, seed=0)
    digest = sample_digest(spec["files"])
    assert digest == sample_digest(again["files"])
    assert spec["options"]["pebbles"] == 8 and spec["options"]["creases"] == 3
    assert spec["options"]["span_mm"] == 40 and spec["options"]["pebble_mm"] == 5
    assert spec["options"]["pore_mm"] == 0.9 and spec["options"]["relief_mm"] == 1
    assert spec["options"]["grain"] == "u"
    assert abs(spec["options"]["normal_strength"] - 31 / 80) < 1e-12
    assert spec["stats"]["metallic_mean"] == 0 and read_png(spec["files"]["metallic"]).max() == 0
    for name in MAPS:
        assert_tiled(spec["files"][name])

    fresh = mod.generate_surface(os.path.join(root, "fresh"), preset="pebbled_leather", resolution=129, seed=2, wear=0)
    worn = mod.generate_surface(os.path.join(root, "worn"), preset="pebbled_leather", resolution=129, seed=2, wear=1)
    height = interior(fresh["files"]["height"])[..., 0]
    rough = interior(fresh["files"]["roughness"])[..., 0]
    worn_rough = interior(worn["files"]["roughness"])[..., 0]
    albedo = interior(fresh["files"]["base_color"])
    albedo = np.where(albedo <= 0.04045, albedo / 12.92, ((albedo + 0.055) / 1.055) ** 2.4)
    ao = interior(fresh["files"]["ao"])[..., 0]
    assert decode_png(fresh["files"]["height"])[-1] == decode_png(worn["files"]["height"])[-1]
    crowns = height >= np.quantile(height, 0.8)
    assert float(worn_rough[crowns].mean()) < float(rough[crowns].mean()) - 0.12
    assert correlation(worn_rough, height) < correlation(rough, height) - 0.1
    pits = isolated_pits(height)
    count = fresh["options"]["pebbles"] ** 2
    assert count * 0.5 <= int(pits.sum()) <= count * 2, int(pits.sum())
    luma = albedo.mean(axis=-1)
    assert float(rough[pits].mean()) > float(rough.mean()) + 0.05
    assert float(luma[pits].mean()) < float(luma.mean()) - 0.008
    assert float(ao[pits].mean()) < float(ao.mean()) - 0.05
    assert float(height[pits].mean()) < float(height.mean()) - 0.05

    for grain, axis in (("u", 1), ("v", 0)):
        hide = mod.generate_surface(
            os.path.join(root, "grain-" + grain), preset="pebbled_leather", resolution=97, seed=1, grain=grain,
        )
        profile = interior(hide["files"]["height"])[..., 0]
        across = float(profile.mean(axis=axis).std())
        along = float(profile.mean(axis=1 - axis).std())
        assert across > along * 2.5, (grain, across, along)

    tinted = mod.generate_surface(
        os.path.join(root, "red"), preset="pebbled_leather", resolution=32, seed=0, color=(0.45, 0.08, 0.03),
    )
    red, green, blue = tinted["stats"]["base_color_mean"]
    assert red > green * 2 and red > blue * 2
    fine = mod.generate_surface(os.path.join(root, "fine"), preset="pebbled_leather", resolution=129, seed=0, scale=2)
    assert fine["options"]["pebbles"] == 16 and fine["options"]["creases"] == 6
    assert abs(fine["options"]["normal_strength"] - 128 / 80) < 1e-12
    wide = mod.generate_surface(
        os.path.join(root, "wide-span"), preset="pebbled_leather", resolution=97, seed=4, depth=16, span_mm=80,
    )
    assert wide["options"]["span_mm"] == 80 and abs(wide["options"]["normal_strength"] - 96 / 160) < 1e-12

    low = mod.generate_surface(os.path.join(root, "low"), preset="pebbled_leather", resolution=65, seed=4, depth=16)
    assert abs(low["options"]["normal_strength"] - 64 / 80) < 1e-12
    assert_slope(low["files"], low["options"]["normal_strength"])
    forced = mod.generate_surface(
        os.path.join(root, "forced"), preset="pebbled_leather", resolution=65, seed=4, depth=16, normal_strength=2,
    )
    assert forced["options"]["normal_strength"] == 2
    assert sample_digest(forced["files"]) != sample_digest(low["files"])
    assert_slope(forced["files"], 2)
    high = mod.generate_surface(os.path.join(root, "high"), preset="pebbled_leather", resolution=129, seed=4, depth=16)
    for role in ("base_color", "metallic", "roughness", "height"):
        coarse = interior(low["files"][role])
        fine_samples = interior(high["files"][role])[::2, ::2]
        assert coarse.shape == fine_samples.shape
        assert np.array_equal(coarse, fine_samples), role
    narrow = mod.generate_surface(os.path.join(root, "bit8"), preset="pebbled_leather", resolution=65, seed=4, depth=8)
    assert decode_png(narrow["files"]["height"])[0] == 8
    assert decode_png(low["files"]["height"])[0] == 16
    differed = False
    for role in MAPS:
        assert_tiled(low["files"][role])
        eight = read_png(narrow["files"][role])
        wide_image = read_png(low["files"][role])
        delta = float(np.max(np.abs(eight - wide_image)))
        assert delta <= _QUANT + 1e-12, (role, delta)
        differed = differed or delta > 0
    assert differed


def test_mcp(binary: str, root: Path) -> None:
    from agent_e2e_test import McpClient

    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        listing = client.call("tools/list")["result"]["tools"]
        names = {tool["name"] for tool in listing}
        assert "blinder_run_python" not in names
        schema = next(tool for tool in listing if tool["name"] == "blinder_generate_surface")
        assert "pebbled_leather" in schema["inputSchema"]["properties"]["preset"]["enum"]
        refused = client.call("tools/call", {"name": "blinder_run_python", "arguments": {"code": "result = 1"}})
        assert refused["result"]["isError"] is True
        assert "disabled" in refused["result"]["content"][0]["text"]
        rejected = client.call("tools/call", {"name": "blinder_generate_surface", "arguments": {
            "output_dir": str(root / "nope"), "preset": "velvet", "resolution": 32,
        }})
        assert rejected["result"]["isError"] is True
        assert not (root / "nope").exists()

        surface, _ = client.tool("blinder_generate_surface", {
            "output_dir": str(root / "mcp32"), "preset": "pebbled_leather", "resolution": 32, "seed": 0,
        })
        again, _ = client.tool("blinder_generate_surface", {
            "output_dir": str(root / "mcp32b"), "preset": "pebbled_leather", "resolution": 32, "seed": 0,
        })
        assert sample_digest(surface["files"]) == sample_digest(again["files"])
        assert surface["tileable"] is True and surface["period"] == 31
        assert surface["options"]["pebbles"] == 8 and surface["options"]["relief_mm"] == 1
        assert abs(surface["options"]["normal_strength"] - 31 / 80) < 1e-12
        assert surface["stats"]["metallic_mean"] == 0
        for path in surface["files"].values():
            assert_tiled(path)
        other, _ = client.tool("blinder_generate_surface", {
            "output_dir": str(root / "mcp-seed"), "preset": "pebbled_leather", "resolution": 32, "seed": 1,
        })
        assert sample_digest(other["files"]) != sample_digest(surface["files"])

        bit8, _ = client.tool("blinder_generate_surface", {
            "output_dir": str(root / "mcp8"), "preset": "pebbled_leather", "resolution": 65, "seed": 4, "depth": 8,
        })
        bit16, _ = client.tool("blinder_generate_surface", {
            "output_dir": str(root / "mcp16"), "preset": "pebbled_leather", "resolution": 65, "seed": 4, "depth": 16,
        })
        assert abs(bit8["options"]["normal_strength"] - 64 / 80) < 1e-9
        assert abs(bit8["stats"]["roughness_mean"] - bit16["stats"]["roughness_mean"]) < 0.002
        assert abs(bit8["stats"]["height_mean"] - bit16["stats"]["height_mean"]) < 0.002
        for role in MAPS:
            assert assert_tiled(bit8["files"][role]) == 8
            assert assert_tiled(bit16["files"][role]) == 16
    finally:
        client.close()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        code = (
            "import runpy; from blinder import surfaces; "
            f"runpy.run_path({os.path.abspath(__file__)!r})['test_leather'](surfaces, {tmp!r})"
        )
        subprocess.run(
            [args.blinder, "--background", "--python-exit-code", "1", "--python-expr", code],
            check=True,
            timeout=180,
        )
        test_mcp(args.blinder, Path(tmp))
    print("ok")


if __name__ == "__main__":
    main()
