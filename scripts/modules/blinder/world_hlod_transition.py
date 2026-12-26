# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check planned HLOD tier switches. This is not runtime streaming.

``world_path.analyze`` already reports ``to_far`` and ``to_near`` for each
load step. The player does not automatically swap HLODs. Tests call this
helper to assert those planned transitions.
"""

from __future__ import annotations

from typing import Any


def check_transition(previous_far, current_far) -> dict[str, Any]:
    previous = set(previous_far or ())
    current = set(current_far or ())
    return {
        "to_far": sorted(current - previous),
        "to_near": sorted(previous - current),
        "far": sorted(current),
        "automatic_runtime_streaming": False,
    }


def check_path_steps(steps: list[dict[str, Any]]) -> dict[str, Any]:
    """Validate that each path step's to_far/to_near match the far-set delta."""
    previous = set()
    checked = []
    for index, step in enumerate(steps):
        far = set(step.get("far") or ())
        planned = check_transition(previous, far)
        if "to_far" in step and sorted(step["to_far"]) != planned["to_far"]:
            raise ValueError(f"Step {index} to_far does not match the far-set delta")
        if "to_near" in step and sorted(step["to_near"]) != planned["to_near"]:
            raise ValueError(f"Step {index} to_near does not match the far-set delta")
        checked.append(planned)
        previous = far
    return {"steps": checked, "automatic_runtime_streaming": False}
