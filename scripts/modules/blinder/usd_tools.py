# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""OpenUSD stage inspection, VariantSets, and non-destructive `.usda` layer composition helpers."""

from __future__ import annotations

import hashlib
import math
import os
import re
from typing import Any, Sequence

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_ATTR_TYPE_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(\[\])?$")
_ATTR_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(:[A-Za-z_][A-Za-z0-9_]*)*$")
_VEC_DIMS = {
    "float2": 2,
    "float3": 3,
    "float4": 4,
    "double2": 2,
    "double3": 3,
    "double4": 4,
    "color3f": 3,
    "color3d": 3,
    "color4f": 4,
    "normal3f": 3,
    "point3f": 3,
    "vector3f": 3,
    "texCoord2f": 2,
    "half2": 2,
    "half3": 3,
    "half4": 4,
}
_INT_TYPES = {"int", "uint", "int64", "uint64"}
_FLOAT_TYPES = {"float", "double", "half"}


def is_usd_python_available() -> bool:
    """Return True when native `pxr.Usd` Python bindings are available in this build."""
    try:
        from pxr import Usd  # type: ignore[import-not-found]  # noqa: F401
        return True
    except Exception:
        return False


def inspect_usd_stage(filepath: str, *, max_prims: int = 500) -> dict[str, Any]:
    """Inspect a `.usd`/`.usda`/`.usdc`/`.usdz` stage directly via `pxr.Usd` without modifying the active scene."""
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("'filepath' must be a non-empty file path")
    abs_path = os.path.abspath(filepath)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"USD file not found: {abs_path}")

    if not is_usd_python_available():
        raise RuntimeError("Native OpenUSD Python bindings (pxr.Usd) are unavailable in this Blinder build (WITH_USD=OFF)")

    from pxr import Usd, UsdGeom, UsdShade  # type: ignore[import-not-found]

    stage = Usd.Stage.Open(abs_path)
    if stage is None:
        raise RuntimeError(f"pxr.Usd.Stage.Open failed for {abs_path!r}")

    root_layer = stage.GetRootLayer()
    up_axis = str(UsdGeom.GetStageUpAxis(stage))
    meters_per_unit = float(UsdGeom.GetStageMetersPerUnit(stage))
    default_prim = stage.GetDefaultPrim()
    default_prim_name = default_prim.GetName() if default_prim and default_prim.IsValid() else None
    sublayers = [str(p) for p in root_layer.subLayerPaths]

    prims_out: list[dict[str, Any]] = []
    materials_out: list[str] = []
    mesh_count = 0
    total_prims = 0

    for prim in stage.Traverse():
        total_prims += 1
        ptype = str(prim.GetTypeName())
        ppath = str(prim.GetPath())
        if ptype == "Material":
            materials_out.append(ppath)
        if ptype == "Mesh":
            mesh_count += 1
        if len(prims_out) < max_prims:
            rec: dict[str, Any] = {
                "path": ppath,
                "name": prim.GetName(),
                "type": ptype,
                "active": bool(prim.IsActive()),
            }
            if ptype == "Mesh":
                mesh = UsdGeom.Mesh(prim)
                pts = mesh.GetPointsAttr().Get()
                fvc = mesh.GetFaceVertexCountsAttr().Get()
                rec["vertices"] = len(pts) if pts is not None else 0
                rec["faces"] = len(fvc) if fvc is not None else 0
            binding_api = UsdShade.MaterialBindingAPI(prim)
            bound_mat, _ = binding_api.ComputeBoundMaterial()
            if bound_mat and bound_mat.GetPrim().IsValid():
                rec["material"] = str(bound_mat.GetPath())
            prims_out.append(rec)

    bounds_dict: dict[str, Any] | None = None
    try:
        bbox_cache = UsdGeom.BBoxCache(Usd.TimeCode.Default(), [UsdGeom.Tokens.default_, UsdGeom.Tokens.render])
        world_box = bbox_cache.ComputeWorldBound(stage.GetPseudoRoot())
        rng = world_box.ComputeAlignedRange()
        if not rng.IsEmpty():
            mn = rng.GetMin()
            mx = rng.GetMax()
            bounds_dict = {
                "min": [round(float(mn[i]), 6) for i in range(3)],
                "max": [round(float(mx[i]), 6) for i in range(3)],
                "dimensions": [round(float(mx[i] - mn[i]), 6) for i in range(3)],
            }
    except Exception:
        bounds_dict = None

    return {
        "filepath": abs_path,
        "bytes": os.path.getsize(abs_path),
        "up_axis": up_axis,
        "meters_per_unit": meters_per_unit,
        "default_prim": default_prim_name,
        "time_codes_per_second": stage.GetTimeCodesPerSecond(),
        "frames_per_second": stage.GetFramesPerSecond(),
        "start_time_code": stage.GetStartTimeCode(),
        "end_time_code": stage.GetEndTimeCode(),
        "sublayers": sublayers,
        "prim_count": total_prims,
        "mesh_count": mesh_count,
        "materials": materials_out,
        "bounds": bounds_dict,
        "truncated": total_prims > max_prims,
        "prims": prims_out,
    }


