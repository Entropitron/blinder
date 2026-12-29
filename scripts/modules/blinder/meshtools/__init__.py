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
from ..uv_metric import DESCRIPTION as UV_METRIC_DESCRIPTION
from ..uv_metric import uv_metric
from ..uv_tube import DESCRIPTION as UV_TUBE_DESCRIPTION
from ..uv_tube import uv_tube
from ..uv_region import DESCRIPTION as UV_REGION_DESCRIPTION
from ..uv_region import uv_region
from ..uv_qa import DESCRIPTION as UV_QA_DESCRIPTION
from ..uv_qa import uv_qa

__all__ = [
    "DESCRIPTION",
    "REF_MAPS_DESCRIPTION",
    "REPAIR_DESCRIPTION",
    "RETOPO_DESCRIPTION",
    "UV_METRIC_DESCRIPTION",
    "UV_PIPELINE_DESCRIPTION",
    "UV_QA_DESCRIPTION",
    "UV_REGION_DESCRIPTION",
    "UV_TUBE_DESCRIPTION",
    "compare",
    "curvature_report",
    "hero_transfer",
    "ref_maps",
    "repair",
    "retopo",
    "run",
    "uv_metric",
    "uv_pipeline",
    "uv_qa",
    "uv_region",
    "uv_tube",
]
