#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Load Sable, publish skinned clips and a continuous USD take, and measure the loops.

Walk is in-place. The consumer applies the stride metadata to check world
contacts. The body uses rigid joints; the eyes have two independent shapes.
"""

import argparse
import json
import math
import struct
import subprocess
import sys
import tempfile
from pathlib import Path

from agent_e2e_test import McpClient

HERE = Path(__file__).resolve().parent
GENERATOR = HERE.parents[1] / "scripts/blinder_agent_kit/courier.py"
WALK = (1, 25)
WAVE = (25, 49)
CLIPS = [{"name": "Walk", "frame_start": 1, "frame_end": 25},
         {"name": "Wave", "frame_start": 25, "frame_end": 49}]
HIP_X = 0.072
SOLE = 0.1
WATCH = ("Pelvis", "Spine", "Chest", "Head", "Hip_L", "Knee_L", "Ankle_L", "Ball_L", "Contact_L",
         "Hip_R", "Ankle_R", "Contact_R", "Shoulder_L", "Elbow_L", "Wrist_L", "Shoulder_R", "Wrist_R",
         "Bag", "Parcel", "SocketGrip", "SocketHat", "SocketTag", "Brow_L", "Mouth_L", "Lock")


def rotation(degrees):
    x, y, z = (math.radians(v) for v in degrees)
    cx, sx, cy, sy, cz, sz = math.cos(x), math.sin(x), math.cos(y), math.sin(y), math.cos(z), math.sin(z)
    return (
        (cy * cz, sx * sy * cz - cx * sz, cx * sy * cz + sx * sz),
        (cy * sz, sx * sy * sz + cx * cz, cx * sy * sz - sx * cz),
        (-sy, sx * cy, cx * cy),
    )


def apply(matrix, point):
    return tuple(sum(matrix[i][k] * point[k] for k in range(3)) for i in range(3))


def multiply(left, right):
    return tuple(tuple(sum(left[i][k] * right[k][j] for k in range(3)) for j in range(3)) for i in range(3))


def evaluate(document, frame):
    """Basis location is the bind/world channel. Parent inverse was captured there."""
    binds = {obj["name"]: tuple(obj["location"]) for obj in document["objects"]}
    parents = {obj["name"]: obj.get("parent") for obj in document["objects"]}
    channels = {}
    for track in document["animation"]:
        channels[track["target"]] = next(key for key in track["keyframes"] if key["frame"] == frame)
    cache = {}

    def world(name):
        if name in cache:
            return cache[name]
        key = channels.get(name, {})
        basis = tuple(key["location"]) if "location" in key else binds[name]
        turned = rotation(key.get("rotation_degrees", (0, 0, 0)))
        parent = parents[name]
        if not parent:
            cache[name] = (basis, turned)
            return cache[name]
        parent_loc, parent_rot = world(parent)
        offset = tuple(basis[i] - binds[parent][i] for i in range(3))
        cache[name] = (
            tuple(parent_loc[i] + apply(parent_rot, offset)[i] for i in range(3)),
            multiply(parent_rot, turned),
        )
        return cache[name]

    return {name: world(name) for name in binds}


def yup(point):
    x, y, z = point
    return (x, z, -y)


def gait_t(frame):
    if frame <= WALK[1]:
        return ((frame - 1) % 24) / 24
    return 0.0


def planted(frame, phase):
    return (gait_t(frame) + phase) % 1.0 <= 0.5


def foot_target(frame, phase):
    t = gait_t(frame)
    u = (t + phase) % 1.0
    if u <= 0.5:
        span = u / 0.5
        return 0.11 * (1 - 2 * span), SOLE, 0.0
    span = (u - 0.5) / 0.5
    lift = math.sin(math.pi * span)
    return 0.11 * (-1 + 2 * span), SOLE + 0.065 * lift, -math.radians(16) * lift


def sole_probes(document, name):
    verts = next(obj["verts"] for obj in document["objects"] if obj["name"] == name)
    floor = min(vert[2] for vert in verts)
    bottom = [vert for vert in verts if vert[2] <= floor + 1e-5]
    picks = [min(bottom, key=lambda vert: vert[1]), max(bottom, key=lambda vert: vert[1]),
             min(bottom, key=lambda vert: vert[0]), max(bottom, key=lambda vert: vert[0])]
    return [[round(coord, 6) for coord in pick] for pick in picks]


def pose_of(key):
    return {field: value for field, value in key.items() if field != "frame"}


def check_recipe(document, *, rolling=False):
    tracks = {track["target"]: track["keyframes"] for track in document["animation"]}
    assert document["runtime"]["scene"]["id"] == "sable"
    ids = [node["id"] for node in document["runtime"]["nodes"]]
    assert len(ids) == len(set(ids)) == len(document["objects"])
    by_id = {node["id"]: node for node in document["runtime"]["nodes"]}
    assert by_id["sable.socketgrip"]["components"]["game:socket"]["accepts"] == "parcel"
    assert by_id["sable.sockethat"]["components"]["game:socket"]["accepts"] == "hat"
    assert by_id["sable.sockettag"]["components"]["game:socket"]["accepts"] == "tag"
    assert by_id["sable.contact_l"]["components"]["game:contact"]["side"] == "left"
    loop = {name: pose_of(keys[0]) for name, keys in tracks.items()}
    for frame in (WALK[1], WAVE[1]):
        got = {name: pose_of(next(key for key in keys if key["frame"] == frame)) for name, keys in tracks.items()}
        assert got == loop, frame
    probes = {name: sole_probes(document, name) for name in ("Ankle_L", "Ankle_R", "Ball_L", "Ball_R")}
    if rolling:
        assert document["runtime"]["scene"]["components"]["game:motion"]["roll"]["wave_flat_frames"] == [31, 43]
        return probes
    worst = 0.0
    lowest = 1.0
    for frame in range(1, 50):
        worlds = evaluate(document, frame)
        pelvis = worlds["Pelvis"][0]
        for sign, phase, side in (("L", 0.0, -1), ("R", 0.5, 1)):
            y, z, _ = foot_target(frame, phase)
            ankle = worlds[f"Ankle_{sign}"][0]
            worst = max(worst, math.dist(ankle, (pelvis[0] + side * HIP_X, y, z)))
            if planted(frame, phase):
                contact = worlds[f"Contact_{sign}"][0]
                worst = max(worst, abs(contact[2]), math.dist(contact[:2], ankle[:2]))
            for name in (f"Ankle_{sign}", f"Ball_{sign}"):
                for probe in probes[name]:
                    height = apply_point(worlds[name], probe)[2]
                    lowest = min(lowest, height)
                    if planted(frame, phase):
                        worst = max(worst, abs(height))
    assert worst < 2e-4, (worst, lowest)
    assert lowest > -1e-4, lowest
    print(f"Recipe: {len(document['objects'])} parts, {len(tracks)} tracks, "
          f"ankle/contact error {worst * 1000:.4f} mm, lowest sole {lowest * 1000:.4f} mm")
    return probes


def apply_point(world, local):
    loc, matrix = world
    offset = apply(matrix, local)
    return tuple(loc[i] + offset[i] for i in range(3))


def read_glb(path):
    data = Path(path).read_bytes()
    offset = 12
    length, kind = struct.unpack_from("<I4s", data, offset)
    document = json.loads(data[offset + 8:offset + 8 + length])
    offset += 8 + length
    length, kind = struct.unpack_from("<I4s", data, offset)
    assert kind == b"BIN\0"
    return document, data[offset + 8:offset + 8 + length]


def floats_of(document, blob, index):
    accessor = document["accessors"][index]
    view = document["bufferViews"][accessor["bufferView"]]
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    width = {"SCALAR": 1, "VEC3": 3, "VEC4": 4}[accessor["type"]]
    assert accessor["componentType"] == 5126
    count = accessor["count"] * width
    values = struct.unpack_from(f"<{count}f", blob, start)
    return values, width


def quat_gap(left, right):
    same = sum((left[i] - right[i]) ** 2 for i in range(4))
    flip = sum((left[i] + right[i]) ** 2 for i in range(4))
    return math.sqrt(min(same, flip))


def check_glb(path):
    document, blob = read_glb(path)
    assert len(document.get("skins", ())) == 1
    assert len(document["skins"][0]["joints"]) >= 30
    names = [clip["name"] for clip in document["animations"]]
    assert names == ["Walk", "Wave"], names
    ends = []
    for clip in document["animations"]:
        assert len(clip["channels"]) >= 20
        ends.append([])
        for sampler in clip["samplers"]:
            times, _ = floats_of(document, blob, sampler["input"])
            values, width = floats_of(document, blob, sampler["output"])
            assert len(times) == 25
            if width == 1:
                assert len(values) == 2 * len(times)
                width = 2
            assert abs(times[0]) < 1e-6
            step = times[1] - times[0]
            assert all(abs(times[i] - i * step) < 1e-5 for i in range(len(times)))
            first, last = values[:width], values[-width:]
            gap = quat_gap(first, last) if width == 4 else max(abs(a - b) for a, b in zip(first, last))
            assert gap < 1e-5, (clip["name"], gap)
            ends[-1].append((first, last, width))
    for walk, wave in zip(ends[0], ends[1]):
        for sample in (walk[0], walk[1], wave[0], wave[1]):
            width = walk[2]
            gap = quat_gap(sample, walk[0]) if width == 4 else max(abs(a - b) for a, b in zip(sample, walk[0]))
            assert gap < 1e-5, gap
    weights = None
    for mesh in document["meshes"]:
        for primitive in mesh["primitives"]:
            if "targets" in primitive:
                assert mesh["extras"]["targetNames"] == ["Blink", "Glance"]
                continue
            weights = primitive["attributes"]["WEIGHTS_0"]
            joints = primitive["attributes"]["JOINTS_0"]
            assert document["accessors"][weights]["count"] == document["accessors"][joints]["count"]
    accessor = document["accessors"][weights]
    view = document["bufferViews"][accessor["bufferView"]]
    start = view.get("byteOffset", 0) + accessor.get("byteOffset", 0)
    sample = blob[start:start + 4]
    assert sample[0] == 255 and sample[1:] == b"\0\0\0", sample
    print(f"GLB: {names[0]}/{names[1]} x {len(document['animations'][0]['channels'])} channels, "
          f"{len(document['skins'][0]['joints'])} joints, one influence")


def check_usd(binary, path, document, probes, usd_python, *, rolling=False):
    wanted = list(WATCH) + ["Ankle_L", "Ankle_R", "Ball_L", "Ball_R"]
    geometry = {}
    for obj in document["objects"]:
        if obj["kind"] == "mesh":
            slots = obj["material_slots"]
            regions = {}
            for face, index in zip(obj["faces"], obj["face_materials"], strict=True):
                material = slots[index]
                regions[material] = regions.get(material, 0) + len(face) - 2
            geometry[obj["name"]] = regions
    script = f"""
