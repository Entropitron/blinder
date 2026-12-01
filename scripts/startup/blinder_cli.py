# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Startup registration for Blinder CLI subcommands (`blinder -c serve ...`, `blinder -c mcp ...`)."""

from __future__ import annotations

import bpy

_cli_handles: list[object] = []


def _serve_cli(argv: list[str]) -> int:
    from blinder.server import serve_main
    return serve_main(argv)


def _mcp_cli(argv: list[str]) -> int:
    from blinder.mcp import mcp_main
    return mcp_main(argv)


def register() -> None:
    bo = bpy.app.build_options
    if not (getattr(bo, "blinder_agent", False) or getattr(bo, "headless", False)):
        return
    _cli_handles.append(bpy.utils.register_cli_command("serve", _serve_cli))
    _cli_handles.append(bpy.utils.register_cli_command("mcp", _mcp_cli))


def unregister() -> None:
    while _cli_handles:
        handle = _cli_handles.pop()
        bpy.utils.unregister_cli_command(handle)
