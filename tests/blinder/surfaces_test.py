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
import json
import os
from pathlib import Path
import struct
import subprocess
import tempfile
import zlib

if __name__ != "__main__":
    import numpy as np

# 8-bit maps at 32², seed 0, default options. This is a texture change if it moves.
GOLDEN = {
    "chipped_enamel": "6179ab14ab331e6066c908fd416b1c8364c3066bbafe6a46fa66c49060fa4711",
    "brushed_metal": "7248d959246bb1ea347e5aebee1273fd803028fd379b48862418060b7122f6e4",
    "wood": "f69f430efe2e697a8cc69f37b8c742973a46a45ee3071934260e16a35d596463",
    "stone": "a4295ffd0acfbf838c270becd01318147b510b31ae4f314b39761297ea3b2d7b",
    "woven": "0dd9f88f29c7d00ee1c0612fbc4653eece0c4ce8c161b61e72d85bf44d7b1a80",
}
MAPS = ("base_color", "metallic", "roughness", "normal", "height", "ao")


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


def test_maps(mod, root) -> None:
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
        digest = fingerprint(spec["files"])
        assert digest == fingerprint(again["files"]), preset
        # Pebbled leather is covered in leather_test.py. A stored PNG hash would
        # move when zlib changes, so only the presets pinned here are byte-checked.
        if preset in GOLDEN:
            assert digest == GOLDEN[preset], preset
        assert spec["surface_version"] == 1
        assert spec["tileable"] is True and spec["normal_convention"] == "OPENGL"
        assert spec["period"] == 31 and spec["packed"] is None
        expected = {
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
        if preset == "pebbled_leather":
            expected.add("height_scale")
            assert spec["pbr"]["height_scale"] == .001
        elif preset == "reptile_scales":
            expected.add("height_scale")
            assert abs(spec["pbr"]["height_scale"] - .0015) < 1e-12
        assert set(spec["pbr"]) == expected, preset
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
        assert correlation(ny, -dy) > 0.9, preset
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

    # Probe the actual yarn crossing centers, not only a repeat hash.
    for pattern, repeat, length, step in (("plain", 2, 1, 1), ("twill", 4, 2, 1), ("satin", 5, 4, 2)):
        cloth = mod.generate_surface(os.path.join(root, pattern), preset="woven", weave=pattern,
                                     color=(1, 0, 0), weft_color=(0, 0, 1), resolution=161, threads=20)
        rgb = read_png(cloth["files"]["base_color"])[:-1:8, :-1:8]
        y, x = np.indices((20, 20))
        assert np.array_equal(rgb[..., 0] > rgb[..., 2], (x - step*y) % repeat < length)
        assert cloth["options"]["threads"] == 20 and cloth["stats"]["metallic_mean"] == 0
    expect(lambda: mod.generate_surface(root, preset="woven", weave="twill", threads=10), ValueError, "multiple")
    expect(lambda: mod.generate_surface(root, preset="woven", scale=2, threads=10), ValueError, "not both")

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
    test_layers(mod, Path(root))


def test_layers(mod, root):
    from blinder.textures import _write_png

    # An artist's relief mask extends to the left edge but shouldn't leak
    # into the opposite edge of a non-repeating UV island.
    mask = np.zeros((32, 32))
    mask[:, :10] = 1
    mask[:, 10:16] = .5
    path = str(root / "mask.png")
    _write_png(path, mask, depth=16)
    layers = [{"base_color": [0, 0, 1], "metallic": 1, "roughness": .2},
              {"mask": path, "base_color": [1, 0, 0], "roughness": .8, "height": .5}]
    dest = str(root / "relief")
    expect(lambda: mod.compose_surface(dest, layers=layers, resolution=32, tileable=True), ValueError, "edges")
    expect(lambda: mod.compose_surface(dest, layers=layers, resolution=16), ValueError, "16 x 16")
    assert not os.path.exists(dest)
    spec = mod.compose_surface(dest, layers=layers, resolution=32, pack="orm", depth=16)
    files = spec["files"]
    assert spec["period"] is None and not spec["tileable"]
    assert np.allclose(srgb_to_linear(read_png(files["base_color"])[12, 12]), [.5, 0, .5], atol=.00003)
    assert np.isclose(read_png(files["roughness"])[12, 12, 0], np.sqrt(.34), atol=.00002)
    assert np.all(read_png(files["metallic"]) == 1)
    normals = read_png(files["normal"])
    assert normals[0, 16, 0] > .8 and abs(normals[0, -1, 0] - .5) < .00001
    ao = read_png(files["ao"])
    assert ao[0, 16, 0] < .9 and ao[0, -1, 0] == 1
    assert np.array_equal(read_png(spec["packed"]["path"])[..., 0], ao[..., 0])
    expect(lambda: mod.compose_surface(dest, layers=layers, resolution=32), ValueError, "new directory")

    # Re-import albedo in sRGB and data as linear values. A no-op layer
    # should round-trip 16-bit PNGs exactly, including the scalar channels.
    source = {role: files[role] for role in ("base_color", "height", "metallic", "roughness")}
    copy = mod.compose_surface(str(root / "copy"), layers=[source, {"mask": 0, "height": 1}],
                               depth=16, resolution=32)
    for role in source:
        assert Path(files[role]).read_bytes() == Path(copy["files"][role]).read_bytes()
    assert "height_scale" not in copy["pbr"]
    for bad in ({"height_scale": .001}, {"span_m": .04}, {"height_scale": .001, "span_m": 0},
                {"height_scale": .001, "span_m": .04, "normal_strength": 1}):
        expect(lambda: mod.compose_surface(str(root / "bad-scale"), layers=[source], **bad),
               ValueError, "span_m")
    assert not (root / "bad-scale").exists()

    # A changing tangent direction must broaden the highlight even when
    # opposite slopes average to the same flat normal as the lower half.
    striped = np.indices((32, 32))[1] % 2
    normal = np.zeros((32, 32, 3))
    normal[..., 2] = 1
    normal[:16, :, 0] = (striped[:16] * 2 - 1) * .6
    normal[:16, :, 2] = .8
    _write_png(files["normal"], normal*.5+.5, depth=16)
    _write_png(files["base_color"], np.repeat(striped[..., None], 3, axis=2), depth=16)
    _write_png(files["roughness"], np.full((32, 32), .2), depth=16)
    lod = mod.downsample_surface(str(root / "lod"), files=files, depth=16, pack="orm")
    assert np.allclose(srgb_to_linear(read_png(lod["files"]["base_color"])), .5, atol=.00002)
    assert np.allclose(read_png(lod["files"]["normal"]), [.5, .5, 1], atol=.00003)
    rough = read_png(lod["packed"]["path"])[..., 1]
    assert np.allclose(rough[:8], np.sqrt(.4), atol=.00003)
    assert np.allclose(rough[8:], .2, atol=.00003)
    wood = {name: str(root / "wood" / f"{name}.png") for name in MAPS}
    tiles = mod.downsample_surface(str(root / "tiles"), files=wood, tileable=True)
    for image in tiles["files"].values():
        pixels = read_png(image)
        assert np.array_equal(pixels[0], pixels[-1]) and np.array_equal(pixels[:, 0], pixels[:, -1])


def test_lighting(client, root):
    """Compare a generated relief normal against a real inclined plane under three suns."""
    code = """
import blinder
from blinder import textures, surfaces
from mathutils import Vector
import numpy as np
from pathlib import Path

root = Path(root)
scene = blinder.context.scene
scene.render.engine = 'CYCLES'
scene.cycles.samples = 4
scene.cycles.use_denoising = False
scene.cycles.max_bounces = 0
scene.render.resolution_percentage = 100
scene.render.resolution_x = scene.render.resolution_y = 48
scene.render.image_settings.file_format = 'PNG'
scene.render.image_settings.color_mode = 'RGB'
scene.world = None

def link(data):
    obj = blinder.data.objects.new(data.name, data)
    scene.collection.objects.link(obj)
    return obj

cam = link(blinder.data.cameras.new('Orthographic'))
cam.location.z = 4
cam.data.type = 'ORTHO'
cam.data.ortho_scale = 1.25
scene.camera = cam
sun = link(blinder.data.lights.new('Probe', 'SUN'))
sun.data.energy = 3
sun.data.angle = 0

corners = [(-1,-1), (1,-1), (1,1), (-1,1)]
dx, dy = .24, .35
ramp = root / 'incline.png'
# PNG row zero is the high-V edge of the plane. Match the physical
# gradient of z = dx*x + dy*y, not the signs in the normal generator.
v, u = np.mgrid[1:0:64j, 0:1:64j]
textures._write_png(str(ramp), .5 + dx*(u-.5) + dy*(v-.5), depth=16)
maps = surfaces.compose_surface(str(root / 'incline'), resolution=64, height_scale=2, span_m=2,
                                layers=[{'base_color': [.5]*3, 'height': str(ramp)}], depth=16)
responses = []
for mapped in (False, True):
    plane = blinder.create_mesh('Swatch', [(x,y,0 if mapped else dx*x+dy*y) for x,y in corners], [[0,1,2,3]])
    uv = plane.data.uv_layers.new()
    for loop in plane.data.loops:
        x,y = corners[loop.vertex_index]
        uv.data[loop.index].uv = ((x+1)/2, (y+1)/2)
    material = blinder.api.create_pbr_material('Relief' if mapped else 'Reference', roughness=.65,
                                               normal_image=maps['files']['normal'] if mapped else None)
    blinder.assign_material(plane, material)
    samples = []
    for i, direction in enumerate(((0,-1,.55), (0,1,.55), (-1,0,.55))):
        sun.rotation_euler = Vector(direction).to_track_quat('Z','Y').to_euler()
        scene.render.filepath = str(root / f'{mapped}-{i}.png')
        blinder.ops.render.render(write_still=True)
        pixels = textures._read_png(scene.render.filepath)
        samples.append(float(pixels[8:-8, 8:-8].mean()))
    responses.append(samples)
    blinder.data.objects.remove(plane, do_unlink=True)
result = responses
"""
    result, _ = client.tool("blinder_run_python", {"code": f"root = {str(root)!r}\n" + code})
    assert result["ok"], result
    reference, mapped = result["result"]
    print("Cycles swatches, reference / mapped:", reference, mapped)
    assert reference[0] - reference[1] > .1, reference
    assert max(abs(a - b) for a, b in zip(reference, mapped)) < .025, (reference, mapped)


def test_mcp(binary, root):
    from agent_e2e_test import McpClient

    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_scene_reset", {})
        test_lighting(client, root)
        spec = json.loads(Path(__file__).with_name("fixtures").joinpath("task_lamp.blinder.json").read_text())
        client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
        surface, _ = client.tool("blinder_generate_surface", {
            "output_dir": str(root / "finish"), "preset": "chipped_enamel", "resolution": 128,
            "wear": .6, "pack": "orm", "seed": 42,
        })
        assert Path(surface["packed"]["path"]).is_file()
        physical, _ = client.tool("blinder_compose_surface", {
            "output_dir": str(root / "physical"), "tileable": True, "resolution": 128,
            "layers": [{"base_color": [.1, .4, .2], "height": surface["files"]["height"]}],
            "height_scale": .001, "span_m": .04,
        })
        assert abs(physical["options"]["normal_strength"] - 1.5875) < 1e-8
        reduced, _ = client.tool("blinder_downsample_surface", {
            "output_dir": str(root / "physical-mobile"), "tileable": True, "factor": 4,
            "height_scale": physical["pbr"]["height_scale"], "files": physical["files"],
        })
        assert reduced["resolution"] == 32 and reduced["pbr"]["height_scale"] == .001
        stained, _ = client.tool("blinder_compose_surface", {
            "output_dir": str(root / "stained"), "tileable": True, "resolution": 128,
            "layers": [{k: surface["files"][k] for k in ("base_color", "metallic", "roughness", "height")},
                       {"mask": surface["files"]["metallic"], "base_color": [.32, .18, .03]}],
        })
        assert stained["tileable"] and stained["stats"]["metallic_high"] > 0
        assert Path(stained["files"]["base_color"]).read_bytes() != Path(surface["files"]["base_color"]).read_bytes()
        original_finish = surface
        surface = stained
        revised, _ = client.tool("blinder_revise_materials", {"materials": {"Enamel": {"pbr": surface["pbr"]}}})
        assert revised["objects"] == ["Base", "Shade"]
        # A failed replacement that read the accepted albedo as scalar data
        # must not mutate that image's transfer function or keep a staged copy.
        def evaluate(code):
            result, _ = client.tool("blinder_run_python", {"code": code})
            assert result["ok"], result
            return result["result"]

        count = evaluate("result = len(blinder.data.images)")
        bad = client.call("tools/call", {"name": "blinder_revise_materials", "arguments": {
            "materials": {"Steel": {"pbr": {
                "roughness_image": surface["files"]["base_color"], "normal_image": str(root / "missing.png"),
            }}},
        }})["result"]
        assert bad["isError"]
        assert evaluate("result = len(blinder.data.images)") == count
        assert not client.tool("blinder_plan_delivery", {"profile": "gltf_game"})[0]["blocked"]
        for profile in ("gltf_game", "usd_arkit"):
            report, _ = client.tool("blinder_publish_asset", {
                "output_dir": str(root / profile), "profile": profile, "required": ["animation"],
                "options": {"export_animation": True} if profile.startswith("usd") else {},
            })
            assert report["runtime_scene_id"] == "lamp"
        asset = root / "gltf_game/asset.glb"
        raw = asset.read_bytes()
        doc = json.loads(raw[20:20 + struct.unpack_from("<I", raw, 12)[0]])
        mat, = [m for m in doc["materials"] if m["name"] == "Enamel"]
        assert ".revision_" not in json.dumps(doc)
        assert "normalTexture" in mat
        assert {"baseColorTexture", "metallicRoughnessTexture"} <= mat["pbrMetallicRoughness"].keys()
        # Multiple scene roots and embedded texture views must survive
        # rebuilding the vertex/index buffer for the single mobile skin.
        mobile, _ = client.tool("blinder_publish_asset", {
            "output_dir": str(root / "mobile"), "profile": "gltf_game", "batch_rigid": True,
            "budgets": {"max_draws": 2, "max_resident_bytes": 16777216},
        })
        assert mobile["realtime"]["textures"]["resident_bytes"] > 0
        packed = (root / "mobile/asset.glb").read_bytes()

        def images(data):
            size, = struct.unpack_from("<I", data, 12)
            manifest = json.loads(data[20:20+size])
            result = []
            for image in manifest["images"]:
                view = manifest["bufferViews"][image["bufferView"]]
                start = 28 + size + view.get("byteOffset", 0)
                result.append(data[start:start + view["byteLength"]])
            return result

        assert images(raw) == images(packed)
        embedded = images(raw)
        for ref, role in [(mat["pbrMetallicRoughness"]["baseColorTexture"], "base_color"),
                          (mat["normalTexture"], "normal")]:
            assert embedded[doc["textures"][ref["index"]]["source"]] == Path(surface["files"][role]).read_bytes()
        assert mat["occlusionTexture"]["index"] == mat["pbrMetallicRoughness"]["metallicRoughnessTexture"]["index"]
        # A compressed finish uses three pyramids, not four: AO shares ORM.
        compressed, _ = client.tool("blinder_publish_asset", {
            "output_dir": str(root / "compressed"), "profile": "gltf_ktx2", "required": ["animation"],
            "basis_target": "bc7_rgba", "budgets": {"max_resident_bytes": 3 * 21872},
        })
        assert compressed["realtime"]["textures"]["resident_bytes"] == 3 * 21872
        analysis, _ = client.tool("blinder_analyze_realtime", {
            "filepath": str(root / "compressed/asset.glb"), "basis_target": "bc7_rgba",
        })
        chosen = [row for row in analysis["textures"]["images"] if "selected" in row["roles"]]
        assert analysis["textures"]["used"] == len(chosen) == 3
        assert sorted(row["ktx2"]["basis_codec"] for row in chosen) == ["ETC1S", "UASTC", "UASTC"]
        assert all(row["mip_levels"] == 8 and row["resident_mip_bytes"] == 21872 for row in chosen)
        for finish in (original_finish, stained):
            client.tool("blinder_revise_materials", {"materials": {"Enamel": {"pbr": finish["pbr"]}}})
            assert evaluate("result = len(blinder.data.images)") == count
        client.tool("blinder_publish_asset", {
            "output_dir": str(root / "repeat"), "profile": "gltf_game", "required": ["animation"],
        })
        assert (root / "repeat/asset.glb").read_bytes() == raw
        evaluate("blinder.data.materials['Enamel'].node_tree.nodes['Normal'].image.colorspace_settings.name = 'sRGB'\n"
                 "result = True")
        rejection = client.call("tools/call", {"name": "blinder_publish_asset", "arguments": {
            "output_dir": str(root / "wrong-space"), "profile": "gltf_game",
        }})["result"]
        assert rejection["isError"] and "Enamel.Normal: expected Non-Color, got sRGB" in rejection["content"][0]["text"]
        assert not (root / "wrong-space").exists()
    finally:
        client.close()
    code = """
import sys
from pxr import Usd
stage = Usd.Stage.Open(sys.argv[-1])
shader = stage.GetPrimAtPath("/root/_materials/Enamel/Principled_BSDF")
for role in ("diffuseColor", "normal", "metallic", "roughness", "occlusion", "displacement"):
    link, = shader.GetAttribute("inputs:" + role).GetConnections()
    tex = stage.GetPrimAtPath(link.GetPrimPath())
    assert tex.GetAttribute("inputs:file").Get().resolvedPath, role
    assert tex.GetAttribute("inputs:sourceColorSpace").Get() == ("sRGB" if role == "diffuseColor" else "raw"), role
    if role == "normal":
        assert tuple(tex.GetAttribute("inputs:scale").Get())[:3] == (2, 2, 2)
        assert tuple(tex.GetAttribute("inputs:bias").Get())[:3] == (-1, -1, -1)
"""
    subprocess.run([binary, "--python-exit-code", "1", "--python-expr", code, "--", root / "usd_arkit/asset.usdz"],
                   check=True, timeout=30)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        code = (f"import runpy; from blinder import surfaces; "
                f"runpy.run_path({os.path.abspath(__file__)!r})['test_maps'](surfaces, {tmp!r})")
        subprocess.run([args.blinder, "--python-exit-code", "1", "--python-expr", code], check=True, timeout=180)
        test_mcp(args.blinder, Path(tmp))
    print("ok")


if __name__ == "__main__":
    main()
