# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""In-process GNM head. Weights stay on disk and are never downloaded."""

from .builder import create_head, update_head

__all__ = ["create_head", "update_head"]
