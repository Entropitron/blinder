#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""R3-1 regression: leftover upstream gtest sources, glog, and gflags are gone.

Asserts no ``*_test.cc`` / ``*_tests.cc`` remains under ``source/`` and that
``extern/glog`` and ``extern/gflags`` are absent. Then runs the headless smoke
test against the installed binary.
"""

from __future__ import annotations

import os
import subprocess
import sys

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
SOURCE_ROOT = os.path.join(REPO_ROOT, "source")


def leftover_gtest_sources() -> list[str]:
    leftovers: list[str] = []
    for dirpath, _dirnames, filenames in os.walk(SOURCE_ROOT):
        for name in filenames:
            if name.endswith("_test.cc") or name.endswith("_tests.cc"):
                leftovers.append(os.path.relpath(os.path.join(dirpath, name), REPO_ROOT))
    leftovers.sort()
    return leftovers


def main() -> int:
    if len(sys.argv) < 2:
        print("usage: test_cleanup_r3_gtest_glog.py <blinder_bin>", file=sys.stderr)
        return 2
    blinder_bin = os.path.abspath(sys.argv[1])
    if not os.path.isfile(blinder_bin):
        print(f"Error: blinder executable not found: {blinder_bin}", file=sys.stderr)
        return 2

    leftovers = leftover_gtest_sources()
    if leftovers:
        print("Leftover gtest sources under source/:", file=sys.stderr)
        for path in leftovers:
            print(f"  {path}", file=sys.stderr)
        return 1
    print("[PASS] no *_test.cc / *_tests.cc under source/")

    for rel in ("extern/glog", "extern/gflags"):
        path = os.path.join(REPO_ROOT, rel)
        if os.path.exists(path):
            print(f"Error: {rel} still exists", file=sys.stderr)
            return 1
    print("[PASS] extern/glog and extern/gflags removed")

    lemon_test = os.path.join(REPO_ROOT, "extern", "quadriflow", "3rd", "lemon-1.3.1", "test")
    if not os.path.isdir(lemon_test):
        print("Error: vendored QuadriFlow lemon tests were removed", file=sys.stderr)
        return 1
    print("[PASS] extern/quadriflow lemon tests kept")

    smoke = os.path.join(os.path.dirname(__file__), "smoke_test.py")
    proc = subprocess.run([sys.executable, smoke, blinder_bin], check=False)
    if proc.returncode != 0:
        print("Error: smoke_test.py failed", file=sys.stderr)
        return proc.returncode or 1

    print("ALL R3-1 GTEST GLOG REGRESSION TESTS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
