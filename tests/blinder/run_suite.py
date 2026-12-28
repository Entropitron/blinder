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

``--tier {all,fast,smoke}`` selects a catalog of suites beside this file.
The default is ``all``. Omitting ``--tier`` keeps the original contract:
positional specs or ``--include-all`` are required, and every listed suite
runs. Passing ``--tier`` without specs runs that catalog. ``--list`` prints
the selected paths and exits 0 without launching Blinder. ``--json-report``
writes per-suite timings and pass/fail results.

Examples:
    python3 tests/blinder/run_suite.py --blinder "$PWD/install_agent/blinder" \\
        tests/blinder/package_release_test.py \\
        tests/blinder/smoke_test.py \\
        tests/blinder/usd_stack_test.py:--require-full

    python3 tests/blinder/run_suite.py --blinder ./install_agent/blinder \\
        --jobs 4 --args=--require-full tests/blinder/usd_stack_test.py

    python3 tests/blinder/run_suite.py --include-all --blinder ./install_agent/blinder \\
        tests/blinder/delivery_test.py:--consumers

    python3 tests/blinder/run_suite.py --tier smoke --list

    python3 tests/blinder/run_suite.py --tier smoke --jobs 4 \\
        --blinder ./install_agent/blinder --json-report /tmp/smoke.json
