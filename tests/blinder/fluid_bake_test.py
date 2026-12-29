#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Low-resolution liquid tank and smoke emitter bake, then USD/GLB checks.

    python3 tests/blinder/fluid_bake_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _glb_mesh_counts(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    if data[:4] != b"glTF":
        raise AssertionError(f"{path} is not a GLB")
    json_len = struct.unpack_from("<I", data, 12)[0]
    import json

    doc = json.loads(data[20 : 20 + json_len])
    accessors = doc["accessors"]
    prim = doc["meshes"][0]["primitives"][0]
    verts = accessors[prim["attributes"]["POSITION"]]["count"]
    indices = accessors[prim["indices"]]["count"]
    return verts, indices


def test_fluid_bake() -> None:
    import blinder
    from blinder.fluid_sim import bake, setup_domain, setup_effector, setup_flow
    from pxr import Usd, UsdGeom, UsdVol

    if not blinder.app.build_options.fluid:
        raise AssertionError("fluid_bake_test requires WITH_MOD_FLUID")

    with tempfile.TemporaryDirectory(prefix="blinder_fluid_") as tmp:
        root = Path(tmp)

        blinder.ops.wm.read_factory_settings(use_empty=True)
        domain = setup_domain(
            domain="liquid",
            resolution=16,
            bounds_min=(-1.0, -1.0, 0.0),
            bounds_max=(1.0, 1.0, 2.0),
            name="LiquidTank",
        )
        setup_flow(
            domain=domain["name"],
            name="Lager",
            flow="liquid",
            behavior="geometry",
            location=(0.0, 0.0, 1.2),
            size=(1.2, 1.2, 0.6),
        )
        setup_effector(
            domain=domain["name"],
            name="TankWall",
            effector="collision",
            location=(0.0, 0.0, 0.15),
            size=(1.8, 1.8, 0.2),
        )
        liquid_dir = root / "liquid"
        liquid = bake(
            domain=domain["name"],
            output_dir=str(liquid_dir),
            frame_start=1,
            frame_end=3,
            resolution=16,
            time_limit=180,
            export="both",
        )
        assert liquid["ok"] is True, liquid
        assert liquid["frame_count"] == 3, liquid
        assert liquid["timed_out"] is False, liquid
        stage = Usd.Stage.Open(liquid["usd"])
        mesh = UsdGeom.Mesh(stage.GetPrimAtPath("/Liquid"))
        assert mesh, liquid["usd"]
        samples = mesh.GetPointsAttr().GetTimeSamples()
        assert len(samples) == 3, samples
        for sample in samples:
            points = mesh.GetPointsAttr().Get(sample)
            assert points and len(points) > 8, "liquid USD mesh is still the domain cube"
        first = mesh.GetPointsAttr().Get(samples[0])
        last = mesh.GetPointsAttr().Get(samples[-1])
        assert len(first) != len(last) or any(
            tuple(first[i]) != tuple(last[i]) for i in range(min(8, len(first)))
        ), "liquid surface did not change across the bake"
        glbs = [Path(path) for path in liquid["glb"]]
        assert len(glbs) == 3, glbs
        verts, indices = _glb_mesh_counts(glbs[-1])
        assert verts > 8 and indices > 0, (verts, indices)

        blinder.ops.wm.read_factory_settings(use_empty=True)
        gas_domain = setup_domain(
            domain="gas",
            resolution=16,
            bounds_min=(-1.0, -1.0, 0.0),
            bounds_max=(1.0, 1.0, 2.0),
            name="SmokeDomain",
        )
        setup_flow(
            domain=gas_domain["name"],
            name="SmokeEmitter",
            flow="smoke",
            behavior="inflow",
            location=(0.0, 0.0, 0.3),
            size=(0.3, 0.3, 0.3),
        )
        gas_dir = root / "gas"
        gas = bake(
            domain=gas_domain["name"],
            output_dir=str(gas_dir),
            frame_start=1,
            frame_end=3,
            resolution=16,
            time_limit=180,
            export="usd",
        )
        assert gas["ok"] is True, gas
        assert gas["frame_count"] == 3, gas
        assert len(gas["vdb"]) == 3, gas
        sizes = [Path(path).stat().st_size for path in gas["vdb"]]
        assert sizes[0] > 10000 and sizes[-1] > sizes[0], sizes
        stage = Usd.Stage.Open(gas["usd"])
        volume = UsdVol.Volume(stage.GetPrimAtPath("/Gas"))
        assert volume, gas["usd"]
        field = UsdVol.OpenVDBAsset(stage.GetPrimAtPath("/Gas/density"))
        assert field, gas["usd"]
        assert field.GetFieldNameAttr().Get() == "density"
        samples = field.GetFilePathAttr().GetTimeSamples()
        assert len(samples) == 3, samples
        try:
            bake(
                domain=gas_domain["name"],
                output_dir=str(root / "gas_glb"),
                frame_start=1,
                frame_end=2,
                resolution=16,
                time_limit=30,
                export="glb",
            )
        except ValueError as exc:
            assert "USD-only" in str(exc), exc
        else:
            raise AssertionError("gas GLB export should fail")


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_fluid_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(
                textwrap.dedent(
                    f"""
                    import runpy
                    import sys
                    sys.argv = [{test_path!r}, {binary!r}]
                    runpy.run_path(sys.argv[0], run_name="__main__")
                    """
                ).lstrip("\n")
            )
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proc.returncode != 0 or "fluid_bake_test:" not in proc.stdout:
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
            print("fluid_bake_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("fluid_bake_test: liquid tank and smoke emitter passed")
        return 0
    test_fluid_bake()
    print("fluid_bake_test: liquid tank and smoke emitter passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"fluid_bake_test FAILED: {exc}", file=sys.stderr)
        raise
