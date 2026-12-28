"""Geodesic distance on a triangle mesh by the heat method of Crane et al.

Upstream LCQRemesh asks potpourri3d for this distance. Blinder's embedded Python
does not ship that wheel, so the same solver is used when it is installed and a
cotangent-Laplacian heat method in SciPy is used otherwise. Collar reach,
protrusion tips, and rings round a rim all read this distance.
"""
from __future__ import annotations

import numpy as np
import scipy.sparse as sp
import scipy.sparse.linalg as spla


def distance_solver(vertices, triangles, t_coef=1.0):
    """A heat-method solver. potpourri3d is used when that package imports."""
    vertices = np.asarray(vertices, dtype=np.float64)
    triangles = np.asarray(triangles, dtype=np.int64)
    try:
        import potpourri3d as pp3d
    except ImportError:
        return HeatMethodDistanceSolver(vertices, triangles, t_coef=t_coef)
    return pp3d.MeshHeatMethodDistanceSolver(vertices, triangles, t_coef=float(t_coef))


class HeatMethodDistanceSolver:
    """Crane heat method with the factorization cached for repeated sources."""

    def __init__(self, vertices, triangles, t_coef=1.0):
        self.vertices = np.ascontiguousarray(vertices, dtype=np.float64)
        self.triangles = np.ascontiguousarray(triangles, dtype=np.int64)
        self.t_coef = float(t_coef)
        usable = self.triangles
        if len(usable):
            points = self.vertices[usable]
            doubled = np.linalg.norm(np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]), axis=1)
            usable = usable[doubled > 0.0]
        self._components = _face_components(len(self.vertices), usable)
        self._solved = {}

    def compute_distance(self, source):
        return self.compute_distance_multisource([int(source)])

    def compute_distance_multisource(self, sources):
        sources = np.unique(np.asarray(list(sources), dtype=np.int64))
        distance = np.full(len(self.vertices), np.inf, dtype=np.float64)
        if sources.size == 0 or len(self.triangles) == 0:
            return distance
        for label in np.unique(self._components[sources]):
            members = np.flatnonzero(self._components == label)
            local_sources = np.flatnonzero(self._components[sources] == label)
            phi = self._component_distance(int(label), members, sources[local_sources])
            distance[members] = phi
        return distance

    def _component_distance(self, label, members, sources):
        cached = self._solved.get(label)
        if cached is None:
            cached = _ComponentHeat(self.vertices, self.triangles, members, self.t_coef)
            self._solved[label] = cached
        return cached.distance(sources)


class _ComponentHeat:
    def __init__(self, vertices, triangles, members, t_coef):
        self.members = members
        remap = np.full(int(members.max()) + 1 if len(members) else 0, -1, dtype=np.int64)
        remap[members] = np.arange(len(members))
        faces = triangles[np.all(np.isin(triangles, members), axis=1)]
        local_faces = remap[faces] if len(faces) else np.zeros((0, 3), dtype=np.int64)
        local_vertices = vertices[members]
        if len(local_faces):
            points = local_vertices[local_faces]
            doubled = np.linalg.norm(np.cross(points[:, 1] - points[:, 0], points[:, 2] - points[:, 0]), axis=1)
            local_faces = local_faces[doubled > 0.0]
        self.faces = local_faces
        self.vertices = local_vertices
        self.remap = remap
        n = len(members)
        mass, laplacian, self.grad_ops, self.areas = _operators(self.vertices, self.faces)
        lengths = _edge_lengths(self.vertices, self.faces)
        h = float(lengths.mean()) if len(lengths) else 1.0
        step = max(float(t_coef), 1e-8) * h * h
        heat = (mass + step * laplacian).tocsc()
        # A zero-area component leaves a zero mass row. Keep the heat solve defined.
        heat = heat + sp.diags(np.where(mass.diagonal() > 0.0, 0.0, 1.0))
        self.heat_solve = _factor(heat)
        pinned = laplacian.tolil()
        pinned[0, :] = 0.0
        pinned[:, 0] = 0.0
        pinned[0, 0] = 1.0
        self.poisson_solve = _factor(pinned.tocsc())
        self.n = n

    def distance(self, sources):
        local = self.remap[np.asarray(sources, dtype=np.int64)]
        local = local[local >= 0]
        rhs = np.zeros(self.n, dtype=np.float64)
        if local.size:
            rhs[local] = 1.0
        heat = np.asarray(self.heat_solve(rhs), dtype=np.float64).reshape(-1)
        gradient = np.einsum("fij,fi->fj", self.grad_ops, heat[self.faces]) if len(self.faces) else np.zeros((0, 3))
        norm = np.linalg.norm(gradient, axis=1)
        direction = np.zeros_like(gradient)
        good = norm > 1e-15
        direction[good] = -gradient[good] / norm[good, None]
        divergence = _divergence(direction, self.faces, self.vertices, self.areas, self.n)
        # L is the positive stiffness matrix, so L phi = -div matches Delta phi = div.
        divergence[0] = 0.0
        phi = np.asarray(self.poisson_solve(-divergence), dtype=np.float64).reshape(-1)
        phi -= float(np.min(phi))
        # Vertices that only touch zero-area faces are not in the solve.
        used = np.zeros(self.n, dtype=bool)
        if len(self.faces):
            used[self.faces.reshape(-1)] = True
        phi[~used] = np.inf
        if local.size:
            phi[local[used[local]]] = 0.0
        return phi


