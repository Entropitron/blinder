#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Route KHR_texture_basisu between PNG fallback and Basis, including orientation.

The host stays on the standard library. It asks the Blinder binary to export one
tiny GLB, then imports PNG, preferred Basis, mandatory Basis, URI, data URI and
an absent preference. ``--consumers`` compares imported Basis pixels, alpha
included, with ``node tests/blinder/consumers/gltf_basisu.cjs``.
"""

import argparse
import base64
import json
import struct
import subprocess
import sys
import tempfile
from pathlib import Path


WIDTH = 8


def texel(x, y):
    """Bottom-up ramp. A vertical flip moves the bright green to the first row."""
    blue = 1.0 if (x // 4) ^ (y // 4) else 0.0
    return (x / (WIDTH - 1), y / (WIDTH - 1), blue, 1.0)


def pattern(flip=False, data=False):
    rows = []
    for y in range(WIDTH):
        source = (WIDTH - 1 - y) if flip else y
        for x in range(WIDTH):
            rows.extend(texel(x, source))
            if data:
                rows[-1] = (x + source) / (2 * (WIDTH - 1))
    return rows


def mae(got, want):
    return sum(abs(a - b) for a, b in zip(got, want, strict=True)) / len(want)


def parse_glb(path):
    raw = path.read_bytes()
    offset = 12
    doc = blob = None
    while offset + 8 <= len(raw):
        size, kind = struct.unpack_from("<I4s", raw, offset)
        chunk = raw[offset + 8:offset + 8 + size]
        offset += 8 + size
        if kind == b"JSON":
            doc = json.loads(chunk)
        elif kind == b"BIN\x00":
            blob = chunk
    return doc, blob


def image_payload(doc, blob, image):
    view = doc["bufferViews"][image["bufferView"]]
    start = view.get("byteOffset", 0)
    return blob[start:start + view["byteLength"]]


def write_gltf(path, doc):
    path.write_text(json.dumps(doc, separators=(",", ":")))


def mip_fixture(source):
    """Assemble a non-square chain from a real UASTC block (not a filtering test)."""
    dfd, size = struct.unpack_from("<II", source, 48)
    offset, = struct.unpack_from("<Q", source, 80)
    block = source[offset:offset + 16]
    # 12x8, 6x4, 3x2, 1x1. The final two mips each need a whole block.
    levels = (6, 2, 1, 1)
    header = bytearray(source[:80])
    struct.pack_into("<II", header, 20, 12, 8)
    struct.pack_into("<I", header, 40, len(levels))
    struct.pack_into("<4I2Q", header, 48, 80 + 24 * len(levels), size, 0, 0, 0, 0)
    header.extend(bytes(24 * len(levels)))
    header.extend(source[dfd:dfd + size])
    header.extend(bytes(-len(header) % 16))
    for i in reversed(range(len(levels))):
        payload = block * levels[i]
        struct.pack_into("<3Q", header, 80 + 24 * i, len(header), len(payload), len(payload))
        header.extend(payload)
    return header


def variants(root, doc, blob):
    from gltf_core_test import glb

    texture, = doc["textures"]
    basis_index = texture["extensions"]["KHR_texture_basisu"]["source"]
    assert doc["images"][basis_index]["mimeType"] == "image/ktx2"
    assert doc["images"][texture["source"]]["mimeType"] == "image/png"
    required = dict(doc, extensionsRequired=["KHR_texture_basisu"], images=[doc["images"][basis_index]],
                    textures=[{"extensions": {"KHR_texture_basisu": {"source": 0}}}])
    (root / "mandatory.glb").write_bytes(glb(required, blob))
    # Replace the color payload with a non-color UASTC map. Both sets
    # of channels vary, so accidental premultiplication is observable.
    for name in ("orm0", "orm3", "mips"):
        if name == "mips":
            raw = mip_fixture((root / "orm0.ktx2").read_bytes())
        else:
            raw = (root / f"{name}.ktx2").read_bytes()
        dfd = struct.unpack_from("<I", raw, 48)[0]
        assert raw[dfd + 12:dfd + 15] == bytes([166, 0, 1])  # UASTC, unspecified primaries, linear
        assert struct.unpack_from("<I", raw, 44)[0] == (2 if name == "orm3" else 0)
        views = list(doc["bufferViews"])
        views[required["images"][0]["bufferView"]] = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(raw)}
        orm = dict(required, buffers=[{"byteLength": len(blob) + len(raw)}], bufferViews=views,
                   materials=[{"pbrMetallicRoughness": {"metallicRoughnessTexture": {"index": 0}}}])
        (root / f"{name}.glb").write_bytes(glb(orm, blob + raw))
    images = []
    for index, image in enumerate(doc["images"]):
        mime = image.get("mimeType") or ""
        suffix = ".ktx2" if "ktx" in mime else ".png"
        name = f"color{index}{suffix}"
        (root / name).write_bytes(image_payload(doc, blob, image))
        images.append({"uri": name, "mimeType": mime or "image/png", "index": index, "ktx": suffix == ".ktx2"})
    png = next(item for item in images if not item["ktx"])
    ktx = next(item for item in images if item["ktx"])
    (root / "scene.bin").write_bytes(blob)
    external = dict(doc, buffers=[{"uri": "scene.bin", "byteLength": len(blob)}])
    external["images"] = [
        {"uri": item["uri"], "mimeType": item["mimeType"]} for item in images
    ]
    write_gltf(root / "external.gltf", external)

    data = json.loads(json.dumps(external))
    for image, item in zip(data["images"], images):
        raw = (root / item["uri"]).read_bytes()
        image["uri"] = "data:%s;base64,%s" % (item["mimeType"], base64.b64encode(raw).decode("ascii"))
    write_gltf(root / "data.gltf", data)

    mandatory = dict(required, buffers=external["buffers"])
    mandatory["images"] = [{"uri": ktx["uri"], "mimeType": ktx["mimeType"]}]
    write_gltf(root / "mandatory.gltf", mandatory)
    (root / "broken.ktx2").write_bytes(b"not a KTX2 container")
    write_gltf(root / "broken.gltf", dict(mandatory, images=[{"uri": "broken.ktx2"}]))

    absent = dict(external, textures=[{"source": png["index"]}])
    absent.pop("extensionsUsed")
    write_gltf(root / "absent.gltf", absent)


def launch(binary, *args):
    subprocess.run(
        [binary, "--background", "--factory-startup", "--python-exit-code", "1",
         "--python", str(Path(__file__).resolve()), "--", *args],
        check=True, timeout=60,
    )


def export_scene(root):
    import blinder
    from blinder.export import export_asset
    from io_scene_gltf2.io.exp.ktx import KtxEncoder

    image = blinder.data.images.new("Mark", WIDTH, WIDTH, alpha=True)
    image.pixels = pattern()
    mesh = blinder.data.meshes.new("Tri")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
    mesh.uv_layers.new()
    obj = blinder.data.objects.new("Tri", mesh)
    blinder.context.scene.collection.objects.link(obj)
    material = blinder.data.materials.new("Mark")
    tree = material.node_tree
    bsdf = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = image
    tree.links.new(tex.outputs["Color"], bsdf.inputs["Base Color"])
    mesh.materials.append(material)
    export_asset(str(root / "mark.glb"), profile="gltf_ktx2", targets=[obj], qa_enabled=False,
                 options={"export_ktx_mipmaps": False})
    export_asset(str(root / "mark.usdz"), profile="usd_arkit", targets=[obj], qa_enabled=False)
    for level in (0, 3):
        status = KtxEncoder.encode_file({}, str(root / f"orm{level}.ktx2"), pattern(data=True),
                                        WIDTH, WIDTH, 4, is_data=True, compress=level)
        assert status == 0, status
    # The last mip must retain the final third of the image when 3 columns
    # collapse to 1, without bleeding the transparent red into black or white.
    color = blinder.data.images.new("Glass", 12, 8, alpha=True)
    color.pixels = [c for y in range(8) for x in range(12)
                    for c in ((1, 0, 0, 0) if x >= 8 else (int(y >= 4),) * 3 + (1,))]
    tex.image = color
    tree.links.new(tex.outputs["Alpha"], bsdf.inputs["Alpha"])
    export_asset(str(root / "glass.glb"), profile="gltf_ktx2", targets=[obj], qa_enabled=False)

    tree.nodes.remove(tex)
    tex = tree.nodes.new("ShaderNodeTexImage")
    tex.image = normal = blinder.data.images.new("Slope", 12, 8, alpha=True)
    normal.colorspace_settings.name = "Non-Color"
    normal.pixels = [c for y in range(8) for x in range(12) for c in (.9 if x < 8 else .1, .5, .8, 1)]
    mapping = tree.nodes.new("ShaderNodeNormalMap")
    tree.links.new(tex.outputs["Color"], mapping.inputs["Color"])
    tree.links.new(mapping.outputs["Normal"], bsdf.inputs["Normal"])
    export_asset(str(root / "slope.glb"), profile="gltf_ktx2", targets=[obj], qa_enabled=False,
                 options={"export_use_ktx_compression": True})
    check_rgb_chain(root)


def check_rgb_chain(root):
    import ctypes
    import numpy as np
    from io_scene_gltf2.io.exp.ktx import KtxEncoder
    from io_scene_gltf2.io.exp.mipmaps import mip_chain

    # Exercise unequal odd footprints (5 -> 2), one-dimensional tails and
    # RGB row lengths that are not multiples of four in libktx storage.
    base = np.zeros((4, 20, 3), dtype=np.uint8)
    base[:, -4:, 0] = 255
    base[:, :, 1] = 100
    packed = mip_chain(base, True, False)
    assert len(packed) == 3 * (80 + 20 + 5 + 2 + 1)
    assert packed[-9:].tolist() == [0, 100, 0, 102, 100, 0, 51, 100, 0]
    settings = {}
    KtxEncoder.load_library(settings)
    write = settings["ktx_encoder"].encodeMipChainToFile
    path = root / "rgb.ktx2"
    ptr = packed.ctypes.data_as(ctypes.POINTER(ctypes.c_ubyte))
    args = (str(path).encode(), ptr, 20, 4, 3, 80, 1, 1, 0)
    for wrong in (0, packed.nbytes - 1, packed.nbytes + 1):
        assert write(*args, wrong) != 0 and not path.exists()
    assert write(*args, packed.nbytes) == 0
    assert struct.unpack_from("<I", path.read_bytes(), 40)[0] == 5


def import_cases(manifest_path, report_path):
    import blinder

    def wipe():
        for obj in list(blinder.data.objects):
            blinder.data.objects.remove(obj, do_unlink=True)
        for collection in (blinder.data.meshes, blinder.data.materials, blinder.data.images):
            for item in list(collection):
                collection.remove(item)

    report = []
    for case in json.loads(Path(manifest_path).read_text()):
        wipe()
        objects = blinder.api.import_asset(case["path"], options=case["options"])
        mesh, = [obj.data for obj in objects if obj.type == "MESH"]
        image, = [node.image for node in mesh.materials[0].node_tree.nodes if node.type == "TEX_IMAGE"]
        expected = "Non-Color" if case["name"].startswith("orm") else "sRGB"
        assert not image.is_float and image.colorspace_settings.name == expected
        assert image.alpha_mode == "CHANNEL_PACKED"
        report.append({
            "name": case["name"],
            "size": list(image.size),
            "pixels": list(image.pixels),
        })
    try:
        blinder.api.import_asset(str(Path(manifest_path).with_name("broken.gltf")))
    except RuntimeError as exc:
        assert "KHR_texture_basisu" in str(exc), exc
    else:
        raise AssertionError("Mandatory corrupt Basis texture silently accepted")
    Path(report_path).write_text(json.dumps(report))


def check_case(row, kind):
    if row["size"] != [WIDTH, WIDTH]:
        raise AssertionError("%s size %s" % (row["name"], row["size"]))
    pixels = row["pixels"]
    if len(pixels) != WIDTH * WIDTH * 4:
        raise AssertionError("%s pixel count %d" % (row["name"], len(pixels)))
    data = kind == "uastc"
    straight = mae(pixels, pattern(data=data))
    flipped = mae(pixels, pattern(flip=True, data=data))
    assert straight < (0.002 if kind == "png" else 0.12) and flipped > 0.25, (row["name"], straight, flipped)
    if data:
        assert min(pixels[3::4]) < 0.2 and max(pixels[3::4]) > 0.8
    else:
        assert min(pixels[3::4]) > 0.95
    print("%s %s %.4f vs flip %.4f" % (row["name"], kind, straight, flipped))
    return pixels


def compare_consumer(glb, pixels, estimates):
    # Compare encoded bytes, before the shader's sRGB transfer.
    out = glb.with_suffix(".rgba")
    consumer = Path(__file__).resolve().parent / "consumers" / "gltf_basisu.cjs"
    sizes = glb.with_suffix(".sizes.json")
    chain = glb.with_suffix(".mips.rgba")
    subprocess.run(["node", str(consumer), str(glb), str(out), str(sizes), str(chain)], check=True, timeout=60)
    measured = json.loads(sizes.read_text())
    assert set(measured) == set(estimates)
    for target, levels in measured.items():
        assert (levels[0], sum(levels), len(levels)) == estimates[target], (glb, target, levels, estimates)
    print(glb.name, "transcoded bytes per level", measured)
    if glb.stem in ("glass", "slope"):
        packed = chain.read_bytes()
        assert measured["rgba8"] == [384, 96, 24, 4]
        # Linear 50% gray encodes to 188 sRGB. The mean tangent vector is
        # (0.8/3, 0, 0.6), which must be unit length after filtering.
        expected = (188, 188, 188, 170) if glb.stem == "glass" else (179, 128, 244, 255)
        print(glb.name, "1x1", list(packed[-4:]))
        assert max(abs(a - b) for a, b in zip(packed[-4:], expected)) <= 12
        if glb.stem == "glass":
            for start, width, height in ((0, 12, 8), (384, 6, 4), (480, 3, 2)):
                assert packed[start] < 24 and packed[start + 4 * width * (height - 1)] > 231
    if pixels is None:
        return
    raw = out.read_bytes()
    if len(raw) != len(pixels):
        raise AssertionError("consumer wrote %d bytes" % len(raw))
    gap = max(abs(raw[i] - round(pixels[i] * 255)) for i in range(len(raw)))
    if gap > 1:
        raise AssertionError("consumer rgba differs by %d" % gap)
    print("consumer rgba matches imported basis, max channel", gap)


def check_residency(binary, root):
    from agent_e2e_test import McpClient

    client = McpClient(binary, "--no-python")
    estimates = {}
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        for name in ("mark.glb", "orm0.glb", "orm3.glb", "mips.glb", "external.gltf", "data.gltf",
                     "glass.glb", "slope.glb"):
            estimates[name] = {}
            for target in ("bc7_rgba", "etc2_rgba", "astc_4x4_rgba", "rgba8"):
                report, _ = client.tool("blinder_analyze_realtime", {
                    "filepath": str(root / name), "basis_target": target, "generate_mips": False,
                })
                assert report["ok"], report["errors"]
                textures = report["textures"]
                image, = [row for row in textures["images"] if "selected" in row["roles"]]
                assert image["pixel_format_source"] == "basis_target" and not image["pixel_format_explicit"]
                assert image["ktx2"]["basis_target"] == target and not image["mips_generated"]
                color = name in ("mark.glb", "external.gltf", "data.gltf", "glass.glb")
                if name == "slope.glb":
                    assert image["ktx2"]["supercompression"] == "Zstandard"
                assert image["ktx2"]["basis_codec"] == ("ETC1S" if color else "UASTC")
                assert ("SRGB" in image["pixel_format"]) == color
                assert textures["resident_bytes"] == image["resident_mip_bytes"]
                estimates[name][target] = (image["resident_base_bytes"], image["resident_mip_bytes"], image["mip_levels"])
        assert estimates["external.gltf"] == estimates["data.gltf"] == estimates["mark.glb"]
        assert estimates["glass.glb"] == estimates["slope.glb"] == estimates["mips.glb"]
        # A target does not turn an ordinary PNG into a block texture.
        png, _ = client.tool("blinder_analyze_realtime", {
            "filepath": str(root / "absent.gltf"), "basis_target": "bc7_rgba",
        })
        assert png["ok"] and png["textures"]["resident_bytes"] == 340, png
        invalid = client.call("tools/call", {"name": "blinder_analyze_realtime", "arguments": {
            "filepath": str(root / "mark.glb"), "basis_target": "automatic",
        }})
        assert invalid["result"]["isError"] and "basis_target" in invalid["result"]["content"][0]["text"]
        for target, costs in estimates["mips.glb"].items():
            assert costs == ((384, 508, 4) if target == "rgba8" else (96, 160, 4)), costs
        check_bad_layouts(client, root)
        check_streaming(client, root)
        check_delivery(client, root)
    finally:
        client.close()
    return estimates


def check_delivery(client, root):
    client.tool("blinder_import_asset", {"filepath": str(root / "mark.glb")})
    package = root / "delivery"
    request = {"profile": "gltf_ktx2", "budgets": {"max_resident_bytes": 112}}
    plan, _ = client.tool("blinder_plan_delivery", request)
    assert any("basis_target" in warning for warning in plan["warnings"])
    request["output_dir"] = str(package)
    for override, reason in (({}, "missing_metric"), ({"basis_target": "rgba8"}, "340"),
                             ({"basis_target": "bc7_rgba", "budgets": {"max_resident_bytes": 64}}, "112")):
        reply = client.call("tools/call", {
            "name": "blinder_publish_asset", "arguments": {**request, **override},
        })["result"]
        assert reply["isError"] and reason in reply["content"][0]["text"], reply
        assert not package.exists()
    published, _ = client.tool("blinder_publish_asset", dict(request, basis_target="bc7_rgba"))
    assert published["realtime"]["textures"]["resident_bytes"] == 112
    moved = package.rename(root / "moved delivery")
    assert json.loads((moved / "delivery.json").read_text())["basis_target"] == "bc7_rgba"
    for limit in (112, 111):
        checked, _ = client.tool("blinder_verify_delivery", {
            "output_dir": str(moved), "expected_manifest_sha256": published["manifest_sha256"],
            "budgets": {"max_resident_bytes": limit},
        })
        assert checked["budgets"]["basis_target"] == "bc7_rgba"
        assert checked["ok"] == checked["budgets"]["ok"] == (limit == 112), checked


def check_streaming(client, root):
    from gltf_core_test import glb

    world = str(root / "world")
    client.tool("blinder_compile_world", {
        "output_dir": world, "cell_size": 10,
        "prototypes": {"mark": {"glb": str(root / "mark.glb"), "usdz": str(root / "mark.usdz")}},
        "instances": [{"id": str(x), "prototype": "mark", "position": [x, 0, 0]} for x in (0, 20)],
    })
    # Give the four-level fixture two moving owners with a shared actor cache.
    doc, blob = parse_glb(root / "mips.glb")
    doc["scenes"][0]["extras"] = {"blinder_runtime": {
        "id": "mark", "version": 1, "components": {"game:locomotion": {"Turn": {"translation_m_yup": [0, 0, -1]}}},
    }}
    track, view = len(doc["accessors"]), len(doc["bufferViews"])
    doc["bufferViews"].extend([{"buffer": 0, "byteOffset": len(blob), "byteLength": 12},
                               {"buffer": 0, "byteOffset": len(blob) + 12, "byteLength": 48}])
    doc["accessors"].extend([
        {"bufferView": view, "type": "SCALAR", "componentType": 5126, "count": 3, "min": [0], "max": [1]},
        {"bufferView": view + 1, "type": "VEC4", "componentType": 5126, "count": 3},
    ])
    doc["animations"] = [{"name": "Turn", "samplers": [{"input": track, "output": track + 1}],
                          "channels": [{"sampler": 0, "target": {"node": 0, "path": "rotation"}}]}]
    blob += struct.pack("<15f", 0, .5, 1, 0, 0, 0, 1, 0, 1, 0, 0, 0, 0, 0, -1)
    doc["buffers"][0]["byteLength"] = len(blob)
    actor = root / "actor.glb"
    actor.write_bytes(glb(doc, blob))
    actors = str(root / "actors")
    args = {"prototypes": [{"glb": str(actor), "id": "sign", "clip": "Turn", "size": [1, 1, 1]}],
            "instances": [{"id": str(x), "prototype": "sign", "position": [x, 0, 0]} for x in (0, 4)],
            "horizon_s": 1, "output_dir": actors, "budgets": {"max_resident_bytes": 160}}
    denied, _ = client.tool("blinder_compile_actors", dict(args, basis_target="rgba8"))
    assert not denied["published"] and denied["estimates"]["resident_bytes"] == 508
    layer, _ = client.tool("blinder_compile_actors", dict(args, basis_target="bc7_rgba"))
    assert layer["published"] and layer["estimates"]["resident_bytes"] == 160
    path = {"world_dir": world, "load_aabbs": [[[x-2, -2, -2], [x+2, 2, 2]] for x in (0, 20, 40)],
            "actors": {"directory": actors, "manifest_sha256": layer["manifest_sha256"]},
            "budgets": {"max_staging_bytes": 224}}
    unknown, _ = client.tool("blinder_analyze_world_path", path)
    assert not unknown["ok"] and unknown["peak"]["staging_bytes"] is None
    shared, _ = client.tool("blinder_analyze_world_path", dict(path, basis_target="bc7_rgba"))
    assert shared["ok"] and [s["resident_bytes"] for s in shared["steps"]] == [224, 224, 160]
    separate, _ = client.tool("blinder_analyze_world_path", dict(path, basis_target="bc7_rgba", cache_scope="cell"))
    assert not separate["ok"] and separate["peak"]["staging_bytes"] == 288
    assert separate["peak"]["resident_bytes"] == 224


def check_bad_layouts(client, root):
    doc = json.loads((root / "mandatory.gltf").read_text())
    doc["images"][0]["uri"] = "damaged.ktx2"
    path = root / "damaged.gltf"
    write_gltf(path, doc)
    valid = mip_fixture((root / "orm0.ktx2").read_bytes())
    dfd = struct.unpack_from("<I", valid, 48)[0]
    # Invalid type/dimensions, excessive levels, bad descriptor, unknown codec,
    # unsupported transfer, overlapping blocks, wrong uncompressed size.
    for offset, fmt, value in ((16, "I", 2), (20, "I", 10), (40, "I", 5), (48, "I", 0xffffffff),
                               (dfd + 12, "B", 0), (dfd + 14, "B", 0),
                               (80, "Q", len(valid) - 112), (96, "Q", 4), (88, "Q", 0)):
        bad = bytearray(valid)
        struct.pack_into("<" + fmt, bad, offset, value)
        (root / "damaged.ktx2").write_bytes(bad)
        report, _ = client.tool("blinder_analyze_realtime", {
            "filepath": str(path), "basis_target": "bc7_rgba", "budgets": {"max_resident_bytes": 10000},
        })
        assert not report["ok"] and report["textures"]["resident_bytes"] is None, offset
        assert any(e["code"] == "basis_layout" for e in report["errors"]), offset
        assert any(e["code"] == "missing_metric" for e in report["budget_errors"]), offset


def main():
    if "--export" in sys.argv:
        export_scene(Path(sys.argv[sys.argv.index("--export") + 1]))
        return
    if "--import" in sys.argv:
        slot = sys.argv.index("--import")
        import_cases(Path(sys.argv[slot + 1]), Path(sys.argv[slot + 2]))
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        launch(args.binary, "--export", str(root))
        doc, blob = parse_glb(root / "mark.glb")
        assert doc["samplers"][0]["minFilter"] == 9729
        for name in ("glass.glb", "slope.glb"):
            exported, _ = parse_glb(root / name)
            assert exported["samplers"][0]["minFilter"] == 9987
        variants(root, doc, blob)
        cases = [
            ("glb-default", root / "mark.glb", None, "png"),
            ("glb-off", root / "mark.glb", {"import_ktx_texture": False}, "png"),
            ("glb-basis", root / "mark.glb", {"import_ktx_texture": True}, "ktx"),
            ("uri-default", root / "external.gltf", None, "png"),
            ("uri-basis", root / "external.gltf", {"import_ktx_texture": True}, "ktx"),
            ("data-default", root / "data.gltf", None, "png"),
            ("data-basis", root / "data.gltf", {"import_ktx_texture": True}, "ktx"),
            ("mandatory", root / "mandatory.gltf", None, "ktx"),
            ("mandatory-glb", root / "mandatory.glb", None, "ktx"),
            ("missing-webp", root / "mandatory.glb", {"import_webp_texture": True}, "ktx"),
            ("absent", root / "absent.gltf", {"import_ktx_texture": True}, "png"),
            ("orm", root / "orm0.glb", None, "uastc"),
            ("orm-zstd", root / "orm3.glb", None, "uastc"),
        ]
        manifest = [{
            "name": name,
            "path": str(path),
            "options": options,
        } for name, path, options, _kind in cases]
        spec, report_path = root / "cases.json", root / "report.json"
        spec.write_text(json.dumps(manifest))
        launch(args.binary, "--import", str(spec), str(report_path))
        rows = {row["name"]: row for row in json.loads(report_path.read_text())}
        routes = {}
        for name, _path, _options, kind in cases:
            pixels = check_case(rows[name], kind)
            assert pixels == routes.setdefault(kind, pixels), name
        assert routes["ktx"] != routes["png"]
        estimates = check_residency(args.binary, root)
        if args.consumers:
            for name, pixels in (("mark.glb", routes["ktx"]), ("orm0.glb", routes["uastc"]),
                                 ("orm3.glb", routes["uastc"]), ("mips.glb", None),
                                 ("glass.glb", None), ("slope.glb", None)):
                compare_consumer(root / name, pixels, estimates[name])
    print("gltf basisu ok")


if __name__ == "__main__":
    main()
