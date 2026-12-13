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
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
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
    expect(lambda: mod.generate_surface(root, preset="pebbled_leather", resolution=32, height_scale=0.001), TypeError, "unknown options")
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
    assert abs(spec["pbr"]["height_scale"] - spec["options"]["relief_mm"] / 1000.0) < 1e-12
    for name in MAPS:
        assert_tiled(spec["files"][name])

    import blinder

    def displacement(mat):
        node = next(item for item in mat.node_tree.nodes if item.type == "DISPLACEMENT")
        output = next(item for item in mat.node_tree.nodes if item.type == "OUTPUT_MATERIAL")
        return {
            "scale": float(node.inputs["Scale"].default_value),
            "midlevel": float(node.inputs["Midlevel"].default_value),
            "space": str(node.space),
            "height_linked": bool(node.inputs["Height"].is_linked),
            "output_linked": bool(output.inputs["Displacement"].is_linked),
            "method": getattr(mat, "displacement_method", None),
        }

    hide = blinder.create_pbr_material("Hide", **spec["pbr"])
    plain = blinder.create_pbr_material("PlainHeight", height_image=spec["files"]["height"], roughness=0.5)
    untouched = blinder.create_pbr_material("Untouched", roughness=0.5)
    forced = blinder.create_pbr_material("ForcedScale", **{**spec["pbr"], "height_scale": 0.004})
    hide_node = displacement(hide)
    plain_node = displacement(plain)
    # Node sockets store single-precision floats, not the recipe's JSON doubles.
    assert abs(hide_node["scale"] - 0.001) < 1e-8, hide_node
    assert abs(plain_node["scale"] - 0.01) < 1e-8, plain_node
    forced_node = displacement(forced)
    assert abs(forced_node["scale"] - 0.004) < 1e-8
    assert abs(hide_node["midlevel"] - 0.5) < 1e-12 and abs(plain_node["midlevel"] - 0.5) < 1e-12
    assert hide_node["height_linked"] and hide_node["output_linked"]
    assert hide_node["space"] == "WORLD" and forced_node["space"] == "WORLD"
    assert plain_node["space"] == "OBJECT"
    assert hide_node["method"] == plain_node["method"] == getattr(untouched, "displacement_method", None)
    metal = mod.generate_surface(os.path.join(root, "metal"), preset="brushed_metal", resolution=16, seed=0)
    assert "height_scale" not in metal["pbr"]
    metal_node = displacement(blinder.create_pbr_material("Metal", **metal["pbr"]))
    assert abs(metal_node["scale"] - .01) < 1e-8 and metal_node["space"] == "OBJECT", metal_node
    expect(lambda: blinder.create_pbr_material("NoImage", height_scale=.001), ValueError, "height map")
    expect(lambda: blinder.create_pbr_material("BadBool", height_scale=True), TypeError, "metres")
    expect(lambda: blinder.create_pbr_material("BadText", height_scale="1mm"), TypeError, "metres")
    expect(lambda: blinder.create_pbr_material("BadNeg", height_scale=-0.001), ValueError, "metres")
    expect(lambda: blinder.create_pbr_material("BadNan", height_scale=float("nan")), ValueError, "metres")
    expect(lambda: blinder.create_pbr_material("BadInf", height_scale=float("inf")), ValueError, "metres")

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


def displacement_scale(graph: dict) -> tuple[float, float, str]:
    nodes = [node for node in graph["nodes"] if node["type"] == "ShaderNodeDisplacement"]
    assert len(nodes) == 1, [node["type"] for node in graph["nodes"]]
    node = nodes[0]
    linked_height = any(dst.startswith(node["id"] + ".") and dst.rsplit(".", 1)[-1] == "Height" for _, dst in graph["links"])
    linked_out = any(
        src.startswith(node["id"] + ".") and dst.rsplit(".", 1)[-1] == "Displacement" for src, dst in graph["links"]
    )
    assert linked_height and linked_out, graph["links"]
    assert "Height" not in node["inputs"]
    return float(node["inputs"]["Scale"]), float(node["inputs"]["Midlevel"]), node.get("properties", {}).get("space", "OBJECT")


def assert_node(got: tuple[float, float, str], scale: float, space: str) -> None:
    got_scale, got_mid, got_space = got
    assert abs(got_scale - scale) < 1e-8 and abs(got_mid - 0.5) < 1e-8 and got_space == space, got


