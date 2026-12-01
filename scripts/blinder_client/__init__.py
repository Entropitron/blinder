# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Zero-dependency client for driving ``blinder -c serve`` from external Python."""

from .blinder_client import BlinderClient, BlinderClientError

__all__ = ["BlinderClient", "BlinderClientError"]
