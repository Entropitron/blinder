#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""CLI tests for ``blinder -c validate --delivery-profile``.

Usage:
    python3 tests/blinder/cli_validate_delivery_profile_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import os
import struct
import subprocess
import sys
import tempfile
import zlib
from pathlib import Path
from typing import Any


PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

CUBE_POSITIONS = [
    (0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0),
    (0, 0, 1), (1, 0, 1), (1, 1, 1), (0, 1, 1),
]
CUBE_FACES = [
    (0, 3, 2), (0, 2, 1),
    (4, 5, 6), (4, 6, 7),
    (0, 1, 5), (0, 5, 4),
    (3, 7, 6), (3, 6, 2),
    (0, 4, 7), (0, 7, 3),
    (1, 2, 6), (1, 6, 5),
]


def _run(blinder_bin: str, args: list[str], timeout: int = 180) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [blinder_bin, *args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def _extract_json(stdout: str) -> dict[str, Any]:
    for line in reversed(stdout.splitlines()):
        stripped = line.strip()
        if not stripped.startswith("{") or not stripped.endswith("}"):
            continue
        try:
            payload = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(payload, dict) and "command" in payload:
            return payload
    raise AssertionError(f"No CLI JSON object on stdout.\nSTDOUT:\n{stdout}")


def write_png(path: Path, width: int, height: int, rgb: tuple[int, int, int] = (40, 120, 200)) -> bytes:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    payload = (
        PNG_SIGNATURE
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )
    path.write_bytes(payload)
    return payload


def pack_glb(document: dict, blob: bytes) -> bytes:
    payload = json.dumps(document, separators=(",", ":")).encode("utf-8")
    payload += b" " * ((4 - (len(payload) % 4)) % 4)
    blob += b"\x00" * ((4 - (len(blob) % 4)) % 4)
    body = struct.pack("<II", len(payload), 0x4E4F534A) + payload
    if blob:
        body += struct.pack("<II", len(blob), 0x004E4942) + blob
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def _pad4(blob: bytes) -> bytes:
    return blob + b"\x00" * ((4 - (len(blob) % 4)) % 4)


def write_mesh_glb(
    path: Path,
    *,
    size: float = 1.0,
    uv: bool = True,
    uv1: bool = False,
    material: bool = True,
    material_name: str = "Paint",
    texture: bytes | None = None,
    open_top: bool = False,
    pad_bytes: int = 0,
) -> None:
    positions = [(x * size, y * size, z * size) for x, y, z in CUBE_POSITIONS]
    faces = CUBE_FACES[:2] + CUBE_FACES[4:] if open_top else CUBE_FACES
    indices = [index for face in faces for index in face]
    blob = b""
    views: list[dict[str, Any]] = []
    accessors: list[dict[str, Any]] = []

    def add_view(data: bytes, target: int | None = None) -> int:
        nonlocal blob
        blob = _pad4(blob)
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(data), **({"target": target} if target else {})})
        blob += data
        return len(views) - 1

    pos_bytes = b"".join(struct.pack("<fff", *point) for point in positions)
    pos_view = add_view(pos_bytes, 34962)
    accessors.append({
        "bufferView": pos_view, "componentType": 5126, "count": len(positions), "type": "VEC3",
        "min": [0, 0, 0], "max": [size, size, size],
    })
    idx_bytes = b"".join(struct.pack("<H", index) for index in indices)
    idx_view = add_view(idx_bytes, 34963)
    accessors.append({"bufferView": idx_view, "componentType": 5123, "count": len(indices), "type": "SCALAR"})
    attributes = {"POSITION": 0}
    next_accessor = 2
    if uv:
        uvs = [(0.0, 0.0), (1.0, 0.0), (1.0, 1.0), (0.0, 1.0)] * 2
        uv_bytes = b"".join(struct.pack("<ff", *item) for item in uvs)
        uv_view = add_view(uv_bytes, 34962)
        accessors.append({"bufferView": uv_view, "componentType": 5126, "count": len(positions), "type": "VEC2"})
        attributes["TEXCOORD_0"] = next_accessor
        next_accessor += 1
        if uv1:
            uv1_view = add_view(uv_bytes, 34962)
            accessors.append({"bufferView": uv1_view, "componentType": 5126, "count": len(positions), "type": "VEC2"})
            attributes["TEXCOORD_1"] = next_accessor
            next_accessor += 1
    images = []
    textures = []
    materials = []
    primitive: dict[str, Any] = {"attributes": attributes, "indices": 1, "mode": 4}
    if material:
        mat = {
            "name": material_name,
            "pbrMetallicRoughness": {
                "baseColorFactor": [0.2, 0.4, 0.8, 1],
                "metallicFactor": 0,
                "roughnessFactor": 0.5,
            },
        }
        if texture is not None:
            image_view = add_view(texture)
            images.append({"bufferView": image_view, "mimeType": "image/png"})
            textures.append({"source": 0})
            mat["pbrMetallicRoughness"]["baseColorTexture"] = {"index": 0}
        materials.append(mat)
        primitive["material"] = 0
    if pad_bytes:
        add_view(b"\x00" * pad_bytes)
    blob = _pad4(blob)
    document: dict[str, Any] = {
        "asset": {"version": "2.0"},
        "buffers": [{"byteLength": len(blob)}],
        "bufferViews": views,
        "accessors": accessors,
        "meshes": [{"primitives": [primitive]}],
        "nodes": [{"mesh": 0, "name": "Mesh"}],
        "scenes": [{"nodes": [0]}],
        "scene": 0,
    }
    if materials:
        document["materials"] = materials
    if images:
        document["images"] = images
        document["textures"] = textures
    path.write_bytes(pack_glb(document, blob))


