#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Rigged tribble: clump cards, strand atlas, LOD, fur shells, glTF skin, USD curves.

The scene is built inside the test. Still PNGs are written outside the repo.
No tests/scenes payload is saved.

Usage:
    python3 tests/blinder/tribble_fur_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_TRIBBLE_JSON:"
ARTIFACT = "/opt/cursor/artifacts/tribble.png"
PREVIEW = "/tmp/tribble-preview.png"


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 900) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def glb_json(path: str) -> dict[str, Any]:
    with open(path, "rb") as fh:
        data = fh.read()
    length = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20 : 20 + length])


def png_size(path: str) -> tuple[int, int]:
    with open(path, "rb") as fh:
        header = fh.read(24)
    if header[:8] != b"\x89PNG\r\n\x1a\n":
        raise AssertionError(f"{path} is not a PNG")
    return struct.unpack(">II", header[16:24])


def test_tribble(blinder_bin: str) -> dict[str, Any]:
    start = time.monotonic()
    out = tempfile.mkdtemp(prefix="blinder_tribble_")
    os.makedirs(os.path.dirname(ARTIFACT), exist_ok=True)
    try:
        script = f"""
            import json
            import os
            import shutil
            import time

            import blinder
            from blinder.export import export_asset
            from blinder.groom import fur_shells, groom_on_surface, hair_cards
            from blinder.render import render_view
            from blinder.rigging import bind_skinned, create_armature, set_pose
            from mathutils import Vector
            from pxr import Usd, UsdGeom

            OUT = {out!r}
            ARTIFACT = {ARTIFACT!r}
            PREVIEW = {PREVIEW!r}
            MARKER = {MARKER!r}

            def sync():
                blinder.context.view_layer.update()

            def world_verts(obj):
                sync()
                depsgraph = blinder.context.evaluated_depsgraph_get()
                evaluated = obj.evaluated_get(depsgraph)
                mesh = evaluated.to_mesh()
                matrix = evaluated.matrix_world
                coords = [matrix @ vert.co for vert in mesh.vertices]
                evaluated.to_mesh_clear()
                return coords

            def curve_roots(obj):
                sync()
                depsgraph = blinder.context.evaluated_depsgraph_get()
                data = obj.evaluated_get(depsgraph).data
                return [Vector(curve.points[0].position) for curve in data.curves]

            def max_delta(before, after):
                return max((a - b).length for a, b in zip(before, after))

            blinder.ops.wm.read_factory_settings(use_empty=True)
            blinder.ops.mesh.primitive_uv_sphere_add(
                segments=32, ring_count=16, radius=0.5, location=(0.0, 0.0, 0.0)
            )
            body = blinder.context.active_object
            body.name = "Tribble"
            body.data.name = "TribbleMesh"
            body.data.shade_smooth()
            body_mat = blinder.data.materials.new("TribbleBody")
            body_mat.use_nodes = True
            bsdf = body_mat.node_tree.nodes.get("Principled BSDF")
            bsdf.inputs["Base Color"].default_value = (0.45, 0.28, 0.16, 1.0)
            bsdf.inputs["Roughness"].default_value = 0.72
            body.data.materials.append(body_mat)

            arm = create_armature(
                "TribbleArm",
                [
                    {{"name": "Root", "head": [0.0, 0.0, -0.2], "tail": [0.0, 0.0, 0.15]}},
                    {{"name": "Tuft", "head": [0.0, 0.0, 0.15], "tail": [0.0, 0.0, 0.75], "parent": "Root", "connected": True}},
                ],
            )
            skin = bind_skinned(body.name, arm["armature"], method="nearest_bone")

            groom_started = time.perf_counter()
            groom = groom_on_surface(
                body.name,
                count=96,
                length=0.28,
                seed=5,
                points=5,
                groom_name="TribbleGroom",
                taper=0.55,
                gravity=(0.0, 0.0, -1.0),
                fall=0.35,
                clump_strength=0.8,
                clump_count=24,
                frizz=0.03,
                deform_surface=body.name,
            )
            groom_s = time.perf_counter() - groom_started
            hair = blinder.data.materials[groom["material"]]
            hair_nodes = [node.bl_idname for node in hair.node_tree.nodes]

            card_started = time.perf_counter()
            cards = hair_cards(
                groom["groom"],
                width=0.006,
                atlas_path=os.path.join(OUT, "tribble_atlas.png"),
                card_name="TribbleCards",
                lod_levels=2,
            )
            card_s = time.perf_counter() - card_started
            shell_started = time.perf_counter()
            shells = fur_shells(
                groom["groom"],
                layers=4,
                thickness=0.12,
                atlas_path=os.path.join(OUT, "tribble_shells.png"),
                shell_name="TribbleShells",
            )
            shell_s = time.perf_counter() - shell_started

            scene = blinder.context.scene
            scene.frame_start = 1
            scene.frame_end = 2
            set_pose(arm["armature"], {{"Tuft": {{"rotation": [0.0, 0.0, 0.0]}}}}, frame=1)
            set_pose(arm["armature"], {{"Tuft": {{"rotation": [0.45, 0.0, 0.12]}}}}, frame=2)
            card_obj = blinder.data.objects[cards["cards"]]
            groom_obj = blinder.data.objects[groom["groom"]]
            scene.frame_set(1)
            rest_cards = world_verts(card_obj)
            rest_roots = curve_roots(groom_obj)
            scene.frame_set(2)
            posed_cards = world_verts(card_obj)
            posed_roots = curve_roots(groom_obj)
            card_motion = max_delta(rest_cards, posed_cards)
            root_motion = max_delta(rest_roots, posed_roots)

            gltf_targets = [groom["groom"], cards["cards"], shells["shells"], arm["armature"], *cards["lods"]]
            gltf_started = time.perf_counter()
            glb = export_asset(
                os.path.join(OUT, "tribble.glb"),
                profile="gltf_glb",
                targets=gltf_targets,
                qa_enabled=False,
                auto_uv=False,
            )
            gltf_s = time.perf_counter() - gltf_started
            usd_started = time.perf_counter()
            usda = export_asset(
                os.path.join(OUT, "tribble.usda"),
                profile="usd_ascii",
                targets=[groom["groom"]],
                qa_enabled=False,
                auto_uv=False,
                options={{"export_animation": True}},
            )
            usd_s = time.perf_counter() - usd_started

            stage = Usd.Stage.Open(usda["filepath"])
            curve_prims = [prim for prim in stage.Traverse() if prim.IsA(UsdGeom.BasisCurves)]
            samples = []
            point_delta = 0.0
            if curve_prims:
                points = UsdGeom.BasisCurves(curve_prims[0]).GetPointsAttr()
                samples = [float(sample) for sample in points.GetTimeSamples()]
                if len(samples) >= 2:
                    first = points.Get(samples[0])
                    second = points.Get(samples[1])
                    point_delta = max(
                        abs(float(first[index][axis]) - float(second[index][axis]))
                        for index in range(len(first))
                        for axis in range(3)
                    )

            for lod_name in cards["lods"]:
                blinder.data.objects[lod_name].hide_render = True
            groom_obj.hide_render = True
            body.hide_render = True
            render_started = time.perf_counter()
            rendered = render_view(
                ARTIFACT,
                targets=[cards["cards"], shells["shells"]],
                view="iso",
                resolution=(768, 768),
                samples=16,
                device="CPU",
                auto_light=True,
                margin=1.3,
            )
            render_s = time.perf_counter() - render_started
            shutil.copy2(ARTIFACT, PREVIEW)

            uv_layer = card_obj.data.uv_layers[0]
            cells = set()
            grid = cards["atlas_grid"]
            for loop in uv_layer.data:
                cells.add((int(loop.uv[0] * grid[0]), int(loop.uv[1] * grid[1])))
            atlas = blinder.data.images.load(cards["atlas"])
            shell_image = blinder.data.images.load(shells["atlas"])

            print(MARKER + json.dumps({{
                "groom_s": groom_s,
                "card_s": card_s,
                "shell_s": shell_s,
                "gltf_s": gltf_s,
                "usd_s": usd_s,
                "render_s": render_s,
                "render_duration_ms": rendered["duration_ms"],
                "render_device": rendered["device"],
                "groom": groom,
                "cards": cards,
                "shells": shells,
                "skin": skin,
                "hair_nodes": hair_nodes,
                "groom_nodes": groom["nodes"],
                "card_motion": card_motion,
                "root_motion": root_motion,
                "warnings": glb["warnings"],
                "glb": glb["filepath"],
                "usda": usda["filepath"],
                "usd_curves": len(curve_prims),
                "usd_samples": samples,
                "usd_point_delta": point_delta,
                "cells": sorted(list(cells)),
                "atlas_size": [int(atlas.size[0]), int(atlas.size[1])],
                "shell_size": [int(shell_image.size[0]), int(shell_image.size[1])],
                "body_verts": len(body.data.vertices),
                "png_bytes": os.path.getsize(ARTIFACT),
                "preview_bytes": os.path.getsize(PREVIEW),
            }}))
            """
        tmp = tempfile.mkdtemp(prefix="blinder_tribble_script_")
        script_path = os.path.join(tmp, "script.py")
        try:
            with open(script_path, "w", encoding="utf-8") as fh:
                fh.write(textwrap.dedent(script).lstrip("\n"))
            proc = run_blinder(blinder_bin, ["--python", script_path], timeout=900)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        if proc.returncode != 0:
            raise AssertionError(
                f"tribble script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        result = extract_json_marker(proc.stdout)
        result["glb_document"] = glb_json(result["glb"])
    finally:
        shutil.rmtree(out, ignore_errors=True)

    groom = result["groom"]
    cards = result["cards"]
    shells = result["shells"]
    assert "ShaderNodeBsdfHairPrincipled" in result["hair_nodes"], result["hair_nodes"]
    for node in (
        "GeometryNodeBlinderHairGenerate",
        "GeometryNodeBlinderHairShape",
        "GeometryNodeBlinderHairClump",
        "GeometryNodeBlinderHairFrizzCurl",
    ):
        assert node in result["groom_nodes"], result["groom_nodes"]
    assert groom["taper"] == 0.55 and groom["clump_strength"] == 0.8 and groom["frizz"] == 0.03, groom
    assert cards["mode"] == "clump", cards
    assert 1 <= cards["ribbons"] < groom["curves"], cards
    assert cards["card_width"] > cards["width"], cards
    assert cards["atlas_grid"] == [4, 2], cards
    assert result["atlas_size"] == [64, 64], result["atlas_size"]
    assert len(cards["lods"]) >= 2, cards
    assert cards["lod_ribbons"][0] < cards["ribbons"], cards
    assert cards["lod_ribbons"][1] <= cards["lod_ribbons"][0], cards
    assert cards["lod_widths"][0] > cards["card_width"], cards
    assert cards["lod_faces"][0] < cards["faces"], cards
    assert len(result["cells"]) >= 1, result["cells"]
    assert cards["skinned"] and cards["armature"] == "TribbleArm", cards
    assert cards["vertex_groups"], cards
    assert shells["layers"] == 4, shells
    assert shells["vertices"] == result["body_verts"] * shells["layers"], shells
    assert shells["skinned"] and shells["armature"] == "TribbleArm", shells
    assert result["shell_size"] == [128, 128], result["shell_size"]
    assert result["card_motion"] > 0.02, result["card_motion"]
    assert result["root_motion"] > 0.01, result["root_motion"]
    assert any("omitted groom curves" in warning for warning in result["warnings"]), result["warnings"]

    document = result["glb_document"]
    assert document.get("meshes"), document
    node_names = [node.get("name", "") for node in document.get("nodes") or []]
    assert any("TribbleCards" == name or name.startswith("TribbleCards") for name in node_names), node_names
    assert any("LOD1" in name for name in node_names), node_names
    assert any("LOD2" in name for name in node_names), node_names
    skinned = False
    for mesh in document["meshes"]:
        for primitive in mesh.get("primitives") or []:
            attributes = primitive.get("attributes") or {}
            if "JOINTS_0" in attributes and "WEIGHTS_0" in attributes:
                skinned = True
    assert skinned, document["meshes"]
    assert document.get("skins"), document
    images = document.get("images") or []
    assert images and all(image.get("mimeType") == "image/png" for image in images), images
    assert result["usd_curves"] >= 1, result
    assert len(result["usd_samples"]) >= 2 and result["usd_point_delta"] > 1e-4, result

    width, height = png_size(ARTIFACT)
    preview = png_size(PREVIEW)
    assert (width, height) == (768, 768) == preview, (width, height, preview)
    assert result["png_bytes"] > 1000 and result["preview_bytes"] > 1000, result

    elapsed = time.monotonic() - start
    result["elapsed_s"] = elapsed
    result["png"] = {"path": ARTIFACT, "preview": PREVIEW, "width": width, "height": height}
    print(
        f"[PASS] test_tribble ({elapsed:.3f}s): "
        f"clump cards {cards['ribbons']}/{groom['curves']} strands, "
        f"LODs {cards['lod_ribbons']}, card motion {result['card_motion']:.4f}, "
        f"root motion {result['root_motion']:.4f}, "
        f"USD samples {result['usd_samples']} delta {result['usd_point_delta']:.5f}, "
        f"groom {result['groom_s']:.3f}s cards {result['card_s']:.3f}s "
        f"shells {result['shell_s']:.3f}s glTF {result['gltf_s']:.3f}s "
        f"USD {result['usd_s']:.3f}s render {result['render_s']:.3f}s "
        f"({result['render_duration_ms']:.0f} ms, {width}x{height})"
    )
    return result


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_tribble(args.blinder)


if __name__ == "__main__":
    main()
