# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Evaluate a strand of a composed USD BasisCurves prim without importing a scene."""

import numpy as np

from . import stage_edits


# Rows multiply the coefficients of [1, t, t², t³], columns select controls.
_BASIS = {
    "bezier": np.array([[1, 0, 0, 0], [-3, 3, 0, 0], [3, -6, 3, 0], [-1, 3, -3, 1]]),
    "bspline": np.array([[1, 4, 1, 0], [-3, 0, 3, 0], [3, -6, 3, 0], [-1, 3, -3, 1]]) / 6,
    "catmullRom": np.array([[0, 2, 0, 0], [-1, 0, 1, 0], [2, -5, 4, -1], [-1, 3, -3, 1]]) / 2,
}


def _weights(t, basis):
    one = np.ones_like(t)
    if basis is None:
        return np.column_stack((1 - t, t)), np.column_stack((-one, one))
    powers = np.column_stack((one, t, t*t, t*t*t))
    derivative = np.column_stack((np.zeros_like(t), one, 2*t, 3*t*t))
    return powers @ _BASIS[basis], derivative @ _BASIS[basis]


def _widths(curves, time, counts, segments, strand, controls, weights, segment, t):
    from pxr import UsdGeom

    # The primvar, including an indexed one, takes precedence over widths.
    widths = UsdGeom.PrimvarsAPI(curves).FindPrimvarWithInheritance("widths")
    if widths and widths.HasValue():
        values = widths.ComputeFlattened(time)
        mode = widths.GetInterpolation()
    else:
        values = curves.GetWidthsAttr().Get(time)
        mode = curves.GetWidthsInterpolation()
    if values is None:
        return None
    data = np.asarray(values, dtype=float)
    if not np.isfinite(data).all() or (data < 0).any():
        raise ValueError("Expected finite non-negative local widths")
    if mode == "constant" and data.shape == (1,):
        return [float(data[0])] * len(t)
    if mode == "uniform" and data.shape == (len(counts),):
        return [float(data[strand])] * len(t)
    if mode == "vertex" and data.shape == (sum(counts),):
        result = np.sum(data[controls] * weights, axis=1)
    elif mode == "varying" and data.shape == (curves.ComputeVaryingDataSize(time),):
        # OpenUSD uses one extra endpoint per strand for open curves and
        # for linear periodic curves. Closed cubic curves share the seam.
        extra = int(len(data) != sum(segments))
        first = sum(segments[:strand]) + strand * extra
        following = (segment + 1) % (segments[strand] + extra)
        result = (1 - t) * data[first + segment] + t * data[first + following]
    else:
        raise ValueError(f"Invalid {mode} widths for curve topology")
    if (result < 0).any():
        raise ValueError("Width interpolation produced a negative diameter")
    return result.tolist()


def sample(filepath, prim_path, parameters, *, curve_index=0, time_code=None):
    """Use equal parameter intervals per segment. Preserve input order and duplicates."""
    from pxr import Usd, UsdGeom

    stage_edits._split_prim_path(prim_path)
    stage = stage_edits._open_stage(stage_edits._existing_stage_path(filepath))
    curves = UsdGeom.BasisCurves.Get(stage, prim_path)
    if not curves:
        raise ValueError(f"Expected a BasisCurves prim at {prim_path}")
    time = Usd.TimeCode.Default() if time_code is None else Usd.TimeCode(time_code)
    kind = curves.GetTypeAttr().Get(time)
    wrap = curves.GetWrapAttr().Get(time)
    basis = curves.GetBasisAttr().Get(time) if kind == "cubic" else None
    if kind not in ("linear", "cubic") or wrap not in ("periodic", "nonperiodic"):
        raise ValueError(f"Unsupported curve type or wrap: {kind}, {wrap}")
    if kind == "cubic" and basis not in _BASIS:
        raise ValueError(f"Unsupported cubic basis: {basis}")
    counts = list(curves.GetCurveVertexCountsAttr().Get(time) or ())
    if not 0 <= curve_index < len(counts):
        raise ValueError("curve_index outside curveVertexCounts")
    points = curves.GetPointsAttr().Get(time)
    if points is None or sum(counts) != len(points):
        raise ValueError("curveVertexCounts do not match points")
    stride = 3 if basis == "bezier" else 1
    window = 4 if basis else 2
    overlap = 0 if wrap == "periodic" else window - stride
    if any(n < (stride if wrap == "periodic" else window) or (n - overlap) % stride for n in counts):
        raise ValueError("Invalid vertex count for curve basis and wrap")
    segments = list(curves.ComputeSegmentCounts(time))
    count = segments[curve_index]
    u = np.asarray(parameters, dtype=float)
    if not 1 <= len(u) <= 1024 or not np.all((u >= 0) & (u <= 1)):
        raise ValueError("Expected 1–1024 parameters in [0,1]")
    segment = np.minimum(np.floor(u * count).astype(int), count - 1)
    t = u * count - segment
    weights, deriv = _weights(t, basis)
    controls = (stride * segment[:, None] + np.arange(window)) % counts[curve_index]
    controls += sum(counts[:curve_index])
    vertices = np.asarray(points)[controls]
    matrix = np.asarray(curves.ComputeLocalToWorldTransform(time))
    if not np.isfinite(vertices).all() or not np.isfinite(matrix).all():
        raise ValueError("Nonfinite curve points or transform")
    # Gf uses row vectors. Apply translation to points, never to derivatives.
    positions = np.einsum("ij,ijk->ik", weights, vertices) @ matrix[:3, :3] + matrix[3, :3]
    vectors = np.einsum("ij,ijk->ik", deriv, vertices) @ matrix[:3, :3]
    lengths = np.linalg.norm(vectors, axis=1, keepdims=True)
    tangents = np.divide(vectors, lengths, out=np.zeros_like(vectors), where=lengths > 0)
    return {
        "curve_index": curve_index, "curve_count": len(counts), "segment_count": count,
        "curve_type": kind, "basis": basis, "wrap": wrap,
        "meters_per_unit": UsdGeom.GetStageMetersPerUnit(stage), "up_axis": UsdGeom.GetStageUpAxis(stage),
        "points": positions.tolist(), "tangents": tangents.tolist(),
        "widths": _widths(curves, time, counts, segments, curve_index, controls, weights, segment, t),
        "space": "World points and unit tangents in stage axes. Diameters in local stage units, before transforms.",
    }
