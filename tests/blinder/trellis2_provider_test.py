#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""TRELLIS.2 provider adapter in stub mode, plus GLB import.

The stub never loads TRELLIS.2 weights and does not import torch.

Usage:
    python3 tests/blinder/trellis2_provider_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tempfile
import textwrap
import zlib
from pathlib import Path

from agent_e2e_test import McpClient

REPO = Path(__file__).resolve().parents[2]
ADAPTER = REPO / "scripts/blinder_agent_kit/providers/trellis2.py"
ENV_KEYS = (
    "BLINDER_TRELLIS2_DIR",
    "BLINDER_TRELLIS2_PYTHON",
    "BLINDER_TRELLIS2_MODEL",
    "BLINDER_TRELLIS2_DEVICE",
    "BLINDER_TRELLIS2_STUB",
    "BLINDER_PROVIDER_CACHE",
)


def write_png(path: Path) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = zlib.compress(b"\x00\xff\x00\x00")
    ihdr = struct.pack(">IIBBBBB", 1, 1, 8, 2, 0, 0, 0)
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", raw) + chunk(b"IEND", b""))


def dropped_env() -> dict[str, str]:
    env = os.environ.copy()
    for key in list(env):
        if key.startswith("BLINDER_TRELLIS2") or key == "BLINDER_PROVIDER_CACHE":
            del env[key]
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
    payload = {
        "version": 1,
        "provider": "trellis2",
        "provider_version": "1.0.0",
        "task": "generate_mesh",
        "parameters": parameters,
        "inputs": [{"path": str(path.resolve()), "sha256": "abc"} for path in inputs],
    }
    (directory / "request.json").write_text(json.dumps(payload), encoding="utf-8")


def test_print_registry() -> None:
    env = dropped_env()
    with tempfile.TemporaryDirectory() as tmp_name:
        tmp = Path(tmp_name)
        printed = run_adapter(["--print-registry"], cwd=tmp, env=env)
        assert printed.returncode == 0, printed.stderr
        document = json.loads(printed.stdout)
        provider = document["providers"]["trellis2"]
        assert "generate_mesh" in provider["tasks"]
        assert provider["outputs"] == ["mesh"]
        assert provider["parameters"]["properties"]["import_mesh"]["default"] is True
        stub_env = dict(env)
        stub_env["BLINDER_TRELLIS2_STUB"] = "1"
        stub_printed = run_adapter(["--print-registry"], cwd=tmp, env=stub_env)
        assert stub_printed.returncode == 0, stub_printed.stderr
        stub_provider = json.loads(stub_printed.stdout)["providers"]["trellis2"]
        assert stub_provider["outputs"] == ["mesh"]
        print("registry provider trellis2 output mesh")


def test_missing_install(image: Path) -> None:
    env = dropped_env()
    with tempfile.TemporaryDirectory() as tmp_name:
        job = Path(tmp_name)
        write_request(job, parameters={}, inputs=[image])
        failed = run_adapter([], cwd=job, env=env)
        assert failed.returncode != 0
        error = json.loads((job / "error.json").read_text(encoding="utf-8"))["error"]
        assert "BLINDER_TRELLIS2_DIR" in error and "BLINDER_TRELLIS2_PYTHON" in error
        print("missing install wrote error.json")


def generate_stub(image: Path, job: Path) -> Path:
    env = dropped_env()
    env["BLINDER_TRELLIS2_STUB"] = "1"
    write_request(job, parameters={"seed": 7, "import_mesh": True}, inputs=[image])
    ran = run_adapter([], cwd=job, env=env)
    assert ran.returncode == 0, ran.stderr
    result = json.loads((job / "result.json").read_text(encoding="utf-8"))
    assert result["artifacts"] == [{"type": "mesh", "path": "output.glb"}]
    mesh = job / "output.glb"
    assert mesh.read_bytes().startswith(b"glTF")
    assert "output_paths" not in result["metadata"]
    assert result["metadata"]["seed"] == 7
    assert result["metadata"]["import_mesh"] is True
    print(f"stub wrote {mesh} bytes {mesh.stat().st_size}")
    return mesh


def inspect_import(binary: str, mesh: Path) -> dict:
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        imported = client.tool(
            "blinder_run_python",
            {
                "code": textwrap.dedent(
                    f"""
                    import blinder
                    from blinder.api import import_asset
                    objects = import_asset({str(mesh)!r}, generator="trellis2")
                    meshes = [obj for obj in objects if obj.type == "MESH"]
                    assert meshes, objects
                    obj = meshes[0]
                    mesh = obj.data
                    material = mesh.materials[0] if mesh.materials else None
                    image_texture = False
                    alpha = None
                    image_alpha = None
                    principled = None
                    if material is not None and material.node_tree is not None:
                        for node in material.node_tree.nodes:
                            if node.type == "TEX_IMAGE" and node.image is not None:
                                image_texture = True
                                pixels = list(node.image.pixels)
                                if pixels:
                                    sample = min(pixels[3::4])
                                    image_alpha = sample if image_alpha is None else min(image_alpha, sample)
                            if node.type == "BSDF_PRINCIPLED":
                                principled = node
                    if principled is not None:
                        alpha_socket = principled.inputs["Alpha"]
                        alpha = float(alpha_socket.default_value)
                        if alpha_socket.is_linked and image_alpha is not None:
                            alpha = min(alpha, float(image_alpha))
                    if (alpha is None or alpha >= 1) and image_alpha is not None:
                        alpha = float(image_alpha)
                    if material is not None and alpha is None:
                        alpha = float(material.diffuse_color[3])
                    result = {{
                        "name": obj.name,
                        "generator": obj.get("blinder_generator"),
                        "material": material.name if material is not None else "",
                        "image_texture": image_texture,
                        "alpha": alpha,
                        "clay": material.name == "Direct3DClay" if material is not None else False,
                    }}
                    """
                )
            },
        )[0]
        assert imported["ok"] is True, imported
        return imported["result"]
    finally:
        client.close()


