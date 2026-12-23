#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tier selection and JSON report checks for run_suite.py.

Usage:
    python3 tests/blinder/run_suite_tier_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
RUNNER = HERE / "run_suite.py"


def _run(args: list[str], *, timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(RUNNER), *args],
        cwd=str(REPO),
        capture_output=True,
        text=True,
        timeout=timeout,
        env=os.environ.copy(),
    )


def _listed_paths(tier: str) -> list[Path]:
    proc = _run(["--tier", tier, "--list"])
    assert proc.returncode == 0, proc.stderr or proc.stdout
    lines = [line.strip() for line in proc.stdout.splitlines() if line.strip()]
    assert lines, f"--tier {tier} --list printed no paths"
    resolved: list[Path] = []
    for line in lines:
        path = Path(line)
        if not path.is_file():
            path = REPO / line
        assert path.is_file(), f"--tier {tier} --list path does not exist: {line}"
        resolved.append(path.resolve())
    assert len(resolved) == len(set(resolved)), f"--tier {tier} --list has duplicate paths"
    return resolved


def _check_omitted_tier_still_requires_specs() -> None:
    proc = _run([])
    assert proc.returncode == 2, proc.stdout
    assert "--include-all" in (proc.stderr + proc.stdout)


def main() -> int:
    blinder = sys.argv[1] if len(sys.argv) > 1 else os.environ.get("BLINDER", "")
    if not blinder or not Path(blinder).is_file():
        print("usage: run_suite_tier_test.py /path/to/blinder", file=sys.stderr)
        return 2

    smoke = _listed_paths("smoke")
    fast = _listed_paths("fast")
    all_suites = _listed_paths("all")
    smoke_set, fast_set, all_set = set(smoke), set(fast), set(all_suites)
    assert smoke_set < fast_set, "smoke must be a strict subset of fast"
    assert fast_set < all_set, "fast must be a strict subset of all"
    assert 12 <= len(smoke) <= 15, f"smoke catalog should have 12-15 suites, got {len(smoke)}"

    listed_default = _run(["--list"])
    assert listed_default.returncode == 0, listed_default.stderr
    default_paths = []
    for line in listed_default.stdout.splitlines():
        if not line.strip():
            continue
        path = Path(line.strip())
        if not path.is_file():
            path = REPO / line.strip()
        default_paths.append(path.resolve())
    assert set(default_paths) == all_set

    _check_omitted_tier_still_requires_specs()

    with tempfile.TemporaryDirectory() as tmp:
        report_path = Path(tmp) / "smoke-report.json"
        proc = _run(
            [
                "--tier",
                "smoke",
                "--json-report",
                str(report_path),
                "--jobs",
                "4",
                "--blinder",
                blinder,
            ],
            timeout=600,
        )
        sys.stdout.write(proc.stdout)
        sys.stderr.write(proc.stderr)
        assert proc.returncode == 0, f"smoke tier failed with exit {proc.returncode}"
        assert report_path.is_file(), "smoke run did not write --json-report"
        report = json.loads(report_path.read_text(encoding="utf-8"))
        assert report["tier"] == "smoke"
        assert report["jobs"] == 4
        assert report["failed"] == 0
        assert report["passed"] == len(smoke)
        assert report["wall_seconds"] > 0
        suites = report["suites"]
        assert len(suites) == len(smoke)
        names = {item["name"] for item in suites}
        assert names == {path.name for path in smoke}
        for item in suites:
            assert item["passed"] is True
            assert item["returncode"] == 0
            assert item["elapsed_seconds"] >= 0
            path = Path(item["path"])
            if not path.is_file():
                path = REPO / item["path"]
            assert path.is_file(), item["path"]

    print("run_suite_tier_test: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
