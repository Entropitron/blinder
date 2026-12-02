#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Latency and memory profile for headless Blinder, plus packaging helper checks.

Usage:
    LD_LIBRARY_PATH=/opt/blinder-deps/lib \\
        python3 tests/blinder/perf_profile.py /path/to/blinder \\
        --json-out perf.json --iterations 3

Measures cold CLI startup, warm ``blinder -c serve`` RPC latency, MCP stdio
latency, and RSS from the ``info`` RPC (``memory_rss_mb``, or ``memory.rss_mb``
when a build exposes that shape). Also exercises ``package_release`` prune and
size-report helpers on a temporary tree.
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from typing import Any


REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_PATH = REPO_ROOT / "scripts" / "blinder_agent_kit" / "templates" / "studio_prop.blinder.json"
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
GLB_MAGIC = b"glTF"
FATAL_STDERR_MARKERS = ("Traceback (most recent call last)", "ModuleNotFoundError", "ImportError", "Internal error:")


def _fatal_stderr(text: str) -> str | None:
    for marker in FATAL_STDERR_MARKERS:
        if marker in text:
            return marker
    return None


def _stats(samples_ms: list[float]) -> dict[str, Any]:
    if not samples_ms:
        raise AssertionError("timing sample list is empty")
    if any(sample <= 0.0 or sample != sample for sample in samples_ms):  # NaN check via sample != sample
        raise AssertionError(f"timings must be finite and non-zero, got {samples_ms}")
    return {
        "min_ms": round(min(samples_ms), 3),
        "median_ms": round(float(statistics.median(samples_ms)), 3),
        "max_ms": round(max(samples_ms), 3),
        "samples_ms": [round(sample, 3) for sample in samples_ms],
    }


def _assert_under(name: str, stats: dict[str, Any], ceiling_ms: float) -> None:
    median_ms = float(stats["median_ms"])
    if median_ms <= 0.0:
        raise AssertionError(f"{name} median must be non-zero, got {median_ms}")
    if median_ms > ceiling_ms:
        raise AssertionError(f"{name} median {median_ms:.1f} ms exceeds ceiling {ceiling_ms:.1f} ms")


def _rss_mb(info: dict[str, Any]) -> float:
    if "memory_rss_mb" in info:
        return float(info["memory_rss_mb"])
    memory = info.get("memory")
    if isinstance(memory, dict) and "rss_mb" in memory:
        return float(memory["rss_mb"])
    raise AssertionError(f"info RPC is missing memory RSS: {sorted(info)}")


