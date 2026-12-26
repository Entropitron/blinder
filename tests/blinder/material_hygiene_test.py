#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Material builder hygiene: node trees, idempotent publish, and Cycles volume.

    python3 tests/blinder/material_hygiene_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

_CREATE_MODULES = (
    "alloy_material",
    "architectural_tile_material",
    "bio_material",
    "ceramic_material",
    "creature_material",
    "env_aging_material",
    "fabric_material",
    "finish_material",
    "liquid_material",
    "machined_material",
    "material_from_image",
    "material_library",
    "material_mix",
    "material_stack",
    "mineral_material",
    "optical_material",
    "organic_props_material",
    "paper_material",
    "pattern_material",
    "scifi_retro_material",
    "stylized_material",
    "tech_material",
    "terrain_material",
    "textile_weave_material",
    "thermal_material",
    "trim_sheet_material",
)


def test_material_hygiene() -> None:
    import inspect
    import blinder
    from importlib import import_module

    for module_name in _CREATE_MODULES:
        module = import_module(f"blinder.{module_name}")
        source = inspect.getsource(module)
        assert "use_nodes" not in source, module_name
        signature = inspect.signature(module.create)
        for flag in ("export", "create_object", "overwrite"):
            assert flag in signature.parameters, (module_name, flag)
            assert signature.parameters[flag].default in (False, True)

    pack_source = inspect.getsource(import_module("blinder.material_pack"))
    assert "use_nodes" not in pack_source

    with tempfile.TemporaryDirectory(prefix="blinder_material_hygiene_") as tmp:
        blinder.ops.wm.read_factory_settings(use_empty=True)
        before = {obj.name for obj in blinder.data.objects}
        quiet = Path(tmp) / "quiet"
        report = import_module("blinder.ceramic_material").create(
            str(quiet),
            preset="terracotta",
            resolution=16,
            seed=1,
        )
        assert report["ok"] is True, report
        assert report["object"] is None, report
        assert "glb" not in report["files"], report["files"]
        assert "usd" not in report["files"], report["files"]
        assert {obj.name for obj in blinder.data.objects} == before
        assert not (quiet / "terracotta.glb").exists()

        published = Path(tmp) / "published"
        first = import_module("blinder.ceramic_material").create(
            str(published),
            preset="terracotta",
            resolution=16,
            seed=1,
            export=True,
            create_object=True,
        )
        second = import_module("blinder.ceramic_material").create(
            str(published),
            preset="terracotta",
            resolution=16,
            seed=1,
            export=True,
            create_object=True,
        )
        assert first["ok"] is True and second["ok"] is True
        for key in ("glb", "usd", "usdz"):
            assert Path(second["files"][key]).is_file(), key
            assert Path(second["files"][key]).stat().st_size > 32, key

        optical = import_module("blinder.optical_material").create(
            str(Path(tmp) / "ice"),
            preset="ice",
            resolution=16,
            seed=2,
        )
        _assert_volume(optical["material"], scatter=True)
        jade = import_module("blinder.optical_material").create(
            str(Path(tmp) / "jade"),
            preset="jade",
            resolution=16,
            seed=2,
        )
        _assert_volume(jade["material"], scatter=True)
        glass = import_module("blinder.optical_material").create(
            str(Path(tmp) / "glass"),
            preset="clear_glass",
            resolution=16,
            seed=2,
        )
        _assert_volume(glass["material"], scatter=False)

        honey = import_module("blinder.liquid_material").create(
            str(Path(tmp) / "honey"),
            preset="honey",
            resolution=16,
            seed=2,
        )
        _assert_volume(honey["material"], scatter=True)
        ice = import_module("blinder.liquid_material").create(
            str(Path(tmp) / "glacier"),
            preset="glacier_ice",
            resolution=16,
            seed=2,
        )
        _assert_volume(ice["material"], scatter=True)
        wine = import_module("blinder.liquid_material").create(
            str(Path(tmp) / "wine"),
            preset="wine",
            resolution=16,
            seed=2,
        )
        _assert_volume(wine["material"], scatter=False)


def _assert_volume(material_name: str, *, scatter: bool) -> None:
    import blinder

    material = blinder.data.materials[material_name]
    tree = material.node_tree
    output = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeOutputMaterial")
    assert output.inputs["Volume"].links, material_name
    nodes = {node.bl_idname for node in tree.nodes}
    assert "ShaderNodeVolumeAbsorption" in nodes, (material_name, nodes)
    if scatter:
        assert "ShaderNodeVolumeScatter" in nodes, (material_name, nodes)
    absorb = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeVolumeAbsorption")
    assert absorb.inputs["Density"].default_value > 0.0, material_name


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_material_hygiene_host_")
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
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=240,
        )
        if proc.returncode != 0 or "material_hygiene_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("material_hygiene_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_hygiene_test: idempotent publish and volume shaders passed")
        return 0
    test_material_hygiene()
    print("material_hygiene_test: idempotent publish and volume shaders passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_hygiene_test FAILED: {exc}", file=sys.stderr)
        raise
