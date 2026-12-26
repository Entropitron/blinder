# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Unified MaterialX 1.38 (Standard Surface) and 1.39 (OpenPBR Surface) writer.

Emits clean XML documents with explicit ``srgb_texture`` / ``lin_rec709``
colorspaces, supports separate PBR maps or glTF-style packed ORM textures
(via ``separate3``), and optionally wires OpenPBR 1.39 coat, fuzz/sheen,
transmission, subsurface, emission, opacity, normal, and displacement nodes.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET

SUPPORTED_SCHEMAS = ("standard_surface", "open_pbr_surface")


def check_mtlx_schema(schema: str) -> str:
    if not isinstance(schema, str) or schema not in SUPPORTED_SCHEMAS:
        raise ValueError(f"mtlx_schema must be one of {list(SUPPORTED_SCHEMAS)}, got {schema!r}")
    return schema


def extract_principled_params(material) -> dict[str, Any]:
    """Read scalar surface parameters from a Blender material's Principled or Metallic BSDF."""
    tree = getattr(material, "node_tree", None)
    if tree is None:
        return {}
    shader = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
    if shader is None:
        metallic = next((n for n in tree.nodes if n.bl_idname == "ShaderNodeBsdfMetallic"), None)
        if metallic is None:
            return {}
        return {
            "metallic": 1.0,
            "roughness": float(metallic.inputs["Roughness"].default_value),
            "ior": 1.5,
        }

    def _f(name: str, default: float) -> float:
        sock = shader.inputs.get(name)
        if sock is None:
            return default
        try:
            return float(sock.default_value)
        except (TypeError, ValueError):
            return default

    def _rgb(name: str, default: tuple[float, float, float]) -> list[float]:
        sock = shader.inputs.get(name)
        if sock is None:
            return list(default)
        try:
            val = list(sock.default_value)
            return [float(val[0]), float(val[1]), float(val[2])]
        except (TypeError, ValueError, IndexError):
            return list(default)

    return {
        "base_color": _rgb("Base Color", (0.8, 0.8, 0.8)),
        "metallic": _f("Metallic", 0.0),
        "roughness": _f("Roughness", 0.5),
        "ior": _f("IOR", 1.5),
        "coat_weight": _f("Coat Weight", 0.0),
        "coat_roughness": _f("Coat Roughness", 0.03),
        "fuzz_weight": _f("Sheen Weight", 0.0),
        "fuzz_roughness": _f("Sheen Roughness", 0.5),
        "transmission_weight": _f("Transmission Weight", 0.0),
        "subsurface_weight": _f("Subsurface Weight", 0.0),
        "subsurface_scale": _f("Subsurface Scale", 0.05),
        "emission_color": _rgb("Emission Color", (0.0, 0.0, 0.0)),
        "emission_luminance": _f("Emission Strength", 0.0),
        "opacity": _f("Alpha", 1.0),
    }


def write_materialx(
    path: str | Path,
    stem: str,
    *,
    maps: dict[str, str] | None = None,
    params: dict[str, Any] | None = None,
    schema: str = "standard_surface",
    orm_name: str | None = None,
) -> Path:
    """Write a MaterialX document in ``standard_surface`` (1.38) or ``open_pbr_surface`` (1.39)."""
    schema = check_mtlx_schema(schema)
    out_path = Path(path)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    files = {k: Path(v).name for k, v in (maps or {}).items() if v}
    p = dict(params or {})

    if schema == "open_pbr_surface":
        root = _build_open_pbr(stem, files, p, orm_name=orm_name)
    else:
        root = _build_standard_surface(stem, files, p, orm_name=orm_name)

    ET.ElementTree(root).write(out_path, encoding="utf-8", xml_declaration=True)
    return out_path


