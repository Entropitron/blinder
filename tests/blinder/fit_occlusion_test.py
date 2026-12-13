#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Held-out chassis fit from noisy fastener observations with one missing cap.

``sonde_test.py`` triangulates clean rendered centroids. This check adds a
fixed sub-pixel shift, drops ``front.left.high`` from one near camera, and
withholds a higher front view. Far-side caps stay hidden, as on the jig.
The rebuilt mesh is scored in the unseen view through MCP, without aligning
the silhouette.
"""

import json
import math
from pathlib import Path
from statistics import median
import sys
import tempfile

from agent_e2e_test import McpClient
from gltf_core_test import reject
from leather_test import decode_png

TRUTH = (391, 251, 227)
BASELINE_M = 0.363
RESOLUTION = 1024
FOCAL = 1536.0
CENTER = RESOLUTION / 2
# Fixed shifts, all well inside the 3 px inlier threshold. Not a random draw.
SHIFTS = (
    (0.42, -0.18), (-0.33, 0.47), (0.15, 0.36), (-0.51, -0.27),
    (0.28, -0.44), (-0.19, 0.22), (0.37, 0.11), (-0.08, -0.49),
)


def fastener_centers(width, depth, height):
    """Outer cap centers in scene metres. Matches ``sonde.dimensions``."""
    points = {}
    for face, sign in (("front", 1), ("rear", -1)):
        panel_z = sign * (depth / 2 + 4)
        for side, panel_x in (("left", 14 - width / 2), ("right", width / 2 - 14)):
            for level, panel_y in (("low", 28), ("high", height)):
                points[f"{face}.{side}.{level}"] = (
                    panel_x / 1000, -panel_z / 1000, panel_y / 1000,
                )
    return points


def look_at(azimuth, rise):
    """Pinhole aimed at the chassis, Blender-style: camera looks down -Z, Y up."""
    angle = math.radians(azimuth)
    target = (0.0, 0.0, 0.127)
    eye = (math.sin(angle) * 0.82, -math.cos(angle) * 0.82, target[2] + rise)
    forward = tuple(target[i] - eye[i] for i in range(3))
    length = math.sqrt(sum(v * v for v in forward))
    forward = tuple(v / length for v in forward)
    right = (forward[1], -forward[0], 0.0)
    span = math.hypot(*right[:2])
    right = (right[0] / span, right[1] / span, 0.0)
    up = (
        right[1] * forward[2] - right[2] * forward[1],
        right[2] * forward[0] - right[0] * forward[2],
        right[0] * forward[1] - right[1] * forward[0],
    )
    back = tuple(-v for v in forward)
    rows = (right, up, back)
    translation = tuple(-sum(row[k] * eye[k] for k in range(3)) for row in rows)
    extrinsic = [list(row) + [shift] for row, shift in zip(rows, translation)]
    intrinsic = ((FOCAL, 0.0, -CENTER), (0.0, -FOCAL, -CENTER), (0.0, 0.0, -1.0))
    return [[sum(weight * extrinsic[i][col] for i, weight in enumerate(weights))
             for col in range(4)] for weights in intrinsic]


def project(matrix, xyz):
    hom = [sum(matrix[row][col] * value for col, value in enumerate((*xyz, 1.0)))
           for row in range(3)]
    return (hom[0] / hom[2], hom[1] / hom[2]), hom[2]


def observe(name, matrix, visible, points):
    pixels = {}
    for label in visible:
        uv, depth = project(matrix, points[label])
        assert depth > 0 and 0 < uv[0] < RESOLUTION and 0 < uv[1] < RESOLUTION, (name, label, uv, depth)
        shift = SHIFTS[shift_index(name, label)]
        pixels[label] = [uv[0] + shift[0], uv[1] + shift[1]]
    return {"name": name, "projection": matrix, "pixels": pixels}


def shift_index(view, label):
    return (sum(map(ord, view + label)) + len(label)) % len(SHIFTS)


def silhouette(client, root, spec, stem, projection, reference=None):
    path = root / f"{stem}.blinder.json"
    path.write_text(json.dumps(spec))
    client.tool("blinder_load_scene", {"filepath": str(path)})
    arguments = {
        "targets": [obj["name"] for obj in spec["objects"]],
        "projection": projection,
        "resolution": [RESOLUTION, RESOLUTION],
        "output": str(root / f"{stem}.png"),
    }
    if reference:
        arguments["reference_path"] = str(reference)
    result, _ = client.tool("blinder_project_silhouette", arguments)
    return result


def check_usd_skin(client, root):
    # A square turns through 90 degrees. A mesh-local blend channel is
    # second in animation order, and the mesh inherits its skeleton.
    source = """#usda 1.0
