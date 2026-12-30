# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Metaball creation tool."""

from __future__ import annotations

from .core import Operation, _NUMBER, _STRING, _vector

_KERNEL = {"type": "string", "enum": ["DEFAULT", "BLINN", "WYVILL", "LINKS", "HART"]}

TOOLS = {
    "blinder_metaball": Operation(
        "metaball.build",
        "Create a metaball from ball, capsule, plane, ellipsoid, or cube elements.",
        {
            "name": {**_STRING, "description": "Metaball object name."},
            "elements": {
                "type": "array",
                "minItems": 1,
                "description": "Elements with type, co, radius, stiffness, kernel, negative, and optional keys.",
                "items": {"type": "object"},
            },
            "threshold": {**_NUMBER, "description": "Surface threshold. Default 0.6."},
            "resolution": {**_NUMBER, "description": "Polygonization size. Default 0.4."},
            "kernel": {**_KERNEL, "description": "Object default kernel. DEFAULT keeps the historical cubic falloff."},
            "location": {**_vector(3), "description": "Object location."},
        },
        ("name",),
    ),
}
