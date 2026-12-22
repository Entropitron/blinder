#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Install Weft's Python runtime into Blinder's bundled interpreter.

scipy, onnxruntime, pyyaml, trimesh, and numba are required by blinder.weft.
PyTorch is not used.
The bundled interpreter keeps pip until package_release.py strips it.
"""

from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

PACKAGES = ("scipy", "onnxruntime", "pyyaml", "trimesh", "numba", "llvmlite", "threadpoolctl")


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


def already_installed(python: Path) -> bool:
    probe = subprocess.run(
        [str(python), "-c", "import scipy, onnxruntime, yaml, trimesh, numba, llvmlite, threadpoolctl"],
        capture_output=True,
        text=True,
    )
    return probe.returncode == 0


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("prefix", type=Path)
    args = parser.parse_args()
    python = find_python(args.prefix.resolve())
    if already_installed(python):
        print(f"weft python deps already present in {python}")
        return
    cmd = [
        str(python),
        "-m",
        "pip",
        "install",
        "--disable-pip-version-check",
        "--no-warn-script-location",
        *PACKAGES,
    ]
    print(" ".join(cmd))
    subprocess.check_call(cmd)
    if not already_installed(python):
        raise SystemExit("Weft Python dependencies failed to import after install")
    torch = subprocess.run([str(python), "-c", "import torch"], capture_output=True)
    if torch.returncode == 0:
        raise SystemExit("PyTorch was imported into the Weft runtime; it must stay absent")


if __name__ == "__main__":
    main()
