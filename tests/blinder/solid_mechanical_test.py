#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Gear, fastener, and pattern generators in millimeters."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap

MARKER = "BLINDER_SOLID_MECHANICAL_JSON:"

SCRIPT = textwrap.dedent(
    """\
    import json

    from nanocct.BRepAlgoAPI import BRepAlgoAPI_Common
    from nanocct.BRepCheck import BRepCheck_Analyzer
    from nanocct.BRepGProp import BRepGProp
    from nanocct.GProp import GProp_GProps

    from blinder.solid import store
    from blinder.worker import BlinderWorker, WorkerConfig

    worker = BlinderWorker(WorkerConfig())
    worker.dispatch("scene.reset", {})

    def close(actual, expected, tol, label):
        if abs(actual - expected) > tol:
            raise SystemExit(f"{label}: {actual} != {expected}")

    def solid_ok(result, label):
        if not result.get("valid") or result["counts"]["solids"] < 1 or result["volume_mm3"] <= 0.0:
            raise SystemExit(f"{label}: {result}")
        if not BRepCheck_Analyzer(store.get(result["name"]).shape).IsValid():
            raise SystemExit(f"{label} failed BRepCheck_Analyzer")

    def volume(shape):
        props = GProp_GProps()
        BRepGProp.VolumeProperties_s(shape, props)
        return abs(float(props.Mass()))

    wheel = worker.dispatch("solid.gear", {
        "kind": "involute",
        "name": "Wheel",
        "teeth": 48,
        "module_mm": 0.2,
        "thickness_mm": 0.4,
        "bore_radius_mm": 0.4,
        "mate_teeth": 12,
    })
    solid_ok(wheel, "involute wheel")
    close(wheel["pitch_radius_mm"], 4.8, 1e-9, "wheel pitch")
    close(wheel["meshing_center_distance_mm"], 6.0, 1e-9, "center distance")
    if wheel["base_radius_mm"] <= 0.0 or wheel["outer_radius_mm"] <= wheel["pitch_radius_mm"]:
        raise SystemExit(wheel)

    pinion_meta = worker.dispatch("solid.gear", {
        "kind": "involute",
        "name": "PinionMeta",
        "teeth": 12,
        "module_mm": 0.2,
        "thickness_mm": 0.4,
        "bore_radius_mm": 0.25,
        "mate_teeth": 48,
    })
    solid_ok(pinion_meta, "involute pinion meta")
    close(pinion_meta["meshing_center_distance_mm"], (48 + 12) * 0.2 / 2.0, 1e-9, "pinion center")
    pinion = worker.dispatch("solid.gear", {
        "kind": "involute",
        "name": "Pinion",
        "teeth": 12,
        "module_mm": 0.2,
        "thickness_mm": 0.4,
        "bore_radius_mm": 0.25,
        "origin_mm": [pinion_meta["meshing_center_distance_mm"], 0.0, 0.0],
        "rotation_deg": [0.0, 0.0, pinion_meta["meshing_phase_offset_deg"]],
    })
    solid_ok(pinion, "placed pinion")
    common = BRepAlgoAPI_Common(store.get("Wheel").shape, store.get("Pinion").shape)
    if not common.IsDone():
        raise SystemExit("gear mesh boolean failed")
    overlap = volume(common.Shape())
    if overlap > 1e-6:
        raise SystemExit(f"meshing gears overlap by {overlap} mm^3")

    cycloidal = worker.dispatch("solid.gear", {
        "kind": "cycloidal",
        "name": "Cycloidal",
        "teeth": 60,
        "module_mm": 0.15,
        "thickness_mm": 0.3,
        "bore_radius_mm": 0.3,
        "spokes": 5,
        "rim_width_mm": 0.25,
        "hub_radius_mm": 0.55,
    })
    solid_ok(cycloidal, "cycloidal wheel")

    escape = worker.dispatch("solid.gear", {
        "kind": "escape_wheel",
        "name": "Escape",
        "teeth": 15,
        "outer_radius_mm": 2.5,
        "thickness_mm": 0.25,
        "bore_radius_mm": 0.2,
        "spokes": 5,
    })
    solid_ok(escape, "escape wheel")

    fork = worker.dispatch("solid.gear", {
        "kind": "pallet_fork",
        "name": "Fork",
        "thickness_mm": 0.25,
        "bore_radius_mm": 0.12,
        "center_to_escape_mm": 3.0,
    })
    solid_ok(fork, "pallet fork")

    screw = worker.dispatch("solid.fastener", {
        "kind": "slotted_screw",
        "name": "Screw",
        "head_radius_mm": 0.6,
        "head_height_mm": 0.3,
        "shank_radius_mm": 0.3,
        "shank_length_mm": 1.0,
        "slot_width_mm": 0.15,
        "slot_depth_mm": 0.15,
        "head_chamfer_mm": 0.05,
        "tip_chamfer_mm": 0.05,
    })
    solid_ok(screw, "screw")
    screw_mesh = worker.dispatch("solid.tessellate", {
        "name": "Screw", "linear_deflection_mm": 0.03, "angular_deflection_deg": 12.0,
    })
    if not screw_mesh["watertight"] or screw_mesh["units"] != "m":
        raise SystemExit(screw_mesh)

    jewel = worker.dispatch("solid.fastener", {
        "kind": "jewel_bearing",
        "name": "Jewel",
        "outer_radius_mm": 0.5,
        "bore_radius_mm": 0.12,
        "height_mm": 0.25,
        "oil_sink_radius_mm": 0.28,
        "oil_sink_depth_mm": 0.06,
    })
    solid_ok(jewel, "jewel")
    jewel_mesh = worker.dispatch("solid.tessellate", {
        "name": "Jewel", "linear_deflection_mm": 0.02, "angular_deflection_deg": 12.0,
    })
    if not jewel_mesh["watertight"] or jewel_mesh["units"] != "m":
        raise SystemExit(jewel_mesh)

    seed = worker.dispatch("solid.create", {
        "name": "Seed", "kind": "box", "size_mm": [1.0, 0.4, 0.3], "origin_mm": [2.0, -0.2, 0.0],
    })
    polar = worker.dispatch("solid.pattern", {
        "kind": "polar", "name": "Polar", "source": "Seed", "count": 6, "fuse": True,
    })
    solid_ok(polar, "polar pattern")
    close(polar["volume_mm3"], seed["volume_mm3"] * 6.0, 1e-6, "polar volume")

    linear = worker.dispatch("solid.pattern", {
        "kind": "linear",
        "name": "Linear",
        "source": "Seed",
        "count": 4,
        "direction": [0.0, 1.0, 0.0],
        "spacing_mm": 1.0,
        "fuse": True,
    })
    solid_ok(linear, "linear pattern")
    close(linear["volume_mm3"], seed["volume_mm3"] * 4.0, 1e-6, "linear volume")

    print("BLINDER_SOLID_MECHANICAL_JSON:" + json.dumps({
        "wheel_volume": wheel["volume_mm3"],
        "pinion_volume": pinion["volume_mm3"],
        "overlap_mm3": overlap,
        "phase_deg": pinion_meta["meshing_phase_offset_deg"],
        "center_mm": pinion_meta["meshing_center_distance_mm"],
        "cycloidal_volume": cycloidal["volume_mm3"],
        "escape_volume": escape["volume_mm3"],
        "fork_volume": fork["volume_mm3"],
        "screw_volume": screw["volume_mm3"],
        "jewel_volume": jewel["volume_mm3"],
        "polar_volume": polar["volume_mm3"],
        "linear_volume": linear["volume_mm3"],
        "screw_watertight": screw_mesh["watertight"],
        "jewel_watertight": jewel_mesh["watertight"],
    }))
    """
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_solid_mechanical_") as tmp:
        script = os.path.join(tmp, "solid_mechanical.py")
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
        raise SystemExit(f"solid mechanical test failed ({proc.returncode})")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER):])
    if payload is None:
        raise SystemExit(f"missing {MARKER}\n{proc.stdout}\n{proc.stderr}")
    print(
        f"[PASS] solid_mechanical overlap={payload['overlap_mm3']:.6f} "
        f"phase={payload['phase_deg']:.2f} polar={payload['polar_volume']:.3f} "
        f"linear={payload['linear_volume']:.3f}"
    )


if __name__ == "__main__":
    main()
