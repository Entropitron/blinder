#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Offline image-generator provider checks. No network, GPU, or weights.

Usage:
    python3 tests/blinder/image_gen_provider_test.py /path/to/blinder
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
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent_e2e_test import McpClient

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/image_gen.py"
MODULE_FILES = (
    "image_gen.py",
    "production.py",
    "mcp.py",
    "mcp_profiles.py",
)

ENV_KEYS = (
    "BLINDER_IMAGE_GEN_URL",
    "BLINDER_IMAGE_GEN_CMD",
    "BLINDER_IMAGE_GEN_TIMEOUT",
    "BLINDER_IMAGE_GEN_API_KEY",
    "BLINDER_IMAGE_GEN_MODEL",
    "BLINDER_IMAGE_GEN_CONFIG",
    "BLINDER_PROVIDERS",
)


def png_bytes(width: int = 8, height: int = 8, rgb: tuple[int, int, int] = (32, 96, 160)) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


PNG = png_bytes()


class Handler(BaseHTTPRequestHandler):
    mode = "openai"
    seen: list[dict] = []

    def log_message(self, format, *args):
        return

    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(length)
        Handler.seen.append({"path": self.path, "body": body.decode("utf-8")})
        if Handler.mode == "timeout":
            time.sleep(2.0)
        if Handler.mode == "error":
            payload = json.dumps({"error": "mock generator failed"}).encode("utf-8")
            self.send_response(500)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            try:
                self.wfile.write(payload)
            except BrokenPipeError:
                return
            return
        if Handler.mode == "raw":
            self.send_response(200)
            self.send_header("Content-Type", "image/png")
            self.send_header("Content-Length", str(len(PNG)))
            self.end_headers()
            try:
                self.wfile.write(PNG)
            except BrokenPipeError:
                return
            return
        encoded = base64.b64encode(PNG).decode("ascii")
        if Handler.mode == "simple":
            document = {"image_base64": encoded, "tileable": True}
        else:
            document = {"data": [{"b64_json": encoded}]}
        payload = json.dumps(document).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
        except BrokenPipeError:
            return


def start_server(mode: str) -> tuple[ThreadingHTTPServer, str]:
    Handler.mode = mode
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}"


def clear_env() -> None:
    for key in ENV_KEYS:
        os.environ.pop(key, None)


def install_runtime(binary: str) -> None:
    root = Path(binary).resolve().parent / "resources/scripts"
    modules = root / "modules/blinder"
    providers = root / "blinder_agent_kit/providers"
    for name in MODULE_FILES:
        source = REPO / "scripts/modules/blinder" / name
        target = modules / name
        if target.parent.is_dir():
            shutil.copy2(source, target)
    if providers.is_dir():
        shutil.copy2(ADAPTER, providers / "image_gen.py")


def write_cli(path: Path) -> None:
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import argparse, pathlib\n"
        f"PNG = bytes.fromhex({PNG.hex()!r})\n"
        "parser = argparse.ArgumentParser()\n"
        "parser.add_argument('--prompt', required=True)\n"
        "parser.add_argument('--output', required=True)\n"
        "parser.add_argument('--width', type=int, default=1024)\n"
        "parser.add_argument('--height', type=int, default=1024)\n"
        "parser.add_argument('--negative-prompt')\n"
        "parser.add_argument('--seed', type=int)\n"
        "parser.add_argument('--tileable', action='store_true')\n"
        "parser.add_argument('--reference-image')\n"
        "args = parser.parse_args()\n"
        "pathlib.Path(args.output).write_bytes(PNG)\n"
        "pathlib.Path(args.output + '.json').write_text(args.prompt)\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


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


def write_request(job: Path, parameters: dict, inputs: list[Path] | None = None) -> None:
    payload = {
        "version": 1,
        "provider": "image_gen",
        "provider_version": "1.0.0",
        "task": "generate_image",
        "parameters": parameters,
        "inputs": [{"path": str(path), "sha256": "0" * 64} for path in (inputs or [])],
    }
    job.mkdir(parents=True, exist_ok=True)
    (job / "request.json").write_text(json.dumps(payload), encoding="utf-8")


