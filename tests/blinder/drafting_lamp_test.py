#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Exercise a multi-joint mechanism with spring stretch and an animated light socket."""

import argparse
import hashlib
import json
import math
from pathlib import Path
import struct
import subprocess
import sys
import tempfile

from agent_e2e_test import McpClient


HERE = Path(__file__).resolve().parent
GENERATOR = HERE.parents[1] / "scripts/blinder_agent_kit/drafting_lamp.py"
CLIPS = [{"name": "Reach", "frame_start": 1, "frame_end": 25},
         {"name": "Return", "frame_start": 25, "frame_end": 49}]


def publish(binary, root, *, installed=False):
    generator = Path(binary).resolve().parent / "agent-kit/drafting_lamp.py" if installed else GENERATOR
    recipe = root / "kestrel.blinder.json"
    with recipe.open("wb") as f:
        subprocess.run([sys.executable, generator], stdout=f, check=True)
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_load_scene", {"filepath": str(recipe)})
        check_wrist(client)
        args = {"profile": "gltf_game", "clips": CLIPS}
        for invalid in ({"profile": "usd_ascii"}, {"clips": CLIPS * 2},
                        {"clips": [dict(CLIPS[0], frame_start=0)]}, {"options": {"export_animations": False}}):
            plan, _ = client.tool("blinder_plan_delivery", {**args, **invalid})
            assert plan["blocked"], invalid
        plan, _ = client.tool("blinder_plan_delivery", {"profile": "gltf_glb", "batch_rigid": True})
        assert "Rigid batching requires gltf_game" in plan["blocked"]
        report, _ = client.tool("blinder_publish_asset", {
            **args, "output_dir": str(root / "game"),
            "budgets": {"max_triangles": 12000, "max_visible_triangles": 12000, "max_draws": 18},
        })
        geometry = report["realtime"]["geometry"]
        assert geometry["triangles"] == geometry["visible_triangles"] > 0, geometry
        print(f"Geometry: {geometry['triangles']} triangles, {geometry['draws']} draws")
        inventory, _ = client.tool("blinder_inspect_gltf", {"filepath": str(root / "game/asset.glb")})
        assert [(c["name"], c["channels"]) for c in inventory["clips"]] == [("Reach", 6), ("Return", 6)]
        mobile = {**args, "batch_rigid": True, "output_dir": str(root / "mobile")}
        limits = {"max_triangles": 12000, "max_visible_triangles": 12000, "max_draws": 4,
                  "max_resident_bytes": 16 * 1024 * 1024, "max_joints": 6, "max_mesh_nodes": 1, "max_influences": 1}
        rejected = client.call("tools/call", {
            "name": "blinder_publish_asset", "arguments": {**mobile, "budgets": dict(limits, max_draws=3)},
        })["result"]
        assert rejected["isError"] and "over_budget" in rejected["content"][0]["text"]
        assert not (root / "mobile").exists()
        compact, _ = client.tool("blinder_publish_asset", {**mobile, "budgets": limits})
        assert compact["batch"]["primitives_before"] == geometry["draws"] == 18
        assert compact["batch"]["primitives_after"] == compact["realtime"]["geometry"]["draws"] == 4
        assert compact["realtime"]["geometry"]["visible_triangles"] == geometry["triangles"]
        assert compact["runtime"]["bindings"] == report["runtime"]["bindings"]
        verified, _ = client.tool("blinder_verify_runtime", {"filepath": str(root / "mobile/asset.glb")})
        assert verified["ok"]
        client.tool("blinder_publish_asset", {
            "profile": "usd_arkit", "options": {"export_animation": True},
            "required": ["animation"], "output_dir": str(root / "usd"),
        })
        check_revision(client)
    finally:
        client.close()


