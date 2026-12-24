#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline UniMate provider checks. No network, GPU, or weights.

Usage:
    python3 tests/blinder/unimate_provider_test.py
    python3 tests/blinder/unimate_provider_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/unimate.py"

ENV_KEYS = (
    "BLINDER_UNIMATE_URL",
    "BLINDER_UNIMATE_CMD",
    "BLINDER_UNIMATE_DIR",
    "BLINDER_UNIMATE_PYTHON",
    "BLINDER_UNIMATE_STUB",
    "BLINDER_UNIMATE_CONFIG",
)

HTTP_BVH = "\n".join([
    "HIERARCHY",
    "ROOT Hips",
    "{",
    "OFFSET 0.0 0.9 0.0",
    "CHANNELS 6 Xposition Yposition Zposition Zrotation Xrotation Yrotation",
    "End Site",
    "{",
    "OFFSET 0.0 0.05 0.0",
    "}",
    "}",
    "MOTION",
    "Frames: 2",
    "Frame Time: 0.0333333",
    "0 0.9 0 0 0 0",
    "0 0.9 0.1 0 0 0",
    "",
])


def run_adapter(args: list[str], cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    merged = os.environ.copy()
    for key in ENV_KEYS:
        merged.pop(key, None)
    if env:
        merged.update(env)
    return subprocess.run(
        [sys.executable, str(ADAPTER), *args],
        cwd=cwd,
        env=merged,
        text=True,
        capture_output=True,
        check=False,
    )


def write_request(cwd: Path, parameters: dict | None = None, inputs: list[Path] | None = None, task: str = "generate") -> None:
    payload = {
        "version": 1,
        "provider": "unimate",
        "provider_version": "1.0.0",
        "task": task,
        "parameters": parameters or {},
        "inputs": [{"path": str(path), "sha256": "0" * 64} for path in (inputs or [])],
    }
    (cwd / "request.json").write_text(json.dumps(payload), encoding="utf-8")


def parse_bvh_frames(text: str) -> tuple[list[str], list[list[float]]]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    assert lines[0] == "HIERARCHY", lines[0]
    names = []
    motion_at = None
    for index, line in enumerate(lines):
        if line.startswith("ROOT ") or line.startswith("JOINT "):
            names.append(line.split()[1])
        if line == "MOTION":
            motion_at = index
            break
    assert motion_at is not None
    frames_line = lines[motion_at + 1]
    assert frames_line.startswith("Frames:")
    count = int(frames_line.split()[1])
    rows = []
    for line in lines[motion_at + 3:]:
        rows.append([float(item) for item in line.split()])
    assert len(rows) == count
    return names, rows


class Handler(BaseHTTPRequestHandler):
    seen = []

    def log_message(self, format, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        self.seen.append({"path": self.path, "body": body.decode("utf-8")})
        payload = HTTP_BVH.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def start_server() -> tuple[ThreadingHTTPServer, str]:
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}/generate"


def test_direct() -> None:
    root = Path(tempfile.mkdtemp(prefix="blinder_unimate_direct_"))
    try:
        printed = run_adapter(["--print-registry"], root)
        assert printed.returncode == 0, printed.stderr
        document = json.loads(printed.stdout)
        spec = document["providers"]["unimate"]
        assert spec["tasks"] == ["generate", "inbetween", "edit"]
        assert spec["outputs"] == ["motion"]
        assert spec["hardware"] == "cuda"
        assert spec["timeout_s"] == 1800
        assert spec["deterministic"] is False
        assert spec["parameters"]["additionalProperties"] is False
        assert spec["parameters"]["properties"]["frames"]["minimum"] == 2
        assert "prompt" in spec["parameters"]["properties"]

        stub_printed = run_adapter(["--print-registry"], root, {"BLINDER_UNIMATE_STUB": "1"})
        assert stub_printed.returncode == 0, stub_printed.stderr
        stub_spec = json.loads(stub_printed.stdout)["providers"]["unimate"]
        assert stub_spec["hardware"] == "cpu"

        unknown = run_adapter(["--not-a-flag"], root)
        assert unknown.returncode != 0
        assert "Unknown argument" in unknown.stderr

        missing = root / "missing"
        missing.mkdir()
        write_request(missing, {"prompt": "An object walks forward."})
        absent = run_adapter([], missing)
        assert absent.returncode != 0
        message = json.loads((missing / "error.json").read_text(encoding="utf-8"))["error"]
        assert "UNIMATE.md" in message
        assert "BLINDER_UNIMATE_URL" in message
        assert "BLINDER_UNIMATE_CMD" in message
        assert "BLINDER_UNIMATE_DIR" in message
        assert "BLINDER_UNIMATE_STUB" in message

        stub = root / "stub"
        stub.mkdir()
        write_request(stub, {"prompt": "An object walks forward.", "frames": 8, "fps": 24, "seed": 3})
        ran = run_adapter([], stub, {"BLINDER_UNIMATE_STUB": "1"})
        assert ran.returncode == 0, ran.stderr
        bvh = (stub / "generated.bvh").read_text(encoding="utf-8")
        assert bvh.lstrip().startswith("HIERARCHY")
        names, rows = parse_bvh_frames(bvh)
        assert "Hips" in names
        assert "LeftFoot" in names
        assert len(rows) == 8
        motion = json.loads((stub / "motion.json").read_text(encoding="utf-8"))
        assert motion["provider"] == "unimate"
        assert motion["format"] == "bvh"
        assert motion["frames"] == 8
        result = json.loads((stub / "result.json").read_text(encoding="utf-8"))
        paths = [item["path"] for item in result["artifacts"]]
        assert "generated.bvh" in paths
        assert all(item["type"] == "motion" for item in result["artifacts"])
        assert result["metadata"]["adapter"] == "unimate"
        assert result["metadata"]["stub"] is True
        progress = json.loads((stub / "progress.json").read_text(encoding="utf-8"))
        assert progress["stage"] == "done"

        again = root / "stub-again"
        again.mkdir()
        write_request(again, {"prompt": "An object walks forward.", "frames": 8, "fps": 24, "seed": 3})
        ran_again = run_adapter([], again, {"BLINDER_UNIMATE_STUB": "true"})
        assert ran_again.returncode == 0, ran_again.stderr
        assert (again / "generated.bvh").read_text(encoding="utf-8") == bvh

        quad = root / "quad"
        quad.mkdir()
        write_request(quad, {"prompt": "a dog starts to trot", "frames": 6})
        quad_run = run_adapter([], quad, {"BLINDER_UNIMATE_STUB": "yes"})
        assert quad_run.returncode == 0, quad_run.stderr
        quad_bvh = (quad / "generated.bvh").read_text(encoding="utf-8")
        assert quad_bvh.lstrip().startswith("HIERARCHY")
        quad_names, _quad_rows = parse_bvh_frames(quad_bvh)
        joined = " ".join(quad_names).lower()
        assert "paw" in joined
        assert "tail" in joined
        assert "leftfoot" not in joined

        server, url = start_server()
        try:
            http_job = root / "http-job"
            http_job.mkdir()
            write_request(http_job, {"prompt": "An object walks forward.", "frames": 4, "seed": 9})
            http_run = run_adapter([], http_job, {"BLINDER_UNIMATE_URL": url})
            assert http_run.returncode == 0, http_run.stderr
            assert Handler.seen and Handler.seen[-1]["path"] == "/generate"
            body = json.loads(Handler.seen[-1]["body"])
            assert body["prompt"] == "An object walks forward."
            assert body["frames"] == 4
            assert body["seed"] == 9
            written = (http_job / "generated.bvh").read_text(encoding="utf-8")
            assert written.lstrip().startswith("HIERARCHY")
            result = json.loads((http_job / "result.json").read_text(encoding="utf-8"))
            assert result["metadata"]["stub"] is False
        finally:
            server.shutdown()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_mcp(binary: str) -> None:
    from agent_e2e_test import McpClient

    root = Path(tempfile.mkdtemp(prefix="blinder_unimate_mcp_"))
    client = None
    try:
        printed = json.loads(subprocess.check_output([sys.executable, str(ADAPTER), "--print-registry"], text=True))
        spec = printed["providers"]["unimate"]
        spec["command"] = [sys.executable, str(ADAPTER)]
        spec["timeout_s"] = 30
        spec["hardware"] = "cpu"
        registry_path = root / "providers.json"
        registry_path.write_text(json.dumps({
            "version": 1,
            "cache_dir": str(root / "cache"),
            "providers": {"unimate": spec},
        }), encoding="utf-8")
        os.environ["BLINDER_PROVIDERS"] = str(registry_path)
        os.environ["BLINDER_UNIMATE_STUB"] = "1"
        client = McpClient(binary)
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        catalog = client.tool("blinder_providers", {})[0]["providers"]
        assert "unimate" in catalog
        started = client.tool("blinder_submit_job", {
            "provider": "unimate",
            "task": "generate",
            "parameters": {"prompt": "An object walks forward.", "frames": 4, "import_motion": False},
        })[0]
        print(f"unimate_provider_test mcp job {started.get('job_id')}")
    finally:
        if client is not None:
            client.close()
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    test_direct()
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if binary:
        test_mcp(binary)
    else:
        print("unimate_provider_test: skipped MCP (no Blinder binary)")
    print("unimate_provider_test: ok")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"unimate_provider_test FAILED: {exc}", file=sys.stderr)
        raise
