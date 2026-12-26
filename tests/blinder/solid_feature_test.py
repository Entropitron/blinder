#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Extrude, pocket, revolve, loft, sweep, and shell in millimeters."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap

MARKER = "BLINDER_SOLID_FEATURE_JSON:"

SCRIPT = textwrap.dedent(
    """\
    import json
    import math

    from blinder.worker import BlinderWorker, WorkerConfig

    worker = BlinderWorker(WorkerConfig())
    worker.dispatch("scene.reset", {})

    def close(actual, expected, tol, label):
        if abs(actual - expected) > tol:
            raise SystemExit(f"{label}: {actual} != {expected}")

    def solid_ok(result, label):
        if not result.get("valid") or result["counts"]["solids"] < 1 or result["volume_mm3"] <= 0.0:
            raise SystemExit(f"{label}: {result}")

    # Pad with a circular cutout. Volume is the sketch area times the height.
    pad_sketch = worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "Pad",
        "plane": "XY",
        "profile": {"kind": "rectangle", "width_mm": 10.0, "height_mm": 6.0},
        "holes": [{"kind": "circle", "center_mm": [0.0, 0.0], "radius_mm": 1.0}],
    })
    pad = worker.dispatch("solid.feature", {
        "operation": "extrude",
        "name": "PadSolid",
        "sketch": "Pad",
        "distance_mm": 4.0,
    })
    solid_ok(pad, "extrude")
    close(pad["volume_mm3"], pad_sketch["area_mm2"] * 4.0, 1e-4, "extrude volume")

    # Watch mainplate recess. The sketch sits on the top face and cuts downward.
    worker.dispatch("solid.create", {
        "name": "Plate", "kind": "box", "size_mm": [20.0, 20.0, 3.0],
    })
    recess = worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "Recess",
        "plane": "XY",
        "origin_mm": [10.0, 10.0, 3.0],
        "profile": {"kind": "circle", "center_mm": [0.0, 0.0], "radius_mm": 3.0},
    })
    plate_before = worker.dispatch("solid.inspect", {"name": "Plate"})
    pocket = worker.dispatch("solid.feature", {
        "operation": "pocket",
        "name": "Plate",
        "sketch": "Recess",
        "target": "Plate",
        "depth_mm": 1.0,
    })
    solid_ok(pocket, "pocket")
    close(
        plate_before["volume_mm3"] - pocket["volume_mm3"],
        recess["area_mm2"] * 1.0,
        1e-3,
        "pocket volume",
    )

    # Stepped arbor revolved about Z. Radii 2 mm and 1 mm, each 4 mm tall.
    worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "Arbor",
        "plane": "XZ",
        "profile": {
            "kind": "polygon",
            "points_mm": [[0.0, 0.0], [2.0, 0.0], [2.0, 4.0], [1.0, 4.0], [1.0, 8.0], [0.0, 8.0]],
        },
    })
    arbor = worker.dispatch("solid.feature", {
        "operation": "revolve",
        "name": "ArborSolid",
        "sketch": "Arbor",
        "axis_origin": [0.0, 0.0, 0.0],
        "axis_direction": [0.0, 0.0, 1.0],
        "angle_deg": 360.0,
    })
    solid_ok(arbor, "revolve")
    close(arbor["volume_mm3"], math.pi * (2.0 ** 2 * 4.0 + 1.0 ** 2 * 4.0), 1e-4, "arbor volume")

    worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "LoftA",
        "plane": "XY",
        "profile": {"kind": "circle", "center_mm": [0.0, 0.0], "radius_mm": 4.0},
    })
    worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "LoftB",
        "plane": "XY",
        "origin_mm": [0.0, 0.0, 6.0],
        "profile": {"kind": "regular_polygon", "sides": 6, "radius_mm": 2.5},
    })
    loft = worker.dispatch("solid.feature", {
        "operation": "loft",
        "name": "LoftSolid",
        "sketches": ["LoftA", "LoftB"],
        "ruled": True,
        "solid": True,
    })
    solid_ok(loft, "loft")

    # Balance hairspring: rectangular ribbon on a planar Archimedean spiral.
    worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "Ribbon",
        "plane": "XY",
        "profile": {"kind": "rectangle", "width_mm": 0.12, "height_mm": 0.8},
    })
    spring = worker.dispatch("solid.feature", {
        "operation": "sweep",
        "name": "Spring",
        "sketch": "Ribbon",
        "spine": "spiral",
        "inner_radius_mm": 1.5,
        "outer_radius_mm": 4.0,
        "turns": 3.0,
        "plane": "XY",
        "mode": "fixed_binormal",
    })
    solid_ok(spring, "spring")
    spring_mesh = worker.dispatch("solid.tessellate", {
        "name": "Spring",
        "linear_deflection_mm": 0.04,
        "angular_deflection_deg": 12.0,
    })
    if not spring_mesh["watertight"] or spring_mesh["triangles"] <= 0:
        raise SystemExit(spring_mesh)
    spring_box = spring_mesh["bbox_m"]
    close(spring_box[5] - spring_box[2], 0.0008, 2e-5, "spring height")
    if spring_box[3] < 0.0039 or spring_box[0] > -0.0034:
        raise SystemExit(f"spring bbox {spring_box}")

    # Circular wire swept on a helix.
    worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "Wire",
        "plane": "XY",
        "profile": {"kind": "circle", "center_mm": [0.0, 0.0], "radius_mm": 0.35},
    })
    helix = worker.dispatch("solid.feature", {
        "operation": "sweep",
        "name": "Helix",
        "sketch": "Wire",
        "spine": "helix",
        "radius_mm": 3.0,
        "pitch_mm": 1.5,
        "turns": 3.0,
    })
    solid_ok(helix, "helix")
    helix_mesh = worker.dispatch("solid.tessellate", {
        "name": "Helix",
        "linear_deflection_mm": 0.04,
        "angular_deflection_deg": 12.0,
    })
    if not helix_mesh["watertight"] or helix_mesh["triangles"] <= 0:
        raise SystemExit(helix_mesh)
    helix_box = helix_mesh["bbox_m"]
    close(helix_box[3] - helix_box[0], 0.0067, 1.5e-4, "helix x span")
    close(helix_box[4] - helix_box[1], 0.0067, 1.5e-4, "helix y span")
    close(helix_box[5] - helix_box[2], 0.0052, 1.5e-4, "helix z span")

    # Open box shell, top removed, 1 mm walls.
    worker.dispatch("solid.create", {
        "name": "Case", "kind": "box", "size_mm": [20.0, 12.0, 8.0],
    })
    shell = worker.dispatch("solid.feature", {
        "operation": "shell",
        "name": "Case",
        "target": "Case",
        "thickness_mm": -1.0,
        "remove_faces": "top",
    })
    solid_ok(shell, "shell")
    close(shell["volume_mm3"], 20.0 * 12.0 * 8.0 - 18.0 * 10.0 * 7.0, 1e-3, "shell volume")

    short_sketch = worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "ShortCap",
        "plane": "XY",
        "segments": [
            {"kind": "line", "from_mm": [0.0, 0.0], "to_mm": [6.0, 0.0]},
            {"kind": "tangent_arc", "end_mm": [6.0, 4.0], "sweep": "short"},
            {"kind": "line", "to_mm": [0.0, 4.0]},
            {"kind": "line", "to_mm": [0.0, 0.0]},
        ],
    })
    default_sketch = worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "DefaultCap",
        "plane": "XY",
        "segments": [
            {"kind": "line", "from_mm": [0.0, 0.0], "to_mm": [6.0, 0.0]},
            {"kind": "tangent_arc", "end_mm": [6.0, 4.0]},
            {"kind": "line", "to_mm": [0.0, 4.0]},
            {"kind": "line", "to_mm": [0.0, 0.0]},
        ],
    })
    close(default_sketch["area_mm2"], short_sketch["area_mm2"], 1e-6, "shortest sweep default")
    try:
        worker.dispatch("solid.sketch", {
            "action": "create",
            "name": "BadCap",
            "plane": "XY",
            "segments": [
                {"kind": "line", "from_mm": [0.0, 0.0], "to_mm": [6.0, 0.0]},
                {"kind": "tangent_arc", "end_mm": [6.0, 4.0], "clockwise": True},
                {"kind": "line", "to_mm": [0.0, 4.0]},
                {"kind": "line", "to_mm": [0.0, 0.0]},
            ],
        })
    except Exception:
        pass
    else:
        raise SystemExit("clockwise hint should reject the default tangent arc")
    short_solid = worker.dispatch("solid.feature", {
        "operation": "extrude", "name": "ShortSolid", "sketch": "ShortCap", "distance_mm": 2.0,
    })
    solid_ok(short_solid, "short tangent extrude")

    print("BLINDER_SOLID_FEATURE_JSON:" + json.dumps({
        "extrude_volume": pad["volume_mm3"],
        "pocket_volume": pocket["volume_mm3"],
        "arbor_volume": arbor["volume_mm3"],
        "loft_volume": loft["volume_mm3"],
        "spring_volume": spring["volume_mm3"],
        "helix_volume": helix["volume_mm3"],
        "shell_volume": shell["volume_mm3"],
        "spring_triangles": spring_mesh["triangles"],
        "helix_triangles": helix_mesh["triangles"],
    }))
    """
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_solid_feature_") as tmp:
        script = os.path.join(tmp, "solid_feature.py")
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
        raise SystemExit(f"solid feature test failed ({proc.returncode})")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER):])
    if payload is None:
        raise SystemExit(f"missing {MARKER}\n{proc.stdout}\n{proc.stderr}")
    print(
        f"[PASS] solid_feature extrude={payload['extrude_volume']:.3f} "
        f"pocket={payload['pocket_volume']:.3f} arbor={payload['arbor_volume']:.3f} "
        f"shell={payload['shell_volume']:.3f}"
    )


if __name__ == "__main__":
    main()
