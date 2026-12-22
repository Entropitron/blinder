#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline ActionMeshV2 provider checks. No network, GPU, or weights.

Usage:
    python3 tests/blinder/actionmesh_v2_provider_test.py /path/to/blinder
"""

from __future__ import annotations

import base64
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent_e2e_test import McpClient

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/actionmesh_v2.py"
PRODUCTION = REPO / "scripts/modules/blinder/production.py"
INSTALLED_PRODUCTION = Path("/tmp/blinder-strip-gcc/bin/resources/scripts/modules/blinder/production.py")

PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d49484452000000010000000108060000001f15c489"
    "0000000a49444154789c63000100000500010d0a2db40000000049454e44ae426082"
)

USD = """#usda 1.0
(
    defaultPrim = "Mesh"
    metersPerUnit = 1
    upAxis = "Y"
)
def Mesh "Mesh"
{
    int[] faceVertexCounts = [3]
    int[] faceVertexIndices = [0, 1, 2]
    point3f[] points = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
}
"""


def write_glb(path: Path) -> None:
    verts = [(0.0, 0.0, 0.0), (1.0, 0.0, 0.0), (0.0, 1.0, 0.0)]
    indices = [0, 1, 2]
    pos = b"".join(struct.pack("<3f", *vert) for vert in verts)
    idx = b"".join(struct.pack("<I", item) for item in indices)
    blob = pos + idx
    document = {
        "asset": {"version": "2.0"},
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [{"mesh": 0}],
        "meshes": [{"primitives": [{"attributes": {"POSITION": 0}, "indices": 1, "mode": 4}]}],
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": [
            {"buffer": 0, "byteOffset": 0, "byteLength": len(pos), "target": 34962},
            {"buffer": 0, "byteOffset": len(pos), "byteLength": len(idx), "target": 34963},
        ],
        "accessors": [
            {
                "bufferView": 0,
                "componentType": 5126,
                "count": 3,
                "type": "VEC3",
                "min": [0.0, 0.0, 0.0],
                "max": [1.0, 1.0, 0.0],
            },
            {"bufferView": 1, "componentType": 5125, "count": 3, "type": "SCALAR"},
        ],
    }
    payload = json.dumps(document, separators=(",", ":")).encode("utf-8")
    payload += b" " * ((4 - len(payload) % 4) % 4)
    padding = b"\x00" * ((4 - len(blob) % 4) % 4)
    json_chunk = struct.pack("<I", len(payload)) + b"JSON" + payload
    bin_chunk = struct.pack("<I", len(blob) + len(padding)) + b"BIN\x00" + blob + padding
    header = b"glTF" + struct.pack("<II", 2, 12 + len(json_chunk) + len(bin_chunk))
    path.write_bytes(header + json_chunk + bin_chunk)


def write_frames(folder: Path, count: int = 16) -> list[Path]:
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        path = folder / f"frame_{index:03d}.png"
        path.write_bytes(PNG)
        paths.append(path)
    return paths


def run_adapter(args: list[str], cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    merged = os.environ.copy()
    for key in (
        "BLINDER_ACTIONMESH_V2_URL",
        "BLINDER_ACTIONMESH_V2_CMD",
        "ACTIONMESH_V2_DIR",
        "BLINDER_ACTIONMESH_V2_DIR",
        "BLINDER_ACTIONMESH_V2_PYTHON",
        "BLINDER_ACTIONMESH_V2_CONFIG",
    ):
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


def write_request(cwd: Path, inputs: list[Path], parameters: dict | None = None) -> None:
    payload = {
        "version": 1,
        "provider": "actionmesh_v2",
        "provider_version": "1.0.0",
        "task": "animate",
        "parameters": parameters or {},
        "inputs": [{"path": str(path), "sha256": "0" * 64} for path in inputs],
    }
    (cwd / "request.json").write_text(json.dumps(payload), encoding="utf-8")


STOCK_STUB = r'''
import json
import sys
from pathlib import Path

ALLOWED = {"--input", "--output", "--asset", "--low_vram"}
argv = sys.argv[1:]
flags = [item for item in argv if item.startswith("--")]
unknown = [item for item in flags if item not in ALLOWED]
if unknown:
    raise SystemExit("stock CLI rejected " + ", ".join(unknown))
output = Path(argv[argv.index("--output") + 1])
output.mkdir(parents=True, exist_ok=True)
Path("received_argv.json").write_text(json.dumps({"argv": argv}), encoding="utf-8")
source = Path(__file__).resolve().parents[1] / "fixture.glb"
(output / "animated.glb").write_bytes(source.read_bytes())
'''

CMD_STUB = r'''
import json
import sys
from pathlib import Path

argv = sys.argv[1:]
output = Path(argv[argv.index("--output") + 1])
output.mkdir(parents=True, exist_ok=True)
record = Path(argv[argv.index("--output") + 1]).parent / "received_cmd.json"
record.write_text(json.dumps({"argv": argv}), encoding="utf-8")
source = Path(__file__).resolve().parent / "fixture.glb"
(output / "animated.glb").write_bytes(source.read_bytes())
if "--output_format" in argv and argv[argv.index("--output_format") + 1] == "usd":
    usd = Path(__file__).resolve().parent / "fixture.usda"
    (output / "animated.usda").write_bytes(usd.read_bytes())
'''


class Handler(BaseHTTPRequestHandler):
    glb = b""
    usd = b""
    seen = []

    def log_message(self, format, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        text = body.decode("latin1")
        self.seen.append({"path": self.path, "body": text})
        if self.path != "/v1/animate":
            self.send_error(404)
            return
        wants_usd = '"output_format": "usd"' in text or '"output_format":"usd"' in text
        if wants_usd:
            filename = "animated.usda"
            data = self.usd
        else:
            filename = "animated.glb"
            data = self.glb
        payload = json.dumps({
            "artifacts": [{"filename": filename, "data_base64": base64.b64encode(data).decode("ascii")}],
        }).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def start_server(glb: bytes, usd: bytes) -> tuple[ThreadingHTTPServer, str]:
    Handler.glb = glb
    Handler.usd = usd
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}"


def provider_spec(command: list[str], timeout_s: int = 30) -> dict:
    printed = json.loads(subprocess.check_output([sys.executable, str(ADAPTER), "--print-registry"], text=True))
    spec = printed["providers"]["actionmesh_v2"]
    spec["command"] = command
    spec["timeout_s"] = timeout_s
    spec["hardware"] = "cpu"
    return spec


def install_production(binary: str) -> None:
    installed = Path(binary).resolve().parent / "resources/scripts/modules/blinder/production.py"
    if not installed.is_file():
        installed = INSTALLED_PRODUCTION
    if installed.is_file():
        shutil.copy2(PRODUCTION, installed)


def test_direct() -> None:
    root = Path(tempfile.mkdtemp(prefix="blinder_actionmesh_direct_"))
    try:
        printed = run_adapter(["--print-registry"], root)
        assert printed.returncode == 0, printed.stderr
        document = json.loads(printed.stdout)
        spec = document["providers"]["actionmesh_v2"]
        assert spec["tasks"] == ["animate", "video_to_4d"]
        assert spec["hardware"] == "cuda"
        assert "low_vram" in spec["parameters"]["properties"]
        assert "command" in spec

        bad = root / "bad.json"
        bad.write_text(json.dumps({"weights": "/tmp/nope"}), encoding="utf-8")
        bad_job = root / "bad-config"
        bad_job.mkdir()
        (root / "clip.mp4").write_bytes(b"video")
        write_request(bad_job, [root / "clip.mp4"])
        rejected = run_adapter(["--config", str(bad)], bad_job)
        assert rejected.returncode != 0
        assert "Unknown config keys" in rejected.stderr

        scheme = root / "scheme"
        scheme.mkdir()
        write_request(scheme, [root / "clip.mp4"])
        bad_url = run_adapter([], scheme, {"BLINDER_ACTIONMESH_V2_URL": "ftp://example.invalid/model"})
        assert bad_url.returncode != 0
        error = json.loads((scheme / "error.json").read_text(encoding="utf-8"))["error"]
        assert "http or https" in error

        missing = root / "missing"
        missing.mkdir()
        write_request(missing, [root / "clip.mp4"])
        absent = run_adapter([], missing)
        assert absent.returncode != 0
        message = json.loads((missing / "error.json").read_text(encoding="utf-8"))["error"]
        assert "ACTIONMESH_V2.md" in message
        assert "BLINDER_ACTIONMESH_V2_URL" in message
        assert "ACTIONMESH_V2_DIR" in message

        clone = root / "clone"
        (clone / "inference").mkdir(parents=True)
        write_glb(clone / "fixture.glb")
        (clone / "inference" / "video_to_4d.py").write_text(STOCK_STUB, encoding="utf-8")
        job = root / "cli-job"
        job.mkdir()
        frames = write_frames(root / "frames")
        mesh = root / "ref.obj"
        mesh.write_text("v 0 0 0\nv 1 0 0\nv 0 1 0\nf 1 2 3\n", encoding="utf-8")
        write_request(job, [*frames, mesh], {"low_vram": True, "fps": 12, "seed": 7})
        ran = run_adapter([], job, {
            "ACTIONMESH_V2_DIR": str(clone),
            "BLINDER_ACTIONMESH_V2_PYTHON": sys.executable,
        })
        assert ran.returncode == 0, ran.stderr
        recorded = json.loads((job / "received_argv.json").read_text(encoding="utf-8"))["argv"]
        assert "--low_vram" in recorded
        assert "--fps" not in recorded
        assert "--asset" in recorded
        result = json.loads((job / "result.json").read_text(encoding="utf-8"))
        assert result["artifacts"][0]["path"] == "animated.glb"
        assert (job / "animated.glb").read_bytes().startswith(b"glTF")

        plain = root / "cli-plain"
        plain.mkdir()
        write_request(plain, [root / "clip.mp4"], {"low_vram": False})
        ran_plain = run_adapter([], plain, {
            "ACTIONMESH_V2_DIR": str(clone),
            "BLINDER_ACTIONMESH_V2_PYTHON": sys.executable,
        })
        assert ran_plain.returncode == 0, ran_plain.stderr
        plain_argv = json.loads((plain / "received_argv.json").read_text(encoding="utf-8"))["argv"]
        assert "--low_vram" not in plain_argv

        wrapper = root / "wrapper"
        wrapper.mkdir()
        write_glb(wrapper / "fixture.glb")
        (wrapper / "fixture.usda").write_text(USD, encoding="utf-8")
        stub = wrapper / "run_actionmesh.py"
        stub.write_text(CMD_STUB, encoding="utf-8")
        cmd_job = root / "cmd-job"
        cmd_job.mkdir()
        write_request(cmd_job, [root / "clip.mp4"], {"low_vram": True, "fps": 24, "seed": 3, "output_format": "usd"})
        cmd_run = run_adapter([], cmd_job, {
            "BLINDER_ACTIONMESH_V2_CMD": f"{sys.executable} {stub}",
        })
        assert cmd_run.returncode == 0, cmd_run.stderr
        cmd_argv = json.loads((cmd_job / "received_cmd.json").read_text(encoding="utf-8"))["argv"]
        assert "--low_vram" in cmd_argv
        assert cmd_argv[cmd_argv.index("--fps") + 1] == "24.0"
        assert cmd_argv[cmd_argv.index("--seed") + 1] == "3"
        assert cmd_argv[cmd_argv.index("--output_format") + 1] == "usd"

        server, url = start_server((clone / "fixture.glb").read_bytes(), USD.encode("utf-8"))
        try:
            http_job = root / "http-job"
            http_job.mkdir()
            write_request(http_job, [root / "clip.mp4"], {"low_vram": True, "seed": 9})
            http_run = run_adapter([], http_job, {"BLINDER_ACTIONMESH_V2_URL": url})
            assert http_run.returncode == 0, http_run.stderr
            assert Handler.seen and Handler.seen[-1]["path"] == "/v1/animate"
            assert '"low_vram": true' in Handler.seen[-1]["body"]
            assert (http_job / "animated.glb").read_bytes().startswith(b"glTF")
        finally:
            server.shutdown()

        down = root / "down"
        down.mkdir()
        write_request(down, [root / "clip.mp4"])
        unreachable = run_adapter([], down, {"BLINDER_ACTIONMESH_V2_URL": "http://127.0.0.1:1"})
        assert unreachable.returncode != 0
        down_error = json.loads((down / "error.json").read_text(encoding="utf-8"))["error"]
        assert "unreachable" in down_error
        assert "BLINDER_ACTIONMESH_V2_URL" in down_error
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_mcp(binary: str) -> None:
    install_production(binary)
    root = Path(tempfile.mkdtemp(prefix="blinder_actionmesh_mcp_"))
    server = None
    client = None
    try:
        video = root / "clip.mp4"
        video.write_bytes(b"video")
        glb = root / "fixture.glb"
        write_glb(glb)
        usd = root / "fixture.usda"
        usd.write_text(USD, encoding="utf-8")
        wrapper = root / "run_actionmesh.py"
        fixture_dir = root / "cmd"
        fixture_dir.mkdir()
        shutil.copy2(glb, fixture_dir / "fixture.glb")
        shutil.copy2(usd, fixture_dir / "fixture.usda")
        wrapper.write_text(CMD_STUB.replace(
            'Path(__file__).resolve().parent / "fixture.glb"',
            f'Path({str(fixture_dir / "fixture.glb")!r})',
        ).replace(
            'Path(__file__).resolve().parent / "fixture.usda"',
            f'Path({str(fixture_dir / "fixture.usda")!r})',
        ), encoding="utf-8")
        server, url = start_server(glb.read_bytes(), usd.read_bytes())
        registry = {
            "version": 1,
            "cache_dir": str(root / "cache"),
            "providers": {
                "actionmesh_v2": provider_spec([
                    sys.executable, str(ADAPTER),
                ]),
                "actionmesh_missing": provider_spec([sys.executable, str(ADAPTER)]),
                "actionmesh_http": provider_spec([sys.executable, str(ADAPTER)]),
            },
        }
        # The HTTP and CLI providers share the adapter. Configuration is process
        # environment, so run them in separate MCP servers below.
        registry_path = root / "providers.json"
        registry_path.write_text(json.dumps({
            "version": 1,
            "cache_dir": str(root / "cache-cli"),
            "providers": {
                "actionmesh_v2": provider_spec([sys.executable, str(ADAPTER)]),
            },
        }), encoding="utf-8")
        os.environ["BLINDER_PROVIDERS"] = str(registry_path)
        os.environ["BLINDER_ACTIONMESH_V2_CMD"] = f"{sys.executable} {wrapper}"
        os.environ.pop("BLINDER_ACTIONMESH_V2_URL", None)
        os.environ.pop("ACTIONMESH_V2_DIR", None)

        client = McpClient(binary)
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})

        def tool(name, arguments=None):
            return client.tool("blinder_" + name, arguments or {})[0]

        def finish(job_id, timeout=30):
            deadline = time.monotonic() + timeout
            last = None
            while time.monotonic() < deadline:
                last = tool("job_status", {"job_id": job_id})
                if last["state"] not in ("running", "queued"):
                    return last
                time.sleep(0.02)
            raise AssertionError(f"job {job_id} did not finish: {last}")

        catalog = tool("providers")["providers"]
        assert "actionmesh_v2" in catalog
        assert "command" not in catalog["actionmesh_v2"]
        assert catalog["actionmesh_v2"]["tasks"] == ["animate", "video_to_4d"]

        started = tool("submit_job", {
            "provider": "actionmesh_v2",
            "task": "animate",
            "parameters": {"low_vram": True, "import_mesh": True},
            "inputs": [str(video)],
        })
        done = finish(started["job_id"])
        assert done["state"] == "completed", done
        assert done.get("imported_objects"), done
        again = tool("job_status", {"job_id": started["job_id"]})
        assert again["imported_objects"] == done["imported_objects"]
        client.close()
        client = None

        missing_registry = root / "missing.json"
        missing_registry.write_text(json.dumps({
            "version": 1,
            "cache_dir": str(root / "cache-missing"),
            "providers": {"actionmesh_v2": provider_spec([sys.executable, str(ADAPTER)])},
        }), encoding="utf-8")
        os.environ["BLINDER_PROVIDERS"] = str(missing_registry)
        os.environ.pop("BLINDER_ACTIONMESH_V2_CMD", None)
        client = McpClient(binary)
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        missing = client.tool("blinder_submit_job", {
            "provider": "actionmesh_v2",
            "task": "animate",
            "parameters": {"import_mesh": False},
            "inputs": [str(video)],
        })[0]
        failed = finish(missing["job_id"])
        assert failed["state"] == "failed", failed
        assert "ACTIONMESH_V2.md" in failed.get("error", ""), failed
        client.close()
        client = None

        http_registry = root / "http.json"
        http_registry.write_text(json.dumps({
            "version": 1,
            "cache_dir": str(root / "cache-http"),
            "providers": {"actionmesh_v2": provider_spec([sys.executable, str(ADAPTER)])},
        }), encoding="utf-8")
        os.environ["BLINDER_PROVIDERS"] = str(http_registry)
        os.environ["BLINDER_ACTIONMESH_V2_URL"] = url
        client = McpClient(binary)
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        http_started = client.tool("blinder_submit_job", {
            "provider": "actionmesh_v2",
            "task": "video_to_4d",
            "parameters": {"output_format": "usd", "low_vram": True, "import_mesh": True},
            "inputs": [str(video)],
        })[0]
        http_done = finish(http_started["job_id"])
        assert http_done["state"] == "completed", http_done
        assert http_done.get("imported_objects"), http_done
        assert '"low_vram": true' in Handler.seen[-1]["body"]
        print(
            "actionmesh_v2_provider_test: "
            f"cli={done['imported_objects']} http={http_done['imported_objects']}"
        )
    finally:
        if client is not None:
            client.close()
        if server is not None:
            server.shutdown()
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if not binary:
        print("actionmesh_v2_provider_test needs a Blinder binary", file=sys.stderr)
        return 1
    test_direct()
    test_mcp(binary)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"actionmesh_v2_provider_test FAILED: {exc}", file=sys.stderr)
        raise
