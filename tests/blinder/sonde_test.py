#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reconstruct a chassis from four calibrated marker renders; reserve a fifth for scoring."""

import argparse
import json
import math
from pathlib import Path
from statistics import median
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
KIT = HERE.parents[1] / "scripts/blinder_agent_kit"


def capture(root):
    """Reference-only process: no mesh, sizes or vertex positions go to the fitter."""
    import blinder
    from blinder import scene_ir, textures
    from mathutils import Vector
    import numpy as np

    scene_ir.load_scene_ir(str(root / "truth.blinder.json"))
    scene = blinder.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 3
    scene.cycles.max_bounces = 0
    scene.cycles.use_denoising = False
    scene.render.resolution_percentage = 100
    scene.render.resolution_x = scene.render.resolution_y = 1024
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.view_settings.view_transform = "Raw"
    scene.world = None
    cam = blinder.data.objects.new("Probe", blinder.data.cameras.new("Probe"))
    cam.data.lens = 54
    cam.data.sensor_width = 36
    scene.collection.objects.link(cam)
    scene.camera = cam

    def emissive(name, intensity):
        mat = blinder.data.materials.new(name)
        mat.use_nodes = True
        nodes = mat.node_tree.nodes
        node = nodes.new("ShaderNodeEmission")
        node.inputs["Strength"].default_value = intensity
        mat.node_tree.links.new(node.outputs[0], nodes.get("Material Output").inputs["Surface"])
        return mat

    black, white = emissive("Matte", 0), emissive("Marker", 1)
    for obj in scene.objects:
        if obj.type == "MESH":
            for slot in obj.material_slots:
                slot.material = black
    screws = scene.objects["Fasteners"]
    screws.data.materials.append(white)
    # Only the planar caps are reflective fiducials. An occluded marker is
    # not observable through the opaque housing.
    for face in screws.data.polygons:
        if abs(face.normal.y) > .999:
            face.material_index = len(screws.data.materials)-1

    views = []
    for name, azimuth in (("frontA", -26), ("frontB", 26), ("rearA", 154), ("rearB", 206), ("held", 41)):
        angle = math.radians(azimuth)
        target = Vector((0, 0, .127))
        cam.location = target + Vector((math.sin(angle), -math.cos(angle), .28 if name == "held" else .08))
        cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
        blinder.context.view_layer.update()
        intrinsic = np.array([[1536, 0, -512], [0, -1536, -512], [0, 0, -1]])
        matrix = intrinsic @ np.asarray(cam.matrix_world.inverted())[:3]
        if name == "held":
            black.node_tree.nodes["Emission"].inputs["Strength"].default_value = 1
            black.node_tree.nodes["Emission"].inputs["Color"].default_value = (0, 1, 0, 1)
        path = root / f"{name}.png"
        scene.render.filepath = str(path)
        blinder.ops.render.render(write_still=True)
        pixels = {}
        # The jig keeps one marker in each quadrant. Read centroids
        # from rendered coverage, not projections of known geometry.
        image = textures._read_png(str(path))
        if name == "held":
            textures._write_png(str(root / "mask.png"), image[..., 1] >= .5, depth=8)
        for row, level in enumerate(("high", "low")):
            for col in range(2):
                patch = image[row*512:(row+1)*512, col*512:(col+1)*512, 0]
                y, x = np.nonzero(patch > .1)
                assert len(x) > 30, (name, level, col, len(x))
                weights = patch[y, x]
                face = "rear" if name.startswith("rear") else "front"
                side = "right" if bool(col) == (face == "front") else "left"
                pixels[f"{face}.{side}.{level}"] = [
                    float(np.average(axis, weights=weights) + offset*512 + .5)
                    for axis, offset in ((x, col), (y, row))
                ]
        views.append({"name": name, "projection": matrix.tolist(), "pixels": pixels})
    (root / "cameras.json").write_text(json.dumps(views))


def marker_errors(spec, holdout):
    """Project actual front cap centers from the reconstructed mesh."""
    vertices = next(o for o in spec["objects"] if o["name"] == "Fasteners")["verts"]
    front = min(v[1] for v in vertices)
    errors = []
    for name, pixel in holdout["pixels"].items():
        _, side, level = name.split(".")
        cap = [v for v in vertices if v[1] == front and (v[0] > 0) == (side == "right")
               and (v[2] > .127) == (level == "high")]
        center = [sum(axis)/len(cap) for axis in zip(*cap)]
        x, y, z = [sum(a*b for a, b in zip(row, [*center, 1])) for row in holdout["projection"]]
        errors.append(math.dist([x/z, y/z], pixel))
    assert len(errors) == 4
    return errors


