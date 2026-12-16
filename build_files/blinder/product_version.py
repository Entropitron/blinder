#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Print the Blinder product version from ``BLK_blender_version.h``.

That header is the only copy of the version. ``--version``, ``blinder_info``,
and the release package name all come from it. ``--expect`` exits 1 when a
tag or a manual release label disagrees with the header.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HEADER = (
    Path(__file__).resolve().parents[2]
    / "source"
    / "blender"
    / "blenkernel"
    / "BLK_blender_version.h"
)

_NAMES = ("BLINDER_VERSION_MAJOR", "BLINDER_VERSION_MINOR", "BLINDER_VERSION_PATCH")


def read_version(header: Path | None = None) -> str:
    path = header or HEADER
    text = path.read_text(encoding="utf-8")
    parts: list[str] = []
    for name in _NAMES:
        match = re.search(rf"^#define[ \t]+{name}[ \t]+([0-9]+)\s*$", text, re.MULTILINE)
        if match is None:
            raise ValueError(f"{path} has no {name}")
        parts.append(str(int(match.group(1))))
    return ".".join(parts)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print the Blinder product version.")
    parser.add_argument(
        "--expect",
        help="Exit 1 unless this version is the header version.",
    )
    args = parser.parse_args(argv)
    version = read_version()
    if args.expect is not None and args.expect != version:
        print(
            f"version {args.expect} does not match {HEADER} ({version})",
            file=sys.stderr,
        )
        return 1
    print(version)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
