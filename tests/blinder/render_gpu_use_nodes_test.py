#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Regression tests for headless Cycles GPU helper, --cycles-device parsing, and use_nodes deprecation cleanup (PR S4).

    python3 tests/blinder/render_gpu_use_nodes_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import warnings
from pathlib import Path


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_s4_host_")
    script_path = os.path.join(tmp, "script.py")
    test_path = str(Path(__file__).resolve())
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(f"""
                import runpy
                import sys
                sys.argv = [{test_path!r}, {binary!r}]
                runpy.run_path(sys.argv[0], run_name="__main__")
            """).lstrip("\n"))
        proc = subprocess.run(
            [binary, "--background", "--python", script_path],
            capture_output=True,
            text=True,
            timeout=300,
        )
        if proc.returncode != 0 or "render_gpu_use_nodes_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        print(proc.stdout, end="" if proc.stdout.endswith("\n") else "\n")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


class _FakeDevice:
    def __init__(self, name: str, dtype: str, use: bool = False) -> None:
        self.name = name
        self.type = dtype
        self.use = use


class _FakeCyclesPrefs:
    def __init__(self, backends: dict[str, list[_FakeDevice]]) -> None:
        self._backends = backends
        self.compute_device_type = "NONE"
        self.devices: list[_FakeDevice] = []
        self.get_devices_calls = 0

    def get_devices(self) -> None:
        self.get_devices_calls += 1
        self.devices = list(self._backends.get(self.compute_device_type, []))


class _FakeAddon:
    def __init__(self, prefs: _FakeCyclesPrefs) -> None:
        self.preferences = prefs


class _FakeCyclesScene:
    def __init__(self) -> None:
        self.device = "CPU"


class _FakeScene:
    def __init__(self) -> None:
        self.cycles = _FakeCyclesScene()


