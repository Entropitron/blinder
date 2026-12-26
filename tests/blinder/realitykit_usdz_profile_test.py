#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""RealityKit USDZ delivery profile checks through MCP and Python.

Usage:
    python3 tests/blinder/realitykit_usdz_profile_test.py /path/to/blinder
"""

from __future__ import annotations

import argparse
import json
import struct
import subprocess
import tempfile
import zipfile
import zlib
from pathlib import Path

from agent_e2e_test import McpClient


def write_png(path: Path, width: int, height: int, rgb: tuple[int, int, int] = (180, 40, 40)) -> None:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    raw = b"".join(b"\x00" + bytes(rgb) * width for _ in range(height))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw, 9))
        + chunk(b"IEND", b"")
    )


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


def textured_mesh(texture: str = "albedo.png", *, uv: bool = True, shader: str = "UsdPreviewSurface") -> str:
    uv_block = ""
    if uv:
        uv_block = (
            "        texCoord2f[] primvars:st = [(0, 0), (1, 0), (0, 1)] (\n"
            '            interpolation = "vertex"\n'
            "        )\n"
        )
    return f"""
    def Mesh "Plate" (
        prepend apiSchemas = ["MaterialBindingAPI"]
    )
    {{
        int[] faceVertexCounts = [3]
        int[] faceVertexIndices = [0, 1, 2]
        point3f[] points = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
        uniform token subdivisionScheme = "none"
{uv_block}        rel material:binding = </Root/Looks/Paint>
    }}

    def Scope "Looks"
    {{
        def Material "Paint"
        {{
            token outputs:surface.connect = </Root/Looks/Paint/Preview.outputs:surface>
            def Shader "Preview"
            {{
                uniform token info:id = "{shader}"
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


def skinned_mesh(*, influences: int = 4, shapes: int = 1) -> str:
    joints = ", ".join(f'"Joint{i}"' for i in range(max(influences, 1)))
    indices = ", ".join(str(i % max(influences, 1)) for i in range(3 * influences))
    weight = 1.0 / influences
    weights = ", ".join(str(weight) for _ in range(3 * influences))
    shape_block = ""
    shape_names = []
    shape_targets = []
    for index in range(shapes):
        name = f"Smile{index}"
        shape_names.append(name)
        shape_targets.append(f"</Root/Body/{name}>")
        shape_block += f"""
        def BlendShape "{name}"
        {{
            uniform vector3f[] offsets = [(0, 0.01, 0), (0, 0.01, 0), (0, 0.01, 0)]
        }}
"""
    shape_attrs = ""
    if shapes:
        shape_attrs = (
            "        uniform token[] skel:blendShapes = ["
            + ", ".join(f'"{name}"' for name in shape_names)
            + "]\n"
            "        rel skel:blendShapeTargets = ["
            + ", ".join(shape_targets)
            + "]\n"
        )
    return f"""
    def SkelRoot "Body"
    {{
        def Skeleton "Skel"
        {{
            uniform token[] joints = [{joints}]
            uniform matrix4d[] bindTransforms = [{", ".join(["( (1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1) )"] * max(influences, 1))}]
            uniform matrix4d[] restTransforms = [{", ".join(["( (1, 0, 0, 0), (0, 1, 0, 0), (0, 0, 1, 0), (0, 0, 0, 1) )"] * max(influences, 1))}]
        }}
        def Mesh "Skin" (
            prepend apiSchemas = ["SkelBindingAPI"]
        )
        {{
            int[] faceVertexCounts = [3]
            int[] faceVertexIndices = [0, 1, 2]
            point3f[] points = [(0, 0, 0), (1, 0, 0), (0, 1, 0)]
            uniform token subdivisionScheme = "none"
            rel skel:skeleton = </Root/Body/Skel>
            int[] primvars:skel:jointIndices = [{indices}] (
                elementSize = {influences}
                interpolation = "vertex"
            )
            float[] primvars:skel:jointWeights = [{weights}] (
                elementSize = {influences}
                interpolation = "vertex"
            )
{shape_attrs}        }}
{shape_block}    }}
"""


def package_unchecked(binary: str, source: Path, archive: Path) -> None:
    archive.parent.mkdir(parents=True, exist_ok=True)
    code = (
        "from pxr import Sdf, UsdUtils\n"
        f"ok = UsdUtils.CreateNewUsdzPackage(Sdf.AssetPath({str(source)!r}), {str(archive)!r})\n"
        "print('{\"ok\": %s}' % ('true' if ok else 'false'))\n"
    )
    report = python_call(binary, code)
    assert report["ok"] is True, report


def refuse(client: McpClient, arguments: dict, reason: str) -> str:
    result = client.call("tools/call", {"name": "blinder_package_usdz", "arguments": arguments})["result"]
    text = result["content"][0]["text"]
    assert result["isError"] is True, text
    assert reason in text, text
    return text


def verify(client: McpClient, directory: Path, **extra) -> dict:
    report, _ = client.tool("blinder_verify_delivery", {"output_dir": str(directory), "profile": "realitykit", **extra})
    return report


def python_call(binary: str, code: str) -> dict:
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


def main() -> int:
    parser = argparse.ArgumentParser(description="Run RealityKit USDZ profile tests.")
    parser.add_argument("blinder_bin")
    args = parser.parse_args()

    with tempfile.TemporaryDirectory(prefix="realitykit-usdz-") as tmp:
        root = Path(tmp)
        client = McpClient(args.blinder_bin)
        try:
            client.call("initialize", {"protocolVersion": "2025-11-25", "capabilities": {}})
            tools = {item["name"]: item for item in client.call("tools/list")["result"]["tools"]}
            assert "profile" in tools["blinder_package_usdz"]["inputSchema"]["properties"]
            assert "profile" in tools["blinder_verify_delivery"]["inputSchema"]["properties"]
            assert tools["blinder_verify_delivery"]["inputSchema"]["required"] == ["output_dir"]
            assert len(tools) == 258

            good = root / "good"
            good.mkdir()
            write_png(good / "albedo.png", 8, 8)
            write_stage(good / "scene.usda", textured_mesh())
            packed, _ = client.tool("blinder_package_usdz", {
                "filepath": str(good / "scene.usda"),
                "output_dir": str(root / "good-pack"),
                "profile": "realitykit",
            })
            assert packed["profile"] == "realitykit" and packed["realitykit"]["ok"], packed
            checked = verify(client, root / "good-pack")
            assert checked["ok"] and checked["realitykit"]["ok"], checked
            alias, _ = client.tool("blinder_verify_delivery", {
                "output_dir": str(root / "good-pack"), "profile": "visionos",
            })
            assert alias["ok"], alias

            generic = root / "generic"
            generic.mkdir()
            write_png(generic / "albedo.png", 8, 8)
            write_stage(generic / "scene.usda", textured_mesh(), up="Z")
            generic_pack, _ = client.tool("blinder_package_usdz", {
                "filepath": str(generic / "scene.usda"),
                "output_dir": str(root / "generic-pack"),
            })
            assert "realitykit" not in generic_pack and "profile" not in generic_pack
            failed = verify(client, root / "generic-pack")
            assert not failed["ok"] and any(item.startswith("up_axis:") for item in failed["errors"]), failed

            shader = root / "shader"
            shader.mkdir()
            write_png(shader / "albedo.png", 8, 8)
            write_stage(shader / "scene.usda", textured_mesh(shader="UnsupportedShader"))
            refuse(client, {
                "filepath": str(shader / "scene.usda"),
                "output_dir": str(root / "shader-pack"),
                "profile": "apple",
            }, "shader")
            shader_dir = root / "shader-generic"
            shader_dir.mkdir()
            package_unchecked(args.blinder_bin, shader / "scene.usda", shader_dir / "asset.usdz")
            shader_report = verify(client, shader_dir)
            assert not shader_report["ok"] and any("shader:" in item for item in shader_report["errors"]), shader_report

            budget = root / "budget"
            budget.mkdir()
            write_png(budget / "albedo.png", 64, 64)
            write_stage(budget / "scene.usda", textured_mesh())
            client.tool("blinder_package_usdz", {
                "filepath": str(budget / "scene.usda"), "output_dir": str(root / "budget-pack"),
            })
            budget_report = verify(client, root / "budget-pack", limits={"max_texture_resolution": 32})
            assert not budget_report["ok"] and any("texture_resolution:" in item for item in budget_report["errors"])

            missing_uv = root / "uv"
            missing_uv.mkdir()
            write_png(missing_uv / "albedo.png", 8, 8)
            write_stage(missing_uv / "scene.usda", textured_mesh(uv=False))
            client.tool("blinder_package_usdz", {
                "filepath": str(missing_uv / "scene.usda"), "output_dir": str(root / "uv-pack"),
            })
            uv_report = verify(client, root / "uv-pack")
            assert not uv_report["ok"] and any(item.startswith("uv:") for item in uv_report["errors"])

            skin = root / "skin"
            skin.mkdir()
            write_stage(skin / "scene.usda", skinned_mesh(influences=4, shapes=1))
            skin_pack, _ = client.tool("blinder_package_usdz", {
                "filepath": str(skin / "scene.usda"),
                "output_dir": str(root / "skin-pack"),
                "profile": "quicklook",
            })
            assert skin_pack["realitykit"]["ok"], skin_pack
            assert verify(client, root / "skin-pack")["ok"]

            heavy = root / "heavy"
            heavy.mkdir()
            write_stage(heavy / "scene.usda", skinned_mesh(influences=5, shapes=2))
            client.tool("blinder_package_usdz", {
                "filepath": str(heavy / "scene.usda"), "output_dir": str(root / "heavy-pack"),
            })
            heavy_report = verify(client, root / "heavy-pack", limits={"max_blendshapes": 1})
            assert not heavy_report["ok"], heavy_report
            assert any("skin_influences:" in item for item in heavy_report["errors"]), heavy_report
            assert any("blendshapes:" in item for item in heavy_report["errors"]), heavy_report

            broken = root / "broken-pack"
            broken.mkdir()
            archive = broken / "asset.usdz"
            with zipfile.ZipFile(archive, "w", compression=zipfile.ZIP_DEFLATED) as zipped:
                zipped.writestr("scene.usda", "#usda 1.0\n")
            archive_report = verify(client, broken)
            assert not archive_report["ok"] and any(item.startswith("archive:") for item in archive_report["errors"])

            audio = root / "audio"
            audio.mkdir()
            write_stage(audio / "scene.usda", """
    def SpatialAudio "Tone"
    {
        asset filePath = @tone.wav@
    }
    def Cube "Body" (
        prepend apiSchemas = ["PhysicsCollisionAPI", "PhysicsRigidBodyAPI"]
    )
    {
        double size = 1
    }
""")
            (audio / "tone.wav").write_bytes(b"RIFF")
            client.tool("blinder_package_usdz", {
                "filepath": str(audio / "scene.usda"), "output_dir": str(root / "audio-pack"),
            })
            audio_ok = verify(client, root / "audio-pack")
            assert audio_ok["ok"], audio_ok
            assert audio_ok["realitykit"]["counts"]["spatial_audio"] == 1, audio_ok
            assert audio_ok["realitykit"]["counts"]["physics_bodies"] >= 1, audio_ok
            audio_budget = verify(client, root / "audio-pack", limits={"max_spatial_audio": 0})
            assert not audio_budget["ok"] and any("spatial_audio:" in item for item in audio_budget["errors"]), audio_budget

            py = python_call(
                args.blinder_bin,
                "import json\n"
                "from blinder.realitykit_profile import validate_realitykit_usdz\n"
                "from blinder.delivery_verify import blinder_verify_delivery\n"
                f"report = validate_realitykit_usdz({str(root / 'good-pack' / 'asset.usdz')!r})\n"
                f"checked = blinder_verify_delivery({str(root / 'good-pack')!r}, profile='realitykit')\n"
                "print(json.dumps({'validate': report['ok'], 'verify': checked['ok'], 'profile': checked['profile']}))\n",
            )
            assert py == {"validate": True, "verify": True, "profile": "realitykit"}, py
        finally:
            client.close()

    print("realitykit_usdz_profile ok")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
