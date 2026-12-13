#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Move native value clips away from their source and seek sparse and skinned animation."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import zipfile

from agent_e2e_test import McpClient
from courier_test import GENERATOR, HERE, publish_usd


# No two channels share a clock. Defaults deliberately differ from the first samples.
POINTS = """#usda 1.0
(
    defaultPrim = "Shot"
    metersPerUnit = 0.01
    upAxis = "Z"
    startTimeCode = -3
    endTimeCode = 12
    timeCodesPerSecond = 23.976
    framesPerSecond = 30
)
def Xform "Shot" {
    double3 xformOp:translate = (1, 2, 3)
    double3 xformOp:translate.timeSamples = {-2: (0,0,0), 10: (12,6,3)}
    uniform token[] xformOpOrder = ["xformOp:translate"]
    custom rel game:target = </Shot/Spray>
    def Points "Spray" {
        int64[] ids = [71, 93]
        point3f[] points = [(8,0,0),(9,0,0)]
        point3f[] points.timeSamples = {
            -1.5: [(0,0,0),(1,0,0)], 0: [(0,3,0),(1,3,0)],
            3.25: [(0,3,2),(1,3,2)], 8: [(0,0,1),(1,0,1)]
        }
        float[] widths.timeSamples = {-1: [0.1,0.2], 6: [0.8,0.9]}
        float3[] extent.timeSamples = {
            -2: [(-1,-1,-1),(2,5,4)], 9: [(-2,-2,-2),(3,6,5)]
        }
        custom token game:state.timeSamples = {0: "air", 1.5: "land", 7: "rest"}
        custom int game:seed.timeSamples = {1: 42}
    }
}
"""


def compile_take(client, root, source, name, stride, count):
    original = source.read_bytes()
    output = root / name
    request = {"filepath": str(source), "output_dir": str(output), "samples_per_clip": stride}
    report, _ = client.tool("blinder_build_usd_clips", request)
    assert not report["flattened"] and report["clip_count"] == count, report
    assert report["runtime_sidecar"] == Path(str(source) + ".runtime.json").is_file()
    assert len(list(output.glob("clip-*.usdc"))) == count
    assert Path(report["filepath"]) == output / "stage.usda"
    receipt = (output / "stage.usda").read_bytes()
    reject(client, request, "exists")
    assert receipt == (output / "stage.usda").read_bytes() and original == source.read_bytes()
    source.rename(root / "originals" / source.name)
    moved = output.rename(root / "moved" / name)
    path = moved / "stage.usda"
    checked, _ = client.tool("blinder_validate_stage", {"filepath": str(path)})
    assert checked["ok"], checked["issues"][:5]
    return path


def reject(client, request, expected):
    result = client.call("tools/call", {"name": "blinder_build_usd_clips", "arguments": request})["result"]
    assert result["isError"] and expected in result["content"][0]["text"], result


def check_seek(client, path):
    name = "blinder_sample_usd_attributes"
    request = {"filepath": str(path), "paths": ["/Shot/Spray." + attr for attr in ("points", "game:seed", "ids")],
               "time_codes": [1.625], "max_array_items": 1}
    result, _ = client.tool(name, request)
    assert [attr["path"] for attr in result["attributes"]] == request["paths"]
    point, seed, ids = [attr["samples"][0] for attr in result["attributes"]]
    assert point["value"] == {"items": [[0, 3, 1]], "length": 2, "truncated": True}
    assert seed["value"] == 42 and ids["value"]["items"] == [71]
    assert [s["source"] for s in (point, seed, ids)] == ["valueClips", "timeSamples", "default"]
    assert {Path(p).name for p in result["clip_layers"]} == {"manifest.usda", "clip-0001.usdc"}
    empty, _ = client.tool(name, {**request, "max_array_items": 0})
    assert empty["attributes"][0]["samples"][0]["value"] == {"items": [], "length": 2, "truncated": True}
    times = [7.5, 0, -3, 1.5, 7.5]
    rewind, _ = client.tool(name, {**request, "paths": ["/Shot/Spray.game:state"], "time_codes": times})
    samples = rewind["attributes"][0]["samples"]
    assert [s["time"] for s in samples] == times
    assert [s["value"] for s in samples] == ["rest", "air", "air", "land", "rest"]
    for paths in (["/Shot"], ["/Shot/Spray.unknown"], ["Spray.points"], ["/Shot.game:target"]):
        assert client.call("tools/call", {"name": name, "arguments": {**request, "paths": paths}})["result"]["isError"]
    for columns, size in ((17, 1), (2, 256)):
        large = {**request, "paths": ["/Shot/Spray.points"] * columns, "time_codes": list(range(128)),
                 "max_array_items": size}
        assert client.call("tools/call", {"name": name, "arguments": large})["result"]["isError"]
    # A successful seek is not evidence that all other segments are available.
    segment = path.parent / "clip-0003.usdc"
    hidden = segment.rename(segment.with_suffix(".missing"))
    broken, _ = client.tool("blinder_validate_stage", {"filepath": str(path)})
    assert not broken["ok"] and any(segment.name in issue["message"] for issue in broken["issues"])
    hidden.rename(segment)