def check_revision(client):
    """An interrupted second track cannot leave an action or metadata half-replaced."""
    result, _ = client.tool("blinder_run_python", {"code": """
from blinder import scene_ir, animation
scene = blinder.context.scene
scene.frame_set(17)
objects = blinder.data.objects
def snapshot():
    return (scene.frame_current, len(blinder.data.actions), len(objects),
            [objects[n].animation_data.action.as_pointer() for n in ('Wrist','Swivel','Elbow')],
            objects['Wrist'].data.as_pointer(), blinder.data.materials['Lagoon'].as_pointer(),
            tuple(objects['Emitter'].matrix_world.translation), scene_ir.live_runtime_metadata())

track = {'keyframes': [{'frame':1, 'rotation_degrees':[0,0,0]}, {'frame':49, 'rotation_degrees':[0,30,0]}]}
edit = dict(tracks={'Wrist':track, 'Swivel':track}, components={'kestrel':{'game:clip':{'mode':'inspection'}}})
before = snapshot()
preview = scene_ir.revise_motion(**edit, preview=True)
assert before == snapshot()
original = animation.set_keyframes
calls = []
class Interrupted(BaseException):
    pass
def interrupt(*args, **kwargs):
    original(*args, **kwargs)
    calls.append(True)
    if len(calls) == 2:
        raise Interrupted
try:
    animation.set_keyframes = interrupt
    scene_ir.revise_motion(**edit, expected_revision=preview['before'])
    raise AssertionError('Expected interruption')
except Interrupted:
    assert before == snapshot()
finally:
    animation.set_keyframes = original
accepted = scene_ir.revise_motion(**edit, expected_revision=preview['before'])
after = snapshot()
assert accepted['revision'] == preview['revision'] and after[:3] == before[:3]
assert after[3][0] != before[3][0] and after[3][1] != before[3][1] and after[3][2] == before[3][2]
assert after[4:6] == before[4:6] and after[6] != before[6] and after[7] != before[7]
result = True
"""})
    assert result["ok"] and result["result"], result


def expected(frame):
    """Forward kinematics in the consumer's Y-up metre coordinates."""
    reach = (1 - math.cos(math.tau * (frame - 1) / 48)) / 2
    yaw = math.radians(18 * reach)
    angles = (-32 + 24 * reach, 53 + 29 * reach, -49 + 39 * reach)
    x, y = 0, .062
    points = {}
    for name, length, angle in zip(("Elbow", "Wrist", "Emitter"), (.232, .216, -.075), angles):
        x += length * math.sin(math.radians(angle))
        y += length * math.cos(math.radians(angle))
        points[name] = [x * math.cos(yaw), y, -x * math.sin(yaw)]
    return points


def check_wrist(client):
    """Compare a point on the enamel, not a pivot, against the physical linkage."""
    def marker(frame):
        x, z, neg_y = expected(frame)["Wrist"]
        reach = (1 - math.cos(math.tau * (frame - 1) / 48)) / 2
        yaw, tilt = math.radians(18 * reach), math.radians(-49 + 39 * reach)
        # A point 10 mm along the casing and 48 mm below the wrist axle.
        dx = .010 * math.cos(tilt) - .048 * math.sin(tilt)
        return [x + dx * math.cos(yaw) + .083 * math.sin(yaw),
                -neg_y + dx * math.sin(yaw) - .083 * math.cos(yaw),
                z - .010 * math.sin(tilt) - .048 * math.cos(tilt)]

    x, _, z = marker(1)
    view = {"projection": [[1000, 0, 0, 256], [0, 0, -1000, 512], [0, 0, 0, 1]], "direction": [0, 1, 0]}
    probe, _ = client.tool("blinder_probe_pixels", {**view, "pixels": [[256 + 1000*x, 512 - 1000*z]]})
    hit, = probe["hits"]
    assert hit["id"] == "kestrel.wrist" and hit["material"] == "Lagoon", hit
    track, _ = client.tool("blinder_track_anchors", {**view, "anchors": [hit["anchor"]], "frames": list(range(1, 50))})
    assert len(track["samples"]) == 49
    for frame, sample in enumerate(track["samples"], 1):
        point, = sample["points"]
        assert point["status"] == "ok" and point["visibility"] == "visible", sample
        assert math.dist(point["location"], marker(frame)) < 1e-6, sample
        assert math.dist(point["uv"], hit["uv"]) < 1e-6, sample


