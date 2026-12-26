#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Solid store, inspection, and per-face tessellation."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap

MARKER = "BLINDER_SOLID_STORE_JSON:"

SCRIPT = textwrap.dedent(
    """\
    import json
    import math
    import os
    import tempfile

    import blinder
    from blinder.solid import store
    from blinder.worker import BlinderWorker, WorkerConfig

    worker = BlinderWorker(WorkerConfig())
    worker.dispatch("scene.reset", {})

    def close(actual, expected, tol, label):
        if abs(actual - expected) > tol:
            raise SystemExit(f"{label}: {actual} != {expected}")

    box = worker.dispatch("solid.create", {
        "name": "Box", "kind": "box", "size_mm": [10.0, 20.0, 30.0], "material": "steel",
    })
    close(box["volume_mm3"], 6000.0, 1e-4, "box volume")
    close(box["area_mm2"], 2.0 * (10 * 20 + 10 * 30 + 20 * 30), 1e-3, "box area")
    if box["counts"]["faces"] != 6 or not box["valid"]:
        raise SystemExit(f"box topology {box['counts']} valid={box['valid']}")
    if {face["type"] for face in box["faces"]} != {"plane"}:
        raise SystemExit(box["faces"])

    cylinder = worker.dispatch("solid.create", {
        "name": "Cylinder", "kind": "cylinder", "radius_mm": 5.0, "height_mm": 12.0,
    })
    close(cylinder["volume_mm3"], math.pi * 25.0 * 12.0, 1e-3, "cylinder volume")
    cyl_types = sorted(face["type"] for face in cylinder["faces"])
    if cyl_types != ["cylinder", "plane", "plane"]:
        raise SystemExit(cyl_types)

    cone = worker.dispatch("solid.create", {
        "name": "Cone", "kind": "cone", "radius_mm": 4.0, "radius2_mm": 0.0, "height_mm": 9.0,
    })
    close(cone["volume_mm3"], math.pi * 16.0 * 9.0 / 3.0, 1e-3, "cone volume")
    if "cone" not in {face["type"] for face in cone["faces"]}:
        raise SystemExit(cone["faces"])

    sphere = worker.dispatch("solid.create", {
        "name": "Sphere", "kind": "sphere", "radius_mm": 3.0,
    })
    close(sphere["volume_mm3"], 4.0 / 3.0 * math.pi * 27.0, 1e-3, "sphere volume")
    close(sphere["area_mm2"], 4.0 * math.pi * 9.0, 1e-2, "sphere area")

    torus = worker.dispatch("solid.create", {
        "name": "Torus", "kind": "torus", "major_radius_mm": 8.0, "minor_radius_mm": 2.0,
    })
    close(torus["volume_mm3"], 2.0 * math.pi ** 2 * 8.0 * 4.0, 1e-2, "torus volume")
    if {face["type"] for face in torus["faces"]} != {"torus"}:
        raise SystemExit(torus["faces"])

    listed = worker.dispatch("solid.inspect", {})
    if listed["count"] != 5:
        raise SystemExit(listed)

    store.set_face_tag("Cylinder", 0, "bore")
    store.set_face_tag("Cylinder", 1, "cap")
    store.set_face_tag("Cylinder", 2, "cap")
    tagged = worker.dispatch("solid.inspect", {"name": "Cylinder"})
    if [face["tag"] for face in tagged["faces"]] != ["bore", "cap", "cap"]:
        raise SystemExit(tagged["faces"])

    mesh = worker.dispatch("solid.tessellate", {
        "name": "Box",
        "linear_deflection_mm": 0.2,
        "angular_deflection_deg": 15.0,
        "mesh_name": "BoxMesh",
    })
    if not mesh["watertight"] or mesh["triangles"] <= 0:
        raise SystemExit(mesh)
    bbox = mesh["bbox_m"]
    close(bbox[3] - bbox[0], 0.010, 1e-6, "box x meters")
    close(bbox[4] - bbox[1], 0.020, 1e-6, "box y meters")
    close(bbox[5] - bbox[2], 0.030, 1e-6, "box z meters")
    if mesh["material_slots"] != ["steel"]:
        raise SystemExit(mesh["material_slots"])
    if len({group["face_id"] for group in mesh["face_groups"]}) != 6:
        raise SystemExit(mesh["face_groups"])

    cyl_mesh = worker.dispatch("solid.tessellate", {
        "name": "Cylinder",
        "linear_deflection_mm": 0.15,
        "angular_deflection_deg": 12.0,
    })
    if not cyl_mesh["watertight"]:
        raise SystemExit(cyl_mesh)
    if set(cyl_mesh["material_slots"]) != {"bore", "cap"}:
        raise SystemExit(cyl_mesh["material_slots"])
    if cyl_mesh["sharp_edges"] <= 0:
        raise SystemExit("cylinder rim edges were not marked sharp")

    snap = store.snapshot()
    live = store.get("Box")
    live.recipe["mutated"] = True
    store.restore(snap)
    restored = store.get("Box")
    if restored.recipe.get("mutated"):
        raise SystemExit("snapshot aliased the live solid record")
    if restored.shape is live.shape:
        raise SystemExit("snapshot aliased the live B-Rep handle")

    try:
        store._copy_shape(object())
    except Exception:
        pass
    else:
        raise SystemExit("BRepBuilderAPI_Copy failure must not return the original handle")

    obj = blinder.data.objects["Cylinder"]
    bore_normals = []
    sharp = 0
    for edge in obj.data.edges:
        if edge.use_edge_sharp:
            sharp += 1
    if sharp <= 0:
        raise SystemExit("mesh has no sharp edges")
    # Wall corners should follow the cylinder radius, not one flat facet normal.
    for poly in obj.data.polygons:
        face_id = obj.data.attributes["solid_face_id"].data[poly.index].value
        if tagged["faces"][face_id]["type"] != "cylinder":
            continue
        for loop_index in poly.loop_indices:
            normal = obj.data.corner_normals[loop_index].vector
            bore_normals.append((normal.x, normal.y, normal.z))
    if len(bore_normals) < 6:
        raise SystemExit("cylinder wall has too few normals")
    spread = max(n[0] for n in bore_normals) - min(n[0] for n in bore_normals)
    if spread < 0.5:
        raise SystemExit(f"cylinder normals are not smooth, x spread {spread}")

    with tempfile.TemporaryDirectory(prefix="solid_export_") as tmp:
        glb = os.path.join(tmp, "box.glb")
        usd = os.path.join(tmp, "box.usdc")
        blinder.ops.export_scene.gltf(filepath=glb, export_format="GLB", use_selection=False)
        blinder.ops.wm.usd_export(filepath=usd, selected_objects_only=False)
        if os.path.getsize(glb) < 100 or os.path.getsize(usd) < 100:
            raise SystemExit("export wrote an empty file")
        blinder.ops.wm.read_factory_settings(use_empty=True)
        blinder.ops.import_scene.gltf(filepath=glb)
        glb_faces = sum(len(obj.data.polygons) for obj in blinder.data.objects if obj.type == "MESH")
        blinder.ops.wm.read_factory_settings(use_empty=True)
        blinder.ops.wm.usd_import(filepath=usd)
        usd_faces = sum(len(obj.data.polygons) for obj in blinder.data.objects if obj.type == "MESH")
        if glb_faces <= 0 or usd_faces <= 0:
            raise SystemExit(f"round trip faces glb={glb_faces} usd={usd_faces}")

    worker.dispatch("scene.reset", {})
    cleared = worker.dispatch("solid.inspect", {})
    if cleared["count"] != 0:
        raise SystemExit(cleared)

    print("BLINDER_SOLID_STORE_JSON:" + json.dumps({
        "box_volume": box["volume_mm3"],
        "cylinder_faces": cyl_types,
        "box_bbox_m": bbox,
        "sharp_edges": sharp,
        "normal_spread": spread,
        "glb_faces": glb_faces,
        "usd_faces": usd_faces,
    }))
    """
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_solid_store_") as tmp:
        script = os.path.join(tmp, "solid_store.py")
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
        raise SystemExit(f"solid store test failed ({proc.returncode})")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER):])
    if payload is None:
        raise SystemExit(f"missing {MARKER}\n{proc.stdout}\n{proc.stderr}")
    print(
        f"[PASS] solid_store box_volume={payload['box_volume']:.3f} "
        f"sharp={payload['sharp_edges']} glb_faces={payload['glb_faces']} "
        f"usd_faces={payload['usd_faces']}"
    )


if __name__ == "__main__":
    main()