def check_errors(client, root):
    path, output = root / "bad.usda", root / "invalid"
    for text, error in (
        (POINTS.replace('defaultPrim = "Shot"', ''), "defaultPrim"),
        (POINTS.replace('def Xform "Shot" {', 'def Xform "Shot" (references = @gone.usda@) {'), "composition"),
        (POINTS.replace('def Points', 'custom asset game:texture = @albedo.png@\n    def Points'), "self-contained"),
        (POINTS.split("    double3")[0] + "}\n", "multiple time samples"),
        # Failure after earlier segments have been written must leave no partial package.
        (POINTS.replace('7: "rest"', "7: None"), "blocked time sample"),
    ):
        path.write_text(text)
        reject(client, {"filepath": str(path), "output_dir": str(output), "samples_per_clip": 2}, error)
        assert not output.exists() and not list(root.glob(".clips-*"))


def coat_poses(client, path, prefix, expected=None):
    result, _ = client.tool("blinder_sample_usd_vertices", {
        "filepath": str(path), "prim_path": prefix + "/SableCoat/CoatTail/CoatTail_Mesh",
        "time_codes": [1 + i / 2 for i in range(97)], "vertices": list(range(38)),
    })
    poses = result["positions"]
    assert len(poses) == 97 and abs(poses[0][0][2] - poses[36][0][2]) > .05
    if expected is not None:
        peak = max(math.dist(a, b) for frame, reference in zip(poses, expected, strict=True)
                   for a, b in zip(frame, reference, strict=True))
        assert peak < 1e-6, (path, peak)
    return poses


def check_payload(client, archive, expected):
    scene = archive.parent / "shot.usda"
    scene.write_text("""#usda 1.0
(
    defaultPrim = "Shot"
    metersPerUnit = 1
    upAxis = "Y"
)
def Xform "Shot" {
    def "Courier" (prepend payload = @./asset.usdz@) {}
}
""")
    output = archive.parent.parent / "nested"
    result, _ = client.tool("blinder_package_usdz", {"filepath": str(scene), "output_dir": str(output)})
    assert result["members"] == 2 and not result["runtime_sidecar"]
    nested = output.rename(output.with_name("moved shot")) / "asset.usdz"
    with zipfile.ZipFile(nested) as z:
        assert z.read("asset.usdz") == archive.read_bytes()
    hidden = archive.rename(archive.with_suffix(".bak"))
    playback, _ = client.tool("blinder_sample_usd_attributes", {
        "filepath": str(nested), "paths": ["/Shot/Courier/Pelvis.xformOp:translate"], "time_codes": [1, 7, 13],
    })
    frames = playback["attributes"][0]["samples"]
    assert all(f["source"] == "valueClips" for f in frames)
    assert frames[0]["value"] != frames[1]["value"]
    coat_poses(client, nested, "/Shot/Courier", expected)
    hidden.rename(archive)


