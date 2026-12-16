# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Capsule torso with sinusoidal rib grooves in the 1-4 cm band.

The cylinder carries a radial sine wave of wavelength 3.8 cm. The hemispherical
caps stay smooth so the rib grooves do not fold the poles. Edge length is about
2 cm, so ``band_energy`` resolves 1 cm as zero umbrella steps and 4 cm as a
short low-pass: the 1-4 cm band is the high-pass under 4 cm, which is where
these ribs land. A vertex group named ``torso`` is applied by the test, not
here, and it covers every vertex.

``DETAIL_CUTOFF_M`` then ``INFLATE_VOLUME_PCT`` is the recipe in the
``blinder_sculpt`` description. Tuning lives in the fixture (amplitude,
wavelength, cutoff) so those existing ops can hit the lean-mesh proof under
200k triangles.
"""

from __future__ import annotations

import math

RADIUS_M = 0.6
HEIGHT_M = 0.75
EDGE_M = 0.018
WAVELENGTH_M = 0.038
AMPLITUDE_M = 0.017
DETAIL_CUTOFF_M = 0.045
INFLATE_VOLUME_PCT = 15
RIB_BAND_M = (0.01, 0.04)
LONG_BAND_M = (0.10, 1.0)
OBJECT_NAME = "Torso"
PART_NAME = "torso"


def build_ribbed_torso():
    """Return ``vertices`` (N, 3), ``faces`` (M, 3), ``uvs`` (N, 2), and ``triangles``.

    Faces are already triangles, wound outward. UVs are a continuous side
    projection, one value per vertex, so an export does not split on a seam.
    Numpy is imported here so the test process can read the constants without it.
    """
    import numpy as np

    radius = RADIUS_M
    height = HEIGHT_M
    edge = EDGE_M
    segments = max(12, int(round(2.0 * math.pi * radius / edge)))
    cylinder_rings = max(3, int(round(height / edge)))
    cap_rings = max(3, int(round((math.pi * radius / 2.0) / edge)))
    angles = np.linspace(0.0, 2.0 * math.pi, segments, endpoint=False)
    cos_a = np.cos(angles)
    sin_a = np.sin(angles)
    z_south = -height / 2.0
    z_north = height / 2.0
    south_arc = math.pi * radius / 2.0

    rings: list[tuple[np.ndarray, np.ndarray, np.ndarray, float]] = []
    rings.append((np.array([0.0]), np.array([0.0]), np.array([z_south - radius]), 0.0))
    for index in range(1, cap_rings):
        angle = (index / cap_rings) * (math.pi / 2.0)
        radial = radius * math.sin(angle)
        z = z_south - radius * math.cos(angle)
        rings.append((radial * cos_a, radial * sin_a, np.full(segments, z), radius * angle))
    for index in range(cylinder_rings + 1):
        z = z_south + height * (index / cylinder_rings)
        rings.append((radius * cos_a, radius * sin_a, np.full(segments, z), south_arc + (z - z_south)))
    for index in range(1, cap_rings):
        angle = (index / cap_rings) * (math.pi / 2.0)
        radial = radius * math.cos(angle)
        z = z_north + radius * math.sin(angle)
        arc = south_arc + height + radius * angle
        rings.append((radial * cos_a, radial * sin_a, np.full(segments, z), arc))
    pole_s = south_arc + height + south_arc
    rings.append((np.array([0.0]), np.array([0.0]), np.array([z_north + radius]), pole_s))

    body_lo = south_arc
    body_hi = south_arc + height
    vertices: list[list[float]] = []
    counts: list[int] = []
    for xs, ys, zs, arc in rings:
        if len(xs) == 1:
            vertices.append([0.0, 0.0, float(zs[0])])
            counts.append(1)
            continue
        fade = 1.0 if body_lo < arc < body_hi else 0.0
        offset = fade * AMPLITUDE_M * math.sin(2.0 * math.pi * arc / WAVELENGTH_M)
        base = np.sqrt(xs * xs + ys * ys)
        scale = (base + offset) / np.maximum(base, 1e-12)
        for index in range(segments):
            vertices.append([float(xs[index] * scale[index]), float(ys[index] * scale[index]), float(zs[index])])
        counts.append(segments)

    verts = np.asarray(vertices, dtype=np.float64)
    offsets = np.cumsum([0, *counts])
    faces: list[tuple[int, int, int]] = []
    for index in range(len(counts) - 1):
        start = int(offsets[index])
        nxt = int(offsets[index + 1])
        count = counts[index]
        count_next = counts[index + 1]
        if count == 1:
            for step in range(count_next):
                faces.append((start, nxt + (step + 1) % count_next, nxt + step))
        elif count_next == 1:
            for step in range(count):
                faces.append((start + step, start + (step + 1) % count, nxt))
        else:
            for step in range(count):
                step_next = (step + 1) % count
                faces.append((start + step, start + step_next, nxt + step_next))
                faces.append((start + step, nxt + step_next, nxt + step))
    triangles = np.asarray(faces, dtype=np.int32)

    span_x = float(verts[:, 0].max() - verts[:, 0].min())
    span_z = float(verts[:, 2].max() - verts[:, 2].min())
    u = (verts[:, 0] - float(verts[:, 0].min())) / span_x
    v = (verts[:, 2] - float(verts[:, 2].min())) / span_z
    uvs = np.stack((u, v), axis=1)
    return {
        "vertices": verts,
        "faces": triangles,
        "uvs": uvs,
        "triangles": int(triangles.shape[0]),
        "vertices_count": int(verts.shape[0]),
    }
