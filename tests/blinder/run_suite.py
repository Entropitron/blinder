#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Run Blinder test suites in parallel and report per-suite timing.

Each suite is an isolated ``python3`` subprocess. A spec is either a script
path or ``path:extra args`` (shell-split). ``package_release_test.py``, ``quadriflow_error_test.py``, and
``run_suite_test.py`` are pure Python and are not given the Blinder binary.
Every other suite is invoked as:

    python3 <script> <extra args...> <blinder>

``--include-all`` keeps explicit specs as given, then appends unlisted
``*_test.py`` and ``benchmark_suite.py`` scripts beside this file. Positional
specs are required unless that flag is set.

Examples:
    python3 tests/blinder/run_suite.py --blinder "$PWD/install_agent/blinder" \\
        tests/blinder/package_release_test.py \\
        tests/blinder/smoke_test.py \\
        tests/blinder/usd_stack_test.py:--require-full

    python3 tests/blinder/run_suite.py --blinder ./install_agent/blinder \\
        --jobs 4 --args=--require-full tests/blinder/usd_stack_test.py

    python3 tests/blinder/run_suite.py --include-all --blinder ./install_agent/blinder \\
        tests/blinder/delivery_test.py:--consumers
"""

from __future__ import annotations

import argparse
import json
import os
import shlex
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from pathlib import Path

_PURE_PYTHON_SCRIPTS = frozenset(
    {
        "package_release_test.py",
        "product_version_test.py",
        "quadriflow_error_test.py",
        "reset_partial_checkout_test.py",
        "run_suite_test.py",
        "umbrella_speed_test.py",
    }
)


@dataclass
class SuiteSpec:
    script: Path
    extra_args: list[str]
    pure_python: bool

    @property
    def name(self) -> str:
        return self.script.name


@dataclass
class SuiteResult:
    spec: SuiteSpec
    command: list[str]
    returncode: int
    elapsed: float
    stdout: str
    stderr: str

    @property
    def passed(self) -> bool:
        return self.returncode == 0


def default_jobs() -> int:
    cpus = os.cpu_count() or 1
    return max(1, min(4, cpus))


def parse_spec(token: str, global_args: list[str]) -> SuiteSpec:
    script_token, _, arg_token = token.partition(":")
    if not script_token:
        raise ValueError(f"empty test spec: {token!r}")
    spec_args = shlex.split(arg_token) if arg_token else []
    script = Path(script_token)
    pure = script.name in _PURE_PYTHON_SCRIPTS
    extra = list(spec_args)
    if not pure:
        extra.extend(global_args)
    return SuiteSpec(script=script, extra_args=extra, pure_python=pure)


def plan_suites(tokens: list[str], global_args: list[str], *, include_all: bool) -> list[SuiteSpec]:
    if not tokens and not include_all:
        raise ValueError("at least one test spec is required (or pass --include-all)")
    specs = [parse_spec(token, global_args) for token in tokens]
    if not include_all:
        return specs
    listed = {spec.script.resolve() for spec in specs}
    root = Path(__file__).resolve().parent
    found = sorted([*root.glob("*_test.py"), *root.glob("benchmark_suite.py")])
    for path in found:
        resolved = path.resolve()
        if resolved in listed:
            continue
        listed.add(resolved)
        specs.append(parse_spec(str(path), global_args))
    return specs


def build_command(spec: SuiteSpec, blinder: str | None) -> list[str]:
    command = [sys.executable, str(spec.script), *spec.extra_args]
    if not spec.pure_python:
        if not blinder:
            raise ValueError(f"{spec.name} needs --blinder")
        command.append(blinder)
    return command


def run_one(spec: SuiteSpec, blinder: str | None) -> SuiteResult:
    command = build_command(spec, blinder)
    started = time.perf_counter()
    proc = subprocess.run(command, capture_output=True, text=True)
    elapsed = time.perf_counter() - started
    return SuiteResult(
        spec=spec,
        command=command,
        returncode=proc.returncode,
        elapsed=elapsed,
        stdout=proc.stdout,
        stderr=proc.stderr,
    )


def _print_line(lock: threading.Lock, result: SuiteResult) -> None:
    status = "PASS" if result.passed else "FAIL"
    line = f"[{status}] {result.spec.name} ({result.elapsed:.1f}s)"
    with lock:
        print(line, flush=True)


def _dump_failure(result: SuiteResult) -> None:
    print(f"\n===== FAIL {result.spec.name} (exit {result.returncode}) =====", flush=True)
    print("command:", " ".join(result.command), flush=True)
    if result.stdout:
        print("--- stdout ---", flush=True)
        print(result.stdout, end="" if result.stdout.endswith("\n") else "\n", flush=True)
    if result.stderr:
        print("--- stderr ---", flush=True)
        print(result.stderr, end="" if result.stderr.endswith("\n") else "\n", flush=True)


def _print_summary(results: list[SuiteResult], wall: float) -> None:
    ordered = sorted(results, key=lambda item: item.elapsed, reverse=True)
    passed = sum(1 for item in ordered if item.passed)
    failed = len(ordered) - passed
    print("\nTiming summary (slowest first)", flush=True)
    print(f"{'elapsed':>10}  {'status':<6}  suite", flush=True)
    for item in ordered:
        status = "PASS" if item.passed else "FAIL"
        print(f"{item.elapsed:9.1f}s  {status:<6}  {item.spec.name}", flush=True)
    print(
        f"\n{passed} passed, {failed} failed, wall {wall:.1f}s",
        flush=True,
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run Blinder test suites in parallel.")
    parser.add_argument("--blinder", help="Path to the installed blinder executable.")
    parser.add_argument("--evidence-out", type=Path, help="Write fixture-scoped interchange evidence as JSON.")
    parser.add_argument(
        "--jobs",
        "-j",
        type=int,
        default=default_jobs(),
        help=f"Parallel suites (default min(4, cpu_count) = {default_jobs()}).",
    )
    parser.add_argument(
        "--args",
        action="append",
        default=[],
        metavar="ARG",
        help="Extra argument inserted before the blinder binary for every suite that launches it. Repeatable. Use --args=--flag.",
    )
    parser.add_argument(
        "--include-all",
        action="store_true",
        help="Also run unlisted *_test.py and benchmark_suite.py scripts beside this file.",
    )
    parser.add_argument(
        "specs",
        nargs="*",
        help="Test script path, or path:extra args. Required unless --include-all is set.",
    )
    args = parser.parse_args(argv)

    if args.jobs < 1:
        print("--jobs must be >= 1", file=sys.stderr)
        return 2

    try:
        specs = plan_suites(args.specs, args.args, include_all=args.include_all)
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    missing = [spec.script for spec in specs if not spec.script.is_file()]
    if missing:
        for path in missing:
            print(f"Error: test script not found: {path}", file=sys.stderr)
        return 2

    needs_blinder = any(not spec.pure_python for spec in specs)
    blinder: str | None = None
    if needs_blinder or args.evidence_out:
        if not args.blinder:
            print("Error: --blinder is required for suites that launch Blinder.", file=sys.stderr)
            return 2
        blinder = os.path.abspath(args.blinder)
        if not os.path.isfile(blinder):
            print(f"Error: blinder executable not found: {blinder}", file=sys.stderr)
            return 2

    lock = threading.Lock()
    results: list[SuiteResult] = []
    wall_started = time.perf_counter()
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        futures = [pool.submit(run_one, spec, blinder) for spec in specs]
        for future in as_completed(futures):
            result = future.result()
            results.append(result)
            _print_line(lock, result)
    wall = time.perf_counter() - wall_started

    for result in sorted(results, key=lambda item: item.spec.name):
        if not result.passed:
            _dump_failure(result)
    _print_summary(results, wall)
    if args.evidence_out:
        from interchange_evidence import build
        report = build(results, blinder)
        args.evidence_out.write_text(json.dumps(report, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return 0 if all(item.passed for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
