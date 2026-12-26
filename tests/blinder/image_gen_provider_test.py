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
import importlib.util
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
    "providers.py",
)

ENV_KEYS = (
    "BLINDER_IMAGE_GEN_URL",
    "BLINDER_IMAGE_GEN_CMD",
    "BLINDER_IMAGE_GEN_TIMEOUT",
    "BLINDER_IMAGE_GEN_API_KEY",
    "BLINDER_IMAGE_GEN_MODEL",
    "BLINDER_IMAGE_GEN_CONFIG",
    "BLINDER_IMAGE_GEN_ALLOW_EXTERNAL_URLS",
    "BLINDER_IMAGE_GEN_GPU_LEASE",
    "BLINDER_PROVIDERS",
    "LEASE_DIR",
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
        if Handler.mode == "url":
            host, port = self.server.server_address
            document = {"url": f"http://{host}:{port}/image.png"}
        elif Handler.mode == "cross_url":
            document = {"url": Handler.cross_url}
        elif Handler.mode == "simple":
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

    def do_GET(self):
        if Handler.mode == "slow_get":
            time.sleep(2.0)
        if self.path.startswith("/redirect"):
            self.send_response(302)
            self.send_header("Location", Handler.redirect_to)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        self.send_response(200)
        self.send_header("Content-Type", "image/png")
        self.send_header("Content-Length", str(len(PNG)))
        self.end_headers()
        try:
            self.wfile.write(PNG)
        except BrokenPipeError:
            return


Handler.cross_url = "http://example.invalid/image.png"
Handler.redirect_to = "http://example.invalid/image.png"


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


def _copy_runtime_file(source: Path, target: Path) -> None:
    if not target.parent.is_dir():
        return
    if source.resolve() == target.resolve():
        return
    shutil.copy2(source, target)


def install_runtime(binary: str) -> None:
    root = Path(binary).resolve().parent / "resources/scripts"
    modules = root / "modules/blinder"
    providers = root / "blinder_agent_kit/providers"
    for name in MODULE_FILES:
        _copy_runtime_file(REPO / "scripts/modules/blinder" / name, modules / name)
    _copy_runtime_file(ADAPTER, providers / "image_gen.py")


def load_adapter():
    spec = importlib.util.spec_from_file_location("blinder_image_gen_adapter_test", ADAPTER)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def image_gen_temps() -> set[Path]:
    root = Path(tempfile.gettempdir())
    return {path for path in root.glob("blinder_image_gen_*") if path.is_dir()}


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
        assert generated["gpu_lease"] is False, generated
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
        assert attached["gpu_lease"] is True, attached
        assert attached["scene"]["image"] == "ConceptSheet", attached
        assert attached["scene"]["material"] == "ConceptMat", attached
        assert attached["scene"]["object"] == "Swatch", attached
        lost_path = root / "attach-failed.png"
        failed_attach = _tool(
            client,
            "blinder_generate_image",
            {
                "prompt": "concept sheet",
                "command": f"{sys.executable} {cli}",
                "output_path": str(lost_path),
                "object": "MissingObject",
                "material": "LostMat",
            },
        )
        assert failed_attach["ok"] is False, failed_attach
        assert failed_attach["code"] == "SCENE_ATTACH_FAILED", failed_attach
        assert failed_attach.get("path") == str(lost_path), failed_attach
        assert lost_path.is_file() and lost_path.read_bytes().startswith(b"\x89PNG")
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


def test_temp_cleanup(binary: str) -> None:
    install_runtime(binary)
    root = Path(tempfile.mkdtemp(prefix="blinder_image_gen_cleanup_"))
    server = None
    client = None
    before = image_gen_temps()
    try:
        clear_env()
        server, url = start_server("openai")
        os.environ["BLINDER_IMAGE_GEN_URL"] = url
        client = McpClient(binary)
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        output = root / "kept.png"
        generated = _tool(
            client,
            "blinder_generate_image",
            {"prompt": "cleanup success", "output_path": str(output)},
        )
        assert generated["ok"] is True, generated
        assert output.read_bytes().startswith(b"\x89PNG")
        leaked = image_gen_temps() - before
        assert not leaked, leaked
        client.close()
        client = None

        error_server, error_url = start_server("error")
        try:
            os.environ["BLINDER_IMAGE_GEN_URL"] = error_url + "/generate"
            client = McpClient(binary)
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            failed = _tool(client, "blinder_generate_image", {"prompt": "cleanup failure"})
            assert failed["ok"] is False, failed
            assert failed["code"] == "BACKEND", failed
            leaked = image_gen_temps() - before
            assert not leaked, leaked
            client.close()
            client = None
        finally:
            error_server.shutdown()
        print("image_gen_provider_test: temp directory cleanup passed")
    finally:
        clear_env()
        if client is not None:
            client.close()
        if server is not None:
            server.shutdown()
        shutil.rmtree(root, ignore_errors=True)


def test_download_hardening() -> None:
    adapter = load_adapter()
    clear_env()
    server, url = start_server("openai")
    other = None
    try:
        host, port = server.server_address
        same_origin = f"http://{host}:{port}/image.png"
        downloaded = adapter._download_image(same_origin, timeout=2.0, base_url=url)
        assert downloaded.startswith(b"\x89PNG")

        Handler.mode = "slow_get"
        started = time.monotonic()
        try:
            adapter._download_image(same_origin, timeout=0.3, base_url=url)
            raise AssertionError("slow image download should time out")
        except adapter.ImageGenError as exc:
            elapsed = time.monotonic() - started
            assert exc.code == "TIMEOUT", exc
            assert elapsed < 1.5, elapsed

        Handler.mode = "openai"
        other, other_url = start_server("openai")
        other_host, other_port = other.server_address
        foreign = f"http://{other_host}:{other_port}/image.png"
        try:
            adapter._download_image(foreign, timeout=2.0, base_url=url)
            raise AssertionError("cross-origin image URL should be rejected")
        except adapter.ImageGenError as exc:
            assert exc.code == "BAD_RESPONSE", exc
            assert "BLINDER_IMAGE_GEN_ALLOW_EXTERNAL_URLS" in exc.message

        os.environ["BLINDER_IMAGE_GEN_ALLOW_EXTERNAL_URLS"] = "1"
        allowed = adapter._download_image(foreign, timeout=2.0, base_url=url)
        assert allowed.startswith(b"\x89PNG")
        os.environ.pop("BLINDER_IMAGE_GEN_ALLOW_EXTERNAL_URLS", None)

        try:
            adapter._download_image("file:///etc/passwd", timeout=1.0, base_url=url)
            raise AssertionError("non-http image URL should be rejected")
        except adapter.ImageGenError as exc:
            assert exc.code == "BAD_RESPONSE", exc

        try:
            adapter._download_image(
                "http://169.254.169.254/latest/meta-data",
                timeout=1.0,
                base_url=url,
            )
            raise AssertionError("metadata image URL should be rejected")
        except adapter.ImageGenError as exc:
            assert exc.code == "BAD_RESPONSE", exc
            assert "metadata" in exc.message

        Handler.redirect_to = foreign
        try:
            adapter._download_image(
                f"http://{host}:{port}/redirect",
                timeout=2.0,
                base_url=url,
            )
            raise AssertionError("cross-origin redirect should be rejected")
        except adapter.ImageGenError as exc:
            assert exc.code == "BAD_RESPONSE", exc

        Handler.mode = "url"
        settings = adapter.settings_from(url=url, timeout_s=2.0)
        request = adapter.normalize_request(prompt="same origin url")
        image, metadata = adapter.generate_bytes(settings, request)
        assert image.startswith(b"\x89PNG")
        assert metadata["backend"] == "http"

        Handler.mode = "cross_url"
        Handler.cross_url = foreign
        try:
            adapter.generate_bytes(settings, request)
            raise AssertionError("cross-origin generator URL should be rejected")
        except adapter.ImageGenError as exc:
            assert exc.code == "BAD_RESPONSE", exc
        print("image_gen_provider_test: download timeout and origin checks passed")
    finally:
        clear_env()
        server.shutdown()
        if other is not None:
            other.shutdown()


GPU_WORKER = """
import json
import os
import pathlib
import time

request = json.loads(pathlib.Path("request.json").read_text(encoding="utf-8"))
params = request["parameters"]
token = params["token"]
root = pathlib.Path(os.environ["LEASE_DIR"])
root.mkdir(parents=True, exist_ok=True)
log = root / (token + ".log")
with log.open("a", encoding="utf-8") as handle:
    handle.write("start %.6f\\n" % time.time())
    handle.flush()
    os.fsync(handle.fileno())
time.sleep(float(params.get("sleep_s", 0)))
with log.open("a", encoding="utf-8") as handle:
    handle.write("end %.6f\\n" % time.time())
    handle.flush()
    os.fsync(handle.fileno())
pathlib.Path("out.bin").write_bytes(b"ok")
pathlib.Path("result.json").write_text(
    json.dumps({"version": 1, "artifacts": [{"type": "mesh", "path": "out.bin"}]}),
    encoding="utf-8",
)
"""


def write_timed_cli(path: Path, log_path: Path, sleep_s: float) -> None:
    path.write_text(
        "#!/usr/bin/env python3\n"
        "import argparse, pathlib, time\n"
        f"PNG = bytes.fromhex({PNG.hex()!r})\n"
        f"LOG = pathlib.Path({str(log_path)!r})\n"
        f"SLEEP = {sleep_s}\n"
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
        "LOG.parent.mkdir(parents=True, exist_ok=True)\n"
        "with LOG.open('a', encoding='utf-8') as handle:\n"
        "    handle.write('start %.6f\\n' % time.time())\n"
        "time.sleep(SLEEP)\n"
        "pathlib.Path(args.output).write_bytes(PNG)\n"
        "with LOG.open('a', encoding='utf-8') as handle:\n"
        "    handle.write('end %.6f\\n' % time.time())\n",
        encoding="utf-8",
    )
    path.chmod(0o755)


def _marks(path: Path) -> list[tuple[str, float]]:
    if not path.is_file():
        return []
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) != 2:
            continue
        rows.append((parts[0], float(parts[1])))
    return rows


