#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""World-streaming bounds, payload queries, and cache integrity.

CI runs this with the Blinder binary. The outer Python process relaunches
under that binary so pxr and the worktree package are available:

    python3 tests/blinder/world_streaming_test.py /path/to/blinder
"""

import hashlib
import json
import math
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import zipfile
import zlib
from pathlib import Path

world = Gf = Usd = UsdGeom = None


def near(actual, expected, tol=1e-5):
    assert len(actual) == 3 and len(expected) == 3, (actual, expected)
    for got, want in zip(actual, expected):
        assert abs(got - want) <= tol, (actual, expected)


def aabb_of(points):
    low = [min(point[axis] for point in points) for axis in range(3)]
    high = [max(point[axis] for point in points) for axis in range(3)]
    return low, high


def corner_box(low, high, position, yaw_degrees, scale):
    corners = [
        (x, y, z)
        for x in (low[0], high[0])
        for y in (low[1], high[1])
        for z in (low[2], high[2])
    ]
    return aabb_of([place(corner, position, yaw_degrees, scale) for corner in corners])


def place(point, position, yaw_degrees, scale):
    x, y, z = (component * scale for component in point)
    yaw = math.radians(yaw_degrees)
    cosine, sine = math.cos(yaw), math.sin(yaw)
    return (
        cosine * x + sine * z + position[0],
        y + position[1],
        -sine * x + cosine * z + position[2],
    )


def pad(data, byte):
    return data + byte * ((4 - len(data) % 4) % 4)


def write_glb(path, positions, *, translation=None, rotation=None, matrix=None, indices=None,
              animation=False, skin=False, morph=False, draco=False, instancing=False, stride=0):
    blob = bytearray()
    floats = struct.Struct("<fff")
    for position in positions:
        blob += floats.pack(*position)
        if stride:
            blob += b"\x00" * (stride - 12)
    view_length = len(blob)
    if indices is not None:
        while len(blob) % 4:
            blob += b"\x00"
        index_offset = len(blob)
        blob += struct.pack("<" + "H" * len(indices), *indices)
        index_length = len(indices) * 2
    else:
        index_offset = index_length = None
    low, high = aabb_of(positions)
    accessors = [{
        "bufferView": 0, "componentType": 5126, "count": len(positions), "type": "VEC3",
        "min": low, "max": high,
    }]
    views = [{
        "buffer": 0, "byteOffset": 0, "byteLength": view_length, "target": 34962,
    }]
    if stride:
        views[0]["byteStride"] = stride
    primitive = {"attributes": {"POSITION": 0}, "mode": 4}
    if indices is not None:
        accessors.append({
            "bufferView": 1, "componentType": 5123, "count": len(indices), "type": "SCALAR",
        })
        views.append({
            "buffer": 0, "byteOffset": index_offset, "byteLength": index_length, "target": 34963,
        })
        primitive["indices"] = 1
    if morph:
        primitive["targets"] = [{"POSITION": 0}]
    if draco:
        primitive["extensions"] = {"KHR_draco_mesh_compression": {"bufferView": 0, "attributes": {"POSITION": 0}}}
    node = {"mesh": 0, "name": "Mesh"}
    if matrix is not None:
        node["matrix"] = matrix
    else:
        if translation is not None:
            node["translation"] = list(translation)
        if rotation is not None:
            node["rotation"] = list(rotation)
    if instancing:
        node["extensions"] = {"EXT_mesh_gpu_instancing": {"attributes": {}}}
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [node],
        "meshes": [{"primitives": [primitive]}],
        "accessors": accessors,
        "bufferViews": views,
        "buffers": [{"byteLength": len(blob)}],
    }
    if animation:
        document["animations"] = [{"name": "Move", "channels": [], "samplers": []}]
    if skin:
        document["skins"] = [{"joints": [0]}]
    if draco:
        document["extensionsUsed"] = ["KHR_draco_mesh_compression"]
        document["extensionsRequired"] = ["KHR_draco_mesh_compression"]
    text = pad(json.dumps(document, separators=(",", ":")).encode(), b" ")
    binary = pad(bytes(blob), b"\x00")
    payload = struct.pack("<II", len(text), 0x4E4F534A) + text + struct.pack("<II", len(binary), 0x004E4942) + binary
    path.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(payload)) + payload)


def write_usdz(path):
    """Uncompressed USDZ. The root layer's payload starts on a 64-byte boundary."""
    layer = path.with_suffix(".usda")
    stage = Usd.Stage.CreateNew(str(layer))
    UsdGeom.SetStageMetersPerUnit(stage, 1)
    UsdGeom.SetStageUpAxis(stage, UsdGeom.Tokens.y)
    asset = UsdGeom.Xform.Define(stage, "/Asset")
    stage.SetDefaultPrim(asset.GetPrim())
    mesh = UsdGeom.Mesh.Define(stage, "/Asset/Mesh")
    mesh.CreatePointsAttr([Gf.Vec3f(0, 0, 0), Gf.Vec3f(1, 0, 0), Gf.Vec3f(0, 1, 0)])
    mesh.CreateFaceVertexCountsAttr([3])
    mesh.CreateFaceVertexIndicesAttr([0, 1, 2])
    mesh.CreateExtentAttr([Gf.Vec3f(0, 0, 0), Gf.Vec3f(1, 1, 0)])
    stage.GetRootLayer().Save()
    data = layer.read_bytes()
    del stage
    layer.unlink()
    name = b"asset.usda"
    extra = b"\x00" * ((64 - ((30 + len(name)) % 64)) % 64)
    crc = zlib.crc32(data) & 0xFFFFFFFF
    size = len(data)
    local = struct.pack(
        "<IHHHHHIIIHH", 0x04034B50, 20, 0, 0, 0, 0, crc, size, size, len(name), len(extra),
    ) + name + extra + data
    central = struct.pack(
        "<IHHHHHHIIIHHHHHII",
        0x02014B50, 20, 20, 0, 0, 0, 0, crc, size, size,
        len(name), len(extra), 0, 0, 0, 0, 0,
    ) + name + extra
    end = struct.pack("<IHHHHIIH", 0x06054B50, 0, 0, 1, 1, len(central), len(local), 0)
    path.write_bytes(local + central + end)
    with path.open("rb") as raw, zipfile.ZipFile(path) as package:
        entry = package.infolist()[0]
        raw.seek(entry.header_offset + 26)
        name_len, extra_len = struct.unpack("<HH", raw.read(4))
        assert (raw.tell() + name_len + extra_len) % 64 == 0
        assert package.read("asset.usda") == data


