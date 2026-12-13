#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""LOD costs for apply_delta then update_lod. Counts follow the fixture files."""

import hashlib
import json
import math
import shutil
import sys
import tempfile
from pathlib import Path

from agent_e2e_test import McpClient
from world_playback_test import build


def ask(client, world, boxes, **options):
    payload = {"world_dir": str(world), "load_aabbs": boxes, **options}
    return client.tool("blinder_analyze_world_path", payload)[0]


def reject(client, world, boxes, **options):
    payload = {"world_dir": str(world), "load_aabbs": boxes, **options}
    reply = client.call("tools/call", {"name": "blinder_analyze_world_path", "arguments": payload})["result"]
    assert reply["isError"], reply
    return json.loads(reply["content"][0]["text"])["error"]


def has(row, **fields):
    assert {key: row.get(key) for key in fields} == fields, row


def center(box):
    return [(box["min"][i] + box["max"][i]) / 2 for i in range(3)]


def distance(eye, box):
    nearest = [min(max(eye[i], box["min"][i]), box["max"][i]) for i in range(3)]
    return math.dist(eye, nearest)


def outside(box, dist):
    eye = center(box)
    eye[0] = box["max"][0] + dist
    assert abs(distance(eye, box) - dist) < 1e-6
    return eye


def pad(point):
    return [[value - 0.05 for value in point], [value + 0.05 for value in point]]


def owners(bounds, box):
    return sorted(
        key for key, item in bounds.items()
        if all(box[0][i] <= item["max"][i] and item["min"][i] <= box[1][i] for i in range(3))
    )


def catalog(world):
    cells = json.loads((world / "world.json").read_text())["cells"]
    assert cells and all(cell["usd_layout"] == "points" and cell["bounds"] for cell in cells)
    glbs = list(world.glob("*.glb"))
    assert len(glbs) == 1
    bounds = {cell["key"]: cell["bounds"] for cell in cells}
    sizes = {cell["key"]: (world / cell["runtime"]).stat().st_size for cell in cells}
    return bounds, sizes, glbs[0].stat().st_size


def bake(client, world, key, directory):
    report = client.tool("blinder_build_cell_hlod", {
        "world_dir": str(world), "key": key, "output_dir": str(directory),
    })[0]
    assert report["cell"] == key and report["counts"]["triangles"] > 0
    manifest = directory / "hlod.json"
    assert report["manifest_sha256"] == hashlib.sha256(manifest.read_bytes()).hexdigest()
    return report


def tier(directory, report):
    return {"directory": str(directory.resolve()), "manifest_sha256": report["manifest_sha256"]}


def lod(viewers, tiers, near, far):
    return {"viewers": viewers, "near_m": near, "far_m": far, "tiers": tiers}


def far_of(eye, box, was_far, near, far):
    dist = distance(eye, box)
    return dist >= far or (was_far and dist > near)


def check_thresholds(client, world, key, box, info, baked):
    near, far = 2, 5
    eyes = [center(info["bounds"]), outside(info["bounds"], 4), outside(info["bounds"], far),
            outside(info["bounds"], 3), outside(info["bounds"], near), outside(info["bounds"], far)]
    report = ask(client, world, [box] * len(eyes), cache_scope="cell", lod=lod(eyes, {key: baked["tier"]}, near, far))
    assert report["ok"] and report["cache_scope"] == "cell"
    was_far = False
    expect = []
    for eye in eyes:
        now = far_of(eye, info["bounds"], was_far, near, far)
        expect.append(now)
        was_far = now
    assert expect == [False, False, True, True, False, True]
    hlod_bytes = baked["json_bytes"] + baked["glb_bytes"]
    near_bytes = info["json_bytes"] + info["glb_bytes"]
    for step, now, previous in zip(report["steps"], expect, [False, *expect[:-1]]):
        has(step, cells=1, instances=info["instances"], collision_boxes=0,
            draws=baked["draws"] if now else info["draws"],
            triangles=baked["triangles"] if now else info["triangles"],
            far=[key] if now else [], to_far=[key] if now and not previous else [],
            to_near=[key] if previous and not now else [])
        if step["to_far"]:
            assert step["load_bytes"] == hlod_bytes
        elif step["to_near"] or step["load"]:
            assert step["load_bytes"] == near_bytes
        else:
            assert step["load_bytes"] == 0
    assert report["unique_glbs"] == 2
    assert "near_m < far_m" in reject(client, world, [box], lod=lod([eyes[0]], {key: baked["tier"]}, 5, 5))