def reopen_preview(binary: str, layers: list[tuple[Path, str]]) -> list[dict]:
    """Reopen composed layers and read Preview Surface displacement scale and bias."""
    pairs = [(str(path), material) for path, material in layers]
    code = (
        "import json\n"
        "from pxr import Usd, UsdGeom, UsdShade\n"
        f"pairs = {pairs!r}\n"
        "found = []\n"
        "for path, material_path in pairs:\n"
        "    stage = Usd.Stage.Open(path)\n"
        "    assert stage and not stage.GetCompositionErrors(), path\n"
        "    material = UsdShade.Material(stage.GetPrimAtPath(material_path))\n"
        "    surface = material.ComputeSurfaceSource()[0]\n"
        "    source, channel, _ = surface.GetInput('displacement').GetConnectedSource()\n"
        "    texture = UsdShade.Shader(source.GetPrim())\n"
        "    scale = texture.GetInput('scale').Get()\n"
        "    bias = texture.GetInput('bias').Get()\n"
        "    found.append({'scale': float(scale[0]), 'bias': float(bias[0]), 'channel': channel,\n"
        "                  'meters': float(UsdGeom.GetStageMetersPerUnit(stage))})\n"
        "print(json.dumps(found))\n"
    )
    proc = subprocess.run(
        [binary, "--background", "--python-exit-code", "1", "--python-expr", code],
        check=True, capture_output=True, text=True, timeout=120,
    )
    line = next(item for item in reversed(proc.stdout.splitlines()) if item.startswith("["))
    return json.loads(line)


def inspect_native(path, metres_per_unit, digest):
    """Follow bindings in a moved delivery, not just the source shader or the ZIP listing."""
    from pxr import Ar, Usd, UsdGeom, UsdShade

    stage = Usd.Stage.Open(str(path))
    assert not stage.GetCompositionErrors()
    assert UsdGeom.GetStageMetersPerUnit(stage) == metres_per_unit
    meshes = [prim for prim in stage.Traverse() if prim.IsA(UsdGeom.Mesh)]
    assert len(meshes) == 2
    for mesh in meshes:
        material = UsdShade.MaterialBindingAPI(mesh).ComputeBoundMaterial()[0]
        shader = material.ComputeSurfaceSource()[0]
        assert shader.GetIdAttr().Get() == "UsdPreviewSurface"
        displacement = material.ComputeDisplacementSource()[0]
        assert displacement and displacement.GetPrim() == shader.GetPrim(), (path, mesh)
        source, channel, _ = shader.GetInput("displacement").GetConnectedSource()
        texture = UsdShade.Shader(source.GetPrim())
        assert texture.GetIdAttr().Get() == "UsdUVTexture" and channel == "r"
        assert texture.GetInput("sourceColorSpace").Get() == "raw"
        scale = texture.GetInput("scale").Get()[0] * metres_per_unit
        bias = texture.GetInput("bias").Get()[0] * metres_per_unit
        assert abs(scale - .001) < 1e-8 and abs(bias + .0005) < 1e-8, (scale, bias)
        asset = texture.GetInput("file").Get()
        if path.suffix == ".usdz":
            assert asset.resolvedPath.startswith(str(path) + "["), asset
        else:
            assert Path(asset.resolvedPath).is_relative_to(path.parent), asset
        raw = Ar.GetResolver().OpenAsset(Ar.ResolvedPath(asset.resolvedPath)).GetBuffer()
        assert hashlib.sha256(raw).hexdigest() == digest
    print("Physical displacement:", path.name, Usd.GetVersion(), metres_per_unit, "m/unit")


def native_exports(client, root, surface, reader):
    spec = {
        "schema_version": "1.0",
        "materials": {"Hide": {"pbr": surface["pbr"]}},
        "objects": [
            {"kind": "cube", "name": "Unit", "material": "Hide"},
            {"kind": "cube", "name": "Scaled", "material": "Hide",
             "location": [4, 0, 0], "scale": [2, .5, 3]},
        ],
    }
    client.tool("blinder_compile_scene", {"clear": True, "spec": spec})
    digest = hashlib.sha256(Path(surface["files"]["height"]).read_bytes()).hexdigest()
    for profile, ext, units in (("usd_arkit", "usdz", 1), ("usd_standard", "usdc", 1),
                                ("usd_ascii", "usda", .01)):
        folder = root / profile
        if units == .01:
            # Publication profiles fix their coordinate system; exercise the
            # lower-level export override for non-metre stages.
            client.tool("blinder_export_asset", {
                "profile": profile, "filepath": str(folder / f"asset.{ext}"),
                "options": {"convert_scene_units": "CENTIMETERS"},
            })
        else:
            client.tool("blinder_publish_asset", {"profile": profile, "output_dir": str(folder)})
        moved = folder.rename(root / ("relocated " + profile))
        subprocess.run([*reader, "--inspect-native", moved / f"asset.{ext}", str(units), digest],
                       check=True, timeout=60)


