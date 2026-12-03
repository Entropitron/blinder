#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
"""Copy missing Mach-O @rpath dependencies into a portable install.

The precompiled macOS libusd_ms still links libopenvdb. WITH_OPENVDB is off,
so the install step does not copy that dylib, and dyld fails at process start.
This walks the install and copies each missing @rpath / @loader_path /
@executable_path dependency from the precompiled library tree, including the
dependencies of those copies.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from pathlib import Path


def _otool_deps(path: Path) -> list[str]:
    try:
        result = subprocess.run(
            ["otool", "-L", str(path)],
            check=False,
            capture_output=True,
            text=True,
        )
    except FileNotFoundError:
        sys.exit("otool is required")
    if result.returncode != 0:
        return []
    deps: list[str] = []
    for line in result.stdout.splitlines()[1:]:
        line = line.strip()
        if not line:
            continue
        deps.append(line.split(" (compatibility ", 1)[0].strip())
    return deps


def _needs_bundle(dep: str) -> bool:
    return dep.startswith(("@rpath/", "@loader_path/", "@executable_path/"))


def _index_libs(lib_root: Path) -> dict[str, Path]:
    index: dict[str, Path] = {}
    for dirpath, dirnames, filenames in os.walk(lib_root):
        if ".git" in dirnames:
            dirnames.remove(".git")
        for name in filenames:
            path = Path(dirpath) / name
            if name not in index and (path.is_file() or path.is_symlink()):
                index[name] = path
    return index


def bundle(install_dir: Path, lib_root: Path) -> list[str]:
    dest = install_dir / "lib"
    dest.mkdir(parents=True, exist_ok=True)
    index = _index_libs(lib_root)

    queue: list[Path] = []
    binary = install_dir / "blinder"
    if binary.is_file():
        queue.append(binary)
    queue.extend(path for path in dest.iterdir() if path.is_file() or path.is_symlink())

    seen: set[Path] = set()
    copied: list[str] = []
    missing: list[tuple[str, str]] = []
    while queue:
        current = queue.pop()
        try:
            resolved = current.resolve()
        except OSError:
            continue
        if resolved in seen:
            continue
        seen.add(resolved)
        for dep in _otool_deps(current):
            if not _needs_bundle(dep):
                continue
            name = Path(dep).name
            target = dest / name
            if target.exists():
                if target.resolve() not in seen:
                    queue.append(target)
                continue
            source = index.get(name)
            if source is None:
                missing.append((str(current), dep))
                continue
            shutil.copy2(source, target, follow_symlinks=True)
            copied.append(name)
            queue.append(target)

    if missing:
        for owner, dep in missing:
            print(f"missing {dep} needed by {owner}", file=sys.stderr)
        sys.exit(1)
    return copied


def main() -> None:
    if len(sys.argv) != 3:
        sys.exit(f"usage: {Path(sys.argv[0]).name} install_dir precompiled_lib_dir")
    copied = bundle(Path(sys.argv[1]), Path(sys.argv[2]))
    print(f"bundled {len(copied)} dylibs" + (f": {', '.join(copied)}" if copied else ""))


if __name__ == "__main__":
    main()