(
    metersPerUnit = 1
    upAxis = "Z"
)
def SkelRoot "Rig" (prepend apiSchemas = ["SkelBindingAPI"]) {
    rel skel:skeleton = </Rig/Bones>
    def Skeleton "Bones" (prepend apiSchemas = ["SkelBindingAPI"]) {
        double3 xformOp:translate = (10, 10, 0)
        uniform token[] xformOpOrder = ["xformOp:translate"]
        uniform token[] joints = ["Pivot"]
        uniform matrix4d[] bindTransforms = [( (1,0,0,0), (0,1,0,0), (0,0,1,0), (0,0,0,1) )]
        uniform matrix4d[] restTransforms = [( (1,0,0,0), (0,1,0,0), (0,0,1,0), (0,0,0,1) )]
        rel skel:animationSource = </Rig/Turn>
    }
    def SkelAnimation "Turn" {
        uniform token[] joints = ["Pivot"]
        float3[] translations = [(0,0,0)]
        half3[] scales = [(1,1,1)]
        quatf[] rotations.timeSamples = {0: [(1,0,0,0)], 1: [(0.70710678,0,0,0.70710678)]}
        uniform token[] blendShapes = ["Unused", "Push"]
        float[] blendShapeWeights.timeSamples = {0: [0,0], 1: [0,1]}
    }
    def Mesh "Panel" (prepend apiSchemas = ["SkelBindingAPI"]) {
        uniform token subdivisionScheme = "none"
        point3f[] points = [(-2,-2,0),(2,-2,0),(2,2,0),(-2,2,0)]
        int[] faceVertexCounts = [4]
        int[] faceVertexIndices = [0,1,2,3]
        int[] primvars:skel:jointIndices = [0,0,0,0] (interpolation = "vertex")
        float[] primvars:skel:jointWeights = [1,1,1,1] (interpolation = "vertex")
        matrix4d primvars:skel:geomBindTransform = ( (1,0,0,0), (0,1,0,0), (0,0,1,0), (2,0,0,1) )
        uniform token[] skel:blendShapes = ["Push"]
        rel skel:blendShapeTargets = [</Rig/Push>]
    }
    def BlendShape "Push" {
        uniform vector3f[] offsets = [(4,0,0),(4,0,0),(4,0,0),(4,0,0)]
    }
}
"""
    rig = root / "turn.usda"
    rig.write_text(source)
    request = {"usd_path": str(rig), "resolution": [20, 20],
               "projection": [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 0, 1]]}
    for t in (0, .5, 1):
        output = root / f"turn-{t}.png"
        client.tool("blinder_project_silhouette", dict(request, output=str(output), usd_time_code=t))
        rows = decode_png(output)[-1]
        angle = math.pi * t / 2
        c, s = math.cos(angle), math.sin(angle)
        expected = set()
        for y in range(20):
            for x in range(20):
                u, v = x - 9.5, y - 9.5
                if abs(c * u + s * v - (2 + 4 * t)) < 2 and abs(c * v - s * u) < 2:
                    expected.add((x, y))
        actual = {(x, y) for y, row in enumerate(rows) for x, value in enumerate(row) if value}
        assert actual == expected, (t, actual, expected)
    probe = {"filepath": str(rig), "prim_path": "/Rig/Panel", "vertices": [2, 0, 2], "time_codes": [1, .5, 0, .5]}
    result = client.tool("blinder_sample_usd_vertices", probe)[0]
    assert result["space"] == "gltf_world" and result["unit"] == "m" and result["up_axis"] == "Y"
    for t, row in zip(probe["time_codes"], result["positions"], strict=True):
        c, s = math.cos(math.pi * t / 2), math.sin(math.pi * t / 2)
        for d, point in zip((2, -2, 2), row, strict=True):
            x = d + 2 + 4 * t
            assert math.dist(point, [10 + c * x - s * d, 0, -(10 + s * x + c * d)]) < 1e-5, point
    for change in ({"prim_path": "/Rig/Bones"}, {"prim_path": "Panel"}, {"vertices": [4]},
                   {"time_codes": list(range(256)), "vertices": [0] * 65}):
        reject(client, "sample_usd_vertices", **dict(probe, **change))
    # Replace the binding, not the source action. Use a different clock,
    # reverse the turn and combine a blend shape with nonuniform scale.
    action = "/Rig/Bones/Reverse"
    destination = root / "reverse.usda"
    take = {"animation_path": action, "skeleton_path": "/Rig/Bones"}
    endpoint = {"animation_path": action, "time": 3.5, "joint": "Pivot", "translation": [2, 0, 0],
                "rotation_xyzw": [0, 0, -math.sqrt(.5), math.sqrt(.5)], "scale": [1.5, 1, 1]}
    edit = {"filepath": str(rig), "output_layer": str(destination), "new_takes": [take],
            "edits": [endpoint, {"animation_path": action, "time": 3.5, "blend_shape": "Push", "weight": .5}]}
    reject(client, "edit_usd_motion", **edit)  # no playback range on the input
    edit["time_range"] = [-.5, 3.5]
    reject(client, "edit_usd_motion", **dict(edit, new_takes=[take, take]))
    reject(client, "edit_usd_motion", **dict(edit, edits=[dict(endpoint, joint="Missing")]))
    assert not destination.exists()
    report = client.tool("blinder_edit_usd_motion", edit)[0]
    assert report["new_bindings"] == {"/Rig/Bones": action}
    channels = client.tool("blinder_sample_usd_motion", {
        "filepath": str(destination), "animation_path": action, "time_codes": [1.5],
    })[0]
    midpoint, = channels["samples"]
    assert channels["joints"] == ["Pivot"] and channels["blend_shapes"] == ["Push"]
    assert midpoint["translation"] == [[1, 0, 0]] and midpoint["scale"] == [[1.25, 1, 1]]
    assert midpoint["weight"] == [.25]
    assert math.dist(midpoint["rotation_xyzw"][0], [0, 0, -math.sin(math.pi/8), math.cos(math.pi/8)]) < 1e-6
    times = [-.5, .5, 1.5, 2.5, 3.5]
    poses = client.tool("blinder_sample_usd_vertices", dict(probe, filepath=str(destination), time_codes=times))[0]
    for t, row in zip(times, poses["positions"], strict=True):
        f = (t + .5) / 4
        c, s = math.cos(-math.pi * f / 2), math.sin(-math.pi * f / 2)
        for d, point in zip((2, -2, 2), row, strict=True):
            x = (d + 2 + 2 * f) * (1 + .5 * f)
            expected = [10 + 2 * f + c * x - s * d, 0, -(10 + s * x + c * d)]
            assert math.dist(point, expected) < 1e-5, (t, point, expected)
    assert client.tool("blinder_sample_usd_vertices", probe)[0]["positions"] == result["positions"]
    assert rig.read_text() == source
    faults = (source.replace("def SkelRoot", "def Xform"),
              source.replace("</Rig/Bones>", "</Rig/Absent>"),
              source.replace("rel skel:blendShapeTargets = [</Rig/Push>]", ""),
              source.replace("int[] primvars:skel:jointIndices = [0,0,0,0]", "int[] primvars:skel:jointIndices = [0,0,1,0]"))
    for index, fault in enumerate(faults):
        bad = root / f"orphan-{index}.usda"
        bad.write_text(fault)
        output = root / "orphan.png"
        reject(client, "project_silhouette", **dict(request, usd_path=str(bad), output=str(output), usd_time_code=.5))
        assert not output.exists()


def check_usd_projection(client, root):
    # A concave L plus a hole face. Its two instances are 10 cm apart;
    # the second moves in Y. Their coordinates are checked, not just area.
    panel = root / "panel.usda"
    source = """#usda 1.0