def check_reset_and_budget(client, world, key, box, info, baked):
    near, far = 2, 5
    empty = [[-1000, -10, -1000], [-900, 10, -900]]
    assert owners(info["all_bounds"], empty) == []
    eyes = [outside(info["bounds"], far), center(info["bounds"]), outside(info["bounds"], 3)]
    boxes = [box, empty, box]
    report = ask(client, world, boxes, cache_scope="cell", lod=lod(eyes, {key: baked["tier"]}, near, far))
    cold = info["json_bytes"] + info["glb_bytes"] + baked["json_bytes"] + baked["glb_bytes"]
    has(report["steps"][0], load=[key], unload=[], far=[key], to_far=[key], to_near=[],
        load_bytes=cold, draws=baked["draws"], triangles=baked["triangles"])
    has(report["steps"][1], cells=0, load=[], unload=[key], far=[], to_far=[], to_near=[], load_bytes=0, draws=0)
    has(report["steps"][2], load=[key], unload=[], far=[], to_far=[], to_near=[],
        load_bytes=info["json_bytes"] + info["glb_bytes"], draws=info["draws"])
    assert report["ok"] and report["peak"]["load_bytes"] == cold
    limited = ask(client, world, [box], cache_scope="world", budgets={"max_load_bytes": cold - 1},
                  lod=lod([eyes[0]], {key: baked["tier"]}, near, far))
    assert limited["ok"] is False and limited["peak"]["load_bytes"] == cold
    assert limited["budget_errors"] == [{
        "step": 0, "budget": "max_load_bytes", "limit": cold - 1, "actual": cold, "code": "over_budget",
    }]
    has(limited["steps"][0], far=[key], to_far=[key], load_bytes=cold)


def check_share(client, world, first, second, info, baked):
    bounds = info["all_bounds"]
    gap = distance(first["point"], bounds[second["key"]])
    assert gap > 5, gap
    near, far = 2, 5
    both = [
        [min(first["box"][0][i], second["box"][0][i]) for i in range(3)],
        [max(first["box"][1][i], second["box"][1][i]) for i in range(3)],
    ]
    assert owners(bounds, both) == sorted((first["key"], second["key"]))
    boxes = [first["box"], both, second["box"], first["box"]]
    # Stay on the first viewer so the second cell remains far after the first one leaves.
    eyes = [first["point"]] * len(boxes)
    tiers = {first["key"]: baked[first["key"]]["tier"], second["key"]: baked[second["key"]]["tier"]}
    shared = ask(client, world, boxes, cache_scope="world", lod=lod(eyes, tiers, near, far))
    split = ask(client, world, boxes, cache_scope="cell", lod=lod(eyes, tiers, near, far))
    ja, jb = info["sizes"][first["key"]], info["sizes"][second["key"]]
    glb = info["glb_bytes"]
    hb = baked[second["key"]]
    expected = [
        dict(load=[first["key"]], unload=[], far=[], to_far=[], to_near=[],
             load_bytes=ja + glb, draws=info["draws"]),
        dict(load=[second["key"]], unload=[], far=[second["key"]], to_far=[second["key"]], to_near=[],
             load_bytes=jb + hb["json_bytes"] + hb["glb_bytes"], draws=info["draws"] + hb["draws"]),
        dict(load=[], unload=[first["key"]], far=[second["key"]], to_far=[], to_near=[],
             load_bytes=0, draws=hb["draws"]),
        dict(load=[first["key"]], unload=[second["key"]], far=[], to_far=[], to_near=[],
             load_bytes=ja + glb, draws=info["draws"]),
    ]
    assert len(shared["steps"]) == len(split["steps"]) == len(expected)
    for step, fields in zip(shared["steps"], expected):
        has(step, **fields)
    for index, (world_step, cell_step) in enumerate(zip(shared["steps"], split["steps"])):
        has(cell_step, **{**expected[index], "load_bytes": world_step["load_bytes"] + (glb if index == 1 else 0)})


