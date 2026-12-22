#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Install the nanocct solid kernel into Blinder's bundled interpreter.

Pins nanocct==8.0.2.2 (OpenCASCADE 8.0.2, Python 3.13 abi3 wheels). The only
runtime dependency is numpy, which the Blender Python already ships. This does
not install build123d, cadquery-ocp, vtk, or requests. Manifold stays the C++
mesh boolean.

Stub files (*.pyi) are removed after install. License files under
nanocct's dist-info stay, including the Apache-2.0 binding license, the
OCCT LGPL-2.1 text, and the bundled FreeImage FIPL license.
"""

from __future__ import annotations

import argparse
import hashlib
import platform
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

NANOCT_VERSION = "8.0.2.2"

# SHA-256 checked against the bytes from files.pythonhosted.org.
# manylinux_2_28 is the manylinux tag pip accepts on x86_64 and aarch64.
# macosx_11_0_arm64 is the arm64 macOS wheel.
WHEELS = {
    ("Linux", "x86_64"): (
        "nanocct-8.0.2.2-cp312-abi3-manylinux_2_28_x86_64.whl",
        "05d7f2b6128a12ba73fbdabec3f190ba0d5c028b1adc9d7a2b7649962c0d7b6b",
        "https://files.pythonhosted.org/packages/f6/c2/2e792677dd5ba9dc26b1f25c2215f17785311e4b9c7a0fabeb29fab7f4d7/"
        "nanocct-8.0.2.2-cp312-abi3-manylinux_2_28_x86_64.whl",
    ),
    ("Linux", "aarch64"): (
        "nanocct-8.0.2.2-cp312-abi3-manylinux_2_28_aarch64.whl",
        "347bc6ac9ea74b4bc6cd85959027033cd3018ba5d90799abaf7bf33cd9b9c97e",
        "https://files.pythonhosted.org/packages/76/da/3e89e24d25685f909908a09eee83f2091e0f2ccea46f210e71d3df1a1431/"
        "nanocct-8.0.2.2-cp312-abi3-manylinux_2_28_aarch64.whl",
    ),
    ("Darwin", "arm64"): (
        "nanocct-8.0.2.2-cp312-abi3-macosx_11_0_arm64.whl",
        "4653041c34a18733d7016d7d6daac1889605b9056a64263b9af0e4f5b1b29fac",
        "https://files.pythonhosted.org/packages/47/de/5e1c2e13f02cbfae587944239a44fde2457765119b1ef643981f95e5c6a9/"
        "nanocct-8.0.2.2-cp312-abi3-macosx_11_0_arm64.whl",
    ),
}

FORBIDDEN = (
    "torch",
    "requests",
    "urllib3",
    "build123d",
    "cadquery",
    "OCP",
    "vtk",
    "vtkmodules",
)

LICENSE_RELATIVE = (
    "LICENSE",
    "NOTICE",
    "licenses/OCCT-LGPL-2.1.txt",
    "licenses/FreeImage-FIPL.txt",
)


def find_python(prefix: Path) -> Path:
    candidates = [
        prefix / "resources" / "python" / "bin" / "python3.13",
        prefix / "resources" / "python" / "bin" / "python3",
        prefix / "Blinder.app" / "Contents" / "Resources" / "resources" / "python" / "bin" / "python3.13",
    ]
    for path in candidates:
        if path.is_file():
            return path
    matches = sorted(prefix.glob("**/python/bin/python3.*"))
    for path in matches:
        if path.is_file() and path.name != "python3-config":
            return path
    raise SystemExit(f"bundled Python not found under {prefix}")


def site_packages(python: Path) -> Path:
    probe = subprocess.run(
        [str(python), "-c", "import site; print(site.getsitepackages()[0])"],
        capture_output=True,
        text=True,
        check=True,
    )
    path = Path(probe.stdout.strip())
    if not path.is_dir():
        raise SystemExit(f"site-packages not found: {path}")
    return path


def host_wheel() -> tuple[str, str, str]:
    system = platform.system()
    machine = platform.machine().lower()
    if machine in ("amd64", "x64"):
        machine = "x86_64"
    if system == "Linux" and machine == "arm64":
        machine = "aarch64"
    key = (system, machine)
    wheel = WHEELS.get(key)
    if wheel is None:
        supported = ", ".join(f"{sysname} {arch}" for sysname, arch in WHEELS)
        raise SystemExit(f"nanocct {NANOCT_VERSION} has no pinned wheel for {system} {machine} (have {supported})")
    return wheel


def version_installed(python: Path) -> bool:
    probe = subprocess.run(
        [
            str(python),
            "-c",
            (
                "import nanocct\n"
                f"raise SystemExit(0 if nanocct.__version__ == {NANOCT_VERSION!r} else 1)\n"
            ),
        ],
        capture_output=True,
        text=True,
    )
    return probe.returncode == 0


def download_wheel(filename: str, digest: str, url: str, dest: Path) -> None:
    print(f"downloading {filename}")
    urllib.request.urlretrieve(url, dest)
    actual = hashlib.sha256(dest.read_bytes()).hexdigest()
    if actual != digest:
        dest.unlink(missing_ok=True)
        raise SystemExit(f"{filename} sha256 {actual} != {digest}")


def install_wheel(python: Path, wheel: Path) -> None:
    cmd = [
        str(python),
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-warn-script-location",
        "--no-deps",
        str(wheel),
    ]
    print(" ".join(cmd))
    subprocess.check_call(cmd)


def strip_stubs(package: Path) -> int:
    removed = 0
    for path in package.rglob("*.pyi"):
        if path.is_file():
            path.unlink()
            removed += 1
    return removed


def require_licenses(site: Path) -> None:
    root = site / f"nanocct-{NANOCT_VERSION}.dist-info" / "licenses"
    missing = [root / rel for rel in LICENSE_RELATIVE if not (root / rel).is_file()]
    if missing:
        raise SystemExit("nanocct license files missing: " + ", ".join(str(path) for path in missing))


def forbidden_present(python: Path) -> set[str]:
    script = (
        "import importlib.util\n"
        f"names = {FORBIDDEN!r}\n"
        "print('\\n'.join(name for name in names if importlib.util.find_spec(name)))\n"
    )
    probe = subprocess.run([str(python), "-c", script], capture_output=True, text=True, check=True)
    return {line for line in probe.stdout.splitlines() if line}


def reject_new_forbidden(python: Path, before: set[str]) -> None:
    added = forbidden_present(python) - before
    if added:
        raise SystemExit(
            "nanocct install pulled in packages that must stay absent: " + ", ".join(sorted(added))
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("prefix", type=Path)
    args = parser.parse_args()
    python = find_python(args.prefix.resolve())
    numpy = subprocess.run([str(python), "-c", "import numpy"], capture_output=True)
    if numpy.returncode != 0:
        raise SystemExit(f"{python} cannot import numpy, which nanocct requires")
    before_forbidden = forbidden_present(python)
    if not version_installed(python):
        filename, digest, url = host_wheel()
        with tempfile.TemporaryDirectory(prefix="nanocct-wheel-") as tmp:
            wheel = Path(tmp) / filename
            download_wheel(filename, digest, url, wheel)
            install_wheel(python, wheel)
    if not version_installed(python):
        raise SystemExit(f"nanocct {NANOCT_VERSION} failed to import after install")
    site = site_packages(python)
    package = site / "nanocct"
    if not package.is_dir():
        raise SystemExit(f"nanocct package directory missing: {package}")
    removed = strip_stubs(package)
    if not version_installed(python):
        raise SystemExit(f"nanocct {NANOCT_VERSION} failed to import after stub removal")
    require_licenses(site)
    reject_new_forbidden(python, before_forbidden)
    print(f"nanocct {NANOCT_VERSION} ready in {python} ({removed} stub files removed)")


if __name__ == "__main__":
    main()