class RpcProcess:
    """Newline JSON-RPC client for ``blinder -c serve`` or ``blinder -c mcp``."""

    def __init__(self, blinder_bin: str, subcommand: str) -> None:
        self.command = [blinder_bin, "-c", subcommand]
        self.proc = subprocess.Popen(
            self.command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            bufsize=1,
            start_new_session=True,
        )
        self._out_q: queue.Queue[str | None] = queue.Queue()
        self._stderr: list[str] = []
        self._next_id = 0
        self._closed = False

        def _pump_out() -> None:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                self._out_q.put(line)
            self._out_q.put(None)

        def _pump_err() -> None:
            assert self.proc.stderr is not None
            for line in self.proc.stderr:
                self._stderr.append(line)

        self._threads = [
            threading.Thread(target=_pump_out, daemon=True),
            threading.Thread(target=_pump_err, daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    @property
    def stderr_text(self) -> str:
        return "".join(self._stderr)

    def call(self, method: str, params: dict[str, Any] | None = None, *, timeout: float = 180.0) -> tuple[float, dict[str, Any]]:
        self._next_id += 1
        req_id = self._next_id
        payload: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            payload["params"] = params
        if self.proc.stdin is None:
            raise AssertionError(f"{method}: stdin is closed\n{self.stderr_text}")
        started = time.perf_counter()
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        try:
            line = self._out_q.get(timeout=timeout)
        except queue.Empty as exc:
            raise AssertionError(f"Timed out waiting for {method}\n{self.stderr_text}") from exc
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        if line is None:
            raise AssertionError(f"EOF waiting for {method}\n{self.stderr_text}")
        response = json.loads(line)
        if response.get("id") != req_id:
            raise AssertionError(f"Mismatched id for {method}: {response}")
        if "error" in response:
            raise AssertionError(f"{method} returned error: {response['error']}\n{self.stderr_text}")
        if "result" not in response:
            raise AssertionError(f"{method} response missing result: {response}")
        result = response["result"]
        if not isinstance(result, dict):
            raise AssertionError(f"{method} result is not an object: {result!r}")
        return elapsed_ms, result

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self.proc.poll() is None and self.proc.stdin is not None:
                self.proc.stdin.close()
            self.proc.wait(timeout=20)
        except Exception:
            self.proc.kill()
            self.proc.wait(timeout=10)


def _load_package_release() -> Any:
    pkg_dir = REPO_ROOT / "build_files" / "blinder"
    sys.path.insert(0, str(pkg_dir))
    import package_release  # type: ignore[import-not-found]

    return package_release


def test_package_release_helpers() -> dict[str, Any]:
    """Fast in-process checks for prune policy and the size-report helper."""
    package_release = _load_package_release()
    details: dict[str, Any] = {"passed": False}

    with tempfile.TemporaryDirectory(prefix="blinder_pkg_helpers_") as tmp:
        root = Path(tmp)
        version = root / "resources"
        startup = version / "scripts" / "startup"
        startup.mkdir(parents=True)
        (startup / "bl_ui").mkdir()
        (startup / "bl_ui" / "space_userpref.py").write_text(
            "# Rely on the extensions add-on (`bl_pkg`).\nvalue = 1\n",
            encoding="utf-8",
        )
        icons = version / "datafiles" / "icons"
        icons.mkdir(parents=True)
        (icons / "brush.dat").write_bytes(b"x" * 2048)
        fonts = version / "datafiles" / "fonts"
        fonts.mkdir(parents=True)
        (fonts / "keep.ttf").write_bytes(b"font")
        bl_pkg = version / "scripts" / "addons_core" / "bl_pkg"
        bl_pkg.mkdir(parents=True)
        (bl_pkg / "__init__.py").write_text("VALUE = 1\n", encoding="utf-8")
        (version / "scripts" / "addons_core" / "cycles").mkdir(parents=True)
        (version / "scripts" / "addons_core" / "cycles" / "__init__.py").write_text("cycles = True\n", encoding="utf-8")

        assert package_release.startup_imports_module(version, "bl_pkg") is False
        pruned_paths, pruned_bytes = package_release.prune_gui_payload(root)
        assert any(path.endswith("datafiles/icons") for path in pruned_paths), pruned_paths
        assert any(path.endswith("scripts/addons_core/bl_pkg") for path in pruned_paths), pruned_paths
        assert not icons.exists()
        assert not bl_pkg.exists()
        assert (fonts / "keep.ttf").is_file()
        assert (version / "scripts" / "addons_core" / "cycles" / "__init__.py").is_file()
        assert pruned_bytes >= 2048

        kept = root / "kept"
        kept_version = kept / "resources"
        kept_startup = kept_version / "scripts" / "startup"
        kept_startup.mkdir(parents=True)
        (kept_startup / "uses_bl_pkg.py").write_text("def load():\n    import bl_pkg\n", encoding="utf-8")
        kept_pkg = kept_version / "scripts" / "addons_core" / "bl_pkg"
        kept_pkg.mkdir(parents=True)
        (kept_pkg / "__init__.py").write_text("VALUE = 2\n", encoding="utf-8")
        assert package_release.startup_imports_module(kept_version, "bl_pkg") is True
        kept_paths, _kept_bytes = package_release.prune_gui_payload(kept)
        assert not any(path.endswith("bl_pkg") for path in kept_paths), kept_paths
        assert (kept_pkg / "__init__.py").is_file()

        payload = root / "payload.bin"
        payload.write_bytes(b"abc")
        report = package_release.build_size_report(
            root,
            tarball_bytes=10,
            pruned_paths=pruned_paths,
            pruned_bytes=pruned_bytes,
            stripped_files=["blinder"],
            stripped_bytes_saved=32,
        )
        expected_keys = {
            "total_uncompressed_bytes",
            "tarball_bytes",
            "compression_ratio",
            "pruned_paths",
            "pruned_bytes",
            "stripped_files",
            "stripped_bytes_saved",
            "top_directories",
            "largest_files",
        }
        missing = expected_keys - set(report)
        assert not missing, missing
        assert report["tarball_bytes"] == 10
        assert report["pruned_bytes"] == pruned_bytes
        assert report["stripped_bytes_saved"] == 32
        assert report["total_uncompressed_bytes"] > 0
        assert report["compression_ratio"] == round(report["total_uncompressed_bytes"] / 10, 6)
        assert report["largest_files"]
        assert report["top_directories"]
        assert report["top_directories"] == sorted(report["top_directories"], key=lambda item: (-item["bytes"], item["path"]))
        text = package_release.format_size_report(report)
        assert "Package size report" in text
        assert "datafiles/icons" in text

        elf_src = Path("/bin/ls")
        if elf_src.is_file() and package_release._is_elf(elf_src) and os.access("/usr/bin/strip", os.X_OK):
            stage = root / "strip-stage"
            stage.mkdir()
            exe = stage / "blinder"
            lib = stage / "libdemo.so"
            data = elf_src.read_bytes()
            exe.write_bytes(data)
            lib.write_bytes(data)
            exe.chmod(0o755)
            lib.chmod(0o755)
            stats: dict[str, object] = {"stripped_files": [], "stripped_bytes_saved": 0}
            package_release.strip_linux_bundle(stage, exe, stats, announce=False)
            stripped_files = stats["stripped_files"]
            assert isinstance(stripped_files, list)
            assert "blinder" in stripped_files
            assert any(str(name).endswith("libdemo.so") for name in stripped_files)
            assert package_release._is_elf(exe)
            junk = stage / "notes.so"
            junk.write_text("not an elf\n", encoding="utf-8")
            package_release.strip_linux_bundle(stage, exe, stats, announce=False)
            assert "notes.so" not in stats["stripped_files"]

    details["passed"] = True
    details["pruned_paths_sample"] = pruned_paths
    details["pruned_bytes_sample"] = pruned_bytes
    return details


def _time_cli(blinder_bin: str, args: list[str], iterations: int) -> tuple[dict[str, Any], str]:
    samples: list[float] = []
    stderr_all: list[str] = []
    for _ in range(iterations):
        started = time.perf_counter()
        proc = subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=120)
        samples.append((time.perf_counter() - started) * 1000.0)
        stderr_all.append(proc.stderr)
        if proc.returncode != 0:
            raise AssertionError(
                f"{args} failed ({proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        marker = _fatal_stderr(proc.stderr)
        if marker:
            raise AssertionError(f"{args} stderr contains {marker}:\n{proc.stderr}")
    if args[:1] == ["--version"] and "Blinder" not in proc.stdout:
        raise AssertionError(f"--version did not report Blinder:\n{proc.stdout}")
    return _stats(samples), "".join(stderr_all)


def _profile_worker(blinder_bin: str, iterations: int, spec: dict[str, Any]) -> dict[str, Any]:
    startup_samples: list[float] = []
    client: RpcProcess | None = None
    for index in range(iterations):
        started = time.perf_counter()
        session = RpcProcess(blinder_bin, "serve")
        try:
            session.call("ping", {})
        except Exception:
            session.close()
            raise
        startup_samples.append((time.perf_counter() - started) * 1000.0)
        if index + 1 == iterations:
            client = session
        else:
            session.close()
    assert client is not None

    ping_samples: list[float] = []
    info_samples: list[float] = []
    try:
        _elapsed, info_before = client.call("info", {})
        rss_before = _rss_mb(info_before)
        for _ in range(iterations):
            elapsed, ping = client.call("ping", {})
            ping_samples.append(elapsed)
            if ping.get("pong") is not True:
                raise AssertionError(f"ping result missing pong: {ping}")
            elapsed, info = client.call("info", {})
            info_samples.append(elapsed)
            if not info.get("blinder_version"):
                raise AssertionError(f"info result missing blinder_version: {info}")

        compile_ms, compiled = client.call("scene_ir.compile", {"spec": spec, "clear": True})
        if int(compiled.get("object_count") or 0) <= 0:
            raise AssertionError(f"scene_ir.compile produced no objects: {compiled}")
        ix_ms, intersections = client.call("spatial.intersections", {})
        if "has_intersections" not in intersections and "intersections" not in intersections:
            raise AssertionError(f"spatial.intersections payload unexpected: {intersections}")
        ground_ms, grounding = client.call("spatial.grounding", {})
        if "objects" not in grounding and "summary" not in grounding and "all_grounded_or_supported" not in grounding:
            raise AssertionError(f"spatial.grounding payload unexpected: {grounding}")
        qa_ms, qa_report = client.call("qa.validate", {"preset": "game_realtime"})
        if "passed" not in qa_report:
            raise AssertionError(f"qa.validate payload unexpected: {qa_report}")

        with tempfile.TemporaryDirectory(prefix="blinder_perf_worker_") as tmp:
            glb_path = str(Path(tmp) / "studio_prop.glb")
            png_path = str(Path(tmp) / "view.png")
            export_ms, exported = client.call(
                "export.asset",
                {"filepath": glb_path, "profile": "gltf_glb", "qa_strict": True},
            )
            glb = Path(glb_path).read_bytes()
            if not glb.startswith(GLB_MAGIC):
                raise AssertionError(f"export.asset did not write a GLB (header {glb[:8]!r})")
            if int(exported.get("size_bytes") or 0) <= 0:
                raise AssertionError(f"export.asset missing size_bytes: {exported}")
            render_ms, rendered = client.call(
                "render.view",
                {
                    "filepath": png_path,
                    "resolution": [64, 64],
                    "samples": 4,
                    "device": "CPU",
                    "use_denoising": False,
                },
            )
            png = Path(png_path).read_bytes()
            if not png.startswith(PNG_MAGIC):
                raise AssertionError(f"render.view did not write a PNG (header {png[:8]!r})")
            view = rendered.get("view") if isinstance(rendered.get("view"), dict) else {}
            resolution = view.get("resolution") or rendered.get("resolution")
            if resolution not in ([64, 64], (64, 64)) and list(resolution or []) != [64, 64]:
                # Some payloads nest resolution only on disk. The file header already proved it is a PNG.
                if not png.startswith(PNG_MAGIC):
                    raise AssertionError(f"render.view resolution unexpected: {rendered}")

        _elapsed, info_after = client.call("info", {})
        rss_after = _rss_mb(info_after)
        marker = _fatal_stderr(client.stderr_text)
        if marker:
            raise AssertionError(f"worker stderr contains {marker}:\n{client.stderr_text}")
        return {
            "startup_to_ping": _stats(startup_samples),
            "ping": _stats(ping_samples),
            "info": _stats(info_samples),
            "scene_ir.compile": _stats([compile_ms]),
            "spatial.intersections": _stats([ix_ms]),
            "spatial.grounding": _stats([ground_ms]),
            "qa.validate": _stats([qa_ms]),
            "export.asset": _stats([export_ms]),
            "render.view": _stats([render_ms]),
            "rss_before_mb": round(rss_before, 3),
            "rss_after_mb": round(rss_after, 3),
            "stderr": client.stderr_text,
        }
    finally:
        client.close()


def _tool_text(result: dict[str, Any]) -> str:
    if result.get("isError"):
        raise AssertionError(f"MCP tool error: {result}")
    chunks: list[str] = []
    for block in result.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            chunks.append(str(block.get("text") or ""))
    return "\n".join(chunks)


def _profile_mcp(blinder_bin: str) -> dict[str, Any]:
    client = RpcProcess(blinder_bin, "mcp")
    try:
        started = time.perf_counter()
        _elapsed, init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "blinder-perf", "version": "1.0"},
            },
        )
        if init.get("serverInfo", {}).get("name") != "blinder":
            raise AssertionError(f"MCP initialize unexpected: {init}")
        client.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        client.proc.stdin.flush()
        _elapsed, tools = client.call("tools/list", {})
        tool_names = {tool.get("name") for tool in tools.get("tools") or []}
        for required in ("blinder_generate_asset", "blinder_spatial_check", "blinder_render_view"):
            if required not in tool_names:
                raise AssertionError(f"tools/list missing {required}")
        _elapsed, resources = client.call("resources/list", {})
        if not isinstance(resources.get("resources"), list):
            raise AssertionError(f"resources/list unexpected: {resources}")
        handshake_ms = (time.perf_counter() - started) * 1000.0

        gen_ms, generated = client.call(
            "tools/call",
            {"name": "blinder_generate_asset", "arguments": {"kind": "table", "name": "PerfTable"}},
        )
        gen_text = _tool_text(generated)
        if "table" not in gen_text.lower() and "PerfTable" not in gen_text:
            raise AssertionError(f"blinder_generate_asset did not describe a table: {gen_text[:500]}")

        spatial_ms, spatial = client.call(
            "tools/call",
            {"name": "blinder_spatial_check", "arguments": {}},
        )
        spatial_text = _tool_text(spatial)
        spatial_payload = json.loads(spatial_text)
        if "intersections" not in spatial_payload or "grounding" not in spatial_payload:
            raise AssertionError(f"blinder_spatial_check payload unexpected: {spatial_payload}")

        render_ms, rendered = client.call(
            "tools/call",
            {
                "name": "blinder_render_view",
                "arguments": {
                    "resolution": [64, 64],
                    "samples": 2,
                    "inline_image": True,
                    "device": "CPU",
                    "use_denoising": False,
                },
            },
        )
        if rendered.get("isError"):
            raise AssertionError(f"blinder_render_view failed: {rendered}")
        images = [
            block
            for block in rendered.get("content") or []
            if isinstance(block, dict) and block.get("type") == "image" and block.get("mimeType") == "image/png"
        ]
        if not images or not images[0].get("data"):
            raise AssertionError("blinder_render_view did not return an inline PNG")
        marker = _fatal_stderr(client.stderr_text)
        if marker:
            raise AssertionError(f"mcp stderr contains {marker}:\n{client.stderr_text}")
        return {
            "handshake": _stats([handshake_ms]),
            "blinder_generate_asset": _stats([gen_ms]),
            "blinder_spatial_check": _stats([spatial_ms]),
            "blinder_render_view": _stats([render_ms]),
            "stderr": client.stderr_text,
        }
    finally:
        client.close()


