#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Unit checks for relocatable packaging dependency classification.

Does not launch Blinder. Extra arguments (the release workflow passes the
packaged binary) are ignored.
"""

from __future__ import annotations

import importlib.util
import json
import os
import shlex
import subprocess
import tempfile
from pathlib import Path


def _load_packager():
    path = Path(__file__).resolve().parents[2] / "build_files" / "blinder" / "package_release.py"
    spec = importlib.util.spec_from_file_location("package_release", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_WORLD_HDRIS = (
    "city",
    "courtyard",
    "forest",
    "interior",
    "night",
    "studio",
    "sunrise",
    "sunset",
)
_STUDIO_LIGHTS = ("basic", "outdoor", "paint", "rim", "studio")
_EXR_MAGIC = b"\x76\x2f\x31\x01"


def _write_studiolights(lights: Path) -> None:
    world = lights / "world"
    matcap = lights / "matcap"
    studio = lights / "studio"
    world.mkdir(parents=True, exist_ok=True)
    matcap.mkdir(parents=True, exist_ok=True)
    studio.mkdir(parents=True, exist_ok=True)
    for name in _WORLD_HDRIS:
        (world / f"{name}.exr").write_bytes(_EXR_MAGIC + b"world")
    (world / "license.txt").write_text("world license\n", encoding="utf-8")
    (matcap / "clay_studio.exr").write_bytes(_EXR_MAGIC + b"matcap")
    (matcap / "license.txt").write_text("matcap license\n", encoding="utf-8")
    for name in _STUDIO_LIGHTS:
        (studio / f"{name}.sl").write_bytes(b"light")


def _mcp_json(text: str, start_marker: str, end_marker: str) -> dict:
    chunk = text.split(start_marker, 1)[1].split(end_marker, 1)[0]
    value, _end = json.JSONDecoder().raw_decode(chunk, chunk.index("{"))
    return value


def _check_connection_docs(pkg) -> None:
    """Printed MCP config survives a path with spaces and matches the written docs."""
    skill_path = Path(__file__).resolve().parents[2] / "scripts" / "blinder_agent_kit" / "SKILL.md"
    skill = skill_path.read_text(encoding="utf-8")
    for stale in ("57 tools", "Blender runtime", "Blender 5.3", "headless Blender"):
        assert stale not in skill, stale
    for required in (
        "blinder_discover",
        "blinder_invoke",
        "inputSchema",
        "blinder_run_python",
        "Use `blinder`, not `bpy`",
        "`Vector`, `Matrix`, `Euler`, `Quaternion`",
        "`numpy` scalars or arrays",
        "plain Python `float`, `int`, or `list`",
        "expected_revision",
        "sigma_xyz",
        "sigma_focal_px",
        "blinder_generate_surface",
        "blinder_providers",
        "BLINDER_PROVIDERS",
        "blinder_plan_delivery",
        "blinder_publish_asset",
        "blinder_verify_runtime",
        "blinder_analyze_world_path",
        "budget_errors",
        "cache_scope",
    ):
        assert required in skill, required

    skill_config = _mcp_json(skill, "```json", "```")
    skill_args = skill_config["mcpServers"]["blinder"]["args"]
    assert skill_args == [
        "-c",
        "mcp",
        "--compact",
        "--no-python",
        "--default-timeout",
        "60",
        "--max-objects",
        "5000",
    ]
    trusted = (
        "For a trusted agent, remove `--no-python` to allow arbitrary Python in the same process as the scene. "
        "In compact mode call `blinder_run_python` directly, not through `blinder_invoke`."
    )
    assert trusted in skill

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        spaced = root / "Blinder Release"
        spaced.mkdir()
        pkg._write_bundle_docs(
            spaced, "0.0.0-test", "linux-x64", include_agent_kit=True, include_client_sdk=True
        )
        install = (spaced / "INSTALL.md").read_text(encoding="utf-8")
        script_text = (spaced / "print-mcp-config.sh").read_text(encoding="utf-8")
        for stale in ("57 tools", "Blender runtime", "Blender 5.3", "headless Blender"):
            assert stale not in install, stale
            assert stale not in script_text, stale
        assert trusted in install and trusted in script_text
        assert "libopengl0 libxt6t64" in install
        assert "## 4. Blinder Agent Kit" in install
        assert "agent-kit/SKILL.md" in install
        assert "blinder_discover" in install
        assert "## 5. Python Client SDK" in install
        assert 'command": "$BIN"' in script_text

        install_config = _mcp_json(install, "### Cursor", "### Claude Code")
        assert install_config["mcpServers"]["blinder"]["command"] == "/ABS/PATH/TO/blinder"
        assert install_config["mcpServers"]["blinder"]["args"] == skill_args
        install_claude_body = install.split("### Claude Code", 1)[1].split("```", 2)[1].split("\n", 1)[1]
        install_claude = shlex.split(install_claude_body)
        assert install_claude == ["claude", "mcp", "add", "blinder", "--", "/ABS/PATH/TO/blinder", *skill_args]
        assert f'command = "/ABS/PATH/TO/blinder"\nargs = {json.dumps(skill_args)}' in install

        script = spaced / "print-mcp-config.sh"
        assert os.access(script, os.X_OK)
        proc = subprocess.run(["sh", str(script)], check=True, capture_output=True, text=True)
        printed = proc.stdout
        assert trusted in printed
        binary = str(spaced / "blinder")
        assert " " in binary
        printed_config = _mcp_json(printed, "=== Cursor", "=== Claude Code ===")
        assert printed_config["mcpServers"]["blinder"]["command"] == binary
        assert printed_config["mcpServers"]["blinder"]["args"] == skill_args
        printed_claude = shlex.split(printed.split("=== Claude Code ===", 1)[1].split("=== Codex", 1)[0])
        assert printed_claude == ["claude", "mcp", "add", "blinder", "--", binary, *skill_args]
        assert f'command = "{binary}"\nargs = {json.dumps(skill_args)}' in printed

        plain = root / "plain"
        plain.mkdir()
        pkg._write_bundle_docs(plain, "0.0.0-test", "linux-x64", include_client_sdk=True)
        plain_install = (plain / "INSTALL.md").read_text(encoding="utf-8")
        assert "## 4. Blinder Agent Kit" not in plain_install
        assert "## 4. Python Client SDK" in plain_install
        assert _mcp_json(plain_install, "### Cursor", "### Claude Code")["mcpServers"]["blinder"]["args"] == skill_args
        assert pkg._agent_kit_install_section(False) == ""


def main() -> int:
    pkg = _load_packager()
    pkg._SKIPPED_HOST_LIBS.clear()

    cuda_plugin = Path("libOpenImageDenoise_device_cuda.so.2.5.0")
    usd = Path("libusd_ms.so")
    sycl = Path("libsycl.so.8")

    assert pkg._is_linux_system_lib("libcuda.so.1")
    assert pkg._is_linux_system_lib("libamdhip64.so.6")
    assert pkg._is_linux_system_lib("libOpenCL.so.1")
    assert pkg._is_linux_system_lib("libOpenGL.so.0")
    assert pkg._is_linux_system_lib("libze_loader.so.1")
    assert not pkg._is_linux_system_lib("libopenvdb.so.11.0")
    assert not pkg._is_linux_system_lib("libsvml.so")
    assert pkg._is_host_driver_lib("libcuda.dylib")
    assert pkg._is_host_driver_lib("@rpath/libamdhip64.dylib")
    assert not pkg._is_host_driver_lib("libcudart.dylib")
    assert pkg._is_optional_gpu_plugin(cuda_plugin)
    assert pkg._is_optional_gpu_plugin(sycl)
    assert not pkg._is_optional_gpu_plugin(Path("libOpenImageDenoise_core.so.2.5.0"))
    assert not pkg._is_optional_gpu_plugin(Path("libOpenImageDenoise_device_cpu.so.2.5.0"))

    skipped = pkg._parse_ldd_output(
        "\tlibcuda.so.1 => not found\n"
        "\tlibOpenImageDenoise_core.so.2 => /bin/ls (0x1)\n"
        "\tlibamdhip64.so.6 => not found\n",
        cuda_plugin,
    )
    assert skipped == [("libOpenImageDenoise_core.so.2", Path("/bin/ls"))]

    sycl_skipped = pkg._parse_ldd_output("\tlibsvml.so => not found\n", sycl)
    assert sycl_skipped == []

    try:
        pkg._parse_ldd_output("\tlibopenvdb.so.11.0 => not found\n", usd)
    except RuntimeError as exc:
        assert "libopenvdb.so.11.0" in str(exc)
    else:
        raise AssertionError("missing libopenvdb on libusd_ms must fail packaging")

    try:
        pkg._parse_ldd_output("\tlibsvml.so => not found\n", usd)
    except RuntimeError as exc:
        assert "libsvml.so" in str(exc)
    else:
        raise AssertionError("missing libsvml on a required library must fail packaging")

    assert pkg._resolve_macos_dep(
        "@rpath/libcuda.dylib",
        cuda_plugin,
        Path("/tmp/blinder"),
        [],
        [],
        {},
    ) is None
    try:
        pkg._resolve_macos_dep(
            "@rpath/libopenvdb.dylib",
            usd,
            Path("/tmp/blinder"),
            [],
            [],
            {},
        )
    except RuntimeError as exc:
        assert "libopenvdb.dylib" in str(exc)
    else:
        raise AssertionError("missing macOS libopenvdb must fail packaging")

    omppool = Path(
        "/bundle/resources/python/lib/python3.13/site-packages/"
        "numba/np/ufunc/omppool.cpython-313-darwin.so"
    )
    assert pkg._resolve_macos_dep(
        "@rpath/libomp.dylib",
        omppool,
        Path("/tmp/blinder"),
        [],
        [],
        {},
    ) is None
    with tempfile.TemporaryDirectory() as tmp:
        libomp = Path(tmp) / "libomp.dylib"
        libomp.write_bytes(b"omp")
        assert pkg._resolve_macos_dep(
            "@rpath/libomp.dylib",
            omppool,
            Path("/tmp/blinder"),
            [],
            [Path(tmp)],
            {},
        ) == libomp
    try:
        pkg._resolve_macos_dep(
            "@rpath/libomp.dylib",
            usd,
            Path("/tmp/blinder"),
            [],
            [],
            {},
        )
    except RuntimeError as exc:
        assert "libomp.dylib" in str(exc)
    else:
        raise AssertionError("missing macOS libomp on a required library must fail packaging")
    try:
        pkg._resolve_macos_dep(
            "@rpath/libopenvdb.dylib",
            omppool,
            Path("/tmp/blinder"),
            [],
            [],
            {},
        )
    except RuntimeError as exc:
        assert "libopenvdb.dylib" in str(exc)
    else:
        raise AssertionError("missing macOS libopenvdb on numba omppool must fail packaging")

    message_so = Path(
        "install_agent/resources/python/lib/python3.13/site-packages/google/_upb/_message.abi3.so"
    )
    otool_d_universal = (
        f"{message_so} (architecture x86_64):\n"
        "bazel-out/k8-opt-ST-9e73343f3d22/bin/python/lib_message_binary.so\n"
        f"{message_so} (architecture arm64):\n"
        "bazel-out/k8-opt-ST-d581c5370a66/bin/python/lib_message_binary.so\n"
    )
    otool_l_universal = (
        f"{message_so} (architecture x86_64):\n"
        "\tbazel-out/k8-opt-ST-9e73343f3d22/bin/python/lib_message_binary.so "
        "(compatibility version 0.0.0, current version 0.0.0)\n"
        "\t/usr/lib/libc++.1.dylib (compatibility version 1.0.0, current version 1300.23.0)\n"
        "\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1311.100.3)\n"
        "\t/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation "
        "(compatibility version 150.0.0, current version 1858.112.0)\n"
        f"{message_so} (architecture arm64):\n"
        "\tbazel-out/k8-opt-ST-d581c5370a66/bin/python/lib_message_binary.so "
        "(compatibility version 0.0.0, current version 0.0.0)\n"
        "\t/usr/lib/libc++.1.dylib (compatibility version 1.0.0, current version 1300.23.0)\n"
        "\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1311.100.3)\n"
        "\t/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation "
        "(compatibility version 150.0.0, current version 1858.112.0)\n"
    )
    otool_load_universal = (
        f"{message_so} (architecture x86_64):\n"
        "Load command 12\n"
        "          cmd LC_RPATH\n"
        "      cmdsize 48\n"
        "         path @loader_path/x86 (offset 12)\n"
        f"{message_so} (architecture arm64):\n"
        "Load command 12\n"
        "          cmd LC_RPATH\n"
        "      cmdsize 48\n"
        "         path @loader_path/arm (offset 12)\n"
    )
    gcc_dylib = Path("scipy/.dylibs/libgcc_s.1.1.dylib")
    otool_d_one_arch = (
        f"{gcc_dylib} (architecture arm64):\n"
        "@rpath/libgcc_s.1.1.dylib\n"
    )
    otool_l_one_arch = (
        f"{gcc_dylib} (architecture arm64):\n"
        "\t@rpath/libgcc_s.1.1.dylib (compatibility version 1.0.0, current version 1.1.0)\n"
        "\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1311.100.3)\n"
    )
    otool_load_one_arch = (
        f"{gcc_dylib} (architecture arm64):\n"
        "Load command 8\n"
        "          cmd LC_RPATH\n"
        "      cmdsize 32\n"
        "         path @loader_path (offset 12)\n"
    )
    otool_d_single = (
        "/bundle/lib/libusd_ms.dylib:\n"
        "@rpath/libusd_ms.dylib\n"
    )
    otool_l_single = (
        "/bundle/lib/libusd_ms.dylib:\n"
        "\t@rpath/libusd_ms.dylib (compatibility version 0.0.0, current version 0.0.0)\n"
        "\t/usr/lib/libSystem.B.dylib (compatibility version 1.0.0, current version 1311.100.3)\n"
        "\t@rpath/libopenvdb.dylib (compatibility version 11.0.0, current version 11.0.0)\n"
    )
    otool_load_single = (
        "/bundle/lib/libusd_ms.dylib:\n"
        "Load command 8\n"
        "          cmd LC_RPATH\n"
        "      cmdsize 32\n"
        "         path @loader_path (offset 12)\n"
    )
    system_libs = [
        "/usr/lib/libc++.1.dylib",
        "/usr/lib/libSystem.B.dylib",
        "/System/Library/Frameworks/CoreFoundation.framework/Versions/A/CoreFoundation",
    ]

    class _FakeProc:
        def __init__(self, stdout: str) -> None:
            self.stdout = stdout

    saved_run = pkg._run

    def _install_otool(outputs: dict[str, str]) -> None:
        def _fake_run(cmd, *, env=None, check=True):
            return _FakeProc(outputs[cmd[1]])

        pkg._run = _fake_run

    try:
        _install_otool({"-D": otool_d_universal, "-L": otool_l_universal, "-l": otool_load_universal})
        assert pkg._macos_otool_id(message_so, arch="arm64") == (
            "bazel-out/k8-opt-ST-d581c5370a66/bin/python/lib_message_binary.so"
        )
        assert pkg._macos_otool_deps(message_so, arch="arm64") == system_libs
        assert pkg._macos_otool_rpaths(message_so, arch="arm64") == ["@loader_path/arm"]
        assert pkg._macos_otool_id(message_so, arch="x86_64") == (
            "bazel-out/k8-opt-ST-9e73343f3d22/bin/python/lib_message_binary.so"
        )
        assert pkg._macos_otool_deps(message_so, arch="x86_64") == system_libs
        assert pkg._macos_otool_rpaths(message_so, arch="x86_64") == ["@loader_path/x86"]
        assert pkg._macos_otool_id(message_so, arch="ppc") == (
            "bazel-out/k8-opt-ST-9e73343f3d22/bin/python/lib_message_binary.so"
        )
        assert pkg._macos_otool_deps(message_so, arch="ppc") == system_libs
        assert pkg._macos_otool_rpaths(message_so, arch="ppc") == ["@loader_path/x86"]

        _install_otool({"-D": otool_d_one_arch, "-L": otool_l_one_arch, "-l": otool_load_one_arch})
        assert pkg._macos_otool_id(gcc_dylib, arch="arm64") == "@rpath/libgcc_s.1.1.dylib"
        assert pkg._macos_otool_deps(gcc_dylib, arch="arm64") == ["/usr/lib/libSystem.B.dylib"]
        assert pkg._macos_otool_rpaths(gcc_dylib, arch="arm64") == ["@loader_path"]
        assert pkg._macos_otool_id(gcc_dylib, arch="x86_64") == "@rpath/libgcc_s.1.1.dylib"
        assert pkg._macos_otool_deps(gcc_dylib, arch="x86_64") == ["/usr/lib/libSystem.B.dylib"]

        _install_otool({"-D": otool_d_single, "-L": otool_l_single, "-l": otool_load_single})
        assert pkg._macos_otool_id(Path("/bundle/lib/libusd_ms.dylib")) == "@rpath/libusd_ms.dylib"
        assert pkg._macos_otool_deps(Path("/bundle/lib/libusd_ms.dylib")) == [
            "/usr/lib/libSystem.B.dylib",
            "@rpath/libopenvdb.dylib",
        ]
        assert pkg._macos_otool_rpaths(Path("/bundle/lib/libusd_ms.dylib")) == ["@loader_path"]

        _install_otool({"-D": "", "-L": "", "-l": ""})
        assert pkg._macos_otool_id(message_so) is None
        assert pkg._macos_otool_deps(message_so) == []
        assert pkg._macos_otool_rpaths(message_so) == []
        _install_otool({"-D": f"{message_so}:\n", "-L": f"{message_so}:\n", "-l": f"{message_so}:\n"})
        assert pkg._macos_otool_id(message_so) is None
        assert pkg._macos_otool_deps(message_so) == []
        assert pkg._macos_otool_rpaths(message_so) == []
    finally:
        pkg._run = saved_run

    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        lib = root / "lib"
        config = lib / "python3.13" / "config-3.13-x86_64-linux-gnu"
        config.mkdir(parents=True)
        top = lib / "libpython3.13.a"
        copy = config / "libpython3.13.a"
        shared = lib / "libpython3.13.so.1.0"
        top.write_bytes(b"a" * 32)
        copy.write_bytes(b"a" * 32)
        shared.write_bytes(b"so")
        assert pkg._drop_static_libpython(root) == 64
        assert not top.exists()
        assert not copy.exists()
        assert shared.is_file()
        assert pkg._drop_static_libpython(root) == 0

    pxr_so = Path("/bundle/resources/python/lib/python3.13/site-packages/pxr/Usd.so")
    assert pkg._rel_origin_rpath(pxr_so, Path("/bundle/lib")) == "$ORIGIN/../../../../../../lib"
    assert pkg._rel_origin_rpath(Path("/bundle/lib/libusd_ms.so"), Path("/bundle/lib")) == "$ORIGIN"

    sibling_name = "PyMaterialXRender.cpython-313-x86_64-linux-gnu.so"
    with tempfile.TemporaryDirectory() as tmp:
        owner = Path(tmp) / "PyMaterialXRenderGlsl.cpython-313-x86_64-linux-gnu.so"
        sibling = Path(tmp) / sibling_name
        owner.write_bytes(b"")
        sibling.write_bytes(b"")
        colocated = pkg._parse_ldd_output(
            f"\t{sibling_name} => not found\n"
            "\tlibMaterialXRenderGlsl.so.1 => /bin/ls (0x1)\n"
            "\tlibOpenGL.so.0 => not found\n",
            owner,
        )
        assert colocated == [
            (sibling_name, sibling),
            ("libMaterialXRenderGlsl.so.1", Path("/bin/ls")),
        ]

    try:
        pkg._parse_ldd_output(f"\t{sibling_name} => not found\n", usd)
    except RuntimeError as exc:
        assert sibling_name in str(exc)
    else:
        raise AssertionError("missing MaterialX sibling outside its directory must fail packaging")

    harvest_rpath = "$ORIGIN/../../../../../../lib"
    merged = pkg._merge_linux_rpath(
        f"{harvest_rpath}:/opt/blinder-deps/lib",
        harvest_rpath,
    )
    assert merged == f"{harvest_rpath}:$ORIGIN"
    assert pkg._merge_linux_rpath("$ORIGIN", "$ORIGIN") == "$ORIGIN"
    assert pkg._merge_linux_rpath("", "$ORIGIN/../lib") == "$ORIGIN/../lib:$ORIGIN"

    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp)
        embedded = bundle / "resources" / "python" / "lib" / "python3.13"
        embedded.mkdir(parents=True)
        (embedded / "os.py").write_text("", encoding="utf-8")
        decoy = bundle / "5.3" / "python" / "lib" / "python3.13"
        decoy.mkdir(parents=True)
        (decoy / "os.py").write_text("", encoding="utf-8")
        icons = bundle / "resources" / "datafiles" / "icons"
        icons.mkdir(parents=True)
        (icons / "icon.png").write_bytes(b"icon")
        _write_studiolights(bundle / "resources" / "datafiles" / "studiolights")
        assert pkg._resource_dir_name(bundle) == "resources"
        saved = pkg._slim_headless_bundle(bundle, pkg._resource_dir_name(bundle))
        assert not icons.exists()
        assert saved > 0
        # /bin/false would fail the system numpy probe. The resources tree must be used instead.
        site = embedded / "site-packages"
        site.mkdir()
        native_hook = site / "sitecustomize.py"
        native_hook.write_text("# MaterialX search paths\n", encoding="utf-8")
        assert pkg._bundle_python(bundle, "resources", "/bin/false") == bundle / "resources" / "python"
        assert native_hook.is_file() and not (embedded / "sitecustomize.py").exists()
        native_hook.unlink()
        pkg._bundle_python(bundle, "resources", "/bin/false")
        assert (embedded / "sitecustomize.py").is_file()

        fonts = bundle / "resources" / "datafiles" / "fonts"
        fonts.mkdir(parents=True)
        (fonts / "Inter.woff2").write_bytes(b"latin")
        (fonts / "Noto Sans CJK Regular.woff2").write_bytes(b"cjk" * 100)
        nodes = bundle / "resources" / "datafiles" / "assets" / "nodes"
        nodes.mkdir(parents=True)
        (nodes / "geometry_nodes_essentials.blend").write_bytes(b"nodes")
        lights = bundle / "resources" / "datafiles" / "studiolights"
        world = lights / "world"
        matcap = lights / "matcap"
        studio = lights / "studio"
        _write_studiolights(lights)
        saved_data = pkg._slim_headless_bundle(bundle, "resources")
        assert saved_data > 0
        assert (fonts / "Inter.woff2").is_file()
        assert not (fonts / "Noto Sans CJK Regular.woff2").exists()
        assert not nodes.exists()
        assert world.is_dir()
        assert matcap.is_dir()
        assert studio.is_dir()
        assert (world / "license.txt").is_file()
        assert (matcap / "license.txt").is_file()
        assert (studio / "studio.sl").is_file()
        for name in _WORLD_HDRIS:
            assert (world / f"{name}.exr").is_file()
        for name in _STUDIO_LIGHTS:
            assert (studio / f"{name}.sl").is_file()
        assert (matcap / "clay_studio.exr").is_file()

        stdlib = embedded
        (stdlib / "ensurepip").mkdir()
        (stdlib / "ensurepip" / "wheel").write_bytes(b"wheel")
        cache = stdlib / "__pycache__"
        cache.mkdir()
        (cache / "os.pyc").write_bytes(b"pyc")
        (site / "numpy").mkdir()
        (site / "numpy" / "__init__.py").write_text("numpy = True\n", encoding="utf-8")
        (site / "certifi").mkdir()
        (site / "certifi" / "cacert.pem").write_text("-----BEGIN CERTIFICATE-----\n", encoding="utf-8")
        (site / "certifi-2024.2.2.dist-info").mkdir()
        (site / "Cython").mkdir()
        (site / "Cython" / "x.py").write_bytes(b"cy")
        (site / "pip-1.dist-info").mkdir()
        (site / "OpenEXR.cpython-313-x86_64-linux-gnu.so").write_bytes(b"exr")
        (site / "PyOpenColorIO").mkdir()
        (site / "pxr" / "Usd").mkdir(parents=True)
        (site / "pxr" / "Usd" / "__init__.py").write_text("", encoding="utf-8")
        schemas = ("UsdPhysics", "UsdSkel", "UsdUI", "UsdUtils", "UsdValidation", "UsdLux")
        for schema in schemas:
            (site / "pxr" / schema).mkdir()
            (site / "pxr" / schema / "__init__.py").write_bytes(b"schema")
        removed = pkg.prune_unused_python(bundle / "resources" / "python")
        assert removed > 0
        assert (site / "numpy" / "__init__.py").is_file()
        assert (site / "certifi" / "cacert.pem").is_file()
        assert (site / "certifi-2024.2.2.dist-info").is_dir()
        assert (site / "pxr" / "Usd" / "__init__.py").is_file()
        assert not (stdlib / "ensurepip").exists()
        assert not cache.exists()
        assert not (site / "Cython").exists()
        assert not (site / "pip-1.dist-info").exists()
        assert not (site / "OpenEXR.cpython-313-x86_64-linux-gnu.so").exists()
        assert not (site / "PyOpenColorIO").exists()
        for schema in schemas:
            assert (site / "pxr" / schema / "__init__.py").is_file()

        kept = bundle / "lib" / "materialx" / "libraries"
        kept.mkdir(parents=True)
        (kept / "stdlib" / "stdlib_defs.mtlx").parent.mkdir(parents=True)
        (kept / "stdlib" / "stdlib_defs.mtlx").write_bytes(b"keep")
        usd_copy = bundle / "lib" / "usd" / "usdMtlx" / "resources" / "libraries"
        usd_copy.mkdir(parents=True)
        (usd_copy / "stdlib_defs.mtlx").write_bytes(b"usd-copy")
        py_copy = site / "MaterialX" / "libraries"
        py_copy.mkdir(parents=True)
        (py_copy / "stdlib_defs.mtlx").write_bytes(b"py-copy")
        dropped = pkg.prune_duplicate_materialx(bundle, "resources")
        assert dropped > 0
        assert (kept / "stdlib" / "stdlib_defs.mtlx").is_file()
        assert not usd_copy.exists()
        assert py_copy.is_symlink() and not py_copy.readlink().is_absolute()
        assert py_copy.samefile(kept)
        assert (py_copy / "stdlib" / "stdlib_defs.mtlx").read_bytes() == b"keep"

    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp)
        (bundle / "resources" / "datafiles").mkdir(parents=True)
        try:
            pkg._slim_headless_bundle(bundle, "resources")
        except RuntimeError as exc:
            assert "studiolights" in str(exc)
        else:
            raise AssertionError("a bundle missing studiolights must fail packaging")

    with tempfile.TemporaryDirectory() as tmp:
        bundle = Path(tmp)
        lights = bundle / "resources" / "datafiles" / "studiolights"
        _write_studiolights(lights)
        pointer = lights / "world" / "studio.exr"
        pointer.write_bytes(
            b"version https://git-lfs.github.com/spec/v1\n"
            b"oid sha256:0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef\n"
            b"size 123\n"
        )
        try:
            pkg._slim_headless_bundle(bundle, "resources")
        except RuntimeError as exc:
            assert "git lfs pull" in str(exc)
        else:
            raise AssertionError("Git LFS pointer studiolights EXR must fail packaging")

    _check_connection_docs(pkg)

    assert pkg.SUPPORTED_PLATFORM_SLUGS == ("linux-x64", "linux-arm64", "macos-arm64")
    assert pkg.normalize_platform_slug("linux-arm64") == "linux-arm64"
    assert pkg.normalize_platform_slug("linux-aarch64") == "linux-arm64"
    assert pkg.normalize_platform_slug("Linux-X64") == "linux-x64"
    try:
        pkg.normalize_platform_slug("windows-x64")
    except ValueError as exc:
        assert "linux-arm64" in str(exc)
    else:
        raise AssertionError("windows-x64 must not be a relocatable platform slug")

    saved_system = pkg.platform.system
    saved_machine = pkg.platform.machine
    try:
        pkg.platform.system = lambda: "Linux"
        pkg.platform.machine = lambda: "aarch64"
        assert pkg._detect_platform_slug() == "linux-arm64"
        pkg.platform.machine = lambda: "x86_64"
        assert pkg._detect_platform_slug() == "linux-x64"
        pkg.platform.system = lambda: "Darwin"
        pkg.platform.machine = lambda: "arm64"
        assert pkg._detect_platform_slug() == "macos-arm64"
    finally:
        pkg.platform.system = saved_system
        pkg.platform.machine = saved_machine

    saved_identity = os.environ.pop("BLINDER_MACOS_SIGN_IDENTITY", None)
    saved_notary = {
        key: os.environ.pop(key)
        for key in list(os.environ)
        if key.startswith("BLINDER_MACOS_NOTARY_")
    }
    try:
        assert pkg.macos_developer_id_identity() == ""
        assert pkg.macos_notary_credentials() is None
        os.environ["BLINDER_MACOS_NOTARY_APPLE_ID"] = "dev@example.test"
        assert pkg.macos_notary_credentials() is None
        os.environ["BLINDER_MACOS_SIGN_IDENTITY"] = "Developer ID Application: Example"
        os.environ["BLINDER_MACOS_NOTARY_TEAM_ID"] = "TEAMID"
        os.environ["BLINDER_MACOS_NOTARY_PASSWORD"] = "app-specific"
        creds = pkg.macos_notary_credentials()
        assert creds is not None and creds["mode"] == "apple-id"
        if pkg.platform.system() != "Darwin":
            with tempfile.TemporaryDirectory() as tmp:
                try:
                    pkg.maybe_sign_and_notarize_macos(Path(tmp), Path(tmp) / "blinder")
                except RuntimeError as exc:
                    assert "not macOS" in str(exc)
                else:
                    raise AssertionError("Developer ID signing on Linux must fail when identity is set")
    finally:
        os.environ.pop("BLINDER_MACOS_SIGN_IDENTITY", None)
        for key in list(os.environ):
            if key.startswith("BLINDER_MACOS_NOTARY_"):
                os.environ.pop(key)
        if saved_identity is not None:
            os.environ["BLINDER_MACOS_SIGN_IDENTITY"] = saved_identity
        os.environ.update(saved_notary)

    linux_report = None
    if pkg.platform.system() != "Darwin":
        with tempfile.TemporaryDirectory() as tmp:
            linux_report = pkg.maybe_sign_and_notarize_macos(Path(tmp), Path(tmp) / "blinder")
        assert linux_report["developer_id_signed"] is False

    print("[PASS] package_release host-library classification")
    print("[PASS] package_release connection docs: spaced path, compact --no-python, trusted Python")
    print("[PASS] package_release linux-arm64 slug and optional macOS signing gates")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
