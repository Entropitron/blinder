#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""CoACD convex parts for the teapot and the vase.

Each mesh must produce more than one convex hull. glTF and USDA must name
those hull meshes. Scene IR ``collision.hulls`` is the part cap.

Usage:
    python3 tests/blinder/coacd_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import tempfile
import textwrap
import time
from typing import Any


REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
MARKER = "BLINDER_COACD_JSON:"
TEAPOT = os.path.join(REPO_ROOT, "tests", "scenes", "teapot", "Teapot.usd")
VASE = os.path.join(
    REPO_ROOT,
    "tests",
    "scenes",
    "antique_ceramic_vase_01",
    "antique_ceramic_vase_01_1k.usdc",
)

# Harvested by scene_ir_schema_test. A concave mesh is not required for the schema.
COACD_SCENE = {
    "schema_version": "1.0",
    "objects": [
        {
            "name": "Box",
            "kind": "mesh",
            "verts": [
                [-1, -1, -1],
                [1, -1, -1],
                [1, 1, -1],
                [-1, 1, -1],
                [-1, -1, 1],
                [1, -1, 1],
                [1, 1, 1],
                [-1, 1, 1],
            ],
            "faces": [
                [0, 1, 2, 3],
                [4, 7, 6, 5],
                [0, 4, 5, 1],
                [1, 5, 6, 2],
                [2, 6, 7, 3],
                [3, 7, 4, 0],
            ],
            "collision": {"hulls": 4, "threshold": 0.2, "seed": 1},
        }
    ],
}


def run_blinder(blinder_bin: str, args: list[str], timeout: int = 900) -> subprocess.CompletedProcess[str]:
    return subprocess.run([blinder_bin, *args], capture_output=True, text=True, timeout=timeout)


def extract_json_marker(stdout: str) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(MARKER):
            found = json.loads(line[len(MARKER) :])
    if found is None:
        raise AssertionError(f"Expected marker {MARKER!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(blinder_bin: str, source: str, *, timeout: int = 900) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_coacd_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(source).lstrip("\n"))
        proc = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def glb_json(path: str) -> dict[str, Any]:
    with open(path, "rb") as fh:
        data = fh.read()
    length = struct.unpack_from("<I", data, 12)[0]
    return json.loads(data[20 : 20 + length])


def test_coacd(blinder_bin: str) -> None:
    start = time.monotonic()
    out = tempfile.mkdtemp(prefix="blinder_coacd_out_")
    try:
        result = launch_script(
            blinder_bin,
            f"""
            import json
            import os
            import blinder
            from blinder.api import import_asset
            from blinder.collision import make_collision_proxies
            from blinder.export import export_asset
            from blinder.scene_ir import compile_scene_ir, extract_scene_ir

            OUT = {out!r}
            SCENE = {COACD_SCENE!r}

            def largest_mesh(imported):
                meshes = [obj for obj in imported if obj.type == "MESH" and obj.data is not None and len(obj.data.polygons)]
                return max(meshes, key=lambda obj: len(obj.data.polygons))

            def decompose(path, tag):
                blinder.ops.wm.read_factory_settings(use_empty=True)
                surface = largest_mesh(import_asset(path))
                made = make_collision_proxies(
                    surface.name, ["coacd"], max_hulls=8, threshold=0.15, seed=1
                )
                names = [item["name"] for item in made["proxies"] if item["kind"] == "coacd"]
                usda = export_asset(
                    os.path.join(OUT, tag + ".usda"),
                    profile="usd_ascii",
                    targets=[surface.name, *names],
                    qa_enabled=False,
                    auto_uv=False,
                )
                text = open(usda["filepath"], encoding="utf-8").read()
                glb = export_asset(
                    os.path.join(OUT, tag + ".glb"),
                    profile="gltf_glb",
                    targets=[surface.name, *names],
                    qa_enabled=False,
                    auto_uv=False,
                )
                return {{
                    "source": surface.name,
                    "hulls": names,
                    "usda_hits": [name for name in names if name in text],
                    "glb": glb["filepath"],
                }}

            teapot = decompose({TEAPOT!r}, "teapot")
            vase = decompose({VASE!r}, "vase")
            blinder.ops.wm.read_factory_settings(use_empty=True)
            compile_scene_ir(SCENE)
            extracted = extract_scene_ir()
            box = next(item for item in extracted["objects"] if item["name"] == "Box")
            print({MARKER!r} + json.dumps({{
                "teapot": teapot,
                "vase": vase,
                "scene_hulls": box.get("collision", {{}}).get("hulls"),
                "scene_proxy_names": sorted(
                    obj.name for obj in blinder.data.objects if obj.get("blinder_collision") == "coacd"
                ),
            }}))
            """,
            timeout=900,
        )
        for label in ("teapot", "vase"):
            info = result[label]
            assert len(info["hulls"]) > 1, info
            assert info["usda_hits"] == info["hulls"], info
            document = glb_json(info["glb"])
            node_names = [node.get("name") for node in document.get("nodes") or []]
            missing = [name for name in info["hulls"] if name not in node_names]
            assert not missing, {"missing": missing, "nodes": node_names}
        assert result["scene_hulls"] == 4, result
        assert len(result["scene_proxy_names"]) >= 1, result
    finally:
        shutil.rmtree(out, ignore_errors=True)
    elapsed = time.monotonic() - start
    print(
        f"[PASS] test_coacd ({elapsed:.3f}s): "
        f"teapot {len(result['teapot']['hulls'])} hulls, "
        f"vase {len(result['vase']['hulls'])} hulls, "
        f"scene collision.hulls={result['scene_hulls']}"
    )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("blinder", help="Path to the blinder binary")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder):
        raise SystemExit(f"blinder binary not found: {args.blinder}")
    test_coacd(args.blinder)


if __name__ == "__main__":
    main()
