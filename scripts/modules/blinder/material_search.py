# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Search specialized material families by preset name, family, and tags."""

from __future__ import annotations

from pathlib import Path
from typing import Any
import xml.etree.ElementTree as ET


_FAMILY_MODULES = (
    ("library", "material_library", "metal"),
    ("bio", "bio_material", "organic"),
    ("ceramic", "ceramic_material", "ceramic"),
    ("paper", "paper_material", "paper"),
    ("pattern", "pattern_material", "pattern"),
    ("optical", "optical_material", "optical"),
    ("mineral", "mineral_material", "mineral"),
    ("liquid", "liquid_material", "liquid"),
    ("machined", "machined_material", "machined"),
    ("tech", "tech_material", "tech"),
    ("thermal", "thermal_material", "thermal"),
    ("stylized", "stylized_material", "stylized"),
    ("organic_props", "organic_props_material", "organic"),
    ("creature", "creature_material", "creature"),
    ("env_aging", "env_aging_material", "aging"),
    ("fabric", "fabric_material", "fabric"),
    ("finish", "finish_material", "finish"),
    ("scifi_retro", "scifi_retro_material", "scifi"),
    ("smart", "smart_material", "weathering"),
    ("stack", "material_stack", "stack"),
    ("alloy", "alloy_material", "metal"),
    ("tile", "architectural_tile_material", "tile"),
    ("trim", "trim_sheet_material", "trim"),
    ("terrain", "terrain_material", "terrain"),
    ("textile", "textile_weave_material", "textile"),
    ("volume", "volume_material", "volume"),
)


def _preset_names(module) -> list[str]:
    if hasattr(module, "catalog"):
        names = []
        for item in module.catalog():
            if isinstance(item, dict) and item.get("name"):
                names.append(str(item["name"]))
            elif isinstance(item, str):
                names.append(item)
        if names:
            return names
    presets = getattr(module, "_PRESETS", ())
    if isinstance(presets, dict):
        return [str(name) for name in presets]
    if isinstance(presets, (list, tuple)):
        names = []
        for item in presets:
            if isinstance(item, str):
                names.append(item)
            elif isinstance(item, (list, tuple)) and item:
                names.append(str(item[0]))
        return names
    layers = getattr(module, "_LAYERS", ())
    if isinstance(layers, (list, tuple)):
        return [str(item) for item in layers]
    return []


def _family_of(module, preset: str, fallback: str) -> str:
    if hasattr(module, "catalog"):
        for item in module.catalog():
            if isinstance(item, dict) and item.get("name") == preset and item.get("family"):
                return str(item["family"])
    return fallback


def index() -> list[dict[str, Any]]:
    """Return every specialized preset with family and tags."""
    import importlib

    records: list[dict[str, Any]] = []
    for family_id, module_name, tag in _FAMILY_MODULES:
        module = importlib.import_module(f"blinder.{module_name}")
        tool_overrides = {
            "architectural_tile_material": "blinder_tile_material",
            "trim_sheet_material": "blinder_trim_material",
            "textile_weave_material": "blinder_textile_material",
        }
        tool = tool_overrides.get(module_name, f"blinder_{module_name}")
        for preset in _preset_names(module):
            family = _family_of(module, preset, family_id)
            tags = sorted({family_id, family, tag, preset, *preset.split("_")})
            records.append(
                {
                    "preset": preset,
                    "family": family_id,
                    "library_family": family,
                    "tool": tool,
                    "module": module_name,
                    "tags": tags,
                    "writes_maps": module_name not in {"volume_material", "smart_material"}
                    or module_name == "smart_material",
                }
            )
    records.sort(key=lambda item: (item["family"], item["preset"]))
    return records


def search(
    query: str | None = None,
    *,
    family: str | None = None,
    tags: list[str] | tuple[str, ...] | None = None,
    limit: int = 50,
) -> dict[str, Any]:
    """Filter the specialized material index."""
    if query is not None and not isinstance(query, str):
        raise ValueError("query must be a string")
    if family is not None and (not isinstance(family, str) or not family.strip()):
        raise ValueError("family must be a nonempty string")
    if tags is not None and (
        not isinstance(tags, (list, tuple)) or any(not isinstance(tag, str) or not tag.strip() for tag in tags)
    ):
        raise ValueError("tags must be a list of nonempty strings")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1 or limit > 500:
        raise ValueError("limit must be an integer from 1 to 500")

    needle = (query or "").strip().lower()
    family_key = family.strip().lower() if isinstance(family, str) else None
    tag_keys = [tag.strip().lower() for tag in tags] if tags else []
    hits = []
    for record in index():
        haystack = " ".join(
            [record["preset"], record["family"], record["library_family"], record["tool"], *record["tags"]]
        ).lower()
        if needle and needle not in haystack:
            continue
        if family_key and family_key not in {record["family"], record["library_family"]}:
            continue
        if tag_keys and not all(tag in {item.lower() for item in record["tags"]} or tag in haystack for tag in tag_keys):
            continue
        hits.append(record)
        if len(hits) >= limit:
            break
    return {
        "query": query,
        "family": family,
        "tags": list(tags) if tags else [],
        "count": len(hits),
        "results": hits,
        "indexed": len(index()),
    }


