#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The installed package imports openvdb, writes a grid, and reads it back.

    python3 tests/blinder/openvdb_python_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from pathlib import Path


SCRIPT = """
import tempfile
from pathlib import Path

import openvdb

with tempfile.TemporaryDirectory(prefix="blinder_openvdb_") as tmp:
    path = Path(tmp) / "roundtrip.vdb"
    grid = openvdb.FloatGrid()
    grid.name = "density"
    grid.getAccessor().setValueOn((1, 2, 3), 0.75)
    openvdb.write(str(path), grid)
    loaded = openvdb.read(str(path), "density")
    value = float(loaded.getConstAccessor().getValue((1, 2, 3)))
    assert abs(value - 0.75) < 1e-6, value
    assert abs(float(loaded.getConstAccessor().getValue((0, 0, 0)))) < 1e-6
print("openvdb_python_test: wrote and read density 0.75")
"""


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("BLINDER_BIN", "")
    if not binary:
        print("openvdb_python_test needs a Blinder binary", file=sys.stderr)
        return 2
    proc = subprocess.run(
        [binary, "--background", "--factory-startup", "--python-expr", SCRIPT],
        check=False,
        capture_output=True,
        text=True,
    )
    sys.stdout.write(proc.stdout)
    sys.stderr.write(proc.stderr)
    if proc.returncode != 0 or "openvdb_python_test:" not in proc.stdout:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
