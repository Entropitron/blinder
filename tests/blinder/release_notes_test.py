#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""RELEASE_NOTES.md section extraction for the relocatable release workflow.

Does not launch Blinder. Extra positional arguments from ``run_suite.py``
are ignored.
"""

from __future__ import annotations

import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "build_files" / "blinder" / "release_notes.py"

SAMPLE = """\
# Blinder

## v1.6.2

QuadriFlow density retry keeps the target edge length.

### Checksums

Verify SHA256SUMS.txt.

## v1.6.1

Retopo keeps a density field's edge lengths.

## 2.0.0-rc1

Release candidate notes.
"""


def _load():
    spec = importlib.util.spec_from_file_location("release_notes", SCRIPT)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {SCRIPT}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    module = _load()
    section = module.extract_section(SAMPLE, "1.6.2")
    assert section is not None
    assert section.startswith("## v1.6.2\n")
    assert "QuadriFlow density retry" in section
    assert "Retopo keeps a density field" not in section
    assert module.extract_section(SAMPLE, "v1.6.1").startswith("## v1.6.1\n")
    assert module.extract_section(SAMPLE, "2.0.0-rc1").startswith("## 2.0.0-rc1\n")
    assert module.extract_section(SAMPLE, "2.0.0") is None
    assert module.extract_section(SAMPLE, "1.6") is None

    with tempfile.TemporaryDirectory() as tmp:
        notes = Path(tmp) / "RELEASE_NOTES.md"
        notes.write_text(SAMPLE, encoding="utf-8")
        output = Path(tmp) / "section.md"
        found = subprocess.run(
            [sys.executable, str(SCRIPT), "--version", "v1.6.2", "--file", str(notes), "--output", str(output)],
            check=False,
            capture_output=True,
            text=True,
        )
        assert found.returncode == 0, found.stderr
        assert output.read_text(encoding="utf-8") == section

        missing_section = subprocess.run(
            [sys.executable, str(SCRIPT), "--version", "9.9.9", "--file", str(notes)],
            check=False,
            capture_output=True,
            text=True,
        )
        assert missing_section.returncode == module.MISSING, missing_section.returncode

        missing_file = subprocess.run(
            [sys.executable, str(SCRIPT), "--version", "1.6.2", "--file", str(Path(tmp) / "absent.md")],
            check=False,
            capture_output=True,
            text=True,
        )
        assert missing_file.returncode == module.MISSING, missing_file.returncode

    print("release_notes_test: section extraction passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