def _write_preset_mtlx(path: Path, stem: str, maps: dict[str, str]) -> str | None:
    """Write MaterialX from maps already produced by a preset library."""
    albedo = maps.get("albedo") or maps.get("base_color") or maps.get("basecolor")
    roughness = maps.get("roughness")
    metallic = maps.get("metallic")
    normal = maps.get("normal")
    orm = maps.get("orm")
    if albedo and orm:
        from .material_pack import _write_mtlx as write_pack

        write_pack(path, Path(albedo).name, Path(orm).name)
        return str(path)
    if albedo and roughness and metallic:
        from .material_from_image import _write_mtlx as write_image

        params = {"ior": 1.45}
        # material_from_image expects stem_albedo.png beside the document.
        write_image(path, stem, params)
        return str(path)
    if not albedo:
        return None
    root = ET.Element("materialx", version="1.38")
    surface = ET.SubElement(root, "standard_surface", name=f"SR_{stem}", type="surfaceshader")
    ET.SubElement(surface, "input", name="base_color", type="color3", nodename="albedo_tex")
    material = ET.SubElement(root, "surfacematerial", name=f"MAT_{stem}", type="material")
    ET.SubElement(material, "input", name="surfaceshader", type="surfaceshader", nodename=f"SR_{stem}")
    node = ET.SubElement(root, "tiledimage", name="albedo_tex", type="color3")
    ET.SubElement(node, "input", name="file", type="filename", value=Path(albedo).name, colorspace="srgb_texture")
    if normal:
        ntex = ET.SubElement(root, "tiledimage", name="normal_tex", type="color3")
        ET.SubElement(ntex, "input", name="file", type="filename", value=Path(normal).name, colorspace="lin_rec709")
        nmap = ET.SubElement(root, "normalmap", name="normal_map", type="vector3")
        ET.SubElement(nmap, "input", name="in", type="vector3", nodename="normal_tex")
        ET.SubElement(surface, "input", name="normal", type="vector3", nodename="normal_map")
    ET.ElementTree(root).write(path, encoding="utf-8", xml_declaration=True)
    return str(path)


def bake_library(
    output_dir: str,
    *,
    presets: list[dict[str, str]] | None = None,
    family: str | None = None,
    resolution: int = 32,
    seed: int = 0,
    limit: int = 4,
) -> dict[str, Any]:
    """Bake a small preset batch and write MaterialX beside the maps."""
    import importlib

    if not isinstance(output_dir, str) or not output_dir:
        raise ValueError("output_dir must be a nonempty path")
    if isinstance(resolution, bool) or not isinstance(resolution, int) or not 16 <= resolution <= 4096:
        raise ValueError("resolution must be an integer from 16 to 4096")
    if isinstance(seed, bool) or not isinstance(seed, int) or seed < 0:
        raise ValueError("seed must be an integer >= 0")
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be an integer >= 1")

    selected = presets
    if selected is None:
        found = search(family=family, limit=limit)["results"]
        selected = [{"family": item["family"], "preset": item["preset"], "module": item["module"]} for item in found]
    if not selected:
        raise ValueError("no presets selected for bake")

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    baked = []
    for item in selected[:limit]:
        module_name = item.get("module")
        preset = item.get("preset")
        if not module_name or not preset:
            family_id = item.get("family")
            match = next((row for row in index() if row["preset"] == preset and (family_id is None or row["family"] == family_id)), None)
            if match is None:
                raise ValueError(f"unknown preset {preset!r}")
            module_name = match["module"]
        if module_name in {"volume_material", "smart_material"}:
            continue
        module = importlib.import_module(f"blinder.{module_name}")
        dest = out / f"{module_name}_{preset}"
        dest.mkdir(parents=True, exist_ok=True)
        kwargs: dict[str, Any] = {
            "preset": preset,
            "resolution": resolution,
            "seed": seed,
            "bake": True,
            "create_object": True,
            "export": False,
        }
        try:
            report = module.create(str(dest), **kwargs)
        except TypeError:
            kwargs.pop("bake", None)
            report = module.create(str(dest), **kwargs)
        files = dict(report.get("files") or {})
        maps = {key: value for key, value in files.items() if isinstance(value, str) and value.endswith(".png")}
        if not maps:
            for png in dest.glob("*.png"):
                key = png.stem.split("_")[-1]
                maps[key] = str(png)
        mtlx_path = dest / f"{preset}.mtlx"
        written = _write_preset_mtlx(mtlx_path, preset, maps)
        baked.append(
            {
                "preset": preset,
                "module": module_name,
                "output_dir": str(dest),
                "maps": maps,
                "mtlx": written,
                "ok": bool(report.get("ok", True)),
            }
        )
    return {"output_dir": str(out), "count": len(baked), "baked": baked}