def test_direct() -> None:
    root = Path(tempfile.mkdtemp(prefix="blinder_image_gen_direct_"))
    server = None
    try:
        printed = run_adapter(["--print-registry"], root)
        assert printed.returncode == 0, printed.stderr
        document = json.loads(printed.stdout)
        spec = document["providers"]["image_gen"]
        assert spec["tasks"] == ["generate_image", "image_gen"]
        assert spec["outputs"] == ["image"]
        assert "prompt" in spec["parameters"]["properties"]

        missing = root / "missing"
        write_request(missing, {"prompt": "oak plank"})
        failed = run_adapter([], missing)
        assert failed.returncode != 0
        error = json.loads((missing / "error.json").read_text(encoding="utf-8"))["error"]
        assert "BLINDER_IMAGE_GEN_URL" in error
        assert "BLINDER_IMAGE_GEN_CMD" in error

        server, url = start_server("openai")
        http_job = root / "http"
        write_request(http_job, {"prompt": "brass hinge", "width": 64, "height": 32, "seed": 7, "tileable": True})
        http_run = run_adapter([], http_job, {"BLINDER_IMAGE_GEN_URL": url})
        assert http_run.returncode == 0, http_run.stderr
        assert (http_job / "generated.png").read_bytes().startswith(b"\x89PNG")
        body = json.loads(Handler.seen[-1]["body"])
        assert body["prompt"] == "brass hinge"
        assert body["size"] == "64x32"
        assert body["tileable"] is True
        assert Handler.seen[-1]["path"].endswith("/v1/images/generations")

        Handler.mode = "simple"
        simple_job = root / "simple"
        write_request(simple_job, {"prompt": "linen", "negative_prompt": "blur"})
        simple_run = run_adapter([], simple_job, {"BLINDER_IMAGE_GEN_URL": url + "/generate"})
        assert simple_run.returncode == 0, simple_run.stderr
        assert json.loads(Handler.seen[-1]["body"])["negative_prompt"] == "blur"

        cli = root / "mock_cli.py"
        write_cli(cli)
        cli_job = root / "cli"
        write_request(cli_job, {"prompt": "concept sheet", "width": 48, "height": 48})
        cli_run = run_adapter([], cli_job, {"BLINDER_IMAGE_GEN_CMD": f"{sys.executable} {cli}"})
        assert cli_run.returncode == 0, cli_run.stderr
        assert (cli_job / "generated.png").is_file()

        timeout_server, timeout_url = start_server("timeout")
        try:
            timeout_job = root / "timeout"
            write_request(timeout_job, {"prompt": "slow"})
            timed = run_adapter([], timeout_job, {"BLINDER_IMAGE_GEN_URL": timeout_url, "BLINDER_IMAGE_GEN_TIMEOUT": "0.2"})
            assert timed.returncode != 0
            timeout_error = json.loads((timeout_job / "error.json").read_text(encoding="utf-8"))["error"]
            assert "timed out" in timeout_error
        finally:
            timeout_server.shutdown()
    finally:
        if server is not None:
            server.shutdown()
        shutil.rmtree(root, ignore_errors=True)


def _tool(client: McpClient, name: str, arguments: dict | None = None) -> dict:
    return client.tool(name, arguments or {})[0]