def box_corners():
    return [(x, y, z) for x in (0.0, 2.0) for y in (0.0, 1.0) for z in (0.0, 4.0)]


def shifted(points, offset):
    return [(point[0] + offset[0], point[1] + offset[1], point[2] + offset[2]) for point in points]


def cell_for(manifest, coord):
    for entry in manifest["cells"]:
        if list(entry["coord"]) == list(coord):
            return entry
    raise AssertionError(coord)


def instance_bounds(root, entry, ident):
    payload = json.loads((root / entry["runtime"]).read_text())
    row = next(item for item in payload["bounds"]["instances"] if item["id"] == ident)
    return row


def check_hash_and_prototypes(root, manifest):
    for entry in manifest["cells"]:
        data = (root / entry["runtime"]).read_bytes()
        assert hashlib.sha256(data).hexdigest() == entry["key"]
        body = json.loads(data)
        assert "lamp" not in body["prototypes"] or (root / body["prototypes"]["lamp"]["glb"]).is_file()
        assert body["prototypes"]
        assert (root / next(iter(body["prototypes"].values()))["glb"]).is_file()


def check_geometry(root, manifest):
    # Deliberately pair dissimilar geometry. The USD triangle reaches x=0
    # where the translated crate doesn't. Neither representation may vanish.
    usd = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
    corners = shifted(box_corners(), (1.0, 0.0, -2.0)) + usd
    west = aabb_of([place(point, (-9.0, 5.0, -3.0), 90.0, 2.0) for point in corners])
    near_box = aabb_of([place(point, (1.0, 0.0, 0.0), 0.0, 1.0) for point in corners])
    edge = aabb_of([place(point, (6.0, 0.0, 0.0), 0.0, 1.0) for point in corners])
    # 180 degree yaw about Y is independent of the instance helper: x and z flip.
    spun_points = [(-2.0, 0.0, 0.0), (0.0, 1.0, -3.0)] + usd
    spun = aabb_of([(point[0], point[1], point[2] - 30.0) for point in spun_points])
    wedge_local = [(0.0, 0.0, 0.0), (4.0, 0.0, 0.0), (0.0, 0.0, 1.0)]
    wedge_low, wedge_high = aabb_of(wedge_local + usd)
    wedge = corner_box(wedge_low, wedge_high, (0.0, 3.0, 16.0), 45.0, 1.0)
    tight = aabb_of([place(point, (0.0, 3.0, 16.0), 45.0, 1.0) for point in wedge_local])
    # The local box includes (4, 0, 1), which is not a vertex, so yaw expands past the vertex hull.
    assert wedge[1][0] > tight[1][0]

    shared = cell_for(manifest, (0, 0))
    assert shared["always_resident"] is False
    union = shared["bounds"]
    near(union["min"], [min(near_box[0][axis], edge[0][axis]) for axis in range(3)])
    near(union["max"], [max(near_box[1][axis], edge[1][axis]) for axis in range(3)])
    # Origin cell is x in [0, 8). GLB reaches x=9; only USD reaches x=1.
    assert union["max"][0] > 8.0
    assert union["min"][0] == 1.0
    assert shared["key"] in world.query_payloads(root, ([1.1, 0, 0], [1.2, 1, 0]))["overlap"]
    outside_partition = ([8.2, -0.5, -1.0], [8.8, 0.8, 1.0])
    inside_partition_gap = ([0.1, -1.0, -1.0], [0.5, 1.0, 1.0])
    gap_query = world.query_payloads(root, inside_partition_gap)
    assert shared["key"] not in gap_query["overlap"]
    cross_query = world.query_payloads(root, outside_partition)
    assert shared["key"] in cross_query["overlap"]

    west_cell = cell_for(manifest, (-2, -1))
    assert "n" in west_cell["prim"]
    near(west_cell["bounds"]["min"], west[0])
    near(west_cell["bounds"]["max"], west[1])
    west_row = instance_bounds(root, west_cell, "west")
    near(west_row["min"], west[0])
    near(west_row["max"], west[1])
    # The published box crosses from cell x=-2 into cell x=-1.
    assert west[1][0] > -8.0
    neighbour = ([-7.0, 4.0, -8.0], [-5.2, 6.5, -5.2])
    assert west_cell["key"] in world.query_payloads(root, neighbour)["overlap"]
    assert west_cell["key"] not in world.query_payloads(root, ([0.0, 0.0, 0.0], [1.0, 1.0, 1.0]))["overlap"]

    spun_cell = cell_for(manifest, (0, -4))
    near(spun_cell["bounds"]["min"], spun[0])
    near(spun_cell["bounds"]["max"], spun[1])
    assert spun[0][0] == -2.0 and spun[1][0] == 1.0

    wedge_cell = cell_for(manifest, (0, 2))
    near(wedge_cell["bounds"]["min"], wedge[0])
    near(wedge_cell["bounds"]["max"], wedge[1])

    shifted_cell = cell_for(manifest, (0, -1))
    near(shifted_cell["bounds"]["min"], (0.0, 1.0, -2.0))
    near(shifted_cell["bounds"]["max"], (5.0, 2.0, -2.0))

    resident_cells = {}
    for ident in ("actor", "creature"):
        entry = next(item for item in manifest["cells"] if any(
            row["id"] == ident for row in json.loads((root / item["runtime"]).read_text())["bounds"]["instances"]
        ))
        assert entry["always_resident"] is True and entry["bounds"] is None
        row = instance_bounds(root, entry, ident)
        assert row["known"] is False and "min" not in row
        resident_cells[ident] = entry
    actor = resident_cells["actor"]
    creature = resident_cells["creature"]
    assert instance_bounds(root, actor, "actor")["reason"] == "animation"
    assert instance_bounds(root, creature, "creature")["reason"] == "skin"
    distant = ([500.0, 500.0, 500.0], [501.0, 501.0, 501.0])
    resident = world.query_payloads(root, distant)
    assert actor["key"] in resident["overlap"] and creature["key"] in resident["overlap"]
    assert shared["key"] not in resident["overlap"] and west_cell["key"] not in resident["overlap"]
    assert set(resident["always_resident"]) == {actor["key"], creature["key"]}

    stage = Usd.Stage.Open(str(root / west_cell["usd"]))
    placed = next(prim for prim in stage.Traverse() if prim.GetCustomDataByKey("blinder:id") == "west")
    transformed = UsdGeom.Xformable(placed).ComputeLocalToWorldTransform(0).Transform(Gf.Vec3d(3.0, 1.0, 2.0))
    near((transformed[0], transformed[1], transformed[2]), (-5.0, 7.0, -9.0))


