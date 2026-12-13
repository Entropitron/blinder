# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Least-squares integration on a square grid with free boundary heights."""

import numpy as np


def integrate_slopes(dx, dy, span_m):
    """Recover mean-zero height in metres. PNG rows run against positive Y."""
    n = len(dx)
    half_pitch = .5 * span_m / n
    right = half_pitch * (dx[:, 1:] + dx[:, :-1])
    down = -half_pitch * (dy[1:] + dy[:-1])
    # D.T @ desired edge differences, with no edges across the boundary.
    rhs = np.zeros((n, n))
    rhs[:, 1:] += right
    rhs[:, :-1] -= right
    rhs[1:] += down
    rhs[:-1] -= down

    # The cosine modes of D.T @ D are Fourier modes of an even extension.
    # Transform one axis at a time to avoid a doubled grid in both axes.
    k = np.arange(n) * (np.pi / (2 * n))
    phase = np.exp(-1j * k)

    def forward(a):
        mirrored = np.concatenate((a, a[:, ::-1]), axis=1)
        return (np.fft.rfft(mirrored)[:, :n] * phase).real.T

    def inverse(a):
        spectrum = np.zeros((n, n + 1), dtype=complex)
        spectrum[:, :n] = a.T * phase.conj()
        return np.fft.irfft(spectrum)[:, :n]

    eigen = 4 * np.sin(k) ** 2
    denominator = eigen[:, None] + eigen
    denominator[0, 0] = 1
    modes = forward(forward(rhs)) / denominator
    modes[0, 0] = 0
    return inverse(inverse(modes))
