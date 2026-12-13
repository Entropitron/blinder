#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check named GLB takes with simultaneous translation and two keyed expressions."""

import argparse
import json
from pathlib import Path
import struct
import subprocess
import tempfile

from agent_e2e_test import McpClient
from quadruped_test import read_glb


def mixed_skin(client, root, spec, request):
    """Combine two rigid roots while preserving a separate skin and a morph under a new joint."""
    rig = {"name": "Rig", "bones": [{"name": "Pin", "head": [0, 0, 0], "tail": [0, 0, 1]}],
           "bindings": [{"mesh": "Sleeve", "method": "envelope"}]}
    objects = [*spec["objects"], {"name": "Sleeve", "kind": "cube", "material": "Porcelain"},
               {"name": "Foot", "kind": "cube", "material": "Porcelain"}]
    client.tool("blinder_compile_scene", {"spec": dict(spec, objects=objects, rigs=[rig]), "clear": True})
    saved = []
    for batch in (False, True):
        dest = root / ("batched" if batch else "original")
        report, _ = client.tool("blinder_publish_asset", {
            **request, "batch_rigid": batch, "output_dir": str(dest),
            "options": {"export_armature_object_remove": True},
        })
        doc, blob = read_glb(dest / "asset.glb")
        assert len(doc["skins"]) == 1 + batch
        idx, = [i for i, node in enumerate(doc["nodes"]) if node.get("skin") == 0]
        assert idx in doc["scenes"][0]["nodes"]
        if batch:
            assert report["batch"]["skinned_nodes"] == [idx]
            assert report["batch"]["primitives_after"] == 3
        skin = doc["skins"][0]
        prim, = doc["meshes"][doc["nodes"][idx]["mesh"]]["primitives"]
        assert {"POSITION", "WEIGHTS_0", "JOINTS_0"} <= prim["attributes"].keys()

        def stream(index):
            acc = doc["accessors"][index].copy()
            view = doc["bufferViews"][acc.pop("bufferView")]
            start = view.get("byteOffset", 0)
            return acc, blob[start:start + view["byteLength"]]

        saved.append((skin["joints"], stream(skin["inverseBindMatrices"]), stream(prim["indices"]),
                      {key: stream(value) for key, value in prim["attributes"].items()}))
        verify(dest / "asset.glb", request["clips"], False, None)
    assert saved[0] == saved[1]


