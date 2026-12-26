#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Standalone Cycles volume materials.

    python3 tests/blinder/volume_material_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path

_PRESETS = ("cloud", "smoke", "fog", "mist", "fire", "plasma", "nebula")
_EMISSIVE = {"fire", "plasma", "nebula"}


def test_volume_material() -> None:
    import blinder
    from blinder.volume_material import create

    with tempfile.TemporaryDirectory(prefix="blinder_volume_material_") as tmp:
        quiet = Path(tmp) / "quiet"
        idle = create(str(quiet), preset="cloud", seed=2)
        assert idle["ok"] is True, idle
        assert idle["object"] is None
        assert idle["files"] == {}
        assert idle["surface_linked"] is False
        assert idle["volume_linked"] is True
        assert "ShaderNodeVolumePrincipled" in idle["nodes"]
        assert "ShaderNodeTexNoise" in idle["nodes"]
        assert "ShaderNodeTexVoronoi" in idle["nodes"]
        assert "ShaderNodeBsdfPrincipled" not in idle["nodes"]

        for preset in _PRESETS:
            blinder.ops.wm.read_factory_settings(use_empty=True)
            report = create(
                str(Path(tmp) / preset),
                preset=preset,
                seed=3,
                export=True,
                create_object=True,
            )
            assert report["ok"] is True, report
            assert report["surface_linked"] is False, report
            assert report["volume_linked"] is True, report
            material = blinder.data.materials[report["material"]]
            tree = material.node_tree
            output = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeOutputMaterial")
            assert not output.inputs["Surface"].links, preset
            assert output.inputs["Volume"].is_linked, preset
            volume = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeVolumePrincipled")
            assert volume.inputs["Density"].is_linked, preset
            coord = next(node for node in tree.nodes if node.bl_idname == "ShaderNodeTexCoord")
            assert coord.outputs["Object"].is_linked, preset
            assert "ShaderNodeValToRGB" in report["nodes"], (preset, report["nodes"])
            assert "ShaderNodeMapRange" in report["nodes"], (preset, report["nodes"])
            if preset in _EMISSIVE:
                assert "ShaderNodeBlackbody" in report["nodes"], report
                assert volume.inputs["Blackbody Intensity"].default_value > 0.0, preset
                assert volume.inputs["Temperature"].default_value > 0.0, preset
                assert volume.inputs["Emission Color"].is_linked, preset
            else:
                assert "ShaderNodeBlackbody" not in report["nodes"], report
                assert volume.inputs["Emission Strength"].default_value == 0.0, preset
            for key in ("glb", "usd", "usdz"):
                assert Path(report["files"][key]).is_file(), (preset, key)
                assert Path(report["files"][key]).stat().st_size > 32, (preset, key)

            again = create(
                str(Path(tmp) / preset),
                preset=preset,
                seed=3,
                export=True,
                create_object=True,
                overwrite=True,
            )
            assert again["ok"] is True, again

        tinted = create(
            str(Path(tmp) / "tinted"),
            preset="fog",
            color=[0.2, 0.7, 0.3],
            density=1.25,
            anisotropy=0.1,
            scale=2.0,
        )
        fog = blinder.data.materials[tinted["material"]]
        volume = next(node for node in fog.node_tree.nodes if node.bl_idname == "ShaderNodeVolumePrincipled")
        assert abs(volume.inputs["Color"].default_value[1] - 0.7) < 1e-5
        assert abs(volume.inputs["Anisotropy"].default_value - 0.1) < 1e-5

        # Explicit heterogeneous density modulation controls for billowing volumes.
        billow = create(
            str(Path(tmp) / "billow"),
            preset="cloud",
            noise_scale=2.5,
            density_min=0.05,
            density_max=2.2,
            edge_softness=0.4,
        )
        assert billow["noise_scale"] == 2.5
        assert billow["density_min"] == 0.05
        assert billow["density_max"] == 2.2
        assert billow["edge_softness"] == 0.4
        cloud_mat = blinder.data.materials[billow["material"]]
        cloud_noise = next(n for n in cloud_mat.node_tree.nodes if n.bl_idname == "ShaderNodeTexNoise")
        assert abs(float(cloud_noise.inputs["Scale"].default_value) - 2.5) < 1e-5
        assert any(n.bl_idname == "ShaderNodeValToRGB" for n in cloud_mat.node_tree.nodes)
        assert any(n.bl_idname == "ShaderNodeVectorMath" and n.operation == "LENGTH" for n in cloud_mat.node_tree.nodes)

        try:
            create(str(Path(tmp) / "bad_range"), preset="cloud", density_min=2.0, density_max=1.0)
        except ValueError:
            pass
        else:
            raise AssertionError("density_max < density_min must fail")

        try:
            create(str(Path(tmp) / "bad"), preset="lava")
        except ValueError:
            pass
        else:
            raise AssertionError("unknown volume preset must fail")


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_volume_material_host_")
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
        if proc.returncode != 0 or "volume_material_test:" not in proc.stdout:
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
            print("volume_material_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("volume_material_test: heterogeneous Cycles volumes and presets passed")
        return 0
    test_volume_material()
    print("volume_material_test: heterogeneous Cycles volumes and presets passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"volume_material_test FAILED: {exc}", file=sys.stderr)
        raise