def check_edit(client, root, source, archive, original):
    coat = "/root/SableCoat/SableCoat/SableCoatAction"
    eyes = "/root/Pelvis/Spine/Chest/Neck/Head/Eyes/Skel/Anim"
    lift = {"animation_path": coat, "time": 7, "joint": "Waist", "translation": [0, 0, .794]}
    blink = {"animation_path": eyes, "time": 7, "blend_shape": "Blink", "weight": 1}
    layer = source.parent / "revision.usdc"
    roots = ["/root/SableCoat", eyes.split("/Skel/")[0]]
    request = {"filepath": str(source), "output_layer": str(layer), "edits": [lift, blink],
               "bounds": {"root_paths": roots}}
    tool = "blinder_edit_usd_motion"

    def refuse(**changes):
        response = client.call("tools/call", {"name": tool, "arguments": {**request, **changes}})["result"]
        assert response["isError"], response
        return response["content"][0]["text"]

    before = {p: p.read_bytes() for p in source.parent.iterdir()}
    for invalid in (lift, dict(lift, joint="Hem"), dict(lift, time=50), dict(lift, scale=[1, 65536, 1]),
                    dict(lift, rotation_xyzw=[0, 0, 0, 0]), dict(blink, weight=.9, joint="Waist"),
                    dict(blink, animation_path="/root"), dict(blink, blend_shape="Missing")):
        refuse(edits=[lift, invalid])
    segment = source.parent / "clip-0005.usdc"
    hidden = segment.rename(segment.with_suffix(".missing"))
    assert "Unresolved" in refuse()
    hidden.rename(segment)
    for invalid in ({"root_paths": roots + ["/root"]}, {"root_paths": roots * 2},
                    {"root_paths": roots, "max_step": .001}, {"root_paths": roots, "padding": -1}):
        refuse(bounds=invalid)
    assert set(source.parent.iterdir()) == set(before)
    report, _ = client.tool(tool, request)
    assert [b["root_path"] for b in report["bounds"]] == roots
    assert all(b["time_samples"] == 97 and b["meshes"] == 1 for b in report["bounds"])
    assert report["time_codes_per_second"] == 24 and not report["flattened"]
    assert report["sha256"] == hashlib.sha256(layer.read_bytes()).hexdigest()
    assert {p["path"] for p in report["properties"]} == {coat + ".translations", eyes + ".blendShapeWeights"}
    assert all(p["source_samples"] == p["written_samples"] for p in report["properties"])
    assert "exists" in refuse() and hashlib.sha256(layer.read_bytes()).hexdigest() == report["sha256"]
    assert all(p.read_bytes() == b for p, b in before.items())

    expected = []
    for i, points in enumerate(original):
        # Waist local +Z is Y-up world vertical in this particular rig.
        rise = max(0, 1 - abs(i / 2 - 6)) * .02
        expected.append([[x, y + rise, z] for x, y, z in points])
    coat_poses(client, layer, "/root", expected)
    sample, _ = client.tool("blinder_sample_usd_attributes", {
        "filepath": str(layer), "paths": [coat + ".translations", coat + ".rotations", eyes + ".blendShapeWeights"],
        "time_codes": [6.5, 7, 7.5, 31],
    })
    trans, rot, weights = [a["samples"] for a in sample["attributes"]]
    assert all(s["source"] == "timeSamples" for s in trans + weights)
    assert all(s["source"] == "valueClips" for s in rot)
    assert [s["value"][0] for s in weights] == [.5, 1, .5, .5]
    assert weights[-1]["value"][1] == 1

    # Author onto a USDZ too. Two different knot grids must not pin each
    # other's curves. The source scale was default-only; preserve both ends.
    changed = archive.parent / "pose.usda"
    first = {"animation_path": coat, "joint": "Waist", "time": 13, "scale": [2, 1, 1],
             "rotation_xyzw": [0, 0, 0, 1]}
    second = {"animation_path": coat, "joint": "Waist/Hem", "time": 6.5,
              "scale": [1, 1.5, 1], "rotation_xyzw": [0, 1, 0, 0]}
    client.tool(tool, {"filepath": str(archive), "output_layer": str(changed), "edits": [second, first]})
    attrs = client.tool("blinder_sample_usd_attributes", {
        "filepath": str(changed), "paths": [coat + ".scales", coat + ".rotations"], "time_codes": [1, 6.5, 13, 49],
    })[0]["attributes"]
    scale, rotation = [[s["value"] for s in a["samples"]] for a in attrs]
    assert scale[0] == scale[-1] == [[1, 1, 1]] * 4
    assert abs(scale[1][0][0] - (1 + 5.5 / 12)) < .001 and scale[1][1] == [1, 1.5, 1]
    assert scale[2][0] == [2, 1, 1] and abs(scale[2][1][1] - (1 + .5 * 36 / 42.5)) < .001
    assert rotation[1][1] == [0, 0, 1, 0] and rotation[2][0] == [1, 0, 0, 0]  # USD real-first
    probes = {"filepath": str(changed), "animation_path": coat,
              "joints": ["Waist/Hem", "Waist"], "time_codes": [13, 6.5, 13]}
    sampled = client.tool("blinder_sample_usd_motion", probes)[0]
    assert sampled["joints"] == probes["joints"] and sampled["blend_shapes"] == []
    end, middle, again = sampled["samples"]
    assert end == again and middle["rotation_xyzw"][0] == [0, 1, 0, 0]
    assert end["rotation_xyzw"][1] == [0, 0, 0, 1]
    assert middle["scale"] == scale[1][:2][::-1] and end["scale"] == scale[2][:2][::-1]
    face = client.tool("blinder_sample_usd_motion", {
        "filepath": str(layer), "animation_path": eyes, "time_codes": [7, 31],
    })[0]
    assert face["joints"] == [] and face["blend_shapes"] == ["Blink", "Glance"]
    assert [s["weight"] for s in face["samples"]] == [[1, 0], [.5, 1]]
    for names in (["Hem"], ["Waist", "Waist"]):
        assert client.call("tools/call", {"name": "blinder_sample_usd_motion",
                                          "arguments": dict(probes, joints=names)})["result"]["isError"]

    output = root / "revision"
    package, _ = client.tool("blinder_package_usdz", {"filepath": str(layer), "output_dir": str(output)})
    assert not package["flattened"] and package["members"] == 11
    edited = output.rename(root / "moved edit") / "asset.usdz"
    hidden = source.parent.rename(root / "offline")
    coat_poses(client, edited, "/root", expected)
    hidden.rename(source.parent)
    return edited


