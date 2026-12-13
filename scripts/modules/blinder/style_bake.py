# SPDX-FileCopyrightText: 2026 Blinder Contributors
# SPDX-License-Identifier: GPL-3.0-or-later

"""Freeze cel illumination in mesh-local coordinates for portable unlit GLBs."""

import hashlib
import json
from pathlib import Path

import numpy as np

from .game_buffer import GameBuffer
from .stylize import _godot_material, _png_bytes, _shader_source, validate_style


def prepare(requests):
    """Describe the bake without exposing source paths in the delivered manifest."""
    resolved = {}
    for name, request in requests.items():
        direction = np.asarray(request["light_local"], dtype=np.float64)
        length = np.linalg.norm(direction)
        if not np.isfinite(length) or length <= 0:
            raise ValueError(f"{name}: expected a nonzero finite direction to the light")
        raw = Path(request["style_path"]).read_bytes()
        style = json.loads(raw)
        validate_style(style)
        params = style["parameters"]
        resolved[name] = {
            "profile": style["profile"], "style_sha256": hashlib.sha256(raw).hexdigest(),
            "light_local": (direction / length).tolist(), "wrap": params["wrap"],
            "bands_u8": style["bands_u8"], "albedo": params["albedo"],
            "godot_material": request.get("godot_material", False),
            "lost": ["dynamic_lighting", "rim", "highlight", "painterly_grain", "original_pbr"],
        }
        if "outline" in request:
            outline = request["outline"]
            if not resolved[name]["godot_material"]:
                raise ValueError(f"{name}: outline requires godot_material")
            color = np.asarray(outline["color"], dtype=np.float64)
            if (not .25 <= outline["width_px"] <= 8 or color.shape != (3,)
                    or not np.all((0 <= color) & (color <= 1))):
                raise ValueError(f"{name}: invalid outline width or color")
            resolved[name]["outline"] = {"width_px": float(outline["width_px"]), "color": color.tolist()}
            resolved[name]["lost"].append("outline")
    return resolved


def _godot(path, style, source):
    # Regenerate the three resources from validated data, never from arbitrary
    # source paths or shader text. Index-based filenames survive duplicate style names.
    raw = Path(source).read_bytes()
    if hashlib.sha256(raw).hexdigest() != style["style_sha256"]:
        raise ValueError("Style changed while exporting; replan delivery")
    document = json.loads(raw)
    name = f"material_{style['material_index']}"
    folder = path.parent / "godot"
    folder.mkdir(exist_ok=True)
    params, size = document["parameters"], document["size"]
    shader = _shader_source(name, document["profile"], params, size)
    (folder / f"{name}.gdshader").write_text(shader, encoding="utf-8")
    (folder / f"{name}.ramp.png").write_bytes(_png_bytes(document["ramp_u8"]))
    material = _godot_material(name, params, size, relative=True, outline=style.get("outline"))
    (folder / f"{name}.tres").write_text(material, encoding="utf-8")
    style["godot_path"] = f"godot/{name}.tres"


def _coordinates(buffer, primitive, style):
    attrs = primitive["attributes"]
    if "NORMAL" not in attrs or "COLOR_0" in attrs or "TEXCOORD_1" in attrs:
        raise ValueError("Style baking needs normals, no vertex color and a free second UV set")
    normals = buffer.read(attrs["NORMAL"])
    lengths = np.linalg.norm(normals, axis=1)
    if not np.isfinite(lengths).all() or np.any(lengths < 1e-8):
        raise ValueError("Invalid normals in style bake")
    cosine = normals @ style["light_local"] / lengths
    # Interpolate the lighting coordinate, not quantized RGB. A nearest-filtered
    # ramp creates sharp transitions inside triangles without splitting topology.
    wrap = style["wrap"]
    uv = np.full((len(normals), 2), .5, dtype="<f4")
    uv[:, 0] = (cosine + wrap) / (1 + wrap)
    channel = int("TEXCOORD_0" in attrs)
    attrs[f"TEXCOORD_{channel}"] = buffer.add(uv, 5126, "VEC2", 34962)
    return channel


def bake(path, styles, requests):
    """Append palette textures and UVs before runtime annotation and budget checks."""
    buffer = GameBuffer(path)
    buffer.retain_streams()
    doc = buffer.doc
    if "KHR_animation_pointer" in doc.get("extensionsUsed", ()):
        raise ValueError("Style baking cannot replace potentially animated material properties")
    for name, style in styles.items():
        matches = [(i, m) for i, m in enumerate(doc.get("materials", ())) if m.get("name") == name]
        if len(matches) != 1:
            raise ValueError(f"Expected exactly one exported style material: {name}")
        index, material = matches[0]
        pbr = material.get("pbrMetallicRoughness", {})
        if (material.get("extensions") or material.get("alphaMode", "OPAQUE") != "OPAQUE"
                or any(k.endswith("Texture") for k in (*material, *pbr))):
            raise ValueError(f"{name}: style baking requires opaque, untextured core materials")
        channels = {_coordinates(buffer, prim, style) for mesh in doc["meshes"] for prim in mesh["primitives"]
                    if prim.get("material") == index}
        if len(channels) != 1:
            raise ValueError(f"{name}: all styled primitives must use a consistent UV layout")
        channel = channels.pop()
        images = doc.setdefault("images", [])
        samplers = doc.setdefault("samplers", [])
        textures = doc.setdefault("textures", [])
        images.append({"mimeType": "image/png", "bufferView": buffer.put(_png_bytes(style["bands_u8"]))})
        samplers.append({"magFilter": 9728, "minFilter": 9728, "wrapS": 33071, "wrapT": 33071})
        textures.append({"source": len(images) - 1, "sampler": len(samplers) - 1})
        tint = np.asarray(style["albedo"])
        linear = np.where(tint <= .04045, tint / 12.92, ((tint + .055) / 1.055) ** 2.4)
        material.pop("emissiveFactor", None)
        material["extensions"] = {"KHR_materials_unlit": {}}
        material["pbrMetallicRoughness"] = {
            "baseColorFactor": [*linear.tolist(), 1], "metallicFactor": 0, "roughnessFactor": 1,
            "baseColorTexture": {"index": len(textures) - 1, "texCoord": channel},
        }
        style.update(material_index=index, texcoord=channel)
        if style["godot_material"]:
            _godot(path, style, requests[name]["style_path"])
    used = doc.setdefault("extensionsUsed", [])
    if "KHR_materials_unlit" not in used:
        used.append("KHR_materials_unlit")
    buffer.write(path)
