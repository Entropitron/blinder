#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""B-Rep booleans and edge finishing in millimeters."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap

MARKER = "BLINDER_SOLID_BOOLEAN_FINISH_JSON:"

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

    worker.dispatch("solid.create", {"name": "A", "kind": "box", "size_mm": [10.0, 10.0, 10.0]})
    worker.dispatch("solid.create", {
        "name": "B", "kind": "box", "size_mm": [10.0, 10.0, 10.0], "origin_mm": [5.0, 0.0, 0.0],
    })
    union = worker.dispatch("solid.boolean", {
        "operation": "union", "name": "A", "tool": "B", "output_name": "Union",
    })
    solid_ok(union, "union")
    close(union["volume_mm3"], 1500.0, 1e-4, "union volume")

    worker.dispatch("solid.create", {"name": "CutBase", "kind": "box", "size_mm": [10.0, 10.0, 10.0]})
    cut = worker.dispatch("solid.boolean", {
        "operation": "cut", "name": "CutBase", "tool": "B", "output_name": "Cut",
    })
    solid_ok(cut, "cut")
    close(cut["volume_mm3"], 500.0, 1e-4, "cut volume")

    worker.dispatch("solid.create", {"name": "CommonBase", "kind": "box", "size_mm": [10.0, 10.0, 10.0]})
    common = worker.dispatch("solid.boolean", {
        "operation": "intersect", "name": "CommonBase", "tool": "B", "output_name": "Common",
    })
    solid_ok(common, "intersect")
    close(common["volume_mm3"], 500.0, 1e-4, "intersect volume")

    worker.dispatch("solid.create", {"name": "Plate", "kind": "box", "size_mm": [20.0, 20.0, 3.0]})
    worker.dispatch("solid.create", {
        "name": "HoleA", "kind": "cylinder", "radius_mm": 2.0, "height_mm": 5.0,
        "origin_mm": [6.0, 10.0, -1.0],
    })
    worker.dispatch("solid.create", {
        "name": "HoleB", "kind": "cylinder", "radius_mm": 2.0, "height_mm": 5.0,
        "origin_mm": [14.0, 10.0, -1.0],
    })
    holes = worker.dispatch("solid.boolean", {
        "operation": "cut",
        "name": "Plate",
        "tools": ["HoleA", "HoleB"],
        "output_name": "Holed",
        "keep_tools": False,
    })
    solid_ok(holes, "multi-cut")
    close(holes["volume_mm3"], 20.0 * 20.0 * 3.0 - 2.0 * math.pi * 4.0 * 3.0, 1e-3, "multi-cut volume")
    leftover = worker.dispatch("solid.inspect", {})
    names = {item["name"] for item in leftover["solids"]}
    if "HoleA" in names or "HoleB" in names:
        raise SystemExit(f"keep_tools false left tools: {sorted(names)}")

    worker.dispatch("solid.create", {"name": "Box", "kind": "box", "size_mm": [10.0, 10.0, 10.0]})
    inspected = worker.dispatch("solid.inspect", {"name": "Box"})
    if inspected["counts"]["edges"] != 12 or inspected["edge_summary"]["count"] != 12:
        raise SystemExit(inspected["edge_summary"])
    if any(len(edge["faces"]) != 2 or -1 in edge["faces"] for edge in inspected["edges"]):
        raise SystemExit(inspected["edges"])

    vertical = worker.dispatch("solid.finish", {
        "operation": "fillet",
        "name": "Box",
        "selector": "vertical",
        "radius_mm": 1.0,
        "output_name": "VerticalFillet",
    })
    solid_ok(vertical, "vertical fillet")
    if vertical["matched_edges"] != 4:
        raise SystemExit(vertical)
    close(vertical["volume_mm3"], 1000.0 - 40.0 * (1.0 - math.pi / 4.0), 1e-3, "vertical fillet volume")
    if vertical["volume_mm3"] >= 1000.0:
        raise SystemExit("vertical fillet did not reduce volume")

    worker.dispatch("solid.create", {"name": "BoxAll", "kind": "box", "size_mm": [10.0, 10.0, 10.0]})
    all_fillet = worker.dispatch("solid.finish", {
        "operation": "fillet",
        "name": "BoxAll",
        "selector": "all",
        "radius_mm": 0.5,
        "output_name": "AllFillet",
    })
    solid_ok(all_fillet, "all fillet")
    if all_fillet["matched_edges"] != 12 or all_fillet["volume_mm3"] >= 1000.0:
        raise SystemExit(all_fillet)

    worker.dispatch("solid.sketch", {
        "action": "create",
        "name": "Bridge",
        "plane": "XY",
        "profile": {"kind": "rectangle", "width_mm": 16.0, "height_mm": 6.0, "center_mm": [0.0, 0.0]},
        "holes": [
            {"kind": "circle", "center_mm": [-4.0, 0.0], "radius_mm": 1.2},
            {"kind": "circle", "center_mm": [4.0, 0.0], "radius_mm": 1.2},
        ],
    })
    bridge = worker.dispatch("solid.feature", {
        "operation": "extrude", "name": "Bridge", "sketch": "Bridge", "distance_mm": 2.0,
    })
    solid_ok(bridge, "bridge")
    bridge_info = worker.dispatch("solid.inspect", {"name": "Bridge"})
    top_indices = [
        edge["index"] for edge in bridge_info["edges"]
        if abs(edge["midpoint_mm"][2] - bridge_info["bbox_mm"][5]) <= 0.01
    ]
    if len(top_indices) != 6:
        raise SystemExit(f"bridge top edges {top_indices}")

    anglage = worker.dispatch("solid.finish", {
        "operation": "chamfer",
        "name": "Bridge",
        "selector": "top",
        "distance_mm": 0.15,
        "angle_deg": 45.0,
        "output_name": "Anglage",
        "auto_tessellate": True,
    })
    solid_ok(anglage, "anglage")
    if anglage["matched_edges"] != 6:
        raise SystemExit(anglage)
    if anglage["volume_mm3"] >= bridge["volume_mm3"]:
        raise SystemExit("anglage did not reduce volume")
    if anglage["counts"]["faces"] <= bridge["counts"]["faces"]:
        raise SystemExit(anglage["counts"])
    mesh = worker.dispatch("solid.tessellate", {
        "name": "Anglage", "linear_deflection_mm": 0.05, "angular_deflection_deg": 12.0,
    })
    if not mesh["watertight"] or mesh["units"] != "m" or mesh["triangles"] <= 0:
        raise SystemExit(mesh)
    close(mesh["bbox_m"][5] - mesh["bbox_m"][2], 0.002, 2e-5, "anglage height meters")
    if not anglage.get("mesh", {}).get("watertight"):
        raise SystemExit(anglage.get("mesh"))

    worker.dispatch("solid.feature", {
        "operation": "extrude", "name": "BridgeFine", "sketch": "Bridge", "distance_mm": 2.0,
    })
    fine = worker.dispatch("solid.finish", {
        "operation": "chamfer",
        "name": "BridgeFine",
        "selector": "top",
        "distance_mm": 0.02,
        "angle_deg": 45.0,
        "tolerance_mm": 0.02,
        "output_name": "FineAnglage",
    })
    solid_ok(fine, "fine anglage")
    if fine["matched_edges"] != 6:
        raise SystemExit(fine)
    fine_mesh = worker.dispatch("solid.tessellate", {
        "name": "FineAnglage", "linear_deflection_mm": 0.02, "angular_deflection_deg": 10.0,
    })
    if not fine_mesh["watertight"]:
        raise SystemExit(fine_mesh)

    indexed = worker.dispatch("solid.finish", {
        "operation": "chamfer",
        "name": "Bridge",
        "selector": "indices",
        "indices": top_indices,
        "distance_mm": 0.1,
        "output_name": "Indexed",
    })
    solid_ok(indexed, "indices chamfer")
    if indexed["matched_edges"] != 6:
        raise SystemExit(indexed)

    outer = worker.dispatch("solid.finish", {
        "operation": "chamfer",
        "name": "Bridge",
        "selector": "outer",
        "distance_mm": 0.1,
        "output_name": "Outer",
    })
    inner = worker.dispatch("solid.finish", {
        "operation": "chamfer",
        "name": "Bridge",
        "selector": "inner",
        "distance_mm": 0.1,
        "output_name": "Inner",
    })
    solid_ok(outer, "outer chamfer")
    solid_ok(inner, "inner chamfer")
    if outer["matched_edges"] != 4 or inner["matched_edges"] != 2:
        raise SystemExit({"outer": outer["matched_edges"], "inner": inner["matched_edges"]})

    # --- V7-3 #6b: skip_failed_edges=True returns cleanly when ALL matched edges fail/skip ---
    import importlib
    from blinder import solid
    solid_boolean = importlib.import_module("blinder.solid.boolean")
    solid_finish = importlib.import_module("blinder.solid.finish")
    from blinder.solid import store as solid_store

    solid.create("StrutCyl", "cylinder", radius_mm=3.0, height_mm=10.0)
    solid.create("StrutCap", "box", size_mm=[8.0, 8.0, 2.0], origin_mm=[-4.0, -4.0, 0.0])
    strut = solid.boolean("union", name="StrutCyl", tool="StrutCap", output_name="UnionedStrut")
    orig_vol = strut["volume_mm3"]

    # Oversized chamfer on all matched edges: every matched edge fails, skip_failed_edges=True must return cleanly
    all_skip_chamfer = solid.finish(
        "chamfer",
        name="UnionedStrut",
        selector="top",
        distance_mm=20.0,
        skip_failed_edges=True,
        output_name="UnionedStrutChamferSkipped",
    )
    solid_ok(all_skip_chamfer, "all-skipped chamfer")
    if all_skip_chamfer["applied_edges"] != [] or all_skip_chamfer["applied_count"] != 0:
        raise SystemExit(f"expected 0 applied edges when all fail: {all_skip_chamfer}")
    if all_skip_chamfer["skipped_count"] != all_skip_chamfer["matched_edges"]:
        raise SystemExit(f"expected all matched edges skipped: {all_skip_chamfer}")
    close(all_skip_chamfer["volume_mm3"], orig_vol, 1e-4, "solid intact after all-skipped chamfer")

    # Oversized fillet on all matched edges with skip_failed_edges=True must also return cleanly
    all_skip_fillet = solid.finish(
        "fillet",
        name="Box",
        selector="top",
        radius_mm=20.0,
        skip_failed_edges=True,
        output_name="BoxFilletSkipped",
    )
    solid_ok(all_skip_fillet, "all-skipped fillet")
    if all_skip_fillet["applied_edges"] != [] or all_skip_fillet["applied_count"] != 0:
        raise SystemExit(f"expected 0 applied edges on all-skipped fillet: {all_skip_fillet}")
    close(all_skip_fillet["volume_mm3"], 1000.0, 1e-4, "box intact after all-skipped fillet")

    # --- V7-3 #7: Non-watertight finish rejection & boolean union refusing silent geometry drop ---
    from nanocct.BRepBuilderAPI import BRepBuilderAPI_MakeSolid, BRepBuilderAPI_Sewing
    from nanocct.TopoDS import Shell

    box_faces = solid_store.indexed_shapes(solid_store.get("Box").shape, "face")
    sew = BRepBuilderAPI_Sewing(1e-6)
    for face in box_faces[:-1]:
        sew.Add(face)
    sew.Perform()
    open_solid = BRepBuilderAPI_MakeSolid(Shell(sew.SewedShape())).Solid()

    # 7a. finish._require_solid rejects a non-watertight solid with clear diagnostics
    finish_rejected = False
    try:
        solid_finish._require_solid(open_solid, "fillet")
    except ValueError as exc:
        finish_rejected = (
            "non-watertight" in str(exc) or "invalid" in str(exc) or "boundary" in str(exc)
        )
    if not finish_rejected:
        raise SystemExit("finish._require_solid failed to reject non-watertight solid")

    # 7b. boolean("union") refuses a non-watertight input instead of silently dropping it
    solid_store.put(solid_store.SolidRecord(name="BrokenBow", shape=open_solid, kind="fillet", recipe={}))
    solid.create("GoodStrut", "box", size_mm=[4.0, 4.0, 10.0], origin_mm=[8.0, 3.0, 0.0])
    union_rejected = False
    try:
        solid.boolean("union", name="BrokenBow", tool="GoodStrut", output_name="BrokenUnion")
    except ValueError as exc:
        union_rejected = "watertight" in str(exc) or "boundary" in str(exc) or "valid" in str(exc)
    if not union_rejected:
        raise SystemExit("boolean('union') failed to reject non-watertight input")

    # 7c. _verify_union_not_dropped catches a union result that silently dropped a larger input
    drop_caught = False
    try:
        solid_boolean._verify_union_not_dropped(
            solid_store.get("GoodStrut").shape,
            [
                ("BigBow", 5000.0, [0.0, 0.0, 0.0, 50.0, 20.0, 11.0]),
                ("GoodStrut", 160.0, [8.0, 3.0, 0.0, 12.0, 7.0, 10.0]),
            ],
        )
    except ValueError as exc:
        drop_caught = "silently dropped" in str(exc)
    if not drop_caught:
        raise SystemExit("_verify_union_not_dropped failed to catch silently dropped input solid")

    print("BLINDER_SOLID_BOOLEAN_FINISH_JSON:" + json.dumps({
        "union_volume": union["volume_mm3"],
        "cut_volume": cut["volume_mm3"],
        "intersect_volume": common["volume_mm3"],
        "holes_volume": holes["volume_mm3"],
        "vertical_fillet_volume": vertical["volume_mm3"],
        "all_fillet_volume": all_fillet["volume_mm3"],
        "anglage_edges": anglage["matched_edges"],
        "anglage_volume": anglage["volume_mm3"],
        "fine_edges": fine["matched_edges"],
        "fine_volume": fine["volume_mm3"],
        "watertight": mesh["watertight"] and fine_mesh["watertight"],
        "triangles": mesh["triangles"],
    }))
    """
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_solid_boolean_finish_") as tmp:
        script = os.path.join(tmp, "solid_boolean_finish.py")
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
        raise SystemExit(f"solid boolean finish test failed ({proc.returncode})")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER):])
    if payload is None:
        raise SystemExit(f"missing {MARKER}\n{proc.stdout}\n{proc.stderr}")
    print(
        f"[PASS] solid_boolean_finish union={payload['union_volume']:.3f} "
        f"holes={payload['holes_volume']:.3f} anglage={payload['anglage_edges']} "
        f"fine={payload['fine_edges']} watertight={payload['watertight']}"
    )


if __name__ == "__main__":
    main()
