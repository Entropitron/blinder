# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Probe the bundled nanocct solid-modeling kernel."""

from __future__ import annotations

from typing import Any


def kernel_info() -> dict[str, Any]:
    """Return whether the packaged interpreter can import nanocct.

    ``available`` is false when the wheel was not installed. Callers that
    only need a status line, including ``blinder_info``, keep working.
    """
    try:
        import nanocct
        from nanocct.Standard import OCCT_Version_String_Complete
    except Exception as exc:
        return {
            "available": False,
            "backend": "nanocct",
            "nanocct_version": None,
            "occt_version": None,
            "error": str(exc),
        }
    return {
        "available": True,
        "backend": "nanocct",
        "nanocct_version": str(nanocct.__version__),
        "occt_version": str(OCCT_Version_String_Complete()),
    }