def auto_import(binary: str, image: Path) -> dict:
    """Submit a stub job and import it on the first completed status."""
    os.environ["BLINDER_TRELLIS2_STUB"] = "1"
    client = McpClient(binary)
    try:
        client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
        catalog, _content = client.tool("blinder_providers", {})
        names = catalog.get("providers") or catalog
        assert "trellis2" in json.dumps(names), catalog
        submitted, _content = client.tool(
            "blinder_submit_job",
            {
                "provider": "trellis2",
                "task": "generate_mesh",
                "parameters": {"seed": 3, "import_mesh": True},
                "inputs": [str(image)],
            },
        )
        job_id = submitted["job_id"]
        status = {}
        for _ in range(40):
            status, _content = client.tool("blinder_job_status", {"job_id": job_id})
            if status.get("state") in {"completed", "failed", "cancelled"}:
                break
            import time
            time.sleep(0.25)
        assert status.get("state") == "completed", status
        imported = status.get("imported_objects") or []
        assert imported, status
        name = imported[0]["name"] if isinstance(imported[0], dict) else imported[0]
        inspected, _content = client.tool(
            "blinder_run_python",
            {
                "code": textwrap.dedent(
                    f"""
                    import blinder
                    obj = blinder.data.objects[{name!r}]
                    material = obj.data.materials[0] if obj.data.materials else None
                    image_texture = False
                    alpha = None
                    image_alpha = None
                    principled = None
                    if material is not None and material.node_tree is not None:
                        for node in material.node_tree.nodes:
                            if node.type == "TEX_IMAGE" and node.image is not None:
                                image_texture = True
                                pixels = list(node.image.pixels)
                                if pixels:
                                    image_alpha = min(pixels[3::4])
                            if node.type == "BSDF_PRINCIPLED":
                                principled = node
                    if principled is not None:
                        alpha_socket = principled.inputs["Alpha"]
                        alpha = float(alpha_socket.default_value)
                        if alpha_socket.is_linked and image_alpha is not None:
                            alpha = min(alpha, float(image_alpha))
                    if (alpha is None or alpha >= 1) and image_alpha is not None:
                        alpha = float(image_alpha)
                    result = {{
                        "name": obj.name,
                        "generator": obj.get("blinder_generator"),
                        "material": material.name if material is not None else "",
                        "image_texture": image_texture,
                        "alpha": alpha,
                        "clay": material.name == "Direct3DClay" if material is not None else False,
                    }}
                    """
                )
            },
        )
        assert inspected["ok"] is True, inspected
        again, _content = client.tool("blinder_job_status", {"job_id": job_id})
        assert again.get("imported_objects") == imported, again
        return inspected["result"]
    finally:
        client.close()


def main() -> None:
    if len(sys.argv) < 2:
        raise SystemExit("usage: python3 tests/blinder/trellis2_provider_test.py /path/to/blinder")
    binary = sys.argv[1]
    test_print_registry()
    with tempfile.TemporaryDirectory(prefix="blinder_trellis2_") as tmp_name:
        root = Path(tmp_name)
        image = root / "front.png"
        write_png(image)
        test_missing_install(image)
        job = root / "job"
        job.mkdir()
        mesh = generate_stub(image, job)
        live = inspect_import(binary, mesh)
        assert live["generator"] == "trellis2", live
        assert live["material"], live
        assert live["image_texture"] is True, live
        assert live["clay"] is False, live
        assert isinstance(live["alpha"], (int, float)) and live["alpha"] < 1, live
        print(
            f"imported {live['name']} material {live['material']} "
            f"texture {live['image_texture']} alpha {live['alpha']}"
        )
        auto = auto_import(binary, image)
        assert auto["generator"] == "trellis2", auto
        assert auto["material"], auto
        assert auto["image_texture"] is True, auto
        assert auto["clay"] is False, auto
        assert isinstance(auto["alpha"], (int, float)) and auto["alpha"] < 1, auto
        print(
            f"auto-imported {auto['name']} material {auto['material']} "
            f"texture {auto['image_texture']} alpha {auto['alpha']}"
        )
    print("[PASS] trellis2_provider_test")


if __name__ == "__main__":
    main()
