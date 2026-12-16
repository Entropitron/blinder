# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Render-mode registry.

This module does not import ``blinder`` or any other Blender module. The CLI
parser is built at import time, and importing ``render`` pulls Blender in, so
the table lives here and ``render`` re-exports it.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class RenderMode:
    """One diagnostic render mode.

    ``denoise`` false forces denoising off. ``neutralize_cm`` forces colour
    management to Standard/None. ``report`` includes the mode in the QA
    report's diagnostic set. ``description`` is one clause for tool text.
    """

    name: str
    denoise: bool
    neutralize_cm: bool
    report: bool
    description: str


# The first six names and their order are the historical public enum.
# New modes are appended.
RENDER_MODE_TABLE: tuple[RenderMode, ...] = (
    RenderMode("beauty", True, False, False, "normal shaded render"),
    RenderMode("clay", True, False, True, "matte + AO"),
    RenderMode("face_orientation", False, True, True, "blue=outward, red=flipped"),
    RenderMode("uv_checker", False, True, True, "UV checker"),
    RenderMode("wireframe", True, False, False, "mesh edges over clay"),
    RenderMode("object_id", False, True, True, "flat segmentation mask + colour legend"),
    RenderMode(
        "matcap",
        False,
        True,
        False,
        "matcap shading from the camera-space normal: mid-grey, brighter toward a fixed upper light, darker at the rim",
    ),
    RenderMode("normal", False, True, False, "camera-space normal as RGB"),
    RenderMode("attribute", False, True, False, "a named colour or float attribute, unlit"),
)

RENDER_MODES: tuple[str, ...] = tuple(mode.name for mode in RENDER_MODE_TABLE)

_BY_NAME = {mode.name: mode for mode in RENDER_MODE_TABLE}


def mode_names() -> tuple[str, ...]:
    """Public mode names, in registry order."""
    return RENDER_MODES


def mode_spec(name: str) -> RenderMode:
    """Return the registry row for a mode name. The name is already normalized."""
    try:
        return _BY_NAME[name]
    except KeyError as exc:
        raise KeyError(name) from exc


def no_denoise_modes() -> frozenset[str]:
    """Modes whose pixels must not be denoised."""
    return frozenset(mode.name for mode in RENDER_MODE_TABLE if not mode.denoise)


def report_modes() -> tuple[str, ...]:
    """QA-report diagnostic modes, in registry order."""
    return tuple(mode.name for mode in RENDER_MODE_TABLE if mode.report)


def mode_catalog_sentence() -> str:
    """One sentence that names every mode and its description."""
    parts = [f"'{mode.name}' ({mode.description})" for mode in RENDER_MODE_TABLE]
    return "Diagnostic render modes: " + "; ".join(parts) + "."
