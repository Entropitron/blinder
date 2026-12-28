#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Vendored LCQRemesh heat-method distance, compound-pole split, and solver logs.

Usage:
    python3 tests/blinder/lcqremesh_heat_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


MARKER = "BLINDER_LCQREMESH_HEAT_JSON:"

SCRIPT = textwrap.dedent(
    r'''
    import json
    import tempfile
    import warnings
    from pathlib import Path

    import numpy as np
    import scipy.sparse as sp

    from lcqremesh.field.repair import _collar
    from lcqremesh.field.singularities import split_compound_singularities
    from lcqremesh.mesh.geodesic import HeatMethodDistanceSolver
    from lcqremesh.mesh.topology import TriangleField
    from blinder.weft.pipeline import WeftFailed, _solve

    MARKER = __MARKER__

    def grid(n=8):
        xs = np.linspace(0.0, 1.0, n)
        vertices = np.array([[x, y, 0.0] for y in xs for x in xs], dtype=np.float64)
        faces = []
        for y in range(n - 1):
            for x in range(n - 1):
                a = y * n + x
                faces.append([a, a + 1, a + n])
                faces.append([a + 1, a + n + 1, a + n])
        return vertices, np.asarray(faces, dtype=np.int64)

    def dijkstra(vertices, triangles, source):
        edges = np.concatenate([triangles[:, [0, 1]], triangles[:, [1, 2]], triangles[:, [2, 0]]])
        length = np.linalg.norm(vertices[edges[:, 0]] - vertices[edges[:, 1]], axis=1)
        both = np.concatenate([edges, edges[:, ::-1]])
        weight = np.concatenate([length, length])
        graph = sp.csr_matrix((weight, (both[:, 0], both[:, 1])), shape=(len(vertices),) * 2)
        return sp.csgraph.dijkstra(graph, directed=False, indices=[source], min_only=True)

    vertices, faces = grid()
    heat = HeatMethodDistanceSolver(vertices, faces).compute_distance(0)
    euclidean = np.linalg.norm(vertices - vertices[0], axis=1)
    graph = dijkstra(vertices, faces, 0)
    heat_mae = float(np.mean(np.abs(heat - euclidean)))
    graph_mae = float(np.mean(np.abs(graph - euclidean)))
    assert np.isfinite(heat).all(), heat
    assert heat_mae < graph_mae, (heat_mae, graph_mae)
    assert heat_mae < 0.08, heat_mae
    assert abs(float(heat[0])) < 1e-8, heat[0]

    other = vertices + np.array([4.0, 0.0, 0.0])
    split_v = np.vstack([vertices, other])
    split_t = np.vstack([faces, faces + len(vertices)])
    split_d = HeatMethodDistanceSolver(split_v, split_t).compute_distance(0)
    assert np.isfinite(split_d[:len(vertices)]).all(), split_d[:len(vertices)]
    assert np.isinf(split_d[len(vertices):]).all(), split_d[len(vertices):]

    degener_v = np.vstack([vertices, vertices[0]])
    degener_t = np.vstack([faces, [[0, 1, len(vertices)]]])
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        degener_d = HeatMethodDistanceSolver(degener_v, degener_t).compute_distance(0)
        field = TriangleField(degener_v, degener_t, np.tile([1.0, 0.0, 0.0], (len(degener_t), 1)))
        local = np.ones(len(degener_v))
        band, direction, margin = _collar(field, [([[0]], 2)], local, 1.0)
    assert np.isfinite(degener_d[:len(vertices)]).all(), degener_d
    assert not np.isnan(degener_d).any(), degener_d
    assert not np.isnan(direction).any(), direction
    assert not any("invalid value encountered in divide" in str(item.message) for item in caught), caught

    flat = TriangleField(vertices, faces, np.tile([1.0, 0.0, 0.0], (len(faces), 1)))
    before_faces = flat.faces.copy()
    before_theta = flat.theta.copy()
    split = split_compound_singularities(flat)
    assert split is flat, "normal field must be returned unchanged"
    assert np.array_equal(split.faces, before_faces)
    assert np.array_equal(split.theta, before_theta)
    assert np.all(np.abs(flat.index()) < 4), flat.index()

    class Boom(Exception):
        pass

    def fake_remesh(obj, field_path, out, params, log=None):
        log("small holes collared [1, 1, 1, 1, 1, 1, 2]")
        log("remesh: qex_extract failed (TimeoutExpired: qex_extract timed out after 120 seconds)")
        log("ring_parameterizer --extract-only timed out after 120 seconds")
        raise Boom("ring_parameterizer --extract-only timed out")

    import lcqremesh.remesher as remesher
    original = remesher.remesh_mesh
    remesher.remesh_mesh = fake_remesh
    try:
        with tempfile.TemporaryDirectory() as folder:
            try:
                _solve(
                    vertices, faces,
                    np.tile([1.0, 0.0, 0.0], (len(faces), 1)),
                    np.ones(len(faces)),
                    np.ones(len(faces)),
                    {},
                    24,
                    None,
                    90.0,
                    2.0,
                    Path(folder),
                    30.0,
                )
            except WeftFailed as exc:
                message = str(exc)
            else:
                raise AssertionError("expected WeftFailed")
    finally:
        remesher.remesh_mesh = original
    assert "qex_extract failed" in message, message
    assert "solver log:" in message, message
    assert "extract-only timed out" in message, message

    print(MARKER + json.dumps({
        "heat_mae": heat_mae,
        "graph_mae": graph_mae,
        "collar_faces": int(len(band)),
        "log_chars": len(message),
    }))
    '''
)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as tmp:
        script = Path(tmp) / "lcqremesh_heat_inner.py"
        script.write_text(SCRIPT.replace("__MARKER__", json.dumps(MARKER)))
        proc = subprocess.run(
            [args.blinder, "--python", str(script)],
            capture_output=True,
            text=True,
            timeout=180,
        )
    if proc.returncode != 0:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        return proc.returncode
    payload = None
    for line in proc.stdout.splitlines():
        if line.startswith(MARKER):
            payload = json.loads(line[len(MARKER) :])
    if payload is None:
        sys.stderr.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        return 1
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
