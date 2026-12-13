#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""End-to-end tests for Blinder's full OpenUSD, MaterialX, Draco, Embree, OIDN, and OpenSubdiv stack.

Pass `--require-full` on full precompiled-library builds (CI / release builds) to assert
that every capability is enabled rather than gracefully gated off.
"""

from __future__ import annotations

import argparse
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

RESULT_MARKER = "BLINDER_USD_STACK_RESULT:"


def run_blinder_expr(blinder_bin: str, code: str, timeout_s: float = 120.0) -> tuple[dict[str, Any], float]:
    t0 = time.monotonic()
    proc = subprocess.run(
        [blinder_bin, "--python-expr", code],
        capture_output=True,
        text=True,
        timeout=timeout_s,
    )
    elapsed = time.monotonic() - t0
    if proc.returncode != 0:
        raise AssertionError(
            f"Blinder exited with code {proc.returncode}\n"
            f"--- STDOUT ---\n{proc.stdout}\n"
            f"--- STDERR ---\n{proc.stderr}"
        )
    for line in proc.stdout.splitlines():
        if line.startswith(RESULT_MARKER):
            return json.loads(line[len(RESULT_MARKER) :]), elapsed
    raise AssertionError(
        f"Missing {RESULT_MARKER} in output\n"
        f"--- STDOUT ---\n{proc.stdout}\n"
        f"--- STDERR ---\n{proc.stderr}"
    )


def run_worker_info(blinder_bin: str) -> dict[str, Any]:
    req_lines = (
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "info", "params": {}}) + "\n"
        + json.dumps({"jsonrpc": "2.0", "id": 2, "method": "shutdown", "params": {}}) + "\n"
    )
    proc = subprocess.run(
        [blinder_bin, "-c", "serve"],
        input=req_lines,
        capture_output=True,
        text=True,
        timeout=60.0,
    )
    if proc.returncode != 0:
        raise AssertionError(f"Worker exited {proc.returncode}:\n{proc.stderr}")
    responses = [json.loads(line) for line in proc.stdout.splitlines() if line.strip()]
    info_resp = next(r for r in responses if r.get("id") == 1)
    return info_resp["result"]


def test_capabilities_and_profiles(blinder_bin: str, require_full: bool) -> dict[str, bool]:
    t0 = time.monotonic()
    info = run_worker_info(blinder_bin)
    bo = info["build_options"]
    caps = {
        "usd": bool(bo.get("usd", False)),
        "materialx": bool(bo.get("materialx", False)),
        "draco": bool(bo.get("draco", False)),
        "embree": bool(bo.get("embree", False)),
        "openimagedenoise": bool(bo.get("openimagedenoise", False)),
        "opensubdiv": bool(bo.get("opensubdiv", False)),
    }

    data, _ = run_blinder_expr(
        blinder_bin,
        f"""
import json, blinder
profs = blinder.list_export_profiles()
print({RESULT_MARKER!r} + json.dumps({{
    "usd_standard_avail": profs["usd_standard"]["available"],
    "usd_ascii_avail": profs["usd_ascii"]["available"],
    "usd_arkit_avail": profs["usd_arkit"]["available"],
    "gltf_draco_avail": profs["gltf_draco"]["available"],
}}))
""",
    )
    assert data["usd_standard_avail"] == caps["usd"], (data, caps)
    assert data["usd_ascii_avail"] == caps["usd"], (data, caps)
    assert data["usd_arkit_avail"] == caps["usd"], (data, caps)
    assert data["gltf_draco_avail"] == caps["draco"], (data, caps)

    if require_full:
        missing = [k for k, v in caps.items() if not v]
        assert not missing, f"--require-full failed; disabled capabilities: {missing} (caps={caps})"

    elapsed = time.monotonic() - t0
    print(f"[PASS] test_capabilities_and_profiles ({elapsed:.3f}s): {caps}")
    return caps


def test_materialx_libraries(blinder_bin: str) -> None:
    """An export alone can succeed with no shader library or with a stale build-tree fallback."""
    data, elapsed = run_blinder_expr(blinder_bin, f"""
import json
import MaterialX as mx
from MaterialX import PyMaterialXGenShader, PyMaterialXGenGlsl
from pxr import Sdr

doc = mx.createDocument()
search = mx.getDefaultDataSearchPath()
loaded = mx.loadLibraries(mx.getDefaultDataLibraryFolders(), search, doc)
name = "ND_standard_surface_surfaceshader"
definition = doc.getNodeDef(name)
if not definition:
    raise RuntimeError("Missing standard surface in " + search.asString())
