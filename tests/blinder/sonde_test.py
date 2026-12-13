#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reconstruct a chassis from four calibrated marker renders; reserve a fifth for scoring."""

import argparse
import json
import math
from pathlib import Path
import shutil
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


def compare_frames(root):
    """Inspect actual GLB pixels, not the authoring renderer or file extension list."""
    import numpy as np
    from blinder.render import _load_rgba

    differences = []
    for frame in range(15):
        desktop, mobile = [_load_rgba(str(root / tier / f"sonde_{frame:02d}.png"), linear=True)[..., :3]
                           for tier in ("desktop", "mobile")]
        foreground = np.max(abs(desktop - desktop[0, 0]), axis=2) > .02
        assert foreground.sum() > 50000
        for image in (desktop, mobile):
            red, green, blue = image.transpose(2, 0, 1)
            trace = (green > .55) & (green > red*1.5) & (green > blue*1.2)
            assert trace.sum() > 50, f"Unreadable trace behind glass at angle {frame}: {trace.sum()} pixels"
        differences.append(float(abs(desktop - mobile).sum() / (3 * foreground.sum())))
    print("Godot worst mean absolute linear RGB error per foreground pixel:", max(differences))
    assert max(differences) < .025, differences


def playback(binary, root, godot):
    project = root / "renderer"
    project.mkdir(exist_ok=True)
    (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Sonde"\n')
    for tier in ("desktop", "mobile"):
        folder = root / f"{tier}_godot"
        command = [godot, "--path", project, "--quit-after", "90", "--rendering-method", "gl_compatibility",
                   "--audio-driver", "Dummy", "--script", HERE / "consumers/sonde.gd",
                   "--", folder / "asset.glb", root / tier]
        output = subprocess.check_output(command, text=True, timeout=60)
        result, = [json.loads(line[6:]) for line in output.splitlines() if line.startswith("SONDE ")]
        print(tier, result)
        manifest = json.loads((folder / "delivery.json").read_text())
        assert result["triangles"] == manifest["realtime"]["geometry"]["triangles"]
    code = (f"import runpy, pathlib; runpy.run_path({str(Path(__file__).resolve())!r})"
            f"['compare_frames'](pathlib.Path({str(root)!r}))")
    subprocess.run([binary, "--python-exit-code", "1", "--python-expr", code], check=True, timeout=45)


def check_usdz(binary, root, usd_python):
    """Only the archive is available in the reader's working directory."""
    with tempfile.TemporaryDirectory() as tmp:
        package = Path(tmp) / "relocated.usdz"
        shutil.copyfile(root / "usd/asset.usdz", package)
        script = HERE / "consumers/sonde_usd.py"
        subprocess.run([binary, "--python", script, "--", package, root / "desktop_finish"],
                       cwd=tmp, timeout=60, check=True)
        if usd_python:
            subprocess.run([usd_python, script, "--validate", package, root / "desktop_finish"],
                           cwd=tmp, timeout=60, check=True)


def check(binary, root, consumers, godot, usd_python, installed):
    from agent_e2e_test import McpClient
    kit = Path(binary).resolve().parent / "agent-kit" if installed else KIT
    sys.path.insert(0, str(kit))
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
            args = [sys.executable, str(kit / "sonde.py")]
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
            # Keep the editable recipe and its maps portable as one folder.
            editable = json.loads(path.read_text())
            paint = editable["materials"]["Paint"]["pbr"]
            for key in paint:
                if key.endswith("_image"):
                    paint[key] = Path(paint[key]).relative_to(root).as_posix()
            path.write_text(json.dumps(editable))
            client.tool("blinder_load_scene", {"filepath": str(path)})
            if tier == "desktop":
                usd = root / "usd"
                request = {"profile": "usd_arkit", "usd_checks": {
                    "required_validators": ["usdUtilsValidators:UsdzPackageValidator"], "strict": True,
                }}
                plan, _ = client.tool("blinder_plan_delivery", request)
                if plan["blocked"]:
                    # The old 0.3.0 package stripped UsdValidation. Check that a requested
                    # validation cannot silently succeed, then export for the external reader.
                    assert plan["blocked"] == ["This installation has no registered OpenUSD validators"]
                    failure = client.call("tools/call", {"name": "blinder_publish_asset",
                                          "arguments": {**request, "output_dir": str(usd)}})["result"]
                    assert failure["isError"] and not usd.exists()
                    request.pop("usd_checks")
                delivered, _ = client.tool("blinder_publish_asset", {**request, "output_dir": str(usd)})
                if "usd_checks" in request:
                    assert delivered["usd_validation"]["ok"]
                metadata, _ = client.tool("blinder_verify_runtime", {"filepath": str(usd / "asset.usdz")})
                assert metadata["ok"]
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
            fallback = {"profile": "gltf_game", "transmission_fallback": {"Glass": .09}}
            plan, _ = client.tool("blinder_plan_delivery", {**fallback, "batch_rigid": True})
            assert plan["blocked"]
            rejected = root / "rejected"
            failure = client.call("tools/call", {"name": "blinder_publish_asset", "arguments": {
                **fallback, "output_dir": str(rejected), "transmission_fallback": {"Paint": .2},
            }})["result"]
            assert failure["isError"] and not rejected.exists()
            folder = root / f"{tier}_godot"
            converted, _ = client.tool("blinder_publish_asset", {**fallback, "output_dir": str(folder),
                                                                "budgets": {"max_visible_triangles": 24000}})
            assert converted["material_fallbacks"][0]["lost"] == ["refraction"]
            assert converted["sha256"]["asset.glb"] != result["sha256"]["asset.glb"]
            verified, _ = client.tool("blinder_verify_runtime", {"filepath": str(folder / "asset.glb")})
            assert verified["ok"] and converted["runtime"]["bindings"] == result["runtime"]["bindings"]
        assert costs["mobile"]["geometry"]["triangles"] < costs["desktop"]["geometry"]["triangles"] * .6
        assert 0 < costs["mobile"]["textures"]["resident_bytes"] < costs["desktop"]["textures"]["resident_bytes"]
        if consumers:
            subprocess.run(["node", HERE / "consumers/sonde.mjs", root], check=True, timeout=60)
    finally:
        client.close()
    check_usdz(binary, root, usd_python)
    if godot:
        playback(binary, root, godot)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--installed", action="store_true", help="Use only the installed agent kit")
    parser.add_argument("--usd-python", help="External Python with usd-core for independent validation")
    parser.add_argument("--godot", help="Render both GLBs in Godot 4; requires a display or Xvfb")
    parser.add_argument("--output", type=Path, help="Keep references, fits and packages in a new directory")
    args = parser.parse_args()
    args.binary = shutil.which(args.binary) or args.binary
    args.binary = str(Path(args.binary).resolve())
    if args.output:
        args.output.mkdir(parents=True)
        check(args.binary, args.output.resolve(), args.consumers, args.godot, args.usd_python, args.installed)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            check(args.binary, Path(tmp), args.consumers, args.godot, args.usd_python, args.installed)
