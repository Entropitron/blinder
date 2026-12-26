#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Weft v6.2 native runtime: rasterizer, ONNX predictor, cleanup, and ring_parameterizer.

Usage:
    python3 tests/blinder/weft_native_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


MARKER = "BLINDER_WEFT_NATIVE_JSON:"


SCRIPT = textwrap.dedent(
    r'''
    import json
    import sys
    import tempfile
    from pathlib import Path

    import numpy as np

    import blinder.weft.mesh_features as mesh_features
    import blinder.weft.native as native
    import blinder.weft.onnx_predict as onnx_predict
    import blinder.weft.paths as weft_paths
    import blinder.weft.planar_simplify as planar_simplify
    import blinder.weft.quad_cleanup as quad_cleanup
    import blinder.weft.sharp_edges as sharp_edges

    if "torch" in sys.modules:
        raise SystemExit("PyTorch was imported before Weft inference")

    # --- fast_raster ---
    V = np.array([[-0.4, -0.4, 0.0], [0.4, -0.4, 0.0], [0.0, 0.4, 0.0]], dtype=np.float32)
    VN = np.array([[0.0, 0.0, 1.0]] * 3, dtype=np.float32)
    T = np.array([[0, 1, 2]], dtype=np.int32)
    rgb, fid, ndv = native.rasterize_views(
        V, VN, T,
        cam_dirs=np.array([[0.0, 0.0, 1.0]], dtype=np.float32),
        cam_ups=np.array([[0.0, 1.0, 0.0]], dtype=np.float32),
        height=32, width=32,
    )
    if fid.shape != (1, 32, 32) or int((fid >= 0).sum()) < 8:
        raise SystemExit(f"fast_raster produced too few covered pixels: {(fid >= 0).sum()}")
    if not np.isfinite(ndv).all():
        raise SystemExit("fast_raster ndv is not finite")

    # --- procedural mesh + ONNX --no-dino ---
    def grid(n=6):
        xs = np.linspace(-1.0, 1.0, n)
        verts = np.array([[x, y, 0.15 * np.sin(2.0 * x) * np.cos(2.0 * y)] for y in xs for x in xs], dtype=np.float64)
        faces = []
        for j in range(n - 1):
            for i in range(n - 1):
                a = j * n + i
                faces.append([a, a + 1, a + n + 1])
                faces.append([a, a + n + 1, a + n])
        return verts, np.asarray(faces, dtype=np.int32)

    verts, faces = grid()
    pred = onnx_predict.predict_mesh(verts, faces)
    z = pred["z_pred"]
    density = pred["density_scale"]
    direction = pred["direction"]
    if z.shape != (len(faces), 2) or not np.isfinite(z).all():
        raise SystemExit("z_pred is missing or non-finite")
    norms = np.linalg.norm(z, axis=1)
    if float(np.max(np.abs(norms - 1.0))) > 1e-3:
        raise SystemExit(f"4-RoSy z_pred is not normalized: max |n-1|={float(np.max(np.abs(norms - 1.0)))}")
    if direction.shape != (len(faces), 3) or not np.isfinite(direction).all():
        raise SystemExit("direction is missing or non-finite")
    if density.shape != (len(faces),) or not np.isfinite(density).all() or float(density.min()) <= 0.0:
        raise SystemExit("density_scale must be finite and positive")
    if float(density.min()) < 0.4 - 1e-5 or float(density.max()) > 5.0 + 1e-5:
        raise SystemExit("density_scale left the [0.4, 5.0] clamp")
    if "torch" in sys.modules:
        raise SystemExit("PyTorch was imported by onnx_predict")

    import blinder.weft.semantic as semantic
    status = semantic.runtime_status()
    if status["default_dino_tier"] != "off" or status["default_backend"] != "weft":
        raise SystemExit(f"unexpected weft runtime {status}")
    if status["torch_available"] or "off" not in status["available_dino_tiers"]:
        raise SystemExit(f"base runtime should not advertise torch {status}")
    if "torch" in sys.modules:
        raise SystemExit("runtime_status imported PyTorch")
    raw = np.ones((2, 4), dtype=np.float32)
    mean = np.zeros(4, dtype=np.float32)
    components = np.zeros((48, 4), dtype=np.float32)
    components[0, 0] = 2.0
    projected = semantic.project_to_sem(raw, mean, components)
    if projected.shape != (2, 48) or abs(float(projected[0, 0]) - 2.0) > 1e-6:
        raise SystemExit(f"PCA projection failed {projected.shape} {projected[0, 0]}")
    tokens = np.zeros((1, 4, 3), dtype=np.float32)
    tokens[0, 0] = (1.0, 0.0, 0.0)
    face_id = np.full((1, 28, 28), -1, dtype=np.int32)
    face_id[0, 0:14, 0:14] = 0
    ndv = np.ones((1, 28, 28), dtype=np.float32)
    gathered = semantic.aggregate_patch_features(tokens, face_id, ndv, 2)
    if gathered.shape != (2, 3) or abs(float(gathered[0, 0]) - 1.0) > 1e-5:
        raise SystemExit(f"patch aggregation failed {gathered}")
    if abs(float(gathered[1, 0]) - 1.0) > 1e-5:
        raise SystemExit("uncovered face did not inherit the covered feature")

    model = weft_paths.model_path()
    if model.name != "v6_2_best_model_nodino.onnx":
        raise SystemExit(f"unexpected model path {model}")

    # --- quad_cleanup on a flat quad grid ---
    n = 5
    qv = np.array([[i, j, 0.0] for j in range(n) for i in range(n)], dtype=np.float64)
    quads = []
    tris = []
    for j in range(n - 1):
        for i in range(n - 1):
            a = j * n + i
            quads.append([a, a + 1, a + n + 1, a + n])
            tris.append([a, a + 1, a + n + 1])
            tris.append([a, a + n + 1, a + n])
    Q = np.asarray(quads, dtype=np.int64)
    Tref = np.asarray(tris, dtype=np.int64)
    Vc, Qc, stats = quad_cleanup.cleanup_quad_mesh(qv, Q, qv, Tref, verbose=False)
    if len(Qc) == 0 or not np.isfinite(Vc).all():
        raise SystemExit("quad_cleanup returned an empty or non-finite mesh")
    # Max valence of the cleaned mesh stays within the Weft limit.
    from collections import Counter
    valence = Counter()
    for quad in Qc:
        for vid in quad:
            valence[int(vid)] += 1
    if valence and max(valence.values()) > 6:
        raise SystemExit(f"quad_cleanup left valence {max(valence.values())}")

    # --- planar_simplify modes ---
    Vo, Fo, st_off = planar_simplify.simplify_planar(qv, Q, mode="off")
    if st_off.get("mode") != "off" or len(Fo) != len(Q):
        raise SystemExit(f"planar_simplify off changed the mesh: {st_off}")
    Vq, Fq, st_q = planar_simplify.simplify_planar(qv, Q, mode="quads", min_patch_quads=4)
    if len(Fq) == 0 or not np.isfinite(Vq).all():
        raise SystemExit(f"planar_simplify quads failed: {st_q}")
    Vn, Fn, st_n = planar_simplify.simplify_planar(qv, Q, mode="ngons", min_patch_quads=4)
    if len(Fn) == 0:
        raise SystemExit(f"planar_simplify ngons failed: {st_n}")

    # --- sharp edge table ---
    with tempfile.TemporaryDirectory() as tmp:
        edge_path = Path(tmp) / "sharp.txt"
        mesh_path = Path(tmp) / "sharp.obj"
        edge_path.write_text("0 1\n1 2\n")
        mesh_path.write_text("v 0 0 0\nv 1 0 0\nv 1 1 0\nf 1 2 3\n")
        segments = sharp_edges.load_sharp_edges(str(edge_path), str(mesh_path))
        if segments.shape != (2, 2, 3):
            raise SystemExit(f"sharp_edges returned {segments.shape}")

    from blinder.weft.pipeline import (
        _canonical_triangles,
        extract_sharp_pairs,
        onnx_thread_count,
        raster_thread_count,
        _sharp_file,
    )
    shuffled = faces[::-1][:, [1, 2, 0]]
    _canon_v, canon_a = _canonical_triangles(verts, faces)
    _canon_v, canon_b = _canonical_triangles(verts, shuffled)
    if canon_a.tolist() != canon_b.tolist():
        raise SystemExit("canonical triangle order depends on input face order")

    cube_v = np.array([
        [0.0, 0.0, 0.0], [1.0, 0.0, 0.0], [1.0, 1.0, 0.0], [0.0, 1.0, 0.0],
        [0.0, 0.0, 1.0], [1.0, 0.0, 1.0], [1.0, 1.0, 1.0], [0.0, 1.0, 1.0],
    ], dtype=np.float64)
    cube_t = np.array([
        [0, 2, 1], [0, 3, 2],
        [4, 5, 6], [4, 6, 7],
        [0, 1, 5], [0, 5, 4],
        [1, 2, 6], [1, 6, 5],
        [2, 3, 7], [2, 7, 6],
        [3, 0, 4], [3, 4, 7],
    ], dtype=np.int32)
    sharp_pairs = extract_sharp_pairs(cube_v, cube_t, 30.0)
    if len(sharp_pairs) < 12:
        raise SystemExit(f"cube crease extract wrote too few sharp edges: {sharp_pairs}")
    with tempfile.TemporaryDirectory() as sharp_tmp:
        written = _sharp_file(Path(sharp_tmp) / "auto_sharp.txt", cube_v, sharp_pairs)
        if not written or not Path(written).is_file():
            raise SystemExit("sharp_edges=True did not write a sharp-edge file")
        loaded = sharp_edges.load_sharp_edges(written, str(Path(sharp_tmp) / "mesh.txt"))
        if loaded.shape[0] != len(sharp_pairs):
            raise SystemExit(f"written sharp file loaded {loaded.shape}")
    if onnx_thread_count() < 1 or raster_thread_count() < 1:
        raise SystemExit("Weft thread helpers returned a non-positive count")
    if onnx_predict._onnx_threads() < 1:
        raise SystemExit("ONNX thread helper returned a non-positive count")

    print("BLINDER_WEFT_NATIVE_JSON:" + json.dumps({
        "raster_pixels": int((fid >= 0).sum()),
        "faces": int(len(faces)),
        "density_min": float(density.min()),
        "density_max": float(density.max()),
        "quads_after_cleanup": int(len(Qc)),
        "planar_quads": int(len(Fq)),
        "planar_ngons": int(len(Fn)),
        "model": str(model),
        "torch_imported": "torch" in sys.modules,
        "torch_available": bool(status["torch_available"]),
        "default_dino_tier": status["default_dino_tier"],
        "onnx_available": bool(status["onnx_available"]),
        "sharp_pairs": int(len(sharp_pairs)),
        "onnx_threads": int(onnx_thread_count()),
        "raster_threads": int(raster_thread_count()),
    }))
    '''
)