def test_mcp(binary: str) -> None:
    install_runtime(binary)
    root = Path(tempfile.mkdtemp(prefix="blinder_image_gen_mcp_"))
    server = None
    client = None
    try:
        clear_env()
        client = McpClient(binary)
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        listed = client.call("tools/list", {})
        names = {tool["name"] for tool in listed["result"]["tools"]}
        assert "blinder_generate_image" in names
        unconfigured = _tool(client, "blinder_generate_image", {"prompt": "studio reference"})
        assert unconfigured["ok"] is False, unconfigured
        assert unconfigured["code"] == "UNCONFIGURED", unconfigured
        assert "BLINDER_IMAGE_GEN_URL" in unconfigured["error"]
        client.close()
        client = None

        server, url = start_server("openai")
        os.environ["BLINDER_IMAGE_GEN_URL"] = url
        client = McpClient(binary)
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        output = root / "http.png"
        generated = _tool(
            client,
            "blinder_generate_image",
            {
                "prompt": "tileable oak",
                "width": 64,
                "height": 64,
                "seed": 3,
                "tileable": True,
                "output_path": str(output),
            },
        )
        assert generated["ok"] is True, generated
        assert output.read_bytes().startswith(b"\x89PNG")
        assert generated["tileable"] is True
        client.close()
        client = None

        Handler.mode = "raw"
        raw_out = root / "raw.png"
        os.environ["BLINDER_IMAGE_GEN_URL"] = url + "/raw"
        client = McpClient(binary)
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        raw = _tool(client, "blinder_generate_image", {"prompt": "raw bytes", "output_path": str(raw_out)})
        assert raw["ok"] is True, raw
        assert raw_out.read_bytes().startswith(b"\x89PNG")
        client.close()
        client = None

        cli = root / "mock_cli.py"
        write_cli(cli)
        os.environ.pop("BLINDER_IMAGE_GEN_URL", None)
        os.environ["BLINDER_IMAGE_GEN_CMD"] = f"{sys.executable} {cli}"
        client = McpClient(binary)
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        _tool(client, "blinder_scene_reset", {})
        created = client.call(
            "tools/call",
            {
                "name": "blinder_run_python",
                "arguments": {
                    "code": (
                        "import blinder\n"
                        "mesh = blinder.data.meshes.new('SwatchMesh')\n"
                        "mesh.from_pydata([(0,0,0),(1,0,0),(0,1,0)], [], [(0,1,2)])\n"
                        "obj = blinder.data.objects.new('Swatch', mesh)\n"
                        "blinder.context.scene.collection.objects.link(obj)\n"
                        "result = obj.name\n"
                    )
                },
            },
        )
        assert created["result"]["isError"] is False, created
        attached_path = root / "cli.png"
        attached = _tool(
            client,
            "blinder_generate_image",
            {
                "prompt": "concept sheet",
                "command": f"{sys.executable} {cli}",
                "output_path": str(attached_path),
                "load_image": True,
                "image_name": "ConceptSheet",
                "material": "ConceptMat",
                "object": "Swatch",
            },
        )
        assert attached["ok"] is True, attached
        assert attached["scene"]["image"] == "ConceptSheet", attached
        assert attached["scene"]["material"] == "ConceptMat", attached
        assert attached["scene"]["object"] == "Swatch", attached
        inspect = client.call(
            "tools/call",
            {
                "name": "blinder_run_python",
                "arguments": {
                    "code": (
                        "import blinder\n"
                        "obj = blinder.data.objects['Swatch']\n"
                        "mat = obj.data.materials[0]\n"
                        "images = [node.image.name for node in mat.node_tree.nodes if node.type == 'TEX_IMAGE' and node.image]\n"
                        "result = {'material': mat.name, 'images': images}\n"
                    )
                },
            },
        )
        payload = json.loads(inspect["result"]["content"][0]["text"])["result"]
        assert payload["material"] == "ConceptMat", payload
        assert payload["images"], payload
        client.close()
        client = None

        os.environ.pop("BLINDER_IMAGE_GEN_CMD", None)
        error_server, error_url = start_server("error")
        try:
            os.environ["BLINDER_IMAGE_GEN_URL"] = error_url + "/generate"
            client = McpClient(binary)
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            failed = _tool(client, "blinder_generate_image", {"prompt": "broken"})
            assert failed["ok"] is False, failed
            assert failed["code"] == "BACKEND", failed
            client.close()
            client = None
        finally:
            error_server.shutdown()

        timeout_server, timeout_url = start_server("timeout")
        try:
            os.environ["BLINDER_IMAGE_GEN_URL"] = timeout_url
            client = McpClient(binary)
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            timed = _tool(
                client,
                "blinder_generate_image",
                {"prompt": "slow", "generator_timeout_s": 0.2},
            )
            assert timed["ok"] is False, timed
            assert timed["code"] == "TIMEOUT", timed
        finally:
            timeout_server.shutdown()

        lookdev = McpClient(binary, "--profile", "lookdev")
        try:
            lookdev.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            lookdev_names = {tool["name"] for tool in lookdev.call("tools/list", {})["result"]["tools"]}
            assert "blinder_generate_image" in lookdev_names
        finally:
            lookdev.close()
        game = McpClient(binary, "--profile", "game")
        try:
            game.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            game_names = {tool["name"] for tool in game.call("tools/list", {})["result"]["tools"]}
            assert "blinder_generate_image" in game_names
        finally:
            game.close()
        print("image_gen_provider_test: http, cli, scene attach, and diagnostics passed")
    finally:
        clear_env()
        if client is not None:
            client.close()
        if server is not None:
            server.shutdown()
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if not binary:
        print("image_gen_provider_test needs a Blinder binary", file=sys.stderr)
        return 1
    test_direct()
    test_mcp(binary)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"image_gen_provider_test FAILED: {exc}", file=sys.stderr)
        raise