def _composed_clocks(refs: list[str], directory: str) -> dict[str, float]:
    """Root-only stage opinions are not inherited from sublayers."""
    if not is_usd_python_available():
        return {}
    from pxr import Sdf

    clock = {}
    intervals = []
    for ref in refs:
        path = os.path.normpath(os.path.join(directory, ref))
        if not os.path.isfile(path):
            continue  # Keep unresolved references in the composition.
        layer = Sdf.Layer.FindOrOpen(path)
        if layer is None:
            continue
        # The strongest authored clock wins as a pair. Sdf resolves an
        # absent timeCodesPerSecond from framesPerSecond, then 24.
        if not clock:
            if layer.HasTimeCodesPerSecond():
                clock["timeCodesPerSecond"] = layer.timeCodesPerSecond
            if layer.HasFramesPerSecond():
                clock["framesPerSecond"] = layer.framesPerSecond
        rate = layer.timeCodesPerSecond
        if not math.isfinite(rate) or rate <= 0:
            raise ValueError(f"Invalid USD timeCodesPerSecond on {ref!r}")
        intervals.append((rate, layer.startTimeCode if layer.HasStartTimeCode() else None,
                          layer.endTimeCode if layer.HasEndTimeCode() else None))
    stage_rate = clock.get("timeCodesPerSecond", clock.get("framesPerSecond", 24.0))
    starts = [a * (stage_rate / rate) for rate, a, _ in intervals if a is not None]
    ends = [b * (stage_rate / rate) for rate, _, b in intervals if b is not None]
    if starts:
        clock["startTimeCode"] = min(starts)
    if ends:
        clock["endTimeCode"] = max(ends)
    if not all(map(math.isfinite, clock.values())) or clock.get("framesPerSecond", 24) <= 0:
        raise ValueError("Invalid USD composition timing")
    return clock


