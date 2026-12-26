#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Planar sketch store, offsets, SVG profiles, and scene reset."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap

MARKER = "BLINDER_SOLID_SKETCH_JSON:"

SCRIPT = textwrap.dedent(
    """\
    import json
    import math
    import os
    import tempfile

    from blinder.worker import BlinderWorker, WorkerConfig

    worker = BlinderWorker(WorkerConfig())
    worker.dispatch("scene.reset", {})

    def close(actual, expected, tol, label):
        if abs(actual - expected) > tol:
            raise SystemExit(f"{label}: {actual} != {expected}")

    # Watch-bridge outline: lines plus tangent arcs, with two circular cutouts.
    bridge = worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "Bridge",
        "plane": "XY",
        "segments": [
            {"kind": "line", "from_mm": [-8.0, -3.0], "to_mm": [8.0, -3.0]},
            {"kind": "tangent_arc", "end_mm": [8.0, 3.0]},
            {"kind": "line", "to_mm": [-8.0, 3.0]},
            {"kind": "tangent_arc", "end_mm": [-8.0, -3.0]},
        ],
        "holes": [
            {"kind": "circle", "center_mm": [-4.0, 0.0], "radius_mm": 1.5},
            {"kind": "circle", "center_mm": [4.0, 0.0], "radius_mm": 1.5},
        ],
    })
    # Straight span is 16 mm and each cap radius is 3 mm, so the outline is 22 mm long.
    slot_area = (22.0 - 6.0) * 6.0 + math.pi * 9.0
    hole_area = 2.0 * math.pi * 1.5 ** 2
    if not bridge["valid"] or bridge["hole_count"] != 2:
        raise SystemExit(bridge)
    close(bridge["area_mm2"], slot_area - hole_area, 1e-3, "bridge area")

    plate = worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "Plate",
        "profile": {"kind": "rectangle", "width_mm": 20.0, "height_mm": 10.0, "centered": True},
    })
    close(plate["area_mm2"], 200.0, 1e-6, "plate area")
    grown = worker.dispatch("solid.sketch", {
        "action": "offset",
        "name": "Plate",
        "distance_mm": 1.0,
        "join": "intersection",
        "result_name": "PlateOut",
    })
    shrunk = worker.dispatch("solid.sketch", {
        "action": "offset",
        "name": "Plate",
        "distance_mm": -1.0,
        "join": "intersection",
        "result_name": "PlateIn",
    })
    close(grown["area_mm2"], 22.0 * 12.0, 1e-4, "outward offset area")
    close(shrunk["area_mm2"], 18.0 * 8.0, 1e-4, "inward offset area")
    if grown["bbox_mm"][3] - grown["bbox_mm"][0] <= plate["bbox_mm"][3] - plate["bbox_mm"][0]:
        raise SystemExit(f"outward bbox {grown['bbox_mm']}")
    if shrunk["bbox_mm"][3] - shrunk["bbox_mm"][0] >= plate["bbox_mm"][3] - plate["bbox_mm"][0]:
        raise SystemExit(f"inward bbox {shrunk['bbox_mm']}")

    planes = {}
    for plane in ("XY", "XZ", "YZ"):
        item = worker.dispatch("solid.sketch", {
            "action": "create",
            "name": plane,
            "plane": plane,
            "profile": {"kind": "rectangle", "width_mm": 8.0, "height_mm": 4.0, "centered": True},
        })
        if not item["valid"]:
            raise SystemExit(item)
        close(item["area_mm2"], 32.0, 1e-6, plane + " area")
        planes[plane] = item["bbox_mm"]
    if abs(planes["XY"][5] - planes["XY"][2]) > 1e-6:
        raise SystemExit(planes["XY"])
    if abs(planes["XZ"][4] - planes["XZ"][1]) > 1e-6:
        raise SystemExit(planes["XZ"])
    if abs(planes["YZ"][3] - planes["YZ"][0]) > 1e-6:
        raise SystemExit(planes["YZ"])

    tilt = worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "Tilt",
        "plane": "custom",
        "origin_mm": [1.0, 2.0, 3.0],
        "normal": [0.0, 1.0, 1.0],
        "x_dir": [1.0, 0.0, 0.0],
        "profile": {"kind": "circle", "radius_mm": 5.0},
    })
    if not tilt["valid"]:
        raise SystemExit(tilt)
    close(tilt["area_mm2"], math.pi * 25.0, 1e-4, "tilted circle area")
    normal = tilt["plane"]["normal"]
    close(normal[1], normal[2], 1e-9, "tilted normal")

    svg = '''<?xml version="1.0"?>
    <svg xmlns="http://www.w3.org/2000/svg" width="40" height="20" viewBox="0 0 40 20">
      <rect x="0" y="0" width="40" height="20"/>
      <circle cx="20" cy="10" r="4"/>
    </svg>
    '''
    imported = worker.dispatch("solid.sketch", {
        "action": "from_svg",
        "name": "Logo",
        "svg": svg,
        "scale": 1.0,
    })
    if not imported["valid"] or imported["hole_count"] < 1:
        raise SystemExit(imported)
    # The SVG circle is a 24-gon from the shared parser, so allow that chord error.
    close(imported["area_mm2"], 40.0 * 20.0 - math.pi * 16.0, 1.0, "svg area")

    constrained = worker.dispatch("solid.sketch", {
        "action": "constrain",
        "points": {"a": [0.0, 0.0], "b": [3.0, 1.0], "c": [3.2, 4.0]},
        "constraints": [
            {"kind": "horizontal", "a": "a", "b": "b"},
            {"kind": "vertical", "a": "b", "b": "c"},
            {"kind": "distance", "a": "a", "b": "b", "distance_mm": 5.0},
        ],
    })
    if not constrained.get("solved"):
        raise SystemExit(constrained)
    close(constrained["points"]["b"][1], constrained["points"]["a"][1], 1e-6, "horizontal")
    close(constrained["points"]["c"][0], constrained["points"]["b"][0], 1e-6, "vertical")
    close(
        math.hypot(
            constrained["points"]["b"][0] - constrained["points"]["a"][0],
            constrained["points"]["b"][1] - constrained["points"]["a"][1],
        ),
        5.0,
        1e-6,
        "distance",
    )

    listed = worker.dispatch("solid.sketch", {"action": "inspect"})
    if listed["count"] < 6:
        raise SystemExit(listed)

    worker.dispatch("scene.reset", {})
    cleared = worker.dispatch("solid.sketch", {"action": "inspect"})
    if cleared["count"] != 0:
        raise SystemExit(cleared)

    print("BLINDER_SOLID_SKETCH_JSON:" + json.dumps({
        "bridge_area": bridge["area_mm2"],
        "holes": bridge["hole_count"],
        "grown_area": grown["area_mm2"],
        "shrunk_area": shrunk["area_mm2"],
        "svg_holes": imported["hole_count"],
        "svg_area": imported["area_mm2"],
    }))
    """
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_solid_sketch_") as tmp:
        script = os.path.join(tmp, "solid_sketch.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(SCRIPT)
        proc = subprocess.run(
            [args.blinder, "--python", script],
            capture_output=True,
            text=True,
            timeout=180,
        )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"solid sketch test failed ({proc.returncode})")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER):])
    if payload is None:
        raise SystemExit(f"missing {MARKER}\n{proc.stdout}\n{proc.stderr}")
    print(
        f"[PASS] solid_sketch bridge_area={payload['bridge_area']:.3f} "
        f"holes={payload['holes']} svg_holes={payload['svg_holes']}"
    )


if __name__ == "__main__":
    main()
