#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check camera, UV, occlusion and radiometry conventions through Python-disabled MCP."""

import argparse
import math
from pathlib import Path
import struct
import subprocess
import tempfile
import zipfile
import zlib

from agent_e2e_test import McpClient
from quadruped_test import read_glb


def png(path, pixel):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))

    rows = b"".join(b"\0" + b"".join(bytes(pixel(x, y)) for x in range(64)) for y in range(64))
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", 64, 64, 8, 2, 0, 0, 0))
                     + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))
    return str(path)


def read(path, channels):
    data = Path(path).read_bytes()
    assert struct.unpack_from(">IIBB", data, 16) == (32, 32, 8, 2 if channels == 3 else 0)
    assert data[37:41] == b"IDAT"
    raw = zlib.decompress(data[41:])
    stride = 1 + 32 * channels
    assert len(raw) == 32 * stride and not any(raw[::stride])
    return [tuple(raw[i:i + channels]) for y in range(32)
            for i in range(y * stride + 1, (y + 1) * stride, channels)]


def check_filtering(client, root, inset, mask, godot):
    """Same 16-texel chart magnified and minified in an independent GLB player."""
    for label in ("control", "gutter"):
        options = {} if label == "control" else {"gutter": {"mask": mask, "radius_px": 4}}
        surface, _ = client.tool("blinder_compose_surface", {
            "output_dir": str(root / label), "resolution": 32,
            "layers": [{"base_color": [0, 0, 0]}, {"base_color": [1, .25, 0], "mask": mask}], **options,
        })
        spec = {"name": "Filter", "schema_version": "1.0", "objects": [dict(inset, material="Ink")],
                "materials": {"Ink": {"pbr": surface["pbr"]}}}
        client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
        client.tool("blinder_publish_asset", {"profile": "gltf_game", "output_dir": str(root / label / "game")})
    (root / "project.godot").write_text("config_version=5\n")
    result = subprocess.run([
        godot, "--path", root, "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy",
        "--quit-after", "90", "--script", Path(__file__).resolve().parent / "consumers/atlas_filter.gd", "--", root,
    ], capture_output=True, text=True, timeout=90)
    assert result.returncode == 0 and "PASS: atlas" in result.stdout and "ERROR:" not in result.stderr, (
        result.stdout + result.stderr)
    print(result.stdout)