import json, sys
from pxr import Usd, UsdGeom, Gf
stage = Usd.Stage.Open(sys.argv[-1])
assert stage.GetStartTimeCode() == 1 and stage.GetEndTimeCode() == 49
root = stage.GetDefaultPrim()
prefix = "blinder:runtime:scene:component:game:expressions:"
assert root.GetAttribute(prefix + "node").Get() == "sable.eyes"
assert list(root.GetAttribute(prefix + "targets").Get()) == ["Blink", "Glance"]
anim, = [p for p in stage.Traverse() if p.GetTypeName() == "SkelAnimation"]
assert list(anim.GetAttribute("blendShapes").Get()) == ["Blink", "Glance"]
weights = anim.GetAttribute("blendShapeWeights")
if {bool(usd_python)}:
    from pxr import UsdShade, UsdSkel
    geometry = {json.dumps(geometry)}
    for mesh in (p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh)):
        counts = UsdGeom.Mesh(mesh).GetFaceVertexCountsAttr().Get()
        regions = {{}}
        faces = []
        subsets = [p for p in mesh.GetChildren() if p.IsA(UsdGeom.Subset)]
        for region in subsets or [mesh]:
            indices = range(len(counts)) if region == mesh else UsdGeom.Subset(region).GetIndicesAttr().Get()
            material, _ = UsdShade.MaterialBindingAPI(region).ComputeBoundMaterial()
            assert material
            name = material.GetPrim().GetName()
            regions[name] = regions.get(name, 0) + sum(counts[i] - 2 for i in indices)
            faces.extend(indices)
        assert sorted(faces) == list(range(len(counts)))
        assert geometry.pop(mesh.GetParent().GetName()) == regions, (mesh, regions)
    assert not geometry, geometry
    stage.SetEditTarget(stage.GetSessionLayer())
    eyes, = [p for p in stage.Traverse() if p.IsA(UsdGeom.Mesh) and UsdSkel.Root.Find(p)]
    assert UsdSkel.BakeSkinning(UsdSkel.Root.Find(eyes))
    points = UsdGeom.Mesh(eyes).GetPointsAttr()
    basis = points.Get(1)
