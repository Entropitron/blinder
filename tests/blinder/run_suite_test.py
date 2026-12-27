#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Selection checks for run_suite.py. Does not launch Blinder."""

import io
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path

import run_suite


def main() -> int:
    root = Path(run_suite.__file__).resolve().parent
    delivery = root / "delivery_test.py"
    specs = run_suite.plan_suites(
        [f"{delivery}:--consumers", f"{delivery}:--again"], ["--from-global"], include_all=True,
    )
    assert [item.script.resolve() for item in specs[:2]] == [delivery.resolve()] * 2
    assert [item.extra_args for item in specs[:2]] == [
        ["--consumers", "--from-global"], ["--again", "--from-global"],
    ]
    found = [item.script.resolve() for item in specs[2:]]
    assert found == sorted(found) and delivery.resolve() not in found
    by_name = {item.name: item for item in specs}
    assert by_name["benchmark_suite.py"].extra_args == ["--from-global"]
    assert by_name["run_suite_test.py"].pure_python and by_name["run_suite_test.py"].extra_args == []
    alone = run_suite.plan_suites([], [], include_all=True)
    expected = sorted([*root.glob("*_test.py"), *root.glob("benchmark_suite.py")])
    assert [item.script.resolve() for item in alone] == [path.resolve() for path in expected]
    assert len(run_suite.plan_suites([str(delivery)], [], include_all=False)) == 1
    try:
        run_suite.plan_suites([], [], include_all=False)
        raise AssertionError("positional specs are required")
    except ValueError as exc:
        assert "--include-all" in str(exc)
    with tempfile.TemporaryDirectory() as tmp:
        other = Path(tmp)
        explicit, sibling = other / "explicit_test.py", other / "sibling_test.py"
        explicit.write_text(""); sibling.write_text("")
        planned = run_suite.plan_suites([f"{explicit}:--consumers"], [], include_all=True)
        resolved = [item.script.resolve() for item in planned]
        assert resolved[0] == explicit.resolve() and planned[0].extra_args == ["--consumers"]
        assert sibling.resolve() not in resolved and resolved.count(explicit.resolve()) == 1
    stderr = io.StringIO()
    with redirect_stderr(stderr), redirect_stdout(io.StringIO()):
        assert run_suite.main([]) == 2
        assert run_suite.main(["--include-all", str(root / "missing_test.py")]) == 2
    text = stderr.getvalue()
    assert "--include-all" in text and "not found" in text

    with tempfile.TemporaryDirectory() as tmp:
        crash = Path(tmp) / "blender.crash.txt"
        crash.write_text("# backtrace\noptimize_crash_marker\n", encoding="utf-8")
        suite = Path(tmp) / "crash_probe_test.py"
        suite.write_text(
            "import sys\n"
            f"print('Writing: {crash}')\n"
            "raise SystemExit(1)\n",
            encoding="utf-8",
        )
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = run_suite.main(["--jobs", "1", "--blinder", sys.executable, str(suite)])
        assert code == 1
        dumped = out.getvalue() + err.getvalue()
        assert "--- crash log ---" in dumped
        assert "optimize_crash_marker" in dumped
        assert str(crash) in dumped

        signal_suite = Path(tmp) / "signal_probe_test.py"
        signal_suite.write_text(
            "import os, signal\n"
            "os.kill(os.getpid(), signal.SIGSEGV)\n",
            encoding="utf-8",
        )
        out = io.StringIO()
        err = io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = run_suite.main(["--jobs", "1", "--blinder", sys.executable, str(signal_suite)])
        assert code == 1
        dumped = out.getvalue() + err.getvalue()
        assert "exit -11" in dumped or "signal exit -11" in dumped

    print("run_suite_test: ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
