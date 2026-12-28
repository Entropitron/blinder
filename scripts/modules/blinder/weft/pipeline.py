# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Weft v6.2 ONNX remesh used by blinder_retopo.

mesh_features -> onnx_predict -> lcqremesh
(ring_parameterizer + qex_extract) -> optional quad cleanup and planar simplify.
dino_tier off (the default) feeds --no-dino zeros and does not import PyTorch.
A DINOv2 tier fills sem_feats and has_sem. QuadriFlow stays a separate backend.
Triangle order is canonicalized before the solve, because BMesh face order is
not stable across UV-sphere builds and the remesh follows that order.
"""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

import numpy as np

SYMMETRY_MODES = ("off", "auto", "force", "exact")
PLANAR_MODES = ("off", "quads", "ngons")


class WeftError(RuntimeError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


class WeftUnavailable(WeftError):
    def __init__(self, message: str):
        super().__init__("DEPENDENCY_MISSING", message)


class WeftFailed(WeftError):
    def __init__(self, message: str):
        super().__init__("WEFT_FAILED", message)


_SOLVE_LOG_LIMIT = 400
_SOLVE_LOG_TAIL = 24


class _SolveLog:
    """Bounded collector for lcqremesh log lines."""

    def __init__(self):
        self.lines: list[str] = []
        self.seen = 0

    def __call__(self, message) -> None:
        self.seen += 1
        self.lines.append(str(message))
        if len(self.lines) > _SOLVE_LOG_LIMIT:
            self.lines = self.lines[-_SOLVE_LOG_LIMIT:]

    def tail(self, count: int = _SOLVE_LOG_TAIL) -> list[str]:
        return self.lines[-count:]

    def qex_failure(self) -> str | None:
        for line in reversed(self.lines):
            lowered = line.lower()
            if "qex_extract" in lowered or "libqex" in lowered:
                return line
        return None

    def summary(self) -> dict:
        return {
            "lines": int(self.seen),
            "qex_extract": self.qex_failure(),
            "tail": self.tail(),
        }


def _solve_failure(prefix: str, log: _SolveLog) -> WeftFailed:
    parts = [prefix]
    qex = log.qex_failure()
    if qex:
        parts.append(qex)
    tail = log.tail()
    if tail:
        parts.append("solver log: " + " | ".join(tail))
    return WeftFailed(" ".join(parts))


def _ensure_lcqremesh() -> None:
    try:
        import lcqremesh  # noqa: F401
        return
    except ImportError:
        root = Path(__file__).resolve().parents[4]
        extra = root / "extern" / "lcqremesh"
        if extra.is_dir():
            sys.path.insert(0, str(extra))
        import lcqremesh  # noqa: F401


def _bind_drivers() -> None:
    """Point lcqremesh at the installed ring_parameterizer and qex_extract.

    ``lcqremesh.param.remesh`` copies ``LCQREMESH_BUILD`` into module globals when
    it is first imported. ``weft_available`` imports the remesher before a solve,
    and a packaged build does not set that variable, so the snapshot would stay
    on ``lcqremesh/cpp/build`` and every candidate would fail to find the driver.
    """
    from .paths import driver_path

    build = driver_path("ring_parameterizer").parent
    os.environ["LCQREMESH_BUILD"] = str(build)
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    module = sys.modules.get("lcqremesh.param.remesh")
    if module is not None:
        module.BUILD = build
        module.PARAMETERIZER = build / "ring_parameterizer"
        module.QEX = build / "qex_extract"


def weft_available(*, model_file=None, require_model: bool = True) -> tuple[bool, str]:
    """True when the ONNX model, native drivers, and Python runtime all import."""
    try:
        from .paths import driver_path, model_path

        driver_path("ring_parameterizer")
        driver_path("qex_extract")
        if require_model:
            if model_file:
                if not Path(model_file).expanduser().is_file():
                    raise FileNotFoundError(f"Weft ONNX model {model_file} not found.")
            else:
                model_path()
            import onnxruntime  # noqa: F401
        import scipy  # noqa: F401
        import yaml  # noqa: F401
        import trimesh  # noqa: F401
        import numba  # noqa: F401
        _bind_drivers()
        _ensure_lcqremesh()
        import lcqremesh.remesher  # noqa: F401
    except Exception as exc:
        return False, f"Weft v6.2 ONNX runtime is unavailable ({exc})."
    return True, ""


def _prepare_runtime() -> None:
    _bind_drivers()
    _ensure_lcqremesh()


def _canonical_triangles_with_order(vertices, triangles):
    """Order triangles by vertex index, keeping winding.

    BMesh face iteration follows mempool slots. Building a UV sphere leaves that
    order different from one call to the next, while the vertex coordinates stay
    put. The symmetry sample and the parameterizer both follow triangle order, so
    an unstable face order moves the Hausdorff result. Vertex indices are left
    unchanged, so sharp edges and vertex density keep the same indices.
    """
    verts = np.asarray(vertices, dtype=np.float64)
    tris = np.asarray(triangles, dtype=np.int64)
    if len(tris) == 0:
        return verts, tris, np.zeros((0,), dtype=np.int64)
    start = np.argmin(tris, axis=1)
    rolled = np.empty_like(tris)
    rows = np.arange(len(tris))
    for corner in range(3):
        rolled[:, corner] = tris[rows, (start + corner) % 3]
    order = np.lexsort((rolled[:, 2], rolled[:, 1], rolled[:, 0]))
    return verts, rolled[order], order


def _canonical_triangles(vertices, triangles):
    verts, tris, _order = _canonical_triangles_with_order(vertices, triangles)
    return verts, tris


def _write_obj(path: Path, vertices, faces) -> None:
    with path.open("w", encoding="utf-8") as handle:
        for v in vertices:
            handle.write(f"v {v[0]:.8g} {v[1]:.8g} {v[2]:.8g}\n")
        for face in faces:
            ids = " ".join(str(int(i) + 1) for i in face)
            handle.write(f"f {ids}\n")


def _read_obj(path: Path):
    verts = []
    faces = []
    for line in path.read_text(encoding="utf-8").splitlines():
        if line.startswith("v "):
            p = line.split()
            verts.append([float(p[1]), float(p[2]), float(p[3])])
        elif line.startswith("f "):
            faces.append([int(tok.split("/")[0]) - 1 for tok in line.split()[1:]])
    return np.asarray(verts, dtype=np.float64), faces


def _couple(pred, vertices, triangles, enabled: bool, sem_feats=None, prototype_prior=None):
    """Couple partial symmetry. Returns direction, density, confidence, extra npz."""
    direction = np.asarray(pred["direction"], dtype=np.float32)
    log_size = np.asarray(pred["log_size"], dtype=np.float32)
    density = np.asarray(pred["density_scale"], dtype=np.float32)
    confidence = np.asarray(pred["confidence"], dtype=np.float32)
    if prototype_prior is not None:
        prior = np.asarray(prototype_prior, dtype=np.float32).reshape(-1)
        if prior.shape != log_size.shape:
            raise WeftFailed("DINOv2 prototype prior does not match the face count.")
        log_size = (log_size + prior).astype(np.float32)
    extra = {}
    stats = {"enabled": False}
    if not enabled:
        if prototype_prior is not None:
            centered = (log_size - np.median(log_size)).astype(np.float32)
            density = np.clip(np.exp(centered), 0.4, 5.0).astype(np.float32)
        return direction, density, confidence, extra, stats
    from .partial_symmetry import compute_partial_symmetry_v62, couple_rosy_and_sizing

    feats = pred["features"]
    n_p, _d_p, twin, w_field, w_dens, stats = compute_partial_symmetry_v62(
        feats["V"], feats["T"], feats["normals"], sem_feats=sem_feats,
    )
    if stats.get("enabled"):
        e1 = feats["e1"].astype(np.float64)
        e2 = feats["e2"].astype(np.float64)
        direction, _ = couple_rosy_and_sizing(
            direction.astype(np.float64), e1, e2, None, feats["edge_index"],
            n_p, twin, w_field, alpha=0.90,
        )
        direction = np.asarray(direction, dtype=np.float32)
        b1 = 0.5 * 0.90 * w_dens
        log_size = ((1.0 - b1) * log_size + b1 * log_size[twin]).astype(np.float32)
        ei = feats["edge_index"]
        if ei.shape[1] > 0:
            src, dst = ei[0], ei[1]
            deg = np.bincount(dst, minlength=len(log_size)).astype(np.float32)
            inv = 1.0 / np.maximum(deg, 1.0)
            for _ in range(3):
                nb = np.zeros_like(log_size)
                np.add.at(nb, dst, log_size[src])
                log_size = 0.70 * log_size + 0.30 * (nb * inv)
        Vf = feats["V"].astype(np.float64)
        Tf = feats["T"]
        cent = Vf[Tf].mean(axis=1)
        span_f = Vf.max(0) - Vf.min(0)
        span_in = np.maximum(vertices.max(0) - vertices.min(0), 1e-12)
        sc = float(np.median(span_f / span_in))
        bc_in = (vertices.min(0) + vertices.max(0)) / 2.0
        bc_ft = (Vf.min(0) + Vf.max(0)) / 2.0
        cent = (cent - bc_ft) / sc + bc_in
        extra = {
            "sym_src_centroid": cent.astype(np.float32),
            "sym_twin_centroid": cent[twin].astype(np.float32),
            "sym_weight": np.asarray(w_dens, dtype=np.float32),
        }
    centered = (log_size - np.median(log_size)).astype(np.float32)
    density = np.clip(np.exp(centered), 0.4, 5.0).astype(np.float32)
    return direction, density, confidence, extra, stats


def _apply_vertex_density(density, triangles, vertex_density):
    if vertex_density is None:
        return density
    weights = np.asarray(vertex_density, dtype=np.float64)
    face = weights[np.asarray(triangles, dtype=np.int64)].mean(axis=1)
    # QuadriFlow treats the attribute as faces per area (edge ~ 1/sqrt(scale)).
    # Weft's face scale is linear density, and its relax step pulls edges back
    # toward uniform, so the exponent is a little above 1/2 to land on that ratio.
    linear = np.maximum(face, 1e-6) ** 0.75
    return (np.asarray(density, dtype=np.float64) * linear).astype(np.float32)


def _env_threads(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or str(raw).strip() == "":
        return int(default)
    try:
        value = int(str(raw).strip())
    except ValueError:
        return int(default)
    return max(1, value)


def onnx_thread_count() -> int:
    return _env_threads("BLINDER_WEFT_ONNX_THREADS", 1)


def raster_thread_count() -> int:
    if os.environ.get("BLINDER_WEFT_RASTER_THREADS"):
        return _env_threads("BLINDER_WEFT_RASTER_THREADS", 4)
    return _env_threads("OMP_NUM_THREADS", 4) if os.environ.get("OMP_NUM_THREADS") else 4


def extract_sharp_pairs(vertices, triangles, angle_deg: float) -> list[list[int]]:
    """Crease edges whose dihedral angle is at least ``angle_deg``, plus boundary edges."""
    verts = np.asarray(vertices, dtype=np.float64)
    tris = np.asarray(triangles, dtype=np.int64)
    if len(tris) == 0:
        return []
    p0 = verts[tris[:, 0]]
    p1 = verts[tris[:, 1]]
    p2 = verts[tris[:, 2]]
    normals = np.cross(p1 - p0, p2 - p0)
    lengths = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = normals / np.maximum(lengths, 1e-12)
    edge_faces: dict[tuple[int, int], list[int]] = {}
    for face_index, tri in enumerate(tris):
        for a, b in ((int(tri[0]), int(tri[1])), (int(tri[1]), int(tri[2])), (int(tri[2]), int(tri[0]))):
            key = (a, b) if a < b else (b, a)
            edge_faces.setdefault(key, []).append(face_index)
    threshold = math_radians(float(angle_deg))
    pairs = []
    for (a, b), faces in edge_faces.items():
        if len(faces) == 1:
            pairs.append([a, b])
            continue
        if len(faces) != 2:
            pairs.append([a, b])
            continue
        n0 = normals[faces[0]]
        n1 = normals[faces[1]]
        cosine = float(np.clip(np.dot(n0, n1), -1.0, 1.0))
        angle = float(np.arccos(cosine))
        if angle + 1e-9 >= threshold:
            pairs.append([a, b])
    pairs.sort()
    return pairs


def math_radians(degrees: float) -> float:
    import math

    return math.radians(float(degrees))


def _sharp_file(path: Path, vertices, sharp_edges, segments=None) -> str | None:
    lines = []
    if sharp_edges is not None:
        pairs = np.asarray(sharp_edges, dtype=np.float64)
        if pairs.size:
            if pairs.ndim == 2 and pairs.shape[1] == 2:
                idx = pairs.astype(np.int64)
                if idx.min() < 0 or idx.max() >= len(vertices):
                    raise WeftError("INVALID_PARAM", "sharp_edges vertex index is out of range.")
                for a, b in idx:
                    p, q = vertices[int(a)], vertices[int(b)]
                    lines.append(
                        f"{p[0]:.8g} {p[1]:.8g} {p[2]:.8g} {q[0]:.8g} {q[1]:.8g} {q[2]:.8g}"
                    )
            else:
                raise WeftError("INVALID_PARAM", "sharp_edges must be a list of [i, j] pairs.")
    if segments is not None:
        for item in segments:
            pts = np.asarray(item, dtype=np.float64)
            if pts.shape != (2, 3) or not np.isfinite(pts).all():
                raise WeftError("INVALID_PARAM", "guide segments must be two finite [x, y, z] points.")
            p, q = pts
            lines.append(
                f"{p[0]:.8g} {p[1]:.8g} {p[2]:.8g} {q[0]:.8g} {q[1]:.8g} {q[2]:.8g}"
            )
    if not lines:
        return None
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


def load_direction_field(path, *, face_count: int | None = None) -> dict:
    """Load a precomputed Weft direction-field .npz.

    Required key: ``direction_u`` with shape ``(faces, 3)``. Optional
    ``confidence`` and ``density_scale`` are length ``faces``. Extra keys used
    by the remesher (symmetry centroids) are kept when present.
    """
    field_path = Path(path).expanduser()
    if not field_path.is_file():
        raise WeftError("INVALID_PARAM", f"weft_field {field_path} is missing or is not a file.")
    if field_path.suffix.lower() != ".npz":
        raise WeftError("INVALID_PARAM", f"weft_field must be a .npz file, got {field_path.name!r}.")
    try:
        blob = np.load(field_path, allow_pickle=False)
    except Exception as exc:
        raise WeftError("INVALID_PARAM", f"weft_field {field_path} could not be read as .npz ({exc}).") from exc
    try:
        keys = set(blob.files)
        if "direction_u" not in keys:
            raise WeftError(
                "INVALID_PARAM",
                f"weft_field {field_path} is missing direction_u. Keys: {sorted(keys)}.",
            )
        direction = np.asarray(blob["direction_u"], dtype=np.float64)
        if direction.ndim != 2 or direction.shape[1] != 3:
            raise WeftError(
                "INVALID_PARAM",
                f"weft_field direction_u must have shape (faces, 3), got {tuple(direction.shape)}.",
            )
        if not np.isfinite(direction).all():
            raise WeftError("INVALID_PARAM", "weft_field direction_u contains non-finite values.")
        faces = int(direction.shape[0])
        if faces < 1:
            raise WeftError("INVALID_PARAM", "weft_field direction_u has no faces.")
        if face_count is not None and faces != int(face_count):
            raise WeftError(
                "INVALID_PARAM",
                f"weft_field direction_u has {faces} faces but the prepared mesh has {int(face_count)} triangles.",
            )
        confidence = np.ones(faces, dtype=np.float32)
        if "confidence" in keys:
            confidence = np.asarray(blob["confidence"], dtype=np.float32).reshape(-1)
            if confidence.shape != (faces,):
                raise WeftError(
                    "INVALID_PARAM",
                    f"weft_field confidence must have shape ({faces},), got {tuple(np.asarray(blob['confidence']).shape)}.",
                )
            if not np.isfinite(confidence).all():
                raise WeftError("INVALID_PARAM", "weft_field confidence contains non-finite values.")
        density = np.ones(faces, dtype=np.float32)
        if "density_scale" in keys:
            density = np.asarray(blob["density_scale"], dtype=np.float32).reshape(-1)
            if density.shape != (faces,):
                raise WeftError(
                    "INVALID_PARAM",
                    f"weft_field density_scale must have shape ({faces},), got {tuple(np.asarray(blob['density_scale']).shape)}.",
                )
            if not np.isfinite(density).all() or float(np.min(density)) <= 0.0:
                raise WeftError("INVALID_PARAM", "weft_field density_scale must be finite and positive.")
        extra = {}
        for key in ("sym_src_centroid", "sym_twin_centroid", "sym_weight"):
            if key in keys:
                extra[key] = np.asarray(blob[key])
        return {
            "direction": direction.astype(np.float32),
            "confidence": confidence,
            "density_scale": density,
            "extra": extra,
            "faces": faces,
            "path": str(field_path),
        }
    finally:
        blob.close()


def _permute_field(field: dict, order) -> dict:
    order = np.asarray(order, dtype=np.int64)
    extra = {}
    for key, value in (field.get("extra") or {}).items():
        array = np.asarray(value)
        extra[key] = array[order] if array.shape[:1] == (len(order),) else array
    return {
        "direction": np.asarray(field["direction"], dtype=np.float32)[order],
        "confidence": np.asarray(field["confidence"], dtype=np.float32)[order],
        "density_scale": np.asarray(field["density_scale"], dtype=np.float32)[order],
        "extra": extra,
        "faces": int(len(order)),
        "path": field.get("path"),
    }


def _guide_segments(polylines) -> list:
    segments = []
    for poly in polylines or ():
        points = np.asarray(poly, dtype=np.float64)
        if points.ndim != 2 or points.shape[1] != 3 or len(points) < 2:
            raise WeftError("INVALID_PARAM", "flow.guides polylines must be lists of at least two [x, y, z] points.")
        if not np.isfinite(points).all():
            raise WeftError("INVALID_PARAM", "flow.guides polyline points must be finite.")
        for start, end in zip(points[:-1], points[1:]):
            segments.append(np.stack([start, end]))
    return segments


def _make_tangent(direction, vertices, triangles):
    """Drop the normal component so the field is in the mesh frame lcqremesh expects."""
    vertices = np.asarray(vertices, dtype=np.float64)
    triangles = np.asarray(triangles, dtype=np.int64)
    p0 = vertices[triangles[:, 0]]
    p1 = vertices[triangles[:, 1]]
    p2 = vertices[triangles[:, 2]]
    normal = np.cross(p1 - p0, p2 - p0)
    normal /= np.maximum(np.linalg.norm(normal, axis=1, keepdims=True), 1e-12)
    tangent = np.asarray(direction, dtype=np.float64)
    tangent = tangent - np.sum(tangent * normal, axis=1, keepdims=True) * normal
    length = np.linalg.norm(tangent, axis=1, keepdims=True)
    bad = length[:, 0] < 1e-8
    if np.any(bad):
        edge = p1[bad] - p0[bad]
        edge /= np.maximum(np.linalg.norm(edge, axis=1, keepdims=True), 1e-12)
        tangent[bad] = edge
        length[bad] = 1.0
    return (tangent / length).astype(np.float32)


def solver_overrides(
    *,
    target,
    sharp_path,
    sharp_angle,
    min_crease,
    time_limit: float,
    workers: int = 2,
    collar_sizes=None,
    protrusion_collars=None,
    solver_symmetry=None,
    more_overrides=(),
) -> list[str]:
    """lcqremesh --set overrides. Collar, protrusion, and solver symmetry stay at native defaults unless set."""
    overrides = [
        f"workers={int(workers)}",
        f"time_limit={int(time_limit)}",
        f"target_quads={int(max(12, target))}",
        f"hard_edge_degrees={float(sharp_angle)}",
        f"min_crease={float(min_crease)}",
        "sharp_edges=null" if not sharp_path else f"sharp_edges={sharp_path}",
    ]
    if collar_sizes is not None:
        overrides.append("collar_sizes=[" + ",".join(str(int(item)) for item in collar_sizes) + "]")
    if protrusion_collars is not None:
        overrides.append("protrusion_collars=" + ("true" if protrusion_collars else "false"))
    if solver_symmetry is not None:
        overrides.append("symmetry.enabled=" + ("true" if solver_symmetry else "false"))
    overrides.extend(more_overrides)
    return overrides


def _solve(
    vertices,
    triangles,
    direction,
    density,
    confidence,
    extra,
    target,
    sharp_path,
    sharp_angle,
    min_crease,
    work: Path,
    time_limit: float,
    more_overrides=(),
    *,
    workers: int = 2,
    collar_sizes=None,
    protrusion_collars=None,
    solver_symmetry=None,
):
    _prepare_runtime()
    from lcqremesh.cli import load_config
    from lcqremesh.remesher import remesh_mesh

    work.mkdir(parents=True, exist_ok=True)
    obj = work / "in.obj"
    _write_obj(obj, vertices, triangles)
    direction = _make_tangent(direction, vertices, triangles)
    payload = {
        "direction_u": np.ascontiguousarray(direction, dtype=np.float32),
        "confidence": np.ascontiguousarray(confidence, dtype=np.float32),
        "density_scale": np.ascontiguousarray(density, dtype=np.float32),
    }
    payload.update(extra)
    np.savez(work / "field.npz", **payload)
    overrides = solver_overrides(
        target=target,
        sharp_path=sharp_path,
        sharp_angle=sharp_angle,
        min_crease=min_crease,
        time_limit=time_limit,
        workers=workers,
        collar_sizes=collar_sizes,
        protrusion_collars=protrusion_collars,
        solver_symmetry=solver_symmetry,
        more_overrides=more_overrides,
    )
    params = load_config(overrides=tuple(overrides))
    log = _SolveLog()
    try:
        report = remesh_mesh(obj, work / "field.npz", work / "out", params, log=log)
    except (Exception, SystemExit) as exc:
        raise _solve_failure(f"Weft remesh failed ({exc}).", log) from exc
    quads = work / "out" / "quads.obj"
    if not quads.is_file():
        detail = report.get("error") if isinstance(report, dict) else None
        starts = report.get("starts") if isinstance(report, dict) else None
        if starts:
            detail = f"{detail}; {starts}"
        raise _solve_failure(f"Weft produced no quad mesh ({detail}).", log)
    out_v, out_f = _read_obj(quads)
    if not out_f:
        raise _solve_failure("Weft wrote an empty mesh.", log)
    summary = {
        "target_quads": int(max(12, target)),
        "faces": int(len(out_f)),
        "sharp_edges_locked": 0,
        "log": log.summary(),
    }
    if isinstance(report, dict):
        summary["sharp_edges_locked"] = int((report.get("sharp_lock") or {}).get("sharp_edges_locked") or 0)
        summary["reported_quads"] = int(report.get("quads") or 0)
        summary["uncovered_area"] = float(report.get("uncovered_area") or 0.0)
        summary["components_failed"] = int(report.get("components_failed") or 0)
        summary["seconds"] = report.get("seconds")
        failures = report.get("component_failures") or []
        if failures:
            summary["failure"] = str(failures[0])[:300]
    return out_v, out_f, summary


def _cleanup(vertices, faces, ref_v, ref_t, enabled: bool):
    if not enabled:
        return vertices, faces, {"applied": False}
    quads = [f for f in faces if len(f) == 4]
    if len(quads) != len(faces):
        return vertices, faces, {"applied": False, "reason": "non-quad faces"}
    from .quad_cleanup import cleanup_quad_mesh

    Q = np.asarray(quads, dtype=np.int64)
    out_v, out_q, stats = cleanup_quad_mesh(
        vertices, Q, ref_v, np.asarray(ref_t, dtype=np.int64), lock_boundary=True,
    )
    return out_v, [list(map(int, q)) for q in out_q], {
        "applied": True,
        "max_valence_after": int(stats.get("max_valence_after") or 0),
        "quads_before": int(stats.get("quads_before") or 0),
        "quads_after": int(stats.get("quads_after") or 0),
        "manifold_ok": bool(stats.get("manifold_ok")),
    }


def _planar(vertices, faces, mode: str, angle: float, min_quads: int):
    if mode == "off":
        return vertices, faces, {"mode": "off", "applied": False}
    quads = [f for f in faces if len(f) == 4]
    if len(quads) != len(faces):
        return vertices, faces, {"mode": mode, "applied": False, "reason": "non-quad faces"}
    from .planar_simplify import simplify_planar

    out_v, out_f, stats = simplify_planar(
        np.asarray(vertices, dtype=np.float64),
        np.asarray(quads, dtype=np.int64),
        mode=mode,
        planar_angle_deg=float(angle),
        min_patch_quads=int(min_quads),
    )
    return out_v, [list(map(int, f)) for f in out_f], {
        "mode": mode,
        "applied": True,
        "faces_before": int(stats.get("faces_before") or len(faces)),
        "faces_after": int(stats.get("faces_after") or len(out_f)),
        "ngons_after": int(stats.get("ngons_after") or 0),
        "max_valence_after": int(stats.get("max_valence_after") or 0),
    }


def _finish_half(out_v, out_f, ref_v, ref_t, diag, quad_cleanup, planar_mode, planar_angle, planar_min):
    out_v, out_f, cleanup_stats = _cleanup(out_v, out_f, ref_v, ref_t, quad_cleanup)
    out_v, out_f, planar_stats = _planar(out_v, out_f, planar_mode, planar_angle, planar_min)
    from .symmetry import mirror_and_weld_polygons, mirror_and_weld_quads

    if all(len(f) == 4 for f in out_f):
        V, Q, mirror = mirror_and_weld_quads(out_v, np.asarray(out_f, dtype=np.int64), diag)
        faces = [list(map(int, q)) for q in Q]
    else:
        V, faces, mirror = mirror_and_weld_polygons(out_v, out_f, diag)
    return V, faces, cleanup_stats, planar_stats, mirror


def remesh_triangles(
    vertices,
    triangles,
    *,
    target_quads: int,
    symmetry: str = "auto",
    sharp_edges=None,
    sharp_angle: float = 90.0,
    min_crease: float = 2.0,
    quad_cleanup: bool = True,
    planar_simplify: str = "off",
    planar_angle_deg: float = 1.5,
    planar_min_quads: int = 25,
    vertex_density=None,
    time_limit: float = 1200.0,
    workers: int = 2,
    collar_sizes=None,
    protrusion_collars=None,
    solver_symmetry=None,
    dino_tier: str = "off",
    weft_checkpoint: str | None = None,
    dino_cache_dir: str | None = None,
    weft_model=None,
    weft_field: str | None = None,
    guides=None,
) -> dict:
    """Remesh one triangle mesh. Returns vertices, faces, and a JSON-safe report."""
    if symmetry not in SYMMETRY_MODES:
        raise WeftError("INVALID_PARAM", f"symmetry must be one of {list(SYMMETRY_MODES)}.")
    if planar_simplify not in PLANAR_MODES:
        raise WeftError("INVALID_PARAM", f"planar_simplify must be one of {list(PLANAR_MODES)}.")
    if isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        raise WeftError("INVALID_PARAM", "workers must be an integer >= 1.")
    if isinstance(time_limit, bool) or not isinstance(time_limit, (int, float)) or float(time_limit) <= 0.0:
        raise WeftError("INVALID_PARAM", "time_limit must be a number > 0.")
    if collar_sizes is not None:
        if not isinstance(collar_sizes, (list, tuple)) or not collar_sizes:
            raise WeftError("INVALID_PARAM", "collar_sizes must be a non-empty list of integers >= 0.")
        if any(isinstance(item, bool) or not isinstance(item, int) or item < 0 for item in collar_sizes):
            raise WeftError("INVALID_PARAM", "collar_sizes must be a non-empty list of integers >= 0.")
    if protrusion_collars is not None and not isinstance(protrusion_collars, bool):
        raise WeftError("INVALID_PARAM", "protrusion_collars must be a boolean.")
    if solver_symmetry is not None and not isinstance(solver_symmetry, bool):
        raise WeftError("INVALID_PARAM", "solver_symmetry must be a boolean.")
    from .semantic import SemanticError, resolve as resolve_semantics, validate as validate_semantics

    try:
        validate_semantics(dino_tier, weft_checkpoint, dino_cache_dir)
    except SemanticError as exc:
        raise WeftError(exc.code, str(exc)) from exc
    model_file = None
    if weft_model is not None:
        from .onnx_predict import ModelError, verify_model

        try:
            if isinstance(weft_model, dict):
                model_file = str(verify_model(weft_model.get("path"), weft_model.get("sha256")))
            else:
                model_file = str(verify_model(weft_model))
        except ModelError as exc:
            raise WeftError("INVALID_PARAM", str(exc)) from exc
    field_blob = None
    if weft_field is not None:
        field_blob = load_direction_field(weft_field)
    ok, reason = weft_available(model_file=model_file, require_model=field_blob is None)
    if not ok:
        raise WeftUnavailable(reason)
    from .onnx_predict import predict_mesh
    from .symmetry import (
        auto_center_transform,
        check_exact_x_symmetry,
        clean_half_mesh,
        restore_pose,
        slice_half_mesh_x_ge_0,
        transfer_field_to_half,
    )

    V, T, tri_order = _canonical_triangles_with_order(vertices, triangles)
    if len(T) == 0:
        raise WeftFailed("Weft input has no triangles.")
    if field_blob is not None:
        if int(field_blob["faces"]) != int(len(T)):
            raise WeftError(
                "INVALID_PARAM",
                f"weft_field direction_u has {field_blob['faces']} faces but the prepared mesh has {len(T)} triangles.",
            )
        field_blob = _permute_field(field_blob, tri_order)
    pose = None
    pose_info = None
    if symmetry == "force":
        # Center first. The field has to be predicted on the mesh that is solved.
        R, t, pose_info = auto_center_transform(V, T)
        V = (R @ V.T).T + t
        pose = (R, t)
    if vertex_density is not None:
        weights = np.asarray(vertex_density, dtype=np.float64)
        lo = float(weights.min()) if len(weights) else 0.0
        hi = float(weights.max()) if len(weights) else 0.0
        # Area-density contrast lengthens the coarse quads. Ask for enough faces
        # that those quads stay inside the same chordal budget as a uniform remesh.
        if lo > 1e-8 and hi / lo > 1.05:
            target_quads = int(round(int(target_quads) * ((hi / lo) ** 0.5) * 1.5))
    if field_blob is not None:
        direction = np.asarray(field_blob["direction"], dtype=np.float32)
        density = np.asarray(field_blob["density_scale"], dtype=np.float32)
        confidence = np.asarray(field_blob["confidence"], dtype=np.float32)
        extra = dict(field_blob.get("extra") or {})
        sym_stats = {"enabled": False}
        sem = {"tier": "off", "used": False, "sem_feats": None, "has_sem": None, "prototype_prior": None}
    else:
        try:
            sem = resolve_semantics(V, T, dino_tier, weft_checkpoint, dino_cache_dir)
        except SemanticError as exc:
            raise WeftError(exc.code, str(exc)) from exc
        pred = predict_mesh(V, T, sem_feats=sem["sem_feats"], has_sem=sem["has_sem"], model_file=model_file)
        direction, density, confidence, extra, sym_stats = _couple(
            pred, V, T, symmetry != "off", sem["sem_feats"], sem["prototype_prior"],
        )
    density = _apply_vertex_density(density, T, vertex_density)
    guide_spec = guides if isinstance(guides, dict) else None
    lock_guides = bool(guide_spec and (guide_spec.get("sharp") or guide_spec.get("creases")))
    if guide_spec and guide_spec.get("angle") is not None:
        sharp_angle = float(guide_spec["angle"])
    angle = 180.0 if sharp_edges is False and not lock_guides else float(sharp_angle)
    info = {
        "symmetry": symmetry,
        "partial_symmetry": bool(sym_stats.get("enabled")),
        "sharp_angle": angle,
        "min_crease": float(min_crease),
        "quad_cleanup": bool(quad_cleanup),
        "planar_simplify": planar_simplify,
        "dino_tier": sem["tier"],
        "semantic_features_used": bool(sem["used"]),
        "weft_model": model_file,
        "weft_field": None if field_blob is None else field_blob.get("path"),
        "guides": bool(guide_spec),
        "time_limit": float(time_limit),
        "workers": int(workers),
        "collar_sizes": None if collar_sizes is None else [int(item) for item in collar_sizes],
        "protrusion_collars": protrusion_collars,
        "solver_symmetry": solver_symmetry,
    }
    if pose is not None:
        info["auto_center"] = pose_info
        use_half = True
    elif symmetry == "off":
        use_half = False
    else:
        exact, exact_stats = check_exact_x_symmetry(V, T)
        info["exact_check"] = exact_stats
        if symmetry == "exact" and not exact:
            raise WeftError(
                "INVALID_PARAM",
                "symmetry 'exact' requires a mesh already symmetric about X=0 "
                "(mirror Hausdorff under 0.5% of the diagonal and 98% overlap).",
            )
        use_half = bool(exact)
    # A dense open hemisphere currently comes back under-covered. auto and force
    # keep the closed Weft solve in that case. exact still attempts the half, and
    # falls back to the full solve when the mirrored half is not watertight.
    if use_half and symmetry in ("auto", "force") and len(T) > 3000:
        info["symmetry_fallback"] = "full"
        info["half_skipped"] = "dense"
        use_half = False

    with tempfile.TemporaryDirectory(prefix="blinder-weft-") as folder:
        work = Path(folder)
        sharp_path = None
        locked_pairs = None
        guide_segments = _guide_segments((guide_spec or {}).get("polylines"))
        if sharp_edges is True or lock_guides:
            locked_pairs = extract_sharp_pairs(V, T, angle)
        elif sharp_edges not in (None, False, True):
            locked_pairs = list(sharp_edges)
        if guide_spec and guide_spec.get("edges"):
            extra_edges = [list(map(int, pair)) for pair in guide_spec["edges"]]
            locked_pairs = list(locked_pairs or []) + extra_edges
        if locked_pairs or guide_segments:
            sharp_path = _sharp_file(work / "sharp.txt", V, locked_pairs, guide_segments)
            info["sharp_edges_written"] = int(len(locked_pairs or []) + len(guide_segments))
        else:
            info["sharp_edges_written"] = 0
        info["guide_segments"] = int(len(guide_segments))
        solved_half = False
        if use_half:
            try:
                diag = float(np.linalg.norm(V.max(0) - V.min(0)))
                Vh, Th = slice_half_mesh_x_ge_0(V, T)
                Vh, Th, clean_stats = clean_half_mesh(Vh, Th, diag)
                info["half_clean"] = clean_stats
                # Predicting on the open half keeps a field the parameterizer can cover.
                # Density still comes from the full mesh so region weights survive the cut.
                hd, hden, hconf = transfer_field_to_half(
                    V, T, direction, density, confidence, Vh, Th,
                )
                if field_blob is None:
                    try:
                        half_sem = resolve_semantics(Vh, Th, dino_tier, weft_checkpoint, dino_cache_dir)
                    except SemanticError as exc:
                        raise WeftError(exc.code, str(exc)) from exc
                    half_pred = predict_mesh(
                        Vh, Th, sem_feats=half_sem["sem_feats"], has_sem=half_sem["has_sem"], model_file=model_file,
                    )
                    hd = np.asarray(half_pred["direction"], dtype=np.float32)
                half_sharp = sharp_path
                if sharp_edges is True or lock_guides:
                    half_pairs = extract_sharp_pairs(Vh, Th, angle)
                    half_sharp = _sharp_file(work / "sharp_half.txt", Vh, half_pairs, guide_segments) if (half_pairs or guide_segments) else None
                out_v, out_f, summary = _solve(
                    Vh, Th, hd, hden, hconf, {}, max(12, int(target_quads) // 2),
                    half_sharp, angle, min_crease, work / "half", time_limit,
                    workers=workers,
                    collar_sizes=collar_sizes,
                    protrusion_collars=protrusion_collars,
                    solver_symmetry=solver_symmetry,
                )
                out_v, out_f, cleanup_stats, planar_stats, mirror = _finish_half(
                    out_v, out_f, Vh, Th, diag, quad_cleanup, planar_simplify,
                    planar_angle_deg, planar_min_quads,
                )
                uncovered = float(summary.get("uncovered_area") or 0.0)
                info["mirror"] = {k: mirror[k] for k in ("watertight", "open_edges", "full_faces", "seam_verts")}
                # A half mesh that leaves the surface open is not the remesh. The full
                # Weft solve is the result, and the attempt stays in the report.
                if uncovered > 0.01 or not mirror.get("watertight"):
                    info["symmetry_fallback"] = "full"
                    info["half_uncovered"] = uncovered
                    solved_half = False
                else:
                    info["path"] = "half"
                    solved_half = True
            except (Exception, SystemExit) as exc:
                if symmetry in ("exact", "force"):
                    if isinstance(exc, WeftError):
                        raise
                    raise WeftFailed(f"Weft half-mesh remesh failed ({exc}).") from exc
                info["symmetry_fallback"] = "full"
                info["half_error"] = repr(exc)
                solved_half = False
        if not solved_half:
            out_v, out_f, summary = _solve(
                V, T, direction, density, confidence, extra, int(target_quads),
                sharp_path, angle, min_crease, work / "full", time_limit,
                workers=workers,
                collar_sizes=collar_sizes,
                protrusion_collars=protrusion_collars,
                solver_symmetry=solver_symmetry,
            )
            out_v, out_f, cleanup_stats = _cleanup(out_v, out_f, V, T, quad_cleanup)
            out_v, out_f, planar_stats = _planar(
                out_v, out_f, planar_simplify, planar_angle_deg, planar_min_quads,
            )
            info["path"] = info.get("symmetry_fallback", "full")
    if pose is not None:
        out_v = restore_pose(out_v, pose[0], pose[1])
        info["pose_restored"] = True
    info["solve"] = summary
    info["cleanup"] = cleanup_stats
    info["planar"] = planar_stats
    info["faces"] = int(len(out_f))
    info["quads"] = int(sum(1 for f in out_f if len(f) == 4))
    info["verts"] = int(len(out_v))
    if quad_cleanup and cleanup_stats.get("applied") and cleanup_stats.get("max_valence_after", 0) > 6:
        info["valence_over_6"] = int(cleanup_stats["max_valence_after"])
    return {"vertices": np.asarray(out_v, dtype=np.float64), "faces": out_f, "info": info}