def _build_standard_surface(
    stem: str,
    files: dict[str, str],
    params: dict[str, Any],
    *,
    orm_name: str | None,
) -> ET.Element:
    root = ET.Element("materialx", version="1.38")
    sr_name = f"SR_{stem}"
    mat_name = f"MAT_{stem}"
    surface = ET.SubElement(root, "standard_surface", name=sr_name, type="surfaceshader")

    albedo_file = files.get("albedo") or files.get("base_color")
    if albedo_file:
        ET.SubElement(surface, "input", name="base_color", type="color3", nodename="basecolor_tex")
    elif "base_color" in params:
        bc = params["base_color"]
        ET.SubElement(surface, "input", name="base_color", type="color3", value=f"{bc[0]:.4f}, {bc[1]:.4f}, {bc[2]:.4f}")

    if orm_name:
        ET.SubElement(surface, "input", name="specular_roughness", type="float", nodename="orm_split", nodeoutput="outg")
        ET.SubElement(surface, "input", name="metalness", type="float", nodename="orm_split", nodeoutput="outb")
    else:
        if "roughness" in files:
            ET.SubElement(surface, "input", name="specular_roughness", type="float", nodename="rough_tex")
        elif "roughness" in params:
            ET.SubElement(surface, "input", name="specular_roughness", type="float", value=f"{float(params['roughness']):.4f}")
        if "metallic" in files:
            ET.SubElement(surface, "input", name="metalness", type="float", nodename="metal_tex")
        elif "metallic" in params:
            ET.SubElement(surface, "input", name="metalness", type="float", value=f"{float(params['metallic']):.4f}")

    if "ior" in params:
        ET.SubElement(surface, "input", name="specular_IOR", type="float", value=f"{float(params['ior']):.4f}")

    if "normal" in files:
        ET.SubElement(surface, "input", name="normal", type="vector3", nodename="normal_map")
    if "emission" in files:
        ET.SubElement(surface, "input", name="emission", type="float", value="1.0")
        ET.SubElement(surface, "input", name="emission_color", type="color3", nodename="emission_tex")

    material = ET.SubElement(root, "surfacematerial", name=mat_name, type="material")
    ET.SubElement(material, "input", name="surfaceshader", type="surfaceshader", nodename=sr_name)

    if albedo_file:
        _tiled_image(root, "basecolor_tex", albedo_file, "color3", "srgb_texture")
    if orm_name:
        _tiled_image(root, "orm_tex", orm_name, "color3", "lin_rec709")
        split = ET.SubElement(root, "separate3", name="orm_split", type="color3")
        ET.SubElement(split, "input", name="in", type="color3", nodename="orm_tex")
    else:
        if "roughness" in files:
            _tiled_image(root, "rough_tex", files["roughness"], "float", "lin_rec709")
        if "metallic" in files:
            _tiled_image(root, "metal_tex", files["metallic"], "float", "lin_rec709")
    if "normal" in files:
        _tiled_image(root, "normal_tex", files["normal"], "vector3", "lin_rec709")
        nmap = ET.SubElement(root, "normalmap", name="normal_map", type="vector3")
        ET.SubElement(nmap, "input", name="in", type="vector3", nodename="normal_tex")
    if "emission" in files:
        _tiled_image(root, "emission_tex", files["emission"], "color3", "srgb_texture")
    return root