def check_binding(client, root):
    folder = root / "bind"
    folder.mkdir()
    source = folder / "prop.usda"
    source.write_text("""#usda 1.0
(
    defaultPrim = "Asset"
    metersPerUnit = 1
    upAxis = "Y"
)
def Xform "Asset" {
    double3 xformOp:translate = (10,20,0)
    uniform token[] xformOpOrder = ["xformOp:translate"]
    float3[] extent.timeSamples = {0: [(0,0,0),(1,1,1)], 2: [(0,0,0),(1,1,1)]}
    def Mesh "Strip" {
        double3 xformOp:translate = (2,0,0)
        uniform token[] xformOpOrder = ["xformOp:translate"]
        uniform token subdivisionScheme = "none"
        point3f[] points = [(0,0,0),(1,0,0),(2,0,0),(2,1,0)]
        int[] faceVertexCounts = [3,3]
        int[] faceVertexIndices = [0,1,3,1,2,3]
    }
    def Mesh "Badge" {
        double3 xformOp:translate = (4,0,0)
        uniform token[] xformOpOrder = ["xformOp:translate"]
        uniform token subdivisionScheme = "none"
        point3f[] points = [(0,0,0),(1,0,0),(0,1,0)]
        int[] faceVertexCounts = [3]
        int[] faceVertexIndices = [0,1,2]
    }
}
""")
    original = source.read_bytes()
    layer = folder / "rig.usdc"
    path = "/Asset/Rig"
    base, tip = "Base", "Base/Tip"
    joints = [{"joint": base, "translation": [1, 0, 0]}, {"joint": tip, "translation": [2, 0, 0]}]
    rows = [[{"joint": j, "weight": w} for j, w in ((base, 1 - f), (tip, f)) if w] for f in (0, .25, 1, .75)]
    flex = {"name": "Flex", "point_indices": [2], "offsets": [[2, 0, 0]]}
    strip = {"mesh_path": "/Asset/Strip", "weights": rows, "blend_shapes": [flex]}
    badge = {"mesh_path": "/Asset/Badge", "rigid_joint": tip,
             "blend_shapes": [{"name": "Flex", "offsets": [[2, 0, 0]] * 3}]}
    request = {"filepath": str(source), "output_layer": str(layer), "skeleton_path": path,
               "bindings": [strip, badge], "joints": joints}
    tool = "blinder_bind_usd_skin"
    for bad in ({"joints": joints[::-1]}, {"joints": [joints[0]] * 2},
                {"bindings": [strip, strip]}, {"bindings": [strip, dict(badge, rigid_joint="Tip")]},
                {"bindings": [dict(strip, blend_shapes=[flex, flex])]},
                {"bindings": [dict(strip, blend_shapes=[dict(flex, point_indices=[4])])]},
                {"bindings": [dict(strip, blend_shapes=[dict(flex, point_indices=[2, 3])])]},
                {"bindings": [dict(strip, blend_shapes=[dict(flex, name="A/B")])]},
                {"bindings": [dict(strip, weights=rows[:-1])]},
                {"bindings": [dict(strip, weights=rows[:3] + [rows[1][:1]])]},
                {"bindings": [dict(strip, weights=rows[:3] + [[{"joint": tip, "weight": .5}] * 2])]}):
        result = client.call("tools/call", {"name": tool, "arguments": dict(request, **bad)})["result"]
        assert result["isError"] and not layer.exists(), result
    for i, (definition, fault) in enumerate((
            ("xformOp:translate = (4,0,0)", "xformOp:translate.timeSamples = {1: (5,0,0)}"),
            ('["xformOp:translate"]', '["!resetXformStack!", "xformOp:translate"]'),
    )):
        broken = folder / f"fault{i}.usda"
        broken.write_text(source.read_text().replace(definition, fault))
        result = client.call("tools/call", {"name": tool, "arguments": dict(request, filepath=str(broken))})["result"]
        assert result["isError"] and not layer.exists(), result
    result = client.tool(tool, request)[0]
    assert result["joints"] == [base, tip] and source.read_bytes() == original
    assert [b["influences_per_point"] for b in result["bindings"]] == [2, 1]
    assert [b["blend_shapes"] for b in result["bindings"]] == [["Flex"], ["Flex"]]
    action = path + "/Curl"
    take = folder / "curl.usda"
    client.tool("blinder_edit_usd_motion", {
        "filepath": str(layer), "output_layer": str(take), "time_range": [0, 2],
        "new_takes": [{"skeleton_path": path, "animation_path": action}],
        "edits": [{"animation_path": action, "time": 2, "joint": base, "translation": [1, 2, 0]},
                  {"animation_path": action, "time": 2, "joint": tip,
                   "rotation_xyzw": [0, 0, math.sqrt(.5), math.sqrt(.5)]}],
    })
    output = root / "bound"
    client.tool("blinder_package_usdz", {"filepath": str(take), "output_dir": str(output)})
    archive = output.rename(root / "moved rig") / "asset.usdz"
    folder.rename(root / "unavailable")
    for mesh, vertices, expected in ((strip, [0, 2, 3], [[12, 22, 0], [13, 23, 0], [12.5, 23, 0]]),
                                     (badge, [0], [[13, 23, 0]])):
        result = client.tool("blinder_sample_usd_vertices", {
            "filepath": str(archive), "prim_path": mesh["mesh_path"], "vertices": vertices, "time_codes": [2],
        })[0]
        assert all(math.dist(a, b) < 1e-5 for a, b in zip(result["positions"][0], expected, strict=True)), result
    # One expression drives sparse and dense targets on different meshes.
    # The local +X offset must turn into +Y through the tip rotation.
    flexed = archive.parent / "flex.usdc"
    update = {
        "filepath": str(archive), "output_layer": str(flexed),
        "edits": [{"animation_path": action, "time": 2, "blend_shape": "Flex", "weight": .5}],
        "bounds": {"root_paths": ["/Asset"], "padding": .125},
    }
    check_rig_siblings(client, update, root)
    report = client.tool("blinder_edit_usd_motion", update)[0]
    box, = report["bounds"]
    assert box["meshes"] == 2 and box["time_samples"] == 5
    # The badge reaches farthest right at the first sampled subframe.
    assert math.dist(box["extent"][1], [3.125 + 2.25 * math.cos(math.pi / 8), 5.125, .125]) < 1e-5, box
    delivery = root / "bounded"
    client.tool("blinder_package_usdz", {"filepath": str(flexed), "output_dir": str(delivery)})
    flexed = delivery.rename(root / "moved flex") / "asset.usdz"
    hidden = archive.rename(archive.with_suffix(".offline"))
    for mesh, vertices, expected in ((strip, [2, 3], [[13, 24, 0], [12.5, 23, 0]]), (badge, [0], [[13, 24, 0]])):
        result = client.tool("blinder_sample_usd_vertices", {
            "filepath": str(flexed), "prim_path": mesh["mesh_path"], "vertices": vertices, "time_codes": [2],
        })[0]
        assert all(math.dist(a, b) < 1e-5 for a, b in zip(result["positions"][0], expected, strict=True)), result
    hidden.rename(archive)
    return archive, flexed


