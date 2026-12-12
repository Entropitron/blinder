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


def template():
    return json.loads((HERE / "fixtures/task_lamp.blinder.json").read_text())


def capture(root):
    import blinder
    from blinder import scene_ir, textures
    from mathutils import Vector
    import numpy as np

    scene_ir.load_scene_ir(str(root / "truth.blinder.json"))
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
    for index, (azimuth, elevation) in enumerate(((-27, .44), (-158, .59), (21, .72), (49, .31))):
        angle = math.radians(azimuth)
        target = Vector((.04, 0, .19))
        cam.location = target + Vector((1.06*math.sin(angle), -1.06*math.cos(angle), elevation))
        cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
        if index == 3:
            for _, _, obj in marks:
                obj.hide_render = True
        blinder.context.view_layer.update()
        path = root / f"view{index}.png"
        scene.render.filepath = str(path)
        blinder.ops.render.render(write_still=True)
        image = textures._read_png(str(path))[..., :3]
        if index == 3:
            f = 1024 * cam.data.lens / cam.data.sensor_width
            matrix = np.array([[f, 0, -512], [0, -f, -512], [0, 0, -1]]) @ np.asarray(cam.matrix_world.inverted())[:3]
            (root / "held.json").write_text(json.dumps(matrix.tolist()))
            textures._write_png(str(root / "held.png"), image.sum(axis=2) >= .5, depth=8)
            break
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
        observations.append({"name": str(index), "board_xy": xy, "pixels": pixels})
        for channel, name in enumerate(PARTS):
            mask = (image[..., channel] >= .5) & (image.sum(axis=2) - image[..., channel] < .15)
            textures._write_png(str(root / f"{name}{index}.png"), mask, depth=8)
    (root / "board.json").write_text(json.dumps(observations))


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
    subprocess.run([binary, "--python-expr", code], check=True, timeout=120, stdout=subprocess.DEVNULL)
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
        first = json.loads((root / "measurements.json").read_text())["calibration"]["views"][0]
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
    finally:
        client.close()
    if consumers:
        subprocess.run(["node", HERE / "consumers/reference_lamp.mjs", root / "recovered/asset.glb"], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("binary")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as temporary:
        folder = args.output.resolve() if args.output else Path(temporary)
        folder.mkdir(exist_ok=True, parents=True)
        check(args.binary, folder, args.consumers)
