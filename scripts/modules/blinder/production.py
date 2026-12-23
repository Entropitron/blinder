# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Shared operation contracts for the MCP and JSON-RPC production tools.

The live registry lives in ``blinder.ops_registry``. This module remains the
stable import surface for MCP, the worker, and tests.
"""

from __future__ import annotations

import sys

from .ops_registry import (
    DOMAIN_MODULES,
    METHODS,
    TOOL_ORDER,
    TOOLS,
    Operation,
    _ANCHOR,
    _ANCHORS,
    _ATTRIBUTE_PROPS,
    _BAKE,
    _BASIS_TARGET,
    _BOARD_VIEW,
    _BOOL,
    _BUDGETS,
    _CONTROL,
    _CORNERS,
    _DELIVERY,
    _DISTORTION,
    _FRAMES,
    _GLTF_SURFACE,
    _INDEX,
    _INT,
    _INTRINSICS,
    _MAP_OR_SCALAR,
    _METHODS,
    _NAMES,
    _NUMBER,
    _OBSTRUCTION_VIEW,
    _RENDER_MODE,
    _SAMPLE_FRAME,
    _SCAN_VIEW,
    _SCULPT_RENDERS,
    _SPECULAR_VIEW,
    _STRING,
    _UNIT,
    _USD_SHAPE,
    _VIEW,
    _actionmesh_import_paths,
    _error,
    _import_actionmesh_meshes,
    _import_direct3d_meshes,
    _import_gnm_predictions,
    _vector,
    handle,
    validate_arguments,
)
from .ops_registry.character_gnm import _AUTORIG_DESCRIPTION, _POSE_DESCRIPTION
from .ops_registry.mesh_pipeline import (
    _CONTACT_SHEET_DESCRIPTION,
    _MESH_COMPARE_DESCRIPTION,
    _MESH_REPAIR_DESCRIPTION,
    _MESH_STATS_DESCRIPTION,
)
from .ops_registry.providers_sweep import _SWEEP_DESCRIPTION
from .ops_registry.retopo_uv import (
    _REF_COMPARE_DESCRIPTION,
    _REF_MAPS_DESCRIPTION,
    _RETOPO_DESCRIPTION,
    _UV_PIPELINE_DESCRIPTION,
)
from .ops_registry.sculpt_retopo import (
    _SCULPT_BRUSH_DESCRIPTION,
    _SCULPT_JOB_DESCRIPTION,
    _SCULPT_LAYERS_DESCRIPTION,
    _SCULPT_MASK_DESCRIPTION,
    _SCULPT_MEASURE_DESCRIPTION,
    _SCULPT_RECIPE_DESCRIPTION,
    _SCULPT_RUN_DESCRIPTION,
    _SCULPT_TOPOLOGY_DESCRIPTION,
    _SCULPT_TRANSFER_DESCRIPTION,
)

# Importing the pose submodule binds ``autorig.pose`` to the module. The tool
# method is the callable of the same name, so put that back.
_autorig_pose = sys.modules.get("blinder.autorig.pose")
if _autorig_pose is not None:
    sys.modules["blinder.autorig"].pose = _autorig_pose.pose

__all__ = [
    "DOMAIN_MODULES",
    "METHODS",
    "TOOL_ORDER",
    "TOOLS",
    "Operation",
    "handle",
    "validate_arguments",
    "_METHODS",
    "_error",
]
