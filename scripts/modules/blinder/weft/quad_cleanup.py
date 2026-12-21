#!/usr/bin/env python3
"""Lightweight, manifold-safe post-extraction untangle + pole cleanup for Weft quad meshes.

Only numpy + scipy.spatial.cKDTree are required.

cleanup_quad_mesh(V, Q, V_ref, T_ref, ...) -> (V_clean, Q_clean, stats)

Step A (topology, each edit validated and rolled back on failure):
  * valence-2 doublet removal (two quads sharing two edges at a valence-2 vertex -> one quad)
  * high-valence star split (valence >= 7): split v into v1/v2 and insert one quad (v1, r_i, v2, r_j)
  * optional tight 3-3 / 3-4 / 3-5 diagonal quad collapse
Step B (geometry):
  * targeted local untangle of quads with min corner SJ <= sj_target or flipped vs the reference normal,
    moving only the 2-ring interior vertices, projected to the reference surface every step
  * light projected relaxation of vertices touched by topology edits
Boundary vertices (open edges) are never moved, deleted or split.
"""
from __future__ import annotations

import time
import numpy as np
from scipy.spatial import cKDTree


# ----------------------------------------------------------------------------- OBJ io
def read_obj_quads(path):
    V, F = [], []
    with open(path) as f:
        for line in f:
            if line.startswith("v "):
                p = line.split()
                V.append((float(p[1]), float(p[2]), float(p[3])))
            elif line.startswith("f "):
                idx = [int(t.split("/")[0]) for t in line.split()[1:]]
                idx = [i - 1 if i > 0 else len(V) + i for i in idx]
                if len(idx) == 4:
                    F.append(idx)
                elif len(idx) > 4:
                    for k in range(1, len(idx) - 2):
                        pass
                    raise ValueError(f"non-quad face with {len(idx)} verts in {path}")
                else:
                    raise ValueError(f"triangle face in {path}")
    return np.asarray(V, dtype=np.float64), np.asarray(F, dtype=np.int64)


def read_obj_tris(path):
    V, T = [], []
    with open(path) as f:
        for line in f:
            if line.startswith("v "):
                p = line.split()
                V.append((float(p[1]), float(p[2]), float(p[3])))
            elif line.startswith("f "):
                idx = [int(t.split("/")[0]) for t in line.split()[1:]]
                idx = [i - 1 if i > 0 else len(V) + i for i in idx]
                for k in range(1, len(idx) - 1):
                    T.append((idx[0], idx[k], idx[k + 1]))
    return np.asarray(V, dtype=np.float64), np.asarray(T, dtype=np.int64)


def write_obj_quads(path, V, Q):
    with open(path, "w") as f:
        for v in V:
            f.write(f"v {v[0]:.9g} {v[1]:.9g} {v[2]:.9g}\n")
        for q in Q:
            f.write(f"f {q[0]+1} {q[1]+1} {q[2]+1} {q[3]+1}\n")


# ----------------------------------------------------------------------------- quality
def quad_corner_sj(V, Q):
    """(F, 4) corner scaled Jacobians exactly as lcqremesh.mesh.metrics.scaled_jacobians
    (sign relative to the quad's own diagonal normal)."""
    P = V[Q]
    n = np.cross(P[:, 2] - P[:, 0], P[:, 3] - P[:, 1])
    n = n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-300)
    out = np.empty((len(Q), 4))
    for k in range(4):
        a = P[:, (k + 1) % 4] - P[:, k]
        b = P[:, (k + 3) % 4] - P[:, k]
        L = np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1)
        out[:, k] = np.sum(np.cross(a, b) * n, axis=1) / np.maximum(L, 1e-300)
    return out


def quad_normals(V, Q):
    P = V[Q]
    n = np.cross(P[:, 2] - P[:, 0], P[:, 3] - P[:, 1])
    return n / np.maximum(np.linalg.norm(n, axis=1, keepdims=True), 1e-300)


def batch_corner_sj(P):
    """P (N, F, 4, 3) -> (N, F) min corner SJ (same definition as quad_corner_sj)."""
    n = np.cross(P[:, :, 2] - P[:, :, 0], P[:, :, 3] - P[:, :, 1])
    n = n / np.maximum(np.linalg.norm(n, axis=2, keepdims=True), 1e-300)
    worst = np.full(P.shape[:2], np.inf)
    for k in range(4):
        a = P[:, :, (k + 1) % 4] - P[:, :, k]
        b = P[:, :, (k + 3) % 4] - P[:, :, k]
        L = np.linalg.norm(a, axis=2) * np.linalg.norm(b, axis=2)
        sj = np.sum(np.cross(a, b) * n, axis=2) / np.maximum(L, 1e-300)
        worst = np.minimum(worst, sj)
    return worst, n


