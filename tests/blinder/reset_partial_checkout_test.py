#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""A partial, sparse, or leftover promisor checkout is removed before checkout.

Does not launch Blinder. The self-hosted macOS jobs inline
``build_files/blinder/reset_partial_checkout.sh`` because the step runs before
``actions/checkout`` has a tree to read.
"""

from __future__ import annotations

import os
import stat
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "build_files" / "blinder" / "reset_partial_checkout.sh"
RELEASE = ROOT / ".github" / "workflows" / "blinder-release.yml"
AGENT = ROOT / ".github" / "workflows" / "blinder-agent.yml"
CLEAN_HOST = ROOT / ".github" / "workflows" / "blinder-clean-host-macos.yml"
MARKER = "RESET_PARTIAL_CHECKOUT"


def _run(workspace: Path, *, home: str | None = None) -> str:
    env = os.environ.copy()
    if home is not None:
        env["HOME"] = home
    proc = subprocess.run(
        ["bash", str(SCRIPT), str(workspace)],
        check=False,
        capture_output=True,
        text=True,
        env=env,
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stderr == ""
    return proc.stdout


def _git(workspace: Path, *, head: str = "ref: refs/heads/main\n", config: str) -> None:
    git = workspace / ".git"
    git.mkdir(parents=True)
    (git / "HEAD").write_text(head, encoding="utf-8")
    (git / "config").write_text(config, encoding="utf-8")


def _extract(text: str) -> list[str]:
    lines = text.splitlines()
    found: list[str] = []
    index = 0
    while index < len(lines):
        if f"<<'{MARKER}'" not in lines[index]:
            index += 1
            continue
        index += 1
        body: list[str] = []
        while index < len(lines) and lines[index].strip() != MARKER:
            body.append(lines[index])
            index += 1
        assert index < len(lines), "unclosed reset script"
        indent = len(lines[index]) - len(lines[index].lstrip(" "))
        stripped: list[str] = []
        for line in body:
            if line.strip() == "":
                stripped.append("")
                continue
            assert line.startswith(" " * indent), line
            stripped.append(line[indent:])
        found.append("\n".join(stripped) + "\n")
        index += 1
    return found


def _assert_step_before_checkout(text: str, checkout_name: str) -> None:
    step = text.index("Drop a leftover partial or sparse checkout")
    checkout = text.index(checkout_name, step)
    window = text[step:checkout]
    assert "runner.environment == 'self-hosted'" in window
    assert f"<<'{MARKER}'" in window


def main() -> int:
    script = SCRIPT.read_text(encoding="utf-8")
    assert script.startswith("#!/usr/bin/env bash\n")
    mode = SCRIPT.stat().st_mode
    assert mode & stat.S_IXUSR, mode

    normal = "[core]\n\trepositoryformatversion = 0\n\tfilemode = true\n"
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)

        empty = root / "empty"
        empty.mkdir()
        (empty / "keep-me.txt").write_text("stay", encoding="utf-8")
        assert _run(empty) == "kept\n"
        assert (empty / "keep-me.txt").is_file()

        shallow = root / "shallow"
        shallow.mkdir()
        _git(shallow, config=normal)
        (shallow / ".git" / "shallow").write_text("abc\n", encoding="utf-8")
        (shallow / "keep-me.txt").write_text("stay", encoding="utf-8")
        assert _run(shallow) == "kept\n"
        assert (shallow / "keep-me.txt").is_file()
        assert (shallow / ".git" / "shallow").is_file()

        disabled = root / "disabled-sparse"
        disabled.mkdir()
        _git(
            disabled,
            config=normal + "\tsparseCheckout = false\n\tsparseCheckoutCone = false\n",
        )
        assert _run(disabled) == "kept\n"

        sparse_file = root / "sparse-file"
        sparse_file.mkdir()
        _git(sparse_file, config=normal)
        info = sparse_file / ".git" / "info"
        info.mkdir()
        (info / "sparse-checkout").write_text("tests/blinder\n", encoding="utf-8")
        (sparse_file / "keep-me.txt").write_text("gone", encoding="utf-8")
        assert _run(sparse_file) == "reset: sparse checkout\n"
        assert list(sparse_file.iterdir()) == []

        sparse_cfg = root / "sparse-cfg"
        sparse_cfg.mkdir()
        _git(sparse_cfg, config=normal + "\tsparseCheckout = true\n")
        assert _run(sparse_cfg) == "reset: sparse checkout\n"

        cone = root / "cone"
        cone.mkdir()
        _git(cone, config=normal + "\tsparseCheckoutCone = true\n")
        assert _run(cone) == "reset: sparse checkout\n"

        partial = root / "partial"
        partial.mkdir()
        _git(
            partial,
            config=(
                normal
                + "[extensions]\n\tpartialclone = origin\n"
                + "[remote \"origin\"]\n\tpromisor = true\n"
                + "\tpartialclonefilter = blob:none\n"
            ),
        )
        assert _run(partial) == "reset: partial clone\n"

        not_promisor = root / "not-promisor"
        not_promisor.mkdir()
        _git(not_promisor, config=normal + "[remote \"origin\"]\n\tpromisor = false\n")
        (not_promisor / "keep-me.txt").write_text("stay", encoding="utf-8")
        assert _run(not_promisor) == "kept\n"
        assert (not_promisor / "keep-me.txt").is_file()

        pack = root / "pack"
        pack.mkdir()
        _git(pack, config=normal + "[remote \"origin\"]\n\tpromisor = false\n")
        pack_dir = pack / ".git" / "objects" / "pack"
        pack_dir.mkdir(parents=True)
        (pack_dir / "pack-abc.promisor").write_text("", encoding="utf-8")
        assert _run(pack) == "reset: promisor pack\n"

        dangling = root / "dangling"
        dangling.mkdir()
        (dangling / ".git").write_text("gitdir: /tmp/does-not-exist-blinder-gitdir\n", encoding="utf-8")
        (dangling / "keep-me.txt").write_text("gone", encoding="utf-8")
        assert _run(dangling) == "reset: dangling gitdir\n"
        assert list(dangling.iterdir()) == []

        relative = root / "relative"
        relative.mkdir()
        real = relative / "repo.git"
        real.mkdir()
        (real / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (real / "config").write_text(normal + "\tsparseCheckout = true\n", encoding="utf-8")
        (relative / ".git").write_text("gitdir: repo.git\n", encoding="utf-8")
        assert _run(relative) == "reset: sparse checkout\n"

        linked = root / "linked"
        linked.mkdir()
        linked_git = linked / "repo.git"
        linked_git.mkdir()
        (linked_git / "HEAD").write_text("ref: refs/heads/main\n", encoding="utf-8")
        (linked_git / "config").write_text(normal, encoding="utf-8")
        (linked / ".git").write_text("gitdir: repo.git\n", encoding="utf-8")
        (linked / "keep-me.txt").write_text("stay", encoding="utf-8")
        assert _run(linked) == "kept\n"
        assert (linked / "keep-me.txt").is_file()

        corrupt = root / "corrupt"
        corrupt.mkdir()
        (corrupt / ".git").write_text("not a gitdir\n", encoding="utf-8")
        assert _run(corrupt) == "reset: corrupt gitfile\n"

        broken = root / "broken"
        broken.mkdir()
        (broken / ".git").mkdir()
        (broken / ".git" / "config").write_text(normal, encoding="utf-8")
        assert _run(broken) == "reset: corrupt git dir\n"

        link = root / "link"
        link.mkdir()
        target = root / "link-target"
        _git(target, config=normal)
        (link / ".git").symlink_to(target / ".git")
        assert _run(link) == "reset: symlink git dir\n"

        home = root / "home"
        home.mkdir()
        _git(home, config=normal + "\tsparseCheckout = true\n")
        (home / "keep-me.txt").write_text("stay", encoding="utf-8")
        assert _run(home, home=str(home)) == "kept\n"
        assert (home / "keep-me.txt").is_file()

    assert _run(Path("/")) == "kept\n"
    assert _run(Path("/tmp")) == "kept\n"

    release = RELEASE.read_text(encoding="utf-8")
    agent = AGENT.read_text(encoding="utf-8")
    clean = CLEAN_HOST.read_text(encoding="utf-8")
    assert _extract(release) == [script]
    assert _extract(agent) == [script]
    assert _extract(clean) == [script]
    _assert_step_before_checkout(release, "Checkout repository")
    drop = release.index("Drop a leftover partial or sparse checkout")
    macos_checkout = release.index("Checkout repository", drop)
    assert drop < release.index("Remove leftover library clones", drop) < macos_checkout
    macos_agent = agent[agent.index("  macos-arm64-agent:") :]
    _assert_step_before_checkout(macos_agent, "Checkout repository")
    agent_drop = macos_agent.index("Drop a leftover partial or sparse checkout")
    agent_checkout = macos_agent.index("Checkout repository", agent_drop)
    assert agent_drop < macos_agent.index("Remove leftover library clones", agent_drop) < agent_checkout
    hosted, _, runner = clean.partition("installed-on-runner:")
    assert "Drop a leftover partial or sparse checkout" not in hosted
    _assert_step_before_checkout(runner, "Check out test drivers and fixtures only")
    print("reset_partial_checkout_test: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
