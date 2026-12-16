# SPDX-License-Identifier: GPL-2.0-or-later
"""Classify a QuadriFlow failure without treating a cancelled remesh as a missing build.

QuadriFlow returns ``{'CANCELLED'}`` when the input is not a manifold with
consistent face normals (including edges shorter than its 1e-4 check). The
operator is absent only on a lite build. A message can mention both, so a
cancelled remesh is classified before the missing-build case.
"""


def classify_quadriflow_failure(text: str) -> str:
    """Return DEPENDENCY_MISSING, QUADRIFLOW_REJECTED, or QUADRIFLOW_FAILED."""
    lowered = text.lower()
    if "cancelled" in lowered or "consistent direction" in lowered:
        return "QUADRIFLOW_REJECTED"
    if "with_quadriflow=off" in lowered or "not available in this blinder build" in lowered:
        return "DEPENDENCY_MISSING"
    return "QUADRIFLOW_FAILED"
