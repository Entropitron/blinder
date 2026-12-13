# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Follow the actual Preview Surface binding in a relocated scan package."""

from pathlib import Path
import sys

from pxr import Ar, Usd, UsdGeom, UsdShade


package, expected = map(Path, sys.argv[1:])
stage = Usd.Stage.Open(str(package))
assert not stage.GetCompositionErrors()
mesh, = [prim for prim in stage.Traverse() if prim.IsA(UsdGeom.Mesh)]
material, _ = UsdShade.MaterialBindingAPI(mesh).ComputeBoundMaterial()
shader, _, _ = material.ComputeSurfaceSource()
assert shader.GetIdAttr().Get() == "UsdPreviewSurface"
texture, channel, _ = shader.GetInput("roughness").GetConnectedSource()
assert UsdShade.Shader(texture).GetIdAttr().Get() == "UsdUVTexture" and channel == "r"
assert texture.GetInput("sourceColorSpace").Get() == "raw"
for key, default in (("scale", 1), ("bias", 0)):
    value = texture.GetInput(key)
    assert not value or (not value.HasConnectedSource() and value.Get()[0] == default)
reader, output, _ = texture.GetInput("st").GetConnectedSource()
assert UsdShade.Shader(reader).GetIdAttr().Get() == "UsdPrimvarReader_float2" and output == "result"
uv = UsdGeom.PrimvarsAPI(mesh).FindPrimvarWithInheritance(reader.GetInput("varname").Get())
surface = UsdGeom.Mesh(mesh)
points = surface.GetPointsAttr().Get()
indices = surface.GetFaceVertexIndicesAttr().Get()
assert uv.GetInterpolation() == "faceVarying" and len(indices) == 6
for vertex, st in zip(indices, uv.ComputeFlattened(), strict=True):
    assert all(abs(points[vertex][i] / .064 - st[i]) < 1e-6 for i in (0, 1))
path = texture.GetInput("file").Get().resolvedPath
package_path, sep, _member = path.partition("[")
assert sep == "[" and path.endswith("]") and Path(package_path).resolve() == package.resolve(), path
asset = Ar.GetResolver().OpenAsset(Ar.ResolvedPath(path))
assert asset.GetBuffer() == expected.read_bytes()
print("OpenUSD", Usd.GetVersion(), "bound the packaged scan roughness through raw red and st")
