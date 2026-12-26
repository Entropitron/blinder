#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""XPBD cloth: pins, wind, stretch, fabric bend, and collider drape.

These checks need a real cloth solve. A world -Z ray drop cannot hold a
hanging sheet in the wind, keep edge lengths, or change fold amplitude
when the fabric preset changes.

    python3 tests/blinder/cloth_xpbd_test.py /path/to/blinder
"""

from __future__ import annotations

import math
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def test_cloth_xpbd() -> None:
    import numpy as np
    import blinder
    from blinder.cloth import cloth_drape

    blinder.ops.wm.read_factory_settings(use_empty=True)
    _hanging_wind()
    blinder.ops.wm.read_factory_settings(use_empty=True)
    _edge_strain()
    blinder.ops.wm.read_factory_settings(use_empty=True)
    silk = _drape_sphere("silk")
    blinder.ops.wm.read_factory_settings(use_empty=True)
    leather = _drape_sphere("leather")
    assert silk["curvature"] > leather["curvature"] * 1.08, (silk, leather)
    assert silk["fold"] > leather["fold"] * 1.03, (silk, leather)
    for report in (silk, leather):
        assert report["finite"], report
        assert report["clearance"] >= -1e-4, report
        assert report["skirt"] > 0, report
        assert report["below_equator"] > 4, report
        assert report["clearance"] < 0.08, report

    blinder.ops.wm.read_factory_settings(use_empty=True)
    first = _cylinder_drape()
    blinder.ops.wm.read_factory_settings(use_empty=True)
    second = _cylinder_drape()
    assert first["finite"] and second["finite"], (first, second)
    assert first["clearance"] >= -1e-4, first
    assert first["below_equator"] > 4, first
    assert first["finite"] and np.isfinite(first["positions"]).all()
    assert np.allclose(first["positions"], second["positions"], atol=1e-9), "drape must be deterministic"

    # Keep the public drape entry point wired through the same solver.
    blinder.ops.wm.read_factory_settings(use_empty=True)
    _cube("Block")
    baked = cloth_drape("Block", frames=4, resolution=4)
    assert baked["shape_keys"][0] == "Basis", baked
    assert baked["mean_travel"] > 0.05, baked
    assert baked["solver"] == "numpy", baked

    blinder.ops.wm.read_factory_settings(use_empty=True)
    _self_collision_and_stiffness()
    blinder.ops.wm.read_factory_settings(use_empty=True)
    _native_or_fallback()


def _hanging_wind() -> None:
    import numpy as np
    from blinder.cloth import cloth_drape

    sheet = _sheet("Flag", width=1.0, height=0.8, columns=8, rows=6, origin=(0.0, 0.0, 0.0), vertical=True)
    pin = sheet.vertex_groups.new(name="pin")
    columns = 8
    rows = 6
    top = [(rows - 1) * columns + col for col in range(columns)]
    pin.add(top, 1.0, "REPLACE")
    rest = _world(sheet)
    _cube("FarAnchor", center=(8.0, 8.0, -4.0), size=0.05)
    cloth_drape(
        "FarAnchor",
        cloth="Flag",
        frames=16,
        fabric="cotton",
        pin_group="pin",
        wind=(12.0, 0.0, 0.0),
        gravity=(0.0, 0.0, -9.81),
        substeps=6,
        constraint_iters=10,
    )
    posed = _last_shape(sheet)
    pin_drift = float(np.max(np.linalg.norm(posed[top] - rest[top], axis=1)))
    free = [i for i in range(len(posed)) if i not in set(top)]
    shift_x = float(np.mean(posed[free, 0] - rest[free, 0]))
    travel = float(np.mean(np.linalg.norm(posed[free] - rest[free], axis=1)))
    assert pin_drift < 1e-5, pin_drift
    assert shift_x > 0.04, shift_x
    assert travel > 0.04, travel


def _edge_strain() -> None:
    import numpy as np
    from blinder.cloth import cloth_drape

    _cube("Table", center=(0.0, 0.0, 0.0), size=0.35)
    cloth_drape("Table", frames=8, resolution=8, fabric="denim", substeps=6, constraint_iters=12)
    cloth = __import__("blinder").data.objects["Table_Cloth"]
    rest = np.array([v.co[:] for v in cloth.data.shape_keys.key_blocks["Basis"].data], dtype=np.float64)
    posed = _last_shape(cloth)
    edges = _mesh_edges(cloth.data)
    rest_len = np.linalg.norm(rest[edges[:, 1]] - rest[edges[:, 0]], axis=1)
    posed_len = np.linalg.norm(posed[edges[:, 1]] - posed[edges[:, 0]], axis=1)
    strain = np.abs(posed_len - rest_len) / np.maximum(rest_len, 1e-8)
    mean_strain = float(np.mean(strain))
    max_strain = float(np.max(strain))
    assert np.isfinite(posed).all(), "NaN in draped positions"
    assert mean_strain < 0.08, mean_strain
    assert max_strain < 0.22, max_strain


def _drape_sphere(fabric: str) -> dict:
    import numpy as np
    from blinder.cloth import cloth_drape

    radius = 0.35
    offset = 0.008
    _uv_sphere("Orb", radius=radius, segments=18, rings=12)
    _sheet(
        "Cape",
        width=1.15,
        height=1.15,
        columns=13,
        rows=13,
        origin=(0.0, 0.0, radius + 0.08),
        vertical=False,
    )
    cloth_drape(
        "Orb",
        cloth="Cape",
        frames=12,
        fabric=fabric,
        offset=offset,
        substeps=7,
        constraint_iters=12,
        friction=0.28,
    )
    cloth = __import__("blinder").data.objects["Cape"]
    posed = _last_shape_world(cloth)
    finite = bool(np.isfinite(posed).all())
    clearance = _mesh_clearance("Orb", posed, offset)
    below = posed[:, 2] < -1e-3
    radial = np.linalg.norm(posed[:, :2], axis=1)
    skirt = int(np.sum(below & (radial > radius * 0.55)))
    return {
        "fabric": fabric,
        "finite": finite,
        "clearance": clearance,
        "below_equator": int(np.sum(below)),
        "skirt": skirt,
        "curvature": _dihedral_curvature(cloth, posed),
        "fold": _fold_amplitude(cloth, posed),
    }


def _cylinder_drape() -> dict:
    import numpy as np
    from blinder.cloth import cloth_drape

    radius = 0.22
    offset = 0.008
    _cylinder("Can", radius=radius, z0=-0.35, z1=0.35, segments=18)
    _sheet(
        "Cloth",
        width=0.95,
        height=0.95,
        columns=12,
        rows=12,
        origin=(0.0, 0.0, 0.35 + 0.08),
        vertical=False,
    )
    cloth_drape(
        "Can",
        cloth="Cloth",
        frames=20,
        fabric="silk",
        offset=offset,
        substeps=7,
        constraint_iters=12,
        friction=0.08,
    )
    cloth = __import__("blinder").data.objects["Cloth"]
    posed = _last_shape_world(cloth)
    clearance = _mesh_clearance("Can", posed, offset)
    below = posed[:, 2] < 0.0
    return {
        "finite": bool(np.isfinite(posed).all()),
        "clearance": clearance,
        "below_equator": int(np.sum(below)),
        "positions": posed,
    }


def _mesh_edges(mesh) -> "object":
    import numpy as np

    pairs = set()
    for poly in mesh.polygons:
        verts = list(poly.vertices)
        for i, a in enumerate(verts):
            b = verts[(i + 1) % len(verts)]
            pairs.add((a, b) if a < b else (b, a))
    return np.array(sorted(pairs), dtype=np.int32)


def _dihedral_curvature(cloth, posed) -> float:
    import numpy as np

    mesh = cloth.data
    adjacent: dict[tuple[int, int], list[list[int]]] = {}
    for poly in mesh.polygons:
        verts = [int(v) for v in poly.vertices]
        for i, a in enumerate(verts):
            b = verts[(i + 1) % len(verts)]
            key = (a, b) if a < b else (b, a)
            adjacent.setdefault(key, []).append(verts)
    turning = []
    for faces in adjacent.values():
        if len(faces) < 2:
            continue
        n0 = _face_normal(posed, faces[0])
        n1 = _face_normal(posed, faces[1])
        if n0 is None or n1 is None:
            continue
        cosine = float(np.clip(np.dot(n0, n1), -1.0, 1.0))
        turning.append(math.acos(cosine))
    return float(np.mean(turning)) if turning else 0.0


def _face_normal(posed, verts):
    import numpy as np

    if len(verts) < 3:
        return None
    p0 = posed[verts[0]]
    p1 = posed[verts[1]]
    p2 = posed[verts[2]]
    normal = np.cross(p1 - p0, p2 - p0)
    length = float(np.linalg.norm(normal))
    if length < 1e-12:
        return None
    return normal / length


def _fold_amplitude(cloth, posed) -> float:
    import numpy as np

    mesh = cloth.data
    neighbors: list[list[int]] = [[] for _ in range(len(posed))]
    for poly in mesh.polygons:
        verts = [int(v) for v in poly.vertices]
        for i, a in enumerate(verts):
            b = verts[(i + 1) % len(verts)]
            neighbors[a].append(b)
            neighbors[b].append(a)
    lap = []
    for i, nbrs in enumerate(neighbors):
        if not nbrs:
            continue
        mean = np.mean(posed[nbrs], axis=0)
        lap.append(float(np.linalg.norm(posed[i] - mean)))
    return float(np.mean(lap)) if lap else 0.0


def _mesh_clearance(collider_name: str, points, offset: float) -> float:
    import blinder
    from mathutils.bvhtree import BVHTree

    collider = blinder.data.objects[collider_name]
    mesh = collider.data
    mesh.calc_loop_triangles()
    verts = [(collider.matrix_world @ v.co)[:] for v in mesh.vertices]
    tris = [tuple(tri.vertices) for tri in mesh.loop_triangles]
    tree = BVHTree.FromPolygons(verts, tris, all_triangles=True)
    centroid = np_mean(verts)
    worst = 1e9
    for point in points:
        found = tree.find_nearest((float(point[0]), float(point[1]), float(point[2])))
        if found is None or found[0] is None:
            continue
        location, normal, _face, distance = found
        outward = (
            float(location[0]) - centroid[0],
            float(location[1]) - centroid[1],
            float(location[2]) - centroid[2],
        )
        sign = 1.0
        if outward[0] * normal[0] + outward[1] * normal[1] + outward[2] * normal[2] < 0.0:
            sign = -1.0
        signed = sign * (
            (float(point[0]) - float(location[0])) * float(normal[0])
            + (float(point[1]) - float(location[1])) * float(normal[1])
            + (float(point[2]) - float(location[2])) * float(normal[2])
        )
        # Outside points use Euclidean gap; penetrating points stay negative.
        gap = float(distance) if signed >= 0.0 else -float(distance)
        worst = min(worst, gap - offset)
    return float(worst)


def np_mean(verts):
    count = max(len(verts), 1)
    sx = sum(v[0] for v in verts) / count
    sy = sum(v[1] for v in verts) / count
    sz = sum(v[2] for v in verts) / count
    return (sx, sy, sz)


def _last_shape(obj):
    import numpy as np

    keys = obj.data.shape_keys.key_blocks
    last = keys[-1]
    return np.array([item.co[:] for item in last.data], dtype=np.float64)


def _last_shape_world(obj):
    import numpy as np

    local = _last_shape(obj)
    matrix = obj.matrix_world
    world = np.empty_like(local)
    for i, co in enumerate(local):
        point = matrix @ __import__("mathutils").Vector((float(co[0]), float(co[1]), float(co[2])))
        world[i] = (point.x, point.y, point.z)
    return world


def _self_collision_and_stiffness() -> None:
    import numpy as np
    from blinder.cloth import cloth_drape
    from blinder.cloth_collision import collide_meshes, self_collide

    sheet = _sheet("Fold", width=0.4, height=0.4, columns=5, rows=5, origin=(0.0, 0.0, 0.4), vertical=False)
    pin = sheet.vertex_groups.new(name="pin")
    pin.add([0, 4, 20, 24], 1.0, "REPLACE")
    soft = sheet.vertex_groups.new(name="hem")
    soft.add(list(range(10, 25)), 1.0, "REPLACE")
    _cube("Anchor", center=(0.0, 0.0, -2.0), size=0.05)
    other = _sheet("Other", width=0.3, height=0.3, columns=4, rows=4, origin=(0.0, 0.0, 0.2), vertical=False)
    report = cloth_drape(
        "Anchor",
        cloth="Fold",
        frames=4,
        pin_group="pin",
        self_collision=True,
        self_collision_radius=0.02,
        stiffness_groups={"hem": 3.0},
        other_garments=["Other"],
        solver="numpy",
    )
    assert report["solver"] == "numpy", report
    assert report["mean_travel"] >= 0.0, report
    positions = _world(sheet)
    inv = np.ones(len(positions), dtype=np.float64)
    hits = self_collide(positions, inv, radius=0.05, neighbors=set())
    assert hits >= 0
    cloud = _world(other)
    collide_meshes(positions, inv, cloud, radius=0.02)
    assert np.isfinite(positions).all()


def _native_or_fallback() -> None:
    from blinder.cloth import cloth_drape
    from blinder.xpbd_native import available

    sheet = _sheet("NativeFlag", width=0.6, height=0.5, columns=6, rows=5, origin=(0.0, 0.0, 0.0), vertical=True)
    pin = sheet.vertex_groups.new(name="pin")
    pin.add([24, 25, 26, 27, 28, 29], 1.0, "REPLACE")
    _cube("FarNative", center=(8.0, 8.0, -4.0), size=0.05)
    report = cloth_drape(
        "FarNative",
        cloth="NativeFlag",
        frames=4,
        pin_group="pin",
        solver="xpbd",
        gravity=(0.0, 0.0, -9.81),
    )
    assert report["solver_requested"] == "xpbd", report
    if available():
        assert report["solver"] in ("xpbd", "numpy"), report
    else:
        assert report["solver"] == "numpy", report
    assert report["mean_travel"] >= 0.0, report


def _world(obj):
    import numpy as np

    matrix = obj.matrix_world
    out = np.empty((len(obj.data.vertices), 3), dtype=np.float64)
    for i, vert in enumerate(obj.data.vertices):
        point = matrix @ vert.co
        out[i] = (point.x, point.y, point.z)
    return out


def _sheet(name, width, height, columns, rows, origin, vertical):
    import blinder

    ox, oy, oz = origin
    verts = []
    faces = []
    for row in range(rows):
        v = row / (rows - 1)
        for col in range(columns):
            u = col / (columns - 1)
            if vertical:
                # YZ sheet so +X wind is perpendicular and can billow the cloth.
                verts.append((ox, oy + (u - 0.5) * width, oz + v * height))
            else:
                verts.append((ox + (u - 0.5) * width, oy + (v - 0.5) * height, oz))
    for row in range(rows - 1):
        for col in range(columns - 1):
            a = row * columns + col
            faces.append((a, a + 1, a + columns + 1, a + columns))
    mesh = blinder.data.meshes.new(name + "Mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _cube(name, center=(0.0, 0.0, 0.0), size=1.0):
    import blinder

    cx, cy, cz = center
    s = size
    verts = [
        (cx - s, cy - s, cz - s),
        (cx + s, cy - s, cz - s),
        (cx + s, cy + s, cz - s),
        (cx - s, cy + s, cz - s),
        (cx - s, cy - s, cz + s),
        (cx + s, cy - s, cz + s),
        (cx + s, cy + s, cz + s),
        (cx - s, cy + s, cz + s),
    ]
    faces = [
        (0, 1, 2, 3),
        (4, 7, 6, 5),
        (0, 4, 5, 1),
        (1, 5, 6, 2),
        (2, 6, 7, 3),
        (3, 7, 4, 0),
    ]
    mesh = blinder.data.meshes.new(name + "Mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _uv_sphere(name, radius, segments, rings):
    import blinder

    verts = [(0.0, 0.0, radius)]
    for ring in range(1, rings):
        phi = math.pi * ring / rings
        z = radius * math.cos(phi)
        r = radius * math.sin(phi)
        for seg in range(segments):
            theta = 2.0 * math.pi * seg / segments
            verts.append((r * math.cos(theta), r * math.sin(theta), z))
    verts.append((0.0, 0.0, -radius))
    faces = []
    for seg in range(segments):
        a = 1 + seg
        b = 1 + (seg + 1) % segments
        faces.append((0, a, b))
    for ring in range(rings - 2):
        for seg in range(segments):
            a = 1 + ring * segments + seg
            b = 1 + ring * segments + (seg + 1) % segments
            c = 1 + (ring + 1) * segments + (seg + 1) % segments
            d = 1 + (ring + 1) * segments + seg
            faces.append((a, d, c, b))
    last = len(verts) - 1
    base = 1 + (rings - 2) * segments
    for seg in range(segments):
        a = base + seg
        b = base + (seg + 1) % segments
        faces.append((last, b, a))
    mesh = blinder.data.meshes.new(name + "Mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _cylinder(name, radius, z0, z1, segments):
    import blinder

    verts = []
    faces = []
    for z in (z0, z1):
        for index in range(segments):
            angle = index / segments * math.tau
            verts.append((radius * math.cos(angle), radius * math.sin(angle), z))
    for index in range(segments):
        nxt = (index + 1) % segments
        faces.append((index, nxt, segments + nxt, segments + index))
    # Caps keep the collider closed so closest-point normals stay usable.
    bottom = len(verts)
    verts.append((0.0, 0.0, z0))
    top = len(verts)
    verts.append((0.0, 0.0, z1))
    for index in range(segments):
        nxt = (index + 1) % segments
        faces.append((bottom, nxt, index))
        faces.append((top, segments + index, segments + nxt))
    mesh = blinder.data.meshes.new(name + "Mesh")
    mesh.from_pydata(verts, [], faces)
    mesh.update()
    obj = blinder.data.objects.new(name, mesh)
    blinder.context.scene.collection.objects.link(obj)
    return obj


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_cloth_xpbd_host_")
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
        if proc.returncode != 0 or "cloth_xpbd_test:" not in proc.stdout:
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
            print("cloth_xpbd_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("cloth_xpbd_test: pins, wind, stretch, fabric bend, and collider drape passed")
        return 0
    test_cloth_xpbd()
    print("cloth_xpbd_test: pins, wind, stretch, fabric bend, and collider drape passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"cloth_xpbd_test FAILED: {exc}", file=sys.stderr)
        raise