"""

from __future__ import annotations

import argparse
import json
import os
import re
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
        "cmake_presets_test.py",
        "ci_fast_tier_test.py",
        "package_release_test.py",
        "product_version_test.py",
        "quadriflow_error_test.py",
        "reset_partial_checkout_test.py",
        "mini_runner_hygiene_test.py",
        "run_suite_test.py",
    }
)

# Curated smoke catalog: one suite per critical subsystem. Every name must
# exist beside this file. Keep this list short enough for a PR smoke pass.
SMOKE_SUITES = (
    "smoke_test.py",
    "mcp_test.py",
    "mcp_profiles_test.py",
    "scene_ir_test.py",
    "report_test.py",
    "render_modes_test.py",
    "gltf_core_test.py",
    "solid_kernel_test.py",
    "material_library_test.py",
    "weft_native_test.py",
    "providers_test.py",
    "ffmpeg_encode_test.py",
    "realitykit_usdz_profile_test.py",
    "usd_stack_test.py",
)

# Heaviest multi-minute suites. Fast still covers every subsystem through the
# remaining catalog, including every name in SMOKE_SUITES.
FAST_EXCLUDE = frozenset(
    {
        "benchmark_suite.py",
        "gnm_predict_live_test.py",
        "hero_asset_stress_test.py",
        "intake_asset_test.py",
        "retopo_bake_test.py",
        "retopo_test.py",
        "solid_assembly_test.py",
        "solid_step_io_test.py",
        "solid_watch_movement_test.py",
    }
)

TIERS = ("all", "fast", "smoke")

# Blinder writes the native backtrace here on SIGSEGV. The historical name is
# blender.crash.txt; accept blinder.crash.txt as well. Parallel suites share
# /tmp, so a crash log is attributed to a suite only when that suite printed
# the path or the file was written after the suite started.
_CRASH_LOG_NAMES = ("blender.crash.txt", "blinder.crash.txt")
_CRASH_WRITE_RE = re.compile(r"^Writing:\s+(\S+\.crash\.txt)\s*$", re.MULTILINE)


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
    crash_log: str = ""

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


def suite_root() -> Path:
    return Path(__file__).resolve().parent


def catalog_paths() -> list[Path]:
    root = suite_root()
    return sorted([*root.glob("*_test.py"), *root.glob("benchmark_suite.py")])


def catalog_by_name() -> dict[str, Path]:
    return {path.name: path for path in catalog_paths()}


def suite_display_path(script: Path) -> str:
    resolved = script.resolve()
    repo = suite_root().parents[1]
    try:
        return resolved.relative_to(repo).as_posix()
    except ValueError:
        return str(resolved)


def require_named_suites(names: tuple[str, ...] | frozenset[str], *, label: str) -> dict[str, Path]:
    found = catalog_by_name()
    missing = [name for name in names if name not in found]
    if missing:
        raise ValueError(f"{label} lists missing suites: {', '.join(missing)}")
    return found


def paths_for_tier(tier: str) -> list[Path]:
    if tier not in TIERS:
        raise ValueError(f"unknown tier {tier!r}; expected one of {', '.join(TIERS)}")
    found = catalog_by_name()
    if tier == "all":
        return catalog_paths()
    if tier == "smoke":
        require_named_suites(SMOKE_SUITES, label="SMOKE_SUITES")
        return [found[name] for name in SMOKE_SUITES]
    require_named_suites(FAST_EXCLUDE, label="FAST_EXCLUDE")
    smoke_excluded = [name for name in SMOKE_SUITES if name in FAST_EXCLUDE]
    if smoke_excluded:
        raise ValueError(f"SMOKE_SUITES overlap FAST_EXCLUDE: {', '.join(smoke_excluded)}")
    return [path for path in catalog_paths() if path.name not in FAST_EXCLUDE]


def filter_specs_for_tier(specs: list[SuiteSpec], tier: str) -> list[SuiteSpec]:
    if tier == "all":
        return specs
    allowed = {path.name for path in paths_for_tier(tier)}
    return [spec for spec in specs if spec.script.name in allowed]


def plan_suites(tokens: list[str], global_args: list[str], *, include_all: bool) -> list[SuiteSpec]:
    if not tokens and not include_all:
        raise ValueError("at least one test spec is required (or pass --include-all)")
    specs = [parse_spec(token, global_args) for token in tokens]
    if not include_all:
        return specs
    listed = {spec.script.resolve() for spec in specs}
    for path in catalog_paths():
        resolved = path.resolve()
        if resolved in listed:
            continue
        listed.add(resolved)
        specs.append(parse_spec(str(path), global_args))
    return specs


def select_specs(
    tokens: list[str],
    global_args: list[str],
    *,
    include_all: bool,
    tier: str | None,
    list_only: bool,
) -> list[SuiteSpec]:
    """Choose suites for a run.

    Omitting ``tier`` preserves the original planner. ``--list`` and an
    explicit ``--tier`` may select from the catalog when no specs are given.
    """
    if tokens or include_all:
        specs = plan_suites(tokens, global_args, include_all=include_all)
        if tier is not None:
            specs = filter_specs_for_tier(specs, tier)
            if not specs:
                raise ValueError(f"--tier {tier} matched none of the selected suites")
        return specs
    if list_only or tier is not None:
        chosen = paths_for_tier(tier or "all")
        return [parse_spec(str(path), global_args) for path in chosen]
    raise ValueError("at least one test spec is required (or pass --include-all)")


def write_json_report(
    path: Path,
    results: list[SuiteResult],
    *,
    wall: float,
    jobs: int,
    tier: str,
) -> None:
    ordered = sorted(results, key=lambda item: item.spec.name)
    payload = {
        "tier": tier,
        "jobs": jobs,
        "wall_seconds": round(wall, 3),
        "passed": sum(1 for item in ordered if item.passed),
        "failed": sum(1 for item in ordered if not item.passed),
        "suites": [
            {
                "name": item.spec.name,
                "path": suite_display_path(item.spec.script),
                "elapsed_seconds": round(item.elapsed, 3),
                "passed": item.passed,
                "returncode": item.returncode,
            }
            for item in ordered
        ],
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def build_command(spec: SuiteSpec, blinder: str | None) -> list[str]:
    command = [sys.executable, str(spec.script), *spec.extra_args]
    if not spec.pure_python:
        if not blinder:
            raise ValueError(f"{spec.name} needs --blinder")
        command.append(blinder)
    return command


def _crash_log_paths(stdout: str, stderr: str) -> list[Path]:
    found: list[Path] = []
    seen: set[Path] = set()
    for text in (stdout, stderr):
        for match in _CRASH_WRITE_RE.finditer(text or ""):
            path = Path(match.group(1))
            if path not in seen:
                seen.add(path)
                found.append(path)
    for name in _CRASH_LOG_NAMES:
        for path in (Path("/tmp") / name, Path.cwd() / name):
            if path not in seen:
                seen.add(path)
                found.append(path)
    return found


def collect_crash_log(
    stdout: str,
    stderr: str,
    *,
    started_at: float,
    returncode: int,
) -> str:
    """Return crash-log text when a suite crashed or wrote a crash file.

    ``returncode < 0`` means the test process itself died from a signal.
    Blinder crashes usually surface as a positive failure after the child
    prints ``Writing: /tmp/blender.crash.txt``.
    """
    announced = {
        Path(match.group(1))
        for text in (stdout, stderr)
        for match in _CRASH_WRITE_RE.finditer(text or "")
    }
    chunks: list[str] = []
    for path in _crash_log_paths(stdout, stderr):
        try:
            stat = path.stat()
        except OSError:
            continue
        fresh = stat.st_mtime >= started_at - 1.0
        if path not in announced and not fresh:
            continue
        if path not in announced and returncode == 0:
            continue
        try:
            body = path.read_text(encoding="utf-8", errors="replace")
        except OSError as exc:
            chunks.append(f"----- {path} (unreadable: {exc}) -----")
            continue
        chunks.append(f"----- {path} -----\n{body.rstrip()}\n")
    if not chunks and returncode < 0 and not announced:
        chunks.append(
            f"----- no crash log found after signal exit {returncode} -----\n"
        )
    return "\n".join(chunks)


def run_one(spec: SuiteSpec, blinder: str | None) -> SuiteResult:
    command = build_command(spec, blinder)
    started_at = time.time()
    started = time.perf_counter()
    proc = subprocess.run(command, capture_output=True, text=True)
    elapsed = time.perf_counter() - started
    crash_log = ""
    if proc.returncode != 0:
        crash_log = collect_crash_log(
            proc.stdout,
            proc.stderr,
            started_at=started_at,
            returncode=proc.returncode,
        )
    return SuiteResult(
        spec=spec,
        command=command,
        returncode=proc.returncode,
        elapsed=elapsed,
        stdout=proc.stdout,
        stderr=proc.stderr,
        crash_log=crash_log,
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
    if result.crash_log:
        print("--- crash log ---", flush=True)
        print(result.crash_log, end="" if result.crash_log.endswith("\n") else "\n", flush=True)
        print(result.crash_log, end="" if result.crash_log.endswith("\n") else "\n", file=sys.stderr, flush=True)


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
        "--tier",
        choices=TIERS,
        default=None,
        help=(
            "Suite catalog: all, fast, or smoke. Default all. "
            "Omitting this flag keeps positional/--include-all selection unchanged."
        ),
    )
    parser.add_argument(
        "--list",
        action="store_true",
        help="Print selected test files and exit 0 without launching Blinder.",
    )
    parser.add_argument(
        "--json-report",
        type=Path,
        help="Write a JSON timing and pass/fail summary after the run.",
    )
    parser.add_argument(
        "specs",
        nargs="*",
        help="Test script path, or path:extra args. Required unless --include-all or --tier/--list is set.",
    )
    args = parser.parse_args(argv)

    if args.jobs < 1:
        print("--jobs must be >= 1", file=sys.stderr)
        return 2

    try:
        specs = select_specs(
            args.specs,
            args.args,
            include_all=args.include_all,
            tier=args.tier,
            list_only=args.list,
        )
    except ValueError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 2

    missing = [spec.script for spec in specs if not spec.script.is_file()]
    if missing:
        for path in missing:
            print(f"Error: test script not found: {path}", file=sys.stderr)
        return 2

    if args.list:
        for spec in specs:
            print(suite_display_path(spec.script), flush=True)
        return 0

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
    if args.json_report:
        write_json_report(
            args.json_report,
            results,
            wall=wall,
            jobs=args.jobs,
            tier=args.tier or "all",
        )
    return 0 if all(item.passed for item in results) else 1


if __name__ == "__main__":
    raise SystemExit(main())