# ----------------------------------------------------------------------------- projector
class SurfaceProjector:
    """Closest-point projection onto a reference triangle mesh (cKDTree on centroids, k candidates,
    exact closest point on each candidate triangle)."""

    def __init__(self, Vr, Tr, k=16):
        self.Vr = np.asarray(Vr, dtype=np.float64)
        self.Tr = np.asarray(Tr, dtype=np.int64)
        self.A = self.Vr[self.Tr[:, 0]]
        self.B = self.Vr[self.Tr[:, 1]]
        self.C = self.Vr[self.Tr[:, 2]]
        self.N = np.cross(self.B - self.A, self.C - self.A)
        self.N /= np.maximum(np.linalg.norm(self.N, axis=1, keepdims=True), 1e-300)
        self.cent = (self.A + self.B + self.C) / 3.0
        self.tree = cKDTree(self.cent)
        self.k = int(min(k, len(self.Tr)))
        self.diag = float(np.linalg.norm(self.Vr.max(0) - self.Vr.min(0)))

    @staticmethod
    def _closest_on_tris(P, A, B, C):
        # Ericson, Real-Time Collision Detection, 5.1.5; P,A,B,C (M,3)
        AB = B - A; AC = C - A; AP = P - A
        d1 = np.sum(AB * AP, 1); d2 = np.sum(AC * AP, 1)
        BP = P - B
        d3 = np.sum(AB * BP, 1); d4 = np.sum(AC * BP, 1)
        CP = P - C
        d5 = np.sum(AB * CP, 1); d6 = np.sum(AC * CP, 1)
        vc = d1 * d4 - d3 * d2
        vb = d5 * d2 - d1 * d6
        va = d3 * d6 - d5 * d4
        out = np.empty_like(P)
        done = np.zeros(len(P), dtype=bool)
        m = (d1 <= 0) & (d2 <= 0); out[m] = A[m]; done |= m
        m = ~done & (d3 >= 0) & (d4 <= d3); out[m] = B[m]; done |= m
        m = ~done & (vc <= 0) & (d1 >= 0) & (d3 <= 0)
        den = d1 - d3; t = np.where(np.abs(den) > 0, d1 / np.where(np.abs(den) > 0, den, 1), 0)
        out[m] = A[m] + t[m, None] * AB[m]; done |= m
        m = ~done & (d6 >= 0) & (d5 <= d6); out[m] = C[m]; done |= m
        m = ~done & (vb <= 0) & (d2 >= 0) & (d6 <= 0)
        den = d2 - d6; t = np.where(np.abs(den) > 0, d2 / np.where(np.abs(den) > 0, den, 1), 0)
        out[m] = A[m] + t[m, None] * AC[m]; done |= m
        m = ~done & (va <= 0) & ((d4 - d3) >= 0) & ((d5 - d6) >= 0)
        den = (d4 - d3) + (d5 - d6); t = np.where(np.abs(den) > 0, (d4 - d3) / np.where(np.abs(den) > 0, den, 1), 0)
        out[m] = B[m] + t[m, None] * (C - B)[m]; done |= m
        m = ~done
        den = va + vb + vc
        den = np.where(np.abs(den) > 0, den, 1)
        v = vb / den; w = vc / den
        out[m] = (A + v[:, None] * AB + w[:, None] * AC)[m]
        return out

    def project(self, P, ref_normals=None):
        """Return (closest_points, triangle_normals, distances). If ref_normals is given, candidate
        triangles whose normal disagrees with the reference (dot < -0.2) are ignored when a
        consistent candidate exists (avoids snapping onto the opposite wall of thin parts)."""
        P = np.atleast_2d(np.asarray(P, dtype=np.float64))
        if len(P) == 0:
            return P.copy(), np.zeros_like(P), np.zeros(0)
        k = self.k
        _, idx = self.tree.query(P, k=k)
        idx = np.atleast_2d(idx)
        n = len(P)
        Pr = np.repeat(P, k, axis=0)
        ii = idx.reshape(-1)
        Q = self._closest_on_tris(Pr, self.A[ii], self.B[ii], self.C[ii]).reshape(n, k, 3)
        D = np.linalg.norm(Q - P[:, None, :], axis=2)
        if ref_normals is not None:
            dots = np.sum(self.N[idx] * np.asarray(ref_normals)[:, None, :], axis=2)
            ok = dots >= -0.2
            has = ok.any(axis=1)
            D = np.where(ok | ~has[:, None], D, np.inf)
        j = np.argmin(D, axis=1)
        rows = np.arange(n)
        cp = Q[rows, j]
        nrm = self.N[idx[rows, j]]
        return cp, nrm, np.linalg.norm(cp - P, axis=1)

    def flip_flags(self, V, Q, max_sweeps=3):
        """Per-quad flag: quad normal disagrees with the reference surface orientation.
        Reference orientation is fixed by a global vote + neighbour consistency sweeps so that
        inconsistent reference winding / thin parts do not create false flips. Seed quads are
        quads with SJ <= 0 or |dot| small, which are always treated as bad."""
        nq = quad_normals(V, Q)
        c = V[Q].mean(1)
        _, rn, _ = self.project(c, ref_normals=nq)
        dots = np.sum(nq * rn, axis=1)
        # global orientation vote (robust to a minority of flipped reference triangles)
        if np.sum(np.sign(dots)) < 0:
            dots = -dots
        ef = {}
        for fi, q in enumerate(Q):
            for t in range(4):
                a, b = int(q[t]), int(q[(t + 1) % 4])
                ef.setdefault((min(a, b), max(a, b)), []).append(fi)
        adj = [[] for _ in range(len(Q))]
        for fs in ef.values():
            if len(fs) == 2:
                adj[fs[0]].append(fs[1]); adj[fs[1]].append(fs[0])
        flip = dots < 0
        for _ in range(max_sweeps):
            new = flip.copy()
            for fi in np.where(np.abs(dots) < 0.9)[0]:
                nb = adj[fi]
                if not nb:
                    continue
                votes = sum(1 if flip[j] else -1 for j in nb)
                # trust neighbours when the reference is ambiguous or disagrees with all neighbours
                if abs(dots[fi]) < 0.5 or (votes > 0 and not flip[fi]) or (votes < 0 and flip[fi] and abs(dots[fi]) < 0.7):
                    if votes != 0:
                        new[fi] = votes > 0
            flip = new
        return flip, dots


