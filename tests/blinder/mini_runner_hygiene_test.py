#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Mini runner hygiene composite action stays in sync with the canonical reset script.

Does not launch Blinder. Workflows invoke
``.github/actions/mini-runner-hygiene`` before checkout.
"""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CANONICAL = ROOT / "build_files" / "blinder" / "reset_partial_checkout.sh"
ACTION_DIR = ROOT / ".github" / "actions" / "mini-runner-hygiene"
ACTION_YML = ACTION_DIR / "action.yml"
ACTION_RESET = ACTION_DIR / "reset_partial_checkout.sh"
HYGIENE = ACTION_DIR / "hygiene.sh"
WORKFLOWS = (
    ROOT / ".github" / "workflows" / "blinder-agent.yml",
    ROOT / ".github" / "workflows" / "blinder-release.yml",
    ROOT / ".github" / "workflows" / "blinder-clean-host-macos.yml",
)
USES = "$/.github/actions/mini-runner-hygiene"


def _run_hygiene(workspace: Path, *, remove_macos_libs: str = "false", runner: str = "self-hosted") -> None:
    env = os.environ.copy()
    env["RUNNER_ENVIRONMENT"] = runner
    proc = subprocess.run(
        ["bash", str(HYGIENE), str(workspace), remove_macos_libs],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 0, proc.stderr + proc.stdout


def main() -> int:
    canonical = CANONICAL.read_text(encoding="utf-8")
    action_reset = ACTION_RESET.read_text(encoding="utf-8")
    assert action_reset == canonical
    for path in (CANONICAL, ACTION_RESET, HYGIENE):
        mode = path.stat().st_mode
        assert mode & stat.S_IXUSR, (path, mode)
        subprocess.run(["bash", "-n", str(path)], check=True)

    action = ACTION_YML.read_text(encoding="utf-8")
    assert "using: composite" in action
    assert "hygiene.sh" in action
    assert "remove-macos-libs" in action

    for workflow in WORKFLOWS:
        text = workflow.read_text(encoding="utf-8")
        assert USES in text, workflow
        assert "RESET_PARTIAL_CHECKOUT" not in text, workflow
        assert "Drop a leftover partial or sparse checkout" not in text, workflow

    agent = (ROOT / ".github" / "workflows" / "blinder-agent.yml").read_text(encoding="utf-8")
    release = (ROOT / ".github" / "workflows" / "blinder-release.yml").read_text(encoding="utf-8")
    clean = (ROOT / ".github" / "workflows" / "blinder-clean-host-macos.yml").read_text(encoding="utf-8")
    macos_agent = agent[agent.index("  macos-arm64-agent:") :]
    assert macos_agent.index(USES) < macos_agent.index("Checkout repository")
    assert "remove-macos-libs: \"true\"" in macos_agent
    macos_release = release[release.index("  build-macos-arm64:") :]
    assert macos_release.index(USES) < macos_release.index("Checkout repository")
    assert "remove-macos-libs: \"true\"" in macos_release
    hosted, _, runner = clean.partition("installed-on-runner:")
    assert USES not in hosted
    assert USES in runner
    assert runner.index(USES) < runner.index("Check out test drivers and fixtures only")
    assert "remove-macos-libs: \"true\"" not in runner

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        workspace = root / "workspace"
        workspace.mkdir()
        git = workspace / ".git"
        git.mkdir()
        (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (git / "config").write_text(
            "[core]\n\trepositoryformatversion = 0\n\tsparseCheckout = true\n",
            encoding="utf-8",
        )
        (workspace / "keep-me.txt").write_text("gone", encoding="utf-8")
        libs = workspace / "lib" / "macos_arm64"
        libs.mkdir(parents=True)
        (libs / " leftover").write_text("x", encoding="utf-8")
        _run_hygiene(workspace, remove_macos_libs="true")
        assert list(workspace.iterdir()) == []

        kept = root / "kept"
        kept.mkdir()
        subprocess.run(["git", "init", "-q", str(kept)], check=True)
        (kept / "stay.txt").write_text("stay", encoding="utf-8")
        leftover = kept / "lib" / "macos_arm64"
        leftover.mkdir(parents=True)
        (leftover / "lib.txt").write_text("lib", encoding="utf-8")
        subprocess.run(
            ["git", "-C", str(kept), "config", "--local", "http.extraheader", "AUTHORIZATION: leftover"],
            check=True,
        )
        _run_hygiene(kept, remove_macos_libs="true")
        assert (kept / "stay.txt").is_file()
        assert not leftover.exists()
        extra = subprocess.run(
            ["git", "-C", str(kept), "config", "--local", "--get-all", "http.extraheader"],
            check=False,
            capture_output=True,
            text=True,
        )
        assert extra.returncode != 0
        assert extra.stdout == ""

        hosted_ws = root / "hosted"
        hosted_ws.mkdir()
        git = hosted_ws / ".git"
        git.mkdir()
        (git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (git / "config").write_text(
            "[core]\n\trepositoryformatversion = 0\n\tsparseCheckout = true\n",
            encoding="utf-8",
        )
        (hosted_ws / "stay.txt").write_text("stay", encoding="utf-8")
        _run_hygiene(hosted_ws, runner="github-hosted")
        assert (hosted_ws / "stay.txt").is_file()

    print("mini_runner_hygiene_test: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
