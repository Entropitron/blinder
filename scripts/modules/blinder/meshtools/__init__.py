# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mesh-stats kernels: components, holes, self-intersection, and curvature."""

from .stats import DESCRIPTION, curvature_report, run

__all__ = ["DESCRIPTION", "curvature_report", "run"]