def write_stage(path: Path, body: str, *, up: str = "Y", meters: float = 1) -> None:
    path.write_text(
        "#usda 1.0\n(\n"
        '    defaultPrim = "Root"\n'
        f"    metersPerUnit = {meters}\n"
        f'    upAxis = "{up}"\n'
        ")\n\n"
        'def Xform "Root"\n{\n'
        f"{body}"
        "}\n",
        encoding="utf-8",
    )


def textured_mesh(texture: str = "albedo.png") -> str:
    return f"""
    def Mesh "Plate" (
        prepend apiSchemas = ["MaterialBindingAPI"]
    )
    {{
        int[] faceVertexCounts = [3]
        int[] faceVertexIndices = [0, 1, 2]
        point3f[] points = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
        uniform token subdivisionScheme = "none"
        texCoord2f[] primvars:st = [(0, 0), (1, 0), (0, 1)] (
            interpolation = "vertex"
        )
        rel material:binding = </Root/Looks/Paint>
    }}

    def Scope "Looks"
    {{
        def Material "Paint"
        {{
            token outputs:surface.connect = </Root/Looks/Paint/Preview.outputs:surface>
            def Shader "Preview"
            {{
                uniform token info:id = "UsdPreviewSurface"
                color3f inputs:diffuseColor.connect = </Root/Looks/Paint/Albedo.outputs:rgb>
                token outputs:surface
            }}
            def Shader "Albedo"
            {{
                uniform token info:id = "UsdUVTexture"
                asset inputs:file = @{texture}@
                float2 inputs:st.connect = </Root/Looks/Paint/UV.outputs:result>
                float3 outputs:rgb
            }}
            def Shader "UV"
            {{
                uniform token info:id = "UsdPrimvarReader_float2"
                string inputs:varname = "st"
                float2 outputs:result
            }}
        }}
    }}
"""


