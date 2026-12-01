#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end tests for Blinder Phase 5 export profiles and pre-export asset QA.

Usage:
    python3 tests/blinder/phase5_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import queue
import shutil
import subprocess
import sys
import tempfile
import textwrap
import threading
import time
from typing import Any


MARKER = "BLINDER_PHASE5_JSON:"

ERR_INVALID_PARAMS = -32602
ERR_VALIDATION = -32005

STARTUP_TIMEOUT_S = 180.0
RPC_TIMEOUT_S = 180.0


def run_blinder(
    blinder_bin: str,
    args: list[str],
    timeout: int = 180,
) -> tuple[subprocess.CompletedProcess[str], float]:
    start = time.monotonic()
    proc = subprocess.run(
        [blinder_bin, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    elapsed = time.monotonic() - start
    return proc, elapsed


def extract_json_marker(stdout: str, marker: str = MARKER) -> dict[str, Any]:
    found: dict[str, Any] | None = None
    for line in stdout.splitlines():
        if line.startswith(marker):
            found = json.loads(line[len(marker):])
    if found is None:
        raise AssertionError(f"Expected marker {marker!r} in stdout.\nSTDOUT:\n{stdout}")
    return found


def launch_script(
    blinder_bin: str,
    source: str,
    *,
    timeout: int = 240,
) -> tuple[dict[str, Any], float, str]:
    tmp = tempfile.mkdtemp(prefix="blinder_phase5_")
    try:
        script_path = os.path.join(tmp, "script.py")
        header = f"OUTDIR = {tmp!r}\n"
        with open(script_path, "w", encoding="utf-8") as fh:
            fh.write(header + textwrap.dedent(source).lstrip("\n"))
        proc, elapsed = run_blinder(blinder_bin, ["--python", script_path], timeout=timeout)
        if proc.returncode != 0:
            raise AssertionError(
                f"script failed ({proc.returncode}) in {elapsed:.3f}s:\n"
                f"STDOUT:\n{proc.stdout}\nSTDERR:\n{proc.stderr}"
            )
        return extract_json_marker(proc.stdout), elapsed, tmp
    except Exception:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def sha256_file(path: str) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        while True:
            chunk = fh.read(65536)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest()


class StdioRpcClient:
    """Minimal JSON-RPC 2.0 client for `blinder -c serve` over stdio."""

    def __init__(self, blinder_bin: str, extra_args: list[str] | None = None) -> None:
        cmd = [blinder_bin, "-c", "serve", *(extra_args or [])]
        self.proc = subprocess.Popen(
            cmd,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )
        self._stdout_q: queue.Queue[str | None] = queue.Queue()
        self._stderr_lines: list[str] = []
        self._next_id = 0

        def _pump_stdout() -> None:
            assert self.proc.stdout is not None
            for line in self.proc.stdout:
                self._stdout_q.put(line)
            self._stdout_q.put(None)

        def _pump_stderr() -> None:
            assert self.proc.stderr is not None
            for line in self.proc.stderr:
                self._stderr_lines.append(line)

        self._t_out = threading.Thread(target=_pump_stdout, daemon=True)
        self._t_err = threading.Thread(target=_pump_stderr, daemon=True)
        self._t_out.start()
        self._t_err.start()

    @property
    def stderr_text(self) -> str:
        return "".join(self._stderr_lines)

    def call(self, method: str, params: dict[str, Any] | None = None, *, timeout: float = RPC_TIMEOUT_S) -> dict[str, Any]:
        self._next_id += 1
        req_id = self._next_id
        payload = {"jsonrpc": "2.0", "id": req_id, "method": method, "params": params or {}}
        assert self.proc.stdin is not None
        self.proc.stdin.write(json.dumps(payload) + "\n")
        self.proc.stdin.flush()
        try:
            line = self._stdout_q.get(timeout=timeout)
        except queue.Empty as exc:
            raise AssertionError(
                f"Timed out waiting for RPC {method!r} response.\nSTDERR:\n{self.stderr_text}"
            ) from exc
        if line is None:
            raise AssertionError(f"Worker EOF on RPC {method!r}.\nSTDERR:\n{self.stderr_text}")
        resp = json.loads(line)
        if resp.get("id") != req_id:
            raise AssertionError(f"Mismatched RPC id {resp.get('id')} != {req_id}: {resp}")
        return resp

    def close(self) -> None:
        try:
            if self.proc.poll() is None:
                self.call("shutdown", timeout=15.0)
                self.proc.wait(timeout=15.0)
        except Exception:
            self.proc.kill()
            self.proc.wait(timeout=10.0)


def test_qa_presets_and_defect_detection(blinder_bin: str) -> None:
    script = r"""
    import json, os, bpy, bmesh, blinder

    # 1. Clean PBR cube passes all 5 built-in QA presets with zero errors & warnings.
    cube = blinder.create_cube("CleanCube", size=2.0, calc_uvs=True)
    pbr = blinder.create_pbr_material("CleanPBR", base_color=(0.3, 0.6, 0.8), roughness=0.4)
    blinder.assign_material(cube, pbr)

    clean_reports = {}
    for preset in sorted(blinder.QA_PRESETS.keys()):
        clean_reports[preset] = blinder.validate_asset(targets=[cube], preset=preset)

    # 2. Open plane fails print_3d (not_watertight, open_boundary) but passes raw_mesh.
    plane = blinder.create_plane("OpenPlane", size=2.0, calc_uvs=True)
    plane_print = blinder.validate_asset(targets=[plane], preset="print_3d")
    plane_raw = blinder.validate_asset(targets=[plane], preset="raw_mesh")

    # 3. Missing UVs and missing material fail game_realtime & web_gltf.
    bare = blinder.create_cube("BareCube", size=2.0, calc_uvs=False)
    bare_game = blinder.validate_asset(targets=[bare], preset="game_realtime")

    # 4. Empty material slot fails game_realtime.
    empty_slot = blinder.create_cube("EmptySlotCube", size=2.0, calc_uvs=True)
    empty_slot.data.materials.append(None)
    empty_slot_rep = blinder.validate_asset(targets=[empty_slot], preset="game_realtime")

    # 5. Non-Principled shader fails web_gltf (error) and warns in game_realtime.
    non_pbr_mat = bpy.data.materials.new("DiffuseOnly")
    non_pbr_mat.use_nodes = True
    nt = non_pbr_mat.node_tree
    nt.nodes.clear()
    diff = nt.nodes.new("ShaderNodeBsdfDiffuse")
    out = nt.nodes.new("ShaderNodeOutputMaterial")
    nt.links.new(diff.outputs["BSDF"], out.inputs["Surface"])
    non_pbr_cube = blinder.create_cube("NonPbrCube", size=2.0, calc_uvs=True)
    blinder.assign_material(non_pbr_cube, non_pbr_mat)
    non_pbr_web = blinder.validate_asset(targets=[non_pbr_cube], preset="web_gltf")
    non_pbr_game = blinder.validate_asset(targets=[non_pbr_cube], preset="game_realtime")

    # 6. Missing texture file fails web_gltf; valid generated/packed/disk texture passes.
    missing_tex_mat = blinder.create_pbr_material("MissingTexMat")
    mnt = missing_tex_mat.node_tree
    mbsdf = next(n for n in mnt.nodes if n.type == "BSDF_PRINCIPLED")
    tex_node = mnt.nodes.new("ShaderNodeTexImage")
    missing_img = bpy.data.images.new("MissingImg", width=4, height=4)
    missing_img.source = "FILE"
    missing_img.filepath = os.path.join(OUTDIR, "does_not_exist_albedo.png")
    tex_node.image = missing_img
    mnt.links.new(tex_node.outputs["Color"], mbsdf.inputs["Base Color"])
    missing_tex_cube = blinder.create_cube("MissingTexCube", size=2.0, calc_uvs=True)
    blinder.assign_material(missing_tex_cube, missing_tex_mat)
    missing_tex_rep = blinder.validate_asset(targets=[missing_tex_cube], preset="web_gltf")

    # Save a real PNG to disk and verify texture check now passes.
    real_tex_path = os.path.join(OUTDIR, "valid_albedo.png")
    real_img = bpy.data.images.new("ValidImg", width=8, height=8)
    real_img.pixels = [0.5, 0.5, 0.5, 1.0] * 64
    real_img.filepath_raw = real_tex_path
    real_img.file_format = "PNG"
    real_img.save()
    loaded_img = bpy.data.images.load(real_tex_path)
    tex_node.image = loaded_img
    valid_tex_rep = blinder.validate_asset(targets=[missing_tex_cube], preset="web_gltf")

    # 7. Inverted normals vs negative scale.
    inv_cube = blinder.create_cube("InvertedCube", size=2.0, calc_uvs=True)
    blinder.assign_material(inv_cube, pbr)
    blinder.recalc_normals(inv_cube, inside=True)
    inv_rep = blinder.validate_asset(targets=[inv_cube], preset="game_realtime")

    neg_cube = blinder.create_cube("NegScaleCube", size=2.0, scale=(-1.0, 1.0, 1.0), calc_uvs=True)
    blinder.assign_material(neg_cube, pbr)
    neg_rep = blinder.validate_asset(targets=[neg_cube], preset="game_realtime")

    # 8. Non-finite NaN vertex coordinate caught safely without crashing.
    nan_cube = blinder.create_cube("NanCube", size=2.0, calc_uvs=True)
    nan_cube.data.vertices[0].co.x = float("nan")
    nan_rep = blinder.validate_asset(targets=[nan_cube], preset="raw_mesh")

    # 9. Explicit budgets, fail_on_warnings, and rule overrides.
    budget_fail = blinder.validate_asset(targets=[cube], preset="game_realtime", max_triangles=8)
    unapplied_cube = blinder.create_cube("ScaledCube", size=2.0, scale=(2.0, 1.0, 1.0), calc_uvs=True)
    blinder.assign_material(unapplied_cube, pbr)
    warn_pass = blinder.validate_asset(targets=[unapplied_cube], preset="game_realtime", fail_on_warnings=False)
    warn_fail = blinder.validate_asset(targets=[unapplied_cube], preset="game_realtime", fail_on_warnings=True)
    rule_override = blinder.validate_asset(
        targets=[unapplied_cube],
        preset="game_realtime",
        rules={"disallow_unapplied_scale": None},
        fail_on_warnings=True,
    )

    # 10. Invalid preset/rule/empty targets/NaN limits raise ValueError.
    err_flags = {}
    for label, fn in [
        ("bad_preset", lambda: blinder.validate_asset(preset="nope")),
        ("bad_rule", lambda: blinder.validate_asset(rules={"no_such_rule": "error"})),
        ("bad_sev", lambda: blinder.validate_asset(rules={"require_uvs": "fatal"})),
        ("empty_targets", lambda: blinder.validate_asset(targets=[])),
        ("nan_min_dim", lambda: blinder.validate_asset(min_dimension=float("nan"))),
    ]:
        try:
            fn()
            err_flags[label] = False
        except ValueError:
            err_flags[label] = True

    # 10b. Missing texture inside a nested ShaderNodeGroup is detected.
    grp_tree = bpy.data.node_groups.new("NestedTexGroup", "ShaderNodeTree")
    grp_tree.interface.new_socket(name="Color", in_out="OUTPUT", socket_type="NodeSocketColor")
    grp_out = grp_tree.nodes.new("NodeGroupOutput")
    grp_tex = grp_tree.nodes.new("ShaderNodeTexImage")
    grp_missing_img = bpy.data.images.new("GroupMissingImg", width=4, height=4)
    grp_missing_img.source = "FILE"
    grp_missing_img.filepath = os.path.join(OUTDIR, "group_missing.png")
    grp_tex.image = grp_missing_img
    grp_tree.links.new(grp_tex.outputs["Color"], grp_out.inputs["Color"])

    grp_mat = blinder.create_pbr_material("GroupMat")
    gnt = grp_mat.node_tree
    gbsdf = next(n for n in gnt.nodes if n.type == "BSDF_PRINCIPLED")
    grp_node = gnt.nodes.new("ShaderNodeGroup")
    grp_node.node_tree = grp_tree
    gnt.links.new(grp_node.outputs["Color"], gbsdf.inputs["Base Color"])
    grp_cube = blinder.create_cube("GroupCube", size=2.0, calc_uvs=True)
    blinder.assign_material(grp_cube, grp_mat)
    grp_tex_rep = blinder.validate_asset(targets=[grp_cube], preset="web_gltf")

    # 11. Empty scene fails require_meshes.
    blinder.clear_scene()
    empty_scene_rep = blinder.validate_asset(preset="game_realtime")

    print("BLINDER_PHASE5_JSON:" + json.dumps({
        "clean_reports": {k: {"passed": v["passed"], "errors": v["summary"]["error_count"], "warnings": v["summary"]["warning_count"]} for k, v in clean_reports.items()},
        "plane_print": plane_print,
        "plane_raw": plane_raw,
        "bare_game": bare_game,
        "empty_slot_rep": empty_slot_rep,
        "non_pbr_web": non_pbr_web,
        "non_pbr_game": non_pbr_game,
        "missing_tex_rep": missing_tex_rep,
        "valid_tex_rep": valid_tex_rep,
        "inv_rep": inv_rep,
        "neg_rep": neg_rep,
        "nan_rep": nan_rep,
        "budget_fail": budget_fail,
        "warn_pass": warn_pass,
        "warn_fail": warn_fail,
        "rule_override": rule_override,
        "err_flags": err_flags,
        "grp_tex_rep": grp_tex_rep,
        "empty_scene_rep": empty_scene_rep,
    }))
    """
    data, elapsed, tmp = launch_script(blinder_bin, script)
    try:
        for preset, info in data["clean_reports"].items():
            assert info["passed"] and info["errors"] == 0 and info["warnings"] == 0, f"CleanCube failed {preset}: {info}"

        plane_print_codes = {f["code"] for f in data["plane_print"]["findings"] if f["severity"] == "error"}
        assert not data["plane_print"]["passed"]
        assert {"not_watertight", "open_boundary"}.issubset(plane_print_codes), plane_print_codes
        assert data["plane_raw"]["passed"]

        bare_err_codes = {f["code"] for f in data["bare_game"]["findings"] if f["severity"] == "error"}
        assert not data["bare_game"]["passed"]
        assert {"missing_uvs", "missing_material"}.issubset(bare_err_codes), bare_err_codes

        slot_err_codes = {f["code"] for f in data["empty_slot_rep"]["findings"] if f["severity"] == "error"}
        assert not data["empty_slot_rep"]["passed"]
        assert "empty_material_slot" in slot_err_codes

        assert not data["non_pbr_web"]["passed"]
        assert any(f["code"] == "missing_principled_bsdf" and f["severity"] == "error" for f in data["non_pbr_web"]["findings"])
        assert data["non_pbr_game"]["passed"]
        assert any(f["code"] == "missing_principled_bsdf" and f["severity"] == "warning" for f in data["non_pbr_game"]["findings"])

        assert not data["missing_tex_rep"]["passed"]
        assert any(f["code"] == "missing_texture" and f["severity"] == "error" for f in data["missing_tex_rep"]["findings"])
        assert data["valid_tex_rep"]["passed"], data["valid_tex_rep"]

        inv_codes = {f["code"] for f in data["inv_rep"]["findings"] if f["severity"] == "error"}
        assert "inverted_normals" in inv_codes, inv_codes

        neg_codes = {f["code"] for f in data["neg_rep"]["findings"] if f["severity"] == "error"}
        assert "negative_scale" in neg_codes and "inverted_normals" not in neg_codes, neg_codes

        nan_codes = {f["code"] for f in data["nan_rep"]["findings"] if f["severity"] == "error"}
        assert not data["nan_rep"]["passed"] and "non_finite_geometry" in nan_codes, nan_codes

        assert not data["budget_fail"]["passed"]
        assert any(f["code"] == "triangle_budget_exceeded" and f["severity"] == "error" for f in data["budget_fail"]["findings"])

        assert data["warn_pass"]["passed"] and data["warn_pass"]["summary"]["warning_count"] == 1
        assert not data["warn_fail"]["passed"]
        assert data["rule_override"]["passed"] and data["rule_override"]["summary"]["warning_count"] == 0

        assert all(data["err_flags"].values()), data["err_flags"]
        assert not data["grp_tex_rep"]["passed"]
        assert any(f["code"] == "missing_texture" for f in data["grp_tex_rep"]["findings"]), data["grp_tex_rep"]
        assert not data["empty_scene_rep"]["passed"]
        assert any(f["code"] == "no_meshes" for f in data["empty_scene_rep"]["findings"])

        print(f"[PASS] test_qa_presets_and_defect_detection ({elapsed:.3f}s): 5 presets, texture/shader/NaN/topology/budget gates verified")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_export_profiles_catalog_and_all_formats(blinder_bin: str) -> None:
    script = r"""
    import json, os, bpy, blinder

    profiles = blinder.list_export_profiles()
    single_prof = blinder.get_export_profile("gltf_game")

    # Build a clean PBR hero cube with a Bevel modifier and an image texture
    # (to verify evaluated modifier export + glTF separate texture sidecar detection).
    hero = blinder.create_cube("HeroAsset", size=2.0, calc_uvs=True)
    blinder.add_modifier(hero, "BEVEL", width=0.15, segments=1)
    mat = blinder.create_pbr_material("HeroMat", base_color=(0.8, 0.25, 0.15), metallic=0.2, roughness=0.35)
    tex_path = os.path.join(OUTDIR, "hero_albedo.png")
    tex_img = bpy.data.images.new("HeroAlbedo", width=8, height=8)
    tex_img.pixels = [0.8, 0.25, 0.15, 1.0] * 64
    tex_img.filepath_raw = tex_path
    tex_img.file_format = "PNG"
    tex_img.save()
    loaded_tex = bpy.data.images.load(tex_path)
    nt = mat.node_tree
    bsdf = next(n for n in nt.nodes if n.type == "BSDF_PRINCIPLED")
    tex_node = nt.nodes.new("ShaderNodeTexImage")
    tex_node.image = loaded_tex
    nt.links.new(tex_node.outputs["Color"], bsdf.inputs["Base Color"])
    blinder.assign_material(hero, mat)

    exported = {}
    targets_to_export = [
        ("gltf_glb", os.path.join(OUTDIR, "hero_glb.glb"), {"write_manifest": True}),
        ("gltf_separate", os.path.join(OUTDIR, "sep", "hero_sep.gltf"), {}),
        ("gltf_game", os.path.join(OUTDIR, "hero_game.glb"), {}),
        ("fbx_standard", os.path.join(OUTDIR, "hero_std.fbx"), {}),
        ("fbx_unreal", os.path.join(OUTDIR, "hero_unreal.fbx"), {}),
        ("fbx_unity", os.path.join(OUTDIR, "hero_unity.fbx"), {}),
        ("obj_standard", os.path.join(OUTDIR, "hero.obj"), {}),
        ("stl_standard", os.path.join(OUTDIR, "hero_m.stl"), {}),
        ("stl_print_mm", os.path.join(OUTDIR, "hero_mm.stl"), {}),
        ("ply_standard", os.path.join(OUTDIR, "hero.ply"), {}),
    ]
    for prof_name, path, extra in targets_to_export:
        res = blinder.export_asset(path, profile=prof_name, targets=[hero], **extra)
        exported[prof_name] = res

    # Extension inference (profile=None) + auto-extension append (no ext given with explicit profile).
    inferred_res = blinder.export_asset(os.path.join(OUTDIR, "inferred.glb"), targets=[hero])
    auto_ext_res = blinder.export_asset(os.path.join(OUTDIR, "auto_ext"), profile="ply_standard", targets=[hero])

    # Verify USD profile behavior (either graceful RuntimeError when WITH_USD=OFF or real export when ON).
    usd_available = profiles["usd_standard"]["available"]
    usd_status = {"available": usd_available}
    if usd_available:
        usd_res = blinder.export_asset(os.path.join(OUTDIR, "hero.usdc"), profile="usd_standard", targets=[hero])
        usd_status["size_bytes"] = usd_res["size_bytes"]
    else:
        for label, fn in [
            ("export_usd", lambda: blinder.export_usd(os.path.join(OUTDIR, "hero.usdc"), targets=[hero])),
            ("export_asset_usd", lambda: blinder.export_asset(os.path.join(OUTDIR, "hero.usdc"), profile="usd_standard", targets=[hero])),
        ]:
            try:
                fn()
                usd_status[label] = "unexpected_success"
            except RuntimeError as exc:
                usd_status[label] = str(exc)

    # Error handling for mismatched extension and forbidden options.
    validation_errors = {}
    for label, fn in [
        ("bad_ext", lambda: blinder.export_asset(os.path.join(OUTDIR, "wrong.fbx"), profile="gltf_glb", targets=[hero])),
        ("bad_profile", lambda: blinder.export_asset(os.path.join(OUTDIR, "x.glb"), profile="does_not_exist", targets=[hero])),
        ("override_filepath", lambda: blinder.export_asset(os.path.join(OUTDIR, "x.glb"), profile="gltf_glb", targets=[hero], options={"filepath": "/tmp/evil.glb"})),
        ("override_sel", lambda: blinder.export_asset(os.path.join(OUTDIR, "x.glb"), profile="gltf_glb", targets=[hero], options={"use_selection": False})),
        ("unknown_opt", lambda: blinder.export_asset(os.path.join(OUTDIR, "x.glb"), profile="gltf_glb", targets=[hero], options={"no_such_option": True})),
    ]:
        try:
            fn()
            validation_errors[label] = False
        except ValueError:
            validation_errors[label] = True

    # Round-trip checks: re-import STL meters vs STL mm and glTF game to confirm scale and applied Bevel!
    blinder.clear_scene()
    bpy.ops.wm.stl_import(filepath=exported["stl_standard"]["filepath"])
    stl_m_dims = blinder.bounds(blinder.list_objects(object_type="MESH")[0])["dimensions"]

    blinder.clear_scene()
    bpy.ops.wm.stl_import(filepath=exported["stl_print_mm"]["filepath"])
    stl_mm_dims = blinder.bounds(blinder.list_objects(object_type="MESH")[0])["dimensions"]

    blinder.clear_scene()
    bpy.ops.import_scene.gltf(filepath=exported["gltf_game"]["filepath"])
    gltf_meshes = blinder.list_objects(object_type="MESH")
    gltf_verts = len(gltf_meshes[0].data.vertices) if gltf_meshes else 0

    print("BLINDER_PHASE5_JSON:" + json.dumps({
        "profile_names": sorted(profiles.keys()),
        "single_prof_format": single_prof["format"],
        "exported": exported,
        "inferred_profile": inferred_res["profile"],
        "auto_ext_path": auto_ext_res["filepath"],
        "usd_status": usd_status,
        "validation_errors": validation_errors,
        "stl_m_dims": stl_m_dims,
        "stl_mm_dims": stl_mm_dims,
        "gltf_verts": gltf_verts,
    }))
    """
    data, elapsed, tmp = launch_script(blinder_bin, script)
    try:
        expected_profiles = [
            "fbx_standard",
            "fbx_unity",
            "fbx_unreal",
            "gltf_draco",
            "gltf_game",
            "gltf_glb",
            "gltf_separate",
            "obj_standard",
            "ply_standard",
            "stl_print_mm",
            "stl_standard",
            "usd_arkit",
            "usd_ascii",
            "usd_standard",
        ]
        assert data["profile_names"] == expected_profiles, data["profile_names"]
        assert data["single_prof_format"] == "GLTF"

        exported = data["exported"]
        # Verify binary magic headers, file sizes, SHA256 hashes, sidecar files, and manifest!
        for name, info in exported.items():
            path = info["filepath"]
            assert os.path.isfile(path), f"Missing exported file for {name}: {path}"
            assert os.path.getsize(path) == info["size_bytes"] > 0
            assert sha256_file(path) == info["sha256"], f"SHA256 mismatch for {name}"
            assert info["qa"]["passed"], f"QA failed for {name}: {info['qa']}"

        with open(exported["gltf_glb"]["filepath"], "rb") as fh:
            assert fh.read(4) == b"glTF"
        manifest_path = exported["gltf_glb"]["manifest_path"]
        assert manifest_path and os.path.isfile(manifest_path)
        manifest = json.loads(open(manifest_path, "r", encoding="utf-8").read())
        assert manifest["sha256"] == exported["gltf_glb"]["sha256"]
        assert manifest["profile"] == "gltf_glb"

        # gltf_separate produces valid JSON .gltf + .bin + texture image sidecars.
        gltf_json = json.loads(open(exported["gltf_separate"]["filepath"], "r", encoding="utf-8").read())
        assert "asset" in gltf_json and gltf_json["asset"]["version"] == "2.0"
        sep_sidecars = exported["gltf_separate"]["sidecar_files"]
        assert any(p.endswith(".bin") for p in sep_sidecars), sep_sidecars
        assert any(p.endswith(".png") for p in sep_sidecars), sep_sidecars

        # FBX binary magic across standard, unreal, and unity (including bake_space_transform=True).
        for fbx_prof in ("fbx_standard", "fbx_unreal", "fbx_unity"):
            with open(exported[fbx_prof]["filepath"], "rb") as fh:
                assert fh.read(18) == b"Kaydara FBX Binary", fbx_prof

        # OBJ + MTL sidecar.
        assert any(p.endswith(".mtl") for p in exported["obj_standard"]["sidecar_files"])

        # PLY header.
        with open(exported["ply_standard"]["filepath"], "rb") as fh:
            assert fh.read(4) == b"ply\n"

        # STL meters (2m) vs STL print mm (2000mm).
        for d in data["stl_m_dims"]:
            assert abs(d - 2.0) < 0.05, data["stl_m_dims"]
        for d in data["stl_mm_dims"]:
            assert abs(d - 2000.0) < 10.0, data["stl_mm_dims"]

        # Bevel modifier was applied on gltf_game export (> 8 cube vertices -> 24 beveled corners).
        assert data["gltf_verts"] >= 24, data["gltf_verts"]

        assert data["inferred_profile"] == "gltf_glb"
        assert data["auto_ext_path"].endswith(".ply") and os.path.isfile(data["auto_ext_path"])

        usd_status = data["usd_status"]
        if not usd_status["available"]:
            assert "WITH_USD=OFF" in usd_status["export_usd"], usd_status
            assert "WITH_USD=OFF" in usd_status["export_asset_usd"], usd_status
        else:
            assert usd_status["size_bytes"] > 0

        assert all(data["validation_errors"].values()), data["validation_errors"]

        print(
            f"[PASS] test_export_profiles_catalog_and_all_formats ({elapsed:.3f}s): "
            f"10 live profiles + manifest + STL 1000x mm scale + USD ({'ON' if usd_status['available'] else 'OFF guard'})"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_qa_gating_and_selection_invariants(blinder_bin: str) -> None:
    script = r"""
    import json, os, bpy, blinder

    # Create Sentinel (selected & active) and a defective mesh (no UVs, no material).
    sentinel = blinder.create_cube("Sentinel", size=1.0, location=(10.0, 0.0, 0.0), calc_uvs=True)
    bad = blinder.create_cube("DefectiveMesh", size=2.0, calc_uvs=False)

    vl = bpy.context.view_layer
    for o in vl.objects:
        o.select_set(False)
    sentinel.select_set(True)
    vl.objects.active = sentinel

    # 1. Strict QA blocks export and writes NO file.
    blocked_path = os.path.join(OUTDIR, "blocked.glb")
    strict_blocked = False
    strict_error_codes = []
    try:
        blinder.export_asset(blocked_path, profile="gltf_glb", targets=[bad], qa_strict=True)
    except blinder.AssetValidationError as exc:
        strict_blocked = True
        strict_error_codes = sorted({f["code"] for f in exc.report["findings"] if f["severity"] == "error"})
    blocked_exists = os.path.exists(blocked_path)

    # 2. Advisory QA (qa_strict=False) writes the file and attaches the failing QA report.
    advisory_path = os.path.join(OUTDIR, "advisory.glb")
    advisory_res = blinder.export_asset(advisory_path, profile="gltf_glb", targets=[bad], qa_strict=False)

    # 3. Strict print_3d blocks open plane on stl_print_mm.
    open_plane = blinder.create_plane("OpenPlane", size=2.0)
    stl_blocked_path = os.path.join(OUTDIR, "open_plane.stl")
    stl_blocked = False
    try:
        blinder.export_asset(stl_blocked_path, profile="stl_print_mm", targets=[open_plane], qa_strict=True)
    except blinder.AssetValidationError as exc:
        stl_blocked = any(f["code"] == "not_watertight" for f in exc.report["findings"])
    stl_blocked_exists = os.path.exists(stl_blocked_path)

    # 4. Scoped target export exports ONLY target and preserves Sentinel selection + active object.
    export_only = blinder.create_cube("TargetOnly", size=2.0, calc_uvs=True)
    mat = blinder.create_pbr_material("OnlyMat", base_color=(0.2, 0.7, 0.3))
    blinder.assign_material(export_only, mat)
    scoped_path = os.path.join(OUTDIR, "scoped.glb")
    blinder.export_asset(scoped_path, profile="gltf_glb", targets=[export_only], qa_strict=True)

    sel_after = sorted(o.name for o in vl.objects if o.select_get())
    active_after = vl.objects.active.name if vl.objects.active else None

    # Re-import scoped GLB into a clean scene to confirm ONLY TargetOnly was exported.
    blinder.clear_scene()
    bpy.ops.import_scene.gltf(filepath=scoped_path)
    reimported_names = sorted(o.name for o in blinder.list_objects(object_type="MESH"))

    print("BLINDER_PHASE5_JSON:" + json.dumps({
        "strict_blocked": strict_blocked,
        "strict_error_codes": strict_error_codes,
        "blocked_exists": blocked_exists,
        "advisory_passed": advisory_res["qa"]["passed"],
        "advisory_size": advisory_res["size_bytes"],
        "stl_blocked": stl_blocked,
        "stl_blocked_exists": stl_blocked_exists,
        "sel_after": sel_after,
        "active_after": active_after,
        "reimported_names": reimported_names,
    }))
    """
    data, elapsed, tmp = launch_script(blinder_bin, script)
    try:
        assert data["strict_blocked"] and not data["blocked_exists"], data
        assert {"missing_uvs", "missing_material"}.issubset(set(data["strict_error_codes"])), data
        assert not data["advisory_passed"] and data["advisory_size"] > 0, data
        assert data["stl_blocked"] and not data["stl_blocked_exists"], data
        assert data["sel_after"] == ["Sentinel"] and data["active_after"] == "Sentinel", data
        assert data["reimported_names"] == ["TargetOnly"], data

        print(f"[PASS] test_qa_gating_and_selection_invariants ({elapsed:.3f}s): strict gate blocked files, advisory exported, Sentinel held")
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_worker_phase5_rpc(blinder_bin: str) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_phase5_rpc_")
    client = StdioRpcClient(blinder_bin)
    start = time.monotonic()
    try:
        # 1. export.profiles catalog + single lookup + error handling.
        profs_resp = client.call("export.profiles")
        assert "result" in profs_resp, profs_resp
        assert "gltf_glb" in profs_resp["result"]["profiles"]
        assert "print_3d" in profs_resp["result"]["qa_presets"]

        one_resp = client.call("export.profiles", {"name": "fbx_unreal"})
        assert one_resp["result"]["profile"]["format"] == "FBX"

        bad_prof_resp = client.call("export.profiles", {"name": "no_such_profile"})
        assert bad_prof_resp["error"]["code"] == ERR_INVALID_PARAMS

        # 2. Build a bare mesh (no material) via exec, inspect with qa.validate, fail strict export.asset with -32005.
        exec_resp = client.call("exec", {"code": "blinder.create_cube('RpcAsset', size=2.0, calc_uvs=True)"})
        assert "result" in exec_resp, exec_resp

        qa_fail_resp = client.call("qa.validate", {"targets": ["RpcAsset"], "preset": "web_gltf"})
        assert "result" in qa_fail_resp, qa_fail_resp
        assert qa_fail_resp["result"]["passed"] is False
        assert any(f["code"] == "missing_material" for f in qa_fail_resp["result"]["findings"])

        blocked_glb = os.path.join(tmp, "rpc_blocked.glb")
        exp_fail_resp = client.call(
            "export.asset",
            {"filepath": blocked_glb, "profile": "gltf_glb", "targets": ["RpcAsset"], "qa_strict": True},
        )
        assert "error" in exp_fail_resp, exp_fail_resp
        assert exp_fail_resp["error"]["code"] == ERR_VALIDATION, exp_fail_resp
        assert exp_fail_resp["error"]["data"]["qa"]["passed"] is False
        assert not os.path.exists(blocked_glb)

        # 3. Assign PBR material, re-validate -> pass, export gltf_glb + manifest + stl_print_mm!
        fix_resp = client.call(
            "exec",
            {
                "code": (
                    "mat = blinder.create_pbr_material('RpcMat', base_color=(0.1, 0.5, 0.9), roughness=0.3)\n"
                    "blinder.assign_material('RpcAsset', mat)"
                )
            },
        )
        assert "result" in fix_resp, fix_resp

        qa_pass_resp = client.call("qa.validate", {"targets": ["RpcAsset"], "preset": "web_gltf"})
        assert qa_pass_resp["result"]["passed"] is True, qa_pass_resp

        ok_glb = os.path.join(tmp, "rpc_ok.glb")
        exp_glb_resp = client.call(
            "export.asset",
            {
                "filepath": ok_glb,
                "profile": "gltf_glb",
                "targets": ["RpcAsset"],
                "write_manifest": True,
            },
        )
        assert "result" in exp_glb_resp, exp_glb_resp
        glb_res = exp_glb_resp["result"]
        assert os.path.isfile(ok_glb) and glb_res["size_bytes"] > 0
        assert sha256_file(ok_glb) == glb_res["sha256"]
        assert os.path.isfile(glb_res["manifest_path"])
        assert glb_res["qa"]["passed"] is True
        assert isinstance(glb_res["reports"], list)

        ok_stl = os.path.join(tmp, "rpc_ok.stl")
        exp_stl_resp = client.call(
            "export.asset",
            {"filepath": ok_stl, "profile": "stl_print_mm", "targets": ["RpcAsset"]},
        )
        assert "result" in exp_stl_resp, exp_stl_resp
        assert os.path.isfile(ok_stl) and exp_stl_resp["result"]["size_bytes"] > 0

        # 4. Invalid RPC parameter rejection.
        missing_fp = client.call("export.asset", {"profile": "gltf_glb"})
        assert missing_fp["error"]["code"] == ERR_INVALID_PARAMS
        unknown_key = client.call("qa.validate", {"bogus_key": 123})
        assert unknown_key["error"]["code"] == ERR_INVALID_PARAMS

        elapsed = time.monotonic() - start
        print(
            f"[PASS] test_worker_phase5_rpc ({elapsed:.3f}s): "
            f"export.profiles, qa.validate, strict -32005 gate, gltf_glb ({glb_res['size_bytes']}B) + manifest + stl_print_mm"
        )
    finally:
        client.close()
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder Phase 5 export profiles & asset QA tests.")
    parser.add_argument("blinder_bin", help="Path to installed Blinder executable")
    args = parser.parse_args()

    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2

    tests = [
        test_qa_presets_and_defect_detection,
        test_export_profiles_catalog_and_all_formats,
        test_qa_gating_and_selection_invariants,
        test_worker_phase5_rpc,
    ]
    for fn in tests:
        fn(args.blinder_bin)

    print("All Blinder Phase 5 tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
