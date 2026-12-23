#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Extract one ``## v<version>`` section from ``RELEASE_NOTES.md``.

The GitHub release workflow uses this when a tag has a matching heading.
A missing file or heading exits 3 so the workflow can fall back to GitHub
auto-generated notes. Other failures exit 1.
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_NOTES = ROOT / "RELEASE_NOTES.md"
MISSING = 3

_HEADING = re.compile(r"^##[ \t]+(.+?)\s*$")


def normalize_version(version: str) -> str:
    text = version.strip()
    if text[:1] in {"v", "V"}:
        text = text[1:]
    return text


def heading_matches(title: str, version: str) -> bool:
    wanted = normalize_version(version)
    token = title.strip().split(None, 1)[0]
    return normalize_version(token) == wanted


def extract_section(text: str, version: str) -> str | None:
    lines = text.splitlines()
    start: int | None = None
    for index, line in enumerate(lines):
        match = _HEADING.match(line)
        if match is None:
            continue
        if start is None:
            if heading_matches(match.group(1), version):
                start = index
            continue
        body = "\n".join(lines[start:index]).strip()
        return body + "\n" if body else None
    if start is None:
        return None
    body = "\n".join(lines[start:]).strip()
    return body + "\n" if body else None


def read_section(path: Path, version: str) -> str | None:
    if not path.is_file():
        return None
    return extract_section(path.read_text(encoding="utf-8"), version)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Print a RELEASE_NOTES.md version section.")
    parser.add_argument("--version", required=True, help="Product version, with or without a leading v.")
    parser.add_argument(
        "--file",
        type=Path,
        default=DEFAULT_NOTES,
        help="Notes file. Defaults to RELEASE_NOTES.md at the repository root.",
    )
    parser.add_argument("--output", type=Path, help="Write the section to this path instead of stdout.")
    args = parser.parse_args(argv)
    try:
        section = read_section(args.file, args.version)
    except OSError as exc:
        print(f"could not read {args.file}: {exc}", file=sys.stderr)
        return 1
    if section is None:
        print(
            f"no ## v{normalize_version(args.version)} section in {args.file}",
            file=sys.stderr,
        )
        return MISSING
    if args.output is not None:
        args.output.write_text(section, encoding="utf-8")
    else:
        sys.stdout.write(section)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
