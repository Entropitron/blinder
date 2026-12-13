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
    for level in (0, 3):
        raw = (root / f"orm{level}.ktx2").read_bytes()
        dfd = struct.unpack_from("<I", raw, 48)[0]
        assert raw[dfd + 12:dfd + 15] == bytes([166, 0, 1])  # UASTC, unspecified primaries, linear
        assert struct.unpack_from("<I", raw, 44)[0] == (2 if level else 0)
        views = list(doc["bufferViews"])
        views[required["images"][0]["bufferView"]] = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(raw)}
        orm = dict(required, buffers=[{"byteLength": len(blob) + len(raw)}], bufferViews=views,
                   materials=[{"pbrMetallicRoughness": {"metallicRoughnessTexture": {"index": 0}}}])
        (root / f"orm{level}.glb").write_bytes(glb(orm, blob + raw))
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
    export_asset(str(root / "mark.glb"), profile="gltf_ktx2", targets=[obj], qa_enabled=False)
    for level in (0, 3):
        status = KtxEncoder.encode_file({}, str(root / f"orm{level}.ktx2"), pattern(data=True),
                                        WIDTH, WIDTH, 4, is_data=True, compress=level)
        assert status == 0, status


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


def compare_consumer(glb, pixels):
    # Compare encoded bytes, before the shader's sRGB transfer.
    out = glb.with_suffix(".rgba")
    consumer = Path(__file__).resolve().parent / "consumers" / "gltf_basisu.cjs"
    subprocess.run(["node", str(consumer), str(glb), str(out)], check=True, timeout=60)
    raw = out.read_bytes()
    if len(raw) != len(pixels):
        raise AssertionError("consumer wrote %d bytes" % len(raw))
    gap = max(abs(raw[i] - round(pixels[i] * 255)) for i in range(len(raw)))
    if gap > 1:
        raise AssertionError("consumer rgba differs by %d" % gap)
    print("consumer rgba matches imported basis, max channel", gap)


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
        if args.consumers:
            compare_consumer(root / "mark.glb", routes["ktx"])
            for level in (0, 3):
                compare_consumer(root / f"orm{level}.glb", routes["uastc"])
    print("gltf basisu ok")


if __name__ == "__main__":
    main()