(
    metersPerUnit = 0.01
    upAxis = "Z"
)
def Xform "Panel" {
    def Mesh "Face" {
        uniform token subdivisionScheme = "none"
        point3f[] points = [(0,0,0),(6,0,0),(6,2,0),(2,2,0),(2,6,0),(0,6,0),(6,6,0)]
        int[] faceVertexCounts = [6, 4]
        int[] faceVertexIndices = [0,1,2,3,4,5, 3,2,6,4]
        int[] holeIndices = [1]
    }
}
"""
    panel.write_text(source)
    stage = root / "instances.usda"
    stage.write_text("""#usda 1.0
(
    metersPerUnit = 0.01
    upAxis = "Z"
)
def Xform "Root" {
    double3 xformOp:translate = (1,1,0)
    uniform token[] xformOpOrder = ["xformOp:translate"]
    def "Still" (instanceable = true
                 prepend references = @panel.usda@</Panel>) {}
    def "Moving" (instanceable = true
                  prepend references = @panel.usda@</Panel>) {
        double3 xformOp:translate.timeSamples = {0: (10,0,0), 2: (10,8,0)}
        uniform token[] xformOpOrder = ["xformOp:translate"]
    }
    def Sphere "Guide" {
        uniform token purpose = "guide"
    }
    def Cube "Hidden" {
        token visibility = "invisible"
    }
}
""")
    args = {"usd_path": str(stage), "resolution": [20, 16], "projection": [[100, 0, 0, 0],
            [0, 100, 0, 0], [0, 0, 0, 1]], "output": str(root / "not-written.png")}
    reject(client, "project_silhouette", **args, gltf_path=str(root / "gltf_glb.glb"))
    for time, dy in [(0, 0), (.5, 2), (2, 8)]:
        path = root / f"pair-{time}.png"
        result, _ = client.tool("blinder_project_silhouette", dict(args, output=str(path), usd_time_code=time))
        assert result["foreground_pixels"] == 40
        rows = decode_png(path)[-1]
        expected = {(x + dx, y + offset) for dx, offset in [(0, 0), (10, dy)]
                    for x in range(1, 7) for y in range(1, 7) if x <= 2 or y <= 2}
        assert {(x, y) for y, row in enumerate(rows) for x, value in enumerate(row) if value} == expected
    control = dict(args, usd_path=str(panel), output=str(root / "single.png"))
    assert client.tool("blinder_project_silhouette", control)[0]["foreground_pixels"] == 20
    instance = client.tool("blinder_sample_usd_vertices", {
        "filepath": str(stage), "prim_path": "/Root/Moving/Face", "vertices": [0], "time_codes": [.5],
    })[0]
    assert math.dist(instance["positions"][0][0], [.11, 0, -.03]) < 1e-7
    cache = root / "points.usda"
    cache.write_text("""#usda 1.0
