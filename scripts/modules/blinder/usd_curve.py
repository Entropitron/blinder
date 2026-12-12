# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Evaluate a strand of a composed USD BasisCurves prim without importing a scene."""

import numpy as np

from . import stage_edits, usd_author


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
    elif mode == "varying":
        # The schema shares the seam on all periodic strands. OpenUSD 26
        # also counts an extra endpoint for periodic linear strands.
        wrap = curves.GetWrapAttr().Get(time)
        size = usd_author.basis_curve_varying_count(segments, wrap=wrap)
        seam = wrap == "periodic" and curves.GetTypeAttr().Get(time) == "linear"
        if data.shape != (size,) and not (seam and data.shape == (size + len(counts),)):
            raise ValueError("Invalid varying widths for curve topology")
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
    counts = list(curves.GetCurveVertexCountsAttr().Get(time) or ())
    if not 0 <= curve_index < len(counts):
        raise ValueError("curve_index outside curveVertexCounts")
    segments = usd_author.basis_curve_segments(counts, curve_type=kind, basis=basis, wrap=wrap)
    points = curves.GetPointsAttr().Get(time)
    if points is None or sum(counts) != len(points):
        raise ValueError("curveVertexCounts do not match points")
    stride = 3 if basis == "bezier" else 1
    window = 4 if basis else 2
    count = segments[curve_index]
    u = np.asarray(parameters, dtype=float)
    if not 1 <= len(u) <= 1024 or not np.all((u >= 0) & (u <= 1)):
        raise ValueError("Expected 1–1024 parameters in [0,1]")
    segment = np.minimum(np.floor(u * count).astype(int), count - 1)
    t = u * count - segment
    weights, deriv = _weights(t, basis)
    controls = stride * segment[:, None] + np.arange(window)
    if wrap == "pinned":
        # Fold the phantom controls 2*end - neighbor into their real
        # neighbors. This also works when both ends share one segment.
        controls = np.clip(controls - 1, 0, counts[curve_index] - 1)
        first, last = segment == 0, segment == count - 1
        for coeff in (weights, deriv):
            coeff[first, 1] += coeff[first, 0]
            coeff[first, 2] -= coeff[first, 0]
            coeff[last, 2] += coeff[last, 3]
            coeff[last, 1] -= coeff[last, 3]
    else:
        controls %= counts[curve_index]
    controls += sum(counts[:curve_index])
    vertices = np.asarray(points)[controls].astype(float)
    matrix = np.asarray(curves.ComputeLocalToWorldTransform(time))
    if not np.isfinite(vertices).all() or not np.isfinite(matrix).all():
        raise ValueError("Nonfinite curve points or transform")
    # Gf uses row vectors. Apply translation to points, never to derivatives.
    positions = np.einsum("ij,ijk->ik", weights, vertices) @ matrix[:3, :3] + matrix[3, :3]
    # Derivatives sum to zero. Remove the common offset first so repeated
    # controls far from the origin cannot turn roundoff into a unit vector.
    vectors = np.einsum("ij,ijk->ik", deriv, vertices - vertices[:, :1]) @ matrix[:3, :3]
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