def recipe_replay(binary, root, request):
    mask = {
        "kind": "mesh", "name": "Mask", "material": "Porcelain", "parent": "Head",
        "verts": [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]], "faces": [[0, 1, 2, 3]],
        "morph_targets": [
            {"name": name, "deltas": [{"vertex": vertex, "offset": [0, 0, .5]}],
             "keyframes": [{"frame": frame, "value": value} for frame, value in track]}
            for vertex, (name, track) in enumerate([
                ("Blink", [(1, 0), (13, 1)]), ("Smile", [(1, 1), (7, 0), (13, 1)]),
            ])
        ],
    }
    spec = {
        "schema_version": "1.0", "name": "Expressions", "units": "meters",
        "materials": {"Porcelain": {"pbr": {"base_color": [1, 1, 1, 1]}}},
        "objects": [mask, {"kind": "cube", "name": "Head", "material": "Porcelain", "parent": "Body"},
                    {"kind": "cube", "name": "Body", "material": "Porcelain"}],
        "animation": [
            {"type": "keyframes", "target": name, "frame_start": 1, "frame_end": 13,
             "keyframes": [{"frame": 1, "location": start}, {"frame": 13, "location": end}]}
            for name, start, end in [("Head", [0, 0, 2], [0, 0, 2.24]), ("Mask", [0, 0, 0], [.12, 0, 0])]
        ],
    }
    path = root / "face.blinder.json"
    rate = {"fps": 30000, "fps_base": 1001}
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_compile_scene", {"spec": dict(spec, frame_rate=rate), "clear": True})
        for invalid, clear in [({"fps": True}, True), ({"fps": 0}, True), ({"fps": 32768}, True),
                               ({"fps": 30, "fps_base": 0}, True), ({"fps": 25}, False)]:
            rejected = client.call("tools/call", {"name": "blinder_compile_scene", "arguments": {
                "spec": {"objects": [], "frame_rate": invalid}, "clear": clear,
            }})["result"]
            assert rejected["isError"] and "frame_rate" in rejected["content"][0]["text"], rejected
        blink, smile = mask["morph_targets"]
        for change in (
            {"morph_targets": [blink, blink]}, {"optimize": {"decimate": .5}},
            {"morph_targets": [dict(blink, deltas=blink["deltas"] * 2)]},
            {"morph_targets": [dict(blink, deltas=[{"vertex": 4, "offset": [0, 0, 1]}])]},
            {"morph_targets": [dict(blink, keyframes=blink["keyframes"][::-1])]},
            {"morph_targets": [dict(smile, value=.1)]},
        ):
            rejected = client.call("tools/call", {"name": "blinder_compile_scene", "arguments": {
                "spec": {**spec, "objects": [{**mask, **change}, *spec["objects"][1:]]}, "clear": True,
            }})["result"]
            assert rejected["isError"], rejected
        client.tool("blinder_save_scene", {"filepath": str(path)})
        recipe = json.loads(path.read_text())
        assert recipe["frame_rate"] == rate
        saved = next(o for o in recipe["objects"] if o["name"] == "Mask")
        assert saved["morph_targets"] == [dict(m, interpolation="LINEAR") for m in mask["morph_targets"]]
    finally:
        client.close()
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_load_scene", {"filepath": str(path)})
        client.tool("blinder_publish_asset", {**request, "output_dir": str(root / "replayed")})
        doc, _ = read_glb(root / "replayed/asset.glb")
        for animation, duration in zip(doc["animations"], (4, 8), strict=True):
            for sampler in animation["samplers"]:
                assert abs(doc["accessors"][sampler["input"]]["max"][0] - duration * 1001 / 30000) < 1e-7
        client.tool("blinder_publish_asset", {
            "profile": "usd_arkit", "output_dir": str(root / "replayed_usd"), "required": ["animation", "morphs"],
            "options": {"export_animation": True},
        })
        retimed, _ = client.tool("blinder_patch_scene", {"patch": {"set_frame_rate": {"fps": 30, "fps_base": 1.001}}})
        assert retimed["diff"]["frame_rate_changed"] and not retimed["diff"]["animation_changed"]
        client.tool("blinder_save_scene", {"filepath": str(path)})
        assert json.loads(path.read_text())["frame_rate"] == {"fps": 30, "fps_base": 1.001}
        reset, _ = client.tool("blinder_patch_scene", {"patch": {"set_frame_rate": None}})
        assert reset["diff"]["frame_rate_changed"] and not reset["diff"]["animation_changed"]
        client.tool("blinder_publish_asset", {**request, "batch_rigid": True, "output_dir": str(root / "recipe")})
        usd, _ = client.tool("blinder_publish_asset", {
            "profile": "usd_arkit", "output_dir": str(root / "usd"), "required": ["animation", "morphs"],
            "options": {"export_animation": True},
        })
        assert usd["features_written"]["morphs"] == 2
        mixed_skin(client, root, spec, request)
    finally:
        client.close()