def check_camera(directory, usdz):
    glb = directory / "post.glb"
    write_glb(glb, [(-0.2, -0.2, -0.2), (0.2, 0.2, 0.2)])
    actor = directory / "actor.glb"
    write_glb(actor, [(0.0, 0.0, 0.0)], animation=True)
    posts = [(0.0, 0.0, 0.0), (24.0, 0.0, 0.0), (48.0, 0.0, 0.0)]
    instances = [
        {"id": f"post.{index}", "prototype": "post", "position": list(position)}
        for index, position in enumerate(posts)
    ]
    instances.append({"id": "mover", "prototype": "actor", "position": [1000.0, 0.0, 1000.0]})
    output = directory / "street"
    report = world.compile_world(output, {
        "post": {"glb": str(glb), "usdz": str(usdz)},
        "actor": {"glb": str(actor), "usdz": str(usdz)},
    }, instances, cell_size=8)
    assert report["always_resident"] == 1 and report["reused"] == 0
    manifest = json.loads((output / "world.json").read_text())
    keys = []
    for position in posts:
        entry = cell_for(manifest, (math.floor(position[0] / 8), 0))
        keys.append(entry["key"])
        near(entry["bounds"]["min"], [position[axis] - 0.2 for axis in range(3)])
    actor_key = next(entry["key"] for entry in manifest["cells"] if entry["always_resident"])

    def window(center):
        return ([center - 1.0, -1.0, -1.0], [center + 1.0, 1.0, 1.0])

    prior = []
    expected = [keys[0], set(), keys[1], keys[2]]
    for center, static in zip((0.0, 12.0, 24.0, 48.0), expected):
        found = world.query_payloads(output, window(center), prior)
        assert actor_key in found["overlap"] and actor_key not in found["unload"]
        if static:
            assert found["overlap"] == sorted({static, actor_key})
        else:
            assert found["overlap"] == [actor_key]
        if prior:
            previous_static = set(prior) - {actor_key}
            assert set(found["unload"]) == previous_static - ({static} if static else set())
        prior = found["overlap"]
    stray = world.query_payloads(output, window(0.0), prior + ["missing-payload"])
    assert stray["unload"] == sorted(set(prior + ["missing-payload"]) - set(stray["overlap"]))
    assert "missing-payload" in stray["unload"]


