#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Gate for the content pipeline.

Scene IR, a .usdc, and a .glb go in. A .usdc, a .glb, and a Cycles PNG come
out. Later cuts have to keep this path working. No production code is involved.

The .usdc and .glb that are imported are the files this test just exported, so
the round trip does not depend on a checked-in binary fixture.

Usage:
    python3 tests/blinder/pipeline_lock_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

RESULT_MARKER = "BLINDER_PIPELINE_LOCK:"


def run_blinder(blinder_bin: str, code: str, timeout_s: float = 180.0) -> dict:
    proc = subprocess.run(
        [blinder_bin, "--python-expr", code],
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    if proc.returncode != 0:
        raise AssertionError(
            f"Blinder exited with code {proc.returncode}\n"
            f"--- STDOUT ---\n{proc.stdout}\n"
            f"--- STDERR ---\n{proc.stderr}"
        )
    for line in proc.stdout.splitlines():
        if line.startswith(RESULT_MARKER):
            return json.loads(line[len(RESULT_MARKER) :])
    raise AssertionError(
        f"Missing {RESULT_MARKER} in output\n"
        f"--- STDOUT ---\n{proc.stdout}\n"
        f"--- STDERR ---\n{proc.stderr}"
    )


def test_pipeline_lock(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_pipeline_lock_")
    started = time.monotonic()
    try:
        script = f"""
import json, os, blinder

outdir = {tmp!r}
spec = {{
    "schema_version": "1.0",
    "name": "PipelineLock",
    "units": "meters",
    "materials": {{
        "LockMat": {{
            "pbr": {{
                "base_color": [0.2, 0.55, 0.85, 1.0],
                "metallic": 0.1,
                "roughness": 0.45,
            }},
        }},
    }},
    "objects": [
        {{
            "name": "LockCube",
            "kind": "cube",
            "params": {{"size": 1.0}},
            "location": [0.0, 0.0, 0.5],
            "uv_project": "smart",
            "material": "LockMat",
        }},
    ],
}}

compiled = blinder.compile_scene_ir(spec, clear=True)
names = sorted(obj.name for obj in blinder.list_objects(object_type="MESH"))
assert "LockCube" in names, names

usdc_path = os.path.join(outdir, "lock.usdc")
glb_path = os.path.join(outdir, "lock.glb")
png_path = os.path.join(outdir, "lock.png")

usdc = blinder.export_asset(usdc_path, profile="usd_standard", targets=["LockCube"], qa_enabled=False)
glb = blinder.export_asset(glb_path, profile="gltf_glb", targets=["LockCube"], qa_enabled=False)
rendered = blinder.render_view(
    png_path,
    targets=["LockCube"],
    view="iso",
    resolution=(64, 64),
    samples=4,
    device="CPU",
    use_denoising=False,
)

with open(usdc_path, "rb") as fh:
    usdc_magic = fh.read(8)
assert usdc_magic == b"PXR-USDC", usdc_magic
with open(glb_path, "rb") as fh:
    glb_magic = fh.read(4)
assert glb_magic == b"glTF", glb_magic
with open(png_path, "rb") as fh:
    png_magic = fh.read(8)
assert png_magic == bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]), png_magic

blinder.clear_scene()
imported_usdc = blinder.import_asset(usdc_path)
usdc_meshes = [obj.name for obj in blinder.list_objects(object_type="MESH")]
assert usdc_meshes, [obj.name for obj in imported_usdc]

blinder.clear_scene()
imported_glb = blinder.import_asset(glb_path)
glb_meshes = [obj.name for obj in blinder.list_objects(object_type="MESH")]
assert glb_meshes, [obj.name for obj in imported_glb]

print({RESULT_MARKER!r} + json.dumps({{
    "compiled_objects": compiled.get("objects_created"),
    "mesh_names": names,
    "usdc_bytes": usdc["size_bytes"],
    "glb_bytes": glb["size_bytes"],
    "png_bytes": rendered["view"]["bytes"],
    "usdc_import_meshes": len(usdc_meshes),
    "glb_import_meshes": len(glb_meshes),
    "device": rendered["device"],
}}))
"""
        result = run_blinder(blinder_bin, script)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)

    assert result["usdc_bytes"] > 0, result
    assert result["glb_bytes"] > 0, result
    assert result["png_bytes"] > 32, result
    assert result["usdc_import_meshes"] >= 1, result
    assert result["glb_import_meshes"] >= 1, result
    elapsed = time.monotonic() - started
    print(f"[PASS] test_pipeline_lock ({elapsed:.3f}s): {result}")


def main() -> int:
    if len(sys.argv) != 2:
        print(f"usage: {sys.argv[0]} /path/to/blinder", file=sys.stderr)
        return 2
    blinder_bin = sys.argv[1]
    if not os.path.isfile(blinder_bin):
        raise SystemExit(f"blinder binary not found: {blinder_bin}")
    test_pipeline_lock(blinder_bin)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