def check_rig_siblings(client, update, root):
    # An unbound mesh can move outside the skinned meshes for only a
    # fraction of a frame. Do not drop it or silently skip other geometry.
    tool = "blinder_edit_usd_motion"
    for i, sibling in enumerate(('def Sphere "Ball" {}', '''def Mesh "Tag" {
        uniform token subdivisionScheme = "none"
        point3f[] points = [(0,0,0),(0,1,0),(1,0,0)]
        int[] faceVertexCounts = [3]
        int[] faceVertexIndices = [0,1,2]
        double3 xformOp:translate = (0,0,-3)
        double3 xformOp:translate.timeSamples = {0: (0,0,0), 0.13: (0,0,8.0000001), 0.2: (0,0,0)}
        uniform token[] xformOpOrder = ["xformOp:translate"]
    }''')):
        source = Path(update["filepath"]).parent / f"sibling{i}.usda"
        source.write_text(f"""#usda 1.0
(
    startTimeCode = 0
    endTimeCode = 2
    subLayers = [@./asset.usdz@]
)
over "Asset" {{
    {sibling}
}}
""")
        layer = root / f"with-sibling{i}.usda"
        request = dict(update, filepath=str(source), output_layer=str(layer))
        if i == 0:
            response = client.call("tools/call", {"name": tool, "arguments": request})["result"]
            assert response["isError"] and "Sphere" in response["content"][0]["text"] and not layer.exists(), response
        else:
            box, = client.tool(tool, request)[0]["bounds"]
            low, high = box["extent"]
            assert box["meshes"] == 3 and low[2] == -3.125 and 8.1250001 <= high[2] < 8.125002, box