def check_variants(directory, usdz):
    cases = {
        "morph": dict(morph=True),
        "draco": dict(draco=True),
        "instancing": dict(instancing=True),
        "empty": None,
    }
    for name, flags in cases.items():
        glb = directory / f"{name}.glb"
        if flags is None:
            write_glb(glb, [(0.0, 0.0, 0.0)])
            # Replace the mesh with a node that has no primitive positions by rewriting a camera-only node.
            write_glb(glb, [(0.0, 1.0, 0.0)])
            raw = glb.read_bytes()
            length = struct.unpack_from("<I", raw, 12)[0]
            document = json.loads(raw[20:20 + length])
            document["nodes"] = [{"name": "Empty"}]
            document["meshes"] = []
            text = pad(json.dumps(document, separators=(",", ":")).encode(), b" ")
            binary = raw[20 + length:]
            payload = struct.pack("<II", len(text), 0x4E4F534A) + text + binary
            glb.write_bytes(struct.pack("<4sII", b"glTF", 2, 12 + len(payload)) + payload)
        else:
            write_glb(glb, [(0.0, 0.0, 0.0), (2.0, 0.0, 0.0)], **flags)
        output = directory / name
        world.compile_world(output, {name: {"glb": str(glb), "usdz": str(usdz)}}, [
            {"id": name, "prototype": name, "position": [0.0, 0.0, 0.0]},
        ], cell_size=4)
        manifest = json.loads((output / "world.json").read_text())
        assert manifest["cells"][0]["always_resident"] is True and manifest["cells"][0]["bounds"] is None
        row = instance_bounds(output, manifest["cells"][0], name)
        assert row["known"] is False
        if name != "empty":
            assert row["reason"] in {"morph", "compression", "instancing"}