def compose_usd_layers(
    output_usda: str,
    sublayers: Sequence[str],
    *,
    up_axis: str = "Y",
    meters_per_unit: float = 1.0,
    default_prim: str | None = None,
    relative_paths: bool = True,
    create_dirs: bool = True,
) -> dict[str, Any]:
    """Write a non-destructive plain-text `.usda` composition layer referencing `sublayers` (strongest first)."""
    if not isinstance(output_usda, str) or not output_usda.strip():
        raise ValueError("'output_usda' must be a non-empty file path")
    if not output_usda.lower().endswith((".usda", ".usd")):
        raise ValueError(f"'output_usda' must end with '.usda' or '.usd', got {output_usda!r}")
    if not isinstance(sublayers, (list, tuple)) or not sublayers:
        raise ValueError("'sublayers' must be a non-empty list of USD layer paths")

    axis_key = str(up_axis).upper()
    if axis_key not in ("Y", "Z"):
        raise ValueError(f"up_axis must be 'Y' or 'Z', got {up_axis!r}")

    abs_out = os.path.abspath(output_usda)
    out_dir = os.path.dirname(abs_out)
    if create_dirs and out_dir:
        os.makedirs(out_dir, exist_ok=True)

    if default_prim is not None and not isinstance(default_prim, str):
        raise TypeError(f"default_prim must be a string, got {type(default_prim).__name__}")
    if isinstance(default_prim, str) and any(ord(ch) < 32 for ch in default_prim):
        raise ValueError(f"default_prim must not contain control characters: {default_prim!r}")
    if float(meters_per_unit) <= 0 or not math.isfinite(float(meters_per_unit)):
        raise ValueError("meters_per_unit must be a finite number > 0")

    resolved_refs: list[str] = []
    for layer in sublayers:
        ref = _resolve_usd_ref(layer, out_dir, relative_paths)
        source = os.path.join(out_dir, ref)
        if os.path.realpath(source) == os.path.realpath(abs_out) or (
                os.path.exists(abs_out) and os.path.exists(source) and os.path.samefile(source, abs_out)):
            raise ValueError("Composition output must not replace a source sublayer")
        resolved_refs.append(ref)

    clock = _composed_clocks(resolved_refs, out_dir)
    lines = ["#usda 1.0", "("]
    if default_prim:
        lines.append(f"    defaultPrim = {_usd_quote(default_prim)}")
    lines.extend(f"    {key} = {value!r}" for key, value in clock.items())
    lines.append(f"    metersPerUnit = {float(meters_per_unit):g}")
    lines.append("    subLayers = [")
    for idx, ref in enumerate(resolved_refs):
        comma = "," if idx < len(resolved_refs) - 1 else ""
        lines.append(f"        @{ref}@{comma}")
    lines.append("    ]")
    lines.append(f'    upAxis = "{axis_key}"')
    lines.append(")")
    lines.append("")

    raw = "\n".join(lines).encode("utf-8")
    with open(abs_out, "wb") as fh:
        fh.write(raw)

    validated_prims: int | None = None
    if is_usd_python_available():
        from pxr import Usd  # type: ignore[import-not-found]
        stage = Usd.Stage.Open(abs_out)
        if stage is None:
            raise RuntimeError(f"Composed USD stage failed to open via pxr.Usd: {abs_out}")
        validated_prims = sum(1 for _ in stage.Traverse())

    return {
        "filepath": abs_out,
        "bytes": len(raw),
        "sha256": hashlib.sha256(raw).hexdigest(),
        "up_axis": axis_key,
        "meters_per_unit": float(meters_per_unit),
        "default_prim": default_prim,
        "sublayers": resolved_refs,
        "time_codes_per_second": clock.get("timeCodesPerSecond"),
        "frames_per_second": clock.get("framesPerSecond"),
        "start_time_code": clock.get("startTimeCode"),
        "end_time_code": clock.get("endTimeCode"),
        "pxr_validated": validated_prims is not None,
        "prim_count": validated_prims,
    }