def write_cube(folder: Path) -> None:
    verts = [
        (0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
        (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1),
    ]
    faces = [
        (0, 2, 1), (0, 3, 2),
        (4, 5, 6), (4, 6, 7),
        (0, 1, 5), (0, 5, 4),
        (1, 2, 6), (1, 6, 5),
        (2, 3, 7), (2, 7, 6),
        (3, 0, 4), (3, 4, 7),
    ]
    lines = ["# cube"]
    lines += [f"v {x} {y} {z}" for x, y, z in verts]
    lines += [f"f {a + 1} {b + 1} {c + 1}" for a, b, c in faces]
    (folder / "mesh.obj").write_text("\n".join(lines) + "\n")
    rosy = [str(len(faces)), "4"] + ["1 0 0"] * len(faces)
    (folder / "field.rosy").write_text("\n".join(rosy) + "\n")
    (folder / "rings.txt").write_text("0\n")
    (folder / "out").mkdir()


def find_driver(blinder_bin: Path) -> Path:
    candidates = [
        blinder_bin.parent / "lib" / "ring_parameterizer",
        blinder_bin.parent / "ring_parameterizer",
    ]
    for path in candidates:
        if path.is_file():
            return path
    raise SystemExit(f"ring_parameterizer not found beside {blinder_bin}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    blinder = Path(args.blinder).resolve()

    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "weft_native_inner.py"
        script.write_text(SCRIPT)
        proc = subprocess.run(
            [str(blinder), "--python", str(script)],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proc.returncode != 0:
            sys.stderr.write(proc.stdout)
            sys.stderr.write(proc.stderr)
            raise SystemExit(proc.returncode)
        payload = None
        for line in proc.stdout.splitlines():
            if line.startswith(MARKER):
                payload = json.loads(line[len(MARKER) :])
        if payload is None:
            raise SystemExit(f"missing {MARKER}\n{proc.stdout}\n{proc.stderr}")
        if payload.get("torch_imported") or payload.get("torch_available"):
            raise SystemExit(f"PyTorch leaked into the base runtime: {payload}")
        if payload.get("default_dino_tier") != "off" or not payload.get("onnx_available"):
            raise SystemExit(f"unexpected weft runtime status: {payload}")

        driver = find_driver(blinder)
        usage = subprocess.run([str(driver)], capture_output=True, text=True)
        if "usage: ring_parameterizer" not in (usage.stderr + usage.stdout):
            raise SystemExit(f"ring_parameterizer usage smoke failed:\n{usage.stderr}")
        work = Path(tmp) / "cube"
        work.mkdir()
        write_cube(work)
        run = subprocess.run(
            [
                str(driver),
                str(work / "mesh.obj"),
                str(work / "field.rosy"),
                "0.25",
                "-",
                str(work / "rings.txt"),
                str(work / "out"),
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        if run.returncode != 0 or not (work / "out" / "uv.txt").is_file():
            raise SystemExit(f"ring_parameterizer cube smoke failed:\n{run.stdout}\n{run.stderr}")
        summary = json.loads(run.stdout.strip().splitlines()[-1])
        if not summary.get("converged"):
            raise SystemExit(f"ring_parameterizer did not converge: {summary}")

    print(json.dumps({"weft_native": payload, "ring_parameterizer": summary}, indent=2))


if __name__ == "__main__":
    main()
