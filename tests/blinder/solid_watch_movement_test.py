#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end watch movement proof for the solid-modeling stack."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import tempfile
import textwrap

MARKER = "BLINDER_SOLID_WATCH_JSON:"

SCRIPT = textwrap.dedent(
    """\
    import json
    import math
    import os
    import tempfile

    import blinder
    from blinder.solid import store
    from blinder.solid.assembly import assembly_check, _mark_socket
    from blinder.solid.step_io import export_step, import_step
    from blinder.solid.watch_movement import MATERIAL_GROUPS, build_watch_movement
    from blinder.solid import tessellate
    from blinder.worker import BlinderWorker, WorkerConfig
    from mathutils import Vector

    worker = BlinderWorker(WorkerConfig())
    worker.dispatch("scene.reset", {})

    def close(actual, expected, tol, label):
        if abs(actual - expected) > tol:
            raise SystemExit(f"{label}: {actual} != {expected}")

    built = build_watch_movement()
    names = built["names"]
    close(built["center_distance_mm"], 6.0, 1e-9, "center distance")
    if built["anglage_edges"] < 8:
        raise SystemExit(f"anglage matched too few edges: {built}")

    wheel_axis = store.get("Wheel").datums["pitch_axis"]["origin_mm"]
    pinion_axis = store.get("Pinion").datums["pitch_axis"]["origin_mm"]
    dx = pinion_axis[0] - wheel_axis[0]
    dy = pinion_axis[1] - wheel_axis[1]
    close((dx * dx + dy * dy) ** 0.5, 6.0, 1e-6, "placed center")

    check = assembly_check(names=names, contact_tolerance_mm=0.02)
    if not check["passed"] or check["penetrations"]:
        raise SystemExit(f"movement should clear: {check['penetrations']} mates={check['mate_status']}")
    if not check["mate_status"] or not all(item["satisfied"] for item in check["mate_status"]):
        raise SystemExit(f"mates unsatisfied: {check['mate_status']}")

    volumes = {name: store.inspect_record(store.get(name))["volume_mm3"] for name in names}

    for name in names:
        mesh = tessellate(name, linear_deflection_mm=0.04, angular_deflection_deg=12.0)
        if not mesh["watertight"] or mesh["triangles"] <= 0 or mesh["units"] != "m":
            raise SystemExit(mesh)
    for mate_record in store.mates():
        _mark_socket(mate_record["name"], mate_record["target"])

    pinion_obj = blinder.data.objects.get("Pinion")
    jewel_obj = blinder.data.objects.get("PlateJewelC")
    screw_obj = blinder.data.objects.get("ScrewA")
    if pinion_obj is None or pinion_obj.get("blinder_socket_parent") != "Wheel":
        raise SystemExit("pinion mesh is missing its socket parent")
    if jewel_obj is None or jewel_obj.get("blinder_socket_parent") != "Mainplate":
        raise SystemExit("jewel mesh is missing its socket parent")
    if screw_obj is None or screw_obj.get("blinder_socket_parent") != "Bridge":
        raise SystemExit("screw mesh is missing its socket parent")

    declared = {tuple(sorted(pair)) for pair in (check.get("socket_pairs") or [])}
    for pair in (("Pinion", "Wheel"), ("Mainplate", "PlateJewelC"), ("Bridge", "ScrewA")):
        if tuple(sorted(pair)) not in declared:
            raise SystemExit(f"socket pairs missing {pair}: {check.get('socket_pairs')}")

    from blinder import spatial
    spatial_report = spatial.check_intersections(
        respect_socket_metadata=True, include_socketed=True, include_contact_report=True,
    )
    parents = {
        obj.name: obj.get("blinder_socket_parent")
        for obj in blinder.data.objects
        if obj.get("blinder_socket_parent")
    }
    if parents.get("Pinion") != "Wheel" or parents.get("PlateJewelC") != "Mainplate" or parents.get("ScrewA") != "Bridge":
        raise SystemExit(f"spatial socket parents missing: {parents}")
    if spatial_report.get("contact_report") is None and not parents:
        raise SystemExit(f"spatial socket report missing: {spatial_report.keys()}")

    def principled(name, color, metallic, roughness):
        material = blinder.data.materials.new(name)
        bsdf = next(node for node in material.node_tree.nodes if node.type == "BSDF_PRINCIPLED")
        bsdf.inputs["Base Color"].default_value = (*color, 1.0)
        bsdf.inputs["Metallic"].default_value = metallic
        bsdf.inputs["Roughness"].default_value = roughness
        return material

    materials = {
        "rhodium": principled("RhodiumBrass", (0.72, 0.74, 0.76), 1.0, 0.22),
        "gold": principled("WatchGold", (0.83, 0.62, 0.22), 1.0, 0.28),
        "ruby": principled("SyntheticRuby", (0.55, 0.04, 0.10), 0.0, 0.08),
        "blued": principled("BluedSteel", (0.08, 0.16, 0.42), 1.0, 0.18),
    }
    for group, members in MATERIAL_GROUPS.items():
        material = materials[group]
        for name in members:
            obj = blinder.data.objects[name]
            if len(obj.data.materials) == 0:
                obj.data.materials.append(material)
            else:
                for index in range(len(obj.data.materials)):
                    obj.data.materials[index] = material

    tmp = tempfile.mkdtemp(prefix="blinder_watch_")
    step_path = os.path.join(tmp, "movement.step")
    exported = export_step(step_path, names=names, schema="AP214")
    if exported["solid_count"] != len(names) or exported["file_size_bytes"] <= 0:
        raise SystemExit(exported)
    if os.path.getsize(step_path) <= 0:
        raise SystemExit("STEP export is empty")

    glb = os.path.join(tmp, "movement.glb")
    usd = os.path.join(tmp, "movement.usdc")
    blinder.ops.export_scene.gltf(filepath=glb, export_format="GLB", use_selection=False)
    blinder.ops.wm.usd_export(filepath=usd, selected_objects_only=False)
    if os.path.getsize(glb) < 100 or os.path.getsize(usd) < 100:
        raise SystemExit("USD or GLB export wrote an empty file")
    with open(glb, "rb") as handle:
        if handle.read(4) != b"glTF":
            raise SystemExit("GLB header is missing")

    png = os.path.join(tmp, "movement.png")
    width, height = 192, 144
    scene = blinder.context.scene
    if blinder.app.build_options.cycles:
        scene.render.engine = "CYCLES"
        scene.cycles.device = "CPU"
        scene.cycles.samples = 8
        scene.cycles.use_denoising = False
    else:
        scene.render.engine = "BLENDER_EEVEE"
    cam_data = blinder.data.cameras.new("Macro")
    cam_data.lens = 85.0
    cam_data.clip_start = 0.001
    cam_data.clip_end = 1.0
    cam = blinder.data.objects.new("Macro", cam_data)
    cam.location = Vector((0.018, -0.028, 0.022))
    target = Vector((0.0, -0.002, 0.002))
    cam.rotation_euler = (target - cam.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(cam)
    scene.camera = cam
    light_data = blinder.data.lights.new("Key", type="SUN")
    light_data.energy = 8.0
    light = blinder.data.objects.new("Key", light_data)
    light.location = Vector((0.02, -0.02, 0.04))
    light.rotation_euler = (Vector((0.0, 0.0, 0.0)) - light.location).to_track_quat("-Z", "Y").to_euler()
    scene.collection.objects.link(light)
    fill_data = blinder.data.lights.new("Fill", type="SUN")
    fill_data.energy = 3.0
    fill = blinder.data.objects.new("Fill", fill_data)
    fill.rotation_euler = (0.6, 0.2, 2.4)
    scene.collection.objects.link(fill)
    world = blinder.data.worlds.new("MovementWorld")
    scene.world = world
    background = world.node_tree.nodes.get("Background")
    if background is not None:
        background.inputs[0].default_value = (0.08, 0.085, 0.09, 1.0)
        background.inputs[1].default_value = 0.8
    scene.render.resolution_x = width
    scene.render.resolution_y = height
    scene.render.resolution_percentage = 100
    scene.render.image_settings.file_format = "PNG"
    scene.render.filepath = png
    blinder.ops.render.render(write_still=True)
    if not os.path.isfile(png) or os.path.getsize(png) <= 0:
        raise SystemExit("render wrote no PNG")
    image = blinder.data.images.load(png)
    if tuple(image.size) != (width, height):
        raise SystemExit(f"render size {tuple(image.size)}")
    pixels = list(image.pixels)
    lumas = [
        0.2126 * pixels[index] + 0.7152 * pixels[index + 1] + 0.0722 * pixels[index + 2]
        for index in range(0, len(pixels), 4)
    ]
    mean = sum(lumas) / len(lumas)
    variance = sum((value - mean) ** 2 for value in lumas) / len(lumas)
    if max(lumas) < 0.12:
        raise SystemExit(f"render is black, max luma {max(lumas)}")
    if math.sqrt(variance) < 0.02:
        raise SystemExit(f"render is flat, stddev {math.sqrt(variance)}")

    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.ops.import_scene.gltf(filepath=glb)
    glb_meshes = [obj for obj in blinder.data.objects if obj.type == "MESH"]
    glb_faces = sum(len(obj.data.polygons) for obj in glb_meshes)
    if len(glb_meshes) < len(names) or glb_faces <= 0:
        raise SystemExit(f"GLB meshes {len(glb_meshes)} faces {glb_faces}")
    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.ops.wm.usd_import(filepath=usd)
    usd_meshes = [obj for obj in blinder.data.objects if obj.type == "MESH"]
    usd_faces = sum(len(obj.data.polygons) for obj in usd_meshes)
    if len(usd_meshes) < len(names) or usd_faces <= 0:
        raise SystemExit(f"USD meshes {len(usd_meshes)} faces {usd_faces}")

    worker.dispatch("scene.reset", {})
    imported = import_step(step_path, split_solids=True, auto_tessellate=False)
    if imported["solid_count"] != len(names):
        raise SystemExit(imported)
    imported_names = imported.get("imported_names") or store.names()
    if sorted(imported_names) != sorted(names):
        raise SystemExit(f"STEP names {imported_names}")
    for name in names:
        after = store.inspect_record(store.get(name))
        close(after["volume_mm3"], volumes[name], max(0.05, volumes[name] * 1e-4), f"{name} volume")
    roundtrip = assembly_check(names=names, contact_tolerance_mm=0.02)
    if roundtrip["penetrations"]:
        raise SystemExit(f"STEP round trip penetrated: {roundtrip['penetrations']}")

    print("BLINDER_SOLID_WATCH_JSON:" + json.dumps({
        "parts": len(names),
        "mates": len(check["mate_status"]),
        "center_mm": built["center_distance_mm"],
        "anglage_edges": built["anglage_edges"],
        "step_bytes": exported["file_size_bytes"],
        "glb_faces": glb_faces,
        "usd_faces": usd_faces,
        "png_bytes": os.path.getsize(png),
        "luma_std": math.sqrt(variance),
        "spatial_intersections": len(spatial_report.get("intersections") or []),
    }))
    """
)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="blinder_solid_watch_") as tmp:
        script = os.path.join(tmp, "solid_watch_movement.py")
        with open(script, "w", encoding="utf-8") as handle:
            handle.write(SCRIPT)
        proc = subprocess.run(
            [args.blinder, "--python", script],
            capture_output=True,
            text=True,
            timeout=480,
        )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        raise SystemExit(f"solid watch movement test failed ({proc.returncode})")
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER):])
    if payload is None:
        raise SystemExit(f"missing {MARKER}\n{proc.stdout}\n{proc.stderr}")
    print(
        f"[PASS] solid_watch_movement parts={payload['parts']} "
        f"mates={payload['mates']} step={payload['step_bytes']}B "
        f"glb_faces={payload['glb_faces']} usd_faces={payload['usd_faces']}"
    )


if __name__ == "__main__":
    main()
