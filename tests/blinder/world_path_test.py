#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Budget known fixture paths. Counts are constants; GLB and cell JSON sizes come from stat."""

import json, shutil, sys, tempfile
from pathlib import Path

from agent_e2e_test import McpClient
from world_playback_test import build

DRAWS, TRIS = 3, 36

def pack(world):
    entries = json.loads((world / "world.json").read_text())["cells"]
    found = {tuple(entry["coord"]): entry["key"] for entry in entries}
    sizes = {coord: (world / f"{key}.json").stat().st_size for coord, key in found.items()}
    return found, next(world.glob("*.glb")).stat().st_size, sizes

def span(left, right):
    return [[left, 0, -1], [right, 7, 1]]

def ask(client, world, boxes, **options):
    return client.tool("blinder_analyze_world_path", {"world_dir": str(world), "load_aabbs": boxes, **options})[0]

def has(row, **fields):
    assert {key: row.get(key) for key in fields} == fields

def failed(report, **fields):
    assert report["ok"] is False and len(report["budget_errors"]) == 1
    has(report["budget_errors"][0], code="over_budget", **fields)

def reject(client, world, boxes):
    reply = client.call("tools/call", {"name": "blinder_analyze_world_path", "arguments": {"world_dir": str(world), "load_aabbs": boxes}})["result"]
    assert reply["isError"], reply
    return json.loads(reply["content"][0]["text"])["error"]

def check_plaza(client, world):
    found, glb, sizes = pack(world)
    coords = ((0, 0), (1, 0), (0, 1), (1, 1))
    assert set(found) == set(coords)
    files, loaded, wide = sum(sizes.values()), sorted(found.values()), [[[-8, -1, -8], [40, 8, 40]]]
    report = ask(client, world, wide)
    has(report["steps"][0], cells=4, instances=1024, collision_boxes=0, resident_bytes=0, draws=3072, triangles=36864, load=loaded, unload=[], load_bytes=files + glb)
    assert report["ok"] and report["unique_glbs"] == 1 and report["total_load_bytes"] == files + glb
    assert report["peak"]["draws"] == 3072 and report["peak"]["load_bytes"] == files + glb
    points = ask(client, world, wide, batch_points=True)
    has(points["steps"][0], cells=4, instances=1024, draws=12, triangles=36864, load_bytes=files + glb)
    assert points["peak"]["draws"] == 12 and points["unique_glbs"] == 1
    limits = {"max_cells": 4, "max_instances": 1024, "max_collision_boxes": 0, "max_draws": 3072, "max_triangles": 36864, "max_resident_bytes": 0, "max_load_bytes": files + glb}
    assert ask(client, world, wide, budgets=limits)["ok"]
    failed(ask(client, world, wide, budgets={"max_draws": 3071}), step=0, budget="max_draws", limit=3071, actual=3072)
    failed(ask(client, world, wide, batch_points=True, budgets={"max_draws": 11}), step=0, budget="max_draws", limit=11, actual=12)
    repeated = ask(client, world, wide * 2)
    has(repeated["steps"][1], cells=4, draws=3072, load=[], unload=[], load_bytes=0)
    assert repeated["total_load_bytes"] == files + glb