node = doc.addNodeInstance(definition, "Surface")
generator = PyMaterialXGenGlsl.GlslShaderGenerator.create()
context = PyMaterialXGenShader.GenContext(generator)
context.registerSourceCodeSearchPath(search)
shader = generator.generate(node.getName(), node, context)
pixel = shader.getSourceCode("pixel")
vertex = shader.getSourceCode("vertex")
print({RESULT_MARKER!r} + json.dumps({{
    "files": sorted(loaded), "definitions": len(doc.getNodeDefs()),
    "usd_definition": Sdr.Registry().GetShaderNodeByIdentifier(name).GetResolvedDefinitionURI(),
    "stages": ["void main" in src for src in (vertex, pixel)],
    "standard_surface": "standard_surface" in pixel,
}}))
""")
    root = Path(blinder_bin).resolve().parent
    assert data["files"] and data["definitions"], data
    for filename in [*data["files"], data["usd_definition"]]:
        path = Path(filename)
        assert path.is_file() and path.resolve().is_relative_to(root), (path, root)
    assert data["stages"] == [True, True] and data["standard_surface"], data
    print(f"[PASS] MaterialX and USD shader discovery ({elapsed:.3f}s): "
          f"{len(data['files'])} libraries, {data['definitions']} definitions, vertex and pixel GLSL")


def test_usd_ascii_usdc_usdz_and_materialx_roundtrip(blinder_bin: str, caps: dict[str, bool]) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_usd_stack_")
    try:
        script = f"""
import json, os, blinder

outdir = {tmp!r}
usd_on = {caps['usd']!r}
mtlx_on = {caps['materialx']!r}

with blinder.batch():
    pedestal = blinder.create_cube("Pedestal", size=1.0, location=(0.0, 0.0, 0.5))
    blinder.add_modifier(pedestal, "BEVEL", width=0.05, segments=2)
    blinder.uv_smart_project(pedestal)
    orb = blinder.create_uv_sphere("Orb", radius=0.35, location=(0.0, 0.0, 1.35))
    blinder.uv_smart_project(orb)
    mat = blinder.create_pbr_material(
        "BrushedBronze",
        base_color=(0.72, 0.45, 0.22),
        metallic=0.85,
        roughness=0.28,
    )
    blinder.assign_material(pedestal, mat)
    blinder.assign_material(orb, mat)

result = {{"usd_on": usd_on}}

if not usd_on:
    errors = {{}}
    for name, fn in [
        ("usd_ascii", lambda: blinder.export_asset(os.path.join(outdir, "scene.usda"), profile="usd_ascii")),
        ("usd_standard", lambda: blinder.export_asset(os.path.join(outdir, "scene.usdc"), profile="usd_standard")),
        ("usd_arkit", lambda: blinder.export_asset(os.path.join(outdir, "scene.usdz"), profile="usd_arkit")),
    ]:
        try:
            fn()
            raise AssertionError(f"Expected RuntimeError for {{name}} when WITH_USD=OFF")
        except RuntimeError as exc:
            errors[name] = str(exc)
    result["off_guards"] = errors
else:
    # 1. Plain-text ASCII OpenUSD (.usda) inferred from extension AND explicit profile.
    usda_path = os.path.join(outdir, "scene.usda")
    usda_res = blinder.export_asset(usda_path, qa_preset="film_vfx")
    assert usda_res["profile"] == "usd_ascii", usda_res
    with open(usda_path, "r", encoding="utf-8") as fh:
        usda_text = fh.read()
    assert usda_text.startswith("#usda 1.0"), usda_text[:80]
    assert "UsdPreviewSurface" in usda_text, "Expected UsdPreviewSurface in .usda"
    has_mtlx_in_usda = ("mtlx" in usda_text.lower()) or ("ND_standard_surface" in usda_text) or ("MaterialX" in usda_text)

    # 2. Native pxr.Usd stage inspection inside Blinder's bundled Python.
    from pxr import Usd
    stage = Usd.Stage.Open(usda_path)
    assert stage is not None, "pxr.Usd.Stage.Open returned None"
    prim_paths = [str(p.GetPath()) for p in stage.Traverse()]
    assert any("Pedestal" in p for p in prim_paths), prim_paths
    assert any("Orb" in p for p in prim_paths), prim_paths

    # 3. Binary crate (.usdc) and Apple ARKit package (.usdz).
    usdc_path = os.path.join(outdir, "scene.usdc")
    usdc_res = blinder.export_asset(usdc_path, profile="usd_standard")
    with open(usdc_path, "rb") as fh:
        usdc_magic = fh.read(8)
    assert usdc_magic == b"PXR-USDC", usdc_magic

    usdz_path = os.path.join(outdir, "scene.usdz")
    usdz_res = blinder.export_asset(usdz_path, profile="usd_arkit")
    with open(usdz_path, "rb") as fh:
        usdz_magic = fh.read(2)
    assert usdz_magic == b"PK", usdz_magic

    # 4. Round-trip import_asset for .usda and .usdz in clean scenes.
    blinder.clear_scene()
    imp_usda = blinder.import_asset(usda_path)
    assert len(imp_usda) >= 2, [o.name for o in imp_usda]
    usda_meshes = [o for o in blinder.list_objects() if o.type == "MESH"]
    assert len(usda_meshes) == 2, [o.name for o in usda_meshes]

    blinder.clear_scene()
    imp_usdz = blinder.import_asset(usdz_path)
    usdz_meshes = [o for o in blinder.list_objects() if o.type == "MESH"]
    assert len(usdz_meshes) == 2, [o.name for o in usdz_meshes]

    result.update({{
        "usda_bytes": usda_res["size_bytes"],
        "usdc_bytes": usdc_res["size_bytes"],
        "usdz_bytes": usdz_res["size_bytes"],
        "pxr_prims": len(prim_paths),
        "has_mtlx_in_usda": has_mtlx_in_usda,
        "reimported_usda_meshes": len(usda_meshes),
        "reimported_usdz_meshes": len(usdz_meshes),
    }})

