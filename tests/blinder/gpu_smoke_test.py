#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Honest Cycles GPU smoke.

Runs a tiny GPU render only when a device is present and
``BLINDER_DISABLE_GPU`` is unset. Otherwise exits 0 with a skip message.

The agent CMake preset leaves ``WITH_METAL_BACKEND`` OFF because that
viewport graphics backend was removed. Cycles Metal compute is a separate
option (``WITH_CYCLES_DEVICE_METAL``). This smoke never turns the removed
backend back on. If Metal is not compiled into the binary, the skip/report
says so.

Usage:
    python3 tests/blinder/gpu_smoke_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

_DISABLE_GPU_ENV = "BLINDER_DISABLE_GPU"
_PROBE_MARKER = "BLINDER_GPU_SMOKE_PROBE:"
_RENDER_MARKER = "BLINDER_GPU_SMOKE_RENDER:"


def _gpu_disabled_by_env() -> bool:
    return os.environ.get(_DISABLE_GPU_ENV, "").strip().lower() not in ("", "0", "false", "no", "off")


def _blinder_bin(argv: list[str]) -> str | None:
    for arg in reversed(argv[1:]):
        if arg.startswith("-"):
            continue
        path = Path(arg)
        if path.is_file():
            return str(path)
    env_bin = os.environ.get("BLINDER_BIN", "").strip()
    if env_bin and Path(env_bin).is_file():
        return env_bin
    return None


def _run_python(blinder: str, code: str, timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [blinder, "--python-expr", code],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _extract(stdout: str, marker: str) -> dict:
    for line in stdout.splitlines():
        if line.startswith(marker):
            return json.loads(line[len(marker) :])
    raise AssertionError(f"missing {marker} in stdout:\n{stdout}")


def probe(blinder: str) -> dict:
    code = (
        "import json, blinder\n"
        "probe = blinder.probe_render_devices(prefer_gpu=True, apply=False)\n"
        f"print({_PROBE_MARKER!r} + json.dumps(probe))\n"
    )
    proc = _run_python(blinder, code)
    if proc.returncode != 0:
        raise AssertionError(
            f"probe_render_devices failed (rc={proc.returncode})\n"
            f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return _extract(proc.stdout, _PROBE_MARKER)


def render_gpu(blinder: str, output: Path) -> dict:
    code = (
        "import json, blinder\n"
        "probe = blinder.probe_render_devices(prefer_gpu=True, apply=True)\n"
        "cube = blinder.create_cube('GpuSmokeCube')\n"
        "blinder.configure_render(device='GPU', samples=4, resolution=(32, 32))\n"
        f"result = blinder.render_view({str(output)!r}, targets=cube, device='GPU', samples=4, resolution=(32, 32))\n"
        "payload = {\n"
        "  'probe': probe,\n"
        "  'cube': cube.name,\n"
        "  'result': result if isinstance(result, dict) else {'raw': str(result)},\n"
        f"  'output': {str(output)!r},\n"
        "}\n"
        f"print({_RENDER_MARKER!r} + json.dumps(payload))\n"
    )
    proc = _run_python(blinder, code, timeout=300)
    if proc.returncode != 0:
        raise AssertionError(
            f"GPU render failed (rc={proc.returncode})\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
        )
    return _extract(proc.stdout, _RENDER_MARKER)


def skip(message: str) -> int:
    print(f"[SKIP] gpu_smoke_test: {message}")
    return 0


def main() -> int:
    blinder = _blinder_bin(sys.argv)
    if blinder is None:
        return skip("no blinder binary was provided")

    if _gpu_disabled_by_env():
        return skip(f"{_DISABLE_GPU_ENV} is set; Cycles GPU smoke stays on the skip path")

    info = probe(blinder)
    compiled = [str(item) for item in info.get("compiled_backends") or []]
    devices = list(info.get("devices") or [])
    gpu_devices = [item for item in devices if str(item.get("type", "")).upper() != "CPU"]
    metal_compiled = "METAL" in compiled

    print(
        "gpu_smoke probe: "
        f"compiled_backends={compiled} selected={info.get('selected_device')} "
        f"backend={info.get('active_backend')} gpu_devices={len(gpu_devices)}"
    )
    if sys.platform == "darwin" and not metal_compiled:
        print(
            "gpu_smoke note: Cycles Metal is not compiled into this binary. "
            "WITH_METAL_BACKEND remains OFF (removed viewport backend); "
            "this smoke does not re-enable it."
        )

    if not info.get("cycles_available"):
        return skip("Cycles is not available in this build")
    if not gpu_devices or info.get("selected_device") != "GPU":
        reason = "no Cycles GPU device is present"
        if sys.platform == "darwin" and not metal_compiled:
            reason += "; Metal compute is not compiled in"
        return skip(reason)

    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / "gpu_smoke.png"
        payload = render_gpu(blinder, output)
        if not output.is_file() or output.stat().st_size < 32:
            raise AssertionError(f"GPU smoke did not write a render at {output}: {payload}")
        backend = (payload.get("probe") or {}).get("active_backend")
        print(f"[PASS] gpu_smoke_test rendered on {backend} -> {output.name} ({output.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
