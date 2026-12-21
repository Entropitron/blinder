# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mesh kernels: components, holes, self-intersection, curvature, compare, retopo, UV, and reference maps."""

from .compare import compare
from .refmaps import DESCRIPTION as REF_MAPS_DESCRIPTION
from .refmaps import ref_maps
from .repair import DESCRIPTION as REPAIR_DESCRIPTION
from .repair import repair
from .retopo import DESCRIPTION as RETOPO_DESCRIPTION
from .retopo import retopo
from .stats import DESCRIPTION, curvature_report, run
from .hero_transfer import hero_transfer
from .uvpipe import DESCRIPTION as UV_PIPELINE_DESCRIPTION
from .uvpipe import uv_pipeline

__all__ = [
    "DESCRIPTION",
    "REF_MAPS_DESCRIPTION",
    "REPAIR_DESCRIPTION",
    "RETOPO_DESCRIPTION",
    "UV_PIPELINE_DESCRIPTION",
    "compare",
    "curvature_report",
    "hero_transfer",
    "ref_maps",
    "repair",
    "retopo",
    "run",
    "uv_pipeline",
]
