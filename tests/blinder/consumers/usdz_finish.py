#!/usr/bin/env python3
# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check a packaged Copper finish and its value-clip points.

    python usdz_finish.py package.usdz hashes.json
"""

import hashlib
import json
from pathlib import Path
import sys

from pxr import Ar, Gf, Usd, UsdShade

MAPS = (
    ("diffuseColor", "base_color", "sRGB", "rgb"),
    ("metallic", "metallic", "raw", "r"),
    ("roughness", "roughness", "raw", "r"),
    ("normal", "normal", "raw", "rgb"),
    ("occlusion", "ao", "raw", "r"),
    ("displacement", "height", "raw", "r"),
)

package = Path(sys.argv[1]).resolve()
hashes = json.loads(Path(sys.argv[2]).read_text())
stage = Usd.Stage.Open(str(package))
assert stage and not stage.GetCompositionErrors()
sheet = stage.GetPrimAtPath("/Shot/Sheet")
material = UsdShade.MaterialBindingAPI(sheet).ComputeBoundMaterial()[0]
assert str(material.GetPath()) == "/Shot/Looks/Copper"
surface = material.ComputeSurfaceSource()[0]
assert surface.GetIdAttr().Get() == "UsdPreviewSurface"
resolver = Ar.GetResolver()
for slot, name, space, channel in MAPS:
    source, output, _ = surface.GetInput(slot).GetConnectedSource()
    texture = UsdShade.Shader(source.GetPrim())
    assert texture.GetIdAttr().Get() == "UsdUVTexture" and output == channel
    assert texture.GetInput("sourceColorSpace").Get() == space
    resolved = str(texture.GetInput("file").Get().resolvedPath)
    assert resolved.startswith(str(package) + "[") and resolved.endswith("]")
    data = resolver.OpenAsset(resolver.Resolve(resolved)).GetBuffer()
    assert hashlib.sha256(data).hexdigest() == hashes[name], name
points = sheet.GetAttribute("points")
assert points.GetResolveInfo(1.625).GetSource() == Usd.ResolveInfoSourceValueClips
expect = [Gf.Vec3f(0, 0, 0), Gf.Vec3f(1, 0, 1), Gf.Vec3f(0, 1, 0)]
assert list(points.Get(1.625)) == expect
print(f"usdz finish: {len(MAPS)} maps resolved inside {package.name}; clip points at 1.625")
