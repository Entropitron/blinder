#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Rebuild a measured lamp from three segmented renders; score a fourth unseen view."""

import argparse
import json
import math
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
PARTS = ("Base", "Stand", "Shade")
VIEWS = ((-27, .44), (-158, .59), (21, .72), (49, .31))


def template():
    return json.loads((HERE / "fixtures/task_lamp.blinder.json").read_text())


def artwork(path):
    """An asymmetric landscape wrapped around the reference shade, never supplied to the fit."""
    import numpy as np
    from blinder import textures

    y, x = (np.indices((1024, 1024)) + .5) / 1024
    y *= 2
    angle = x * (2 * math.pi)
    rgb = np.full((*x.shape, 3), [21, 56, 75], dtype=np.uint8)
    for i in range(53):
        u, v = (i * .618) % 1, .12 + .32 * ((i * .3829) % 1)
        if i % 3:
            rgb[(4 * (x-u))**2 + (y-v)**2 < .009**2] = (246, 220, 161)
        else:
            rgb[abs(4 * (x-u))**.6 + abs(y-v)**.6 < .115] = (255, 226, 162)
    rgb[(3.7 * ((x * 3) % 1 - .53) / 3)**2 + (y-.39)**2 < .154**2] = (255, 171, 78)
    for i, color in enumerate(((134, 192, 183), (43, 143, 150), (17, 94, 111), (11, 62, 82))):
        line = .53 + .105*i + .077*np.cos(7*angle + i*2) + .036*np.sin(13*angle - i)
        rgb[y > line] = color
    rgb[y > .94] = (21, 56, 75)
    rgb[(abs(y-.048) < .014) | (abs(y-.96) < .012) | (abs(y-.91) < .004)] = (249, 174, 83)
    textures._write_rgb_png(str(path), rgb)


