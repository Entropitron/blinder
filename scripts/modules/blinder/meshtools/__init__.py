# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mesh kernels: components, holes, self-intersection, curvature, and compare."""

from .compare import compare
from .repair import DESCRIPTION as REPAIR_DESCRIPTION
from .repair import repair
from .stats import DESCRIPTION, curvature_report, run

__all__ = ["DESCRIPTION", "REPAIR_DESCRIPTION", "compare", "curvature_report", "repair", "run"]