def _factor(matrix):
    try:
        return spla.factorized(matrix)
    except Exception:
        def solve(rhs, matrix=matrix):
            return spla.spsolve(matrix, rhs)
        return solve


def _edge_lengths(vertices, faces):
    if len(faces) == 0:
        return np.zeros(0)
    edges = np.concatenate([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]])
    edges = np.sort(edges, axis=1)
    edges = np.unique(edges, axis=0)
    return np.linalg.norm(vertices[edges[:, 0]] - vertices[edges[:, 1]], axis=1)


def _operators(vertices, faces):
    n = len(vertices)
    if len(faces) == 0:
        empty = sp.csr_matrix((n, n))
        return sp.diags(np.ones(n)), empty, np.zeros((0, 3, 3)), np.zeros(0)
    i, j, k = faces[:, 0], faces[:, 1], faces[:, 2]
    pi, pj, pk = vertices[i], vertices[j], vertices[k]
    normal = np.cross(pj - pi, pk - pi)
    doubled = np.linalg.norm(normal, axis=1)
    areas = 0.5 * doubled
    unit = np.zeros_like(normal)
    good = doubled > 0.0
    unit[good] = normal[good] / doubled[good, None]

    def cotan(u, v):
        cross = np.linalg.norm(np.cross(u, v), axis=1)
        dot = np.einsum("ij,ij->i", u, v)
        out = np.zeros(len(u))
        ok = cross > 0.0
        out[ok] = dot[ok] / cross[ok]
        return out

    cot_i = cotan(pj - pi, pk - pi)
    cot_j = cotan(pk - pj, pi - pj)
    cot_k = cotan(pi - pk, pj - pk)
    rows = np.concatenate([j, k, k, i, i, j])
    cols = np.concatenate([k, j, i, k, j, i])
    data = 0.5 * np.concatenate([cot_i, cot_i, cot_j, cot_j, cot_k, cot_k])
    weight = sp.coo_matrix((data, (rows, cols)), shape=(n, n)).tocsr()
    laplacian = sp.diags(np.asarray(weight.sum(axis=1)).ravel()) - weight
    mass = np.zeros(n)
    np.add.at(mass, i, areas / 3.0)
    np.add.at(mass, j, areas / 3.0)
    np.add.at(mass, k, areas / 3.0)
    # grad phi_i = unit_normal x (opposite edge) / (2A)
    grad = np.zeros((len(faces), 3, 3))
    scale = np.zeros(len(faces))
    scale[good] = 1.0 / doubled[good]
    grad[:, 0] = np.cross(unit, pk - pj) * scale[:, None]
    grad[:, 1] = np.cross(unit, pi - pk) * scale[:, None]
    grad[:, 2] = np.cross(unit, pj - pi) * scale[:, None]
    return sp.diags(mass), laplacian.tocsr(), grad, areas


def _divergence(direction, faces, vertices, areas, n):
    div = np.zeros(n)
    if len(faces) == 0:
        return div
    i, j, k = faces[:, 0], faces[:, 1], faces[:, 2]
    pi, pj, pk = vertices[i], vertices[j], vertices[k]
    cot_i = _cotan(pj - pi, pk - pi)
    cot_j = _cotan(pk - pj, pi - pj)
    cot_k = _cotan(pi - pk, pj - pk)
    # Crane: 1/2 sum cot(opposite) * edge · X, with edges oriented outward from the vertex.
    np.add.at(div, i, 0.5 * (cot_k * np.einsum("ij,ij->i", pj - pi, direction) + cot_j * np.einsum("ij,ij->i", pk - pi, direction)))
    np.add.at(div, j, 0.5 * (cot_i * np.einsum("ij,ij->i", pk - pj, direction) + cot_k * np.einsum("ij,ij->i", pi - pj, direction)))
    np.add.at(div, k, 0.5 * (cot_j * np.einsum("ij,ij->i", pi - pk, direction) + cot_i * np.einsum("ij,ij->i", pj - pk, direction)))
    return div


def _cotan(u, v):
    cross = np.linalg.norm(np.cross(u, v), axis=1)
    dot = np.einsum("ij,ij->i", u, v)
    out = np.zeros(len(u))
    ok = cross > 0.0
    out[ok] = dot[ok] / cross[ok]
    return out


def _face_components(n, triangles):
    if n == 0:
        return np.zeros(0, dtype=np.int64)
    parent = np.arange(n)

    def find(a):
        while parent[a] != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    for a, b, c in triangles:
        ra, rb, rc = find(int(a)), find(int(b)), find(int(c))
        parent[rb] = ra
        parent[rc] = ra
    labels = np.array([find(i) for i in range(n)], dtype=np.int64)
    _, inverse = np.unique(labels, return_inverse=True)
    return inverse