def _build_open_pbr(
    stem: str,
    files: dict[str, str],
    params: dict[str, Any],
    *,
    orm_name: str | None,
) -> ET.Element:
    root = ET.Element("materialx", version="1.39")
    sr_name = f"SR_{stem}"
    mat_name = f"MAT_{stem}"
    surface = ET.SubElement(root, "open_pbr_surface", name=sr_name, type="surfaceshader")

    albedo_file = files.get("albedo") or files.get("base_color")
    if albedo_file:
        ET.SubElement(surface, "input", name="base_color", type="color3", nodename="basecolor_tex")
    elif "base_color" in params:
        bc = params["base_color"]
        ET.SubElement(surface, "input", name="base_color", type="color3", value=f"{bc[0]:.4f}, {bc[1]:.4f}, {bc[2]:.4f}")

    if orm_name:
        ET.SubElement(surface, "input", name="specular_roughness", type="float", nodename="orm_split", nodeoutput="outg")
        ET.SubElement(surface, "input", name="base_metalness", type="float", nodename="orm_split", nodeoutput="outb")
    else:
        if "roughness" in files:
            ET.SubElement(surface, "input", name="specular_roughness", type="float", nodename="rough_tex")
        elif "roughness" in params:
            ET.SubElement(surface, "input", name="specular_roughness", type="float", value=f"{float(params['roughness']):.4f}")
        if "metallic" in files:
            ET.SubElement(surface, "input", name="base_metalness", type="float", nodename="metal_tex")
        elif "metallic" in params:
            ET.SubElement(surface, "input", name="base_metalness", type="float", value=f"{float(params['metallic']):.4f}")

    if "ior" in params:
        ET.SubElement(surface, "input", name="specular_ior", type="float", value=f"{float(params['ior']):.4f}")

    coat_w = float(params.get("coat_weight", 0.0))
    if coat_w > 1.0e-4:
        ET.SubElement(surface, "input", name="coat_weight", type="float", value=f"{coat_w:.4f}")
        ET.SubElement(surface, "input", name="coat_roughness", type="float", value=f"{float(params.get('coat_roughness', 0.03)):.4f}")

    fuzz_w = float(params.get("fuzz_weight", 0.0))
    if fuzz_w > 1.0e-4:
        ET.SubElement(surface, "input", name="fuzz_weight", type="float", value=f"{fuzz_w:.4f}")
        ET.SubElement(surface, "input", name="fuzz_roughness", type="float", value=f"{float(params.get('fuzz_roughness', 0.5)):.4f}")

    trans_w = float(params.get("transmission_weight", 0.0))
    if trans_w > 1.0e-4:
        ET.SubElement(surface, "input", name="transmission_weight", type="float", value=f"{trans_w:.4f}")

    sss_w = float(params.get("subsurface_weight", 0.0))
    if sss_w > 1.0e-4:
        ET.SubElement(surface, "input", name="subsurface_weight", type="float", value=f"{sss_w:.4f}")
        ET.SubElement(surface, "input", name="subsurface_radius_scale", type="float", value=f"{float(params.get('subsurface_scale', 0.05)):.4f}")

    if "emission" in files:
        ET.SubElement(surface, "input", name="emission_luminance", type="float", value=f"{max(float(params.get('emission_luminance', 1.0)), 1.0):.4f}")
        ET.SubElement(surface, "input", name="emission_color", type="color3", nodename="emission_tex")
    elif float(params.get("emission_luminance", 0.0)) > 1.0e-4:
        ec = params.get("emission_color", [1.0, 1.0, 1.0])
        ET.SubElement(surface, "input", name="emission_luminance", type="float", value=f"{float(params['emission_luminance']):.4f}")
        ET.SubElement(surface, "input", name="emission_color", type="color3", value=f"{ec[0]:.4f}, {ec[1]:.4f}, {ec[2]:.4f}")

    if "alpha" in files:
        ET.SubElement(surface, "input", name="geometry_opacity", type="float", nodename="alpha_tex")
    elif float(params.get("opacity", 1.0)) < 0.999:
        ET.SubElement(surface, "input", name="geometry_opacity", type="float", value=f"{float(params['opacity']):.4f}")

    if "normal" in files:
        ET.SubElement(surface, "input", name="geometry_normal", type="vector3", nodename="normal_map")

    material = ET.SubElement(root, "surfacematerial", name=mat_name, type="material")
    ET.SubElement(material, "input", name="surfaceshader", type="surfaceshader", nodename=sr_name)

    if "height" in files:
        disp_name = f"DISP_{stem}"
        disp = ET.SubElement(root, "displacement", name=disp_name, type="displacementshader")
        ET.SubElement(disp, "input", name="displacement", type="float", nodename="height_tex")
        ET.SubElement(disp, "input", name="scale", type="float", value=f"{float(params.get('displacement_scale', 0.02)):.4f}")
        ET.SubElement(material, "input", name="displacementshader", type="displacementshader", nodename=disp_name)

    if albedo_file:
        _tiled_image(root, "basecolor_tex", albedo_file, "color3", "srgb_texture")
    if orm_name:
        _tiled_image(root, "orm_tex", orm_name, "color3", "lin_rec709")
        split = ET.SubElement(root, "separate3", name="orm_split", type="color3")
        ET.SubElement(split, "input", name="in", type="color3", nodename="orm_tex")
    else:
        if "roughness" in files:
            _tiled_image(root, "rough_tex", files["roughness"], "float", "lin_rec709")
        if "metallic" in files:
            _tiled_image(root, "metal_tex", files["metallic"], "float", "lin_rec709")
    if "normal" in files:
        _tiled_image(root, "normal_tex", files["normal"], "vector3", "lin_rec709")
        nmap = ET.SubElement(root, "normalmap", name="normal_map", type="vector3")
        ET.SubElement(nmap, "input", name="in", type="vector3", nodename="normal_tex")
    if "emission" in files:
        _tiled_image(root, "emission_tex", files["emission"], "color3", "srgb_texture")
    if "alpha" in files:
        _tiled_image(root, "alpha_tex", files["alpha"], "float", "lin_rec709")
    if "height" in files:
        _tiled_image(root, "height_tex", files["height"], "float", "lin_rec709")
    return root


def _tiled_image(root: ET.Element, name: str, filename: str, data_type: str, colorspace: str) -> None:
    node = ET.SubElement(root, "tiledimage", name=name, type=data_type)
    ET.SubElement(node, "input", name="file", type="filename", value=filename, colorspace=colorspace)