def project_moving_head(binary, root):
    """Compare direct UsdSkel blend shapes on a moving head with glTF runtime masks."""
    # The face rests on the crown, so blink and smile change the outline while
    # the head's translation moves that same silhouette.
    mask = {
        "kind": "mesh", "name": "Mask", "material": "Porcelain", "parent": "Head",
        "verts": [[-1, -1, 0], [1, -1, 0], [1, 1, 0], [-1, 1, 0]], "faces": [[0, 1, 2, 3]],
        "morph_targets": [
            {"name": name, "deltas": [{"vertex": vertex, "offset": [0, 0, .5]}],
             "keyframes": [{"frame": frame, "value": value} for frame, value in track]}
            for vertex, (name, track) in enumerate([
                ("Blink", [(1, 0), (13, 1)]), ("Smile", [(1, 1), (7, 0), (13, 1)]),
            ])
        ],
    }
    spec = {
        "schema_version": "1.0", "name": "Expressions", "units": "meters",
        "frame_rate": {"fps": 30000, "fps_base": 1001},
        "materials": {"Porcelain": {"pbr": {"base_color": [1, 1, 1, 1]}}},
        "objects": [mask, {"kind": "cube", "name": "Head", "material": "Porcelain"}],
        "animation": [
            {"type": "keyframes", "target": "Head", "frame_start": 1, "frame_end": 13,
             "keyframes": [{"frame": 1, "location": [0, 0, 2]}, {"frame": 13, "location": [0, 0, 2.24]}]},
            {"type": "keyframes", "target": "Mask", "frame_start": 1, "frame_end": 13,
             "keyframes": [{"frame": 1, "location": [0, 0, 1]}, {"frame": 13, "location": [.12, 0, 1]}]},
        ],
    }
    clips = [{"name": "Take", "frame_start": 1, "frame_end": 13}]
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_compile_scene", {"spec": spec, "clear": True})
        client.tool("blinder_publish_asset", {
            "profile": "gltf_game", "clips": clips, "required": ["morphs"], "output_dir": str(root / "glb"),
        })
        client.tool("blinder_publish_asset", {
            "profile": "usd_arkit", "output_dir": str(root / "usd"), "required": ["animation", "morphs"],
            "options": {"export_animation": True},
        })
        glb, usd = root / "glb/asset.glb", root / "usd/asset.usdz"
        original = glb.read_bytes(), usd.read_bytes()
        timing = read_glb(glb)[0]["animations"][0]["extras"]["blinder_timing"]
        assert (timing["frame_start"], timing["frame_end"], timing["fps"]) == (1, 13, 30000)
        assert abs(timing["fps_base"] - 1001) < 1e-3, timing
        span = ((-1.4, 1.4), (-1.2, 1.2), (.8, 4.))
        world = [[x, y, z] for x in span[0] for y in span[1] for z in span[2]]
        focal, origin, distance = 480, (160, 30), 6
        pixels = [[focal * x / (y + distance) + origin[0], focal * z / (y + distance) + origin[1]]
                  for x, y, z in world]
        fit, _ = client.tool("blinder_calibrate_camera", {"world": world, "pixels": pixels})
        assert fit["rms_px"] < 1e-5, fit["rms_px"]
        view = {"projection": fit["projection"], "resolution": [320, 450]}

        def project(name, **props):
            return client.tool("blinder_project_silhouette", {**view, "output": str(root / name), **props})[0]

        def seconds(frame):
            return (frame - 1) * timing["fps_base"] / timing["fps"]

        scores, counts = [], []
        for frame in (1, 4.25, 6.5, 12.5):
            reference = project(f"usd-{frame}.png", usd_path=str(usd), usd_time_code=frame)
            match = project(f"glb-{frame}.png", gltf_path=str(glb), gltf_animation=0,
                            gltf_seconds=seconds(frame), reference_path=reference["output"])
            scores.append(match["metrics"]["silhouette_iou"])
            counts.append(reference["foreground_pixels"])
        displaced = project("displaced.png", gltf_path=str(glb), gltf_animation=0, gltf_seconds=seconds(1),
                            reference_path=str(root / "usd-6.5.png"))
        control = displaced["metrics"]["silhouette_iou"]
        print("Moving-head silhouette IoU:", scores, "displaced:", control, "pixels:", counts)
        assert min(scores) >= .999 and control < .93, (scores, control)
        assert max(counts) - min(counts) > 1000, counts
        assert (glb.read_bytes(), usd.read_bytes()) == original
    finally:
        client.close()


def check(binary, root, consumers, usd_python=None):
    project_moving_head(binary, root / "head")
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_run_python", {"code": """
scene = blinder.context.scene
scene.frame_start, scene.frame_end = 1, 13
scene.render.fps = 24
blinder.ops.mesh.primitive_cube_add()
obj = blinder.context.object
obj.name = "Mask"
obj.data.materials.append(blinder.data.materials.new("Porcelain"))
obj.shape_key_add(name="Basis")
for i, name in enumerate(("Blink", "Smile")):
    key = obj.shape_key_add(name=name, from_mix=False)
    key.data[i].co.z += .5
    for t in range(13):
        key.value = t / 12 if i == 0 else abs(t-6) / 6
        key.keyframe_insert("value", frame=t+1)
for t in range(13):
    obj.location.x = t * .01
    obj.keyframe_insert("location", frame=t+1)
scene.frame_set(1)
"""})
        clips = [{"name": "First", "frame_start": 1, "frame_end": 5},
                 {"name": "Second", "frame_start": 5, "frame_end": 13}]
        request = {"profile": "gltf_game", "clips": clips, "required": ["morphs"]}
        for options in ({"options": {"export_morph": False}}, {"batch_rigid": True}):
            plan, _ = client.tool("blinder_plan_delivery", {**request, **options})
            assert plan["blocked"]
        result, _ = client.tool("blinder_publish_asset", {**request, "output_dir": str(root / "takes")})
        assert result["features_written"]["morphs"] == 1
        client.tool("blinder_run_python", {"code": """
face = blinder.data.objects['Mask']
for name in ('Body', 'Head'):
    blinder.ops.mesh.primitive_cube_add()
    part = blinder.context.object
    part.name = name
    part.data.materials.append(blinder.data.materials['Porcelain'])
head = blinder.data.objects['Head']
head.parent = blinder.data.objects['Body']
face.parent = head
for t in range(13):
    head.location.z = 2 + t * .02
    head.keyframe_insert("location", frame=t+1)
