# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tell agents that Blender's bpy module is not this runtime.

Installed on sys.meta_path when the blinder package loads, which is during
startup, before blinder_run_python, python.exec, --python, and --python-expr.
"""

from __future__ import annotations

import sys
from importlib.abc import MetaPathFinder

_MESSAGE = (
    "bpy does not exist in Blinder. Use the blinder module "
    "(blinder.data, blinder.ops, blinder.create_mesh). "
    "blinder is already in scope in blinder_run_python."
)


class _MissingBpyFinder(MetaPathFinder):
    def find_spec(self, fullname, path, target=None):
        if fullname == "bpy" or fullname.startswith("bpy."):
            raise ModuleNotFoundError(_MESSAGE, name="bpy")
        return None


def install() -> None:
    if any(isinstance(finder, _MissingBpyFinder) for finder in sys.meta_path):
        return
    sys.meta_path.insert(0, _MissingBpyFinder())
