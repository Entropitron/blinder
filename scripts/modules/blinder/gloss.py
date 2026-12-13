# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Recover isotropic dielectric roughness from separated specular exposures."""

import numpy as np

from .worker import check_request_timeout


class _Response:
    """GGX with separable Smith masking, Schlick Fresnel and a fixed +Z view."""

    def __init__(self, normals, lights):
        half = lights.copy()
        half[:, 2] += 1
        half /= np.linalg.norm(half, axis=1, keepdims=True)
        self.nh2 = np.clip(normals @ half.T, 0, 1) ** 2
        self.nl = np.maximum(normals @ lights.T, 0)
        self.nv = normals[:, 2:]
        self.fresnel = .04 + .96 * (1 - half[:, 2]) ** 5

    def __call__(self, roughness):
        # Intensities are relative to a white Lambertian at normal incidence.
        # The pi in D and the incidence cosine in the BRDF thus cancel.
        a2 = roughness ** 4
        distribution = a2 / (1 + (a2 - 1) * self.nh2) ** 2

        def denominator(cosine):
            return cosine + np.sqrt(a2 + (1 - a2) * cosine ** 2)

        return distribution * self.fresnel * self.nl / (denominator(self.nl) * denominator(self.nv))


def predict(normal, direction, roughness, valid):
    result = np.zeros((*valid.shape, 1))
    result[valid] = _Response(normal[valid], direction)(roughness[valid, None])
    return result


def _refine(response, measured, weight, best):
    def loss(r):
        return np.sum(((response(r) - measured) * weight) ** 2, axis=1)

    lo = np.maximum(.12, best - .04)[:, None]
    hi = np.minimum(1., best + .04)[:, None]
    for _ in range(10):
        left = lo + (hi - lo) / 3
        right = hi - (hi - lo) / 3
        lower = (loss(left) <= loss(right))[:, None]
        lo, hi = np.where(lower, lo, left), np.where(lower, right, hi)
    fitted = (lo + hi) / 2
    return fitted[:, 0], loss(fitted)


def _fit(normal, lights, pixels):
    response = _Response(normal, lights)
    measured = pixels.mean(axis=2, dtype=np.float64)
    usable = (measured > 0) & (response.nl > 0)
    # Relative error with a dark floor: a single bright glint shouldn't
    # dominate the fit, nor should a near-black quantization step.
    weight = usable / (measured + .005)

    # Rotating a light around a flat patch at constant elevation samples
    # only one point on the lobe. Both glossy and matte fits can be exact.
    spread = (np.max(response.nh2, where=usable, initial=0, axis=1)
              - np.min(response.nh2, where=usable, initial=1, axis=1))
    count = usable.sum(axis=1)
    # Require a span equivalent to a frontal light and one at least
    # 23 degrees off axis on a flat patch, even after masking clipping.
    supported = (count >= 4) & (spread >= .04)
    if not supported.any():
        return np.zeros(len(normal)), supported

    # Off-axis response is not monotonic. A narrow glossy minimum between
    # grid points can be better than a broad matte minimum on the grid.
    grid = np.linspace(.12, 1., 23)
    costs = np.stack([np.sum(((response(r) - measured) * weight) ** 2, axis=1) for r in grid], axis=1)
    best = costs.argmin(axis=1)
    fitted, error = _refine(response, measured, weight, grid[best])
    alternate = np.min(np.where(np.abs(grid - fitted[:, None]) >= .08, costs, np.inf), axis=1)
    minima = np.ones_like(costs, dtype=bool)
    minima[:, 1:] &= costs[:, 1:] < costs[:, :-1]
    minima[:, :-1] &= costs[:, :-1] <= costs[:, 1:]
    minima[np.arange(len(best)), best] = False
    rows = np.flatnonzero(minima.any(axis=1) & supported)
    if len(rows):
        other = np.where(minima[rows], costs[rows], np.inf).argmin(axis=1)
        candidate, loss = _refine(_Response(normal[rows], lights), measured[rows], weight[rows], grid[other])
        separate = np.abs(candidate - fitted[rows]) >= .08
        rival = np.maximum(error[rows], loss)
        alternate[rows] = np.where(separate, rival, alternate[rows])
        better = loss < error[rows]
        fitted[rows[better]] = candidate[better]
        error[rows[better]] = loss[better]
    # Reject colored reflection, poor agreement, or a second explanation
    # within 3% weighted RMS. The caller supplies the unmeasured fallback.
    neutral = np.all(np.ptp(pixels, axis=2) * weight <= .1, axis=1)
    valid = neutral & supported & (error <= .12 ** 2 * count) & (alternate > error + .03 ** 2 * count)
    return fitted, valid


def estimate(images, lights, normal, valid, fallback):
    """Fit in blocks so candidate costs do not scale with the image area."""
    result = np.full(valid.shape, fallback, dtype=float)
    supported = np.zeros_like(valid)
    pixels = images.reshape(-1, len(lights), 3)
    normals = normal.reshape(-1, 3)
    for start in range(0, len(pixels), 8192):
        check_request_timeout()
        rows = np.flatnonzero(valid.ravel()[start:start + 8192]) + start
        if len(rows):
            fitted, ok = _fit(normals[rows], lights, pixels[rows])
            result.ravel()[rows[ok]] = fitted[ok]
            supported.ravel()[rows[ok]] = True
    if not supported.any():
        raise ValueError("No supported roughness texels; check highlight coverage, exposure and light calibration")
    return result, supported