def check(binary, root, consumers=False, godot=None):
    # Report world positions, not raw key values: a broken parent offset or an
    # independently retimed coil should fail even when every channel exists.
    script = """
import json, sys
from pxr import Usd, UsdGeom, Gf
stage = Usd.Stage.Open(sys.argv[-1])
assert stage.GetStartTimeCode() == 1 and stage.GetEndTimeCode() == 49
prims = {p.GetName(): p for p in stage.Traverse()}
for frame in range(1, 50):
    cache = UsdGeom.XformCache(Usd.TimeCode(frame))
    def at(name, height=0):
        matrix = cache.GetLocalToWorldTransform(prims[name])
        # The USD root converts Z-up to Y-up; child geometry is still Z-up.
        return list(matrix.Transform(Gf.Vec3d(0, 0, height)))
    data = {n: at(n) for n in ("Elbow", "Wrist", "Emitter")}
    data.update(anchor=at("Shoulder", .16), tip=at("Tension", .16), frame=frame)
    print("SAMPLE " + json.dumps(data))
"""
    runners = {"USDZ": [binary, "--python-expr", script, "--", root / "usd/asset.usdz"]}
    glb = root / "game/asset.glb"
    mobile = root / "mobile/asset.glb"
    if consumers:
        runners["Three.js"] = ["node", HERE / "consumers/kestrel.mjs", glb]
        runners["Three.js mobile"] = ["node", HERE / "consumers/kestrel.mjs", mobile, glb]
    if godot:
        runners["Godot"] = [godot, "--headless", "--script", HERE / "consumers/kestrel.gd", "--", glb]
        runners["Godot mobile"] = [*runners["Godot"][:-1], mobile]
    for name, command in runners.items():
        output = subprocess.check_output(command, timeout=60, text=True)
        for line in output.splitlines():
            if line.startswith("Compared "):
                print(line)
        samples = [json.loads(line[7:]) for line in output.splitlines() if line.startswith("SAMPLE ")]
        frames = list(range(1, 50)) if name == "USDZ" else [*range(1, 26), *range(25, 50)]
        assert [s["frame"] for s in samples] == frames, output
        errors = []
        for sample in samples:
            for node, target in expected(sample["frame"]).items():
                errors.append(math.dist(sample[node], target))
            errors.append(math.dist(sample["tip"], sample["anchor"]))
        print(f"{name}: {len(samples)} poses, worst pivot/socket/spring error {max(errors)*1000:.6f} mm")
        assert max(errors) < .001, name