# ----------------------------------------------------------------------------- mesh container
class QM:
    def __init__(self, V, Q):
        self.V = [np.asarray(v, dtype=np.float64).copy() for v in V]
        self.Q = [tuple(int(x) for x in q) for q in Q]
        self.sync()
        self.rebuild()

    def sync(self):
        self.Va = np.array(self.V, dtype=np.float64).reshape(-1, 3)

    def rebuild(self):
        Ql = self.Q
        alive = [fi for fi, q in enumerate(Ql) if q is not None]
        nf = len(alive)
        if nf == 0:
            self.ef = {}; self.vq = {}; self.nb = {}
            return
        Qa = np.asarray([Ql[fi] for fi in alive], dtype=np.int64)
        fa = np.asarray(alive, dtype=np.int64)
        # vertex -> faces
        fv = Qa.ravel()
        ff = np.repeat(fa, 4)
        order = np.argsort(fv, kind="stable")
        fv_s = fv[order]; ff_s = ff[order]
        cuts = np.flatnonzero(np.diff(fv_s)) + 1
        vq = {}
        starts = np.concatenate([[0], cuts])
        ends = np.concatenate([cuts, [len(fv_s)]])
        for a, b in zip(starts.tolist(), ends.tolist()):
            vq[int(fv_s[a])] = ff_s[a:b].tolist()
        self.vq = vq
        # edges
        E1 = Qa
        E2 = Qa[:, [1, 2, 3, 0]]
        lo = np.minimum(E1, E2).ravel()
        hi = np.maximum(E1, E2).ravel()
        ef_face = np.repeat(fa, 4)
        nv1 = int(max(lo.max(), hi.max())) + 1
        key = lo * nv1 + hi
        order = np.argsort(key, kind="stable")
        key_s = key[order]; face_s = ef_face[order]; lo_s = lo[order]; hi_s = hi[order]
        cuts = np.flatnonzero(np.diff(key_s)) + 1
        starts = np.concatenate([[0], cuts]).tolist()
        ends = np.concatenate([cuts, [len(key_s)]]).tolist()
        ef = {}
        nb = {}
        lo_l = lo_s.tolist(); hi_l = hi_s.tolist(); face_l = face_s.tolist()
        for a, b in zip(starts, ends):
            x = lo_l[a]; y = hi_l[a]
            ef[(x, y)] = face_l[a:b]
            nb.setdefault(x, set()).add(y)
            nb.setdefault(y, set()).add(x)
        self.ef = ef
        self.nb = nb

    # ---- incremental adjacency edits (journaled so snapshots can be restored cheaply)
    journal = None

    def _rec(self, entry):
        if self.journal is not None:
            self.journal.append(entry)

    def _drop_face(self, fi, q):
        for v in q:
            lst = self.vq.get(v)
            if lst is not None and fi in lst:
                self._rec(("vq_add", v, fi))
                lst.remove(fi)
        for t in range(4):
            a, b = q[t], q[(t + 1) % 4]
            e = (min(a, b), max(a, b))
            fs = self.ef.get(e)
            if fs is not None and fi in fs:
                self._rec(("ef_add", e, fi))
                fs.remove(fi)
                if not fs:
                    self._rec(("ef_del", e))
                    del self.ef[e]
                    self._rec(("nb_add", a, b))
                    self.nb[a].discard(b)
                    self.nb[b].discard(a)

    def _add_face(self, fi, q):
        for v in q:
            lst = self.vq.get(v)
            if lst is None:
                self._rec(("vq_new", v))
                lst = []
                self.vq[v] = lst
            self._rec(("vq_rem", v, fi))
            lst.append(fi)
        for t in range(4):
            a, b = q[t], q[(t + 1) % 4]
            e = (min(a, b), max(a, b))
            fs = self.ef.get(e)
            if fs is None:
                self._rec(("ef_new", e))
                fs = []
                self.ef[e] = fs
                self._rec(("nb_rem", a, b))
                self.nb.setdefault(a, set()).add(b)
                self.nb.setdefault(b, set()).add(a)
            self._rec(("ef_rem", e, fi))
            fs.append(fi)

    def set_face(self, fi, q_new):
        """Replace face fi (tuple or None) with q_new (tuple or None), updating adjacency."""
        old = self.Q[fi]
        if old is not None:
            self._drop_face(fi, old)
        self._rec(("Q", fi, old))
        self.Q[fi] = q_new
        if q_new is not None:
            self._add_face(fi, q_new)

    def add_face(self, q_new):
        fi = len(self.Q)
        self._rec(("Q_append", fi))
        self.Q.append(None)
        self.set_face(fi, q_new)
        return fi

    def undo_to(self, journal, mark):
        while len(journal) > mark:
            e = journal.pop()
            k = e[0]
            if k == "vq_add":
                self.vq[e[1]].append(e[2])
            elif k == "vq_rem":
                self.vq[e[1]].remove(e[2])
            elif k == "vq_new":
                self.vq.pop(e[1], None)
            elif k == "ef_add":
                self.ef[e[1]].append(e[2])
            elif k == "ef_rem":
                self.ef[e[1]].remove(e[2])
            elif k == "ef_del":
                self.ef[e[1]] = []
            elif k == "ef_new":
                self.ef.pop(e[1], None)
            elif k == "nb_add":
                a, b = e[1], e[2]
                self.nb.setdefault(a, set()).add(b)
                self.nb.setdefault(b, set()).add(a)
            elif k == "nb_rem":
                a, b = e[1], e[2]
                self.nb[a].discard(b)
                self.nb[b].discard(a)
            elif k == "Q":
                self.Q[e[1]] = e[2]
            elif k == "Q_append":
                del self.Q[e[1]:]

    def deg(self, v):
        return len(self.nb.get(v, ()))

    def boundary_verts(self):
        bv = set()
        for (a, b), fs in self.ef.items():
            if len(fs) == 1:
                bv.add(a); bv.add(b)
        return bv

    def alive_faces(self):
        return [fi for fi, q in enumerate(self.Q) if q is not None]

    def arrays(self):
        V = np.asarray(self.V, dtype=np.float64)
        Q = np.asarray([q for q in self.Q if q is not None], dtype=np.int64)
        used = np.unique(Q)
        remap = -np.ones(len(V), dtype=np.int64)
        remap[used] = np.arange(len(used))
        return V[used], remap[Q], used


def check_local_manifold(m: QM, verts, base_bnd_edges, base_nm):
    """Check faces/edges/links around the given vertices. Returns True if locally manifold and
    consistently oriented, with no new boundary edges."""
    faces = set()
    for v in verts:
        faces.update(m.vq.get(v, []))
    # edges of these faces
    for fi in faces:
        q = m.Q[fi]
        if len(set(q)) < 4:
            return False
        for t in range(4):
            a, b = q[t], q[(t + 1) % 4]
            fs = m.ef[(min(a, b), max(a, b))]
            if len(fs) > 2:
                return False
            if len(fs) == 1 and (min(a, b), max(a, b)) not in base_bnd_edges:
                return False
            if len(fs) == 2:
                f0, f1 = fs
                q0, q1 = m.Q[f0], m.Q[f1]
                d0 = any(q0[t2] == a and q0[(t2 + 1) % 4] == b for t2 in range(4))
                d1 = any(q1[t2] == a and q1[(t2 + 1) % 4] == b for t2 in range(4))
                if d0 == d1:
                    return False  # inconsistent orientation
    # vertex links
    for v in verts:
        inc = m.vq.get(v, [])
        if not inc:
            continue
        link = {}
        for fi in inc:
            q = m.Q[fi]
            k = q.index(v)
            a, b = q[(k + 1) % 4], q[(k + 3) % 4]
            link.setdefault(a, []).append(b)
            link.setdefault(b, []).append(a)
        if any(len(x) > 2 for x in link.values()):
            return False
        ends = [x for x, l in link.items() if len(l) == 1]
        is_bnd = any(len(m.ef[(min(v, u), max(v, u))]) == 1 for u in m.nb.get(v, ()))
        if is_bnd:
            if len(ends) != 2:
                return False
        else:
            if len(ends) != 0:
                return False
        # single loop/path
        start = ends[0] if ends else next(iter(link))
        seen = {start}
        prev, cur = None, start
        while True:
            nxt = [x for x in link[cur] if x != prev]
            if not nxt:
                break
            prev, cur = cur, nxt[0]
            if cur == start:
                break
            if cur in seen:
                return False
            seen.add(cur)
        if len(seen) != len(link):
            return False
        if len(m.nb.get(v, ())) < 2:
            return False
    return True


def global_check(m: QM, expect_boundary_edges):
    bnd = 0; nm = 0
    for e, fs in m.ef.items():
        if len(fs) == 1:
            bnd += 1
        elif len(fs) > 2:
            nm += 1
    dup = set(); ndup = 0
    for q in m.Q:
        if q is None:
            continue
        key = tuple(sorted(q))
        if key in dup:
            ndup += 1
        dup.add(key)
        if len(set(q)) < 4:
            ndup += 1
    return bnd == expect_boundary_edges and nm == 0 and ndup == 0, {"boundary_edges": bnd, "nonmanifold_edges": nm, "dup_or_degenerate": ndup}