def capture(root, replay=False, next_view=None):
    import blinder
    from blinder import render, scene_ir, textures
    from mathutils import Vector
    import numpy as np

    scene_ir.load_scene_ir(str(root / ("painted.blinder.json" if replay else "truth.blinder.json")))
    scene = blinder.context.scene
    scene.render.engine = "CYCLES"
    scene.cycles.samples = 6
    scene.cycles.max_bounces = 0
    scene.cycles.use_denoising = False
    scene.render.resolution_percentage = 100
    scene.render.resolution_x = scene.render.resolution_y = 1024
    scene.render.image_settings.file_format = "PNG"
    scene.render.image_settings.color_mode = "RGB"
    scene.view_settings.view_transform = "Raw"
    scene.world = None
    cam = blinder.data.objects.new("Lens", blinder.data.cameras.new("Lens"))
    cam.data.lens, cam.data.sensor_width = 49, 36
    scene.collection.objects.link(cam)
    scene.camera = cam

    def paint(obj, rgb):
        mat = blinder.data.materials.new(obj.name)
        mat.use_nodes = True
        node = mat.node_tree.nodes.new("ShaderNodeEmission")
        node.inputs["Color"].default_value = (*rgb, 1)
        mat.node_tree.links.new(node.outputs[0], mat.node_tree.nodes["Material Output"].inputs["Surface"])
        obj.data.materials.clear()
        obj.data.materials.append(mat)
        return node

    def place(azimuth, elevation):
        angle = math.radians(azimuth)
        target = Vector((.04, 0, .19))
        cam.location = target + Vector((1.06*math.sin(angle), -1.06*math.cos(angle), elevation))
        cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
        blinder.context.view_layer.update()

    def render_color(texture, path):
        shade = scene.objects["Shade"]
        node = paint(shade, (0, 0, 0))
        tree = shade.data.materials[0].node_tree
        image = tree.nodes.new("ShaderNodeTexImage")
        image.image = blinder.data.images.load(str(texture))
        tree.links.new(image.outputs["Color"], node.inputs["Color"])
        scene.view_settings.view_transform = "Standard"
        scene.render.filepath = str(path)
        blinder.ops.render.render(write_still=True)

    if next_view is not None:
        place(next_view, .32)
        for name in PARTS[:2]:
            scene.objects[name].hide_render = True
        render_color(root / "original.png", root / "followup.png")
        return

    if replay:
        place(*VIEWS[-1])
        shade = scene.objects["Shade"]
        texture, = [node.image.filepath for node in shade.data.materials[0].node_tree.nodes
                    if node.type == "TEX_IMAGE" and node.image]
        for name in PARTS[:2]:
            scene.objects[name].hide_render = True
        render_color(root / "first/base_color.png", root / "initial.png")
        render_color(texture, root / "reprojected.png")
        expected, initial, actual = [render._load_rgba(str(root / path), linear=True)[..., :3]
                                     for path in ("paint3.png", "initial.png", "reprojected.png")]
        area = np.max(expected, axis=2) > .02
        before = float(abs(initial - expected).sum() / (3 * area.sum()))
        error = float(abs(actual - expected).sum() / (3 * area.sum()))
        flat = np.array([.008, .04, .07])
        control = float(abs(expected[area] - flat).mean())
        print("Held-out shade linear RGB MAE, constant, initial, follow-up:", control, before, error, flush=True)
        assert area.sum() > 20000 and before < .04 and before < control * .45 and error < before
        return

    for name, color in zip(PARTS, ((1, 0, 0), (0, 1, 0), (0, 0, 1))):
        paint(scene.objects[name], color)
    # Measured registration target, with color-coded row and column.
    marks = []
    for i in range(5):
        for j in range(5):
            if i in (0, 4) or j in (0, 4):
                xy = [(i-2)*.106, (j-2)*.106]
                blinder.ops.mesh.primitive_circle_add(radius=.006, fill_type="NGON", location=(*xy, 0))
                color = [.16 + .17*i, .16 + .17*j, 1]
                paint(blinder.context.object, color)
                marks.append((xy, color, blinder.context.object))
    observations = []
    for index, (azimuth, elevation) in enumerate(VIEWS):
        place(azimuth, elevation)
        path = root / f"view{index}.png"
        scene.render.filepath = str(path)
        blinder.ops.render.render(write_still=True)
        image = textures._read_png(str(path))[..., :3]
        # Decode the board from rendered pixels only. No camera parameters or
        # mesh positions are available to calibration or contour fitting.
        y, x = np.nonzero(image[..., 2] > .15)
        rgb = image[y, x]
        xy, pixels = [], []
        for coord, color, _ in marks:
            select = np.max(abs(rgb / rgb[:, 2:] - color), axis=1) < .04
            if select.sum() >= 32:
                xy.append(coord)
                pixels.append([float(np.average(axis[select], weights=rgb[select, 2]) + .5) for axis in (x, y)])
        view = {"name": str(index), "board_xy": xy, "pixels": pixels}
        if index == 3:
            # These marks are only used to locate the camera after reconstruction.
            (root / "held-board.json").write_text(json.dumps(view))
            for _, _, obj in marks:
                obj.hide_render = True
            blinder.context.view_layer.update()
            scene.render.filepath = str(root / "held-scene.png")
            blinder.ops.render.render(write_still=True)
            clean = textures._read_png(scene.render.filepath)[..., :3]
            f = 1024 * cam.data.lens / cam.data.sensor_width
            matrix = np.array([[f, 0, -512], [0, -f, -512], [0, 0, -1]]) @ np.asarray(cam.matrix_world.inverted())[:3]
            (root / "held.json").write_text(json.dumps(matrix.tolist()))
            textures._write_png(str(root / "held.png"), clean.sum(axis=2) >= .5, depth=8)
            break
        observations.append(view)
        for channel, name in enumerate(PARTS):
            mask = (image[..., channel] >= .5) & (image.sum(axis=2) - image[..., channel] < .15)
            textures._write_png(str(root / f"{name}{index}.png"), mask, depth=8)
    (root / "board.json").write_text(json.dumps(observations))
    artwork(root / "original.png")
    for name in PARTS[:2]:
        scene.objects[name].hide_render = True
    for index, pose in enumerate(VIEWS):
        place(*pose)
        render_color(root / "original.png", root / f"paint{index}.png")
    # Possible new poses of the calibrated turntable. Do not generate any
    # corresponding image until the baker chooses a view.
    candidates = {}
    for azimuth in range(-180, 180, 30):
        place(azimuth, .32)
        candidates[str(azimuth)] = np.asarray(cam.matrix_world.inverted())[:3].tolist()
    (root / "candidates.json").write_text(json.dumps(candidates))


