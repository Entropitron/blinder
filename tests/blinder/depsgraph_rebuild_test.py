#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Rebuild the depsgraph after deleting evaluated objects.

`optimize_test.py` crashed in `DepsgraphNodeBuilder::begin_build` while saving
entry tags. The saved operation had a null component owner, and the next load
of that component's ID owner faulted. This suite tags objects, deletes some of
them, and forces the following view-layer update to rebuild relations.

Usage:
    python3 tests/blinder/depsgraph_rebuild_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import time
from typing import Any


MARKER = "BLINDER_DEPSGRAPH_REBUILD_JSON:"
ROUNDS = 48


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 180) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    proc = subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)
    return proc, time.monotonic() - start


def _crash_log_text(stdout: str, stderr: str, *, started_at: float) -> str:
    chunks: list[str] = []
    for name in ("blender.crash.txt", "blinder.crash.txt"):
        path = os.path.join("/tmp", name)
        if not os.path.isfile(path):
            continue
        try:
            if os.path.getmtime(path) < started_at - 1.0:
                continue
        except OSError:
            continue
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                body = handle.read()
        except OSError as exc:
            chunks.append(f"----- {path} (unreadable: {exc}) -----")
            continue
        chunks.append(f"----- {path} -----\n{body.rstrip()}\n")
    if not chunks and ("Writing:" in stdout or "Writing:" in stderr):
        chunks.append("crash file was announced but could not be read")
    return "\n".join(chunks)


def launch_script(blinder_bin: str, source: str, *, timeout: int = 180) -> tuple[dict[str, Any], float]:
    tmp = tempfile.mkdtemp(prefix="blinder_deg_rebuild_")
    try:
        script_path = os.path.join(tmp, "script.py")
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        started_at = time.time()
        proc, elapsed = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            crash = _crash_log_text(proc.stdout, proc.stderr, started_at=started_at)
            detail = f"\nCRASH LOG:\n{crash}" if crash else ""
            raise AssertionError(
                f"script failed ({proc.returncode}) in {elapsed:.3f}s:\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}{detail}"
            )
        found: dict[str, Any] | None = None
        for line in proc.stdout.splitlines():
            if line.startswith(MARKER):
                found = json.loads(line[len(MARKER) :])
        if found is None:
            raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{proc.stdout}")
        return found, elapsed
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_rebuild_after_delete(blinder_bin: str) -> None:
    script = f"""
import json
import blinder
from blinder import api

rounds = {ROUNDS}
created = 0
deleted = 0
for index in range(rounds):
    api.clear_scene()
    objects = []
    for slot in range(8):
        objects.append(
            api.create_cube(
                name=f"Rebuild_{{index}}_{{slot}}",
                location=(float(slot), 0.0, 0.0),
            )
        )
        created += 1
    api.sync()
    for obj in objects:
        obj.location = (obj.location[0], 1.0, float(index % 3))
    api.sync()
    for obj in objects[::2]:
        api.delete(obj)
        deleted += 1
    api.sync()
    remaining = [obj.name for obj in blinder.data.objects if obj.name.startswith("Rebuild_")]
    assert len(remaining) == 4, remaining

print({MARKER!r} + json.dumps({{"rounds": rounds, "created": created, "deleted": deleted, "ok": True}}))
"""
    result, elapsed = launch_script(blinder_bin, script)
    assert result.get("ok") is True, result
    assert result.get("rounds") == ROUNDS, result
    assert result.get("created") == ROUNDS * 8, result
    assert result.get("deleted") == ROUNDS * 4, result
    print(f"[PASS] depsgraph rebuild after delete ({elapsed:.3f}s, {ROUNDS} rounds)")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    test_rebuild_after_delete(args.blinder)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