# ----------------------------------------------------------------------------- main
def cleanup_quad_mesh(V, Q, V_ref, T_ref, *, lock_boundary=True, do_doublets=True, do_split=True,
                      do_collapse=True, do_untangle=True, sj_target=0.1, untangle_rounds=40,
                      verbose=False):
    t0 = time.time()
    VA = lambda: m.Va
    V = np.asarray(V, dtype=np.float64)
    Q = np.asarray(Q, dtype=np.int64)
    proj = SurfaceProjector(V_ref, T_ref, k=16)
    diag = proj.diag
    m = QM(V, Q)
    bnd_v = m.boundary_verts() if lock_boundary else set()
    base_bnd_edges = {e for e, fs in m.ef.items() if len(fs) == 1}
    n_bnd_edges = len(base_bnd_edges)

    journal = []
    m.journal = journal

    def snapshot():
        return (m.Va.copy(), len(journal))

    def restore(s):
        m.undo_to(journal, s[1])
        m.Va = s[0].copy()
        m.V = list(m.Va)

    def arrays_sj():
        Va, Qa, used_ = m.arrays()
        return Va, Qa, used_, quad_corner_sj(Va, Qa).min(1)

    def stats_now():
        Va, Qa, used_, sj = arrays_sj()
        degs = np.array([m.deg(int(v)) for v in used_])
        hist = {int(k): int(c) for k, c in zip(*np.unique(degs, return_counts=True))}
        return {
            "quads": int(len(Qa)),
            "inverted": int((sj <= 0).sum()),
            "neg_sj": int((sj < 0).sum()),
            "low_sj_lt_0.1": int((sj < sj_target).sum()),
            "sj_mean": round(float(sj.mean()), 4),
            "sj_min": round(float(sj.min()), 4),
            "max_valence": int(degs.max()),
            "irregular": int((degs != 4).sum()),
            "valence_hist": hist,
        }

    before = stats_now()
    touched = set()
    counts = {"doublets_removed": 0, "stars_split": 0, "dipoles_collapsed": 0, "rejected_edits": 0}

    def local_quality_ok(verts, sj_floor_before, allow_drop=0.0):
        faces = set()
        for v in verts:
            faces.update(m.vq.get(v, []))
        if not faces:
            return True
        fl = sorted(faces)
        Va = m.Va
        sj = quad_corner_sj(Va, np.asarray([m.Q[f] for f in fl], dtype=np.int64)).min(1)
        return float(sj.min()) >= sj_floor_before - allow_drop

    def faces_min_sj(faces):
        faces = [f for f in faces if m.Q[f] is not None]
        if not faces:
            return 1.0
        return float(quad_corner_sj(m.Va, np.asarray([m.Q[f] for f in faces], dtype=np.int64)).min())

    def relax_local(verts, rings=2, iters=6, step=0.5, pin=()):
        """Projected Laplacian relax of movable verts, accepted only if local min SJ does not drop."""
        verts = set(verts)
        for _ in range(rings):
            add = set()
            for v in verts:
                add.update(m.nb.get(v, ()))
            verts |= add
        movable = [v for v in verts if v not in bnd_v and v not in pin and m.vq.get(v)]
        if not movable:
            return
        for _ in range(iters):
            snap = snapshot()
            fl_before = set()
            for v in verts:
                fl_before.update(m.vq.get(v, []))
            sj_b = faces_min_sj(fl_before)
            newpos = {}
            for v in movable:
                nb = list(m.nb[v])
                avg = np.mean([m.V[u] for u in nb], axis=0)
                newpos[v] = m.V[v] + step * (avg - m.V[v])
            P = np.array([newpos[v] for v in movable])
            cp, _, _ = proj.project(P)
            for v, p in zip(movable, cp):
                m.V[v] = p
                m.Va[v] = p
            sj_a = faces_min_sj(fl_before)
            if sj_a < sj_b - 1e-9 and sj_a < sj_target:
                restore(snap)
                break

    log = []

    def ring_order(v):
        """Cyclic order of the edge-neighbours of interior vertex v (None if link is not a cycle)."""
        inc = m.vq.get(v, [])
        if len(inc) != m.deg(v) or len(inc) < 3:
            return None
        link = {}
        for fi in inc:
            q = m.Q[fi]
            k = q.index(v)
            a, o, b = q[(k + 1) % 4], q[(k + 2) % 4], q[(k + 3) % 4]
            for x, y in ((a, o), (o, b)):
                link.setdefault(x, set()).add(y)
                link.setdefault(y, set()).add(x)
        nbrs = set(m.nb[v])
        if any(len(link.get(u, ())) != 2 for u in nbrs):
            return None
        start = next(iter(nbrs))
        order = [start]
        prev_link = None
        cur = start
        while True:
            opts = [u for u in link[cur] if u != prev_link]
            if not opts:
                return None
            opp = opts[0]
            if opp in nbrs:
                return None
            nx2 = [u for u in link.get(opp, ()) if u != cur]
            if len(nx2) != 1 or nx2[0] not in nbrs:
                return None
            prev_link, cur = opp, nx2[0]
            if cur == start:
                break
            order.append(cur)
            if len(order) > len(nbrs):
                return None
        return order if len(order) == len(nbrs) else None

    def region_faces(verts):
        fs = set()
        for u in verts:
            fs.update(m.vq.get(u, []))
        return fs

    def expand(verts, rings):
        verts = set(verts)
        for _ in range(rings):
            add = set()
            for u in verts:
                add.update(m.nb.get(u, ()))
            verts |= add
        return verts

    def local_relax(seeds, rings=1, iters=5, step=0.5):
        region = expand(seeds, rings + 1)
        movable = [u for u in expand(seeds, rings) if u not in bnd_v and m.vq.get(u)]
        if not movable:
            return
        fl = sorted(region_faces(region))
        for _ in range(iters):
            snap = snapshot()
            sj_b = faces_min_sj(fl)
            P = []
            for u in movable:
                avg = np.mean([m.V[w] for w in m.nb[u]], axis=0)
                P.append(m.V[u] + step * (avg - m.V[u]))
            cp, _, _ = proj.project(np.array(P))
            for u, p in zip(movable, cp):
                m.V[u] = p
                m.Va[u] = p
            sj_a = faces_min_sj(fl)
            if sj_a < sj_b - 1e-9:
                restore(snap)
                break

    # ---------------- shared local projected optimiser (pattern search with analytic SJ probes)
    med_edge = None

    def _edge_scale():
        lens = [np.linalg.norm(m.V[a] - m.V[b]) for (a, b) in m.ef]
        return float(np.median(lens))

    def patch_eval(faces, ref_n, vids=None, pos=None, Qf=None):
        """Per-face quality: min corner SJ, negated when the face normal opposes the reference."""
        if Qf is None:
            Qf = np.asarray([m.Q[f] for f in faces], dtype=np.int64)
        Va = m.Va
        saved = None
        if vids is not None:
            saved = [(x, m.Va[x].copy()) for x in vids]
            for x, j in vids.items():
                m.Va[x] = pos[j]
        sj = quad_corner_sj(Va, Qf).min(1)
        if ref_n is not None:
            dots = np.sum(quad_normals(Va, Qf) * ref_n, axis=1)
            sj = np.where(dots < 0, -np.abs(sj), sj)
        if saved is not None:
            for x, p in saved:
                m.Va[x] = p
        return sj

    def patch_energy(s):
        return float(np.sum(np.maximum(0.0, 0.65 - s) ** 2) + 20.0 * np.sum(np.maximum(0.0, 0.05 - s) ** 2))

    def untangle_patch(seeds, rings=2, rounds=30, pin=(), step_frac=0.3, allow_flip_ref=True):
        """Move the (rings)-ring interior vertices around seeds on the reference surface to raise the
        worst local SJ. Pattern search: per movable vertex try tangent directions, accept a joint
        step only if #negative-quality faces does not increase and energy decreases. Keeps the best
        state seen. Boundary / pinned vertices never move."""
        nonlocal med_edge
        if med_edge is None:
            med_edge = _edge_scale()
        region_v = expand(set(seeds), rings)
        if not region_v:
            return
        eval_v = expand(region_v, 1)
        faces = sorted(region_faces(eval_v))
        if not faces:
            return
        mov = [u for u in sorted(region_v) if u not in bnd_v and u not in pin and m.vq.get(u)]
        if not mov:
            return
        ref_n = None
        if allow_flip_ref:
            Qf = np.asarray([m.Q[f] for f in faces], dtype=np.int64)
            Va = m.Va
            c = Va[Qf].mean(1)
            n0 = quad_normals(Va, Qf)
            _, rn, _ = proj.project(c, ref_normals=n0)
            dots = np.sum(n0 * rn, axis=1)
            ref_n = -rn if np.median(dots) < 0 else rn
        K = len(mov)
        fidx = {f: k for k, f in enumerate(faces)}
        inc_faces = {}
        Qloc = {}
        for u in mov:
            lf = [fidx[f] for f in m.vq.get(u, []) if f in fidx]
            inc_faces[u] = lf
            Qloc[u] = np.asarray([m.Q[faces[k]] for k in lf], dtype=np.int64).reshape(-1, 4)
        step = step_frac * med_edge
        P0 = np.array([m.V[u] for u in mov])
        best = None

        def commit(P):
            for kk, u in enumerate(mov):
                m.V[u] = P[kk]
                m.Va[u] = P[kk]

        def score(s):
            return (int((s <= 0).sum()), patch_energy(s), -float(s.min()))

        Qf_cache = np.asarray([m.Q[f] for f in faces], dtype=np.int64)
        s0 = patch_eval(faces, ref_n, Qf=Qf_cache)
        best = score(s0) + (P0.copy(),)
        cur = P0.copy()
        for _ in range(rounds):
            s_cur = patch_eval(faces, ref_n, Qf=Qf_cache)
            e_cur = patch_energy(s_cur)
            neg_cur = int((s_cur <= 0).sum())
            _, nrm, _ = proj.project(cur)
            ref = np.tile(np.array([1.0, 0.0, 0.0]), (K, 1))
            ref[np.abs(nrm[:, 0]) > 0.9] = np.array([0.0, 1.0, 0.0])
            t1 = np.cross(nrm, ref); t1 /= np.maximum(np.linalg.norm(t1, axis=1, keepdims=True), 1e-300)
            t2 = np.cross(nrm, t1)
            dirs = [t1, -t1, t2, -t2, (t1 + t2) / 1.41421, -(t1 + t2) / 1.41421, (t1 - t2) / 1.41421, -(t1 - t2) / 1.41421]
            cand = np.concatenate([cur + step * dv for dv in dirs], axis=0)
            cp, _, _ = proj.project(cand)
            disp = np.zeros((K, 3))
            any_d = False
            bad_faces = [f for f, sv in zip(faces, s_cur) if sv <= sj_target]
            active_v = expand(set(int(x) for f in bad_faces for x in m.Q[f]), 1) if bad_faces else set()
            act = [kk for kk, u in enumerate(mov) if not (bad_faces and u not in active_v)]
            if act:
                D = len(dirs)
                cands_act = cp.reshape(D, K, 3)[:, act, :]  # (D, A, 3)
                A_ = len(act)
                # incident faces per active vertex, padded
                maxF = max(1, max(len(inc_faces[mov[kk]]) for kk in act))
                P = np.zeros((D, A_, maxF, 4, 3))
                valid = np.zeros((A_, maxF), dtype=bool)
                isU = np.zeros((A_, maxF, 4), dtype=bool)
                refN = np.zeros((A_, maxF, 3))
                for ai, kk in enumerate(act):
                    u = mov[kk]
                    lf = inc_faces[u]
                    for fi_, k_ in enumerate(lf):
                        q = m.Q[faces[k_]]
                        for c in range(4):
                            if q[c] == u:
                                isU[ai, fi_, c] = True
                            else:
                                P[:, ai, fi_, c, :] = m.Va[q[c]]
                        valid[ai, fi_] = True
                        if ref_n is not None:
                            refN[ai, fi_] = ref_n[k_]
                for c in range(4):
                    msk = isU[:, :, c]
                    if msk.any():
                        P[:, :, :, c, :][msk[None, :, :].repeat(D, axis=0)] = np.broadcast_to(cands_act[:, :, None, :], (D, A_, maxF, 3))[msk[None, :, :].repeat(D, axis=0)]
                sjb, nb_ = batch_corner_sj(P.reshape(D * A_, maxF, 4, 3))
                sjb = sjb.reshape(D, A_, maxF)
                nb_ = nb_.reshape(D, A_, maxF, 3)
                if ref_n is not None:
                    dots = np.sum(nb_ * refN[None], axis=3)
                    sjb = np.where(dots < 0, -np.abs(sjb), sjb)
                sjb = np.where(valid[None], sjb, 1.0)
                base_loc = np.ones((A_, maxF))
                for ai, kk in enumerate(act):
                    lf = inc_faces[mov[kk]]
                    base_loc[ai, :len(lf)] = s_cur[lf]
                neg_c = (sjb <= 0).sum(2)
                neg_b = (base_loc <= 0).sum(1)
                e_c = (np.maximum(0.0, 0.65 - sjb) ** 2 + 20.0 * np.maximum(0.0, 0.05 - sjb) ** 2).sum(2)
                e_b = (np.maximum(0.0, 0.65 - base_loc) ** 2 + 20.0 * np.maximum(0.0, 0.05 - base_loc) ** 2).sum(1)
                gain = e_b[None] - e_c
                gain = np.where(neg_c > neg_b[None], -np.inf, gain)
                best_d = np.argmax(gain, axis=0)
                best_g = gain[best_d, np.arange(A_)]
                for ai, kk in enumerate(act):
                    if best_g[ai] > 1e-12:
                        disp[kk] = cands_act[best_d[ai], ai] - cur[kk]
                        any_d = True
            if not any_d:
                step *= 0.5
                if step < 0.004 * med_edge:
                    break
                continue
            accepted = False
            for alpha in (1.0, 0.5):
                trial, _, _ = proj.project(cur + alpha * disp)
                commit(trial)
                s_t = patch_eval(faces, ref_n, Qf=Qf_cache)
                if int((s_t <= 0).sum()) <= neg_cur and patch_energy(s_t) < e_cur - 1e-12:
                    cur = trial; accepted = True; break
            if not accepted:
                commit(cur)
                step *= 0.5
                if step < 0.004 * med_edge:
                    break
            s_now = patch_eval(faces, ref_n, Qf=Qf_cache)
            key = score(s_now)
            if key < best[:3]:
                best = key + (cur.copy(),)
            if best[0] == 0 and -best[2] > sj_target and best[1] < 1e-10:
                break
        commit(best[3])

    # ---------------- Step A1: valence-2 doublets
    if do_doublets:
        for _sweep in range(20):
            changed = False
            for v in sorted(m.nb.keys()):
                if m.deg(v) != 2 or v in bnd_v or len(m.vq.get(v, [])) != 2:
                    continue
                f1, f2 = m.vq[v]
                q1, q2 = m.Q[f1], m.Q[f2]
                n1, n2 = sorted(m.nb[v])
                if n1 in bnd_v or n2 in bnd_v:
                    continue
                # removing v lowers the valence of both neighbours by 1: never create a new valence-2 vertex
                if m.deg(n1) <= 3 or m.deg(n2) <= 3:
                    continue
                directed = []
                for q in (q1, q2):
                    for t in range(4):
                        a, b = q[t], q[(t + 1) % 4]
                        if v not in (a, b):
                            directed.append((a, b))
                nxt = dict(directed)
                if len(directed) != 4 or len(nxt) != 4:
                    continue
                start = directed[0][0]
                cyc = [start]
                cur = nxt.get(start)
                while cur is not None and cur != start and len(cyc) <= 4:
                    cyc.append(cur)
                    cur = nxt.get(cur)
                if cur != start or len(cyc) != 4 or len(set(cyc)) != 4:
                    continue
                snap = snapshot()
                chk = expand(set(cyc), 1)
                sj_b = faces_min_sj(region_faces(chk))
                m.set_face(f1, tuple(cyc))
                m.set_face(f2, None)
                good = check_local_manifold(m, chk, base_bnd_edges, 0)
                reason = "manifold"
                if good:
                    sj_m = faces_min_sj([f1])
                    sj_a = faces_min_sj(region_faces(chk))
                    # the merged quad must not be inverted; the region must not get worse
                    if sj_m <= 0.0 and sj_m < sj_b - 1e-12:
                        good = False; reason = "merged_inverted"
                    elif sj_a < min(sj_b, 0.0) - 1e-9:
                        good = False; reason = "region_worse"
                if good:
                    counts["doublets_removed"] += 1
                    touched.update(chk)
                    changed = True
                    log.append({"op": "doublet", "v": int(v), "sj_before": round(sj_b, 4), "merged_sj": round(sj_m, 4)})
                else:
                    restore(snap)
                    counts["rejected_edits"] += 1
                    log.append({"op": "doublet_reject", "v": int(v), "reason": reason})
            if not changed:
                break

    # cascade: doublets whose removal leaves a valence-2 neighbour (neighbour had valence 3).
    # Remove the doublet provisionally and keep removing the newly created valence-2 doublets; commit
    # only if the chain ends with no valence-2 vertex left and the result is manifold with SJ > 0.
    if do_doublets:
        def try_remove_doublet(v):
            if m.deg(v) != 2 or v in bnd_v or len(m.vq.get(v, [])) != 2:
                return None
            f1, f2 = m.vq[v]
            n1, n2 = sorted(m.nb[v])
            if n1 in bnd_v or n2 in bnd_v:
                return None
            directed = []
            for q in (m.Q[f1], m.Q[f2]):
                for t in range(4):
                    a, b = q[t], q[(t + 1) % 4]
                    if v not in (a, b):
                        directed.append((a, b))
            nxt = dict(directed)
            if len(directed) != 4 or len(nxt) != 4:
                return None
            start = directed[0][0]
            cyc = [start]
            cur = nxt.get(start)
            while cur is not None and cur != start and len(cyc) <= 4:
                cyc.append(cur)
                cur = nxt.get(cur)
            if cur != start or len(cyc) != 4 or len(set(cyc)) != 4:
                return None
            chk = expand(set(cyc), 1)
            m.set_face(f1, tuple(cyc))
            m.set_face(f2, None)
            if not check_local_manifold(m, chk, base_bnd_edges, 0):
                return None
            return chk

        for v0 in sorted(m.nb.keys()):
            if m.deg(v0) != 2 or v0 in bnd_v:
                continue
            snap = snapshot()
            touched_c = set()
            ok = True
            queue = [v0]
            removed = 0
            steps = 0
            while queue and steps < 12:
                steps += 1
                v = queue.pop(0)
                if m.deg(v) != 2:
                    continue
                chk = try_remove_doublet(v)
                if chk is None:
                    ok = False
                    break
                removed += 1
                touched_c |= chk
                queue.extend(u for u in chk if m.deg(u) == 2 and u not in bnd_v)
            if ok:
                left2 = [u for u in touched_c if m.deg(u) == 2]
                sj_c = faces_min_sj(region_faces(expand(touched_c, 1)))
                if left2 or sj_c <= 0.0:
                    ok = False
            if ok and removed:
                counts["doublets_removed"] += removed
                counts["doublet_cascades"] = counts.get("doublet_cascades", 0) + 1
                touched.update(touched_c)
                log.append({"op": "doublet_cascade", "v": int(v0), "removed": removed, "min_sj": round(float(sj_c), 4)})
            else:
                restore(snap)

    # ---------------- Step A2: split high-valence stars
    split_log = []
    if do_split:
        for _pass in range(4):
            stars = sorted([v for v in list(m.nb.keys()) if m.deg(v) >= 7 and v not in bnd_v], key=lambda v: -m.deg(v))
            if not stars:
                break
            any_split = False
            for v in stars:
                d = m.deg(v)
                if d < 7 or v in bnd_v:
                    continue
                order = ring_order(v)
                if order is None:
                    log.append({"op": "split_skip", "v": int(v), "reason": "ring"})
                    continue
                cands = []
                for i in range(d):
                    for j in range(i + 1, d):
                        a = j - i
                        b = d - a
                        if a < 2 or b < 2:
                            continue
                        ri, rj = order[i], order[j]
                        if ri in bnd_v or rj in bnd_v:
                            continue
                        d1, d2 = a + 1, b + 1
                        # keep both new vertices at valence <= 6 (a 7+ result would just move the problem)
                        if max(d1, d2) > 6 or min(d1, d2) < 3:
                            continue
                        gi, gj = m.deg(ri), m.deg(rj)
                        if max(gi + 1, gj + 1) > 5:
                            continue
                        score = abs(d1 - 5) + abs(d2 - 5) + 0.5 * (abs(gi + 1 - 4) + abs(gj + 1 - 4))
                        cands.append((score, i, j))
                cands.sort()
                if not cands:
                    log.append({"op": "split_skip", "v": int(v), "reason": "no_candidate_pair",
                                "ring_valences": [int(m.deg(u)) for u in order]})
                for score, i, j in cands:
                    ri, rj = order[i], order[j]
                    sideA = set(order[i:j + 1])
                    sideB = set(order[j:] + order[:i + 1])
                    inc = list(m.vq[v])
                    snap = snapshot()
                    v2 = len(m.V)
                    m.V.append(m.V[v].copy())
                    m.sync()
                    assign_ok = True
                    nB = 0
                    for fi in inc:
                        q = m.Q[fi]
                        others = [x for x in q if x != v]
                        inA = sum(1 for x in others if x in sideA)
                        inB = sum(1 for x in others if x in sideB)
                        if inA >= 2 and not (inB >= 2):
                            pass
                        elif inB >= 2 and not (inA >= 2):
                            m.set_face(fi, tuple(v2 if x == v else x for x in q))
                            nB += 1
                        else:
                            assign_ok = False
                            break
                    reason = "assign"
                    good = assign_ok and 0 < nB < len(inc)
                    if good:
                        base = m.V[v].copy()
                        new_fi = m.add_face((v, ri, v2, rj))

                        def orient_bad():
                            for t in range(4):
                                a_, b_ = m.Q[new_fi][t], m.Q[new_fi][(t + 1) % 4]
                                fs = m.ef[(min(a_, b_), max(a_, b_))]
                                if len(fs) == 2:
                                    o = fs[0] if fs[1] == new_fi else fs[1]
                                    qo = m.Q[o]
                                    if any(qo[t2] == a_ and qo[(t2 + 1) % 4] == b_ for t2 in range(4)):
                                        return True
                            return False
                        if orient_bad():
                            m.set_face(new_fi, (v, rj, v2, ri))
                        # candidate placements for the two copies: offset perpendicular to the cut chord
                        # r_i -> r_j (toward each side's interior), then keep the best after a patch untangle
                        topo_snap = snapshot()
                        chord = m.V[rj] - m.V[ri]
                        cl = np.linalg.norm(chord)
                        _, nref, _ = proj.project(base[None, :])
                        nref = nref[0]
                        perp = np.cross(nref, chord)
                        perp /= max(np.linalg.norm(perp), 1e-300)
                        sideA_ids = [u for u in sideA if u not in (ri, rj)]
                        cA = np.mean([m.V[u] for u in sideA_ids], axis=0) if sideA_ids else base
                        if np.dot(perp, cA - base) < 0:
                            perp = -perp
                        placements = [(base, base)]
                        for fperp in (0.15, 0.3, 0.45):
                            placements.append((base + fperp * cl * perp, base - fperp * cl * perp))
                        for fa in (0.35, 0.6):
                            cB_ids = [u for u in sideB if u not in (ri, rj)]
                            cB = np.mean([m.V[u] for u in cB_ids], axis=0) if cB_ids else base
                            placements.append((base + fa * (cA - base), base + fa * (cB - base)))
                        best = None
                        for (pa, pb) in placements:
                            restore(topo_snap)
                            cp, _, _ = proj.project(np.array([pa, pb]))
                            m.V[v] = cp[0]; m.V[v2] = cp[1]
                            m.Va[v] = cp[0]; m.Va[v2] = cp[1]
                            untangle_patch({v, v2, ri, rj}, rings=1, rounds=25)
                            fan = set(m.vq.get(v, [])) | set(m.vq.get(v2, []))
                            sjf = faces_min_sj(fan)
                            if best is None or sjf > best[0]:
                                best = (sjf, snapshot())
                        restore(best[1])
                        sj_new = best[0]
                        chk = {v, v2, ri, rj} | sideA | sideB
                        good = check_local_manifold(m, chk, base_bnd_edges, 0)
                        reason = "manifold"
                        if good:
                            if sj_new <= 0.05:
                                good = False; reason = f"sj_low {sj_new:.3f}"
                    if good:
                        counts["stars_split"] += 1
                        split_log.append({"pole": int(v), "valence": int(d),
                                          "new_valences": [int(j - i + 1), int(d - (j - i) + 1)],
                                          "ring_valence_before": [int(m.deg(ri) - 1), int(m.deg(rj) - 1)],
                                          "fan_min_sj": round(float(sj_new), 4)})
                        touched.update(chk)
                        any_split = True
                        break
                    else:
                        restore(snap)
                        counts["rejected_edits"] += 1
                        log.append({"op": "split_reject", "v": int(v), "pair": [int(ri), int(rj)], "reason": reason})
            if not any_split:
                break

    # ---------------- Step A3: diagonal dipole collapse
    collapse_log = []
    if do_collapse:
        for _pass in range(3):
            any_c = False
            for fi in range(len(m.Q)):
                q = m.Q[fi]
                if q is None:
                    continue
                for (ia, ic, ib, idd) in ((0, 2, 1, 3), (1, 3, 0, 2)):
                    a, c, b, dd = q[ia], q[ic], q[ib], q[idd]
                    if a in bnd_v or c in bnd_v or b in bnd_v or dd in bnd_v:
                        continue
                    da, dc, db, ddv = m.deg(a), m.deg(c), m.deg(b), m.deg(dd)
                    pair = sorted((da, dc))
                    if not (pair[0] == 3 and pair[1] in (3, 4, 5)):
                        continue
                    if db < 5 or ddv < 5:
                        continue
                    if (min(a, c), max(a, c)) in m.ef:
                        continue
                    merged = da + dc - 2
                    if merged > 6 or merged < 3:
                        continue
                    irr = lambda x: 0 if x == 4 else 1
                    delta = irr(merged) - irr(da) - irr(dc) + (irr(db - 1) - irr(db)) + (irr(ddv - 1) - irr(ddv))
                    if delta >= 0:
                        continue
                    # neighbourhood overlap check: a and c must not share neighbours other than b, dd
                    if (m.nb[a] & m.nb[c]) - {b, dd}:
                        continue
                    snap = snapshot()
                    ring = expand({a, b, c, dd}, 1)
                    sj_b = faces_min_sj(region_faces(ring))
                    m.set_face(fi, None)
                    for fj in range(len(m.Q)):
                        qq = m.Q[fj]
                        if qq is not None and c in qq:
                            m.set_face(fj, tuple(a if x == c else x for x in qq))
                    m.V[a] = 0.5 * (m.V[a] + m.V[c])
                    m.Va[a] = m.V[a]
                    cp, _, _ = proj.project(np.array([m.V[a]]))
                    m.V[a] = cp[0]
                    m.Va[a] = cp[0]
                    chk = (ring - {c}) | {a}
                    good = check_local_manifold(m, chk, base_bnd_edges, 0)
                    if good:
                        local_relax({a}, rings=1, iters=4, step=0.5)
                        sj_a = faces_min_sj(region_faces(ring - {c}))
                        if sj_a <= 0.0 or sj_a < min(sj_b, sj_target) - 0.05:
                            good = False
                    if good:
                        counts["dipoles_collapsed"] += 1
                        collapse_log.append({"quad": int(fi), "diag_valences": [int(da), int(dc)], "merged_valence": int(merged)})
                        touched.update(chk)
                        any_c = True
                        break
                    else:
                        restore(snap)
                        counts["rejected_edits"] += 1
            if not any_c:
                break

    ok_glob, ginfo = global_check(m, n_bnd_edges)
    if not ok_glob:
        m = QM(V, Q)
        counts["global_rollback"] = True
        m.rebuild()

    after_topo = stats_now()

    # ---------------- Step B: targeted geometric untangle
    unt_iters = 0
    unt_info = {}
    if do_untangle:
        m.rebuild()
        Va, Qa, used = m.arrays()
        sj_all = quad_corner_sj(Va, Qa).min(1)
        flip, dots = proj.flip_flags(Va, Qa)
        bad = np.where((sj_all <= sj_target) | flip)[0]
        unt_info["bad_quads_before_untangle"] = int(len(bad))
        unt_info["flipped_vs_ref_before_untangle"] = int(flip.sum())
        if len(bad):
            # map compact ids -> working ids (m uses original ids; arrays() drops unused)
            vq_c = {}
            for fi, q in enumerate(Qa):
                for x in q:
                    vq_c.setdefault(int(x), []).append(fi)
            bad_set = set(int(f) for f in bad)
            parent = {f: f for f in bad_set}
            def find(x):
                while parent[x] != x:
                    parent[x] = parent[parent[x]]; x = parent[x]
                return x
            for x in set(int(y) for f in bad_set for y in Qa[f]):
                fl = [f for f in vq_c.get(x, []) if f in bad_set]
                for g in fl[1:]:
                    parent[find(g)] = find(fl[0])
            groups = {}
            for f in bad_set:
                groups.setdefault(find(f), []).append(f)
            clusters = list(groups.values())
            improved = 0
            for comp in clusters:
                seeds = set(int(used[int(x)]) for f in comp for x in Qa[f])
                snap = snapshot()
                faces_before = sorted(region_faces(expand(seeds, 3)))
                sj_b = faces_min_sj(faces_before)
                untangle_patch(seeds, rings=2, rounds=untangle_rounds, allow_flip_ref=True)
                unt_iters += 1
                sj_a = faces_min_sj(faces_before)
                if sj_a < sj_b - 1e-9 and sj_a <= 0.0:
                    restore(snap)
                elif sj_a > sj_b + 1e-6:
                    improved += 1
                else:
                    # accept if not worse
                    if sj_a < sj_b - 1e-9:
                        restore(snap)
            unt_info["clusters"] = len(clusters)
            unt_info["clusters_improved"] = improved

    # final pass: any quad still at SJ <= 0 gets a stronger local projected untangle
    m.rebuild()
    Va_f, Qa_f, used_f = m.arrays()
    sj_f = quad_corner_sj(Va_f, Qa_f).min(1)
    left = np.where(sj_f <= 0.0)[0]
    unt_info["final_pass_quads"] = int(len(left))
    for fi in left:
        seeds = set(int(used_f[int(x)]) for x in Qa_f[fi])
        snap = snapshot()
        before_f = faces_min_sj(region_faces(expand(seeds, 3)))
        untangle_patch(seeds, rings=3, rounds=60, step_frac=0.15, allow_flip_ref=False)
        after_f = faces_min_sj(region_faces(expand(seeds, 3)))
        if after_f < before_f - 1e-12 and after_f <= 0.0 and before_f > 0.0:
            restore(snap)
        elif after_f < before_f - 1e-12 and before_f <= 0.0 and after_f < before_f:
            restore(snap)

    # light relax of topology-touched vertices (only if it does not hurt)
    if touched:
        m.rebuild()
        snap = snapshot()
        b4 = stats_now()
        local_relax(touched, rings=1, iters=4, step=0.4)
        af = stats_now()
        if af["inverted"] > b4["inverted"] or af["low_sj_lt_0.1"] > b4["low_sj_lt_0.1"]:
            restore(snap)

    # boundary lock verification
    bnd_after = m.boundary_verts()
    Va_final, Qa_final, used_final = m.arrays()
    after = stats_now()
    ok_glob, ginfo = global_check(m, n_bnd_edges)
    elapsed = time.time() - t0
    stats = {
        "inverted_before": before["inverted"], "inverted_after": after["inverted"],
        "neg_sj_before": before["neg_sj"], "neg_sj_after": after["neg_sj"],
        "max_valence_before": before["max_valence"], "max_valence_after": after["max_valence"],
        "irreg_before": before["irregular"], "irreg_after": after["irregular"],
        "doublets_removed": counts["doublets_removed"],
        "stars_split": counts["stars_split"],
        "dipoles_collapsed": counts["dipoles_collapsed"],
        "rejected_edits": counts["rejected_edits"],
        "untangle_iters": int(unt_iters),
        "elapsed_s": round(elapsed, 3),
        "quads_before": before["quads"], "quads_after": after["quads"],
        "before": before, "after_topology": after_topo, "after": after,
        "boundary_vertices_locked": int(len(bnd_v)),
        "boundary_edges": ginfo["boundary_edges"],
        "nonmanifold_edges": ginfo["nonmanifold_edges"],
        "manifold_ok": bool(ok_glob),
        "split_log": split_log,
        "edit_log": log,
        "collapse_log": collapse_log,
        "untangle": unt_info,
    }
    if counts.get("global_rollback"):
        stats["global_rollback"] = True
    return Va_final, Qa_final, stats


def main():
    import argparse, json
    ap = argparse.ArgumentParser(description="Post-extraction untangle + pole cleanup for quad meshes")
    ap.add_argument("quads_obj")
    ap.add_argument("ref_obj", help="reference triangle mesh the quads should lie on")
    ap.add_argument("-o", "--output", required=True)
    ap.add_argument("--stats", default=None)
    ap.add_argument("--no-collapse", action="store_true")
    a = ap.parse_args()
    V, Q = read_obj_quads(a.quads_obj)
    Vr, Tr = read_obj_tris(a.ref_obj)
    Vc, Qc, st = cleanup_quad_mesh(V, Q, Vr, Tr, do_collapse=not a.no_collapse)
    write_obj_quads(a.output, Vc, Qc)
    if a.stats:
        with open(a.stats, "w") as f:
            json.dump(st, f, indent=2)
    print(json.dumps(st, indent=2))


if __name__ == "__main__":
    main()