def test_enable_gpu_and_use_nodes() -> None:
    import blinder
    from blinder import api, lighting, qa, render, scene_ir

    blinder.ops.wm.read_factory_settings(use_empty=True)

    # 1. Real headless call: explicit CPU request succeeds
    cpu_res = render.enable_gpu("CPU")
    assert cpu_res["ok"] is True, cpu_res
    assert cpu_res["enabled"] is True, cpu_res
    assert cpu_res["selected_device"] == "CPU", cpu_res
    assert cpu_res["fallback"] is False, cpu_res
    assert blinder.context.scene.cycles.device == "CPU"

    # Real headless call: OPTIX either enables an actual OPTIX GPU or falls back cleanly to CPU
    optix_real = render.enable_gpu("OPTIX", allow_fallback=True)
    assert optix_real["ok"] is True, optix_real
    assert optix_real["selected_device"] in {"GPU", "CPU"}, optix_real
    if optix_real["selected_device"] == "GPU":
        assert optix_real["enabled"] is True
        assert blinder.context.scene.cycles.device == "GPU"
    else:
        assert optix_real["enabled"] is False
        assert optix_real["fallback"] is True
        assert blinder.context.scene.cycles.device == "CPU"

    # Invalid device_type raises ValueError
    try:
        render.enable_gpu("VULKAN")
    except ValueError:
        pass
    else:
        raise AssertionError("invalid device_type must raise ValueError")

    # 2. Mocked GPU preferences: verifies OPTIX, OPTIX+CPU, fallback, and strict allow_fallback=False
    gpu_dev = _FakeDevice("NVIDIA RTX 4090", "OPTIX", use=False)
    cpu_dev = _FakeDevice("AMD Threadripper", "CPU", use=False)
    fake_prefs = _FakeCyclesPrefs(
        {
            "OPTIX": [gpu_dev, cpu_dev],
            "NONE": [cpu_dev],
        }
    )
    fake_scene = _FakeScene()

    orig_addons = blinder.context.preferences.addons
    orig_disable_env = os.environ.pop("BLINDER_DISABLE_GPU", None)

    class _FakeAddonsDict(dict):
        pass

    orig_blinder = render.blinder

    class _MockCtx:
        class preferences:
            addons = _FakeAddonsDict({"cycles": _FakeAddon(fake_prefs)})

        scene = fake_scene

    class _MockApp:
        class build_options:
            cycles = True

    class _MockBlinder:
        context = _MockCtx()
        app = _MockApp()

    try:
        render.blinder = _MockBlinder
        res = render.enable_gpu("OPTIX", scene=fake_scene)
        assert res["ok"] is True and res["enabled"] is True, res
        assert res["selected_device"] == "GPU", res
        assert res["active_backend"] == "OPTIX", res
        assert res["fallback"] is False, res
        assert fake_prefs.compute_device_type == "OPTIX"
        assert fake_prefs.get_devices_calls >= 1
        assert gpu_dev.use is True and cpu_dev.use is False
        assert fake_scene.cycles.device == "GPU"

        # Hybrid OPTIX+CPU enables both GPU and CPU
        res_hybrid = render.enable_gpu("OPTIX+CPU", scene=fake_scene)
        assert res_hybrid["ok"] is True and res_hybrid["enabled"] is True, res_hybrid
        assert res_hybrid["hybrid_cpu"] is True, res_hybrid
        assert gpu_dev.use is True and cpu_dev.use is True
        assert fake_scene.cycles.device == "GPU"

        # Strict allow_fallback=False with no matching GPU devices reports enabled=False, ok=False
        empty_prefs = _FakeCyclesPrefs({"NONE": [cpu_dev]})
        _MockCtx.preferences.addons = _FakeAddonsDict({"cycles": _FakeAddon(empty_prefs)})
        res_strict = render.enable_gpu("OPTIX", allow_fallback=False, scene=fake_scene)
        assert res_strict["ok"] is False and res_strict["enabled"] is False, res_strict
        assert res_strict["fallback"] is False and res_strict["selected_device"] == "CPU", res_strict
        assert fake_scene.cycles.device == "CPU"
    finally:
        render.blinder = orig_blinder
        if orig_disable_env is not None:
            os.environ["BLINDER_DISABLE_GPU"] = orig_disable_env

    # 3. Cycles addon engine._parse_command_line supports --cycles-device both before and after "--"
    import importlib.util

    engine_path = Path(__file__).resolve().parents[2] / "intern" / "cycles" / "blender" / "addon" / "engine.py"
    spec = importlib.util.spec_from_file_location("_test_cycles_engine", str(engine_path))
    assert spec is not None and spec.loader is not None
    engine_mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(engine_mod)

    orig_argv = list(sys.argv)
    try:
        for test_argv in (
            ["blinder", "-b", "--cycles-device", "CPU"],
            ["blinder", "-b", "--", "--cycles-device", "CPU"],
        ):
            sys.argv = test_argv
            engine_mod._parse_command_line()
            assert blinder.context.scene.cycles.device == "CPU"
    finally:
        sys.argv = orig_argv

    # 4. Verify zero Material.use_nodes / World.use_nodes DeprecationWarnings in cleaned modules
    blinder.ops.wm.read_factory_settings(use_empty=True)
    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", DeprecationWarning)
        blinder.ops.mesh.primitive_cube_add(size=1.0)
        cube = blinder.context.active_object
        mat = api.create_pbr_material("CleanMat", base_color=(0.5, 0.2, 0.2, 1.0))
        api.assign_material(cube, mat)
        lighting.setup_lighting(preset="studio_three_point")
        scene_ir.extract_scene_ir()
        qa.validate_asset()
        use_nodes_warnings = [
            str(w.message) for w in caught if "use_nodes" in str(w.message)
        ]
    assert not use_nodes_warnings, f"unexpected use_nodes DeprecationWarnings: {use_nodes_warnings}"

    # 5. Static source check: no cleaned module under scripts/modules/blinder/ assigns or reads .use_nodes
    import re

    blinder_mod_root = Path(__file__).resolve().parents[2] / "scripts" / "modules" / "blinder"
    allowed_skip = {"groom.py", "groom_undercoat.py", "hair_shader.py"}
    offenders: list[str] = []
    for py_file in sorted(blinder_mod_root.rglob("*.py")):
        rel = py_file.relative_to(blinder_mod_root).as_posix()
        if rel in allowed_skip:
            continue
        text = py_file.read_text(encoding="utf-8")
        if re.search(r"\.use_nodes\b", text):
            offenders.append(rel)
    assert not offenders, f"unexpected .use_nodes references remain in: {offenders}"


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("render_gpu_use_nodes_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        return 0
    test_enable_gpu_and_use_nodes()
    print("render_gpu_use_nodes_test: enable_gpu, --cycles-device parsing, and use_nodes cleanup passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"render_gpu_use_nodes_test FAILED: {exc}", file=sys.stderr)
        raise