prims = {{p.GetName(): p for p in stage.Traverse()}}
missing = [name for name in {json.dumps(wanted)} if name not in prims]
if missing:
    print("NAMES " + json.dumps(sorted(prims)))
    raise SystemExit("missing " + ",".join(missing))
probes = {json.dumps(probes)}
for frame in range(1, 50):
    blink = {{10: 1, 11: .5, 30: 1, 31: .5}}.get(frame, 0)
    glance = max(0, min(1, (frame - 25) / 6, (49 - frame) / 6))
    b, g = weights.Get(frame)
    assert abs(b - blink) < 1e-6 and abs(g - glance) < 1e-6
    if {bool(usd_python)}:
        for (x, y, z), actual in zip(basis, points.Get(frame), strict=True):
            expected = Gf.Vec3f(x - .009 * glance, y, z * (1 - .89 * blink))
            assert (actual - expected).GetLength() < 1e-6, (frame, actual, expected)
    cache = UsdGeom.XformCache(Usd.TimeCode(frame))
    def at(name, local=(0, 0, 0)):
        return list(cache.GetLocalToWorldTransform(prims[name]).Transform(Gf.Vec3d(*local)))
    data = {{name: at(name) for name in {json.dumps(list(WATCH))}}}
    data["probes"] = {{name: [at(name, local) for local in probes[name]] for name in probes}}
    data["frame"] = frame
    print("SAMPLE " + json.dumps(data))