def check_field_glb(client, root, points, corners, locks, expected):
    # Use Z-up recipe coordinates for the same Y-up strip and motion.
    spec = {"schema_version": "1.0", "units": "meters", "objects": [{
        "name": "Strip", "kind": "mesh", "verts": [[x, 0, y] for x, y, _ in points],
        "faces": [corners[i:i+4] for i in range(0, len(corners), 4)],
    }], "rigs": [{"name": "Bones", "bones": [
        {"name": name, "head": [x, 0, 0], "tail": [x, 1, 0]} for name, x in (("Left", 0), ("Right", 10))
    ], "bindings": [{"mesh": "Strip", "method": "harmonic", "weight_locks": locks, "max_influences": 2}]}]}
    client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
    recipe = root / "strip.blinder.json"
    client.tool("blinder_save_scene", {"filepath": str(recipe)})
    assert json.loads(recipe.read_bytes())["rigs"][0]["bindings"][0]["weight_locks"] == locks
    client.tool("blinder_load_scene", {"filepath": str(recipe)})
    for frame, shift in ((0, 0), (24, -1)):
        client.tool("blinder_rig", {"action": "set_pose", "armature": "Bones", "frame": frame,
                                    "poses": {"Right": {"location": [0, shift, 0]}}})
    glb = root / "strip.glb"
    client.tool("blinder_export_asset", {"filepath": str(glb), "profile": "gltf_glb",
                                         "targets": ["Bones", "Strip"], "qa_enabled": False})
    data = glb.read_bytes()
    doc = json.loads(data[20:20 + struct.unpack_from("<I", data, 12)[0]])
    node, = [i for i, n in enumerate(doc["nodes"]) if "skin" in n]
    primitive, = doc["meshes"][doc["nodes"][node]["mesh"]]["primitives"]
    count = doc["accessors"][primitive["attributes"]["POSITION"]]["count"]
    poses = client.tool("blinder_sample_gltf_vertices", {
        "filepath": str(glb), "node": node, "vertices": list(range(count)), "seconds": [.5, 1], "animation": 0,
    })[0]["positions"]
    # Match the unordered multiset, including the two coincident sheets.
    def quantized(rows):
        return sorted(tuple(round(x, 5) for x in p) for p in rows)
    for pose, reference in zip(poses, expected, strict=True):
        assert quantized(pose) == quantized(reference), (pose, reference)