def check_stride(directory, usdz):
    glb = directory / "stride.glb"
    points = [(0.0, 0.0, 0.0), (1.0, 2.0, 3.0), (4.0, 0.0, 0.0)]
    write_glb(glb, points, stride=16)
    output = directory / "stride-world"
    world.compile_world(output, {"wide": {"glb": str(glb), "usdz": str(usdz)}}, [
        {"id": "wide", "prototype": "wide", "position": [-3.0, 0.0, -6.0], "yaw_degrees": 0, "scale": 1},
    ], cell_size=8)
    manifest = json.loads((output / "world.json").read_text())
    entry = manifest["cells"][0]
    assert list(entry["coord"]) == [math.floor(-3 / 8), math.floor(-6 / 8)]
    near(entry["bounds"]["min"], (-3.0, 0.0, -6.0))
    near(entry["bounds"]["max"], (1.0, 2.0, -3.0))


def corrupt_cache(source, dest, mode):
    shutil.copytree(source, dest)
    caches = sorted(dest.glob("*.bounds.json"))
    assert caches
    if mode == "damaged":
        caches[0].write_text("{not json", encoding="utf-8")
    else:
        body = {"version": 1, "glb_sha256": "0" * 64, "known": True, "reason": None,
                "min": [0, 0, 0], "max": [0.01, 0.01, 0.01]}
        payload = dict(body)
        payload["signature"] = hashlib.sha256(world._canonical(body)).hexdigest()
        caches[0].write_bytes(world._canonical(payload))
    return len(caches)


