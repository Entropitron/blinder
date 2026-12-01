#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Multi-asset benchmark for the Blinder Agent Kit starter scenes.

Loads every ``scripts/blinder_agent_kit/templates/*.blinder.json`` through one
persistent ``blinder -c serve`` worker, checks spatial integrity and QA, renders
a 2-view beauty contact sheet, exports ``gltf_glb`` with ``qa_strict=True``, and
composes a ``#usda 1.0`` wrapper stage.

Usage:
    LD_LIBRARY_PATH=/opt/blinder-deps/lib \\
        python3 tests/blinder/benchmark_suite.py /path/to/blinder \\
        [--json-out metrics.json] [--render-samples 4]
"""

from __future__ import annotations

import argparse
import json
import os
import queue
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any


PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
GLB_MAGIC = b"glTF"
STARTUP_TIMEOUT_S = 180.0
RPC_TIMEOUT_S = 180.0

REPO_ROOT = Path(__file__).resolve().parents[2]
TEMPLATE_DIR = REPO_ROOT / "scripts" / "blinder_agent_kit" / "templates"


def _repo_templates() -> list[Path]:
    paths = sorted(TEMPLATE_DIR.glob("*.blinder.json"))
    if not paths:
        raise SystemExit(f"No Scene IR templates found in {TEMPLATE_DIR}")
    return paths


class WorkerClient:
    """Minimal stdio JSON-RPC client for one ``blinder -c serve`` process."""

    def __init__(self, blinder_bin: str) -> None:
        self.command = [blinder_bin, "-c", "serve"]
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
        assert self.proc.stdout is not None and self.proc.stderr is not None
        self._stdout_thread_lines: list[str] = []
        self._stderr_lines: list[str] = []
        self._stdout_error: BaseException | None = None
        self._next_id = 1
        self._responses = 0
        self._closed = False

        import threading

        def _pump(stream: Any, sink: list[str], line_queue: queue.Queue[str | None] | None) -> None:
            try:
                for line in stream:
                    sink.append(line)
                    if line_queue is not None:
                        line_queue.put(line)
            except BaseException as exc:  # noqa: BLE001
                self._stdout_error = exc
            finally:
                if line_queue is not None:
                    line_queue.put(None)

        self._threads = [
            threading.Thread(target=_pump, args=(self.proc.stdout, self._stdout_thread_lines, self._out_q), daemon=True),
            threading.Thread(target=_pump, args=(self.proc.stderr, self._stderr_lines, None), daemon=True),
        ]
        for thread in self._threads:
            thread.start()

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            if self.proc.poll() is None and self.proc.stdin is not None:
                try:
                    self.request("shutdown", {}, timeout=5.0)
                except Exception:
                    pass
        finally:
            if self.proc.poll() is None:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=8)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait(timeout=5)

    def _diagnostics(self) -> str:
        err = "".join(self._stderr_lines)[-4000:]
        return f"command={self.command!r} rc={self.proc.poll()}\n--- stderr ---\n{err}"

    def request(self, method: str, params: dict[str, Any] | None = None, *, timeout: float = RPC_TIMEOUT_S) -> dict[str, Any]:
        if self.proc.poll() is not None:
            raise RuntimeError(f"worker exited before {method}:\n{self._diagnostics()}")
        if self.proc.stdin is None:
            raise RuntimeError("worker stdin is closed")
        req_id = self._next_id
        self._next_id += 1
        body: dict[str, Any] = {"jsonrpc": "2.0", "id": req_id, "method": method}
        if params is not None:
            body["params"] = params
        self.proc.stdin.write(json.dumps(body, separators=(",", ":")) + "\n")
        self.proc.stdin.flush()
        effective = timeout if self._responses else max(timeout, STARTUP_TIMEOUT_S)
        try:
            line = self._out_q.get(timeout=effective)
        except queue.Empty as exc:
            raise RuntimeError(f"{method} timed out after {effective:.1f}s\n{self._diagnostics()}") from exc
        if line is None:
            raise RuntimeError(f"{method}: worker stdout closed\n{self._diagnostics()}")
        self._responses += 1
        payload = json.loads(line)
        if payload.get("id") != req_id:
            raise RuntimeError(f"{method}: response id mismatch: {payload!r}")
        if "error" in payload:
            err = payload["error"]
            data = err.get("data") if isinstance(err, dict) else None
            raise RuntimeError(f"{method} failed: {err.get('message') if isinstance(err, dict) else err}\n{json.dumps(data, default=str)[:4000]}")
        result = payload.get("result")
        if not isinstance(result, dict):
            raise RuntimeError(f"{method}: expected object result, got {result!r}")
        return result


def _png_ok(path: str) -> tuple[bool, int]:
    data = Path(path).read_bytes()
    ok = data.startswith(PNG_MAGIC) and data.endswith(b"IEND\xaeB`\x82") and len(data) > 32
    return ok, len(data)


def _mesh_counts(inspected: dict[str, Any]) -> tuple[int, int, int]:
    objects = int(inspected.get("object_count") or 0)
    verts = 0
    faces = 0
    for mesh in inspected.get("meshes") or []:
        counts = mesh.get("counts") or {}
        verts += int(counts.get("vertices") or 0)
        faces += int(counts.get("faces") or 0)
    totals = inspected.get("totals") or {}
    if verts == 0:
        verts = int(totals.get("vertices") or 0)
    return objects, verts, faces


def _benchmark_one(client: WorkerClient, template: Path, *, render_samples: int, work_root: Path) -> dict[str, Any]:
    spec = json.loads(template.read_text(encoding="utf-8"))
    qa_preset = str(spec.get("qa_preset") or "web_gltf")
    asset_dir = work_root / template.stem
    asset_dir.mkdir(parents=True, exist_ok=True)

    t0 = time.perf_counter()
    loaded = client.request("scene_ir.load", {"filepath": str(template), "clear": True})
    compile_ms = (time.perf_counter() - t0) * 1000.0

    inspected = client.request("inspect.scene", {"evaluated": True})
    objects, verts, faces = _mesh_counts(inspected)

    intersections = client.request("spatial.intersections", {})
    grounding = client.request("spatial.grounding", {"ground_z": 0.0})
    qa = client.request("qa.validate", {"preset": qa_preset})

    render_dir = asset_dir / "render"
    t1 = time.perf_counter()
    rendered = client.request(
        "render.multiview",
        {
            "output_dir": str(render_dir),
            "views": ["front", "iso"],
            "resolution": [64, 64],
            "samples": render_samples,
            "mode": "beauty",
            "contact_sheet": True,
            "contact_sheet_cols": 2,
            "use_denoising": False,
            "device": "CPU",
            "auto_light": True,
        },
    )
    render_ms = (time.perf_counter() - t1) * 1000.0
    sheet = rendered.get("contact_sheet")
    if not isinstance(sheet, str) or not os.path.isfile(sheet):
        raise RuntimeError(f"{template.name}: contact sheet missing ({sheet!r})")
    png_ok, png_bytes = _png_ok(sheet)
    if not png_ok:
        raise RuntimeError(f"{template.name}: contact sheet is not a valid PNG ({sheet}, {png_bytes} bytes)")

    glb_path = asset_dir / f"{template.stem}.glb"
    t2 = time.perf_counter()
    exported = client.request(
        "export.asset",
        {"filepath": str(glb_path), "profile": "gltf_glb", "qa_strict": True},
    )
    export_ms = (time.perf_counter() - t2) * 1000.0
    glb_bytes = int(exported.get("size_bytes") or 0)
    if glb_bytes <= 0 or not glb_path.is_file():
        raise RuntimeError(f"{template.name}: glTF export did not write a GLB")
    header = glb_path.read_bytes()[:4]
    if header != GLB_MAGIC:
        raise RuntimeError(f"{template.name}: export is not a GLB (header {header!r})")

    payload = asset_dir / "payload.usda"
    payload.write_text(
        '#usda 1.0\n(\n    defaultPrim = "World"\n    metersPerUnit = 1\n    upAxis = "Y"\n)\n\ndef Xform "World" {}\n',
        encoding="utf-8",
    )
    wrapper = asset_dir / "wrapper.usda"
    composed = client.request(
        "usd.compose",
        {
            "output_usda": str(wrapper),
            "sublayers": [str(payload)],
            "up_axis": "Y",
            "meters_per_unit": 1.0,
            "default_prim": "World",
        },
    )
    wrapper_text = wrapper.read_text(encoding="utf-8")
    if not wrapper_text.startswith("#usda 1.0"):
        raise RuntimeError(f"{template.name}: composed stage does not start with #usda 1.0")

    has_ix = bool(intersections.get("has_intersections"))
    grounded = bool(grounding.get("all_grounded_or_supported"))
    qa_passed = bool(qa.get("passed"))
    export_qa = (exported.get("qa") or {}).get("passed")
    reasons: list[str] = []
    if has_ix:
        reasons.append(f"intersections={intersections.get('intersections')}")
    if not grounded:
        reasons.append(f"grounding={grounding.get('summary')}")
    if not qa_passed:
        reasons.append(f"qa_findings={qa.get('findings')}")
    if export_qa is False:
        reasons.append("export QA did not pass")
    if int(loaded.get("object_count") or 0) <= 0:
        reasons.append("load produced no objects")

    return {
        "asset": template.name,
        "name": spec.get("name"),
        "qa_preset": qa_preset,
        "objects": objects,
        "vertices": verts,
        "faces": faces,
        "compile_ms": round(compile_ms, 3),
        "render_ms": round(render_ms, 3),
        "export_ms": round(export_ms, 3),
        "glb_bytes": glb_bytes,
        "png_bytes": png_bytes,
        "qa_pass": qa_passed and export_qa is not False,
        "intersections": 0 if not has_ix else int(intersections.get("intersection_count") or 1),
        "grounded": grounded,
        "usd_wrapper": composed.get("filepath"),
        "usd_bytes": composed.get("bytes"),
        "passed": not reasons,
        "failures": reasons,
    }


def _print_table(rows: list[dict[str, Any]]) -> None:
    headers = (
        "asset",
        "objects",
        "compile ms",
        "render ms",
        "export ms",
        "GLB bytes",
        "QA pass",
        "intersections",
        "grounded",
    )
    body = []
    for row in rows:
        body.append(
            (
                row["asset"],
                str(row["objects"]),
                f"{row['compile_ms']:.1f}",
                f"{row['render_ms']:.1f}",
                f"{row['export_ms']:.1f}",
                str(row["glb_bytes"]),
                "PASS" if row["qa_pass"] else "FAIL",
                str(row["intersections"]),
                "100%" if row["grounded"] else "FAIL",
            )
        )
    widths = [len(h) for h in headers]
    for cols in body:
        for i, col in enumerate(cols):
            widths[i] = max(widths[i], len(col))

    def _fmt(cols: tuple[str, ...] | list[str]) -> str:
        return "  ".join(col.ljust(widths[i]) for i, col in enumerate(cols))

    line = "  ".join("-" * w for w in widths)
    print(_fmt(headers))
    print(line)
    for cols in body:
        print(_fmt(cols))
    print(line)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Benchmark Blinder Agent Kit starter scenes.")
    parser.add_argument("blinder_bin", help="Path to the blinder executable.")
    parser.add_argument("--json-out", default=None, help="Optional path to write JSON metrics.")
    parser.add_argument("--render-samples", type=int, default=4, help="Cycles samples for the beauty contact sheet.")
    args = parser.parse_args(argv)

    if args.render_samples < 1 or args.render_samples > 4096:
        print("render-samples must be in [1, 4096]", file=sys.stderr)
        return 2
    blinder_bin = os.path.abspath(args.blinder_bin)
    if not os.path.isfile(blinder_bin):
        print(f"Blinder binary not found: {blinder_bin}", file=sys.stderr)
        return 2

    templates = _repo_templates()
    rows: list[dict[str, Any]] = []
    client = WorkerClient(blinder_bin)
    work_root = Path(tempfile.mkdtemp(prefix="blinder_bench_"))
    try:
        client.request("ping", {})
        for template in templates:
            print(f"[bench] {template.name}", flush=True)
            try:
                rows.append(_benchmark_one(client, template, render_samples=args.render_samples, work_root=work_root))
            except Exception as exc:
                rows.append(
                    {
                        "asset": template.name,
                        "objects": 0,
                        "vertices": 0,
                        "faces": 0,
                        "compile_ms": 0.0,
                        "render_ms": 0.0,
                        "export_ms": 0.0,
                        "glb_bytes": 0,
                        "qa_pass": False,
                        "intersections": -1,
                        "grounded": False,
                        "passed": False,
                        "failures": [str(exc)],
                    }
                )
                print(f"[FAIL] {template.name}: {exc}", file=sys.stderr, flush=True)
    finally:
        client.close()

    print()
    _print_table(rows)
    all_passed = all(row.get("passed") and row.get("qa_pass") and row.get("grounded") and row.get("intersections") == 0 for row in rows)
    payload = {
        "passed": all_passed,
        "render_samples": args.render_samples,
        "blinder_bin": blinder_bin,
        "work_root": str(work_root),
        "assets": rows,
    }
    if args.json_out:
        out = Path(args.json_out)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
        print(f"\nWrote {out}")
    if not all_passed:
        for row in rows:
            for failure in row.get("failures") or []:
                print(f"  {row['asset']}: {failure}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
