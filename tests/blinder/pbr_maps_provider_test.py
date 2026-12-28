#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Image-to-PBR provider adapter against a stub HTTP server.

The stub never loads a model. The provider writes maps; the first completed
job status builds the Principled BSDF material.

Usage:
    python3 tests/blinder/pbr_maps_provider_test.py /path/to/blinder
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
import textwrap
import threading
import time
import zlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from agent_e2e_test import McpClient

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/pbr_maps.py"
MODULE_FILES = (
    "providers.py",
    "ops_registry/core.py",
    "ops_registry/providers_sweep.py",
)
ENV_KEYS = (
    "BLINDER_PBR_MAPS_URL",
    "BLINDER_PBR_MAPS_TIMEOUT",
    "BLINDER_PBR_MAPS_API_KEY",
    "BLINDER_PBR_MAPS_PROTOCOL",
    "BLINDER_PBR_MAPS_WORKFLOW",
    "BLINDER_PBR_MAPS_STUB",
    "BLINDER_PBR_MAPS_CONFIG",
    "BLINDER_PROVIDERS",
    "BLINDER_PROVIDER_CACHE",
)
REQUIRED = ("base_color", "normal", "roughness", "metallic")
OPTIONAL = ("ao", "height")
MAP_COLORS = {
    "base_color": (196, 92, 48),
    "albedo": (196, 92, 48),
    "normal": (128, 128, 255),
    "roughness": (140, 140, 140),
    "metallic": (20, 20, 20),
    "ao": (230, 230, 230),
    "height": (90, 90, 90),
}


def png_bytes(rgb: tuple[int, int, int], width: int = 8, height: int = 8) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


def write_png(path: Path, rgb: tuple[int, int, int] = (32, 96, 160)) -> None:
    path.write_bytes(png_bytes(rgb))