"""
    runtime = [usd_python, "-c"] if usd_python else [binary, "--python-exit-code", "1", "--python-expr"]
    output = subprocess.check_output([*runtime, script, "--", path], text=True, timeout=90)
    samples = [json.loads(line[7:]) for line in output.splitlines() if line.startswith("SAMPLE ")]
    assert [sample["frame"] for sample in samples] == list(range(1, 50))
    worst = 0.0
    lowest = 1.0
    left_forward = []
    for sample in samples:
        frame = sample["frame"]
        worlds = evaluate(document, frame)
        for name in WATCH:
            worst = max(worst, math.dist(sample[name], yup(worlds[name][0])))
        for sign, phase in (("L", 0.0), ("R", 0.5)):
            if sign == "L" and planted(frame, phase) and frame <= 13:
                left_forward.append(-sample["Ankle_L"][2])
            sole = []
            for name in (f"Ankle_{sign}", f"Ball_{sign}"):
                for point, local in zip(sample["probes"][name], probes[name], strict=True):
                    lowest = min(lowest, point[1])
                    expected = yup(apply_point(worlds[name], local))
                    worst = max(worst, math.dist(point, expected))
                    sole.append(point[1])
            if planted(frame, phase):
                # The rolling shoe only plants one edge during strike and toe-off.
                flat = not rolling or 31 <= frame <= 43
                worst = max(worst, max(map(abs, sole)) if flat else abs(min(sole)))
            elif 0.35 <= ((gait_t(frame) + phase) % 1.0 - 0.5) / 0.5 <= 0.65:
                assert min(sole) > 0.02, (frame, sign, sole)
        if frame >= 25:
            held = samples[24]  # frame 25, list is 0-based from frame 1
            for name in ("Ankle_L", "Ankle_R", "Contact_L", "Wrist_L"):
                worst = max(worst, math.dist(sample[name], held[name]) if frame == 49 or frame == 25 else 0)
    # Wave holds the double-support pose, including the raised-arm rest.
    wave = samples[30:43] if rolling else samples[24:]
    for name in WATCH:
        spread = max(math.dist(sample[name], wave[0][name]) for sample in wave)
        if name.startswith(("Ankle", "Contact", "Ball", "Hip", "Knee", "Parcel", "SocketGrip", "Shoulder_R", "Elbow_R", "Wrist_R")):
            assert spread < 0.001, (name, spread)
    reach = .07 if rolling else .09
    assert left_forward[0] > reach and left_forward[-1] < -reach, left_forward
    assert all(b <= a + 1e-4 for a, b in zip(left_forward, left_forward[1:]))
    assert lowest > -0.001, lowest
    print(f"USDZ: {len(samples)} frames, worst pivot/contact {worst * 1000:.4f} mm, "
          f"lowest sole {lowest * 1000:.4f} mm, left slide {left_forward[0] - left_forward[-1]:.3f} m")
    assert worst < 0.001, worst


def publish_usd(client, output):
    usd, _ = client.tool("blinder_publish_asset", {
        "profile": "usd_arkit", "options": {"export_animation": True},
        "required": ["animation", "morphs"], "output_dir": str(output),
    })
    assert not usd["runtime"]["json_only"]
    path = output / "asset.usdz"
    usd_ok, _ = client.tool("blinder_verify_runtime", {"filepath": str(path)})
    assert usd_ok["ok"]
    return path


def publish(args, root):
    binary = args.binary
    generator = Path(binary).resolve().parent / "agent-kit/courier.py" if args.installed else GENERATOR
    recipe_path = root / "sable.blinder.json"
    recipe_path.write_bytes(subprocess.check_output([sys.executable, generator, *(["--roll"] if args.roll else [])]))
    document = json.loads(recipe_path.read_text())
    probes = check_recipe(document, rolling=args.roll)
    client = McpClient(binary, "--no-python")
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        client.tool("blinder_load_scene", {"filepath": str(recipe_path)})
        blocked, _ = client.tool("blinder_plan_delivery", {"profile": "gltf_glb", "batch_rigid": True})
        assert any("gltf_game" in item for item in blocked["blocked"]), blocked["blocked"]
        named, _ = client.tool("blinder_plan_delivery", {"profile": "usd_arkit", "clips": CLIPS})
        assert named["blocked"], named
        report, _ = client.tool("blinder_publish_asset", {
            "profile": "gltf_game", "batch_rigid": True, "clips": CLIPS, "required": ["animation", "morphs"],
            "output_dir": str(root / "game"),
            "budgets": {"max_triangles": 8000, "max_visible_triangles": 8000, "max_draws": 8,
                        "max_joints": 48, "max_influences": 1, "max_resident_bytes": 16 * 1024 * 1024},
        })
        geometry = report["realtime"]["geometry"]
        assert report["batch"]["primitives_after"] == geometry["draws"] <= 8
        assert report["batch"]["primitives_before"] > report["batch"]["primitives_after"]
        assert geometry["triangles"] == geometry["visible_triangles"] > 1000
        inventory, _ = client.tool("blinder_inspect_gltf", {"filepath": str(root / "game/asset.glb")})
        assert [clip["name"] for clip in inventory["clips"]] == ["Walk", "Wave"]
        assert inventory["clips"][0]["channels"] == inventory["clips"][1]["channels"] >= 20
        verified, _ = client.tool("blinder_verify_runtime", {"filepath": str(root / "game/asset.glb")})
        assert verified["ok"]
        for needle in ("sable.socketgrip", "sable.sockethat", "sable.sockettag", "sable.contact_l", "sable.contact_r"):
            assert needle in report["runtime"]["bindings"], needle
        print(f"Game: {geometry['triangles']} triangles, {report['batch']['primitives_before']} -> "
              f"{geometry['draws']} draws, {len(report['runtime']['bindings'])} runtime ids")
        usd = publish_usd(client, root / "usd")
    finally:
        client.close()
    check_glb(root / "game/asset.glb")
    check_usd(binary, usd, document, probes, args.usd_python, rolling=args.roll)
    if args.consumers:
        reader = "courier_roll.mjs" if args.roll else "courier.mjs"
        subprocess.run(["node", HERE / "consumers" / reader, root / "game/asset.glb"], check=True, timeout=60)
    if args.godot:
        render_frames(args.godot, root, footwork=args.roll)


def render_frames(godot, root, asset=None, *, footwork=False, coat=False):
    project = root / "project"
    project.mkdir()
    (project / "project.godot").write_text('config_version=5\n[application]\nconfig/name="Sable"\n')
    frames = root / "frames"
    frames.mkdir()
    result = subprocess.run([
        godot, "--path", project, "--rendering-method", "gl_compatibility", "--audio-driver", "Dummy",
        "--quit-after", "140", "--script", HERE / "consumers/courier.gd", "--", asset or root / "game/asset.glb", frames,
        *(["Footwork"] if footwork else ["Coat"] if coat else []),
    ], text=True, capture_output=True, timeout=90)
    assert not result.returncode and "ERROR:" not in result.stderr, result.stdout + result.stderr
    assert len(list(frames.glob("*.png"))) == 50
    for clip in ("Walk", "Wave"):
        first = (frames / f"{clip}0.png").read_bytes()
        assert first != (frames / f"{clip}12.png").read_bytes()
        assert f"SEAM {clip} " in result.stdout, result.stdout
    print(result.stdout)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("binary")
    parser.add_argument("--roll", action="store_true")
    parser.add_argument("--consumers", action="store_true")
    parser.add_argument("--installed", action="store_true")
    parser.add_argument("--godot")
    parser.add_argument("--usd-python")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True)
        publish(args, args.output.resolve())
    else:
        with tempfile.TemporaryDirectory() as tmp:
            publish(args, Path(tmp))
