# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mantaflow liquid and gas domain, flow, effector, and bake tools."""

from __future__ import annotations

from .core import Operation, _INT, _NUMBER, _STRING, _vector

_BOUNDS = {
    **_vector(3),
    "description": "World-space corner as [x, y, z].",
}

TOOLS = {
    "blinder_fluid_domain": Operation(
        "fluid_sim.setup_domain",
        "Create a Mantaflow liquid or gas domain with a resolution and world bounds.",
        {
            "domain": {"type": "string", "enum": ["liquid", "gas"]},
            "resolution": {
                **_INT,
                "minimum": 6,
                "maximum": 256,
                "description": "Domain resolution_max. The longest bounds axis uses this cell count.",
            },
            "bounds_min": _BOUNDS,
            "bounds_max": _BOUNDS,
            "name": {**_STRING, "description": "Domain object name."},
        },
        ("domain", "resolution", "bounds_min", "bounds_max"),
    ),
    "blinder_fluid_flow": Operation(
        "fluid_sim.setup_flow",
        "Add a Mantaflow flow or emitter to a domain. Creates a cube when object_name is omitted.",
        {
            "domain": {**_STRING, "description": "Domain object name."},
            "name": {**_STRING, "description": "New flow object name."},
            "flow": {"type": "string", "enum": ["liquid", "smoke", "fire", "both"]},
            "behavior": {"type": "string", "enum": ["inflow", "outflow", "geometry"]},
            "location": _BOUNDS,
            "size": _BOUNDS,
            "object_name": {**_STRING, "description": "Existing mesh to use as the flow."},
        },
        ("domain", "flow", "behavior"),
    ),
    "blinder_fluid_effector": Operation(
        "fluid_sim.setup_effector",
        "Add a Mantaflow collision or guide effector. Creates a cube when object_name is omitted.",
        {
            "domain": {**_STRING, "description": "Domain object name."},
            "name": {**_STRING, "description": "New effector object name."},
            "effector": {"type": "string", "enum": ["collision", "guide"]},
            "location": _BOUNDS,
            "size": _BOUNDS,
            "object_name": {**_STRING, "description": "Existing mesh to use as the effector."},
        },
        ("domain", "effector"),
    ),
    "blinder_fluid_bake": Operation(
        "fluid_sim.bake",
        "Bake a fluid domain into a job cache directory and export liquid meshes or gas OpenVDB volumes.",
        {
            "domain": {**_STRING, "description": "Domain object name."},
            "output_dir": {**_STRING, "description": "Directory for the cache and exports."},
            "frame_start": {**_INT, "description": "First cache frame."},
            "frame_end": {**_INT, "description": "Last cache frame."},
            "resolution": {
                **_INT,
                "minimum": 6,
                "maximum": 256,
                "description": "Optional resolution_max override for this bake.",
            },
            "time_limit": {
                **_NUMBER,
                "exclusiveMinimum": 0,
                "description": "Stop the bake after this many seconds and report the frames completed.",
            },
            "export": {
                "type": "string",
                "enum": ["usd", "glb", "both"],
                "description": "Liquid writes USD and/or a GLB sequence. Gas accepts USD only.",
            },
        },
        ("domain", "output_dir", "frame_start", "frame_end"),
    ),
}