def check_street(client, world):
    found, glb, sizes = pack(world)
    west, center, east = (-2, 0), (0, 0), (1, 0)
    assert set(found) == {west, center, east}
    w, c, e = (found[name] for name in (west, center, east))
    wj, cj, ej = sizes[west], sizes[center], sizes[east]
    pair = [span(9, 12)]
    shared, split = ask(client, world, pair), ask(client, world, pair, cache_scope="cell")
    has(shared["steps"][0], cells=2, instances=2, draws=6, triangles=72, collision_boxes=0, resident_bytes=0, load=sorted((c, e)), unload=[], load_bytes=cj + ej + glb)
    has(split["steps"][0], cells=2, draws=6, load_bytes=cj + ej + 2 * glb)
    assert shared["unique_glbs"] == split["unique_glbs"] == 1
    path = [span(-7, -6.9), span(11.3, 11.4)]
    moved, apart = ask(client, world, path), ask(client, world, path, cache_scope="cell")
    has(moved["steps"][0], cells=1, instances=1, draws=DRAWS, triangles=TRIS, load=[w], unload=[], load_bytes=wj + glb)
    has(moved["steps"][1], cells=1, load=[e], unload=[w], load_bytes=ej, draws=DRAWS)
    has(apart["steps"][1], load=[e], unload=[w], load_bytes=ej + glb)
    assert moved["total_load_bytes"] == wj + ej + glb and apart["total_load_bytes"] == wj + ej + 2 * glb
    blank = ask(client, world, [span(0, 1)])
    has(blank["steps"][0], cells=0, instances=0, draws=0, triangles=0, collision_boxes=0, resident_bytes=0, load=[], unload=[], load_bytes=0)
    assert blank["unique_glbs"] == 0 and blank["peak"]["cells"] == 0
    gone = ask(client, world, [span(-7, -6.9), span(0, 1), span(-7, -6.9)])
    has(gone["steps"][1], cells=0, load=[], unload=[w], load_bytes=0)
    has(gone["steps"][2], load=[w], unload=[], load_bytes=wj + glb, draws=DRAWS)
    assert gone["total_load_bytes"] == 2 * (wj + glb)
    failed(ask(client, world, [span(0, 1), *pair], budgets={"max_cells": 0}), step=1, budget="max_cells", limit=0, actual=2)
    limit = cj + ej + glb - 1
    failed(ask(client, world, pair, budgets={"max_load_bytes": limit}), step=0, budget="max_load_bytes", limit=limit, actual=limit + 1)

def check_doors(client, world):
    found, glb, sizes = pack(world)
    near, far = (0, 0), (-2, 0)
    assert set(found) == {near, far}
    files, both = sizes[near] + sizes[far], [[[-100, -10, -100], [100, 20, 100]]]
    report = ask(client, world, both)
    has(report["steps"][0], cells=2, instances=3, collision_boxes=8, draws=9, triangles=108, resident_bytes=0, load=sorted((found[near], found[far])), unload=[], load_bytes=files + glb)
    assert report["unique_glbs"] == 1 and report["peak"]["collision_boxes"] == 8
    solid = ask(client, world, [[[0, 0, 0], [0, 0, 0]]], batch_points=True)
    has(solid["steps"][0], cells=1, instances=2, collision_boxes=8, draws=6, triangles=72, load=[found[near]])
    assert ask(client, world, both, budgets={"max_collision_boxes": 8})["ok"]
    failed(ask(client, world, both, budgets={"max_collision_boxes": 7}), step=0, budget="max_collision_boxes", limit=7, actual=8)

def check_rejects(client, world):
    assert "AABB" in reject(client, world, [[[1, 0, 0], [0, 0, 0]]])
    assert reject(client, world, [[[0, 0], [0, 0, 0]]])
    copied = world.parent / "stale-glb"
    shutil.copytree(world, copied)
    payload = next(copied.glob("*.glb"))
    body = bytearray(payload.read_bytes())
    body[-1] ^= 0xFF
    payload.write_bytes(body)
    message = reject(client, copied, [span(-7, -6.9)])
    assert "stale" in message and payload.name in message
    has(ask(client, world, [span(-7, -6.9)])["steps"][0], cells=1, instances=1, draws=DRAWS, triangles=TRIS)

def main():
    with tempfile.TemporaryDirectory() as tmp:
        street = build(sys.argv[1], Path(tmp))
        client = McpClient(sys.argv[1], "--no-python")
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        try:
            check_plaza(client, street.parent / "original")
            check_street(client, street)
            check_doors(client, street.parent / "doors")
            check_rejects(client, street)
        finally:
            client.close()

if __name__ == "__main__":
    main()