def assemble(parts):
    spec = template()
    objects = {obj["name"]: obj for obj in spec["objects"]}
    for name, part in parts.items():
        objects[name].update({key: part[key] for key in ("location", "params")})
        objects[name]["params"]["segments"] = 96
    base, shade = objects["Base"], objects["Shade"]
    collider = spec["runtime"]["nodes"][0]["components"]["game:collider"]
    collider.update(radius_m=base["params"]["radius"], height_m=base["params"]["depth"])
    # Design constraints, not observations of internal mechanisms: hinge on
    # the central post, socket two-thirds of a half-depth above shade center.
    x, y, z = shade["location"]
    objects["Hinge"]["location"] = [*base["location"][:2], z]
    objects["BulbSocket"]["location"] = [x, y, z + shade["params"]["depth"]/3]
    return spec


def reconstruct(client, root):
    views = json.loads((root / "board.json").read_text())
    fit, _ = client.tool("blinder_fit_board", {"views": views, "resolution": [1024, 1024]})
    print("Lens px, RMS px:", fit["focal_px"], fit["rms_px"])
    assert len(fit["views"]) == 3
    parts = {}
    for name in PARTS:
        masks = [{"mask": str(root / f"{name}{v['name']}.png"), "projection": v["projection"]}
                 for v in fit["views"]]
        parts[name], _ = client.tool("blinder_fit_profile", {
            "views": masks, "kind": "cone" if name == "Shade" else "cylinder",
        })
        print(name, parts[name])
    invalid = client.call("tools/call", {"name": "blinder_fit_profile",
                          "arguments": {"views": [masks[0], masks[0]], "kind": "cylinder"}})
    assert invalid["result"]["isError"]
    (root / "measurements.json").write_text(json.dumps({"calibration": fit, "parts": parts}, indent=2))
    return assemble(parts)