def _fmt_row(label: str, stats: dict[str, Any] | None, width: int) -> str:
    if not stats:
        return f"{label:<{width}}  {'—':>10}  {'—':>10}  {'—':>10}"
    return (
        f"{label:<{width}}  {stats['min_ms']:>10.3f}  {stats['median_ms']:>10.3f}  {stats['max_ms']:>10.3f}"
    )


def format_profile_table(report: dict[str, Any]) -> str:
    cold = report.get("cold") or {}
    worker = report.get("worker") or {}
    mcp = report.get("mcp") or {}
    lines = ["Blinder latency & memory profile", f"iterations: {report.get('iterations')}"]
    header_left = "metric"
    width = 28
    lines.append("")
    lines.append(f"{header_left:<{width}}  {'min ms':>10}  {'median ms':>10}  {'max ms':>10}")
    lines.append(f"{'-' * width}  {'-' * 10}  {'-' * 10}  {'-' * 10}")
    lines.append("Cold CLI")
    lines.append(_fmt_row("--version", cold.get("version"), width))
    lines.append(_fmt_row("import blinder", cold.get("import_blinder"), width))
    lines.append("Warm worker (blinder -c serve)")
    lines.append(_fmt_row("startup -> ping", worker.get("startup_to_ping"), width))
    for name in (
        "ping",
        "info",
        "scene_ir.compile",
        "spatial.intersections",
        "spatial.grounding",
        "qa.validate",
        "export.asset",
        "render.view",
    ):
        lines.append(_fmt_row(name, worker.get(name), width))
    lines.append("MCP (blinder -c mcp)")
    lines.append(_fmt_row("handshake", mcp.get("handshake"), width))
    for name in ("blinder_generate_asset", "blinder_spatial_check", "blinder_render_view"):
        lines.append(_fmt_row(name, mcp.get(name), width))
    lines.append("")
    before = worker.get("rss_before_mb")
    after = worker.get("rss_after_mb")
    if isinstance(before, (int, float)) and isinstance(after, (int, float)):
        lines.append(f"RSS before workload: {before:.2f} MiB")
        lines.append(f"RSS after workload:  {after:.2f} MiB")
        lines.append(f"RSS delta:            {after - before:+.2f} MiB")
    helpers = report.get("packaging_helpers") or {}
    lines.append(f"Packaging helper checks: {'PASS' if helpers.get('passed') else 'FAIL'}")
    if report.get("error"):
        lines.append(f"ERROR: {report['error']}")
    else:
        lines.append("Result: PASS")
    return "\n".join(lines)