def test_mcp(binary: str, root: Path, reader=None) -> None:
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
        assert abs(surface["pbr"]["height_scale"] - 0.001) < 1e-12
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

        flat = dict(surface["pbr"])
        flat.pop("height_scale")
        spec = {
            "schema_version": "1.0",
            "name": "LeatherScale",
            "materials": {"Hide": {"pbr": surface["pbr"]}, "Flat": {"pbr": flat}},
            "objects": [
                {"name": "HideSwatch", "kind": "plane", "material": "Hide"},
                {"name": "FlatSwatch", "kind": "plane", "material": "Flat", "location": [2, 0, 0]},
            ],
        }
        client.tool("blinder_compile_scene", {"spec": spec, "clear": True})

        def scales():
            hide, _ = client.tool("blinder_inspect_nodes", {"target": "Hide", "tree_type": "SHADER"})
            other, _ = client.tool("blinder_inspect_nodes", {"target": "Flat", "tree_type": "SHADER"})
            return displacement_scale(hide), displacement_scale(other)

        hide_scale, flat_scale = scales()
        assert_node(hide_scale, 0.001, "WORLD")
        assert_node(flat_scale, .01, "OBJECT")
        recipe = root / "leather.blinder.json"
        client.tool("blinder_save_scene", {"filepath": str(recipe)})
        saved = json.loads(recipe.read_text())
        assert saved["materials"]["Hide"]["pbr"]["height_scale"] == 0.001
        assert "height_scale" not in saved["materials"]["Flat"]["pbr"]
        client.tool("blinder_load_scene", {"filepath": str(recipe), "clear": True})
        reloaded_hide, reloaded_flat = scales()
        assert_node(reloaded_hide, 0.001, "WORLD")
        assert_node(reloaded_flat, .01, "OBJECT")

        revised = {"Hide": {"pbr": dict(surface["pbr"], height_scale=0.002)}}
        preview, _ = client.tool("blinder_revise_materials", {"materials": revised, "preview": True})
        applied, _ = client.tool("blinder_revise_materials", {
            "materials": revised, "expected_revision": preview["before"],
        })
        assert applied["materials"] == ["Hide"]
        hide_scale, flat_scale = scales()
        assert_node(hide_scale, 0.002, "WORLD")
        assert_node(flat_scale, .01, "OBJECT")
        for bad, text in ((True, "number"), (-0.001, "minimum"), ("1mm", "number")):
            rejected = client.call("tools/call", {"name": "blinder_revise_materials", "arguments": {
                "materials": {"Hide": {"pbr": dict(surface["pbr"], height_scale=bad)}},
            }})["result"]
            assert rejected["isError"] and text in rejected["content"][0]["text"], rejected
        assert_node(scales()[0], 0.002, "WORLD")

        mesh = {
            "type": "Mesh", "points": [[0, 0, 0], [1, 0, 0], [0, 1, 0]],
            "face_vertex_counts": [3], "face_vertex_indices": [0, 1, 2],
            "primvars": [{"name": "st", "type": "texCoord2f", "interpolation": "vertex",
                          "values": [[0, 0], [1, 0], [0, 1]]}],
        }
        stage = root / "source.usdc"
        client.tool("blinder_create_stage", {
            "output_path": str(stage), "default_prim": "/Model", "meters_per_unit": 0.01,
            "prims": [{"type": "Xform", "path": "/Model"}, dict(mesh, path="/Model/A")],
        })
        looks = root / "looks"
        hide_layer = looks / "hide.usda"
        zero_layer = looks / "zero.usda"
        override = looks / "override.usda"
        flat_layer = looks / "flat.usda"
        client.tool("blinder_bind_usd_finish", {
            "filepath": str(stage), "output_layer": str(hide_layer),
            "material_path": "/Model/Looks/Hide", "targets": ["/Model/A"], "pbr": surface["pbr"],
        })
        client.tool("blinder_bind_usd_finish", {
            "filepath": str(stage), "output_layer": str(zero_layer),
            "material_path": "/Model/Looks/Zero", "targets": ["/Model/A"],
            "pbr": surface["pbr"], "height_scale": 0,
        })
        client.tool("blinder_bind_usd_finish", {
            "filepath": str(stage), "output_layer": str(override),
            "material_path": "/Model/Looks/Override", "targets": ["/Model/A"],
            "pbr": surface["pbr"], "height_scale": 0.004,
        })
        client.tool("blinder_bind_usd_finish", {
            "filepath": str(stage), "output_layer": str(flat_layer),
            "material_path": "/Model/Looks/Flat", "targets": ["/Model/A"], "pbr": flat,
        })
        reopened = reopen_preview(binary, [
            (hide_layer, "/Model/Looks/Hide"),
            (zero_layer, "/Model/Looks/Zero"),
            (override, "/Model/Looks/Override"),
            (flat_layer, "/Model/Looks/Flat"),
        ])
        # 0.001 m / 0.01 m per stage unit. Explicit values stay in stage units.
        assert abs(reopened[0]["meters"] - 0.01) < 1e-8, reopened[0]
        assert abs(reopened[0]["scale"] - 0.1) < 1e-8 and abs(reopened[0]["bias"] + 0.05) < 1e-8, reopened[0]
        assert reopened[0]["channel"] == "r"
        assert abs(reopened[1]["scale"]) < 1e-8 and abs(reopened[1]["bias"]) < 1e-8, reopened[1]
        assert abs(reopened[2]["scale"] - 0.004) < 1e-8 and abs(reopened[2]["bias"] + 0.002) < 1e-8, reopened[2]
        assert abs(reopened[3]["scale"]) < 1e-8 and abs(reopened[3]["bias"]) < 1e-8, reopened[3]

        invalid = root / "invalid.usda"
        invalid.write_text(
            "#usda 1.0\n"
            "(\n"
            "    defaultPrim = \"Model\"\n"
            "    metersPerUnit = 0\n"
            "    upAxis = \"Y\"\n"
            ")\n"
            "def Xform \"Model\" {\n"
            "    def Mesh \"A\" {\n"
            "        int[] faceVertexCounts = [3]\n"
            "        int[] faceVertexIndices = [0, 1, 2]\n"
            "        point3f[] points = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]\n"
            "        texCoord2f[] primvars:st = [(0, 0), (1, 0), (0, 1)] (interpolation = \"vertex\")\n"
            "    }\n"
            "}\n",
            encoding="utf-8",
        )
        rejected = client.call("tools/call", {"name": "blinder_bind_usd_finish", "arguments": {
            "filepath": str(invalid), "output_layer": str(looks / "bad.usda"),
            "material_path": "/Model/Looks/Bad", "targets": ["/Model/A"], "pbr": surface["pbr"],
        }})["result"]
        assert rejected["isError"] and "metersPerUnit" in rejected["content"][0]["text"], rejected
        assert not (looks / "bad.usda").exists()
        kept = looks / "kept.usda"
        client.tool("blinder_bind_usd_finish", {
            "filepath": str(invalid), "output_layer": str(kept),
            "material_path": "/Model/Looks/Kept", "targets": ["/Model/A"],
            "pbr": surface["pbr"], "height_scale": 0.004,
        })
        kept_preview = reopen_preview(binary, [(kept, "/Model/Looks/Kept")])[0]
        assert abs(kept_preview["scale"] - 0.004) < 1e-8 and abs(kept_preview["bias"] + 0.002) < 1e-8, kept_preview
        if reader:
            native_exports(client, root, surface, reader)
    finally:
        client.close()


def main() -> None:
    if sys.argv[-4:-3] == ["--inspect-native"]:
        inspect_native(Path(sys.argv[-3]), float(sys.argv[-2]), sys.argv[-1])
        return
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    readers = parser.add_mutually_exclusive_group()
    readers.add_argument("--usd-python", help="Require native displacement export and reopen with external OpenUSD")
    readers.add_argument("--require-native", action="store_true",
                         help="Require native displacement export and reopen with the installed OpenUSD bindings")
    args = parser.parse_args()
    reader = None
    if args.require_native:
        reader = [args.blinder, "--python-exit-code", "1", "--python", os.path.abspath(__file__), "--"]
    elif args.usd_python:
        reader = [args.usd_python, __file__]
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
        test_mcp(args.blinder, Path(tmp), reader)
    print("ok")


if __name__ == "__main__":
    main()