class Handler(BaseHTTPRequestHandler):
    mode = "maps"
    seen: list[dict] = []

    def log_message(self, format, *args):
        return

    def _read(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0"))
        return self.rfile.read(length)

    def _send(self, code: int, payload: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        try:
            self.wfile.write(payload)
        except BrokenPipeError:
            return

    def do_POST(self):
        body = self._read()
        Handler.seen.append({"path": self.path, "body": body})
        if Handler.mode == "error":
            self._send(500, json.dumps({"error": "mock pbr backend failed"}).encode("utf-8"), "application/json")
            return
        if self.path.endswith("/upload/image"):
            self._send(200, json.dumps({"name": "reference.png"}).encode("utf-8"), "application/json")
            return
        if self.path.endswith("/prompt"):
            self._send(200, json.dumps({"prompt_id": "pbr-1"}).encode("utf-8"), "application/json")
            return
        maps = {}
        names = list(REQUIRED) + list(OPTIONAL)
        if Handler.mode == "missing":
            names = ["base_color", "roughness", "metallic"]
        if Handler.mode == "albedo":
            names = ["albedo", "normal", "roughness", "metallic"]
        for name in names:
            maps[name] = base64.b64encode(png_bytes(MAP_COLORS[name])).decode("ascii")
        document = {"maps": maps}
        self._send(200, json.dumps(document).encode("utf-8"), "application/json")

    def do_GET(self):
        Handler.seen.append({"path": self.path, "body": b""})
        if self.path.startswith("/history/"):
            images = []
            for name in list(REQUIRED) + list(OPTIONAL):
                images.append({"filename": f"{name}.png", "subfolder": "", "type": "output"})
            document = {"pbr-1": {"outputs": {"9": {"images": images}}}}
            self._send(200, json.dumps(document).encode("utf-8"), "application/json")
            return
        if self.path.startswith("/view?"):
            filename = "base_color.png"
            for part in self.path.split("?", 1)[-1].split("&"):
                if part.startswith("filename="):
                    filename = part.split("=", 1)[1]
            stem = Path(filename).stem
            rgb = MAP_COLORS.get(stem, (8, 8, 8))
            self._send(200, png_bytes(rgb), "image/png")
            return
        self._send(404, b"missing", "text/plain")


def start_server(mode: str) -> tuple[ThreadingHTTPServer, str]:
    Handler.mode = mode
    Handler.seen = []
    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    return server, f"http://{host}:{port}"


def dropped_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in ENV_KEYS:
        env.pop(key, None)
    return env


def run_adapter(args: list[str], *, cwd: Path, env: dict[str, str]) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(ADAPTER), *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def write_request(directory: Path, *, parameters: dict, inputs: list[Path]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": 1,
        "provider": "pbr_maps",
        "provider_version": "1.0.0",
        "task": "generate_pbr",
        "parameters": parameters,
        "inputs": [{"path": str(path.resolve()), "sha256": "abc"} for path in inputs],
    }
    (directory / "request.json").write_text(json.dumps(payload), encoding="utf-8")


def _copy_runtime_file(source: Path, target: Path) -> None:
    if not target.parent.is_dir():
        return
    if source.resolve() == target.resolve():
        return
    if target.exists() or target.is_symlink():
        target.unlink()
    shutil.copy2(source, target)


def install_runtime(binary: str) -> None:
    root = Path(binary).resolve().parent / "resources/scripts"
    modules = root / "modules/blinder"
    providers = root / "blinder_agent_kit/providers"
    for name in MODULE_FILES:
        _copy_runtime_file(REPO / "scripts/modules/blinder" / name, modules / name)
    _copy_runtime_file(ADAPTER, providers / "pbr_maps.py")


def test_print_registry() -> None:
    env = dropped_env()
    with tempfile.TemporaryDirectory() as tmp_name:
        printed = run_adapter(["--print-registry"], cwd=Path(tmp_name), env=env)
        assert printed.returncode == 0, printed.stderr
        spec = json.loads(printed.stdout)["providers"]["pbr_maps"]
        assert "generate_pbr" in spec["tasks"]
        assert spec["outputs"] == ["image"]
        assert spec["parameters"]["properties"]["import_material"]["default"] is True
        assert "assign_to" in spec["parameters"]["properties"]
        print("registry provider pbr_maps output image")


def test_missing_install(image: Path) -> None:
    env = dropped_env()
    with tempfile.TemporaryDirectory() as tmp_name:
        job = Path(tmp_name)
        write_request(job, parameters={}, inputs=[image])
        failed = run_adapter([], cwd=job, env=env)
        assert failed.returncode != 0
        error = json.loads((job / "error.json").read_text(encoding="utf-8"))["error"]
        assert "BLINDER_PBR_MAPS_URL" in error
        print("missing install wrote error.json")


def test_http_maps(image: Path) -> None:
    server, url = start_server("albedo")
    try:
        env = dropped_env()
        env["BLINDER_PBR_MAPS_URL"] = url
        with tempfile.TemporaryDirectory() as tmp_name:
            job = Path(tmp_name)
            write_request(job, parameters={"seed": 4, "assign_to": "PbrTarget"}, inputs=[image])
            ran = run_adapter([], cwd=job, env=env)
            assert ran.returncode == 0, ran.stderr
            result = json.loads((job / "result.json").read_text(encoding="utf-8"))
            maps = result["metadata"]["maps"]
            for name in REQUIRED:
                path = job / maps[name]
                assert path.is_file(), maps
                assert path.read_bytes().startswith(b"\x89PNG")
            assert result["metadata"]["assign_to"] == "PbrTarget"
            assert Handler.seen[-1]["path"].endswith("/v1/pbr")
            body = json.loads(Handler.seen[-1]["body"].decode("utf-8"))
            assert "image_base64" in body
            print("http stub wrote required maps")
    finally:
        server.shutdown()


def test_missing_maps(image: Path) -> None:
    server, url = start_server("missing")
    try:
        env = dropped_env()
        env["BLINDER_PBR_MAPS_URL"] = url + "/v1/pbr"
        with tempfile.TemporaryDirectory() as tmp_name:
            job = Path(tmp_name)
            write_request(job, parameters={}, inputs=[image])
            failed = run_adapter([], cwd=job, env=env)
            assert failed.returncode != 0
            error = json.loads((job / "error.json").read_text(encoding="utf-8"))["error"]
            assert "normal" in error
            print("missing maps wrote error.json")
    finally:
        server.shutdown()


def test_bad_endpoint(image: Path) -> None:
    env = dropped_env()
    env["BLINDER_PBR_MAPS_URL"] = "http://127.0.0.1:1"
    env["BLINDER_PBR_MAPS_TIMEOUT"] = "1"
    with tempfile.TemporaryDirectory() as tmp_name:
        job = Path(tmp_name)
        write_request(job, parameters={}, inputs=[image])
        failed = run_adapter([], cwd=job, env=env)
        assert failed.returncode != 0
        error = json.loads((job / "error.json").read_text(encoding="utf-8"))["error"]
        assert "unreachable" in error or "timed out" in error or "URL" in error
        print("bad endpoint wrote error.json")


def test_comfyui(image: Path) -> None:
    server, url = start_server("maps")
    try:
        env = dropped_env()
        env["BLINDER_PBR_MAPS_URL"] = url + "/prompt"
        with tempfile.TemporaryDirectory() as tmp_name:
            job = Path(tmp_name)
            write_request(job, parameters={}, inputs=[image])
            ran = run_adapter([], cwd=job, env=env)
            assert ran.returncode == 0, ran.stderr + ran.stdout
            result = json.loads((job / "result.json").read_text(encoding="utf-8"))
            assert result["metadata"]["protocol"] == "comfyui"
            for name in REQUIRED:
                assert (job / result["metadata"]["maps"][name]).is_file()
            print("comfyui stub wrote required maps")
    finally:
        server.shutdown()


def _raw_tool(client: McpClient, name: str, arguments: dict) -> dict:
    resp = client.call("tools/call", {"name": name, "arguments": arguments})
    assert "result" in resp, resp
    return json.loads(resp["result"]["content"][0]["text"])


def _wait_status(client: McpClient, job_id: str) -> dict:
    status = {}
    for _ in range(80):
        status = _raw_tool(client, "blinder_job_status", {"job_id": job_id})
        if status.get("state") in {"completed", "failed", "cancelled"}:
            return status
        time.sleep(0.15)
    raise AssertionError(status)


INSPECT = textwrap.dedent(
    """
    import blinder
    material = blinder.data.materials[{material!r}]
    tree = material.node_tree
    principled = next(node for node in tree.nodes if node.type == "BSDF_PRINCIPLED")
    images = []
    for node in tree.nodes:
        if node.type != "TEX_IMAGE" or node.image is None:
            continue
        images.append({{
            "label": node.label or node.name,
            "colorspace": node.image.colorspace_settings.name,
            "linked": bool(node.outputs["Color"].links),
        }})
    assigned = None
    target_name = {target!r}
    if target_name:
        obj = blinder.data.objects[target_name]
        assigned = obj.data.materials[0].name if obj.data.materials else None
    result = {{
        "material": material.name,
        "principled": principled.name,
        "base_linked": bool(principled.inputs["Base Color"].links),
        "rough_linked": bool(principled.inputs["Roughness"].links),
        "metal_linked": bool(principled.inputs["Metallic"].links),
        "normal_linked": bool(principled.inputs["Normal"].links),
        "images": images,
        "assigned": assigned,
    }}
    """
)


def _start_client(binary: str) -> McpClient:
    client = McpClient(binary)
    client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
    return client


def test_mcp(binary: str, image: Path) -> None:
    install_runtime(binary)
    cache = tempfile.mkdtemp(prefix="blinder_pbr_maps_cache_")
    server, url = start_server("maps")
    client = None
    try:
        os.environ["BLINDER_PBR_MAPS_URL"] = url
        os.environ["BLINDER_PROVIDER_CACHE"] = cache
        os.environ.pop("BLINDER_PBR_MAPS_STUB", None)
        os.environ.pop("BLINDER_PROVIDERS", None)
        os.environ.pop("BLINDER_PBR_MAPS_TIMEOUT", None)
        client = _start_client(binary)
        catalog, _content = client.tool("blinder_providers", {})
        names = catalog.get("providers") or catalog
        assert "pbr_maps" in json.dumps(names), catalog
        created = client.tool(
            "blinder_run_python",
            {
                "code": textwrap.dedent(
                    """
                    import blinder
                    mesh = blinder.data.meshes.new("PbrTargetMesh")
                    obj = blinder.data.objects.new("PbrTarget", mesh)
                    blinder.context.scene.collection.objects.link(obj)
                    result = {"name": obj.name}
                    """
                )
            },
        )[0]
        assert created["ok"] is True, created
        submitted, _content = client.tool(
            "blinder_submit_job",
            {
                "provider": "pbr_maps",
                "task": "generate_pbr",
                "parameters": {"material": "FetchedPBR", "assign_to": "PbrTarget"},
                "inputs": [str(image)],
            },
        )
        status = _wait_status(client, submitted["job_id"])
        assert status.get("state") == "completed", status
        assert status.get("material") == "FetchedPBR", status
        assert status.get("assigned_to") == "PbrTarget", status
        inspected = client.tool(
            "blinder_run_python",
            {"code": INSPECT.format(material="FetchedPBR", target="PbrTarget")},
        )[0]
        assert inspected["ok"] is True, inspected
        live = inspected["result"]
        assert live["principled"], live
        assert live["base_linked"] and live["rough_linked"] and live["metal_linked"] and live["normal_linked"], live
        spaces = {item["label"]: item["colorspace"] for item in live["images"]}
        assert any(space == "sRGB" for label, space in spaces.items() if "Base" in label or "Color" in label), live
        data_spaces = [
            item["colorspace"]
            for item in live["images"]
            if any(token in item["label"] for token in ("Normal", "Rough", "Metal", "AO", "Occlusion", "Height"))
        ]
        assert data_spaces and all(space == "Non-Color" for space in data_spaces), live
        assert live["assigned"] == "FetchedPBR", live
        again = _wait_status(client, submitted["job_id"])
        assert again.get("material") == "FetchedPBR", again
        print(
            f"mcp material {live['material']} assigned {live['assigned']} "
            f"images {len(live['images'])}"
        )
        client.close()
        client = None
    finally:
        if client is not None:
            client.close()
        server.shutdown()

    missing_server, missing_url = start_server("missing")
    client = None
    try:
        os.environ["BLINDER_PBR_MAPS_URL"] = missing_url + "/v1/pbr"
        os.environ["BLINDER_PROVIDER_CACHE"] = cache
        client = _start_client(binary)
        failed_submit = _raw_tool(
            client,
            "blinder_submit_job",
            {
                "provider": "pbr_maps",
                "task": "generate_pbr",
                "parameters": {},
                "inputs": [str(image)],
            },
        )
        failed = _wait_status(client, failed_submit["job_id"])
        assert failed.get("state") == "failed", failed
        assert "normal" in str(failed.get("error", "")), failed
        print("mcp missing maps failed cleanly")
    finally:
        if client is not None:
            client.close()
        missing_server.shutdown()

    client = None
    try:
        os.environ["BLINDER_PBR_MAPS_URL"] = "http://127.0.0.1:1"
        os.environ["BLINDER_PBR_MAPS_TIMEOUT"] = "1"
        os.environ["BLINDER_PROVIDER_CACHE"] = cache
        client = _start_client(binary)
        bad_submit = _raw_tool(
            client,
            "blinder_submit_job",
            {
                "provider": "pbr_maps",
                "task": "generate_pbr",
                "parameters": {},
                "inputs": [str(image)],
            },
        )
        bad = _wait_status(client, bad_submit["job_id"])
        assert bad.get("state") == "failed", bad
        assert bad.get("error"), bad
        print("mcp bad endpoint failed cleanly")
    finally:
        if client is not None:
            client.close()
        shutil.rmtree(cache, ignore_errors=True)
        for key in ENV_KEYS:
            os.environ.pop(key, None)


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("usage: python3 tests/blinder/pbr_maps_provider_test.py /path/to/blinder")
    binary = sys.argv[1]
    test_print_registry()
    with tempfile.TemporaryDirectory(prefix="blinder_pbr_maps_") as tmp_name:
        root = Path(tmp_name)
        image = root / "albedo.png"
        write_png(image)
        test_missing_install(image)
        test_http_maps(image)
        test_missing_maps(image)
        test_bad_endpoint(image)
        test_comfyui(image)
        test_mcp(binary, image)
    print("[PASS] pbr_maps_provider_test")


if __name__ == "__main__":
    main()
