#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Solid-kernel proof for the packaged Blinder interpreter.

Builds a box, cuts a cylindrical bore, chamfers one outer edge, and
tessellates the result. Volume is checked against the analytic solid.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap

MARKER = "BLINDER_SOLID_JSON:"

PROOF = textwrap.dedent(
    """\
    import json
    import math

    import nanocct
    import nanocct.BRep as brep
    import nanocct.BRepAdaptor as adapt
    import nanocct.BRepAlgoAPI as algo
    import nanocct.BRepCheck as check
    import nanocct.BRepFilletAPI as fillet
    import nanocct.BRepGProp as gprop
    import nanocct.BRepMesh as mesh
    import nanocct.BRepPrimAPI as prim
    import nanocct.GProp as GProp
    import nanocct.TopAbs as topabs
    import nanocct.TopExp as topexp
    import nanocct.TopLoc as toploc
    import nanocct.TopoDS as topods
    import nanocct.gp as gp
    from blinder.solid.kernel import kernel_info
    from blinder.worker import BlinderWorker, WorkerConfig

    width, depth, height = 20.0, 10.0, 8.0
    radius = 2.0
    chamfer = 1.0

    box = prim.BRepPrimAPI_MakeBox(width, depth, height).Shape()
    cylinder = prim.BRepPrimAPI_MakeCylinder(
        gp.gp_Ax2(gp.gp_Pnt(width * 0.5, depth * 0.5, 0.0), gp.gp_Dir(0.0, 0.0, 1.0)),
        radius,
        height,
    ).Shape()
    cut = algo.BRepAlgoAPI_Cut(box, cylinder)
    cut.Build()
    if not cut.IsDone():
        raise SystemExit("boolean cut failed")
    bored = cut.Shape()

    corner = None
    edges = topexp.TopExp_Explorer(bored, topabs.TopAbs_EDGE)
    while edges.More():
        edge = topods.Edge(edges.Current())
        curve = adapt.BRepAdaptor_Curve(edge)
        ends = (
            curve.Value(curve.FirstParameter()),
            curve.Value(curve.LastParameter()),
        )
        points = {(round(p.X(), 6), round(p.Y(), 6), round(p.Z(), 6)) for p in ends}
        if points == {(0.0, 0.0, 0.0), (0.0, 0.0, height)}:
            corner = edge
            break
        edges.Next()
    if corner is None:
        raise SystemExit("outer vertical edge was not found")

    chamfered = fillet.BRepFilletAPI_MakeChamfer(bored)
    chamfered.Add(chamfer, corner)
    chamfered.Build()
    if not chamfered.IsDone():
        raise SystemExit("chamfer failed")
    shape = chamfered.Shape()
    if shape.IsNull() or not check.BRepCheck_Analyzer(shape).IsValid():
        raise SystemExit("chamfered solid is not a valid shape")

    props = GProp.GProp_GProps()
    gprop.BRepGProp.VolumeProperties_s(shape, props)
    expected = (
        width * depth * height
        - math.pi * radius * radius * height
        - 0.5 * chamfer * chamfer * height
    )

    mesher = mesh.BRepMesh_IncrementalMesh(shape, 0.2)
    mesher.Perform()
    if not mesher.IsDone():
        raise SystemExit("tessellation failed")
    triangles = 0
    faces = topexp.TopExp_Explorer(shape, topabs.TopAbs_FACE)
    while faces.More():
        face = topods.Face(faces.Current())
        location = toploc.TopLoc_Location()
        triangulation = brep.BRep_Tool.Triangulation_s(face, location)
        if triangulation is not None:
            triangles += int(triangulation.NbTriangles())
        faces.Next()

    info = kernel_info()
    reported = BlinderWorker(WorkerConfig()).dispatch("info", {})["solid_kernel"]
    print("BLINDER_SOLID_JSON:" + json.dumps({
        "nanocct_version": nanocct.__version__,
        "kernel": info,
        "reported": reported,
        "volume": props.Mass(),
        "expected": expected,
        "triangles": triangles,
        "valid": True,
    }))
    """
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_solid_") as tmp:
        script = os.path.join(tmp, "solid_proof.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(PROOF)
        proc = subprocess.run(
            [args.blinder, "--python", script],
            capture_output=True,
            text=True,
            timeout=180,
        )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"solid proof failed ({proc.returncode})")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER):])
    if payload is None:
        raise SystemExit(f"missing {MARKER}\n{proc.stdout}")
    kernel = payload["kernel"]
    reported = payload["reported"]
    for label, info in (("kernel_info", kernel), ("blinder_info", reported)):
        if info.get("available") is not True or info.get("backend") != "nanocct":
            raise SystemExit(f"{label} did not report nanocct: {info}")
        if info.get("nanocct_version") != "8.0.2.2" or info.get("occt_version") != "8.0.2":
            raise SystemExit(f"{label} version mismatch: {info}")
    if payload["nanocct_version"] != "8.0.2.2":
        raise SystemExit(payload)
    if abs(payload["volume"] - payload["expected"]) > 1e-4:
        raise SystemExit(
            f"volume {payload['volume']} differs from analytic {payload['expected']}"
        )
    if not payload["valid"] or payload["triangles"] <= 0:
        raise SystemExit(f"tessellation was empty: {payload}")
    print(
        f"[PASS] solid_kernel volume={payload['volume']:.6f} "
        f"triangles={payload['triangles']} nanocct={payload['nanocct_version']}"
    )


if __name__ == "__main__":
    main()
