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
import sys
from pathlib import Path


def _load_packager():
    path = Path(__file__).resolve().parents[2] / "build_files" / "blinder" / "package_release.py"
    spec = importlib.util.spec_from_file_location("package_release", path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"Could not load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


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

    pxr_so = Path("/bundle/5.3/python/lib/python3.13/site-packages/pxr/Usd.so")
    assert pkg._rel_origin_rpath(pxr_so, Path("/bundle/lib")) == "$ORIGIN/../../../../../../lib"
    assert pkg._rel_origin_rpath(Path("/bundle/lib/libusd_ms.so"), Path("/bundle/lib")) == "$ORIGIN"

    print("[PASS] package_release host-library classification")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
