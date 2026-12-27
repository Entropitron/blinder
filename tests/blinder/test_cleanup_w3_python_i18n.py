#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression test for W3-5: dead Python modules, uncompiled i18n messages, and .gitea cleanup.

    python3 tests/blinder/test_cleanup_w3_python_i18n.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_w3_5_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.argv = [{test_path!r}, {binary!r}]
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run(
            [binary, "--background", "--python-exit-code", "1", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if proc.returncode != 0 or "test_cleanup_w3_python_i18n: PASS" not in proc.stdout:
            raise AssertionError(
                f"Blinder run failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        print(proc.stdout, end="" if proc.stdout.endswith("\n") else "\n")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def run_checks() -> None:
    import blinder
    import bpy_extras
    import bpy_extras.io_utils
    import bpy_extras.object_utils
    import io_scene_gltf2

    assert hasattr(blinder, "app"), "blinder.app missing"
    assert hasattr(blinder.app, "translations"), "blinder.app.translations missing"
    # BLDT translation pass-through sanity (English/default locale)
    tr = blinder.app.translations
    assert tr.pgettext("Render") == "Render", f"unexpected pgettext: {tr.pgettext('Render')!r}"
    assert tr.pgettext_iface("Mesh") == "Mesh"
    assert tr.pgettext_tip("Tip") == "Tip"
    assert tr.pgettext_data("Cube") == "Cube"
    assert hasattr(bpy_extras, "io_utils") and hasattr(bpy_extras, "object_utils")
    assert hasattr(io_scene_gltf2, "register")

    # glTF 2.0 roundtrip (export + re-import) works cleanly without node_shader_utils
    blinder.ops.wm.read_factory_settings(use_empty=True)
    blinder.ops.mesh.primitive_cube_add(size=1.5, location=(0.5, 0.0, 0.0))
    cube = blinder.context.active_object
    mat = blinder.data.materials.new("W3_5_Mat")
    mat.use_nodes = True
    bsdf = mat.node_tree.nodes.get("Principled BSDF")
    assert bsdf is not None
    bsdf.inputs["Base Color"].default_value = (0.2, 0.6, 0.8, 1.0)
    bsdf.inputs["Roughness"].default_value = 0.35
    cube.data.materials.append(mat)

    tmp = tempfile.mkdtemp(prefix="blinder_w3_5_gltf_")
    try:
        glb_path = os.path.join(tmp, "cube.glb")
        res_exp = blinder.ops.export_scene.gltf(filepath=glb_path, export_format="GLB")
        assert res_exp == {"FINISHED"}, f"gltf export failed: {res_exp}"
        assert os.path.exists(glb_path) and os.path.getsize(glb_path) > 200

        blinder.ops.wm.read_factory_settings(use_empty=True)
        res_imp = blinder.ops.import_scene.gltf(filepath=glb_path)
        assert res_imp == {"FINISHED"}, f"gltf import failed: {res_imp}"
        meshes = [obj for obj in blinder.data.objects if obj.type == "MESH"]
        assert len(meshes) == 1 and len(meshes[0].data.vertices) >= 8
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    print("test_cleanup_w3_python_i18n: PASS")


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("Usage: test_cleanup_w3_python_i18n.py /path/to/blinder", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        return 0
    run_checks()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
