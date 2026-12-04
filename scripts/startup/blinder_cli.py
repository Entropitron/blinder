# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Startup registration for Blinder CLI subcommands (`serve`, `mcp`, `build`, `validate`, `render`, `inspect`, `report`)."""

from __future__ import annotations

import blinder

_cli_handles: list[object] = []


def _serve_cli(argv: list[str]) -> int:
    from blinder.server import serve_main
    return serve_main(argv)


def _mcp_cli(argv: list[str]) -> int:
    from blinder.mcp import mcp_main
    return mcp_main(argv)


def _build_cli(argv: list[str]) -> int:
    from blinder.cli import build_main
    return build_main(argv)


def _validate_cli(argv: list[str]) -> int:
    from blinder.cli import validate_main
    return validate_main(argv)


def _render_cli(argv: list[str]) -> int:
    from blinder.cli import render_main
    return render_main(argv)


def _inspect_cli(argv: list[str]) -> int:
    from blinder.cli import inspect_main
    return inspect_main(argv)


def _report_cli(argv: list[str]) -> int:
    from blinder.cli import report_main
    return report_main(argv)


def register() -> None:
    bo = blinder.app.build_options
    if not (getattr(bo, "blinder_agent", False) or getattr(bo, "headless", False)):
        return
    _cli_handles.append(blinder.utils.register_cli_command("serve", _serve_cli))
    _cli_handles.append(blinder.utils.register_cli_command("mcp", _mcp_cli))
    _cli_handles.append(blinder.utils.register_cli_command("build", _build_cli))
    _cli_handles.append(blinder.utils.register_cli_command("validate", _validate_cli))
    _cli_handles.append(blinder.utils.register_cli_command("render", _render_cli))
    _cli_handles.append(blinder.utils.register_cli_command("inspect", _inspect_cli))
    _cli_handles.append(blinder.utils.register_cli_command("report", _report_cli))


def unregister() -> None:
    while _cli_handles:
        handle = _cli_handles.pop()
        blinder.utils.unregister_cli_command(handle)
