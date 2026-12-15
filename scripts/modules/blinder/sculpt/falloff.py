# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Radial falloff curves for sculpt region weights.

``t`` is 0 at the centre of a volume or anchor and 1 at its outer boundary.
``hardness`` is the fraction of that radius that stays at weight 1. The curve
runs from 1 to 0 across the remaining fraction. Vertices with ``t > 1`` are 0.
"""

from __future__ import annotations

import numpy as np

CURVES = ("smooth", "linear", "constant")


def weights_from_t(t, curve: str, hardness: float) -> np.ndarray:
    """Map a normalized radius ``t`` to weights in ``[0, 1]``."""
    values = np.asarray(t, dtype=np.float64)
    hardness = float(hardness)
    if hardness < 0.0 or hardness > 1.0:
        raise ValueError("hardness out of range")
    if curve not in CURVES:
        raise ValueError(curve)
    plateau = values <= hardness
    inside = values <= 1.0
    if hardness >= 1.0:
        shaped = np.ones_like(values)
    else:
        span = (values - hardness) / (1.0 - hardness)
        u = np.clip(span, 0.0, 1.0)
        if curve == "constant":
            shaped = np.ones_like(values)
        elif curve == "linear":
            shaped = 1.0 - u
        else:
            shaped = 1.0 - (u * u * (3.0 - 2.0 * u))
    weights = np.where(plateau, 1.0, shaped)
    weights = np.where(inside, weights, 0.0)
    return np.clip(weights, 0.0, 1.0)