def check(client, root, godot=None):
    board = {"name": "Board", "kind": "mesh", "location": [0, 0, .5],
             "verts": [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]],
             "faces": [[0, 1, 2, 3]], "uvs": [[0, 0], [1, 0], [1, 1], [0, 1]]}
    block = dict(board, name="Cover", location=[0, 0, 1.5], scale=[.125, .125, 1])
    scene = {"name": "Projection", "schema_version": "1.0", "objects": [board, block]}

    def compile_scene(**changes):
        client.tool("blinder_compile_scene", {"spec": {**scene, **changes}, "clear": True})

    def bake(label, views, fail=False, **options):
        directory = root / label
        request = {"target": "Board", "resolution": 32, "output_dir": str(directory), "views": views, **options}
        if fail:
            response = client.call("tools/call", {"name": "blinder_project_reference", "arguments": request})
            assert response["result"]["isError"] and not directory.exists(), response
            return
        result, _ = client.tool("blinder_project_reference", request)
        paths = result["paths"]
        seen, missing = (read(paths[key], 1) for key in ("observed", "unseen"))
        assert sum(value == (255,) for value in seen) == result["observed"]
        mapped = read(paths["mapped"], 1)
        assert all(a[0] + b[0] == c[0] for a, b, c in zip(seen, missing, mapped))
        assert mapped.count((255,)) == result["texels"]
        assert result["coverage"] == result["observed"] / result["texels"]
        return result, read(paths["color"], 3)

    compile_scene()
    # On the board plane both cameras give exactly the same image coordinates.
    # Only the first camera sees the cover in the middle of the image.
    front = [[32, 0, -32, 80], [0, -32, -32, 80], [0, 0, -1, 2.5]]
    side = [[32, 0, -56, 92], *front[1:]]
    red = (200, 30, 10)
    blue = (10, 30, 200)
    left = {"projection": front, "image": png(root / "left.png", lambda x, y: red if y < 32 else blue)}
    right = {"projection": side, "image": png(root / "right.png", lambda x, y: blue)}
    candidates = [{"name": name, "projection": projection, "resolution": [64, 64]}
                  for name, projection in (("repeat", front), ("side", side))]
    single, pixels = bake("partial", [left], candidates=candidates)
    assert [v["potential_texels"] for v in single["candidates"]] == [64, 0]
    assert single["candidates"][0]["name"] == "side" and 0 < single["candidates"][0]["angle_weighted_texels"] < 64
    assert single["observed"] == 960 and single["views"][0]["occluded"] == 64, single
    assert single["atlas"] == {"fill": 1, "triangles": 2, "triangles_without_texels": 0,
                               "area_fraction_without_texels": 0}
    assert pixels.count((0, 0, 0)) == 64 and pixels[0] == red and pixels[-1] == blue
    both, pixels = bake("combined", [left, right], candidates=candidates)
    assert not any(v["potential_texels"] for v in both["candidates"])
    assert both["coverage"] == 1 and pixels[14 * 32 + 16] == blue
    assert both["mode"] == "appearance" and pixels[-1] == blue

    def linear(byte):
        return ((byte / 255 + .055) / 1.055) ** 2.4

    # At this point both cameras contribute; blending in sRGB or averaging
    # without angle weighting must fail this independent calculation.
    x, y = -23/32, 15/32
    a, b = [4 / ((x - camera) ** 2 + y*y + 4) for camera in (0, 1.5)]
    for lo, hi, sample in zip(red, blue, pixels[8 * 32 + 4]):
        assert math.isclose((linear(lo)*a + linear(hi)*b)/(a+b), linear(sample), abs_tol=.004)
    mask = png(root / "mask.png", lambda x, y: (255 if x < 32 else 0,) * 3)
    masked, _ = bake("masked", [{**right, "mask": mask}])
    assert masked["observed"] == 512 and masked["views"][0]["masked"] == 512
    back = [[32, 0, 32, 48], [0, 32, 32, 48], [0, 0, 1, 1.5]]
    assert bake("back", [{**left, "projection": back}])[0]["observed"] == 0
    bake("singular", [{**left, "projection": [[0]*4]*3}], fail=True)
    bake("duplicate", [left], fail=True, candidates=candidates*2)
    bake("missing", [left, dict(right, mask=str(root / "absent.png"))], fail=True)
    # Duplicate faces are removed by the mesh kernel. Use two distinct
    # triangles so the failure really exercises overlapping UV interiors.
    compile_scene(objects=[dict(board, faces=[[0, 1, 2], [0, 2, 3]], uvs=board["uvs"][:3] * 2)])
    bake("overlap", [left], fail=True)

    # A triangle with three times the surface area of its neighbor maps to
    # no pixel centers, even though every mapped texel is observed.
    split = dict(board, verts=[[-1, -1, 0], [1, -1, 0], [1, -.5, 0], [-1, .5, 0]],
                 faces=[[0, 1, 2], [0, 2, 3]],
                 uvs=[[0, 0], [.5, 0], [.5, .5], [.75, .75], [.76, .75], [.75, .76]])
    compile_scene(objects=[split])
    tiny, _ = bake("tiny", [left])
    assert tiny["coverage"] == 1 and tiny["atlas"]["triangles_without_texels"] == 1, tiny
    assert tiny["atlas"]["area_fraction_without_texels"] == .75

    # UV gutters are outside the chart. Unseen *inside* it must retain
    # the authored fallback, including at the edge of the observed region.
    inset = dict(board, uvs=[[.25, .25], [.75, .25], [.75, .75], [.25, .75]])
    compile_scene(objects=[inset])
    partial, _ = bake("inset", [{**right, "mask": mask}])
    assert partial["observed"] == 128 and partial["texels"] == 256
    assert partial["atlas"]["fill"] == .25 and not partial["atlas"]["triangles_without_texels"]
    paths = partial["paths"]
    surface, _ = client.tool("blinder_compose_surface", {
        "output_dir": str(root / "padded"), "resolution": 32,
        "layers": [{"base_color": [0, 1, 0]}, {"base_color": paths["color"], "mask": paths["observed"]}],
        "gutter": {"mask": paths["mapped"], "radius_px": 2},
    })
    colors = read(surface["files"]["base_color"], 3)
    assert colors[16*32:17*32] == [(0, 255, 0)] * 6 + [blue] * 10 + [(0, 255, 0)] * 16
    assert colors[6*32 + 8] == blue and colors[6*32 + 6] == (0, 255, 0)
    if godot:
        check_filtering(client, root, inset, paths["mapped"], godot)

    compile_scene(objects=[board])
    white = png(root / "white.png", lambda x, y: (100 if x < 32 else 200,) * 3)
    paint = png(root / "paint.png", lambda x, y: (50 if x < 32 else 107,) * 3)
    corrected = dict(left, image=paint, white_reference=white)
    bake("inconsistent", [left, corrected], fail=True)
    ratio, pixels = bake("ratio", [corrected])
    assert ratio["mode"] == "diffuse_ratio" and ratio["coverage"] == 1
    for i, color in enumerate(pixels):
        expected = linear(50) / linear(100) if i % 32 < 16 else linear(107) / linear(200)
        assert abs(linear(color[0]) - expected) < .004
    assert abs(pixels[0][0] - pixels[-1][0]) < 3
    color = Path(ratio["paths"]["color"])
    compile_scene(objects=[dict(board, material="Paint")], materials={"Paint": {"pbr": {"base_color_image": str(color)}}})
    for profile in ("gltf_game", "usd_arkit"):
        client.tool("blinder_publish_asset", {"profile": profile, "output_dir": str(root / profile)})
    doc, blob = read_glb(root / "gltf_game/asset.glb")
    tex = doc["materials"][0]["pbrMetallicRoughness"]["baseColorTexture"]["index"]
    image = doc["images"][doc["textures"][tex]["source"]]
    view = doc["bufferViews"][image["bufferView"]]
    start = view.get("byteOffset", 0)
    assert blob[start:start+view["byteLength"]] == color.read_bytes()
    with zipfile.ZipFile(root / "usd_arkit/asset.usdz") as archive:
        assert any(archive.read(p) == color.read_bytes() for p in archive.namelist() if p.endswith(".png"))
    print("Projection:", single["coverage"], "to", both["coverage"], "diffuse ratio:", pixels[0], pixels[-1])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--godot")
    args = parser.parse_args()
    client = McpClient(args.binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        with tempfile.TemporaryDirectory() as tmp:
            check(client, Path(tmp), args.godot)
    finally:
        client.close()
