#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Datum mates and B-Rep assembly clearance, in millimeters."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap

MARKER = "BLINDER_SOLID_ASSEMBLY_JSON:"

SCRIPT = textwrap.dedent(
    """\
    import json

    import blinder
    from blinder.solid import store
    from blinder.solid import build
    from blinder.worker import BlinderWorker, WorkerConfig

    worker = BlinderWorker(WorkerConfig())
    worker.dispatch("scene.reset", {})

    def close(actual, expected, tol, label):
        if abs(actual - expected) > tol:
            raise SystemExit(f"{label}: {actual} != {expected}")

    plate = worker.dispatch("solid.create", {
        "name": "Plate", "kind": "box", "size_mm": [16.0, 12.0, 1.0],
    })
    bore = worker.dispatch("solid.create", {
        "name": "Bore", "kind": "cylinder", "radius_mm": 0.55, "height_mm": 3.0,
        "origin_mm": [8.0, 6.0, -1.0],
    })
    plate = worker.dispatch("solid.boolean", {
        "operation": "cut", "name": "Plate", "tool": "Bore", "keep_tools": False,
    })
    if not plate.get("valid") or plate["volume_mm3"] <= 0.0:
        raise SystemExit(plate)

    worker.dispatch("solid.mate", {
        "kind": "define", "name": "Plate", "datum": "bore_axis", "datum_kind": "axis",
        "origin_mm": [8.0, 6.0, 0.0], "direction": [0.0, 0.0, 1.0],
    })
    worker.dispatch("solid.mate", {
        "kind": "define", "name": "Plate", "datum": "top_plane", "datum_kind": "plane",
        "origin_mm": [8.0, 6.0, 1.0], "normal": [0.0, 0.0, 1.0],
    })
    worker.dispatch("solid.mate", {
        "kind": "define", "name": "Plate", "datum": "shoulder", "datum_kind": "shoulder",
        "origin_mm": [8.0, 6.0, 1.0], "normal": [0.0, 0.0, 1.0], "radius_mm": 0.55,
    })

    jewel = worker.dispatch("solid.fastener", {
        "kind": "jewel_bearing",
        "name": "Jewel",
        "outer_radius_mm": 0.50,
        "bore_radius_mm": 0.12,
        "height_mm": 0.40,
        "oil_sink_radius_mm": 0.28,
        "oil_sink_depth_mm": 0.06,
    })
    if "shoulder" not in jewel.get("datums", {}):
        raise SystemExit(f"jewel datums missing: {jewel.get('datums')}")

    worker.dispatch("solid.mate", {
        "kind": "coaxial", "name": "Jewel", "target": "Plate",
        "moving_datum": "shoulder", "target_datum": "bore_axis",
        "auto_tessellate": True,
    })
    worker.dispatch("solid.mate", {
        "kind": "flush", "name": "Jewel", "target": "Plate",
        "moving_datum": "shoulder", "target_datum": "shoulder",
        "flip": True, "auto_tessellate": True,
    })

    wheel = worker.dispatch("solid.gear", {
        "kind": "involute",
        "name": "Wheel",
        "teeth": 48,
        "module_mm": 0.2,
        "thickness_mm": 0.4,
        "bore_radius_mm": 0.4,
        "mate_teeth": 12,
    })
    close(wheel["pitch_radius_mm"], 4.8, 1e-9, "wheel pitch")
    if "pitch_axis" not in wheel.get("datums", {}):
        raise SystemExit(f"wheel datums missing: {wheel.get('datums')}")
    worker.dispatch("solid.mate", {
        "kind": "coaxial", "name": "Wheel", "target": "Jewel",
        "moving_datum": "pitch_axis", "target_datum": "axis",
        "auto_tessellate": True,
    })
    worker.dispatch("solid.mate", {
        "kind": "flush", "name": "Wheel", "target": "Plate",
        "moving_datum": "bottom_plane", "target_datum": "top_plane",
        "offset_mm": 0.1, "auto_tessellate": True,
    })

    pinion = worker.dispatch("solid.gear", {
        "kind": "involute",
        "name": "Pinion",
        "teeth": 12,
        "module_mm": 0.2,
        "thickness_mm": 0.4,
        "bore_radius_mm": 0.25,
        "mate_teeth": 48,
    })
    close(pinion["pitch_radius_mm"], 1.2, 1e-9, "pinion pitch")
    mated = worker.dispatch("solid.mate", {
        "kind": "pitch_tangent", "name": "Pinion", "target": "Wheel",
        "angle_deg": 0.0, "auto_tessellate": True,
    })
    close(mated["mate"]["center_distance_mm"], 6.0, 1e-9, "mate center")

    wheel_axis = store.get("Wheel").datums["pitch_axis"]["origin_mm"]
    pinion_axis = store.get("Pinion").datums["pitch_axis"]["origin_mm"]
    dx = pinion_axis[0] - wheel_axis[0]
    dy = pinion_axis[1] - wheel_axis[1]
    center = (dx * dx + dy * dy) ** 0.5
    close(center, 6.0, 1e-6, "placed center")

    check = worker.dispatch("solid.assembly_check", {
        "names": ["Plate", "Jewel", "Wheel", "Pinion"],
        "contact_tolerance_mm": 0.02,
    })
    if not check["passed"] or check["penetrations"]:
        raise SystemExit(f"assembly should clear: {check}")
    if not check["mate_status"] or not all(item["satisfied"] for item in check["mate_status"]):
        raise SystemExit(f"mates unsatisfied: {check['mate_status']}")

    pinion_obj = blinder.data.objects.get("Pinion")
    if pinion_obj is None or pinion_obj.get("blinder_socket_parent") != "Wheel":
        raise SystemExit("pinion mesh is missing its socket parent")
    jewel_obj = blinder.data.objects.get("Jewel")
    if jewel_obj is None or jewel_obj.get("blinder_socket_parent") != "Plate":
        raise SystemExit("jewel mesh is missing its socket parent")

    extracted = worker.dispatch("scene_ir.extract", {})
    assembly = extracted.get("assembly") or {}
    if not assembly.get("mates"):
        raise SystemExit(f"scene IR missing assembly mates: {extracted.keys()}")
    socketed = {
        item["name"]: item.get("socket_parent")
        for item in extracted.get("objects", [])
        if item.get("socket_parent")
    }
    if socketed.get("Pinion") != "Wheel" or socketed.get("Jewel") != "Plate":
        raise SystemExit(f"scene IR socket parents: {socketed}")

    from blinder import spatial
    spatial_report = spatial.check_intersections(
        respect_socket_metadata=True, include_socketed=True, include_contact_report=True,
    )
    declared = {
        tuple(sorted(pair))
        for pair in (check.get("socket_pairs") or [])
    }
    if ("Pinion", "Wheel") not in declared and ("Wheel", "Pinion") not in declared:
        raise SystemExit(f"socket pairs missing gear mate: {check.get('socket_pairs')}")

    record = store.get("Pinion")
    record.shape = build.translate(record.shape, (-0.5, 0.0, 0.0))
    shifted = {}
    for key, datum in record.datums.items():
        item = dict(datum)
        origin = list(item["origin_mm"])
        origin[0] -= 0.5
        item["origin_mm"] = origin
        shifted[key] = item
    record.datums = shifted
    store.put(record)

    collided = worker.dispatch("solid.assembly_check", {
        "names": ["Plate", "Jewel", "Wheel", "Pinion"],
        "contact_tolerance_mm": 0.02,
    })
    if collided["passed"]:
        raise SystemExit(f"shifted pinion should fail: {collided}")
    hits = [
        item for item in collided["penetrations"]
        if {item["a"], item["b"]} == {"Wheel", "Pinion"}
    ]
    if not hits or hits[0]["overlap_volume_mm3"] <= 0.0:
        raise SystemExit(f"collision volume missing: {collided}")

    worker.dispatch("scene.reset", {})
    worker.dispatch("solid.create", {"name": "Host", "kind": "cylinder", "radius_mm": 2.0, "height_mm": 4.0})
    worker.dispatch("solid.create", {"name": "Pin", "kind": "cylinder", "radius_mm": 1.0, "height_mm": 6.0})
    worker.dispatch("solid.mate", {
        "kind": "define", "name": "Host", "datum": "axis", "datum_kind": "axis",
        "origin_mm": [0.0, 0.0, 0.0], "direction": [0.0, 0.0, 1.0],
    })
    worker.dispatch("solid.mate", {
        "kind": "define", "name": "Pin", "datum": "axis", "datum_kind": "axis",
        "origin_mm": [0.0, 0.0, 0.0], "direction": [0.0, 0.0, 1.0],
    })
    worker.dispatch("solid.mate", {
        "kind": "coaxial", "name": "Pin", "target": "Host",
        "moving_datum": "axis", "target_datum": "axis", "axial_offset_mm": 0.0,
    })
    aligned = worker.dispatch("solid.assembly_check", {"names": ["Host", "Pin"]})
    coaxial_rows = [item for item in aligned["mate_status"] if item["kind"] == "coaxial"]
    if not coaxial_rows or not coaxial_rows[-1]["satisfied"]:
        raise SystemExit(f"aligned coaxial should pass: {aligned}")
    pin = store.get("Pin")
    pin.shape = build.translate(pin.shape, (0.0, 0.0, 1.5))
    shifted = {}
    for key, datum in pin.datums.items():
        item = dict(datum)
        origin = list(item["origin_mm"])
        origin[2] += 1.5
        item["origin_mm"] = origin
        shifted[key] = item
    pin.datums = shifted
    store.put(pin)
    mismatched = worker.dispatch("solid.assembly_check", {"names": ["Host", "Pin"]})
    coaxial_bad = [item for item in mismatched["mate_status"] if item["kind"] == "coaxial"]
    if not coaxial_bad or coaxial_bad[-1]["satisfied"]:
        raise SystemExit(f"axial offset mismatch must not satisfy coaxial: {mismatched}")

    print("BLINDER_SOLID_ASSEMBLY_JSON:" + json.dumps({
        "center_mm": center,
        "passed": check["passed"],
        "mate_count": len(check["mate_status"]),
        "overlap_mm3": hits[0]["overlap_volume_mm3"],
        "clear_pairs": len(check["pair_distances"]),
        "spatial_intersections": len(spatial_report.get("intersections") or []),
    }))
    """
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_solid_assembly_") as tmp:
        script = os.path.join(tmp, "solid_assembly.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(SCRIPT)
        proc = subprocess.run(
            [args.blinder, "--python", script],
            capture_output=True,
            text=True,
            timeout=360,
        )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"solid assembly test failed ({proc.returncode})")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER):])
    if payload is None:
        raise SystemExit(f"missing {MARKER}\n{proc.stdout}\n{proc.stderr}")
    print(
        f"[PASS] solid_assembly center={payload['center_mm']:.4f} "
        f"mates={payload['mate_count']} overlap={payload['overlap_mm3']:.6f}"
    )


if __name__ == "__main__":
    main()
