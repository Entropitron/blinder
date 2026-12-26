#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Walkable triangle graph from collision proxies, plus HLOD transition checks."""

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MODULES = ROOT / "scripts" / "modules" / "blinder"


def _load(name):
    spec = importlib.util.spec_from_file_location(name, MODULES / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


navmesh = _load("world_navmesh")
transition = _load("world_hlod_transition")
build_from_collision_proxies = navmesh.build_from_collision_proxies
path = navmesh.path
check_path_steps = transition.check_path_steps
check_transition = transition.check_transition


def main() -> int:
    graph = build_from_collision_proxies([
        {"id": "a", "position": [0, 0, 0], "collision_boxes": [
            {"id": "floor_a", "center": [0, 0.1, 0], "size": [2, 0.2, 2]},
        ]},
        {"id": "b", "position": [2, 0, 0], "collision_boxes": [
            {"id": "floor_b", "center": [0, 0.1, 0], "size": [2, 0.2, 2]},
        ]},
    ], snap_m=0.05)
    assert graph["walkable"] == 4, graph
    route = path(graph, 0, 3)
    assert route and route[0] == 0 and route[-1] == 3, route

    planned = check_transition([], ["cell_a"])
    assert planned["to_far"] == ["cell_a"] and planned["automatic_runtime_streaming"] is False
    checked = check_path_steps([
        {"far": ["cell_a"], "to_far": ["cell_a"], "to_near": []},
        {"far": [], "to_far": [], "to_near": ["cell_a"]},
    ])
    assert checked["steps"][1]["to_near"] == ["cell_a"]
    print("world_navmesh ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
