# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Apple RealityKit / Quick Look / visionOS USDZ delivery checks.

The profile is opt-in. Generic USDZ packaging and existing delivery
verification stay unchanged unless a caller names this profile.
"""

from __future__ import annotations

import struct
import zipfile
from pathlib import Path
from typing import Any


PROFILE_NAME = "realitykit"
PROFILE_ALIASES = {
    "realitykit": PROFILE_NAME,
    "apple": PROFILE_NAME,
    "quicklook": PROFILE_NAME,
    "quick_look": PROFILE_NAME,
    "visionos": PROFILE_NAME,
    "usd_arkit": PROFILE_NAME,
}

# Delivery budgets for Xcode, Quick Look, and visionOS. Callers may tighten them.
DEFAULT_LIMITS = {
    "max_texture_resolution": 2048,
    "max_textures": 24,
    "max_texture_memory_bytes": 128 * 1024 * 1024,
    "max_joints": 128,
    "max_influences": 4,
    "max_blendshapes": 64,
    "max_spatial_audio": 8,
    "max_physics_bodies": 64,
    "max_colliders": 128,
}

ALLOWED_TEXTURE_FORMATS = {".png", ".jpg", ".jpeg", ".exr", ".avif"}
USD_LAYER_SUFFIXES = {".usd", ".usda", ".usdc"}

_PREVIEW_SHADERS = {
    "UsdPreviewSurface",
    "UsdUVTexture",
    "UsdPrimvarReader_float",
    "UsdPrimvarReader_float2",
    "UsdPrimvarReader_float3",
    "UsdPrimvarReader_float4",
    "UsdPrimvarReader_int",
    "UsdPrimvarReader_string",
    "UsdPrimvarReader_normal",
    "UsdPrimvarReader_point",
    "UsdPrimvarReader_vector",
    "UsdPrimvarReader_matrix",
    "UsdTransform2d",
}
_MATERIALX_PREFIXES = (
    "ND_standard_surface_",
    "ND_open_pbr_",
    "ND_image_",
    "ND_tiledimage_",
    "ND_normalmap",
    "ND_texcoord_",
    "ND_geomtexcoord_",
    "ND_convert_",
    "ND_combine",
    "ND_separate",
    "ND_extract_",
    "ND_constant_",
    "ND_mix_",
    "ND_multiply_",
    "ND_add_",
    "ND_subtract_",
    "ND_clamp_",
    "ND_range_",
    "ND_remap_",
    "ND_luminance_",
    "ND_dot_",
    "ND_normalize_",
    "ND_realitykit_",
)


def resolve_profile(name: str | None) -> str | None:
    if name is None:
        return None
    if not isinstance(name, str) or not name.strip():
        raise ValueError("profile must be a non-empty string")
    key = name.strip().lower()
    if key not in PROFILE_ALIASES:
        known = ", ".join(sorted(PROFILE_ALIASES))
        raise ValueError(f"Unknown USDZ delivery profile {name!r}. Valid profiles: {known}.")
    return PROFILE_ALIASES[key]


def normalize_limits(limits: dict[str, Any] | None) -> dict[str, int]:
    resolved = dict(DEFAULT_LIMITS)
    if limits is None:
        return resolved
    if not isinstance(limits, dict):
        raise ValueError("limits must be an object")
    unknown = sorted(set(limits) - set(DEFAULT_LIMITS))
    if unknown:
        raise ValueError(f"Unknown RealityKit limits: {unknown}")
    for key, value in limits.items():
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            raise ValueError(f"{key} must be a non-negative integer")
        if value > DEFAULT_LIMITS[key]:
            raise ValueError(f"{key} {value} is looser than the RealityKit default {DEFAULT_LIMITS[key]}")
        resolved[key] = value
    return resolved


def _issue(issues: list[dict[str, Any]], ident: str, message: str, hint: str, path: str = "") -> None:
    issues.append({"id": ident, "message": message, "hint": hint, "path": path})


def _png_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n" or data[12:16] != b"IHDR":
        return None
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


def _jpeg_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    offset = 2
    while offset + 9 <= len(data):
        if data[offset] != 0xFF:
            return None
        marker = data[offset + 1]
        offset += 2
        if marker in {0xD8, 0xD9}:
            continue
        if offset + 2 > len(data):
            return None
        length = struct.unpack(">H", data[offset:offset + 2])[0]
        if length < 2 or offset + length > len(data):
            return None
        if marker in {0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF}:
            height, width = struct.unpack(">HH", data[offset + 3:offset + 7])
            return int(width), int(height)
        offset += length
    return None


def _exr_size(data: bytes) -> tuple[int, int] | None:
    if len(data) < 8 or data[:4] != b"\x76\x2f\x31\x01":
        return None
    offset = 8
    while offset < len(data):
        end = data.find(b"\x00", offset)
        if end < 0:
            return None
        name = data[offset:end]
        offset = end + 1
        if not name:
            break
        type_end = data.find(b"\x00", offset)
        if type_end < 0 or type_end + 5 > len(data):
            return None
        attr_type = data[offset:type_end]
        size = struct.unpack("<I", data[type_end + 1:type_end + 5])[0]
        value_at = type_end + 5
        if value_at + size > len(data):
            return None
        if name == b"dataWindow" and attr_type == b"box2i" and size >= 16:
            x_min, y_min, x_max, y_max = struct.unpack("<iiii", data[value_at:value_at + 16])
            return int(x_max - x_min + 1), int(y_max - y_min + 1)
        offset = value_at + size
    return None


def _avif_size(data: bytes) -> tuple[int, int] | None:
    marker = data.find(b"ispe")
    if marker < 4 or marker + 16 > len(data):
        return None
    width, height = struct.unpack(">II", data[marker + 8:marker + 16])
    if width <= 0 or height <= 0:
        return None
    return int(width), int(height)


def texture_info(name: str, data: bytes) -> dict[str, Any]:
    suffix = Path(name).suffix.lower()
    readers = {".png": _png_size, ".jpg": _jpeg_size, ".jpeg": _jpeg_size, ".exr": _exr_size, ".avif": _avif_size}
    size = readers.get(suffix, lambda _data: None)(data)
    width = height = None
    memory = None
    if size is not None:
        width, height = size
        memory = width * height * 4
    return {
        "name": name,
        "format": suffix.lstrip(".") or "unknown",
        "width": width,
        "height": height,
        "rgba8_bytes": memory,
        "allowed": suffix in ALLOWED_TEXTURE_FORMATS,
    }


def _shader_allowed(shader_id: str) -> bool:
    if shader_id in _PREVIEW_SHADERS:
        return True
    return any(shader_id.startswith(prefix) for prefix in _MATERIALX_PREFIXES)


def _asset_text(value: Any) -> str:
    if value is None:
        return ""
    for attr in ("resolvedPath", "path"):
        text = getattr(value, attr, None)
        if text:
            return str(text)
    text = str(value).strip().strip("@")
    return "" if not text or text == "None" else text


def _package_member(asset: str, package: Path) -> str | None:
    text = asset.replace("\\", "/")
    package_text = str(package)
    if text.startswith(package_text):
        text = text[len(package_text):].lstrip("/")
        if text.startswith("[") and "]" in text:
            text = text[1:text.index("]")]
    if "[" in text and text.endswith("]"):
        text = text[text.index("[") + 1:-1]
    if not text or text.startswith("/") or "://" in text or ".." in Path(text).parts:
        return None
    return text


def _mesh_has_uv(prim: Any) -> bool:
    from pxr import UsdGeom

    mesh = UsdGeom.Mesh(prim)
    for name in ("st", "st0", "UVMap", "uv"):
        primvar = UsdGeom.PrimvarsAPI(mesh).GetPrimvar(name)
        if primvar and primvar.HasValue():
            return True
    for primvar in UsdGeom.PrimvarsAPI(mesh).GetPrimvars():
        if primvar.GetTypeName() in {"texCoord2f[]", "texCoord2f"} and primvar.HasValue():
            return True
    return False


def _check_archive(package: Path, issues: list[dict[str, Any]]) -> list[str]:
    if package.suffix.lower() != ".usdz" or not package.is_file():
        _issue(issues, "archive", f"{package.name} is not a USDZ file", "Package the stage with blinder_package_usdz.")
        return []
    try:
        with zipfile.ZipFile(package) as archive:
            names = archive.namelist()
            if not names:
                _issue(issues, "archive", "USDZ archive is empty", "Repackage the stage so the root layer is the first member.")
                return []
            if Path(names[0]).suffix.lower() not in USD_LAYER_SUFFIXES:
                _issue(
                    issues, "archive", f"First USDZ member {names[0]!r} is not a USD layer",
                    "Put the root .usd, .usda, or .usdc layer first in the archive.", names[0],
                )
            if len(names) != len(set(names)):
                _issue(issues, "archive", "USDZ archive contains duplicate member names", "Repackage with unique member names.")
            for info in archive.infolist():
                if info.compress_type != zipfile.ZIP_STORED:
                    _issue(
                        issues, "archive", f"USDZ member {info.filename!r} is compressed",
                        "USDZ members must be stored uncompressed.", info.filename,
                    )
            try:
                from pxr import Sdf

                native = Sdf.ZipFile.Open(str(package))
                for name in names:
                    file_info = native.GetFileInfo(name)
                    if file_info.dataOffset % 64 or file_info.compressionMethod or file_info.encrypted:
                        _issue(
                            issues, "archive", f"USDZ member {name!r} is not 64-byte aligned and uncompressed",
                            "Repackage with blinder_package_usdz so members stay stored and aligned.", name,
                        )
            except Exception as exc:
                _issue(issues, "archive", f"Could not read USDZ layout: {exc}", "Repackage the stage as a valid USDZ.")
            return names
    except zipfile.BadZipFile:
        _issue(issues, "archive", "File is not a readable USDZ zip archive", "Write a stored zip USDZ with the root layer first.")
        return []


def _check_textures(package: Path, names: list[str], limits: dict[str, int], issues: list[dict[str, Any]]) -> dict[str, Any]:
    textures = []
    memory = 0
    with zipfile.ZipFile(package) as archive:
        for name in names:
            suffix = Path(name).suffix.lower()
            if suffix in USD_LAYER_SUFFIXES or suffix in {".usda", ".usdc", ".usd"}:
                continue
            if suffix in {".m4a", ".mp3", ".wav"}:
                continue
            data = archive.read(name)
            info = texture_info(name, data)
            if suffix not in ALLOWED_TEXTURE_FORMATS and suffix not in USD_LAYER_SUFFIXES:
                # Non-texture sidecar members are allowed only when they are audio.
                if suffix:
                    _issue(
                        issues, "texture_format", f"USDZ member {name!r} uses unsupported format {suffix}",
                        "Embed PNG, JPEG, EXR, or AVIF textures. Convert WebP, KTX, and TIFF before packaging.",
                        name,
                    )
                continue
            textures.append(info)
            if info["width"] is None or info["height"] is None:
                _issue(
                    issues, "texture_format", f"Could not read dimensions for {name}",
                    "Replace the texture with a readable PNG, JPEG, EXR, or AVIF image.", name,
                )
                continue
            longest = max(info["width"], info["height"])
            if longest > limits["max_texture_resolution"]:
                _issue(
                    issues, "texture_resolution",
                    f"{name} is {info['width']}x{info['height']}, above {limits['max_texture_resolution']}",
                    f"Downscale the texture to at most {limits['max_texture_resolution']} pixels on the long edge.",
                    name,
                )
            memory += int(info["rgba8_bytes"] or 0)
    if len(textures) > limits["max_textures"]:
        _issue(
            issues, "texture_count", f"USDZ embeds {len(textures)} textures, above {limits['max_textures']}",
            "Atlas or drop unused maps so the texture count fits the RealityKit budget.",
        )
    if memory > limits["max_texture_memory_bytes"]:
        _issue(
            issues, "texture_memory",
            f"Decoded RGBA8 texture memory is {memory} bytes, above {limits['max_texture_memory_bytes']}",
            "Reduce texture resolution or count so decoded RGBA8 memory fits the budget.",
        )
    return {"count": len(textures), "rgba8_bytes": memory, "textures": textures}


def _check_stage(package: Path, limits: dict[str, int], issues: list[dict[str, Any]]) -> dict[str, Any]:
    from pxr import Ar, Usd, UsdGeom, UsdMedia, UsdShade, UsdSkel

    stage = Usd.Stage.Open(str(package))
    if not stage:
        _issue(issues, "root_layer", "USDZ root layer did not open", "Repackage a readable USD root layer.")
        return {}
    if stage.GetCompositionErrors():
        _issue(
            issues, "root_layer", "USDZ stage has composition errors",
            "Resolve missing references and payloads before packaging.",
        )
    if not stage.GetDefaultPrim():
        _issue(issues, "root_layer", "USDZ stage has no defaultPrim", "Author defaultPrim on the root layer.")

    meters = float(UsdGeom.GetStageMetersPerUnit(stage))
    up_axis = str(UsdGeom.GetStageUpAxis(stage))
    if abs(meters - 1.0) > 1e-6:
        _issue(
            issues, "units", f"metersPerUnit is {meters}, expected 1",
            "Author metersPerUnit = 1 so one stage unit is one meter.",
        )
    if up_axis != "Y":
        _issue(issues, "up_axis", f"upAxis is {up_axis}, expected Y", "Author upAxis = \"Y\" for RealityKit and Quick Look.")

    shader_count = 0
    material_count = 0
    textured_meshes = 0
    max_joints = 0
    max_influences = 0
    blendshapes = 0
    spatial_audio = 0
    physics_bodies = 0
    colliders = 0
    package_members = set()
    with zipfile.ZipFile(package) as archive:
        package_members = set(archive.namelist())

    for prim in stage.Traverse():
        if prim.IsA(UsdMedia.SpatialAudio):
            spatial_audio += 1
            audio = UsdMedia.SpatialAudio(prim)
            file_attr = audio.GetFilePathAttr()
            asset = _asset_text(file_attr.Get()) if file_attr else ""
            if not asset:
                _issue(
                    issues, "spatial_audio", f"{prim.GetPath()} has no filePath",
                    "Author UsdMedia.SpatialAudio.filePath and bundle the clip.", str(prim.GetPath()),
                )
            else:
                member = _package_member(asset, package)
                if member is None or (
                    member not in package_members
                    and Path(member).name not in {Path(item).name for item in package_members}
                ):
                    _issue(
                        issues, "spatial_audio", f"SpatialAudio clip {asset!r} is not bundled inside the USDZ",
                        "Package every audio clip into the USDZ.", str(prim.GetPath()),
                    )
        applied = set(prim.GetAppliedSchemas())
        if applied & {"PhysicsRigidBodyAPI", "PhysicsMassAPI"}:
            physics_bodies += 1
        if applied & {"PhysicsCollisionAPI", "PhysicsMeshCollisionAPI"}:
            colliders += 1
        if prim.IsA(UsdShade.Material):
            material_count += 1
        if prim.IsA(UsdShade.Shader):
            shader_count += 1
            shader = UsdShade.Shader(prim)
            shader_id = ""
            getter = getattr(shader, "GetShaderId", None)
            if getter is not None:
                try:
                    shader_id = str(getter() or "")
                except TypeError:
                    shader_id = ""
            if not shader_id:
                attr = shader.GetIdAttr()
                shader_id = str(attr.Get() or "") if attr else ""
            if not shader_id or not _shader_allowed(shader_id):
                _issue(
                    issues, "shader", f"Unsupported shader {shader_id or '<missing>'}",
                    "Use UsdPreviewSurface or a supported MaterialX node, and remove custom shader ids.",
                    str(prim.GetPath()),
                )
            if shader_id == "UsdUVTexture" or shader_id.startswith("ND_image_"):
                file_input = shader.GetInput("file")
                asset = _asset_text(file_input.Get()) if file_input is not None else ""
                if not asset:
                    _issue(
                        issues, "texture_input", f"{prim.GetPath()} has no texture file",
                        "Connect the texture shader to an embedded image.", str(prim.GetPath()),
                    )
                else:
                    member = _package_member(asset, package)
                    external = (
                        member is None
                        or (member not in package_members and Path(member).name not in {Path(item).name for item in package_members})
                    )
                    resolved = ""
                    if file_input is not None:
                        resolved = _asset_text(file_input.Get())
                    if Ar.IsPackageRelativePath(asset) or (resolved and Ar.IsPackageRelativePath(resolved)):
                        external = False
                    if external or (member and member not in package_members and not any(item.endswith("/" + Path(member).name) or item == Path(member).name for item in package_members)):
                        _issue(
                            issues, "texture_path", f"Texture {asset!r} is not bundled inside the USDZ",
                            "Package every texture into the USDZ and use a relative archive path.",
                            str(prim.GetPath()),
                        )
                    suffix = Path(asset.split("[")[-1].rstrip("]")).suffix.lower()
                    if suffix and suffix not in ALLOWED_TEXTURE_FORMATS:
                        _issue(
                            issues, "texture_format", f"Texture {asset!r} uses unsupported format {suffix}",
                            "Convert the texture to PNG, JPEG, EXR, or AVIF.", str(prim.GetPath()),
                        )

        if prim.IsA(UsdSkel.Skeleton):
            joints = UsdSkel.Skeleton(prim).GetJointsAttr().Get() or []
            max_joints = max(max_joints, len(joints))
            if len(joints) > limits["max_joints"]:
                _issue(
                    issues, "joint_count", f"Skeleton {prim.GetPath()} has {len(joints)} joints, above {limits['max_joints']}",
                    f"Reduce the skeleton to at most {limits['max_joints']} joints.", str(prim.GetPath()),
                )
        if prim.IsA(UsdSkel.BlendShape):
            blendshapes += 1

        if not prim.IsA(UsdGeom.Mesh):
            continue
        binding = UsdShade.MaterialBindingAPI(prim)
        bound = binding.ComputeBoundMaterial()
        material = bound[0] if isinstance(bound, tuple) else bound
        rel = prim.GetRelationship("material:binding")
        if rel and rel.HasAuthoredTargets() and (not material or not material.GetPrim().IsValid()):
            _issue(
                issues, "material_binding", f"Mesh {prim.GetPath()} has a broken material binding",
                "Bind a valid Material prim, or remove the dangling material:binding.", str(prim.GetPath()),
            )
        uses_texture = False
        if material and material.GetPrim().IsValid():
            for child in Usd.PrimRange(material.GetPrim()):
                if child.IsA(UsdShade.Shader):
                    shader = UsdShade.Shader(child)
                    shader_id = str(shader.GetIdAttr().Get() or "")
                    if shader_id == "UsdUVTexture" or shader_id.startswith("ND_image_"):
                        uses_texture = True
        if uses_texture:
            textured_meshes += 1
            if not _mesh_has_uv(prim):
                _issue(
                    issues, "uv", f"Textured mesh {prim.GetPath()} has no UV primvar",
                    "Author primvars:st on every textured mesh.", str(prim.GetPath()),
                )

        if prim.HasAPI(UsdSkel.BindingAPI):
            skel_binding = UsdSkel.BindingAPI(prim)
            weights = skel_binding.GetJointWeightsPrimvar()
            indices = skel_binding.GetJointIndicesPrimvar()
            element = 0
            if indices and indices.HasValue():
                element = max(element, int(indices.GetElementSize() or 0))
            if weights and weights.HasValue():
                element = max(element, int(weights.GetElementSize() or 0))
                values = weights.Get()
                width = int(weights.GetElementSize() or 1)
                if values is not None and width > 0:
                    for start in range(0, len(values), width):
                        active = sum(1 for weight in values[start:start + width] if abs(float(weight)) > 1e-6)
                        max_influences = max(max_influences, active)
            max_influences = max(max_influences, element if element and not (weights and weights.HasValue()) else max_influences)
            if element > limits["max_influences"] or max_influences > limits["max_influences"]:
                _issue(
                    issues, "skin_influences",
                    f"Mesh {prim.GetPath()} uses more than {limits['max_influences']} skin influences per vertex",
                    "Limit each vertex to the 4 strongest joints and renormalize the weights.",
                    str(prim.GetPath()),
                )
            shapes = skel_binding.GetBlendShapesAttr().Get() if skel_binding.GetBlendShapesAttr() else None
            if shapes and len(shapes) > limits["max_blendshapes"]:
                _issue(
                    issues, "blendshapes",
                    f"Mesh {prim.GetPath()} has {len(shapes)} blendshapes, above {limits['max_blendshapes']}",
                    f"Reduce blendshapes to at most {limits['max_blendshapes']}.", str(prim.GetPath()),
                )

    if blendshapes > limits["max_blendshapes"]:
        _issue(
            issues, "blendshapes", f"Stage has {blendshapes} blendshapes, above {limits['max_blendshapes']}",
            f"Reduce BlendShape prims to at most {limits['max_blendshapes']}.",
        )
    if spatial_audio > limits["max_spatial_audio"]:
        _issue(
            issues, "spatial_audio",
            f"Stage has {spatial_audio} SpatialAudio prims, above {limits['max_spatial_audio']}",
            f"Keep SpatialAudio prims at or below {limits['max_spatial_audio']}.",
        )
    if physics_bodies > limits["max_physics_bodies"]:
        _issue(
            issues, "physics",
            f"Stage has {physics_bodies} rigid-body or mass APIs, above {limits['max_physics_bodies']}",
            f"Reduce UsdPhysics bodies to at most {limits['max_physics_bodies']}. This check does not simulate.",
        )
    if colliders > limits["max_colliders"]:
        _issue(
            issues, "physics",
            f"Stage has {colliders} collision APIs, above {limits['max_colliders']}",
            f"Reduce UsdPhysics colliders to at most {limits['max_colliders']}. This check does not simulate.",
        )
    return {
        "metersPerUnit": meters,
        "upAxis": up_axis,
        "materials": material_count,
        "shaders": shader_count,
        "textured_meshes": textured_meshes,
        "max_joints": max_joints,
        "max_influences": max_influences,
        "blendshapes": blendshapes,
        "spatial_audio": spatial_audio,
        "physics_bodies": physics_bodies,
        "colliders": colliders,
    }


def validate_realitykit_usdz(filepath: str, limits: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return structured RealityKit pass/fail diagnostics for one USDZ."""
    package = Path(filepath)
    resolved_limits = normalize_limits(limits)
    issues: list[dict[str, Any]] = []
    names = _check_archive(package, issues)
    textures = {"count": 0, "rgba8_bytes": 0, "textures": []}
    stage = {}
    if names and package.is_file():
        textures = _check_textures(package, names, resolved_limits, issues)
        try:
            stage = _check_stage(package, resolved_limits, issues)
        except Exception as exc:
            _issue(issues, "root_layer", f"Could not inspect USDZ stage: {exc}", "Repackage a readable USDZ and retry.")
    return {
        "ok": not issues,
        "profile": PROFILE_NAME,
        "filepath": str(package),
        "limits": resolved_limits,
        "errors": issues,
        "counts": {**stage, "textures": textures["count"], "texture_memory_bytes": textures["rgba8_bytes"]},
        "textures": textures["textures"],
    }


def find_usdz(directory: str | Path) -> Path:
    root = Path(directory)
    direct = root / "asset.usdz"
    if direct.is_file():
        return direct
    matches = sorted(path for path in root.glob("*.usdz") if path.is_file())
    if len(matches) == 1:
        return matches[0]
    raise ValueError("RealityKit verification needs one USDZ in the delivery directory")
