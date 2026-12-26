#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Scene IR v1.1 persistence, bundling, extract, and checkpoint integrity.

Usage:
    python3 tests/blinder/scene_ir_v11_integrity_test.py /path/to/blinder
"""

from __future__ import annotations

import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import textwrap
import zlib
from pathlib import Path
from typing import Any


MARKER = "BLINDER_SCENE_IR_V11_INTEGRITY_JSON:"


def write_png(path: Path, rgb: tuple[int, int, int]) -> None:
    width = height = 2
    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))

    def chunk(tag: bytes, data: bytes) -> bytes:
        crc = zlib.crc32(tag + data) & 0xFFFFFFFF
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", crc)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    path.write_bytes(png)


def launch_script(blinder_bin: str, source: str, *, timeout: int = 180) -> dict[str, Any]:
    tmp = tempfile.mkdtemp(prefix="blinder_ir_v11_integrity_")
    script_path = os.path.join(tmp, "script.py")
    try:
        with open(script_path, "w", encoding="utf-8") as handle:
            handle.write(textwrap.dedent(source).lstrip("\n"))
        proc = subprocess.run(
            [blinder_bin, "--python", script_path],
            capture_output=True,
            text=True,
            timeout=timeout,
        )
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}):\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        payload = None
        for line in proc.stdout.splitlines():
            if line.startswith(MARKER):
                payload = json.loads(line[len(MARKER) :])
        if payload is None:
            raise AssertionError(f"missing {MARKER}\nSTDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}")
        return payload
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_checkpoint_restore_after_load(blinder_bin: str) -> None:
    payload = launch_script(
        blinder_bin,
        f"""
        import json, os, struct, tempfile, zlib
        import blinder
        from blinder.solid import store
        from blinder.worker import BlinderWorker, WorkerConfig
        from blinder import render

        worker = BlinderWorker(WorkerConfig())
        worker.dispatch("scene.reset", {{}})

        def write_png(path, width, height, rgba):
            def chunk(tag, data):
                return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)
            raw = b"".join(b"\\x00" + (bytes(rgba) * width) for _ in range(height))
            payload = b"".join([
                b"\\x89PNG\\r\\n\\x1a\\n",
                chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 6, 0, 0, 0)),
                chunk(b"IDAT", zlib.compress(raw, 9)),
                chunk(b"IEND", b""),
            ])
            with open(path, "wb") as handle:
                handle.write(payload)

        worker.dispatch("solid.create", {{"name": "Plate", "kind": "box", "size_mm": [16.0, 12.0, 2.0]}})
        worker.dispatch("scene_ir.compile", {{
            "clear": False,
            "spec": {{
                "schema_version": "1.0",
                "name": "RefHost",
                "objects": [{{"name": "RefCube", "kind": "cube", "params": {{"size": 1.0}}}}],
            }},
        }})
        tmp = tempfile.mkdtemp(prefix="ir_ckpt_ref_")
        png = os.path.join(tmp, "front.png")
        write_png(png, 8, 8, (220, 40, 40, 255))
        worker.dispatch("reference.register", {{"object": "RefCube", "view": "front", "filepath": png}})
        worker.dispatch("checkpoint.create", {{"name": "before_load"}})
        if "Plate" not in store.names() or ("RefCube", "front") not in render._REFERENCES:
            raise SystemExit({{"setup_solids": store.names(), "refs": sorted(render._REFERENCES)}})

        recipe = os.path.join(tmp, "loaded.blinder.json")
        with open(recipe, "w", encoding="utf-8") as handle:
            json.dump({{
                "schema_version": "1.1",
                "name": "LoadedClean",
                "objects": [{{"name": "Hero", "kind": "cube", "params": {{"size": 1.0}}}}],
            }}, handle)
        worker.dispatch("scene_ir.load", {{"filepath": recipe, "clear": True}})
        if store.names() or store.sketch_names() or render._REFERENCES:
            raise SystemExit({{
                "solids_after_load": store.names(),
                "refs_after_load": sorted(render._REFERENCES),
            }})
        worker.dispatch("checkpoint.create", {{"name": "after_load"}})
        worker.dispatch("solid.create", {{"name": "Later", "kind": "sphere", "radius_mm": 2.0}})
        worker.dispatch("checkpoint.restore", {{"name": "after_load"}})
        if "Plate" in store.names() or "Later" in store.names():
            raise SystemExit({{"resurrected_solids": store.names()}})
        if render._REFERENCES:
            raise SystemExit({{"resurrected_refs": sorted(render._REFERENCES)}})
        if "Hero" not in blinder.data.objects:
            raise SystemExit("loaded object missing after checkpoint restore")

        worker.dispatch("scene_ir.compile", {{
            "clear": True,
            "spec": {{
                "schema_version": "1.0",
                "name": "CompiledClean",
                "objects": [{{"name": "Block", "kind": "cube", "params": {{"size": 0.5}}}}],
            }},
        }})
        worker.dispatch("checkpoint.create", {{"name": "after_compile"}})
        worker.dispatch("checkpoint.restore", {{"name": "after_compile"}})
        if store.names() or render._REFERENCES:
            raise SystemExit({{
                "compile_solids": store.names(),
                "compile_refs": sorted(render._REFERENCES),
            }})
        print({MARKER!r} + json.dumps({{"ok": True, "solids": store.names()}}))
        """,
    )
    assert payload["ok"] is True
    print("[PASS] test_checkpoint_restore_after_load")


def test_bundle_v11_recipe(blinder_bin: str) -> None:
    root = Path(tempfile.mkdtemp(prefix="blinder_bundle_v11_"))
    try:
        src = root / "src"
        src.mkdir()
        write_png(src / "studio.png", (12, 40, 90))
        write_png(src / "plate.png", (200, 180, 40))
        (src / "part.step").write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")
        recipe = {
            "schema_version": "1.1",
            "name": "V11Bundle",
            "frame_rate": {"fps": 30, "fps_base": 1.0},
            "objects": [
                {"name": "Hero", "kind": "cube", "params": {"size": 1.0}, "location": [0.0, 0.0, 0.5]},
                {
                    "name": "ShotCam",
                    "kind": "camera",
                    "location": [0.0, -4.0, 1.5],
                    "params": {"lens": 50.0, "set_active": True},
                },
            ],
            "lookdev": {
                "view_transform": "AgX",
                "exposure": 0.2,
                "world": {"hdri": "studio.png", "strength": 0.7},
            },
            "cameras": [
                {
                    "name": "ShotCam",
                    "sensor_width": 32.0,
                    "clip_start": 0.05,
                    "clip_end": 250.0,
                    "plate": "plate.png",
                }
            ],
            "solids": {
                "sketches": [],
                "bodies": [
                    {
                        "name": "Imported",
                        "kind": "step",
                        "recipe": {"kind": "step", "filepath": "part.step"},
                    }
                ],
                "mates": [],
            },
            "metadata": {"tags": ["v11"]},
        }
        recipe_path = src / "scene.blinder.json"
        recipe_path.write_text(json.dumps(recipe, indent=2) + "\n", encoding="utf-8")
        bundle_dir = root / "bundle"
        proc = subprocess.run(
            [
                blinder_bin,
                "--python-expr",
                (
                    "import json; from blinder.recipe_bundle import bundle; "
                    f"print('RESULT_JSON:' + json.dumps(bundle({str(recipe_path)!r}, {str(bundle_dir)!r})))"
                ),
            ],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if proc.returncode != 0:
            raise AssertionError(f"bundle failed:\n{proc.stdout}\n{proc.stderr}")
        bundled = None
        for line in proc.stdout.splitlines():
            if line.startswith("RESULT_JSON:"):
                bundled = json.loads(line[len("RESULT_JSON:") :])
        assert bundled is not None, proc.stdout
        scene = json.loads((bundle_dir / "scene.blinder.json").read_text(encoding="utf-8"))
        assert scene["frame_rate"]["fps"] == 30
        assert scene["lookdev"]["world"]["hdri"].startswith("resources/")
        assert scene["cameras"][0]["plate"].startswith("resources/")
        assert scene["solids"]["bodies"][0]["recipe"]["filepath"].startswith("resources/")
        assert (bundle_dir / scene["lookdev"]["world"]["hdri"]).is_file()
        assert (bundle_dir / scene["cameras"][0]["plate"]).is_file()
        assert (bundle_dir / scene["solids"]["bodies"][0]["recipe"]["filepath"]).is_file()

        relocated = root / "relocated"
        shutil.move(bundle_dir, relocated)
        shutil.rmtree(src)
        load = subprocess.run(
            [
                blinder_bin,
                "--python-expr",
                (
                    "import json, blinder; "
                    f"loaded = blinder.load_scene_ir({str(relocated / 'scene.blinder.json')!r}); "
                    "extracted = blinder.extract_scene_ir(); "
                    "print('RESULT_JSON:' + json.dumps({"
                    "'objects': loaded['objects_created'], "
                    "'fps': extracted.get('frame_rate', {}).get('fps'), "
                    "'lookdev': extracted.get('lookdev', {}).get('view_transform'), "
                    "'cameras': [c.get('name') for c in extracted.get('cameras') or []], "
                    "'hdri': (extracted.get('lookdev') or {}).get('world', {}).get('hdri'),"
                    "}))"
                ),
            ],
            capture_output=True,
            text=True,
            timeout=180,
        )
        if load.returncode != 0:
            raise AssertionError(f"reload failed:\n{load.stdout}\n{load.stderr}")
        reloaded = None
        for line in load.stdout.splitlines():
            if line.startswith("RESULT_JSON:"):
                reloaded = json.loads(line[len("RESULT_JSON:") :])
        assert reloaded is not None, load.stdout
        assert "Hero" in reloaded["objects"] and "ShotCam" in reloaded["objects"]
        assert reloaded["fps"] == 30
        assert reloaded["lookdev"] == "AgX"
        print("[PASS] test_bundle_v11_recipe")
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_compile_assembly_without_solids(blinder_bin: str) -> None:
    payload = launch_script(
        blinder_bin,
        f"""
        import json
        import blinder
        assembly = {{
            "units": "mm",
            "datums": {{}},
            "mates": [{{"name": "Pin", "kind": "coaxial", "target": "Block"}}],
            "socket_pairs": [["Pin", "Block"]],
        }}
        compiled = blinder.compile_scene_ir({{
            "schema_version": "1.1",
            "name": "AssemblyOnly",
            "objects": [{{"name": "Hero", "kind": "cube", "params": {{"size": 1.0}}}}],
            "assembly": assembly,
        }}, clear=True)
        extracted = blinder.extract_scene_ir()
        stored = extracted.get("assembly") or {{}}
        print({MARKER!r} + json.dumps({{
            "ok": True,
            "compiled": compiled["objects_created"],
            "mates": stored.get("mates"),
            "socket_pairs": stored.get("socket_pairs"),
            "has_solids": "solids" in extracted,
        }}))
        """,
    )
    assert payload["ok"] is True
    assert payload["mates"] and payload["mates"][0]["name"] == "Pin", payload
    assert payload["socket_pairs"] == [["Pin", "Block"]], payload
    print("[PASS] test_compile_assembly_without_solids")


def test_extract_freeze_uvs(blinder_bin: str) -> None:
    payload = launch_script(
        blinder_bin,
        f"""
        import json
        import blinder
        from blinder.worker import BlinderWorker, WorkerConfig

        blinder.compile_scene_ir({{
            "schema_version": "1.0",
            "name": "UvCube",
            "objects": [{{"name": "Hero", "kind": "cube", "params": {{"size": 1.0}}, "location": [0, 0, 0.5]}}],
        }}, clear=True)
        extracted = blinder.extract_scene_ir(freeze_uvs=True)
        hero = extracted["objects"][0]
        worker = BlinderWorker(WorkerConfig())
        via_worker = worker.dispatch("scene_ir.extract", {{"freeze_uvs": True}})
        print({MARKER!r} + json.dumps({{
            "ok": True,
            "kind": hero.get("kind"),
            "has_uvs": bool(hero.get("uv_layers") or hero.get("uvs")),
            "worker_kind": via_worker["objects"][0].get("kind"),
        }}))
        """,
    )
    assert payload["kind"] == "mesh", payload
    assert payload["worker_kind"] == "mesh", payload
    print("[PASS] test_extract_freeze_uvs")


def test_duplicate_runtime_ids(blinder_bin: str) -> None:
    payload = launch_script(
        blinder_bin,
        f"""
        import json
        import blinder
        from blinder.scene_ir import live_runtime_metadata

        blinder.compile_scene_ir({{
            "schema_version": "1.0",
            "name": "RuntimeDup",
            "objects": [{{"name": "Hero", "kind": "cube", "params": {{"size": 1.0}}}}],
            "runtime": {{
                "scene": {{"id": "scene", "components": {{}}}},
                "nodes": [{{"id": "hero", "name": "Hero", "components": {{"game:role": "hero"}}}}],
            }},
        }}, clear=True)
        blinder.duplicate("Hero", name="HeroCopy")
        diagnostic = None
        try:
            live_runtime_metadata()
        except ValueError as exc:
            diagnostic = str(exc)
        extracted = blinder.extract_scene_ir()
        runtime = extracted.get("runtime") or {{}}
        ids = []
        for obj in blinder.list_objects():
            if "blinder_runtime_id" in obj:
                ids.append(obj["blinder_runtime_id"])
        print({MARKER!r} + json.dumps({{
            "ok": True,
            "diagnostic": diagnostic,
            "runtime_nodes": runtime.get("nodes"),
            "ids": ids,
            "unique": len(ids) == len(set(ids)),
        }}))
        """,
    )
    assert payload["diagnostic"], payload
    assert "hero" in payload["diagnostic"]
    assert "exactly one live object" in payload["diagnostic"]
    assert payload["runtime_nodes"], payload
    assert payload["runtime_nodes"][0]["id"] == "hero"
    assert payload["runtime_nodes"][0]["components"]["game:role"] == "hero"
    assert payload["unique"] is True, payload
    print("[PASS] test_duplicate_runtime_ids")


def test_scene_diff_new_buckets(blinder_bin: str) -> None:
    payload = launch_script(
        blinder_bin,
        f"""
        import json
        from blinder.scene_diff import diff_scene

        before = {{
            "schema_version": "1.1",
            "name": "DiffA",
            "frame_rate": {{"fps": 24, "fps_base": 1.0}},
            "objects": [{{"name": "Hero", "kind": "cube", "params": {{"size": 1.0}}}}],
            "animation": [{{"type": "keyframes", "target": "Hero", "keyframes": [{{"frame": 1, "location": [0, 0, 0]}}]}}],
            "rigs": [{{"name": "Arm", "bones": []}}],
            "booleans": [],
            "node_groups": {{}},
            "runtime": {{"scene": {{"id": "a", "components": {{}}}}, "nodes": []}},
            "lighting": {{"preset": "studio"}},
            "lookdev": {{"exposure": 0.0}},
            "metadata": {{"tags": ["a"]}},
            "simulation": {{"groom": "A"}},
            "motion_blur": {{"use_motion_blur": False, "shutter": 0.5}},
        }}
        after = json.loads(json.dumps(before))
        after["animation"][0]["keyframes"][0]["frame"] = 8
        after["rigs"][0]["name"] = "Arm"
        after["rigs"].append({{"name": "Leg", "bones": []}})
        after["booleans"] = [{{"target": "Hero", "cutters": ["Cutter"], "operation": "difference"}}]
        after["node_groups"] = {{"Scatter": {{"nodes": [], "links": []}}}}
        after["runtime"]["scene"]["id"] = "b"
        after["lighting"] = {{"preset": "outdoor"}}
        after["lookdev"] = {{"exposure": 0.4}}
        after["metadata"] = {{"tags": ["b"]}}
        after["frame_rate"] = {{"fps": 30, "fps_base": 1.0}}
        after["simulation"] = {{"groom": "B"}}
        after["motion_blur"] = {{"use_motion_blur": True, "shutter": 0.25}}
        report = diff_scene(before=before, after=after)
        print({MARKER!r} + json.dumps({{
            "ok": True,
            "identical": report["summary"]["identical"],
            "sections": sorted(report["summary"]["counts_by_section"]),
            "animation": report["animation"]["modified"],
            "rigs_added": [item["name"] for item in report["rigs"]["added"]],
            "booleans_added": len(report["booleans"]["added"]),
            "node_groups_added": [item["name"] for item in report["node_groups"]["added"]],
            "runtime_modified": [item["name"] for item in report["runtime"]["modified"]],
            "lighting_modified": [item["name"] for item in report["lighting"]["modified"]],
            "lookdev_modified": [item["name"] for item in report["lookdev"]["modified"]],
            "metadata_modified": [item["name"] for item in report["metadata"]["modified"]],
            "frame_rate_modified": [item["name"] for item in report["frame_rate"]["modified"]],
            "simulation_modified": [item["name"] for item in report["simulation"]["modified"]],
            "motion_blur_modified": [item["name"] for item in report["motion_blur"]["modified"]],
            "legacy": all(key in report for key in ("objects", "materials", "cameras", "lights", "constraints", "exports", "solids")),
        }}))
        """,
    )
    assert payload["identical"] is False
    assert payload["legacy"] is True
    for section in (
        "animation", "rigs", "booleans", "node_groups", "runtime", "lighting",
        "lookdev", "metadata", "frame_rate", "simulation", "motion_blur",
    ):
        assert section in payload["sections"], payload
    assert payload["animation"], payload
    assert "Leg" in payload["rigs_added"]
    assert payload["booleans_added"] == 1
    assert "Scatter" in payload["node_groups_added"]
    assert payload["runtime_modified"]
    assert payload["lighting_modified"]
    assert payload["lookdev_modified"]
    assert payload["metadata_modified"]
    assert payload["frame_rate_modified"]
    assert payload["simulation_modified"]
    assert payload["motion_blur_modified"]
    print("[PASS] test_scene_diff_new_buckets")


def main() -> int:
    if len(sys.argv) != 2:
        raise SystemExit("usage: scene_ir_v11_integrity_test.py /path/to/blinder")
    blinder_bin = sys.argv[1]
    test_checkpoint_restore_after_load(blinder_bin)
    test_bundle_v11_recipe(blinder_bin)
    test_compile_assembly_without_solids(blinder_bin)
    test_extract_freeze_uvs(blinder_bin)
    test_duplicate_runtime_ids(blinder_bin)
    test_scene_diff_new_buckets(blinder_bin)
    print("\nALL SCENE IR V1.1 INTEGRITY TESTS PASSED.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
