#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end smoke tests for headless Blinder agent builds.

Usage:
    python3 tests/blinder/smoke_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
import textwrap
import time


def product_version() -> str:
    path = os.path.join(
        os.path.dirname(__file__),
        "..",
        "..",
        "build_files",
        "blinder",
        "product_version.py",
    )
    spec = importlib.util.spec_from_file_location("product_version", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module.read_version()


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 120) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    proc = subprocess.run(
        [blinder_bin, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    elapsed = time.monotonic() - start
    return proc, elapsed


def extract_json_marker(stdout: str, marker: str = "BLINDER_SMOKE_JSON:") -> dict:
    for line in stdout.splitlines():
        if line.startswith(marker):
            return json.loads(line[len(marker):])
    raise AssertionError(f"Expected marker {marker!r} in stdout.\nSTDOUT:\n{stdout}")


def test_srgb_display_icc_is_not_an_lfs_pointer() -> None:
    """Preview PNGs embed this profile. A Git LFS pointer is 128 bytes and libpng rejects it."""
    path = os.path.join(
        os.path.dirname(__file__),
        "..",
        "..",
        "release",
        "datafiles",
        "colormanagement",
        "icc",
        "srgb_rec709_display.icc",
    )
    path = os.path.abspath(path)
    with open(path, "rb") as fh:
        data = fh.read()
    assert not data.startswith(b"version https://git-lfs.github.com/spec/v1"), (
        f"{path} is a Git LFS pointer ({len(data)} bytes), not an ICC profile"
    )
    assert len(data) == 480, f"{path} is {len(data)} bytes, expected the 480-byte sRGB profile"
    assert data[36:40] == b"acsp", f"{path} is missing the ICC acsp signature"
    print(f"[PASS] srgb_display_icc ({len(data)} bytes, acsp)")


def test_version(blinder_bin: str) -> None:
    expected = product_version()
    proc, elapsed = run_blinder(blinder_bin, ["--version"])
    assert proc.returncode == 0, f"--version failed ({proc.returncode}):\n{proc.stderr}"
    first_line = proc.stdout.splitlines()[0].strip()
    assert first_line == f"Blinder {expected}", f"Expected 'Blinder {expected}', got:\n{proc.stdout}"
    script = textwrap.dedent(
        """\
        import json
        import blinder
        from blinder.worker import BlinderWorker, WorkerConfig

        info = BlinderWorker(WorkerConfig()).dispatch("info", {})
        runtime = info["weft_runtime"]
        print("BLINDER_SMOKE_JSON:" + json.dumps({
            "app": str(blinder.app.version_string),
            "info": info["blinder_version"],
            "tuple": list(info["version_tuple"]),
            "weft_backend": runtime["default_backend"],
            "weft_dino": runtime["default_dino_tier"],
            "weft_torch": runtime["torch_available"],
            "weft_onnx": runtime["onnx_available"],
            "solid_backend": info["solid_kernel"]["backend"],
            "solid_available": info["solid_kernel"]["available"],
            "solid_nanocct": info["solid_kernel"]["nanocct_version"],
            "solid_occt": info["solid_kernel"]["occt_version"],
        }))
        """
    )
    with tempfile.TemporaryDirectory(prefix="blinder_version_") as tmp:
        script_path = os.path.join(tmp, "version_info.py")
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(script)
        info_proc, info_elapsed = run_blinder(blinder_bin, ["--python", script_path])
    assert info_proc.returncode == 0, (
        f"blinder_info failed ({info_proc.returncode}):\nSTDOUT:\n{info_proc.stdout}\nSTDERR:\n{info_proc.stderr}"
    )
    data = extract_json_marker(info_proc.stdout)
    assert data["app"] == expected, data
    assert data["info"] == expected, data
    assert data["tuple"] == [int(part) for part in expected.split(".")], data
    assert data["weft_backend"] == "weft" and data["weft_dino"] == "off", data
    assert data["weft_torch"] is False and data["weft_onnx"] is True, data
    assert data["solid_available"] is True and data["solid_backend"] == "nanocct", data
    assert data["solid_nanocct"] == "8.0.2.2" and data["solid_occt"] == "8.0.2", data
    print(f"[PASS] version ({elapsed:.3f}s + info {info_elapsed:.3f}s): {first_line}")


def test_latin_text_renders(blinder_bin: str) -> None:
    """A Latin text object must tessellate from Inter.woff2 after the CJK face is unpacked out."""
    script = textwrap.dedent(
        """\
        import json
        import blinder

        curve = blinder.data.curves.new("LatinText", type="FONT")
        curve.body = "Blinder"
        obj = blinder.data.objects.new("LatinText", curve)
        blinder.context.scene.collection.objects.link(obj)
        blinder.context.view_layer.update()
        depsgraph = blinder.context.evaluated_depsgraph_get()
        mesh = blinder.data.meshes.new_from_object(obj.evaluated_get(depsgraph))
        print(
            "BLINDER_SMOKE_JSON:"
            + json.dumps({"verts": len(mesh.vertices), "polys": len(mesh.polygons)})
        )
        """
    )
    with tempfile.TemporaryDirectory(prefix="blinder_latin_") as tmp:
        script_path = os.path.join(tmp, "latin_text.py")
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(script)
        proc, elapsed = run_blinder(blinder_bin, ["--python", script_path])
    assert proc.returncode == 0, (
        f"Latin text render failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    data = extract_json_marker(proc.stdout)
    assert data["verts"] > 0 and data["polys"] > 0, data
    print(f"[PASS] latin_text ({elapsed:.3f}s): {data['verts']} verts")


def test_color_views(blinder_bin: str) -> None:
    """AgX, Standard, Raw, and Khronos PBR Neutral must still load after the display-LUT cut."""
    script = textwrap.dedent(
        """\
        import json
        import blinder

        scene = blinder.context.scene
        vs = scene.view_settings
        accepted = []
        for name in ("AgX", "Standard", "Raw", "Khronos PBR Neutral"):
            vs.view_transform = name
            vs.look = "None"
            accepted.append(vs.view_transform)
        vs.view_transform = "AgX"
        vs.look = "None"
        print("BLINDER_SMOKE_JSON:" + json.dumps({"views": accepted, "active": vs.view_transform, "look": vs.look}))
        """
    )
    with tempfile.TemporaryDirectory(prefix="blinder_color_") as tmp:
        script_path = os.path.join(tmp, "color_views.py")
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(script)
        proc, elapsed = run_blinder(blinder_bin, ["--python", script_path])
    assert proc.returncode == 0, (
        f"Color view check failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    data = extract_json_marker(proc.stdout)
    assert data["views"] == ["AgX", "Standard", "Raw", "Khronos PBR Neutral"], data
    assert data["active"] == "AgX" and data["look"] == "None", data
    print(f"[PASS] color_views ({elapsed:.3f}s): {', '.join(data['views'])}")


def test_agent_startup_defaults(blinder_bin: str) -> None:
    expr = textwrap.dedent(
        """\
        import json, sys, blinder, addon_utils

        enabled_addons = sorted(
            mod for mod in addon_utils.modules_refresh.__globals__.get("_addons_hidden_core", ())
            if addon_utils.check(mod)[1]
        )
        def _op_registered(category, name):
            op_fn = getattr(category, name, None)
            if op_fn is None:
                return False
            try:
                op_fn.get_rna_type()
            except (AttributeError, KeyError, RuntimeError):
                return False
            return True

        pref_addons = sorted(a.module for a in blinder.context.preferences.addons)
        payload = {
            "background": blinder.app.background,
            "factory_startup": blinder.app.factory_startup,
            "online_access": blinder.app.online_access,
            "headless": blinder.app.build_options.headless,
            "blinder_agent": blinder.app.build_options.blinder_agent,
            "cycles": blinder.app.build_options.cycles,
            "objects": len(blinder.data.objects),
            "meshes": len(blinder.data.meshes),
            "cameras": len(blinder.data.cameras),
            "lights": len(blinder.data.lights),
            "has_scene": blinder.context.scene is not None,
            "has_view_layer": blinder.context.view_layer is not None,
            "has_collection": blinder.context.scene.collection is not None,
            "ui_view3d_loaded": "bl_ui.space_view3d" in sys.modules,
            "bl_pkg_loaded": "bl_pkg" in sys.modules,
            "ops_gltf": _op_registered(blinder.ops.export_scene, "gltf"),
            "ops_obj": _op_registered(blinder.ops.wm, "obj_export"),
            "ops_stl": _op_registered(blinder.ops.wm, "stl_export"),
            "ops_ply": _op_registered(blinder.ops.wm, "ply_export"),
            "ops_fbx": _op_registered(blinder.ops.export_scene, "fbx"),
            "pref_addons": pref_addons,
            "hidden_enabled": enabled_addons,
        }
        print("BLINDER_SMOKE_JSON:" + json.dumps(payload))
        """
    )
    proc, elapsed = run_blinder(blinder_bin, ["--python-expr", expr])
    assert proc.returncode == 0, (
        f"startup defaults script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
    )
    data = extract_json_marker(proc.stdout)

    assert data["background"] is True, f"Expected background=True, got {data}"
    assert data["factory_startup"] is True, f"Expected factory_startup=True, got {data}"
    assert data["online_access"] is False, f"Expected online_access=False, got {data}"
    assert data["headless"] is True, f"Expected build_options.headless=True, got {data}"
    assert data["blinder_agent"] is True, f"Expected build_options.blinder_agent=True, got {data}"

    assert data["objects"] == 0, f"Expected empty startup scene (0 objects), got {data}"
    assert data["meshes"] == 0, f"Expected 0 meshes on startup, got {data}"
    assert data["cameras"] == 0, f"Expected 0 cameras on startup, got {data}"
    assert data["lights"] == 0, f"Expected 0 lights on startup, got {data}"
    assert data["has_scene"] and data["has_view_layer"] and data["has_collection"], data

    assert data["ui_view3d_loaded"] is False, f"Expected UI panels skipped in agent mode: {data}"
    assert data["bl_pkg_loaded"] is False, f"Expected bl_pkg skipped in agent mode: {data}"
    assert data["ops_gltf"] is True, f"Expected glTF exporter registered: {data}"
    assert data["ops_obj"] is False, f"OBJ exporter should be removed: {data}"
    assert data["ops_stl"] is False, f"STL exporter should be removed: {data}"
    assert data["ops_ply"] is False, f"PLY exporter should be removed: {data}"
    assert data["ops_fbx"] is False, f"FBX exporter should be removed: {data}"

    print(f"[PASS] agent_startup_defaults ({elapsed:.3f}s): empty scene, offline factory, UI skipped, glTF ready")


def test_python_exit_code_defaults(blinder_bin: str) -> None:
    proc, elapsed = run_blinder(blinder_bin, ["--python-expr", "raise RuntimeError('expected failure')"])
    assert proc.returncode != 0, (
        f"Expected non-zero exit code by default on Python exception, got {proc.returncode}"
    )

    proc_override, elapsed_override = run_blinder(
        blinder_bin,
        ["--python-exit-code", "0", "--python-expr", "raise RuntimeError('ignored failure')"],
    )
    assert proc_override.returncode == 0, (
        f"Expected --python-exit-code 0 override to exit 0, got {proc_override.returncode}"
    )
    print(f"[PASS] python_exit_code ({elapsed:.3f}s fail->{proc.returncode}, {elapsed_override:.3f}s override->0)")


def test_online_mode_override(blinder_bin: str) -> None:
    expr = "import json, blinder; print('BLINDER_SMOKE_JSON:' + json.dumps({'online': blinder.app.online_access}))"
    proc, elapsed = run_blinder(blinder_bin, ["--online-mode", "--python-expr", expr])
    assert proc.returncode == 0, f"--online-mode failed ({proc.returncode}):\n{proc.stderr}"
    data = extract_json_marker(proc.stdout)
    assert data["online"] is True, f"Expected --online-mode to enable online_access: {data}"
    print(f"[PASS] online_mode_override ({elapsed:.3f}s)")


def test_bmesh_and_export_roundtrip(blinder_bin: str) -> None:
    with tempfile.TemporaryDirectory(prefix="blinder_smoke_") as tmpdir:
        script_path = os.path.join(tmpdir, "export_roundtrip.py")
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(
                textwrap.dedent(
                    f"""\
                    import json
                    import os
                    import bmesh
                    import blinder
                    import blinder

                    outdir = {tmpdir!r}

                    # Build a UV-mapped procedural cube via bmesh + Principled BSDF material.
                    mesh = blinder.data.meshes.new("AgentCubeMesh")
                    bm = bmesh.new()
                    bmesh.ops.create_cube(bm, size=2.0)
                    uv_layer = bm.loops.layers.uv.new("UVMap")
                    for face in bm.faces:
                        for loop in face.loops:
                            co = loop.vert.co
                            loop[uv_layer].uv = (co.x * 0.5 + 0.5, co.y * 0.5 + 0.5)
                    bm.to_mesh(mesh)
                    bm.free()

                    mat = blinder.data.materials.new("AgentPBR")
                    if mat.node_tree is None:
                        mat.use_nodes = True
                    bsdf = mat.node_tree.nodes.get("Principled BSDF")
                    bsdf.inputs["Base Color"].default_value = (0.2, 0.6, 0.8, 1.0)
                    bsdf.inputs["Metallic"].default_value = 0.25
                    bsdf.inputs["Roughness"].default_value = 0.4
                    mesh.materials.append(mat)

                    obj = blinder.data.objects.new("AgentCube", mesh)
                    blinder.context.scene.collection.objects.link(obj)
                    blinder.context.view_layer.update()

                    glb_path = os.path.join(outdir, "cube.glb")

                    blinder.ops.export_scene.gltf(filepath=glb_path, export_format='GLB')

                    # Re-import glTF into a fresh empty scene to verify geometry integrity.
                    for o in list(blinder.data.objects):
                        blinder.data.objects.remove(o, do_unlink=True)
                    for m in list(blinder.data.meshes):
                        blinder.data.meshes.remove(m)

                    blinder.ops.import_scene.gltf(filepath=glb_path)
                    imported_meshes = [o.data for o in blinder.data.objects if o.type == 'MESH']
                    assert len(imported_meshes) == 1, f"Expected 1 imported mesh, got {{len(imported_meshes)}}"
                    reimported = imported_meshes[0]

                    payload = {{
                        "glb_bytes": os.path.getsize(glb_path),
                        "reimported_verts": len(reimported.vertices),
                        "reimported_polys": len(reimported.polygons),
                    }}
                    print("BLINDER_SMOKE_JSON:" + json.dumps(payload))
                    """
                )
            )

        proc, elapsed = run_blinder(blinder_bin, ["--python", script_path])
        assert proc.returncode == 0, (
            f"export roundtrip failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
        data = extract_json_marker(proc.stdout)

        assert data["glb_bytes"] > 0, f"Expected non-empty glTF output: {data}"
        assert data["reimported_verts"] >= 8, data
        assert data["reimported_polys"] >= 6, data

        with open(os.path.join(tmpdir, "cube.glb"), "rb") as fh:
            assert fh.read(4) == b"glTF", "Invalid GLB magic header"

        print(
            f"[PASS] bmesh_and_export_roundtrip ({elapsed:.3f}s): "
            f"glb={data['glb_bytes']}B"
        )


def test_cycles_headless_render(blinder_bin: str) -> None:
    with tempfile.TemporaryDirectory(prefix="blinder_render_") as tmpdir:
        out_png = os.path.join(tmpdir, "render.png")
        script_path = os.path.join(tmpdir, "cycles_render.py")
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(
                textwrap.dedent(
                    f"""\
                    import json
                    import os
                    import bmesh
                    import blinder
                    import blinder
                    from mathutils import Vector

                    if not blinder.app.build_options.cycles:
                        print("BLINDER_SMOKE_JSON:" + json.dumps({{"skipped": True}}))
                        raise SystemExit(0)

                    scene = blinder.context.scene
                    mesh = blinder.data.meshes.new("CubeMesh")
                    bm = bmesh.new()
                    bmesh.ops.create_cube(bm, size=2.0)
                    bm.to_mesh(mesh)
                    bm.free()
                    cube = blinder.data.objects.new("Cube", mesh)
                    scene.collection.objects.link(cube)

                    cam_data = blinder.data.cameras.new("Cam")
                    cam = blinder.data.objects.new("Cam", cam_data)
                    cam.location = Vector((4.0, -4.0, 3.0))
                    cam.rotation_euler = (Vector((0.0, 0.0, 0.0)) - cam.location).to_track_quat('-Z', 'Y').to_euler()
                    scene.collection.objects.link(cam)
                    scene.camera = cam

                    light_data = blinder.data.lights.new("Sun", type='SUN')
                    light_data.energy = 3.0
                    light = blinder.data.objects.new("Sun", light_data)
                    light.location = Vector((5.0, -5.0, 8.0))
                    scene.collection.objects.link(light)

                    scene.render.engine = 'CYCLES'
                    scene.cycles.device = 'CPU'
                    scene.cycles.samples = 2
                    scene.cycles.use_denoising = False
                    scene.render.resolution_x = 32
                    scene.render.resolution_y = 32
                    scene.render.resolution_percentage = 100
                    scene.render.image_settings.file_format = 'PNG'
                    scene.render.filepath = {out_png!r}

                    blinder.ops.render.render(write_still=True)
                    print("BLINDER_SMOKE_JSON:" + json.dumps({{"skipped": False, "png_bytes": os.path.getsize({out_png!r})}}))
                    """
                )
            )

        proc, elapsed = run_blinder(blinder_bin, ["--python", script_path])
        assert proc.returncode == 0, (
            f"cycles headless render failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
        data = extract_json_marker(proc.stdout)
        if data.get("skipped"):
            print("[SKIP] cycles_headless_render (built with WITH_CYCLES=OFF)")
            return

        assert data["png_bytes"] > 0, data
        with open(out_png, "rb") as fh:
            assert fh.read(8) == b"\x89PNG\r\n\x1a\n", "Output file is not a valid PNG"
        print(f"[PASS] cycles_headless_render ({elapsed:.3f}s): {data['png_bytes']}B PNG")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder headless agent smoke tests.")
    parser.add_argument("blinder_bin", help="Path to the built blinder executable.")
    args = parser.parse_args()

    blinder_bin = os.path.abspath(args.blinder_bin)
    if not os.path.isfile(blinder_bin):
        print(f"Error: blinder executable not found: {blinder_bin}", file=sys.stderr)
        return 2

    test_srgb_display_icc_is_not_an_lfs_pointer()
    test_version(blinder_bin)
    test_latin_text_renders(blinder_bin)
    test_color_views(blinder_bin)
    test_agent_startup_defaults(blinder_bin)
    test_python_exit_code_defaults(blinder_bin)
    test_online_mode_override(blinder_bin)
    test_bmesh_and_export_roundtrip(blinder_bin)
    test_cycles_headless_render(blinder_bin)
    print("All Blinder smoke tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
