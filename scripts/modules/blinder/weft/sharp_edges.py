"""Artist-marked sharp edges for the parameterization's hard-edge grid locking.

The file named by the sharp_edges parameter (or the Weft --sharp-edges flag) lists edges
of the input triangle mesh that the artist marked sharp. Accepted formats:

* text: one edge per line, "v0 v1" (0-based vertex indices of the input OBJ as written; 1-based
  if the file says "# 1-based"), or six numbers "x0 y0 z0 x1 y1 z1" (3D endpoints). # comments.
* JSON: a list of [v0, v1], a list of [[x,y,z],[x,y,z]], or an object with key "edges".
* OBJ: its "l v0 v1 ..." polyline records (1-based; v lines give the endpoints when present).

Every edge is kept as its two 3D endpoints and matched by position onto whatever mesh the
parameterizer finally sees (after sliver cleaning, component splits, half-mesh slicing), so the
marking survives re-indexing. An endpoint pair that no longer is a single mesh edge (e.g. split by
a new vertex) marks the chain of mesh edges along the straight segment between them.
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

STATE = {"segments": None, "source": None, "mapped": 0, "unmapped": 0}


def read_obj_vertices(path):
    verts = []
    with open(path) as f:
        for line in f:
            if line.startswith("v "):
                p = line.split()
                verts.append([float(p[1]), float(p[2]), float(p[3])])
    return np.asarray(verts, dtype=np.float64).reshape(-1, 3)


def load_sharp_edges(path, mesh_path):
    """Return (N, 2, 3) endpoint pairs in the coordinates of the mesh file mesh_path."""
    path = Path(path)
    text = path.read_text()
    V = read_obj_vertices(mesh_path) if str(mesh_path).lower().endswith(".obj") else None
    one_based = "# 1-based" in text or "#1-based" in text
    index_edges, point_edges = [], []

    def add(item):
        arr = np.asarray(item, dtype=np.float64)
        if arr.shape == (2,) and np.all(arr == np.round(arr)):
            index_edges.append([int(arr[0]), int(arr[1])])
        elif arr.shape == (2, 3):
            point_edges.append(arr)
        elif arr.shape == (6,):
            point_edges.append(arr.reshape(2, 3))
        else:
            raise ValueError(f"{path}: cannot read sharp edge {item!r}")

    if path.suffix.lower() == ".json" or text.lstrip().startswith(("[", "{")):
        data = json.loads(text)
        if isinstance(data, dict):
            one_based = one_based or bool(data.get("one_based", False))
            data = data.get("edges", [])
        for item in data:
            add(item)
    elif path.suffix.lower() == ".obj":
        obj_v = read_obj_vertices(path)
        for line in text.splitlines():
            if line.startswith("l "):
                ids = [int(t.split("/")[0]) for t in line.split()[1:]]
                ids = [i - 1 if i > 0 else len(obj_v) + i for i in ids]
                for a, b in zip(ids[:-1], ids[1:]):
                    if len(obj_v):
                        point_edges.append(np.stack([obj_v[a], obj_v[b]]))
                    else:
                        index_edges.append([a, b])
    else:
        for line in text.splitlines():
            line = line.split("#", 1)[0].strip()
            if not line:
                continue
            add([float(t) for t in line.replace(",", " ").split()])

    segments = list(point_edges)
    if index_edges:
        if V is None:
            raise ValueError(f"{path}: index pairs need an .obj input mesh")
        idx = np.asarray(index_edges, dtype=np.int64)
        if one_based or (idx.min() >= 1 and idx.max() == len(V)):
            idx = idx - 1
        if idx.min() < 0 or idx.max() >= len(V):
            raise ValueError(f"{path}: vertex index out of range for {mesh_path} ({len(V)} vertices)")
        segments.extend(V[idx])
    return np.asarray(segments, dtype=np.float64).reshape(-1, 2, 3)


def configure(parameters, mesh_path):
    """Called once per lcqremesh run, before meshing."""
    STATE.update(segments=None, source=None, mapped=0, unmapped=0)
    src = parameters.get("sharp_edges")
    if src in (None, "", False):
        return
    segs = load_sharp_edges(src, mesh_path)
    STATE.update(segments=segs, source=str(src))


def map_to_mesh(vertices, faces, tol_frac=1e-4):
    """Marked edges of faces (vertex pairs), from the stored endpoint segments."""
    segs = STATE["segments"]
    if segs is None or not len(segs):
        return np.zeros((0, 2), dtype=np.int64)
    from scipy.spatial import cKDTree
    vertices = np.asarray(vertices, dtype=np.float64)
    diag = float(np.linalg.norm(vertices.max(0) - vertices.min(0)))
    tol = tol_frac * diag
    tree = cKDTree(vertices)
    edges = np.sort(np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1)
    edges = np.unique(edges, axis=0)
    adj = {}
    for a, b in edges:
        adj.setdefault(int(a), []).append(int(b))
        adj.setdefault(int(b), []).append(int(a))
    edge_set = {tuple(e) for e in edges.tolist()}
    out = set()
    mapped = unmapped = 0
    for p0, p1 in segs:
        d0, i0 = tree.query(p0)
        d1, i1 = tree.query(p1)
        if d0 > tol or d1 > tol:
            continue  # not on this component / half
        if i0 == i1:
            unmapped += 1
            continue
        key = (min(int(i0), int(i1)), max(int(i0), int(i1)))
        if key in edge_set:
            out.add(key)
            mapped += 1
            continue
        seg = vertices[i1] - vertices[i0]
        L2 = float(seg @ seg)
        prev, cur, ok = -1, int(i0), False
        chain = []
        for _ in range(64):
            best, best_t = None, None
            t_cur = float((vertices[cur] - vertices[i0]) @ seg) / L2
            for nb in adj.get(cur, []):
                if nb == prev:
                    continue
                t = float((vertices[nb] - vertices[i0]) @ seg) / L2
                off = np.linalg.norm(vertices[nb] - (vertices[i0] + np.clip(t, 0, 1) * seg))
                if t > t_cur + 1e-9 and off <= tol and (best_t is None or t < best_t):
                    best, best_t = nb, t
            if best is None:
                break
            chain.append((min(cur, best), max(cur, best)))
            prev, cur = cur, best
            if cur == int(i1):
                ok = True
                break
        if ok:
            out.update(chain)
            mapped += 1
        else:
            unmapped += 1
    STATE["mapped"] += mapped
    STATE["unmapped"] += unmapped
    return np.asarray(sorted(out), dtype=np.int64).reshape(-1, 2)
