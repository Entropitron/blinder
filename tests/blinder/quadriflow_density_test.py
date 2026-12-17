#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""QuadriFlow per-vertex density: uniform 1 matches no density, a hemisphere gets smaller quads.

Usage:
    python3 tests/blinder/quadriflow_density_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_QUADRIFLOW_DENSITY_JSON:"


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


def launch_script(blinder_bin: str, source: str, *, timeout: int = 900) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_quadriflow_density_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_quadriflow_density(blinder_bin: str) -> None:
    start = time.monotonic()
    out = tempfile.mkdtemp(prefix="blinder_quadriflow_density_out_")
    try:
        result = launch_script(
            blinder_bin,
            f"""
            import json
            import os
            import blinder
            import numpy as np
            from blinder.api import create_cube, create_uv_sphere, duplicate
            from blinder.export import export_asset
            from blinder.remesh import remesh_quadriflow

            OUT = {out!r}
            MARKER = {MARKER!r}

            def coords(obj):
                mesh = obj.data
                arr = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
                mesh.vertices.foreach_get("co", arr)
                return arr

            def positions(obj):
                count = len(obj.data.vertices)
                arr = np.empty(count * 3, dtype=np.float32)
                obj.data.vertices.foreach_get("co", arr)
                return arr.reshape(count, 3)

            def write_density(obj, name, values):
                mesh = obj.data
                existing = mesh.attributes.get(name)
                if existing is not None:
                    mesh.attributes.remove(existing)
                attr = mesh.attributes.new(name=name, type="FLOAT", domain="POINT")
                attr.data.foreach_set("value", np.ascontiguousarray(values, dtype=np.float32))

            def half_edge_means(obj):
                mesh = obj.data
                co = positions(obj)
                edges = np.empty((len(mesh.edges), 2), dtype=np.int32)
                mesh.edges.foreach_get("vertices", edges.ravel())
                a = co[edges[:, 0]]
                b = co[edges[:, 1]]
                mid_z = 0.5 * (a[:, 2] + b[:, 2])
                length = np.linalg.norm(a - b, axis=1)
                positive = length[mid_z > 0.0]
                negative = length[mid_z < 0.0]
                assert positive.size > 10 and negative.size > 10, (positive.size, negative.size)
                return float(positive.mean()), float(negative.mean())

            if not hasattr(blinder.ops.object, "quadriflow_remesh"):
                cube = create_cube("LiteCube", size=1.0)
                message = ""
                try:
                    remesh_quadriflow(cube, density="missing")
                except RuntimeError as exc:
                    message = str(exc)
                lite_ok = "WITH_QUADRIFLOW" in message and "full agent preset" in message
                print(MARKER + json.dumps({{"lite": True, "lite_ok": lite_ok, "message": message}}))
            else:
                blinder.ops.wm.read_factory_settings(use_empty=True)
                cube = create_cube("ClampCube", size=1.0)
                cube.vertex_groups.new(name="Top")
                write_density(cube, "heat", np.ones(len(cube.data.vertices), dtype=np.float32))
                unknown = ""
                try:
                    remesh_quadriflow(cube, density="no_such_density")
                except ValueError as exc:
                    unknown = str(exc)
                assert "no_such_density" in unknown, unknown
                assert "Top" in unknown, unknown
                assert "heat" in unknown, unknown
                assert "Vertex groups:" in unknown and "Attributes:" in unknown, unknown

                wild = np.full(len(cube.data.vertices), 10.0, dtype=np.float32)
                wild[0] = 0.01
                write_density(cube, "wild", wild)
                clamped = remesh_quadriflow(
                    cube, target_faces=80, preserve_sharp=True, seed=1, density="wild"
                )
                assert clamped["density_clamped"] == len(wild), clamped
                assert clamped["density_min"] == 0.25 and clamped["density_max"] == 4.0, clamped
                assert "Clamped" in clamped.get("density_warning", ""), clamped
                assert clamped["faces"] > 0 and clamped["quads"] == clamped["faces"], clamped

                plain = create_uv_sphere(
                    "UniformPlain", radius=1.0, segments=32, rings=16, calc_uvs=False
                )
                uniform = duplicate(plain, name="UniformOnes")
                write_density(uniform, "ones", np.ones(len(uniform.data.vertices), dtype=np.float32))
                plain_stats = remesh_quadriflow(plain, target_faces=300, preserve_sharp=False, seed=1)
                uniform_stats = remesh_quadriflow(
                    uniform, target_faces=300, preserve_sharp=False, seed=1, density="ones"
                )
                assert plain_stats["faces"] == uniform_stats["faces"], (plain_stats, uniform_stats)
                assert "density" not in plain_stats, plain_stats
                plain_co = coords(plain)
                uniform_co = coords(uniform)
                assert plain_co.shape == uniform_co.shape, (plain_co.shape, uniform_co.shape)
                position_delta = float(np.max(np.abs(plain_co - uniform_co)))
                assert position_delta < 1e-6, position_delta

                hemisphere = create_uv_sphere(
                    "Hemisphere", radius=1.0, segments=64, rings=32, calc_uvs=False
                )
                hemi_co = positions(hemisphere)
                hemi_values = np.ones(len(hemi_co), dtype=np.float32)
                hemi_values[hemi_co[:, 2] > 0.0] = 2.0
                write_density(hemisphere, "hemi", hemi_values)
                hemi_stats = remesh_quadriflow(
                    hemisphere, target_faces=1500, preserve_sharp=False, seed=1, density="hemi"
                )
                assert hemi_stats["density_clamped"] == 0, hemi_stats
                assert hemi_stats["quads"] == hemi_stats["faces"] and hemi_stats["faces"] > 0, hemi_stats
                mean_pos, mean_neg = half_edge_means(hemisphere)
                ratio = mean_pos / mean_neg
                target_ratio = 2.0 ** -0.5
                assert abs(ratio - target_ratio) / target_ratio <= 0.20, (ratio, target_ratio, mean_pos, mean_neg)

                def edge_stats(obj):
                    mesh = obj.data
                    mesh.calc_loop_triangles()
                    co = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
                    mesh.vertices.foreach_get("co", co)
                    co = co.reshape(-1, 3)
                    edges = np.empty((len(mesh.edges), 2), dtype=np.int32)
                    mesh.edges.foreach_get("vertices", edges.ravel())
                    a = co[edges[:, 0]]
                    b = co[edges[:, 1]]
                    mid_z = 0.5 * (a[:, 2] + b[:, 2])
                    length = np.linalg.norm(a - b, axis=1)
                    positive = length[mid_z > 0.0]
                    negative = length[mid_z < 0.0]
                    assert positive.size > 10 and negative.size > 10, (positive.size, negative.size)
                    return (
                        float(positive.mean()),
                        float(negative.mean()),
                        int(positive.size),
                        int(negative.size),
                    )

                def hausdorff_m(source, result):
                    from blinder.meshtools.compare import compare
                    report = compare(source.name, result.name, metrics=["hausdorff"])
                    assert report.get("ok"), report.get("error")
                    return float(report["stats"]["distance"]["hausdorff_m"])

                # 64x32, density 2 on z >= 0. target_faces=2250 is the retopo
                # 1.5x retry that starved QuadriFlow before the dense edge length
                # was used for pre-subdivision.
                dense_cases = []
                for faces in (1500, 2250):
                    src = create_uv_sphere(
                        f"DenseZ{{faces}}", radius=1.0, segments=64, rings=32, calc_uvs=False
                    )
                    ref = duplicate(src, name=f"DenseRef{{faces}}")
                    src_co = positions(src)
                    dense_values = np.ones(len(src_co), dtype=np.float32)
                    dense_values[src_co[:, 2] >= 0.0] = 2.0
                    write_density(src, "dense", dense_values)
                    dense_stats = remesh_quadriflow(
                        src, target_faces=faces, preserve_sharp=False, seed=1, density="dense"
                    )
                    assert dense_stats["density_clamped"] == 0, dense_stats
                    d_pos, d_neg, n_pos, n_neg = edge_stats(src)
                    dense_ratio = d_pos / d_neg
                    assert abs(dense_ratio - target_ratio) / target_ratio <= 0.20, (
                        faces, dense_ratio, target_ratio, n_pos, n_neg,
                    )
                    dense_cases.append({{
                        "target_faces": faces,
                        "ratio": dense_ratio,
                        "mean_pos": d_pos,
                        "mean_neg": d_neg,
                        "n_pos": n_pos,
                        "n_neg": n_neg,
                        "hausdorff_m": hausdorff_m(ref, src),
                        "faces": dense_stats["faces"],
                    }})

                group_src = create_uv_sphere(
                    "GroupSrc", radius=1.0, segments=32, rings=16, calc_uvs=False
                )
                attr_src = duplicate(group_src, name="AttrSrc")
                src_co = positions(group_src)
                plus = [int(i) for i in np.flatnonzero(src_co[:, 2] > 0.0)]
                group = group_src.vertex_groups.new(name="dense")
                group.add(plus, 0.5, "REPLACE")
                attr_values = np.ones(len(src_co), dtype=np.float32)
                attr_values[src_co[:, 2] > 0.0] = 0.5
                write_density(attr_src, "dense_attr", attr_values)
                group_stats = remesh_quadriflow(
                    group_src, target_faces=300, preserve_sharp=False, seed=1, density="dense"
                )
                attr_stats = remesh_quadriflow(
                    attr_src, target_faces=300, preserve_sharp=False, seed=1, density="dense_attr"
                )
                assert group_stats["faces"] == attr_stats["faces"], (group_stats, attr_stats)
                group_co = coords(group_src)
                attr_co = coords(attr_src)
                assert group_co.shape == attr_co.shape
                group_delta = float(np.max(np.abs(group_co - attr_co)))
                assert group_delta < 1e-6, group_delta

                glb = os.path.join(OUT, "hemisphere.glb")
                usdz = os.path.join(OUT, "hemisphere.usdz")
                export_asset(glb, targets=[hemisphere.name], qa_enabled=False, auto_uv=False)
                export_asset(usdz, targets=[hemisphere.name], qa_enabled=False, auto_uv=False)

                def reimport(path):
                    blinder.ops.wm.read_factory_settings(use_empty=True)
                    imported = blinder.import_asset(path)
                    meshes = [obj for obj in imported if obj.type == "MESH" and len(obj.data.polygons) > 0]
                    assert meshes, [obj.name for obj in imported]
                    return len(meshes[0].data.polygons)

                glb_faces = reimport(glb)
                usdz_faces = reimport(usdz)
                assert glb_faces > 0 and usdz_faces > 0, (glb_faces, usdz_faces)
                print(MARKER + json.dumps({{
                    "lite": False,
                    "uniform_faces": plain_stats["faces"],
                    "position_delta": position_delta,
                    "edge_ratio": ratio,
                    "mean_pos": mean_pos,
                    "mean_neg": mean_neg,
                    "dense_cases": dense_cases,
                    "group_delta": group_delta,
                    "density_clamped": clamped["density_clamped"],
                    "glb_faces": glb_faces,
                    "usdz_faces": usdz_faces,
                }}))
            """,
        )
    finally:
        shutil.rmtree(out, ignore_errors=True)

    if result.get("lite"):
        assert result["lite_ok"], result
        elapsed = time.monotonic() - start
        print(f"[PASS] test_quadriflow_density lite preset ({elapsed:.3f}s): {result['message']}")
        return

    assert result["uniform_faces"] > 0, result
    assert result["position_delta"] < 1e-6, result
    target_ratio = 2.0 ** -0.5
    assert abs(result["edge_ratio"] - target_ratio) / target_ratio <= 0.20, result
    dense_cases = result["dense_cases"]
    assert [case["target_faces"] for case in dense_cases] == [1500, 2250], dense_cases
    for case in dense_cases:
        assert abs(case["ratio"] - target_ratio) / target_ratio <= 0.20, case
        assert case["n_pos"] > 10 and case["n_neg"] > 10, case
    assert result["group_delta"] < 1e-6, result
    assert result["density_clamped"] > 0, result
    assert result["glb_faces"] > 0 and result["usdz_faces"] > 0, result
    elapsed = time.monotonic() - start
    print(
        f"[PASS] test_quadriflow_density ({elapsed:.3f}s): "
        f"uniform faces {result['uniform_faces']}, "
        f"+z/-z edge ratio {result['edge_ratio']:.3f} "
        f"(target {target_ratio:.3f}), "
        + ", ".join(
            f"{case['target_faces']} faces ratio {case['ratio']:.4f} "
            f"n_pos {case['n_pos']} n_neg {case['n_neg']} "
            f"hausdorff_m {case['hausdorff_m']:.6f}"
            for case in dense_cases
        )
        + ", "
        f"GLB {result['glb_faces']} faces, USDZ {result['usdz_faces']} faces"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_quadriflow_density(args.blinder)


if __name__ == "__main__":
    main()