def python_call(binary: str, code: str) -> dict[str, Any]:
    proc = subprocess.run(
        [binary, "--python-exit-code", "1", "--python-expr", code],
        capture_output=True,
        text=True,
        timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    lines = [line for line in proc.stdout.splitlines() if line.startswith("{")]
    assert lines, proc.stdout + proc.stderr
    return json.loads(lines[-1])


def package_usdz(binary: str, source: Path, archive: Path) -> None:
    archive.parent.mkdir(parents=True, exist_ok=True)
    report = python_call(
        binary,
        "from pxr import Sdf, UsdUtils\n"
        f"ok = UsdUtils.CreateNewUsdzPackage(Sdf.AssetPath({str(source)!r}), {str(archive)!r})\n"
        "print('{\"ok\": %s}' % ('true' if ok else 'false'))\n",
    )
    assert report["ok"] is True, report
    assert archive.is_file() and archive.stat().st_size > 0, archive


def _profile_issue_ids(report: dict[str, Any]) -> set[str]:
    errors = report.get("errors") or []
    ids: set[str] = set()
    for item in errors:
        if isinstance(item, dict) and item.get("id"):
            ids.add(str(item["id"]))
        elif isinstance(item, str):
            ids.add(item.split(":", 1)[0])
    return ids


def test_help_lists_delivery_profile(blinder_bin: str) -> None:
    for command in ("validate", "report"):
        proc = _run(blinder_bin, ["-c", command, "--help"], timeout=120)
        assert proc.returncode == 0, f"{command} --help failed ({proc.returncode}):\n{proc.stderr}\n{proc.stdout}"
        assert "--delivery-profile" in proc.stdout, f"{command} --help missing --delivery-profile:\n{proc.stdout}"
        for name in ("realitykit", "webgl", "unreal", "unity", "print3d"):
            assert name in proc.stdout, f"{command} --help missing profile {name}:\n{proc.stdout}"
    print("[PASS] test_help_lists_delivery_profile")


def test_invalid_delivery_profile(blinder_bin: str, asset: str) -> None:
    proc = _run(
        blinder_bin,
        ["-c", "validate", asset, "--delivery-profile", "bogus", "--json"],
    )
    assert proc.returncode != 0, f"bogus profile should fail, got {proc.returncode}\n{proc.stdout}\n{proc.stderr}"
    combined = f"{proc.stdout}\n{proc.stderr}".lower()
    assert "bogus" in combined or "unknown delivery profile" in combined or "invalid" in combined, combined
    print("[PASS] test_invalid_delivery_profile")


def test_default_validate_unchanged(blinder_bin: str, asset: str) -> None:
    proc = _run(
        blinder_bin,
        ["-c", "validate", asset, "--preset", "raw_mesh", "--json"],
    )
    assert proc.returncode == 0, f"default validate failed ({proc.returncode})\n{proc.stdout}\n{proc.stderr}"
    payload = _extract_json(proc.stdout)
    assert payload["command"] == "validate"
    assert "delivery_profile" not in payload, payload
    assert "delivery_profile_passed" not in payload, payload
    assert "delivery_profile_report" not in payload, payload
    print("[PASS] test_default_validate_unchanged")


def test_webgl_pass_and_strict_fail(blinder_bin: str, root: Path) -> None:
    png = write_png(root / "albedo.png", 8, 8)
    clean = root / "webgl-clean.glb"
    write_mesh_glb(clean, size=1.0, uv=True, material=True, texture=png)
    passed = _run(
        blinder_bin,
        ["-c", "validate", str(clean), "--preset", "raw_mesh", "--delivery-profile", "webgl", "--json"],
    )
    assert passed.returncode == 0, f"webgl pass failed ({passed.returncode})\n{passed.stdout}\n{passed.stderr}"
    payload = _extract_json(passed.stdout)
    assert payload["delivery_profile"] == "webgl", payload
    assert payload["delivery_profile_passed"] is True, payload
    assert payload["passed"] is True, payload
    report = payload["delivery_profile_report"]
    assert isinstance(report, dict) and report.get("ok") is True, report

    heavy = root / "webgl-heavy.glb"
    huge = write_png(root / "huge.png", 4096, 64)
    write_mesh_glb(heavy, size=1.0, uv=True, material=True, texture=huge, pad_bytes=26 * 1024 * 1024)
    failed = _run(
        blinder_bin,
        [
            "-c",
            "validate",
            str(heavy),
            "--preset",
            "raw_mesh",
            "--delivery-profile",
            "webgl",
            "--strict",
            "--json",
        ],
    )
    assert failed.returncode != 0, f"expected webgl strict failure, got {failed.returncode}\n{failed.stdout}\n{failed.stderr}"
    failed_payload = _extract_json(failed.stdout)
    assert failed_payload["delivery_profile"] == "webgl", failed_payload
    assert failed_payload["delivery_profile_passed"] is False, failed_payload
    assert failed_payload["passed"] is False and failed_payload["ok"] is False, failed_payload
    ids = _profile_issue_ids(failed_payload["delivery_profile_report"])
    assert "texture_resolution" in ids or "file_size" in ids, failed_payload["delivery_profile_report"]
    print("[PASS] test_webgl_pass_and_strict_fail")


def test_print3d_watertight_and_open(blinder_bin: str, root: Path) -> None:
    cube = root / "print-cube.glb"
    write_mesh_glb(cube, size=0.05, uv=False, material=False)
    passed = _run(
        blinder_bin,
        [
            "-c",
            "validate",
            str(cube),
            "--preset",
            "print_3d",
            "--delivery-profile",
            "print3d",
            "--strict",
            "--json",
        ],
    )
    assert passed.returncode == 0, f"print3d cube failed ({passed.returncode})\n{passed.stdout}\n{passed.stderr}"
    payload = _extract_json(passed.stdout)
    assert payload["delivery_profile"] == "print3d", payload
    assert payload["delivery_profile_passed"] is True, payload
    assert payload["passed"] is True, payload

    opened = root / "print-open.glb"
    write_mesh_glb(opened, size=0.05, uv=False, material=False, open_top=True)
    failed = _run(
        blinder_bin,
        [
            "-c",
            "validate",
            str(opened),
            "--preset",
            "raw_mesh",
            "--delivery-profile",
            "print3d",
            "--strict",
            "--json",
        ],
    )
    assert failed.returncode != 0, f"expected print3d open-mesh failure, got {failed.returncode}\n{failed.stdout}\n{failed.stderr}"
    failed_payload = _extract_json(failed.stdout)
    assert failed_payload["delivery_profile"] == "print3d", failed_payload
    assert failed_payload["delivery_profile_passed"] is False, failed_payload
    assert failed_payload["ok"] is False, failed_payload
    ids = _profile_issue_ids(failed_payload["delivery_profile_report"])
    assert "watertight" in ids or "boundary_edges" in ids, failed_payload["delivery_profile_report"]
    print("[PASS] test_print3d_watertight_and_open")


def test_unreal_unity_realitykit(blinder_bin: str, root: Path) -> None:
    pbr = root / "pbr-clean.glb"
    write_mesh_glb(pbr, size=1.0, uv=True, uv1=True, material=True, material_name="HeroPaint")
    for profile in ("unreal", "unity"):
        proc = _run(
            blinder_bin,
            [
                "-c",
                "validate",
                str(pbr),
                "--preset",
                "raw_mesh",
                "--delivery-profile",
                profile,
                "--json",
            ],
        )
        assert proc.returncode == 0, f"{profile} validate failed ({proc.returncode})\n{proc.stdout}\n{proc.stderr}"
        payload = _extract_json(proc.stdout)
        assert payload["delivery_profile"] == profile, payload
        assert payload["delivery_profile_passed"] is True, payload
        assert payload["delivery_profile_report"].get("ok") is True, payload["delivery_profile_report"]

    missing = root / "missing-uv.glb"
    write_mesh_glb(missing, size=1.0, uv=False, material=True)
    uv_fail = _run(
        blinder_bin,
        [
            "-c",
            "validate",
            str(missing),
            "--preset",
            "raw_mesh",
            "--delivery-profile",
            "unreal",
            "--strict",
            "--json",
        ],
    )
    assert uv_fail.returncode != 0, f"expected unreal UV failure\n{uv_fail.stdout}\n{uv_fail.stderr}"
    uv_payload = _extract_json(uv_fail.stdout)
    assert uv_payload["delivery_profile_passed"] is False, uv_payload
    assert "uv" in _profile_issue_ids(uv_payload["delivery_profile_report"]), uv_payload["delivery_profile_report"]

    good = root / "realitykit-src"
    good.mkdir()
    write_png(good / "albedo.png", 8, 8)
    write_stage(good / "scene.usda", textured_mesh())
    usdz = root / "asset.usdz"
    package_usdz(blinder_bin, good / "scene.usda", usdz)
    rk = _run(
        blinder_bin,
        [
            "-c",
            "validate",
            str(usdz),
            "--preset",
            "raw_mesh",
            "--delivery-profile",
            "realitykit",
            "--json",
        ],
    )
    assert rk.returncode == 0, f"realitykit validate failed ({rk.returncode})\n{rk.stdout}\n{rk.stderr}"
    rk_payload = _extract_json(rk.stdout)
    assert rk_payload["delivery_profile"] == "realitykit", rk_payload
    assert rk_payload["delivery_profile_passed"] is True, rk_payload
    assert rk_payload["delivery_profile_report"].get("ok") is True, rk_payload["delivery_profile_report"]
    print("[PASS] test_unreal_unity_realitykit")


def test_alias_and_human_summary(blinder_bin: str, root: Path) -> None:
    cube = root / "alias-cube.glb"
    write_mesh_glb(cube, size=0.05, uv=False, material=False)
    proc = _run(
        blinder_bin,
        ["-c", "validate", str(cube), "--preset", "print_3d", "--delivery-profile", "stl"],
    )
    assert proc.returncode == 0, f"alias validate failed ({proc.returncode})\n{proc.stdout}\n{proc.stderr}"
    assert "delivery_profile=print3d" in proc.stdout, proc.stdout
    assert "delivery_profile_passed=True" in proc.stdout, proc.stdout
    print("[PASS] test_alias_and_human_summary")


def main() -> int:
    parser = argparse.ArgumentParser(description="Run Blinder CLI delivery-profile validate tests.")
    parser.add_argument("blinder_bin", help="Path to the installed blinder executable")
    args = parser.parse_args()
    if not os.path.isfile(args.blinder_bin):
        print(f"ERROR: Blinder binary not found: {args.blinder_bin}", file=sys.stderr)
        return 2

    test_help_lists_delivery_profile(args.blinder_bin)
    with tempfile.TemporaryDirectory(prefix="cli-delivery-profile-") as tmp:
        root = Path(tmp)
        seed = root / "seed.glb"
        write_mesh_glb(seed, size=1.0, uv=True, material=True)
        test_invalid_delivery_profile(args.blinder_bin, str(seed))
        test_default_validate_unchanged(args.blinder_bin, str(seed))
        test_webgl_pass_and_strict_fail(args.blinder_bin, root)
        test_print3d_watertight_and_open(args.blinder_bin, root)
        test_unreal_unity_realitykit(args.blinder_bin, root)
        test_alias_and_human_summary(args.blinder_bin, root)

    print("All Blinder CLI delivery-profile validate tests passed.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
