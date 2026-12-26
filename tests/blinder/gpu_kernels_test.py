#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""GPU kernels are compiled or packaged into the install tree.

A CPU runner has no GPU, so the probe still selects CPU. The compiled backend
list and the shipped kernel files are what CI can prove.

Usage:
    python3 tests/blinder/gpu_kernels_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path
from typing import Any


KERNEL_FILES = (
    "kernel_sm_120.cubin.zst",
    "kernel_compute_75.ptx.zst",
    "kernel_optix.ptx.zst",
    "kernel_optix_mnee.ptx.zst",
    "kernel_optix_shader_raytrace.ptx.zst",
)
METAL_KERNEL_SOURCE = "scripts/addons_core/cycles/source/kernel/device/metal/kernel.metal"


class McpClient:
    def __init__(self, blinder_bin: str) -> None:
        self.proc = subprocess.Popen(
            [blinder_bin, "-c", "mcp", "--default-timeout", "180"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._id = 0

    def call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        self._id += 1
        req: dict[str, Any] = {"jsonrpc": "2.0", "id": self._id, "method": method}
        if params is not None:
            req["params"] = params
        assert self.proc.stdin is not None and self.proc.stdout is not None
        self.proc.stdin.write(json.dumps(req) + "\n")
        self.proc.stdin.flush()
        line = self.proc.stdout.readline()
        if not line:
            stderr = self.proc.stderr.read() if self.proc.stderr else ""
            raise AssertionError(f"EOF waiting for {method}. STDERR:\n{stderr}")
        resp = json.loads(line)
        assert resp.get("id") == self._id, resp
        return resp

    def notify(self, method: str) -> None:
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps({"jsonrpc": "2.0", "method": method}) + "\n")
        self.proc.stdin.flush()

    def tool(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        resp = self.call("tools/call", {"name": name, "arguments": arguments or {}})
        assert "result" in resp, resp
        res = resp["result"]
        payload = json.loads(res["content"][0]["text"])
        assert res["isError"] is False, payload
        return payload

    def close(self) -> None:
        if self.proc.poll() is None:
            try:
                if self.proc.stdin is not None and not self.proc.stdin.closed:
                    self.proc.stdin.close()
                self.proc.wait(timeout=15)
            except Exception:
                self.proc.kill()
                self.proc.wait(timeout=10)


def _cycles_lib(blinder_bin: str) -> Path:
    root = Path(blinder_bin).resolve().parent
    matches = sorted(path for path in root.rglob("scripts/addons_core/cycles/lib") if path.is_dir())
    if len(matches) != 1:
        raise AssertionError(f"expected one Cycles lib directory under {root}, found {matches}")
    return matches[0]


def _metal_kernel_source(blinder_bin: str) -> Path:
    root = Path(blinder_bin).resolve().parent
    matches = sorted(path for path in root.rglob(METAL_KERNEL_SOURCE) if path.is_file())
    if len(matches) != 1:
        raise AssertionError(f"expected one Metal kernel source under {root}, found {matches}")
    return matches[0]


def test_cuda_optix_kernels(blinder_bin: str) -> None:
    client = McpClient(blinder_bin)
    try:
        init = client.call(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "gpu-kernels", "version": "1.0"},
            },
        )
        assert "result" in init, init
        client.notify("notifications/initialized")
        probe = client.tool("blinder_render_probe", {"prefer_gpu": True, "apply": False})
    finally:
        client.close()

    is_darwin = sys.platform == "darwin"
    expected_backends = ["METAL"] if is_darwin else ["OPTIX", "CUDA"]
    assert probe["cycles_available"] is True, probe
    for device in probe["devices"]:
        assert isinstance(device.get("meets_driver_requirement"), bool), device
    gpu_devices = [device for device in probe["devices"] if device["type"] != "CPU"]
    gpu_backends = list(dict.fromkeys(device["backend"] for device in gpu_devices))
    # compiled_backends lists backends that currently expose a GPU, not merely
    # backends whose compute_device_type enum accepted the name.
    assert probe["compiled_backends"] == gpu_backends, (probe["compiled_backends"], gpu_backends)
    if gpu_devices:
        assert probe["selected_device"] == "GPU" and probe["cpu_fallback"] is False, probe
        assert set(probe["compiled_backends"]) <= set(expected_backends), probe["compiled_backends"]
    else:
        assert probe["selected_device"] == "CPU" and probe["cpu_fallback"] is True, probe
        assert probe["compiled_backends"] == [], probe["compiled_backends"]

    if is_darwin:
        kernel_location = _metal_kernel_source(blinder_bin)
        assert kernel_location.stat().st_size > 0, f"empty Metal kernel source: {kernel_location}"
    else:
        kernel_location = _cycles_lib(blinder_bin)
        missing = [
            name
            for name in KERNEL_FILES
            if not (kernel_location / name).is_file() or (kernel_location / name).stat().st_size <= 0
        ]
        assert not missing, f"missing kernels in {kernel_location}: {missing}"
    install_root = Path(blinder_bin).resolve().parent
    leaked = sorted(path for path in install_root.rglob("optix.h") if path.is_file())
    assert not leaked, f"OptiX SDK headers were installed: {leaked}"
    print(f"[PASS] test_cuda_optix_kernels: backends {probe['compiled_backends']} kernels {kernel_location}")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder")
    args = parser.parse_args()
    test_cuda_optix_kernels(args.blinder)


if __name__ == "__main__":
    main()