(
    metersPerUnit = 0.001
    upAxis = "Y"
)
def Mesh "Cache" {
    uniform token subdivisionScheme = "none"
    int[] faceVertexCounts = [4]
    int[] faceVertexIndices = [0,1,2,3]
    point3f[] points.timeSamples = {
        10: [(0,0,0),(40,0,0),(40,0,-60),(0,0,-60)],
        12: [(0,0,0),(80,0,0),(80,0,-60),(0,0,-60)]
    }
}
""")
    reject(client, "project_silhouette", **dict(args, usd_path=str(cache)))
    for time, expected in [(10, 24), (10.5, 30), (12, 48)]:
        request = dict(args, usd_path=str(cache), usd_time_code=time, output=str(root / f"cache-{time}.png"))
        assert client.tool("blinder_project_silhouette", request)[0]["foreground_pixels"] == expected
    faults = (source.replace('"none"', '"catmullClark"'), source.replace("3,2,6,4", "3,2,7,4"),
              source + 'def Sphere "Extra" {}', source + 'def "Missing" (references = @missing.usda@</A>) {}')
    for i, broken in enumerate(faults):
        bad = root / f"fault-{i}.usda"
        bad.write_text(broken)
        reject(client, "project_silhouette", **dict(args, usd_path=str(bad)))
        assert not Path(args["output"]).exists()


def check(binary, root):
    kit = Path(binary).resolve().parent / "agent-kit"
    if not (kit / "sonde.py").is_file():
        kit = Path(__file__).resolve().parents[2] / "scripts/blinder_agent_kit"
    sys.path.insert(0, str(kit))
    import sonde

    points = fastener_centers(*TRUTH)
    # Near face only, plus one cap missing from frontB. Rear cameras never see
    # the front, and the held-out camera is not passed to the fitter.
    front = [name for name in points if name.startswith("front.")]
    rear = [name for name in points if name.startswith("rear.")]
    posed = (
        ("frontA", -35, 0.05, front),
        ("frontB", 6, 0.11, [name for name in front if name != "front.left.high"]),
        ("frontC", 41, 0.07, front),
        ("rearA", 156, 0.09, rear),
        ("rearB", 204, 0.06, rear),
    )
    views = [observe(name, look_at(azimuth, rise), visible, points)
             for name, azimuth, rise, visible in posed]
    assert "front.left.high" not in views[1]["pixels"]
    held = look_at(58, 0.34)
    for label, xyz in points.items():
        uv, depth = project(held, xyz)
        assert depth > 0 and 0 < uv[0] < RESOLUTION and 0 < uv[1] < RESOLUTION, (label, uv)

    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        report, _ = client.tool("blinder_triangulate_landmarks", {
            "views": views, "sigma_px": 0.45,
            "measurement": {"between": ["front.left.low", "front.right.low"],
                            "meters": BASELINE_M, "sigma_meters": 0.0002},
        })
        assert report["unresolved"] == {}, report["unresolved"]
        assert len(report["points"]) == 8
        assert len(report["points"]["front.left.high"]["observations"]) == 2
        assert "frontB" not in report["points"]["front.left.high"]["observations"]
        training = [item["error_px"] for point in report["points"].values()
                    for item in point["observations"].values()]
        mean_training = sum(training) / len(training)
        assert mean_training > 0.1, training
        assert max(training) < 1.5, training
        size = sonde.dimensions(report)
        print("occlusion fit mm:", tuple(round(v, 3) for v in size),
              "scale:", report["scale"]["meters_per_unit"],
              "mean training px:", round(mean_training, 4))
        assert max(abs(a - b) for a, b in zip(size, TRUTH)) < 0.5, size

        holdout_errors = []
        for label, xyz in points.items():
            predicted, depth = project(held, report["points"][label]["xyz"])
            assert depth > 0
            truth, _ = project(held, xyz)
            holdout_errors.append(math.dist(predicted, truth))
        print("held-out reprojection px median/max:",
              round(median(holdout_errors), 4), round(max(holdout_errors), 4))
        assert median(holdout_errors) <= 1
        assert max(holdout_errors) < 1, holdout_errors

        truth_mesh = sonde.recipe(*TRUTH)
        reference = silhouette(client, root, truth_mesh, "truth", held)
        assert reference["foreground_pixels"] > 20000
        fitted = silhouette(client, root, sonde.recipe(*size), "fitted", held,
                            reference["output"])
        deliveries = {"gltf_glb": "glb", "gltf_draco": "glb", "usd_ascii": "usda",
                      "usd_standard": "usdc", "usd_arkit": "usdz"}
        for profile, suffix in deliveries.items():
            client.tool("blinder_export_asset", {"filepath": str(root / f"{profile}.{suffix}"),
                                                "profile": profile, "qa_enabled": False})
        control = silhouette(client, root, sonde.recipe(), "control", held,
                             reference["output"])
        fitted_iou = fitted["metrics"]["silhouette_iou"]
        control_iou = control["metrics"]["silhouette_iou"]
        fitted_extrema = fitted["metrics"]["landmarks"]["median_px"]
        print("held-out IoU fitted/control:", fitted_iou, control_iou,
              "fitted median extrema px:", fitted_extrema)
        assert fitted_iou >= 0.99, fitted_iou
        assert fitted_extrema <= 2, fitted_extrema
        assert control_iou < 0.95, control_iou
        # Keep the wrong-sized control live to catch accidentally scoring
        # working meshes instead of the geometry decoded from the file.
        for profile, suffix in deliveries.items():
            source = "gltf_path" if suffix == "glb" else "usd_path"
            result, _ = client.tool("blinder_project_silhouette", {
                source: str(root / f"{profile}.{suffix}"), "projection": held,
                "resolution": [RESOLUTION, RESOLUTION], "output": str(root / f"{profile}.png"),
                "reference_path": reference["output"],
            })
            metrics = result["metrics"]
            print(profile, "held-out IoU:", metrics["silhouette_iou"], "median px:", metrics["landmarks"]["median_px"])
            assert metrics["silhouette_iou"] >= .99 and metrics["landmarks"]["median_px"] <= 2, metrics
        check_usd_projection(client, root)
        check_usd_skin(client, root)
    finally:
        client.close()


if __name__ == "__main__":
    binary = str(Path(sys.argv[1]).resolve())
    with tempfile.TemporaryDirectory() as tmp:
        check(binary, Path(tmp))