print({RESULT_MARKER!r} + json.dumps(result))
"""
        data, elapsed = run_blinder_expr(blinder_bin, script)
        if not caps["usd"]:
            assert set(data["off_guards"].keys()) == {"usd_ascii", "usd_standard", "usd_arkit"}
            print(f"[PASS] test_usd_ascii_usdc_usdz_and_materialx_roundtrip ({elapsed:.3f}s): USD OFF guards verified")
        else:
            assert data["usda_bytes"] > 0 and data["usdc_bytes"] > 0 and data["usdz_bytes"] > 0
            assert data["pxr_prims"] >= 4
            if caps["materialx"]:
                assert data["has_mtlx_in_usda"], "Expected MaterialX shader definitions in .usda"
            print(
                f"[PASS] test_usd_ascii_usdc_usdz_and_materialx_roundtrip ({elapsed:.3f}s): "
                f"usda={data['usda_bytes']}B usdc={data['usdc_bytes']}B usdz={data['usdz_bytes']}B "
                f"pxr_prims={data['pxr_prims']} mtlx={data['has_mtlx_in_usda']}"
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_draco_gltf_compression_and_roundtrip(blinder_bin: str, caps: dict[str, bool]) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_draco_stack_")
    try:
        script = f"""
import json, os, struct, blinder

outdir = {tmp!r}
draco_on = {caps['draco']!r}

with blinder.batch():
    sphere = blinder.create_uv_sphere("DenseSphere", segments=64, rings=32, radius=1.0)
    blinder.uv_smart_project(sphere)
    mat = blinder.create_pbr_material("Ceramic", base_color=(0.85, 0.85, 0.82), roughness=0.2)
    blinder.assign_material(sphere, mat)

if not draco_on:
    try:
        blinder.export_asset(os.path.join(outdir, "sphere_draco.glb"), profile="gltf_draco")
        raise AssertionError("Expected RuntimeError for gltf_draco when WITH_DRACO=OFF")
    except RuntimeError as exc:
        print({RESULT_MARKER!r} + json.dumps({{"draco_on": False, "guard": str(exc)}}))
else:
    raw_path = os.path.join(outdir, "sphere_raw.glb")
    draco_path = os.path.join(outdir, "sphere_draco.glb")
    raw_res = blinder.export_asset(raw_path, profile="gltf_glb")
    draco_res = blinder.export_asset(draco_path, profile="gltf_draco")

    # Parse GLB header + JSON chunk to verify KHR_draco_mesh_compression.
    with open(draco_path, "rb") as fh:
        magic, version, total_len = struct.unpack("<4sII", fh.read(12))
        assert magic == b"glTF" and version == 2
        chunk_len, chunk_type = struct.unpack("<I4s", fh.read(8))
        assert chunk_type == b"JSON"
        gltf_json = json.loads(fh.read(chunk_len).decode("utf-8"))

    ext_used = gltf_json.get("extensionsUsed", [])
    ext_req = gltf_json.get("extensionsRequired", [])
    assert "KHR_draco_mesh_compression" in ext_used, ext_used
    assert "KHR_draco_mesh_compression" in ext_req, ext_req
    assert draco_res["size_bytes"] < raw_res["size_bytes"], (draco_res["size_bytes"], raw_res["size_bytes"])

    # Round-trip re-import compressed GLB.
    blinder.clear_scene()
    imp = blinder.import_asset(draco_path)
    meshes = [o for o in blinder.list_objects() if o.type == "MESH"]
    assert len(meshes) == 1 and len(meshes[0].data.vertices) > 1000, [len(m.data.vertices) for m in meshes]

    print({RESULT_MARKER!r} + json.dumps({{
        "draco_on": True,
        "raw_bytes": raw_res["size_bytes"],
        "draco_bytes": draco_res["size_bytes"],
        "reimported_verts": len(meshes[0].data.vertices),
    }}))