def check(binary, root, consumers):
    from agent_e2e_test import McpClient
    # All dimensions differ from the template but keep total height at 42 cm.
    truth = assemble({
        "Base": {"location": [0, 0, .014], "params": {"radius": .105, "depth": .028}},
        "Stand": {"location": [0, 0, .19], "params": {"radius": .010, "depth": .324}},
        "Shade": {"location": [.084, 0, .352], "params": {"radius1": .084, "radius2": .043, "depth": .136}},
    })
    (root / "truth.blinder.json").write_text(json.dumps(truth))
    code = (f"import runpy, pathlib; runpy.run_path({str(Path(__file__).resolve())!r})"
            f"['capture'](pathlib.Path({str(root)!r}))")
    subprocess.run([binary, "--python-exit-code", "1", "--python-expr", code],
                   check=True, timeout=120, stdout=subprocess.DEVNULL)
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        fitted = reconstruct(client, root)
        (root / "lamp.blinder.json").write_text(json.dumps(fitted, indent=2))
        for label, spec in (("control", template()), ("fitted", fitted)):
            client.tool("blinder_compile_scene", {"clear": True, "spec": spec})
            out, _ = client.tool("blinder_project_silhouette", {
                "targets": list(PARTS), "projection": json.loads((root / "held.json").read_text()),
                "resolution": [1024, 1024], "output": str(root / f"{label}.png"),
                "reference_path": str(root / "held.png"),
            })
            iou = out["metrics"]["silhouette_iou"]
            extrema = out["metrics"]["landmarks"]["median_px"]
            print(label, "held-out IoU, median extrema error px:", iou, extrema)
            if label == "control":
                assert iou < .9
            else:
                assert iou >= .95 and extrema <= 2
        fit = json.loads((root / "measurements.json").read_text())["calibration"]
        # Fit the unseen pose from the board alone, not the lamp silhouette
        # or the renderer's extrinsics. Keep the three-view lens fixed.
        pose, _ = client.tool("blinder_pose_board", {
            "view": json.loads((root / "held-board.json").read_text()),
            "intrinsics": {"fx": fit["focal_px"], "fy": fit["focal_px"], "cx": 512, "cy": 512},
        })
        projected, _ = client.tool("blinder_project_silhouette", {
            "targets": list(PARTS), "projection": pose["projection"], "resolution": [1024, 1024],
            "output": str(root / "posed.png"), "reference_path": str(root / "held.png"),
        })
        metrics = projected["metrics"]
        print("New board pose RMS, lamp IoU, extrema px:", pose["rms_px"], metrics["silhouette_iou"],
              metrics["landmarks"]["median_px"])
        assert pose["rms_px"] < .5 and metrics["silhouette_iou"] >= .95 and metrics["landmarks"]["median_px"] <= 2
        views = fit["views"]
        first = views[0]
        probe, _ = client.tool("blinder_probe_pixels", {"projection": first["projection"],
                               "pixels": [[568.5, 355.5], [469.5, 514.5], [466.5, 744.5], [10, 10]]})
        assert [hit and hit["id"] for hit in probe["hits"]] == ["lamp.head", "lamp.stand", "lamp.base", None]
        assert probe["hits"][0]["recipe"]["kind"] == "cone"
        assert probe["hits"][0]["material"] == "Enamel"
        for obj, expected in zip(fitted["objects"], truth["objects"]):
            assert math.dist(obj["location"], expected["location"]) < .001, obj
            for key, value in expected.get("params", {}).items():
                assert abs(obj["params"][key] - value) < .001, obj
        client.tool("blinder_publish_asset", {"profile": "gltf_game", "required": ["animation"],
                                              "output_dir": str(root / "recovered")})
        observations = [{"projection": v["projection"], "image": str(root / f"paint{v['name']}.png"),
                         "mask": str(root / f"Shade{v['name']}.png")} for v in views]
        candidates = []
        for name, rows in json.loads((root / "candidates.json").read_text()).items():
            projection = [[sign * fit["focal_px"] * x - 512*z for x, z in zip(row, rows[2])]
                          for row, sign in zip(rows, (1, -1))] + [[-z for z in rows[2]]]
            candidates.append({"name": name, "projection": projection, "resolution": [1024, 1024]})
        request = {"target": "Shade", "resolution": 512, "views": observations}
        projected, _ = client.tool("blinder_project_reference", {
            **request, "output_dir": str(root / "atlas"), "candidates": candidates})
        print("Shade texel coverage:", projected["coverage"])
        assert .7 < projected["coverage"] < .85  # The underside is never observed.

        def finish(observation, directory):
            return client.tool("blinder_compose_surface", {
                "resolution": 512, "output_dir": str(root / directory),
                "layers": [{"base_color": [.008, .04, .07]}, {"mask": observation["paths"]["observed"],
                            "base_color": observation["paths"]["color"]}],
            })[0]

        finish(projected, "first")
        choice = projected["candidates"][0]
        print("Selected camera:", choice)
        followup = (f"import runpy, pathlib; runpy.run_path({str(Path(__file__).resolve())!r})"
                    f"['capture'](pathlib.Path({str(root)!r}), next_view={int(choice['name'])})")
        subprocess.run([binary, "--python-exit-code", "1", "--python-expr", followup],
                       check=True, timeout=60, stdout=subprocess.DEVNULL)
        camera = next(v for v in candidates if v["name"] == choice["name"])
        observations.append({"projection": camera["projection"], "image": str(root / "followup.png")})
        updated, _ = client.tool("blinder_project_reference", {**request, "output_dir": str(root / "additional")})
        print("Follow-up coverage:", updated["coverage"])
        assert updated["observed"] - projected["observed"] == choice["potential_texels"] > 1000
        surface = finish(updated, "finish")
        fitted["materials"]["Paint"] = {"pbr": {"base_color_image": surface["files"]["base_color"],
                                                 "roughness": .42}}
        next(obj for obj in fitted["objects"] if obj["name"] == "Shade")["material"] = "Paint"
        (root / "painted.blinder.json").write_text(json.dumps(fitted, indent=2))
        client.tool("blinder_compile_scene", {"clear": True, "spec": fitted})
        client.tool("blinder_publish_asset", {"profile": "gltf_game", "required": ["animation"],
                                              "output_dir": str(root / "painted")})
    finally:
        client.close()
    replay = (f"import runpy, pathlib; runpy.run_path({str(Path(__file__).resolve())!r})"
              f"['capture'](pathlib.Path({str(root)!r}), replay=True)")
    result = subprocess.check_output([binary, "--python-exit-code", "1", "--python-expr", replay],
                                     text=True, timeout=60)
    print(next(line for line in result.splitlines() if line.startswith("Held-out shade")))
    if consumers:
        subprocess.run(["node", HERE / "consumers/reference_lamp.mjs", root / "recovered/asset.glb",
                        root / "painted/asset.glb", surface["files"]["base_color"]], check=True)


