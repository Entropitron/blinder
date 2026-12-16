# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mesh kernels: components, holes, self-intersection, curvature, and compare."""

from .compare import compare
from .stats import DESCRIPTION, curvature_report, run

__all__ = ["DESCRIPTION", "compare", "curvature_report", "run"]