def measure(binary, root, godot, renderer):
    """Run each variant in a fresh process to measure allocations and import separately."""
    project = root / "renderer"
    project.mkdir()
    (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Kestrel"\n')
    results = {}
    for variant, draws in (("game", 18), ("mobile", 4)):
        directory = root / variant
        output = subprocess.check_output([
            godot, "--path", project, "--quit-after", "120", "--rendering-method", renderer,
            "--audio-driver", "Dummy", "--resolution", "512x512", "--script",
            HERE / "consumers/kestrel_render.gd", "--", directory / "asset.glb", directory, "--measure-light",
        ], text=True, timeout=60)
        result, = [json.loads(line[7:]) for line in output.splitlines() if line.startswith("RENDER ")]
        assert result["renderer"] == renderer, result
        result["glb_sha256"] = hashlib.sha256((directory / "asset.glb").read_bytes()).hexdigest()
        results[variant] = result
        print(variant, result)
        if renderer == "gl_compatibility":
            assert result["draws"] == [draws, draws], result
            assert result["triangles"] == [11032, 11032], result
        else:
            # Vulkan may batch identical draws and count additional passes.
            assert result["draws"][0] > 0 and result["triangles"][0] >= 11032, result
    script = """
import json
from pathlib import Path
import sys
from blinder.render import _load_rgba
import numpy as np

def read(path):
    img = _load_rgba(str(path), linear=True)
    assert img.shape == (512, 512, 4)
    return img[..., :3]

root = Path(sys.argv[-1])
images = {"variants": {}, "cross_tier_mae": {}}
for folder in ("game", "mobile"):
    first = read(root / folder / "Reach0.png")
    last = read(root / folder / "Return24.png")
    foreground = np.max(abs(first - first[0, 0]), axis=2) > .01
    assert foreground.sum() > 10000
    # Two equally dark variants can agree at the loop seam and with one
    # another. Require a broad response, not just a few specular highlights.
    ambient = read(root / folder / "ambient.png")
    luma = np.array([.2126, .7152, .0722])
    baseline = np.median(ambient[foreground] @ luma)
    lift = np.median((first - ambient)[foreground] @ luma)
    print(folder, "median directional lift", lift, "ambient", baseline)
    drift = np.abs(first - last).sum() / (3 * foreground.sum())
    images["variants"][folder] = {"ambient": float(baseline), "directional_lift": float(lift),
                                  "loop_mae": float(drift)}
for clip in ("Reach", "Return"):
    for sample in (0, 12, 24):
        name = f"{clip}{sample}.png"
        desktop, mobile = [read(root / folder / name) for folder in ("game", "mobile")]
        foreground = np.max(abs(desktop - desktop[0, 0]), axis=2) > .01
        assert foreground.sum() > 10000, name
        error = np.abs(desktop - mobile)
        mae = error.sum() / (3 * foreground.sum())
        print(name, "linear RGB error per foreground pixel", mae)
        images["cross_tier_mae"][name] = float(mae)
(root / "images.json").write_text(json.dumps(images, allow_nan=False))
"""
    subprocess.run([binary, "--python-exit-code", "1", "--python-expr", script, "--", root],
                   check=True, timeout=30)
    images = json.loads((root / "images.json").read_text())
    images["failures"] = image_failures(images)
    return results, images


def image_failures(images):
    """Keep numeric evidence in the device report even when the comparison fails."""
    failures = []
    for variant in ("game", "mobile"):
        row = images["variants"][variant]
        if not (row["ambient"] > 0 and row["directional_lift"] > .1 * row["ambient"]):
            failures.append(f"{variant}: missing direct lighting")
        if not row["loop_mae"] < .005:
            failures.append(f"{variant}: loop lighting or pose changed ({row['loop_mae']})")
    for clip in CLIPS:
        for sample in (0, 12, 24):
            name = f"{clip['name']}{sample}.png"
            mae = images["cross_tier_mae"][name]
            if not mae < .005:
                failures.append(f"{name}: cross-tier error {mae}")
    return failures


def glb_fingerprints(path):
    """Distinguish JSON changes from individual binary streams in this two-chunk fixture."""
    data = path.read_bytes()
    size, kind = struct.unpack_from("<I4s", data, 12)
    assert kind == b"JSON"
    chunk = data[20:20 + size]
    length, kind = struct.unpack_from("<I4s", data, 20 + size)
    blob = memoryview(data)[28 + size:]
    assert kind == b"BIN\0" and len(blob) == length
    views = []
    for view in json.loads(chunk)["bufferViews"]:
        start = view.get("byteOffset", 0)
        views.append(hashlib.sha256(blob[start:start + view["byteLength"]]).hexdigest())
    return {"json_sha256": hashlib.sha256(chunk).hexdigest(), "bin_sha256": hashlib.sha256(blob).hexdigest(),
            "buffer_view_sha256": views}


def hardware_timings(row):
    # Require an explicitly identified discrete or integrated adapter.
    software = ("llvmpipe", "lavapipe", "swiftshader", "softpipe", "software", "microsoft basic render")
    return (row["gpu_adapter"] and bool(row["device"].strip())
            and not any(name in row["device"].lower() for name in software)
            and all(row[key]["samples"] == 50 for key in ("viewport_cpu", "viewport_gpu")))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--installed", action="store_true", help="Use only the generator shipped with the binary")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--godot")
    parser.add_argument("--render", action="store_true", help="Measure Godot draws and compare rendered pixels")
    parser.add_argument("--renderer", choices=["gl_compatibility", "mobile", "forward_plus"], default="gl_compatibility")
    parser.add_argument("--device-report", type=Path, help="Write per-variant measurements and asset hashes to a new file")
    parser.add_argument("--require-hardware", action="store_true", help="Reject software devices and incomplete counters")
    args = parser.parse_args()
    if args.render and not args.godot:
        parser.error("--render requires --godot and a display (Xvfb is sufficient)")
    if not args.render and (args.device_report or args.require_hardware or args.renderer != "gl_compatibility"):
        parser.error("device profiling requires --render")
    with tempfile.TemporaryDirectory() as tmp:
        publish(args.binary, Path(tmp), installed=args.installed)
        check(args.binary, Path(tmp), args.consumers, args.godot)
        if args.render:
            results, images = measure(args.binary, Path(tmp), args.godot, args.renderer)
            complete = (all(map(hardware_timings, results.values()))
                        and results["game"]["device"] == results["mobile"]["device"])
            if args.device_report:
                with open(args.binary, "rb") as binary:
                    digest = hashlib.file_digest(binary, "sha256").hexdigest()
                recipe = (Path(tmp) / "kestrel.blinder.json").read_bytes()
                for variant, row in results.items():
                    row["glb_chunks"] = glb_fingerprints(Path(tmp) / variant / "asset.glb")
                with args.device_report.open("x") as file:
                    json.dump({"schema": "blinder.kestrel-device.v1", "blinder_sha256": digest,
                               "recipe_sha256": hashlib.sha256(recipe).hexdigest(), "images": images,
                               "viewport": [512, 512], "poses": 50, "hardware_timings": complete,
                               "variants": results}, file, indent=2, allow_nan=False)
                    file.write("\n")
            if images["failures"]:
                raise SystemExit("; ".join(images["failures"]))
            if args.require_hardware and not complete:
                raise SystemExit("Hardware evidence requires a physical GPU and 50 valid CPU and GPU samples per variant")