def check_caches(root, manifest, prototypes, instances):
    again = root.parent / "again"
    report = world.compile_world(again, prototypes, list(reversed(instances)), cell_size=8, previous_dir=root)
    assert report["reused"] == report["cells"] and report["bounds_cached"] == report["prototypes"]
    repeat = json.loads((again / "world.json").read_text())
    assert [entry["key"] for entry in repeat["cells"]] == [entry["key"] for entry in manifest["cells"]]

    packed = root.parent / "packed"
    mixed = instances + [{"id": "prop", "prototype": "crate", "position": [81, 0, 80]}]
    report = world.compile_world(packed, prototypes, mixed, cell_size=8, previous_dir=root, point_instancing=True)
    # Static cells change representation; only the unchanged skinned cell can be reused.
    assert report["point_cells"] == 5 and report["always_resident"] == 2 and report["reused"] == 1
    index = json.loads((packed / "world.json").read_text())
    stage = Usd.Stage.Open(str(packed / "world.usda"))
    for entry in index["cells"]:
        prim = stage.GetPrimAtPath(entry["prim"])
        if entry["always_resident"]:
            assert entry["usd_layout"] == "references"
            assert len(prim.GetChildren()) == entry["count"]
        else:
            assert entry["usd_layout"] == "points"
            assert prim.GetChild("Copies").IsA(UsdGeom.PointInstancer)
            assert entry["key"] != cell_for(manifest, entry["coord"])["key"]
    actor = cell_for(index, (10, 10))
    assert {p.GetCustomDataByKey("blinder:id") for p in stage.GetPrimAtPath(actor["prim"]).GetChildren()} == {
        "actor", "prop"}

    damaged = root.parent / "damaged-cache"
    total = corrupt_cache(root, damaged, "damaged")
    rebuilt = root.parent / "from-damaged"
    report = world.compile_world(rebuilt, prototypes, instances, cell_size=8, previous_dir=damaged)
    assert report["bounds_cached"] == total - 1 and report["reused"] == report["cells"]
    rebuilt_manifest = json.loads((rebuilt / "world.json").read_text())
    assert [entry["bounds"] for entry in rebuilt_manifest["cells"]] == [entry["bounds"] for entry in manifest["cells"]]

    stale = root.parent / "stale-cache"
    corrupt_cache(root, stale, "stale")
    from_stale = root.parent / "from-stale"
    report = world.compile_world(from_stale, prototypes, instances, cell_size=8, previous_dir=stale)
    assert report["bounds_cached"] == total - 1
    stale_manifest = json.loads((from_stale / "world.json").read_text())
    assert [entry["bounds"] for entry in stale_manifest["cells"]] == [entry["bounds"] for entry in manifest["cells"]]

    edited = root.parent / "edited-usd"
    shutil.copytree(root, edited)
    static = next(entry for entry in json.loads((edited / "world.json").read_text())["cells"] if not entry["always_resident"])
    usd_path = edited / static["usd"]
    blob = bytearray(usd_path.read_bytes())
    blob[-1] ^= 0x01
    usd_path.write_bytes(blob)
    queried = world.query_payloads(edited, ([500.0, 500.0, 500.0], [501.0, 501.0, 501.0]))
    assert static["key"] in queried["stale"] and static["key"] in queried["overlap"]
    fresh = root.parent / "rebuilt-usd"
    report = world.compile_world(fresh, prototypes, instances, cell_size=8, previous_dir=edited)
    assert report["reused"] == report["cells"] - 1
    fresh_manifest = json.loads((fresh / "world.json").read_text())
    assert [entry["bounds"] for entry in fresh_manifest["cells"]] == [entry["bounds"] for entry in manifest["cells"]]

    lied = root.parent / "lied-bounds"
    shutil.copytree(root, lied)
    lied_manifest = json.loads((lied / "world.json").read_text())
    lied_cell = next(entry for entry in lied_manifest["cells"] if not entry["always_resident"])
    lied_cell["bounds"]["max"] = [value + 50.0 for value in lied_cell["bounds"]["max"]]
    (lied / "world.json").write_text(json.dumps(lied_manifest), encoding="utf-8")
    lied_query = world.query_payloads(lied, ([500.0, 500.0, 500.0], [501.0, 501.0, 501.0]))
    assert lied_cell["key"] in lied_query["stale"] and lied_cell["key"] in lied_query["overlap"]
    assert lied_cell["key"] not in world.query_payloads(root, ([500.0, 500.0, 500.0], [501.0, 501.0, 501.0]))["overlap"]

    broken = root.parent / "broken-index"
    shutil.copytree(root, broken)
    (broken / "world.json").write_text("not-json", encoding="utf-8")
    try:
        world.query_payloads(broken, ([0.0, 0.0, 0.0], [1.0, 1.0, 1.0]))
    except ValueError as exc:
        assert "Damaged" in str(exc)
    else:
        raise AssertionError("damaged index was accepted")
    try:
        world.compile_world(root.parent / "from-broken", prototypes, instances, cell_size=8, previous_dir=broken)
    except ValueError as exc:
        assert "Damaged" in str(exc)
    else:
        raise AssertionError("damaged previous world was accepted")
    try:
        world.query_payloads(root, ([1.0, 0.0, 0.0], [0.0, 1.0, 1.0]))
    except ValueError as exc:
        assert "AABB" in str(exc)
    else:
        raise AssertionError("inverted load box was accepted")