"""
        data, elapsed = run_blinder_expr(blinder_bin, script)
        if not caps["draco"]:
            assert "Draco" in data["guard"]
            print(f"[PASS] test_draco_gltf_compression_and_roundtrip ({elapsed:.3f}s): Draco OFF guard verified")
        else:
            ratio = data["raw_bytes"] / max(1, data["draco_bytes"])
            print(
                f"[PASS] test_draco_gltf_compression_and_roundtrip ({elapsed:.3f}s): "
                f"raw={data['raw_bytes']}B -> draco={data['draco_bytes']}B ({ratio:.2f}x smaller), "
                f"reimported {data['reimported_verts']} verts"
            )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_embree_oidn_and_opensubdiv(blinder_bin: str, caps: dict[str, bool]) -> None:
    tmp = tempfile.mkdtemp(prefix="blinder_oidn_stack_")
    try:
        script = f"""
import json, os, blinder

outdir = {tmp!r}
oidn_on = {caps['openimagedenoise']!r}
osd_on = {caps['opensubdiv']!r}

with blinder.batch():
    cube = blinder.create_cube("SubdivCube", size=1.5, location=(0.0, 0.0, 0.75))
    blinder.add_modifier(cube, "SUBSURF", levels=2, render_levels=2)
    mat = blinder.create_pbr_material("ClayRed", base_color=(0.75, 0.2, 0.18), roughness=0.45)
    blinder.assign_material(cube, mat)

blinder.sync()
depsgraph = blinder.context.evaluated_depsgraph_get()
eval_mesh = cube.evaluated_get(depsgraph).to_mesh()
eval_verts = len(eval_mesh.vertices)
cube.evaluated_get(depsgraph).to_mesh_clear()
expected_verts = 98 if osd_on else 8
assert eval_verts == expected_verts, f"Expected {{expected_verts}} evaluated verts (opensubdiv={{osd_on}}), got {{eval_verts}}"

out_png = os.path.join(outdir, "denoised.png")
render_res = blinder.render_view(
    out_png,
    targets=[cube],
    resolution=(128, 128),
    samples=8,
    use_denoising=True,
)
assert os.path.isfile(out_png) and os.path.getsize(out_png) > 200
with open(out_png, "rb") as fh:
    assert fh.read(8) == b"\\x89PNG\\r\\n\\x1a\\n"

img = blinder.data.images.load(out_png, check_existing=False)
px = list(img.pixels)
blinder.data.images.remove(img)
rgb = [px[i] for i in range(len(px)) if (i % 4) != 3]
std_val = (sum((v - sum(rgb) / len(rgb)) ** 2 for v in rgb) / len(rgb)) ** 0.5
assert std_val > 0.01, f"Render looks blank (std={{std_val}})"

print({RESULT_MARKER!r} + json.dumps({{
    "eval_verts": eval_verts,
    "png_bytes": os.path.getsize(out_png),
    "denoised_active": bool(render_res.get("use_denoising", oidn_on)),
    "oidn_on": oidn_on,
    "std": round(std_val, 4),
}}))
"""
        data, elapsed = run_blinder_expr(blinder_bin, script)
        print(
            f"[PASS] test_embree_oidn_and_opensubdiv ({elapsed:.3f}s): "
            f"subsurf={data['eval_verts']}v, png={data['png_bytes']}B, std={data['std']}, oidn={data['oidn_on']}"
        )
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder USD/MaterialX/Draco/Embree/OIDN/OpenSubdiv stack tests.")
    parser.add_argument("blinder_bin", help="Path to installed blinder binary.")
    parser.add_argument(
        "--require-full",
        action="store_true",
        help="Fail unless all full-stack capabilities (USD, MaterialX, Draco, Embree, OIDN, OpenSubdiv) are ON.",
    )
    args = parser.parse_args()

    caps = test_capabilities_and_profiles(args.blinder_bin, args.require_full)
    if args.require_full:
        test_materialx_libraries(args.blinder_bin)
    test_usd_ascii_usdc_usdz_and_materialx_roundtrip(args.blinder_bin, caps)
    test_draco_gltf_compression_and_roundtrip(args.blinder_bin, caps)
    test_embree_oidn_and_opensubdiv(args.blinder_bin, caps)
    print("All Blinder full USD/glTF/Cycles stack tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