def compare_engine(root):
    from blinder.render import _load_rgba
    import numpy as np

    reference, start, middle, end = [
        _load_rgba(str(root / name), linear=True)[..., :3]
        for name in ("reprojected.png", "engine0.png", "engine1.png", "engine2.png")
    ]
    actual, expected = [np.max(image, axis=2) > .02 for image in (start, reference)]
    overlap = actual & expected
    iou = overlap.sum() / (actual | expected).sum()
    error = abs(reference[overlap] - start[overlap]).mean()
    # Keep the silhouette fixed and mirror the colors within its bounds.
    cols = np.nonzero(expected)[1]
    mirror = np.roll(reference[:, ::-1], int(cols.min() + cols.max() + 1) - reference.shape[1], axis=1)
    control = abs(mirror[overlap] - start[overlap]).mean()
    print("Godot vs Cycles shade: IoU, overlap linear RGB MAE, mirror control:", iou, error, control)
    assert overlap.sum() > 30000 and iou > .97 and error < .02 and error < control * .25
    for a, b in ((start, middle), (middle, end)):
        assert abs(a - b).mean() > .001


def play_engine(binary, godot, root):
    with tempfile.TemporaryDirectory() as tmp:
        (Path(tmp) / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Shade"\n')
        result = subprocess.run([
            godot, "--path", tmp, "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy",
            "--quit-after", "60", "--script", HERE / "consumers/reference_lamp.gd", "--", root,
            *map(str, VIEWS[-1]),
        ], text=True, capture_output=True, timeout=45)
        assert not result.returncode and "ERROR:" not in result.stderr and "PASS:" in result.stdout, result
    code = (f"import runpy, pathlib; runpy.run_path({str(Path(__file__).resolve())!r})"
            f"['compare_engine'](pathlib.Path({str(root)!r}))")
    subprocess.run([binary, "--python-exit-code", "1", "--python-expr", code], check=True, timeout=30)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--godot")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        folder = args.output.resolve() if args.output else Path(temporary)
        folder.mkdir(exist_ok=True, parents=True)
        check(args.binary, folder, args.consumers)
        if args.godot:
            play_engine(args.binary, args.godot, folder)
