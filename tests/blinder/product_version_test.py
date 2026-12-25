#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The product version has one source: BLK_blender_version.h.

Does not launch Blinder. ``smoke_test.py`` checks that ``--version`` and
``blinder_info`` print the same string once a binary is available.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "build_files" / "blinder" / "product_version.py"
HEADER = ROOT / "source" / "blender" / "blenkernel" / "BLK_blender_version.h"


def _load():
    spec = importlib.util.spec_from_file_location("product_version", SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    module = _load()
    version = module.read_version()
    assert version == "2.1.0", version
    text = HEADER.read_text(encoding="utf-8")
    for name, number in (
        ("BLINDER_VERSION_MAJOR", "2"),
        ("BLINDER_VERSION_MINOR", "1"),
        ("BLINDER_VERSION_PATCH", "0"),
    ):
        assert f"#define {name} {number}\n" in text

    release = (ROOT / ".github" / "workflows" / "blinder-release.yml").read_text(encoding="utf-8")
    agent = (ROOT / ".github" / "workflows" / "blinder-agent.yml").read_text(encoding="utf-8")
    assert release.count("product_version.py --expect") == 4
    assert "1.3.0-dev-" not in release
    assert 'default: "1.3.0"' not in release
    assert "--version \"$ver\"" in agent or "--version \"$ver\" \\" in agent
    assert "blinder-1.3.0-" not in agent

    matched = subprocess.run(
        [sys.executable, str(SCRIPT), "--expect", version],
        check=False,
        capture_output=True,
        text=True,
    )
    assert matched.returncode == 0, matched.stderr
    assert matched.stdout.strip() == version
    mismatched = subprocess.run(
        [sys.executable, str(SCRIPT), "--expect", "1.3.0"],
        check=False,
        capture_output=True,
        text=True,
    )
    assert mismatched.returncode == 1
    assert "1.3.0" in mismatched.stderr and version in mismatched.stderr

    with tempfile.TemporaryDirectory() as tmp:
        header = Path(tmp) / "BLK_blender_version.h"
        header.write_text(
            "#define BLINDER_VERSION_MAJOR 9\n"
            "#define BLINDER_VERSION_MINOR 8\n"
            "#define BLINDER_VERSION_PATCH 7\n",
            encoding="utf-8",
        )
        assert module.read_version(header) == "9.8.7"
    print(f"product_version_test: {version}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