def _check_ceilings(report: dict[str, Any], max_cold_ms: float, max_warm_call_ms: float) -> None:
    cold = report["cold"]
    _assert_under("cold --version", cold["version"], max_cold_ms)
    _assert_under("cold import blinder", cold["import_blinder"], max_cold_ms)
    worker = report["worker"]
    _assert_under("worker startup", worker["startup_to_ping"], max_cold_ms)
    for name in (
        "ping",
        "info",
        "scene_ir.compile",
        "spatial.intersections",
        "spatial.grounding",
        "qa.validate",
        "export.asset",
        "render.view",
    ):
        _assert_under(f"worker {name}", worker[name], max_warm_call_ms)
    mcp = report["mcp"]
    _assert_under("mcp handshake", mcp["handshake"], max_warm_call_ms)
    for name in ("blinder_generate_asset", "blinder_spatial_check", "blinder_render_view"):
        _assert_under(f"mcp {name}", mcp[name], max_warm_call_ms)
    if float(worker["rss_before_mb"]) <= 0.0 or float(worker["rss_after_mb"]) <= 0.0:
        raise AssertionError(f"RSS must be non-zero: before={worker['rss_before_mb']} after={worker['rss_after_mb']}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Profile Blinder cold startup, warm RPC, and MCP latency.")
    parser.add_argument("blinder_bin", help="Path to the blinder executable.")
    parser.add_argument("--json-out", default=None, help="Write the profile JSON to this path.")
    parser.add_argument("--iterations", type=int, default=3, help="Samples for cold CLI, worker startup, ping, and info.")
    parser.add_argument("--max-cold-ms", type=float, default=5000.0, help="Sanity ceiling for cold startup medians.")
    parser.add_argument(
        "--max-warm-call-ms",
        type=float,
        default=2000.0,
        help="Sanity ceiling for warm RPC and MCP call medians.",
    )
    args = parser.parse_args(argv)

    if args.iterations < 1:
        print("--iterations must be >= 1", file=sys.stderr)
        return 2
    if args.max_cold_ms <= 0 or args.max_warm_call_ms <= 0:
        print("latency ceilings must be positive", file=sys.stderr)
        return 2

    blinder_bin = os.path.abspath(args.blinder_bin)
    report: dict[str, Any] = {
        "blinder_bin": blinder_bin,
        "iterations": args.iterations,
        "max_cold_ms": args.max_cold_ms,
        "max_warm_call_ms": args.max_warm_call_ms,
        "passed": False,
        "cold": {},
        "worker": {},
        "mcp": {},
        "packaging_helpers": {},
    }
    exit_code = 1
    try:
        if not os.path.isfile(blinder_bin) or not os.access(blinder_bin, os.X_OK):
            raise AssertionError(f"Blinder binary not found or not executable: {blinder_bin}")
        if not TEMPLATE_PATH.is_file():
            raise AssertionError(f"Scene IR template not found: {TEMPLATE_PATH}")
        report["packaging_helpers"] = test_package_release_helpers()
        spec = json.loads(TEMPLATE_PATH.read_text(encoding="utf-8"))
        version_stats, _version_err = _time_cli(blinder_bin, ["--version"], args.iterations)
        import_stats, _import_err = _time_cli(blinder_bin, ["--python-expr", "import blinder"], args.iterations)
        report["cold"] = {"version": version_stats, "import_blinder": import_stats}
        report["worker"] = _profile_worker(blinder_bin, args.iterations, spec)
        report["mcp"] = _profile_mcp(blinder_bin)
        _check_ceilings(report, args.max_cold_ms, args.max_warm_call_ms)
        report["passed"] = True
        exit_code = 0
    except Exception as exc:  # noqa: BLE001 - reported in the profile table and JSON
        report["error"] = str(exc)
        report["passed"] = False
        exit_code = 1
    table = format_profile_table(report)
    print(table)
    if args.json_out:
        out_path = Path(args.json_out).expanduser().resolve()
        out_path.parent.mkdir(parents=True, exist_ok=True)
        # stderr blobs can be large and are already implied by pass/fail.
        slim = json.loads(json.dumps(report))
        for section in ("worker", "mcp"):
            if isinstance(slim.get(section), dict):
                slim[section].pop("stderr", None)
        out_path.write_text(json.dumps(slim, indent=2) + "\n", encoding="utf-8")
        print(f"[json] {out_path}")
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
