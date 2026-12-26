#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""STEP import and export of millimeter B-Rep solids."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap

MARKER = "BLINDER_SOLID_STEP_IO_JSON:"

SCRIPT = textwrap.dedent(
    """\
    import json
    import os
    import tempfile

    from nanocct.BRepCheck import BRepCheck_Analyzer

    from blinder.solid import store
    from blinder.worker import BlinderWorker, WorkerConfig

    worker = BlinderWorker(WorkerConfig())
    worker.dispatch("scene.reset", {})

    def close(actual, expected, tol, label):
        if abs(actual - expected) > tol:
            raise SystemExit(f"{label}: {actual} != {expected}")

    def expect_error(label, method, params):
        try:
            worker.dispatch(method, params)
        except Exception as exc:
            text = str(exc).lower()
            if not text:
                raise SystemExit(f"{label}: empty error")
            return text
        raise SystemExit(f"{label}: expected an error")

    tmp = tempfile.mkdtemp(prefix="blinder_step_")
    worker.dispatch("solid.create", {
        "name": "Block", "kind": "box", "size_mm": [10.0, 8.0, 6.0],
    })
    finished = worker.dispatch("solid.finish", {
        "operation": "fillet", "name": "Block", "selector": "vertical", "radius_mm": 0.6,
    })
    finished = worker.dispatch("solid.finish", {
        "operation": "chamfer", "name": "Block", "selector": "top", "distance_mm": 0.3,
    })
    before = worker.dispatch("solid.inspect", {"name": "Block"})
    step_path = os.path.join(tmp, "block.step")
    exported = worker.dispatch("solid.export_step", {
        "filepath": step_path, "name": "Block", "schema": "AP214",
    })
    if exported["solid_count"] != 1 or exported["file_size_bytes"] <= 0 or exported["units"] != "MM":
        raise SystemExit(exported)
    header = open(step_path, encoding="utf-8", errors="replace").read()
    if "MILLI" not in header or "METRE" not in header:
        raise SystemExit("STEP file is missing millimeter units")

    worker.dispatch("scene.reset", {})
    imported = worker.dispatch("solid.import_step", {
        "filepath": step_path, "auto_tessellate": True,
        "linear_deflection_mm": 0.05, "angular_deflection_deg": 12.0,
    })
    if imported["solid_count"] != 1 or imported["imported_names"] != ["Block"]:
        raise SystemExit(imported)
    after = worker.dispatch("solid.inspect", {"name": "Block"})
    close(after["volume_mm3"], before["volume_mm3"], 1e-3, "roundtrip volume")
    for axis in range(6):
        close(after["bbox_mm"][axis], before["bbox_mm"][axis], 1e-3, f"bbox {axis}")
    if after["counts"]["faces"] != before["counts"]["faces"]:
        raise SystemExit(f"face count {after['counts']['faces']} != {before['counts']['faces']}")
    if not after["valid"] or not BRepCheck_Analyzer(store.get("Block").shape).IsValid():
        raise SystemExit(after)
    if imported.get("warnings"):
        raise SystemExit(imported["warnings"])

    worker.dispatch("scene.reset", {})
    worker.dispatch("solid.create", {"name": "Plate", "kind": "box", "size_mm": [16.0, 12.0, 1.0]})
    worker.dispatch("solid.create", {
        "name": "Bore", "kind": "cylinder", "radius_mm": 0.55, "height_mm": 3.0,
        "origin_mm": [8.0, 6.0, -1.0],
    })
    worker.dispatch("solid.boolean", {
        "operation": "cut", "name": "Plate", "tool": "Bore", "keep_tools": False,
    })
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
    worker.dispatch("solid.fastener", {
        "kind": "jewel_bearing", "name": "Jewel",
        "outer_radius_mm": 0.50, "bore_radius_mm": 0.12, "height_mm": 0.40,
        "oil_sink_radius_mm": 0.28, "oil_sink_depth_mm": 0.06,
    })
    worker.dispatch("solid.mate", {
        "kind": "coaxial", "name": "Jewel", "target": "Plate",
        "moving_datum": "shoulder", "target_datum": "bore_axis",
    })
    worker.dispatch("solid.mate", {
        "kind": "flush", "name": "Jewel", "target": "Plate",
        "moving_datum": "shoulder", "target_datum": "shoulder", "flip": True,
    })
    worker.dispatch("solid.gear", {
        "kind": "involute", "name": "Wheel", "teeth": 48, "module_mm": 0.2,
        "thickness_mm": 0.4, "bore_radius_mm": 0.4, "mate_teeth": 12,
    })
    worker.dispatch("solid.mate", {
        "kind": "coaxial", "name": "Wheel", "target": "Jewel",
        "moving_datum": "pitch_axis", "target_datum": "axis",
    })
    worker.dispatch("solid.mate", {
        "kind": "flush", "name": "Wheel", "target": "Plate",
        "moving_datum": "bottom_plane", "target_datum": "top_plane", "offset_mm": 0.1,
    })
    worker.dispatch("solid.gear", {
        "kind": "involute", "name": "Pinion", "teeth": 12, "module_mm": 0.2,
        "thickness_mm": 0.4, "bore_radius_mm": 0.25, "mate_teeth": 48,
    })
    worker.dispatch("solid.mate", {
        "kind": "pitch_tangent", "name": "Pinion", "target": "Wheel", "angle_deg": 0.0,
    })
    assembly_names = ["Jewel", "Pinion", "Plate", "Wheel"]
    before_parts = {
        name: worker.dispatch("solid.inspect", {"name": name})
        for name in assembly_names
    }
    assembly_path = os.path.join(tmp, "watch.stp")
    assembly_export = worker.dispatch("solid.export_step", {
        "filepath": assembly_path, "names": assembly_names,
    })
    if assembly_export["exported_names"] != assembly_names or assembly_export["solid_count"] != 4:
        raise SystemExit(assembly_export)

    worker.dispatch("scene.reset", {})
    if store.names():
        raise SystemExit(f"store was not cleared: {store.names()}")
    assembly_import = worker.dispatch("solid.import_step", {
        "filepath": assembly_path,
        "split_solids": True,
        "auto_tessellate": True,
        "linear_deflection_mm": 0.04,
        "angular_deflection_deg": 12.0,
    })
    if sorted(assembly_import["imported_names"]) != assembly_names or assembly_import["solid_count"] != 4:
        raise SystemExit(assembly_import)
    if assembly_import.get("warnings"):
        raise SystemExit(assembly_import["warnings"])
    for name in assembly_names:
        inspected = worker.dispatch("solid.inspect", {"name": name})
        close(inspected["volume_mm3"], before_parts[name]["volume_mm3"], 1e-3, f"{name} volume")
        for axis in range(6):
            close(
                inspected["bbox_mm"][axis],
                before_parts[name]["bbox_mm"][axis],
                1e-3,
                f"{name} bbox {axis}",
            )
        if not inspected["valid"] or not BRepCheck_Analyzer(store.get(name).shape).IsValid():
            raise SystemExit(inspected)
    for mesh in assembly_import.get("meshes") or []:
        if not mesh.get("watertight") or mesh.get("units") != "m":
            raise SystemExit(mesh)
    if len(assembly_import.get("meshes") or []) != 4:
        raise SystemExit(assembly_import)
    check = worker.dispatch("solid.assembly_check", {
        "names": assembly_names, "contact_tolerance_mm": 0.02,
    })
    if not check["passed"] or check["penetrations"]:
        raise SystemExit(check)

    missing = expect_error(
        "missing file",
        "solid.import_step",
        {"filepath": os.path.join(tmp, "missing.step"), "auto_tessellate": False},
    )
    empty_path = os.path.join(tmp, "empty.step")
    open(empty_path, "w", encoding="utf-8").close()
    empty = expect_error(
        "empty file",
        "solid.import_step",
        {"filepath": empty_path, "auto_tessellate": False},
    )
    bad_path = os.path.join(tmp, "bad.step")
    with open(bad_path, "w", encoding="utf-8") as handle:
        handle.write("not a step file\\n")
    invalid = expect_error(
        "invalid file",
        "solid.import_step",
        {"filepath": bad_path, "auto_tessellate": False},
    )
    unknown = expect_error(
        "unknown solid",
        "solid.export_step",
        {"filepath": os.path.join(tmp, "unknown.step"), "name": "NoSuchSolid"},
    )

    worker.dispatch("scene.reset", {})
    worker.dispatch("solid.create", {"name": "Painted", "kind": "box", "size_mm": [6.0, 4.0, 2.0]})
    store.set_color("Painted", [0.2, 0.4, 0.6])
    store.set_layer("Painted", "hardware")
    color_path = os.path.join(tmp, "painted.step")
    color_export = worker.dispatch("solid.export_step", {"filepath": color_path, "name": "Painted"})
    if not color_export.get("colors") or not color_export.get("layers"):
        raise SystemExit(color_export)
    worker.dispatch("scene.reset", {})
    color_import = worker.dispatch("solid.import_step", {
        "filepath": color_path, "auto_tessellate": False,
    })
    if color_import["imported_names"] != ["Painted"]:
        raise SystemExit(color_import)
    painted = store.get("Painted")
    if painted.layer != "hardware":
        raise SystemExit(f"layer {painted.layer}")
    if painted.color is None or abs(painted.color[0] - 0.2) > 0.02:
        raise SystemExit(f"color {painted.color}")

    iges_path = os.path.join(tmp, "painted.igs")
    worker.dispatch("solid.export_iges", {"filepath": iges_path, "name": "Painted"})
    worker.dispatch("scene.reset", {})
    iges_import = worker.dispatch("solid.import_iges", {
        "filepath": iges_path, "auto_tessellate": False,
    })
    if iges_import["solid_count"] != 1 or iges_import["imported_names"] != ["Painted"]:
        raise SystemExit(iges_import)

    worker.dispatch("scene.reset", {})
    worker.dispatch("solid.create", {"name": "Native", "kind": "cylinder", "radius_mm": 2.0, "height_mm": 5.0})
    before_brep = worker.dispatch("solid.inspect", {"name": "Native"})
    brep_path = os.path.join(tmp, "native.brep")
    worker.dispatch("solid.export_brep", {"filepath": brep_path, "name": "Native"})
    worker.dispatch("scene.reset", {})
    brep_import = worker.dispatch("solid.import_brep", {
        "filepath": brep_path, "name": "Native", "auto_tessellate": False,
    })
    after_brep = worker.dispatch("solid.inspect", {"name": "Native"})
    close(after_brep["volume_mm3"], before_brep["volume_mm3"], 1e-4, "brep volume")

    print("BLINDER_SOLID_STEP_IO_JSON:" + json.dumps({
        "volume_mm3": after["volume_mm3"],
        "faces": after["counts"]["faces"],
        "assembly_count": assembly_import["solid_count"],
        "assembly_volume_mm3": assembly_import["total_volume_mm3"],
        "passed": check["passed"],
        "missing": missing,
        "empty": empty,
        "invalid": invalid,
        "unknown": unknown,
        "file_size_bytes": exported["file_size_bytes"],
        "iges_names": iges_import["imported_names"],
        "brep_volume": after_brep["volume_mm3"],
        "layer": painted.layer,
    }))
    """
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_solid_step_") as tmp:
        script = os.path.join(tmp, "solid_step_io.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(SCRIPT)
        proc = subprocess.run(
            [args.blinder, "--python", script],
            capture_output=True,
            text=True,
            timeout=240,
        )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"solid STEP I/O test failed ({proc.returncode})")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER):])
    if payload is None:
        raise SystemExit(f"missing {MARKER}\n{proc.stdout}\n{proc.stderr}")
    print(
        f"[PASS] solid_step_io volume={payload['volume_mm3']:.4f} "
        f"faces={payload['faces']} assembly={payload['assembly_count']} "
        f"passed={payload['passed']}"
    )


if __name__ == "__main__":
    main()
