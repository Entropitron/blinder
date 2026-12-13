# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Translate the six-map Preview Surface emitted by usd_finish, including USDZ assets."""

import numpy as np

from . import usd_finish


def _source(port, identifier, channel):
    from pxr import UsdShade

    if port:
        sources, invalid = port.GetConnectedSources()
        if len(sources) == 1 and not invalid:
            info = sources[0]
            shader = UsdShade.Shader(info.source.GetPrim())
            if (shader and info.sourceType == UsdShade.AttributeType.Output and info.sourceName == channel
                    and shader.GetIdAttr().Get() == identifier and shader.GetImplementationSource() == "id"):
                return shader
    raise ValueError(f"Expected a single {identifier} outputs:{channel} connection")


def _constants(shader, connected):
    values = {}
    for port in shader.GetInputs():
        name = port.GetBaseName()
        if port.GetAttr().GetNumTimeSamples():
            raise ValueError(f"Animated shader input: {port.GetAttr().GetPath()}")
        if name not in connected:
            if port.GetAttr().GetConnections():
                raise ValueError(f"Expected a constant shader input: {port.GetAttr().GetPath()}")
            values[name] = port.Get()
    return values


def _image(texture, role):
    from pxr import Ar, Sdf

    reader = _source(texture.GetInput("st"), "UsdPrimvarReader_float2", "result")
    if _constants(reader, ()) != {"varname": "st"}:
        raise ValueError(f"Expected st coordinates on {role}")
    inputs = _constants(texture, {"st"})
    file = inputs.pop("file", None)
    expected = {"sourceColorSpace": "sRGB" if role == "base_color" else "raw",
                "wrapS": "repeat", "wrapT": "repeat"}
    if role in ("normal", "height"):
        scale, bias = inputs.pop("scale", None), inputs.pop("bias", None)
        if scale is None or bias is None or not np.isfinite([*scale, *bias]).all():
            raise ValueError(f"Missing or invalid {role} scale/bias")
        if role == "normal":
            if tuple(scale) != (2, 2, 2, 1) or tuple(bias) != (-1, -1, -1, 0):
                raise ValueError("Expected OpenGL normal scale and bias")
        elif tuple(scale)[1:] != (1, 1, 1) or tuple(bias) != (-.5 * scale[0], 0, 0, 0):
            raise ValueError("Expected centered scalar height")
    if inputs != expected:
        raise ValueError(f"Unsupported {role} texture settings; expected {expected}")
    if not isinstance(file, Sdf.AssetPath) or not file.resolvedPath:
        raise ValueError(f"Unresolved {role} texture")
    asset = Ar.GetResolver().OpenAsset(Ar.ResolvedPath(file.resolvedPath))
    if not asset:
        raise ValueError(f"Cannot read {role} texture")
    return bytes(asset.GetBuffer())


def extract(prim):
    from pxr import Sdf, UsdShade
    from .textures import _decode_png, _encode_png

    material, binding = UsdShade.MaterialBindingAPI(prim).ComputeBoundMaterial()
    if not material:
        if binding and binding.GetTargets():
            raise ValueError(f"Broken material binding on {prim.GetPath()}")
        return None
    surface = _source(material.GetSurfaceOutput(), "UsdPreviewSurface", "surface")
    displacement = _source(material.GetDisplacementOutput(), "UsdPreviewSurface", "displacement")
    channels = usd_finish._channels(Sdf.ValueTypeNames)
    constants = _constants(surface, {slot for slot, _, _ in channels.values()})
    if displacement.GetPrim() != surface.GetPrim() or constants != {"opacity": 1.0}:
        raise ValueError("Expected a single opaque six-map Preview Surface")

    maps, scalar = {}, {}
    depth = 8
    for role, (slot, kind, channel) in channels.items():
        port = surface.GetInput(slot)
        if not port or port.GetTypeName() != kind:
            raise ValueError(f"Expected {kind} input {slot}")
        texture = _source(port, "UsdUVTexture", channel)
        data = _image(texture, role)
        image = _decode_png(data, role)
        if channel == "rgb":
            if image.shape[2] < 3:
                raise ValueError(f"Expected RGB {role} PNG")
            maps[role] = data
        elif role != "height":
            scalar[role] = image[..., 0]
            depth = max(depth, data[24])  # PNG IHDR bit depth, validated by _decode_png.
    if len({v.shape for v in scalar.values()}) != 1:
        raise ValueError("AO, roughness and metallic maps must have identical dimensions")
    orm = np.stack([scalar[key] for key in ("ao", "roughness", "metallic")], axis=-1)
    return {**maps, "orm": _encode_png(orm, depth=depth), "losses": ["Omitted height displacement"]}