def main():
    global world, Gf, Usd, UsdGeom
    import blinder.world as world
    from pxr import Gf, Usd, UsdGeom

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        usdz = root / "prop.usdz"
        write_usdz(usdz)
        corners = box_corners()
        indices = [0, 1, 2, 0, 2, 3]
        crate = root / "crate.glb"
        write_glb(crate, corners, translation=(1.0, 0.0, -2.0), indices=indices)
        crate_json_length = struct.unpack_from("<I", crate.read_bytes(), 12)[0]
        crate_doc = json.loads(crate.read_bytes()[20:20 + crate_json_length])
        assert len(crate_doc["buffers"]) == 1
        assert [view["buffer"] for view in crate_doc["bufferViews"]] == [0, 0]
        write_glb(root / "spun.glb", [(2.0, 0.0, 0.0), (0.0, 1.0, 3.0)], rotation=(0.0, 1.0, 0.0, 0.0))
        write_glb(root / "wedge.glb", [(0.0, 0.0, 0.0), (4.0, 0.0, 0.0), (0.0, 0.0, 1.0)])
        matrix = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 5, 0, 0, 1]
        write_glb(root / "shifted.glb", [(0.0, 0.0, 0.0)], matrix=matrix)
        write_glb(root / "actor.glb", [(0.0, 0.0, 0.0), (1.0, 2.0, 3.0)], animation=True)
        write_glb(root / "creature.glb", [(0.0, 0.0, 0.0), (1.0, 1.0, 1.0)], skin=True)
        prototypes = {
            name: {"glb": str(root / f"{name}.glb"), "usdz": str(usdz)}
            for name in ("crate", "spun", "wedge", "shifted", "actor", "creature")
        }
        instances = [
            {"id": "near", "prototype": "crate", "position": [1.0, 0.0, 0.0]},
            {"id": "edge", "prototype": "crate", "position": [6.0, 0.0, 0.0]},
            {"id": "west", "prototype": "crate", "position": [-9.0, 5.0, -3.0], "yaw_degrees": 90, "scale": 2},
            {"id": "spun", "prototype": "spun", "position": [0.0, 0.0, -30.0]},
            {"id": "wedge", "prototype": "wedge", "position": [0.0, 3.0, 16.0], "yaw_degrees": 45},
            {"id": "shifted", "prototype": "shifted", "position": [0.0, 1.0, -2.0]},
            {"id": "actor", "prototype": "actor", "position": [80.0, 0.0, 80.0]},
            {"id": "creature", "prototype": "creature", "position": [-40.0, 0.0, 40.0]},
        ]
        output = root / "world"
        report = world.compile_world(output, prototypes, instances, cell_size=8)
        assert report["instances"] == 8 and report["cells"] == 7 and report["reused"] == 0
        assert report["bounds_cached"] == 0 and report["always_resident"] == 2
        manifest = json.loads((output / "world.json").read_text())
        check_hash_and_prototypes(output, manifest)
        check_geometry(output, manifest)
        first = world.query_payloads(output, ([8.2, -0.5, -1.0], [8.8, 0.8, 1.0]))
        assert first["load"] == first["overlap"] and first["unload"] == []
        moved = world.query_payloads(output, ([-7.0, 4.0, -8.0], [-5.2, 6.5, -5.2]), first["overlap"])
        assert cell_for(manifest, (0, 0))["key"] in moved["unload"]
        assert cell_for(manifest, (-2, -1))["key"] in moved["load"]
        check_caches(output, manifest, prototypes, instances)
        check_camera(root, usdz)
        check_variants(root, usdz)
        check_stride(root, usdz)
    print("world streaming ok")


if __name__ == "__main__":
    if os.environ.get("BLINDER_WORLD_STREAMING") != "1":
        try:
            import blinder  # already inside the runtime
        except ModuleNotFoundError:
            if len(sys.argv) != 2:
                raise SystemExit("usage: python3 tests/blinder/world_streaming_test.py /path/to/blinder")
            env = os.environ.copy()
            env["BLINDER_WORLD_STREAMING"] = "1"
            raise SystemExit(subprocess.run(
                [sys.argv[1], "--python-exit-code", "1", "--python", str(Path(__file__).resolve())],
                env=env, check=False,
            ).returncode)
    main()