def _moment(path: Path, kind: str) -> float:
    found = [when for name, when in _marks(path) if name == kind]
    assert found, (path, kind, _marks(path))
    return found[-1]


def test_gpu_lease_serialization(binary: str) -> None:
    install_runtime(binary)
    root = Path(tempfile.mkdtemp(prefix="blinder_image_gen_lease_"))
    client = None
    try:
        clear_env()
        stamp = root / "stamps"
        stamp.mkdir()
        worker = root / "lease_worker.py"
        worker.write_text(GPU_WORKER, encoding="utf-8")
        registry = root / "providers.json"
        registry.write_text(
            json.dumps(
                {
                    "version": 1,
                    "cache_dir": str(root / "cache"),
                    "providers": {
                        "gpu": {
                            "version": "1.0",
                            "tasks": ["mesh"],
                            "command": [sys.executable, str(worker)],
                            "outputs": ["mesh"],
                            "deterministic": False,
                            "timeout_s": 30,
                            "hardware": "cuda",
                            "parameters": {
                                "type": "object",
                                "additionalProperties": False,
                                "required": ["token"],
                                "properties": {
                                    "token": {"type": "string"},
                                    "sleep_s": {"type": "number", "minimum": 0, "maximum": 60},
                                },
                            },
                        }
                    },
                }
            ),
            encoding="utf-8",
        )
        cli = root / "timed_cli.py"
        image_log = stamp / "image_gen.log"
        write_timed_cli(cli, image_log, 0.25)
        os.environ["BLINDER_PROVIDERS"] = str(registry)
        os.environ["LEASE_DIR"] = str(stamp)
        os.environ["BLINDER_IMAGE_GEN_CMD"] = f"{sys.executable} {cli}"
        client = McpClient(binary)
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        submitted = _tool(
            client,
            "blinder_submit_job",
            {
                "provider": "gpu",
                "task": "mesh",
                "parameters": {"token": "gpu-holder", "sleep_s": 0.9},
            },
        )
        job_id = submitted["job_id"]
        gpu_log = stamp / "gpu-holder.log"
        deadline = time.monotonic() + 8
        while time.monotonic() < deadline:
            if any(name == "start" for name, _ in _marks(gpu_log)):
                break
            time.sleep(0.02)
        else:
            raise AssertionError("GPU provider never started")
        generated = _tool(
            client,
            "blinder_generate_image",
            {
                "prompt": "lease serial",
                "command": f"{sys.executable} {cli}",
                "output_path": str(root / "lease.png"),
            },
        )
        assert generated["ok"] is True, generated
        assert generated["gpu_lease"] is True, generated
        finish_deadline = time.monotonic() + 10
        status = None
        while time.monotonic() < finish_deadline:
            status = _tool(client, "blinder_job_status", {"job_id": job_id})
            if status["state"] not in ("running", "queued"):
                break
            time.sleep(0.02)
        assert status is not None and status["state"] == "completed", status
        gap = _moment(image_log, "start") - _moment(gpu_log, "end")
        assert gap >= -0.05, gap
        print(f"image_gen_provider_test: gpu lease serialization gap_s {gap:.3f}")
    finally:
        clear_env()
        if client is not None:
            client.close()
        shutil.rmtree(root, ignore_errors=True)


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    if not binary:
        print("image_gen_provider_test needs a Blinder binary", file=sys.stderr)
        return 1
    test_direct()
    test_download_hardening()
    test_mcp(binary)
    test_temp_cleanup(binary)
    test_gpu_lease_serialization(binary)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"image_gen_provider_test FAILED: {exc}", file=sys.stderr)
        raise