def check_rejects(client, world, key, box, good, root):
    eye = outside(good["bounds"], 5)
    near_eye = center(good["bounds"])
    damaged = root / "damaged-glb"
    shutil.copytree(good["directory"], damaged)
    payload = bytearray((damaged / "hlod.glb").read_bytes())
    payload[-1] ^= 0xFF
    (damaged / "hlod.glb").write_bytes(payload)
    bad = {"directory": str(damaged.resolve()), "manifest_sha256": good["tier"]["manifest_sha256"]}
    safe = ask(client, world, [box], lod=lod([near_eye], {key: bad}, 2, 5))
    has(safe["steps"][0], far=[], to_far=[], draws=good["near_draws"])
    assert "stale HLOD GLB" in reject(client, world, [box], lod=lod([eye], {key: bad}, 2, 5))
    receipt = {**good["tier"], "manifest_sha256": "ab" * 32}
    assert "Stale HLOD manifest" in reject(client, world, [box], lod=lod([eye], {key: receipt}, 2, 5))
    wrong = root / "wrong-key"
    shutil.copytree(good["directory"], wrong)
    document = json.loads((wrong / "hlod.json").read_text())
    document["cell"] = "f" * 64
    raw = json.dumps(document).encode()
    (wrong / "hlod.json").write_bytes(raw)
    forged = {"directory": str(wrong.resolve()), "manifest_sha256": hashlib.sha256(raw).hexdigest()}
    assert "Wrong HLOD manifest" in reject(client, world, [box], lod=lod([eye], {key: forged}, 2, 5))
    assert safe["ok"]


def prepare(client, world, root):
    bounds, sizes, glb_bytes = catalog(world)
    points = {key: center(box) for key, box in bounds.items()}
    unique = {key: point for key, point in points.items() if owners(bounds, pad(point)) == [key]}
    assert len(unique) >= 2
    first, second = list(unique)[:2]
    if distance(points[first], bounds[second]) < distance(points[second], bounds[first]):
        first, second = second, first
    plain = ask(client, world, [pad(points[first])])
    assert plain["steps"][0]["load"] == [first]
    info = {
        "all_bounds": bounds, "sizes": sizes, "glb_bytes": glb_bytes,
        "bounds": bounds[first], "draws": plain["steps"][0]["draws"],
        "triangles": plain["steps"][0]["triangles"], "instances": plain["steps"][0]["instances"],
        "json_bytes": sizes[first],
    }
    baked = {}
    for key in (first, second):
        directory = root / ("hlod-" + key[:8])
        report = bake(client, world, key, directory)
        baked[key] = {
            "tier": tier(directory, report), "directory": directory,
            "json_bytes": (directory / "hlod.json").stat().st_size,
            "glb_bytes": (directory / "hlod.glb").stat().st_size,
            "draws": report["counts"]["draws"], "triangles": report["counts"]["triangles"],
            "bounds": bounds[key],
        }
        assert baked[key]["triangles"] == info["triangles"]
        assert baked[key]["draws"] < info["draws"]
    return first, second, pad(points[first]), pad(points[second]), info, baked


def main():
    binary = sys.argv[1]
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        street = build(binary, root)
        world = street.parent / "original"
        client = McpClient(binary, "--no-python")
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        try:
            first, second, box, other, info, baked = prepare(client, world, root)
            check_thresholds(client, world, first, box, info, baked[first])
            check_reset_and_budget(client, world, first, box, info, baked[first])
            check_share(client, world, {"key": first, "point": center(info["bounds"]), "box": box},
                        {"key": second, "box": other}, info, baked)
            good = {**baked[first], "near_draws": info["draws"]}
            check_rejects(client, world, first, box, good, root)
        finally:
            client.close()
    print("world tier path ok")


if __name__ == "__main__":
    main()