blinder.context.scene.frame_set(1)
"""})
        mixed, _ = client.tool("blinder_publish_asset", {
            **request, "output_dir": str(root / "mixed"), "batch_rigid": True,
            "budgets": {"max_draws": 2, "max_mesh_nodes": 2, "max_joints": 2},
        })
        assert mixed["batch"]["primitives_before"] == 3 and mixed["batch"]["primitives_after"] == 2
        assert len(mixed["batch"]["morph_nodes"]) == 1 and mixed["features_written"]["morphs"] == 1
        # Players that rebake on import need the source grid, even when
        # redundant keys have been removed. Do not round 30000/1001 to 30.
        client.tool("blinder_run_python", {"code": """
scene = blinder.context.scene
scene.render.fps, scene.render.fps_base = 30, 1.001
"""})
        client.tool("blinder_publish_asset", {
            **request, "output_dir": str(root / "fractional"), "batch_rigid": True,
            "key_reduction": {"weights": .00001, "translation_m": .00001},
        })
        doc, _ = read_glb(root / "fractional/asset.glb")
        for clip, animation in zip(clips, doc["animations"], strict=True):
            timing = animation["extras"]["blinder_timing"]
            assert timing["frame_start"] == clip["frame_start"] and timing["frame_end"] == clip["frame_end"]
            assert timing["fps"] == 30 and abs(timing["fps_base"] - 1.001) < 1e-6
            duration = (timing["frame_end"] - timing["frame_start"]) * timing["fps_base"] / timing["fps"]
            for sampler in animation["samplers"]:
                assert abs(doc["accessors"][sampler["input"]]["max"][0] - duration) < 1e-6
        client.tool("blinder_scene_reset")
        client.tool("blinder_run_python", {"code": """
scene = blinder.context.scene
scene.render.fps, scene.render.fps_base = 30, 1.001
"""})
        client.tool("blinder_import_asset", {"filepath": str(root / "fractional/asset.glb")})
        client.tool("blinder_run_python", {"code": """
for name, last in (("First", 4), ("Second", 8)):
    action = blinder.data.actions[name]
    paths = set()
    for layer in action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for curve in bag.fcurves:
                    paths.add(curve.data_path)
                    assert abs(curve.keyframe_points[-1].co.x - last) < 1e-5, (name, curve.data_path)
    assert any("location" in path for path in paths) and any("key_blocks" in path for path in paths), paths
"""})
    finally:
        client.close()
    recipe_replay(binary, root, request)
    if usd_python:
        subprocess.run([usd_python, Path(__file__).parent / "consumers/morph_clips.py", root / "usd/asset.usdz"],
                       check=True, timeout=60)
        subprocess.run([usd_python, Path(__file__).parent / "consumers/morph_clips.py",
                        root / "replayed_usd/asset.usdz", str(30000 / 1001)], check=True, timeout=60)
    for label in ("takes", "mixed", "recipe"):
        verify(root / label / "asset.glb", clips, consumers, "takes" if label == "takes" else "mixed")


def verify(path, clips, consumers, label):
    raw = path.read_bytes()
    size, = struct.unpack_from("<I", raw, 12)
    doc = json.loads(raw[20:20+size])

    def read(index):
        acc = doc["accessors"][index]
        assert acc["type"] == "SCALAR"
        view = doc["bufferViews"][acc["bufferView"]]
        offset = 28 + size + view.get("byteOffset", 0) + acc.get("byteOffset", 0)
        return struct.unpack_from(f"<{acc['count']}f", raw, offset)

    for clip, animation in zip(clips, doc["animations"], strict=True):
        assert clip["name"] == animation["name"]
        channel, = [c for c in animation["channels"] if c["target"]["path"] == "weights"]
        sampler = animation["samplers"][channel["sampler"]]
        times, weights = read(sampler["input"]), read(sampler["output"])
        count = clip["frame_end"] - clip["frame_start"] + 1
        assert len(times) == count and len(weights) == 2 * count
        for i, time in enumerate(times):
            t = clip["frame_start"] - 1 + i
            assert abs(time - i / 24) < 1e-6
            assert abs(weights[2*i] - t / 12) < 1e-6 and abs(weights[2*i+1] - abs(t-6) / 6) < 1e-6
    if consumers:
        subprocess.run(["node", Path(__file__).parent / "consumers/morph_clips.mjs", path, label],
                       check=True, timeout=60)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--usd-python")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        check(args.binary, Path(tmp), args.consumers, args.usd_python)