def check_fields(client, root):
    # Two overlapping strips with identical positions but opposite locks.
    # Horizontal resistances 1,2,3,4 give an analytic weight ramp.
    folder = root / "fields"
    folder.mkdir()
    source = folder / "strips.usda"
    points = [(x, y, 0) for y in (0, 1) for x in (0, 1, 3, 6, 10)] * 2
    corners = [i + d for start in (0, 10) for i in range(start, start + 4) for d in (0, 1, 6, 5)]
    source.write_text(f"""#usda 1.0
(
    defaultPrim = "Rig"
    metersPerUnit = 1
    upAxis = "Y"
)
def Xform "Rig" {{
    def Mesh "Strip" {{
        uniform token subdivisionScheme = "none"
        point3f[] points = {points}
        int[] faceVertexCounts = {[4] * 8}
        int[] faceVertexIndices = {corners}
    }}
}}
""")
    layer = folder / "weighted.usdc"
    locks = [{"vertices": [0, 5, 14, 19], "weights": {"Left": 1}},
             {"vertices": [4, 9, 10, 15], "weights": {"Right": 1}}]
    binding = {"mesh_path": "/Rig/Strip", "weight_locks": locks, "max_influences": 2}
    request = {"filepath": str(source), "output_layer": str(layer), "skeleton_path": "/Rig/Bones",
               "joints": [{"joint": name, "translation": [x, 0, 0]} for name, x in (("Left", 0), ("Right", 10))],
               "bindings": [binding]}
    for fault in ({"weight_locks": [dict(locks[0], vertices=[0, 5])]}, {"weight_locks": locks * 2},
                  {"rigid_joint": "Left"}, {"weight_locks": [dict(locks[1], vertices=[20])]}):
        result = client.call("tools/call", {"name": "blinder_bind_usd_skin",
                                           "arguments": dict(request, bindings=[dict(binding, **fault)])})["result"]
        assert result["isError"] and not layer.exists(), result
    client.tool("blinder_bind_usd_skin", request)
    action = "/Rig/Bones/Raise"
    take = folder / "raise.usda"
    client.tool("blinder_edit_usd_motion", {
        "filepath": str(layer), "output_layer": str(take), "time_range": [0, 24],
        "new_takes": [{"skeleton_path": "/Rig/Bones", "animation_path": action}],
        "edits": [{"animation_path": action, "joint": "Right", "time": 24, "translation": [10, 0, 1]}],
    })
    output = root / "fitted"
    client.tool("blinder_package_usdz", {"filepath": str(take), "output_dir": str(output)})
    archive = output.rename(root / "moved field") / "asset.usdz"
    folder.rename(root / "fields-offline")
    result = client.tool("blinder_sample_usd_vertices", {
        "filepath": str(archive), "prim_path": "/Rig/Strip", "vertices": list(range(20)), "time_codes": [12, 24],
    })[0]
    for time, pose in zip((.5, 1), result["positions"], strict=True):
        for i, ((x, y, _), actual) in enumerate(zip(points, pose, strict=True)):
            expected = x / 10 if i < 10 else 1 - x / 10
            assert math.dist(actual, [x, y, time * expected]) < 1e-6, (i, actual)
    check_field_glb(client, root, points, corners, locks, result["positions"])
    return archive


