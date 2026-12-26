#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Material family search, common create() checks, and batch MaterialX bake.

    python3 tests/blinder/material_search_test.py /path/to/blinder
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path


def _run_under_blinder(binary: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_material_search_host_")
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
        if proc.returncode != 0 or "material_search_test:" not in proc.stdout:
            raise AssertionError(
                f"Blinder re-entry failed:\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        print(proc.stdout, end="" if proc.stdout.endswith("\n") else "\n")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_material_search() -> None:
    import blinder
    from blinder.material_common import check_preset_create
    from blinder.material_search import bake_library, index, search
    from blinder.ops_registry.materials import TOOLS

    assert "blinder_search_materials" in TOOLS
    records = index()
    assert len(records) >= 40, len(records)
    families = {item["family"] for item in records}
    for needed in ("ceramic", "bio", "library", "fabric", "mineral"):
        assert needed in families, families
    hits = search("porcelain", limit=10)
    assert hits["count"] >= 1, hits
    assert any(item["preset"] == "cracked_porcelain" for item in hits["results"]), hits
    tagged = search(tags=["ceramic"], limit=20)
    assert tagged["count"] >= 1, tagged
    try:
        check_preset_create("", "cracked_porcelain", ("cracked_porcelain",), resolution=16, seed=0)
    except ValueError:
        pass
    else:
        raise AssertionError("empty output_dir was accepted")
    with tempfile.TemporaryDirectory(prefix="blinder_material_search_") as tmp:
        blinder.ops.wm.read_factory_settings(use_empty=True)
        baked = bake_library(tmp, family="ceramic", resolution=16, seed=1, limit=1)
        assert baked["count"] >= 1, baked
        item = baked["baked"][0]
        assert item["mtlx"] and Path(item["mtlx"]).is_file(), item
        text = Path(item["mtlx"]).read_text(encoding="utf-8")
        assert "materialx" in text.lower() or "standard_surface" in text, text[:200]


def main() -> int:
    binary = sys.argv[1] if len(sys.argv) > 1 else ""
    try:
        import blinder
        inside = hasattr(blinder, "data")
    except ModuleNotFoundError:
        inside = False
    if not inside:
        if not binary:
            print("material_search_test needs a Blinder binary", file=sys.stderr)
            return 1
        _run_under_blinder(binary)
        print("material_search_test: search, validation, and MaterialX bake passed")
        return 0
    test_material_search()
    print("material_search_test: search, validation, and MaterialX bake passed")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"material_search_test FAILED: {exc}", file=sys.stderr)
        raise