def resolve_preset(
    spec: str,
    *,
    name: str,
    params: dict[str, Any] | None = None,
    replace: bool = True,
):
    """Instantiate any specialized material preset by ``family:preset`` or unique preset name.

    Returns the created ``blinder.types.Material`` renamed to ``name``.
    """
    import importlib
    import inspect
    import tempfile
    import blinder

    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("preset spec must be a nonempty string")
    raw = spec.strip()
    family_hint = None
    preset_name = raw
    if ":" in raw:
        family_hint, preset_name = [part.strip() for part in raw.split(":", 1)]

    rows = index()
    if family_hint is not None:
        matches = [
            row for row in rows
            if row["preset"] == preset_name and (row["family"] == family_hint or row["module"] == family_hint)
        ]
    else:
        matches = [row for row in rows if row["preset"] == preset_name]

    if not matches:
        raise ValueError(f"Unknown specialized material preset {spec!r}")
    if len(matches) > 1:
        choices = [f"{row['family']}:{row['preset']}" for row in matches]
        raise ValueError(f"Ambiguous preset {spec!r}; specify one of {choices}")

    entry = matches[0]
    module_name = entry["module"]
    if module_name == "smart_material":
        raise ValueError(f"Preset {spec!r} requires a target mesh via smart_material.create()")
    module = importlib.import_module(f"blinder.{module_name}")
    sig = inspect.signature(module.create)
    overrides = dict(params or {})
    kwargs: dict[str, Any] = {}
    if "preset" in sig.parameters:
        kwargs["preset"] = preset_name
    for flag, default in (("create_object", False), ("export", False), ("bake", False), ("resolution", 32)):
        if flag in sig.parameters:
            kwargs[flag] = overrides.pop(flag, default)
    for key in list(overrides):
        if key in sig.parameters:
            kwargs[key] = overrides.pop(key)

    if replace and name in blinder.data.materials:
        blinder.data.materials.remove(blinder.data.materials[name])

    with tempfile.TemporaryDirectory(prefix="blinder_preset_resolve_") as tmp:
        if "output_dir" in sig.parameters:
            report = module.create(tmp, **kwargs)
        else:
            report = module.create(**kwargs)

    created_name = report.get("material")
    if not created_name or created_name not in blinder.data.materials:
        raise RuntimeError(f"Preset {spec!r} did not create a material")
    mat = blinder.data.materials[created_name]
    mat.name = name

    # Apply any remaining Principled scalar overrides cleanly.
    shader = (
        next((n for n in mat.node_tree.nodes if n.bl_idname == "ShaderNodeBsdfPrincipled"), None)
        if mat.node_tree is not None
        else None
    )
    if shader is not None and overrides:
        socket_map = {
            "roughness": "Roughness",
            "metallic": "Metallic",
            "ior": "IOR",
            "coat": "Coat Weight",
            "coat_roughness": "Coat Roughness",
            "sheen": "Sheen Weight",
            "sheen_roughness": "Sheen Roughness",
            "subsurface": "Subsurface Weight",
            "transmission": "Transmission Weight",
            "anisotropic": "Anisotropic",
            "thin_film_thickness": "Thin Film Thickness",
            "thin_film_ior": "Thin Film IOR",
            "emission_strength": "Emission Strength",
        }
        for key, value in overrides.items():
            sock_name = socket_map.get(key, key)
            if sock_name in shader.inputs and not shader.inputs[sock_name].is_linked:
                try:
                    shader.inputs[sock_name].default_value = value
                except Exception:
                    pass
    return mat