def exercise(args, root):
    client = McpClient(args.binary, "--no-python")
    (root / "moved").mkdir()
    (root / "originals").mkdir()
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        bound, flexed = check_binding(client, root)
        fitted = check_fields(client, root)
        check_errors(client, root)
        points = root / "cache.usda"
        points.write_text(POINTS)
        cache = compile_take(client, root, points, "spray", 3, 4)
        check_seek(client, cache)
        kit = Path(args.binary).resolve().parent / "agent-kit/courier.py" if args.installed else GENERATOR
        scene = root / "courier.blinder.json"
        scene.write_bytes(subprocess.check_output([sys.executable, kit, "--roll", "--coat"]))
        client.tool("blinder_load_scene", {"filepath": str(scene)})
        package = publish_usd(client, root / "usd")
        expected = coat_poses(client, package, "/root")
        original, _ = client.tool("blinder_verify_runtime", {"filepath": str(package)})
        sidecar = Path(str(package) + ".runtime.json")
        data = json.loads(sidecar.read_bytes())
        sidecar.write_text(json.dumps({**data, "asset": {**data["asset"], "sha256": "0" * 64}}))
        reject(client, {"filepath": str(package), "output_dir": str(root / "coat")}, "stale")
        assert not (root / "coat").exists()
        sidecar.write_text(json.dumps(data))
        coat = compile_take(client, root, package, "coat", 7, 7)
        moved, _ = client.tool("blinder_verify_runtime", {"filepath": str(coat)})
        assert moved["ok"] and moved["metadata"] == original["metadata"]
        result, _ = client.tool("blinder_package_usdz", {"filepath": str(coat), "output_dir": str(root / "pack")})
        assert result["members"] == 10 and result["runtime_sidecar"] and not result["flattened"]
        archive = (root / "pack").rename(root / "standalone") / "asset.usdz"
        coat = coat.parent.rename(root / "loose") / "stage.usda"
        verified, _ = client.tool("blinder_verify_runtime", {"filepath": str(archive)})
        assert verified["ok"] and verified["metadata"] == original["metadata"]
        assert result["sha256"] == verified["sha256"]
        coat_poses(client, coat, "/root", expected)
        coat_poses(client, archive, "/root", expected)
        check_payload(client, archive, expected)
        edited = check_edit(client, root, coat, archive, expected)
    finally:
        client.close()
    for reader in args.usd_python:
        subprocess.run([reader, HERE / "consumers/harmonic_skin.py", fitted], check=True, timeout=60)
        subprocess.run([reader, HERE / "consumers/usd_bind.py", bound, flexed], check=True, timeout=60)
        subprocess.run([reader, HERE / "consumers/usd_motion.py", archive, edited], check=True, timeout=60)
        for test, src, moved in (("geometry", points, cache), ("skin", package, coat), ("skin", package, archive)):
            subprocess.run([reader, HERE / f"consumers/usd_clip_{test}.py", root / "originals" / src.name, moved],
                           check=True, timeout=120)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--usd-python", action="append", default=[])
    with tempfile.TemporaryDirectory() as temp:
        exercise(parser.parse_args(), Path(temp))
    print("usd_clips ok")