def _sha256_bytes(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _axis_key(up_axis: str) -> str:
    axis = str(up_axis).upper()
    if axis not in ("Y", "Z"):
        raise ValueError(f"up_axis must be 'Y' or 'Z', got {up_axis!r}")
    return axis


def _prepare_output(output_usda: str, *, create_dirs: bool) -> tuple[str, str]:
    if not isinstance(output_usda, str) or not output_usda.strip():
        raise ValueError("'output_usda' must be a non-empty file path")
    if not output_usda.lower().endswith((".usda", ".usd")):
        raise ValueError(f"'output_usda' must end with '.usda' or '.usd', got {output_usda!r}")
    abs_out = os.path.abspath(output_usda)
    out_dir = os.path.dirname(abs_out)
    if create_dirs and out_dir:
        os.makedirs(out_dir, exist_ok=True)
    return abs_out, out_dir


def _resolve_usd_ref(path: str, out_dir: str, relative_paths: bool) -> str:
    if not isinstance(path, str) or not path.strip():
        raise ValueError(f"Invalid USD asset path: {path!r}")
    if "@" in path or any(ord(ch) < 32 for ch in path):
        raise ValueError(f"USD asset path must not contain '@' or control characters: {path!r}")
    if relative_paths and out_dir:
        if os.path.isabs(path):
            rel = os.path.relpath(path, out_dir).replace(os.sep, "/")
        else:
            rel = path.replace(os.sep, "/")
        if not rel.startswith((".", "/")):
            rel = "./" + rel
        return rel
    full = path if os.path.isabs(path) else os.path.join(out_dir, path)
    return os.path.abspath(full).replace(os.sep, "/")


def _require_ident(value: str, label: str) -> str:
    if not isinstance(value, str) or not _IDENT_RE.match(value):
        raise ValueError(f"{label} must be a USD identifier, got {value!r}")
    return value


def _split_prim_path(prim_path: str) -> list[str]:
    if not isinstance(prim_path, str) or not prim_path.startswith("/"):
        raise ValueError(f"prim_path must be an absolute USD path, got {prim_path!r}")
    parts = [p for p in prim_path.split("/") if p]
    if not parts or any(part == "" for part in prim_path.split("/")):
        # Reject missing components (`//`) while still allowing the leading slash.
        if prim_path != "/" + "/".join(parts) or not parts:
            raise ValueError(f"Invalid prim path: {prim_path!r}")
    for part in parts:
        _require_ident(part, f"Prim name in {prim_path!r}")
    return parts


def _usd_quote(text: str) -> str:
    raw = str(text)
    if any(ord(ch) < 32 and ch not in "\n\r\t" for ch in raw):
        raise ValueError(f"USD string contains unsupported control characters: {text!r}")
    escaped = (
        raw.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _fmt_float(value: float) -> str:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"USD numeric value must be finite, got {value!r}")
    if abs(number - round(number)) < 1e-9:
        return str(int(round(number)))
    text = f"{number:.6f}".rstrip("0").rstrip(".")
    return text if text not in ("", "-") else "0"


def _fmt_scalar(value: Any, typ: str) -> str:
    if typ in ("string", "token"):
        return _usd_quote(str(value))
    if typ == "bool":
        return "true" if bool(value) else "false"
    if typ in _INT_TYPES:
        return str(int(value))
    if typ in _FLOAT_TYPES or typ not in _VEC_DIMS:
        return _fmt_float(value)
    raise ValueError(f"Unsupported USD scalar type {typ!r}")


def _fmt_vec(value: Any, dim: int) -> str:
    if not isinstance(value, (list, tuple)) or len(value) != dim:
        raise ValueError(f"Expected a {dim}-vector, got {value!r}")
    return "(" + ", ".join(_fmt_float(v) for v in value) + ")"


def _fmt_typed_value(typ: str, value: Any) -> str:
    array = typ.endswith("[]")
    base = typ[:-2] if array else typ
    if array:
        if not isinstance(value, (list, tuple)):
            raise ValueError(f"Array attribute value must be a list, got {value!r}")
        if base in _VEC_DIMS:
            items = [_fmt_vec(item, _VEC_DIMS[base]) for item in value]
        else:
            items = [_fmt_scalar(item, base) for item in value]
        return "[" + ", ".join(items) + "]"
    if base in _VEC_DIMS:
        return _fmt_vec(value, _VEC_DIMS[base])
    return _fmt_scalar(value, base)


def _parse_attr_key(key: str) -> tuple[bool, str, str]:
    text = str(key).strip()
    uniform = False
    if text.startswith("uniform "):
        uniform = True
        text = text[len("uniform ") :].strip()
    parts = text.split(None, 1)
    if len(parts) != 2 or not parts[0] or not parts[1]:
        raise ValueError(
            "Attribute keys must look like 'double3 xformOp:scale' or 'float inputs:roughness', "
            f"got {key!r}"
        )
    typ, name = parts[0], parts[1]
    if not _ATTR_TYPE_RE.match(typ) or not _ATTR_NAME_RE.match(name):
        raise ValueError(
            "Attribute type and name must be USD tokens "
            "(for example 'double3 xformOp:scale'), "
            f"got {key!r}"
        )
    return uniform, typ, name


def _emit_attributes(attributes: dict[str, Any], indent: str) -> list[str]:
    if not isinstance(attributes, dict):
        raise TypeError("'attributes' must be a dict of typed USD attributes")
    parsed: list[tuple[bool, str, str, Any]] = []
    names: list[str] = []
    for key, value in attributes.items():
        uniform, typ, name = _parse_attr_key(str(key))
        parsed.append((uniform, typ, name, value))
        names.append(name)
    lines: list[str] = []
    if any(name.startswith("xformOp:") for name in names) and "xformOpOrder" not in names:
        ops = [name for name in names if name.startswith("xformOp:")]
        quoted = ", ".join(_usd_quote(op) for op in ops)
        lines.append(f"{indent}uniform token[] xformOpOrder = [{quoted}]")
    for uniform, typ, name, value in parsed:
        prefix = "uniform " if uniform else ""
        lines.append(f"{indent}{prefix}{typ} {name} = {_fmt_typed_value(typ, value)}")
    return lines


def _color3(value: Any, label: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) not in (3, 4):
        raise ValueError(f"{label} must be an RGB or RGBA sequence, got {value!r}")
    return [float(value[0]), float(value[1]), float(value[2])]


def _variant_shading_lines(prim_path: str, variant_name: str, spec: dict[str, Any], indent: str) -> list[str]:
    color = spec.get("color", spec.get("base_color"))
    has_shade = color is not None or "metallic" in spec or "roughness" in spec
    if not has_shade:
        return []
    rgb = _color3(color, f"variant {variant_name!r} color") if color is not None else [0.8, 0.8, 0.8]
    metallic = float(spec.get("metallic", 0.0))
    roughness = float(spec.get("roughness", 0.5))
    mat_name = "Look_" + re.sub(r"[^A-Za-z0-9_]", "_", variant_name)
    if not _IDENT_RE.match(mat_name):
        mat_name = "Look_Variant"
    mat_path = prim_path.rstrip("/") + "/Looks/" + mat_name
    shader_path = mat_path + "/PreviewSurface"
    lines = [
        f"{indent}color3f[] primvars:displayColor = [{_fmt_vec(rgb, 3)}]",
        f'{indent}def Scope "Looks" {{',
        f'{indent}    def Material "{mat_name}" {{',
        f"{indent}        token outputs:surface.connect = <{shader_path}.outputs:surface>",
        "",
        f'{indent}        def Shader "PreviewSurface" {{',
        f'{indent}            uniform token info:id = "UsdPreviewSurface"',
        f"{indent}            color3f inputs:diffuseColor = {_fmt_vec(rgb, 3)}",
        f"{indent}            float inputs:metallic = {_fmt_float(metallic)}",
        f"{indent}            float inputs:roughness = {_fmt_float(roughness)}",
        f"{indent}            token outputs:surface",
        f"{indent}        }}",
        f"{indent}    }}",
        f"{indent}}}",
        f"{indent}rel material:binding = <{mat_path}>",
    ]
    return lines


def _validate_stage_opens(abs_out: str) -> bool:
    if not is_usd_python_available():
        return False
    from pxr import Usd  # type: ignore[import-not-found]

    stage = Usd.Stage.Open(abs_out)
    if stage is None:
        raise RuntimeError(f"USD stage failed to open via pxr.Usd: {abs_out}")
    return True


def _write_usda(abs_out: str, lines: list[str]) -> tuple[bytes, str]:
    raw = ("\n".join(lines) + "\n").encode("utf-8")
    with open(abs_out, "wb") as fh:
        fh.write(raw)
    return raw, _sha256_bytes(raw)


def create_usd_variant_set(
    output_usda: str,
    prim_path: str,
    variant_set_name: str,
    variants: dict[str, Any],
    *,
    default_variant: str | None = None,
    base_layer: str | None = None,
    up_axis: str = "Y",
    meters_per_unit: float = 1.0,
    relative_paths: bool = True,
    create_dirs: bool = True,
) -> dict[str, Any]:
    """Write a `#usda 1.0` stage that selects a `VariantSet` on `prim_path`.

    Each variant may reference or payload an external layer, override preview shading
    (`color` / `base_color`, `metallic`, `roughness`), and author simple typed attributes.
    """
    if not isinstance(variants, dict) or not variants:
        raise ValueError("'variants' must be a non-empty dict of variant name -> spec")
    set_name = _require_ident(str(variant_set_name), "variant_set_name")
    parts = _split_prim_path(prim_path)
    chosen = default_variant if default_variant is not None else next(iter(variants))
    if chosen not in variants:
        raise ValueError(f"default_variant {chosen!r} is not in variants {sorted(variants)}")
    axis = _axis_key(up_axis)
    if float(meters_per_unit) <= 0:
        raise ValueError("meters_per_unit must be > 0")

    abs_out, out_dir = _prepare_output(output_usda, create_dirs=create_dirs)
    base_ref = _resolve_usd_ref(base_layer, out_dir, relative_paths) if base_layer else None

    header = ["#usda 1.0", "("]
    header.append(f"    defaultPrim = {_usd_quote(parts[0])}")
    header.append(f"    metersPerUnit = {float(meters_per_unit):g}")
    if base_ref is not None:
        header.append("    subLayers = [")
        header.append(f"        @{base_ref}@")
        header.append("    ]")
    header.append(f'    upAxis = "{axis}"')
    header.append(")")
    header.append("")

    body: list[str] = []
    body.append(f'    variants = {{')
    body.append(f"        string {set_name} = {_usd_quote(str(chosen))}")
    body.append("    }")
    body.append(f"    prepend variantSets = {_usd_quote(set_name)}")

    variant_blocks: list[str] = []
    variant_blocks.append(f'    variantSet "{set_name}" = {{')
    for variant_name, spec in variants.items():
        if (
            not isinstance(variant_name, str)
            or not variant_name.strip()
            or any(ord(ch) < 32 for ch in variant_name)
        ):
            raise ValueError(f"Invalid variant name: {variant_name!r}")
        if spec is None:
            spec = {}
        if not isinstance(spec, dict):
            raise TypeError(f"Variant {variant_name!r} spec must be a dict, got {type(spec).__name__}")
        meta: list[str] = []
        if spec.get("reference"):
            ref = _resolve_usd_ref(str(spec["reference"]), out_dir, relative_paths)
            meta.append(f"            prepend references = @{ref}@")
        if spec.get("payload"):
            payload = _resolve_usd_ref(str(spec["payload"]), out_dir, relative_paths)
            meta.append(f"            prepend payload = @{payload}@")
        if meta:
            variant_blocks.append(f"        {_usd_quote(variant_name)} (")
            variant_blocks.extend(meta)
            variant_blocks.append("        ) {")
        else:
            variant_blocks.append(f"        {_usd_quote(variant_name)} {{")
        if spec.get("attributes"):
            variant_blocks.extend(_emit_attributes(spec["attributes"], "            "))
        variant_blocks.extend(_variant_shading_lines(prim_path, variant_name, spec, "            "))
        variant_blocks.append("        }")
    variant_blocks.append("    }")

    lines = list(header)
    indent = ""
    for index, part in enumerate(parts):
        lines.append(f'{indent}def Xform "{part}"' + (" (" if index == len(parts) - 1 else " {"))
        if index == len(parts) - 1:
            lines.extend(body)
            lines.append(")")
            lines.append("{")
            lines.extend(variant_blocks)
            lines.append("}")
        indent += "    "
    # Close intermediate prims from the inside out.
    for depth in range(len(parts) - 2, -1, -1):
        lines.append("    " * depth + "}")

    raw, digest = _write_usda(abs_out, lines)
    validated = _validate_stage_opens(abs_out)
    return {
        "filepath": abs_out,
        "bytes": len(raw),
        "sha256": digest,
        "prim_path": "/" + "/".join(parts),
        "variant_set_name": set_name,
        "default_variant": str(chosen),
        "variants": sorted(str(name) for name in variants),
        "pxr_validated": validated,
    }


def _material_signature(binding: dict[str, Any]) -> tuple[Any, ...]:
    color = binding.get("base_color", binding.get("color", [0.8, 0.8, 0.8]))
    rgb = tuple(_color3(color, "base_color"))
    metallic = float(binding.get("metallic", 0.0))
    roughness = float(binding.get("roughness", 0.5))
    emissive = binding.get("emissive_color")
    emissive_t = None if emissive is None else tuple(_color3(emissive, "emissive_color"))
    opacity = None if binding.get("opacity") is None else float(binding["opacity"])
    return (rgb, metallic, roughness, emissive_t, opacity)


def _emit_preview_material(name: str, binding: dict[str, Any], indent: str) -> list[str]:
    rgb, metallic, roughness, emissive, opacity = _material_signature(binding)
    mat_path = f"/Looks/{name}"
    shader_path = f"{mat_path}/PreviewSurface"
    lines = [
        f'{indent}def Material "{name}" {{',
        f"{indent}    token outputs:surface.connect = <{shader_path}.outputs:surface>",
        "",
        f'{indent}    def Shader "PreviewSurface" {{',
        f'{indent}        uniform token info:id = "UsdPreviewSurface"',
        f"{indent}        color3f inputs:diffuseColor = {_fmt_vec(rgb, 3)}",
        f"{indent}        float inputs:metallic = {_fmt_float(metallic)}",
        f"{indent}        float inputs:roughness = {_fmt_float(roughness)}",
    ]
    if emissive is not None:
        lines.append(f"{indent}        color3f inputs:emissiveColor = {_fmt_vec(emissive, 3)}")
    if opacity is not None:
        lines.append(f"{indent}        float inputs:opacity = {_fmt_float(opacity)}")
    lines.append(f"{indent}        token outputs:surface")
    lines.append(f"{indent}    }}")
    lines.append(f"{indent}}}")
    return lines


def _emit_over_tree(bindings: list[dict[str, Any]]) -> list[str]:
    class _Node:
        def __init__(self) -> None:
            self.children: dict[str, _Node] = {}
            self.material: str | None = None

    root = _Node()
    seen_paths: set[str] = set()
    for binding in bindings:
        parts = _split_prim_path(str(binding["prim_path"]))
        canonical = "/" + "/".join(parts)
        if canonical in seen_paths:
            raise ValueError(f"Duplicate material override for prim {canonical}")
        seen_paths.add(canonical)
        node = root
        for part in parts:
            node = node.children.setdefault(part, _Node())
        node.material = str(binding["material_name"])

    def _walk(node: _Node, indent: str) -> list[str]:
        lines: list[str] = []
        for name, child in node.children.items():
            lines.append(f'{indent}over "{name}" {{')
            if child.material is not None:
                lines.append(f"{indent}    rel material:binding = </Looks/{child.material}>")
            lines.extend(_walk(child, indent + "    "))
            lines.append(f"{indent}}}")
        return lines

    return _walk(root, "")


def create_usd_material_override_layer(
    output_usda: str,
    target_layer: str,
    bindings: Sequence[dict[str, Any]],
    *,
    up_axis: str = "Y",
    meters_per_unit: float = 1.0,
    relative_paths: bool = True,
    create_dirs: bool = True,
) -> dict[str, Any]:
    """Write a non-destructive `#usda 1.0` lookdev layer that binds `UsdPreviewSurface` materials."""
    if not isinstance(bindings, (list, tuple)) or not bindings:
        raise ValueError("'bindings' must be a non-empty list of material binding dicts")
    axis = _axis_key(up_axis)
    if float(meters_per_unit) <= 0:
        raise ValueError("meters_per_unit must be > 0")
    abs_out, out_dir = _prepare_output(output_usda, create_dirs=create_dirs)
    target_ref = _resolve_usd_ref(target_layer, out_dir, relative_paths)

    normalized: list[dict[str, Any]] = []
    signatures: dict[str, tuple[Any, ...]] = {}
    for index, binding in enumerate(bindings):
        if not isinstance(binding, dict):
            raise TypeError(f"bindings[{index}] must be a dict")
        mat_name = binding.get("material_name")
        _require_ident(str(mat_name), f"bindings[{index}].material_name")
        if not binding.get("prim_path"):
            raise ValueError(f"bindings[{index}] requires 'prim_path'")
        sig = _material_signature(binding)
        previous = signatures.get(str(mat_name))
        if previous is not None and previous != sig:
            raise ValueError(f"Material {mat_name!r} is bound with conflicting shading parameters")
        signatures[str(mat_name)] = sig
        normalized.append(binding)

    lines = [
        "#usda 1.0",
        "(",
        f"    metersPerUnit = {float(meters_per_unit):g}",
        "    subLayers = [",
        f"        @{target_ref}@",
        "    ]",
        f'    upAxis = "{axis}"',
        ")",
        "",
        'def Scope "Looks" {',
    ]
    material_names = list(dict.fromkeys(str(b["material_name"]) for b in normalized))
    first_binding = {str(b["material_name"]): b for b in normalized}
    for mat_name in material_names:
        lines.extend(_emit_preview_material(mat_name, first_binding[mat_name], "    "))
    lines.append("}")
    lines.append("")
    lines.extend(_emit_over_tree(normalized))

    raw, digest = _write_usda(abs_out, lines)
    validated = _validate_stage_opens(abs_out)
    return {
        "filepath": abs_out,
        "bytes": len(raw),
        "sha256": digest,
        "target_layer": target_ref,
        "binding_count": len(normalized),
        "materials": sorted(material_names),
        "pxr_validated": validated,
    }


__all__ = [
    "compose_usd_layers",
    "create_usd_material_override_layer",
    "create_usd_variant_set",
    "inspect_usd_stage",
    "is_usd_python_available",
]