def check(binary, root, consumers):
    from agent_e2e_test import McpClient
    sys.path.insert(0, str(KIT))
    import sonde

    # Non-default dimensions: using generator defaults must fail the holdout.
    truth = (391, 251, 227)
    (root / "truth.blinder.json").write_text(json.dumps(sonde.recipe(*truth)))
    code = (f"import runpy, pathlib; runpy.run_path({str(Path(__file__).resolve())!r})"
            f"['capture'](pathlib.Path({str(root)!r}))")
    subprocess.run([binary, "--python-expr", code], check=True, timeout=120, stdout=subprocess.DEVNULL)
    views = json.loads((root / "cameras.json").read_text())
    holdout = views.pop()
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        report, _ = client.tool("blinder_triangulate_landmarks", {
            "views": views, "sigma_px": .35,
            "measurement": {"between": ["front.left.low", "front.right.low"], "meters": .363, "sigma_meters": .0002},
        })
        assert not report["unresolved"] and len(report["points"]) == 8, report
        size = sonde.dimensions(report)
        print("Sonde, fitted mm:", size, "scale:", report["scale"])
        assert max(abs(a-b) for a, b in zip(size, truth)) < 1
        (root / "fit.json").write_text(json.dumps(report))
        costs = {}
        master, _ = client.tool("blinder_generate_surface", {
            "output_dir": str(root / "desktop_finish"), "preset": "chipped_enamel", "seed": 7,
            "resolution": 512, "color": [.02, .235, .215], "wear": .21, "chip": .06, "scale": 4,
        })
        mobile, _ = client.tool("blinder_downsample_surface", {
            "output_dir": str(root / "mobile_finish"), "files": master["files"], "tileable": True,
        })
        for tier in ("control", "desktop", "mobile"):
            args = [sys.executable, str(KIT / "sonde.py")]
            if tier != "control":
                args += ["--fit", str(root / "fit.json")]
            if tier == "mobile":
                args += ["--mobile"]
            spec = json.loads(subprocess.check_output(args))
            path = root / f"{tier}.blinder.json"
            path.write_text(json.dumps(spec))
            client.tool("blinder_load_scene", {"filepath": str(path)})
            result, _ = client.tool("blinder_project_silhouette", {
                "targets": [obj["name"] for obj in spec["objects"]], "projection": holdout["projection"],
                "resolution": [1024, 1024], "output": str(root / f"{tier}.png"),
                "reference_path": str(root / "mask.png"),
            })
            metrics = result["metrics"]
            errors = marker_errors(spec, holdout)
            print(tier, "IoU:", metrics["silhouette_iou"], "marker error px:", errors,
                  "mask extrema px:", metrics["landmarks"]["median_px"])
            if tier == "control":
                assert metrics["silhouette_iou"] < .95 and median(errors) > 2
                continue
            assert metrics["silhouette_iou"] >= .95
            assert max(errors) < 2
            assert metrics["landmarks"]["median_px"] <= 2
            finish = master if tier == "desktop" else mobile
            client.tool("blinder_revise_materials", {"materials": {"Paint": {"pbr": finish["pbr"]}}})
            client.tool("blinder_save_scene", {"filepath": str(path)})
            result, _ = client.tool("blinder_publish_asset", {
                "output_dir": str(root / tier), "profile": "gltf_game",
                "budgets": {"max_visible_triangles": 12000 if tier == "mobile" else 24000,
                            "max_resident_bytes": 16 * 1024**2},
            })
            assert len(result["runtime"]["bindings"]) == 5
            costs[tier] = result["realtime"]
            print(tier, costs[tier])
            runtime, _ = client.tool("blinder_verify_runtime", {"filepath": str(root / tier / "asset.glb")})
            assert runtime["ok"], runtime
        assert costs["mobile"]["geometry"]["triangles"] < costs["desktop"]["geometry"]["triangles"] * .6
        assert 0 < costs["mobile"]["textures"]["resident_bytes"] < costs["desktop"]["textures"]["resident_bytes"]
        if consumers:
            subprocess.run(["node", HERE / "consumers/sonde.mjs", root], check=True, timeout=60)
    finally:
        client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--output", type=Path, help="Keep references, fits and packages in a new directory")
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True)
        check(args.binary, args.output.resolve(), args.consumers)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            check(args.binary, Path(tmp), args.consumers)
