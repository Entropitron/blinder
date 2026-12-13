# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Inspect a composed OpenUSD stage and author sparse overrides on it.

Edits are opinions in one root layer: a new stronger layer that sublayers the
existing stage, or the stage's current root layer. Weaker sublayers, references,
and payloads are not rewritten, and the composed stage is not flattened.

Callers must serialize use of a given stage. The returned dictionaries are
JSON-ready so an MCP tool can pass them through unchanged.
"""

from __future__ import annotations

import hashlib
import math
import os
import re
from typing import Any, Mapping, Sequence

_IDENT_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")
_PROP_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*(:[A-Za-z_][A-Za-z0-9_]*)*$")
_LAYER_SUFFIXES = (".usda", ".usdc", ".usd")

_SCALAR_TYPES = (
    "bool",
    "uchar",
    "int",
    "uint",
    "int64",
    "uint64",
    "half",
    "float",
    "double",
    "string",
    "token",
    "asset",
    "float2",
    "float3",
    "float4",
    "double2",
    "double3",
    "double4",
    "half2",
    "half3",
    "half4",
    "color3f",
    "color3d",
    "color4f",
    "normal3f",
    "point3f",
    "vector3f",
    "texCoord2f",
    "texCoord3f",
    "quatf",
    "quatd",
    "quath",
    "matrix4d",
)

_EDIT_KEYS = {"prim_path", "metadata", "variant_selections", "attributes", "relationships", "xform",
              "refresh_shape_extent", "domain"}
_METADATA_KEYS = {
    "active",
    "hidden",
    "instanceable",
    "kind",
    "documentation",
    "comment",
    "custom_data",
    "asset_info",
    "api_schemas",
}
_ATTR_KEYS = {"name", "type", "custom", "variability", "value", "time_samples", "interpolation"}
_REL_KEYS = {"name", "targets", "mode", "custom"}
_REL_MODES = {"prepend", "append", "set", "remove"}
_XFORM_CHANNELS = {
    "translate": ("translate", 3),
    "rotate_xyz": ("rotateXYZ", 3),
    "rotate_x": ("rotateX", 1),
    "rotate_y": ("rotateY", 1),
    "rotate_z": ("rotateZ", 1),
    "scale": ("scale", 3),
    "orient": ("orient", 4),
    "transform": ("transform", 16),
}
_XFORM_KEYS = set(_XFORM_CHANNELS) | {"time_samples", "precision", "ops"}
_OP_KEYS = {"name", "op", "suffix", "inverse", "precision", "value", "time_samples"}
_OP_TYPES = (
    "translateX",
    "translateY",
    "translateZ",
    "translate",
    "rotateXYZ",
    "rotateXZY",
    "rotateYXZ",
    "rotateYZX",
    "rotateZXY",
    "rotateZYX",
    "rotateX",
    "rotateY",
    "rotateZ",
    "scaleX",
    "scaleY",
    "scaleZ",
    "scale",
    "orient",
    "transform",
)
_OP_TYPES_BY_LENGTH = tuple(sorted(_OP_TYPES, key=len, reverse=True))
_ADDER = {
    "translate": "AddTranslateOp",
    "translateX": "AddTranslateXOp",
    "translateY": "AddTranslateYOp",
    "translateZ": "AddTranslateZOp",
    "rotateX": "AddRotateXOp",
    "rotateY": "AddRotateYOp",
    "rotateZ": "AddRotateZOp",
    "rotateXYZ": "AddRotateXYZOp",
    "rotateXZY": "AddRotateXZYOp",
    "rotateYXZ": "AddRotateYXZOp",
    "rotateYZX": "AddRotateYZXOp",
    "rotateZXY": "AddRotateZXYOp",
    "rotateZYX": "AddRotateZYXOp",
    "scale": "AddScaleOp",
    "scaleX": "AddScaleXOp",
    "scaleY": "AddScaleYOp",
    "scaleZ": "AddScaleZOp",
    "orient": "AddOrientOp",
    "transform": "AddTransformOp",
}
_VECS = {
    "float2": ("Vec2f", 2),
    "float3": ("Vec3f", 3),
    "float4": ("Vec4f", 4),
    "double2": ("Vec2d", 2),
    "double3": ("Vec3d", 3),
    "double4": ("Vec4d", 4),
    "half2": ("Vec2h", 2),
    "half3": ("Vec3h", 3),
    "half4": ("Vec4h", 4),
    "color3f": ("Vec3f", 3),
    "color3d": ("Vec3d", 3),
    "color4f": ("Vec4f", 4),
    "normal3f": ("Vec3f", 3),
    "point3f": ("Vec3f", 3),
    "vector3f": ("Vec3f", 3),
    "texCoord2f": ("Vec2f", 2),
    "texCoord3f": ("Vec3f", 3),
}
_QUATS = {"quatf": "Quatf", "quatd": "Quatd", "quath": "Quath"}
_INTS = {"uchar": (0, 255), "int": None, "uint": (0, None), "int64": None, "uint64": (0, None)}
_FLOATS = {"half", "float", "double"}
_VT_ARRAY = {
    "bool": "BoolArray",
    "uchar": "UCharArray",
    "int": "IntArray",
    "uint": "UIntArray",
    "int64": "Int64Array",
    "uint64": "UInt64Array",
    "half": "HalfArray",
    "float": "FloatArray",
    "double": "DoubleArray",
    "string": "StringArray",
    "token": "TokenArray",
    "asset": "AssetArray",
    "float2": "Vec2fArray",
    "float3": "Vec3fArray",
    "float4": "Vec4fArray",
    "double2": "Vec2dArray",
    "double3": "Vec3dArray",
    "double4": "Vec4dArray",
    "color3f": "Vec3fArray",
    "color3d": "Vec3dArray",
    "color4f": "Vec4fArray",
    "normal3f": "Vec3fArray",
    "point3f": "Vec3fArray",
    "vector3f": "Vec3fArray",
    "texCoord2f": "Vec2fArray",
    "texCoord3f": "Vec3fArray",
    "quatf": "QuatfArray",
    "quatd": "QuatdArray",
    "quath": "QuathArray",
    "matrix4d": "Matrix4dArray",
}

_PXR: tuple[Any, Any, Any, Any, Any] | None = None
_TYPE_NAMES: dict[str, Any] | None = None


def is_usd_python_available() -> bool:
    """Return True when this process can import ``pxr.Usd``."""
    try:
        from pxr import Usd  # type: ignore[import-not-found]  # noqa: F401
    except Exception:
        return False
    return True


def supported_value_types() -> list[str]:
    """Return the USD value type names ``apply_sparse_overrides`` can author."""
    _require_pxr()
    assert _TYPE_NAMES is not None
    return sorted(_TYPE_NAMES)


def inspect_stage(
    filepath: str,
    *,
    prim_path: str | None = None,
    max_prims: int = 500,
    time_code: float | None = None,
    include_composition: bool = True,
    include_attributes: bool = True,
    include_relationships: bool = True,
    include_variants: bool = True,
    include_xform: bool = True,
    include_metadata: bool = True,
    max_samples: int = 32,
    max_array_items: int = 8,
) -> dict[str, Any]:
    """Read a composed stage without authoring opinions or flattening it.

    ``prim_path`` limits the walk to that prim and its descendants. Attribute
    ``default`` is the value at ``Usd.TimeCode.Default()``. ``time_samples`` are
    samples composed onto the attribute, capped by ``max_samples``. Arrays longer
    than ``max_array_items`` are returned as ``{"length", "truncated", "items"}``.
    """
    _require_pxr()
    Gf, Sdf, Usd, UsdGeom, Vt = _pxr()
    del Gf, Sdf, Vt
    abs_path = _existing_stage_path(filepath)
    if not isinstance(max_prims, int) or isinstance(max_prims, bool) or max_prims < 1:
        raise ValueError("max_prims must be an integer >= 1")
    if not isinstance(max_samples, int) or isinstance(max_samples, bool) or max_samples < 0:
        raise ValueError("max_samples must be an integer >= 0")
    if not isinstance(max_array_items, int) or isinstance(max_array_items, bool) or max_array_items < 0:
        raise ValueError("max_array_items must be an integer >= 0")
    sample_at = None if time_code is None else _finite_number(time_code, "time_code")
    if prim_path is not None:
        _split_prim_path(prim_path)

    stage = _open_stage(abs_path)
    root = stage.GetRootLayer()
    default_prim = stage.GetDefaultPrim()
    start = stage.GetPseudoRoot() if prim_path is None else stage.GetPrimAtPath(prim_path)
    if prim_path is not None and (not start or not start.IsValid()):
        raise ValueError(f"Prim {prim_path!r} does not exist on {abs_path}")

    predicate = getattr(Usd, "PrimAllPrimsPredicate", None)
    if predicate is None or not hasattr(Usd, "PrimRange"):
        found = [prim for prim in stage.Traverse() if not prim.IsPseudoRoot()]
        if prim_path is not None:
            prefix = prim_path.rstrip("/")
            found = [prim for prim in found if str(prim.GetPath()) == prefix or str(prim.GetPath()).startswith(prefix + "/")]
    else:
        found = [prim for prim in Usd.PrimRange(start, predicate) if not prim.IsPseudoRoot()]

    prims: list[dict[str, Any]] = []
    for prim in found:
        if len(prims) >= max_prims:
            break
        prims.append(
            _inspect_prim(
                prim,
                UsdGeom=UsdGeom,
                include_composition=include_composition,
                include_attributes=include_attributes,
                include_relationships=include_relationships,
                include_variants=include_variants,
                include_xform=include_xform,
                include_metadata=include_metadata,
                max_samples=max_samples,
                max_array_items=max_array_items,
                sample_at=sample_at,
            )
        )

    return {
        "filepath": abs_path,
        "root_layer": root.identifier,
        "sublayers": [str(path) for path in root.subLayerPaths],
        "layer_stack": _layer_stack(stage),
        "up_axis": str(UsdGeom.GetStageUpAxis(stage)),
        "meters_per_unit": float(UsdGeom.GetStageMetersPerUnit(stage)),
        "default_prim": str(default_prim.GetPath()) if default_prim and default_prim.IsValid() else None,
        "start_time_code": float(stage.GetStartTimeCode()),
        "end_time_code": float(stage.GetEndTimeCode()),
        "time_codes_per_second": float(stage.GetTimeCodesPerSecond()),
        "frames_per_second": float(stage.GetFramesPerSecond()),
        "prim_count": len(found),
        "truncated": len(found) > max_prims,
        "max_prims": max_prims,
        "flattened": False,
        "prims": prims,
    }


def apply_sparse_overrides(
    filepath: str,
    edits: Mapping[str, Any] | Sequence[Mapping[str, Any]],
    *,
    output_layer: str | None = None,
    create_dirs: bool = True,
    relative_paths: bool = True,
) -> dict[str, Any]:
    """Author sparse overrides for prims that already exist on ``filepath``.

    When ``output_layer`` is set, that new layer sublayers ``filepath`` and
    receives every opinion. The source file and every weaker layer stay byte
    for byte unchanged. When ``output_layer`` is omitted, opinions are written
    into the root layer of ``filepath`` itself (still without flattening).

    Each edit targets one absolute prim path and may include ``metadata``,
    ``variant_selections``, ``attributes``, ``relationships``, ``xform``, and
    ``domain`` (applied physics, media, UI, LOD, Hydra, RenderMan, semantics,
    and profile schemas).
    Specs created in a new output layer are ``over`` specs. Variant selections
    switch an existing variant; they do not define variant contents. Attribute
    time samples authored here replace the weaker spline for that attribute
    instead of merging frame by frame. A default authored here is a separate
    field and blocks weaker time samples. Adding a new xform op appends it and
    writes an explicit ``xformOpOrder`` that includes the composed ops.

    Relationship ``mode`` is ``prepend`` (default), ``append``, ``set``, or
    ``remove``. ``prepend`` and ``append`` are list-edits. ``set`` is an
    explicit target list and blocks weaker targets. The new root retains
    authored units, axes, timing, default prim and custom layer data. Multiple-apply API
    schemas need an instance name, for example ``CollectionAPI:set``.
    """
    _require_pxr()
    normalized = _normalize_edits(edits)
    _validate_edit_schema(normalized)
    source = _existing_stage_path(filepath)
    source_hash_before = _file_sha256(source)
    created: str | None = None
    try:
        stage, edit_layer, created = _open_edit_stage(
            source,
            output_layer,
            create_dirs=create_dirs,
            relative_paths=relative_paths,
        )
        _validate_edits_on_stage(stage, normalized)
        before_hashes = _hash_weaker_layers(stage, edit_layer)
        before_snap = _snapshot(edit_layer)
        for edit in normalized:
            _author_edit(stage, edit)
        refresh = {edit["prim_path"] for edit in normalized if edit.get("refresh_shape_extent")}
        if refresh:
            if output_layer is None:
                raise ValueError("Shape extent updates require a new output layer")
            for edit in normalized:
                if edit["prim_path"] in refresh and any(a["name"] == "extent" for a in edit.get("attributes", [])):
                    raise ValueError("Do not supply extent when refreshing shape bounds")
            for path in sorted(refresh):
                _refresh_shape_extent(stage.GetPrimAtPath(path))
        if not edit_layer.Save():
            raise RuntimeError(f"Failed to save USD edit layer {edit_layer.identifier}")
        after_hashes = _hash_weaker_layers(stage, edit_layer)
        if before_hashes != after_hashes:
            changed = sorted(path for path, digest in before_hashes.items() if after_hashes.get(path) != digest)
            raise RuntimeError(f"Sparse override modified weaker layers: {changed}")
        after_snap = _snapshot(edit_layer)
        changed = _diff_snapshots(before_snap, after_snap)
        saved_path = os.path.realpath(edit_layer.realPath or edit_layer.identifier)
        raw = _read_bytes(saved_path)
        report = {
            "filepath": saved_path,
            "source": source,
            "source_unchanged": _file_sha256(source) == source_hash_before,
            "new_layer": output_layer is not None,
            "edit_target": "root",
            "flattened": False,
            "composition_preserved": True,
            "sublayers": [str(path) for path in edit_layer.subLayerPaths],
            "authored_prims": [_canonical_prim(str(edit["prim_path"])) for edit in normalized],
            "changed_prims": [entry["path"] for entry in changed],
            "changed": changed,
            "specifier_counts": _specifier_counts(edit_layer),
            "weaker_layers_unchanged": True,
            "weaker_layers": [{"path": path, "sha256": digest} for path, digest in sorted(after_hashes.items())],
            "bytes": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        }
        created = None
        return report
    finally:
        if created and os.path.isfile(created):
            os.remove(created)


def sample_attributes(
    filepath: str,
    paths: Sequence[str],
    time_codes: Sequence[float],
    max_array_items: int = 8,
) -> dict[str, Any]:
    """Seek composed attribute values at explicit time codes, including value clips.

    Opens the stage and reads only ``paths`` at ``time_codes``. It does not
    traverse prims or call ``GetTimeSamples``. Each sample ``source`` comes from
    ``Usd.Attribute.GetResolveInfo``: ``valueClips``, ``timeSamples``,
    ``default``, ``fallback``, ``none``, or ``spline``.

    ``clip_layers`` lists sorted non-anonymous layer identifiers that
    ``GetUsedLayers(True)`` gained during those seeks. Opening a value clip can
    also open its declaration manifest, so that identifier may be included.

    Return a bounded preview in request order, including repeated times.
    """
    _require_pxr()
    _Gf, _Sdf, Usd, _UsdGeom, _Vt = _pxr()
    for label, values in (("paths", paths), ("time_codes", time_codes)):
        if not isinstance(values, (list, tuple)) or not 1 <= len(values) <= 128:
            raise ValueError(f"{label} must contain 1 to 128 entries")
    if type(max_array_items) is not int or not 0 <= max_array_items <= 256:
        raise ValueError("max_array_items must be an integer from 0 to 256")
    pairs = len(paths) * len(time_codes)
    if pairs > 2048 or pairs * max_array_items > 32768:
        raise ValueError("Split the request: maximum 2048 path/time pairs and 32768 array preview items")
    times = [_finite_number(value, "time_codes") for value in time_codes]

    abs_path = _existing_stage_path(filepath)
    stage = _open_stage(abs_path)
    attributes = [_require_attribute(stage, path) for path in paths]
    before = _used_layer_ids(stage)
    sampled = []
    for path, attr in zip(paths, attributes):
        samples = []
        for time in times:
            code = Usd.TimeCode(time)
            label = attr.GetResolveInfo(code).GetSource().name.removeprefix("ResolveInfoSource")
            samples.append({
                "time": time, "value": _to_jsonable(attr.Get(code), max_items=max_array_items),
                "source": label[:1].lower() + label[1:],
            })
        sampled.append({"path": path, "type": str(attr.GetTypeName()), "samples": samples})
    clip_layers = sorted(_used_layer_ids(stage) - before)
    return {"filepath": abs_path, "attributes": sampled, "clip_layers": clip_layers}


def _used_layer_ids(stage: Any) -> set[str]:
    return {layer.identifier for layer in stage.GetUsedLayers(True) if not layer.anonymous}


def _require_attribute(stage: Any, text: Any) -> Any:
    _Gf, Sdf, _Usd, _UsdGeom, _Vt = _pxr()
    if not isinstance(text, str) or not text.startswith("/"):
        raise ValueError(f"Attribute path must be absolute, got {text!r}")
    path = Sdf.Path(text)
    if path.isEmpty or not path.IsAbsolutePath() or not path.IsPrimPropertyPath():
        raise ValueError(f"Expected an absolute attribute path, got {text!r}")
    attr = stage.GetAttributeAtPath(path)
    if not attr or not attr.IsValid():
        raise ValueError(f"Attribute {text} does not exist on the composed stage")
    return attr


def _pxr() -> tuple[Any, Any, Any, Any, Any]:
    global _PXR, _TYPE_NAMES
    if _PXR is None:
        from pxr import Gf, Sdf, Usd, UsdGeom, Vt  # type: ignore[import-not-found]

        names: dict[str, Any] = {}
        for base in _SCALAR_TYPES:
            sdf_name = base[0].upper() + base[1:]
            scalar = getattr(Sdf.ValueTypeNames, sdf_name, None)
            if scalar is None:
                continue
            names[base] = scalar
            array = getattr(Sdf.ValueTypeNames, sdf_name + "Array", None)
            if array is not None:
                names[base + "[]"] = array
        _PXR = (Gf, Sdf, Usd, UsdGeom, Vt)
        _TYPE_NAMES = names
    return _PXR


def _require_pxr() -> None:
    if not is_usd_python_available():
        raise RuntimeError("Native OpenUSD Python bindings (pxr.Usd) are unavailable in this Blinder build (WITH_USD=OFF)")
    _pxr()


def _open_stage(path: str) -> Any:
    _Gf, _Sdf, Usd, _UsdGeom, _Vt = _pxr()
    load_all = getattr(Usd.Stage, "LoadAll", None)
    stage = Usd.Stage.Open(path) if load_all is None else Usd.Stage.Open(path, load_all)
    if stage is None:
        raise RuntimeError(f"pxr.Usd.Stage.Open failed for {path!r}")
    return stage


def _existing_stage_path(filepath: str) -> str:
    if not isinstance(filepath, str) or not filepath.strip():
        raise ValueError("'filepath' must be a non-empty file path")
    if not filepath.lower().endswith(_LAYER_SUFFIXES + (".usdz",)):
        raise ValueError(f"USD stage must end with .usd, .usda, .usdc, or .usdz, got {filepath!r}")
    abs_path = os.path.abspath(filepath)
    if not os.path.isfile(abs_path):
        raise FileNotFoundError(f"USD file not found: {abs_path}")
    return abs_path


def _prepare_output(output_layer: str, *, create_dirs: bool) -> str:
    if not isinstance(output_layer, str) or not output_layer.strip():
        raise ValueError("'output_layer' must be a non-empty file path")
    if not output_layer.lower().endswith(_LAYER_SUFFIXES):
        raise ValueError(f"'output_layer' must end with .usda, .usdc, or .usd, got {output_layer!r}")
    abs_out = os.path.abspath(output_layer)
    parent = os.path.dirname(abs_out)
    if create_dirs and parent:
        os.makedirs(parent, exist_ok=True)
    return abs_out


def _layer_ref(source: str, out_dir: str, relative_paths: bool) -> str:
    source_abs = os.path.abspath(source)
    if "@" in source_abs or any(ord(ch) < 32 for ch in source_abs):
        raise ValueError(f"USD asset path must not contain '@' or control characters: {source_abs!r}")
    if not relative_paths or not out_dir:
        return source_abs.replace(os.sep, "/")
    rel = os.path.relpath(source_abs, out_dir).replace(os.sep, "/")
    if not rel.startswith((".", "/")):
        rel = "./" + rel
    return rel


def _open_edit_stage(
    source: str,
    output_layer: str | None,
    *,
    create_dirs: bool,
    relative_paths: bool,
) -> tuple[Any, Any, str | None]:
    _Gf, Sdf, _Usd, _UsdGeom, _Vt = _pxr()
    if output_layer is None:
        stage = _open_stage(source)
        stage.SetEditTarget(stage.GetRootLayer())
        return stage, stage.GetRootLayer(), None

    abs_out = _prepare_output(output_layer, create_dirs=create_dirs)
    if os.path.realpath(abs_out) == os.path.realpath(source):
        raise ValueError("output_layer must be a different file from the stage being overridden")
    if os.path.exists(abs_out):
        raise FileExistsError(f"USD output layer already exists: {abs_out}")
    ref = _layer_ref(source, os.path.dirname(abs_out), relative_paths)
    layer = Sdf.Layer.CreateNew(abs_out)
    if layer is None:
        raise RuntimeError(f"Sdf.Layer.CreateNew failed for {abs_out}")
    try:
        # These stage opinions are resolved from the root/session, not from
        # sublayers. Omitting them changes metres to centimetres and drops the
        # playback range even when the prim opinions are untouched.
        source_layer = Sdf.Layer.FindOrOpen(source)
        for key in ("metersPerUnit", "upAxis", "defaultPrim", "timeCodesPerSecond",
                    "framesPerSecond", "startTimeCode", "endTimeCode", "customLayerData",
                    "kilogramsPerUnit", "colorManagementSystem", "colorConfiguration"):
            if source_layer.pseudoRoot.HasInfo(key):
                layer.pseudoRoot.SetInfo(key, source_layer.pseudoRoot.GetInfo(key))
        layer.subLayerPaths.append(ref)
        if not layer.Save():
            raise RuntimeError(f"Failed to save USD sublayer root {abs_out}")
        stage = _open_stage(abs_out)
        stage.SetEditTarget(stage.GetRootLayer())
    except Exception:
        if os.path.isfile(abs_out):
            os.remove(abs_out)
        raise
    return stage, stage.GetRootLayer(), abs_out


def _normalize_edits(edits: Mapping[str, Any] | Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    if isinstance(edits, Mapping):
        items: Sequence[Any] = [edits]
    elif isinstance(edits, Sequence) and not isinstance(edits, (str, bytes)):
        items = edits
    else:
        raise TypeError("'edits' must be a dict or a list of dicts")
    if not items:
        raise ValueError("'edits' must contain at least one prim edit")
    normalized: list[dict[str, Any]] = []
    for index, edit in enumerate(items):
        if not isinstance(edit, Mapping):
            raise TypeError(f"edits[{index}] must be a dict")
        normalized.append(dict(edit))
    return normalized


def _reject_unknown(mapping: Mapping[str, Any], allowed: set[str], label: str) -> None:
    unknown = sorted(set(mapping) - allowed)
    if unknown:
        raise ValueError(f"Unknown {label} fields {unknown}; expected {sorted(allowed)}")


def _validate_edit_schema(edits: Sequence[Mapping[str, Any]]) -> None:
    for index, edit in enumerate(edits):
        label = f"edits[{index}]"
        _reject_unknown(edit, _EDIT_KEYS, label)
        _canonical_prim(edit.get("prim_path"), label=f"{label}.prim_path")
        if not isinstance(edit.get("refresh_shape_extent", False), bool):
            raise ValueError(f"{label}.refresh_shape_extent must be a boolean")
        sections = ("metadata", "variant_selections", "attributes", "relationships", "xform",
                    "refresh_shape_extent", "domain")
        if not any(edit.get(name) for name in sections):
            raise ValueError(
                f"{label} must include metadata, variant_selections, attributes, relationships, xform, or domain"
            )
        if "domain" in edit:
            from .usd_domain_schemas import parse_domain

            parse_domain(edit["domain"])
        if "metadata" in edit:
            _validate_metadata(edit["metadata"], f"{label}.metadata")
        if "variant_selections" in edit:
            _validate_variants(edit["variant_selections"], f"{label}.variant_selections")
        if "attributes" in edit:
            _validate_attributes(edit["attributes"], f"{label}.attributes")
        if "relationships" in edit:
            _validate_relationships(edit["relationships"], f"{label}.relationships")
        if "xform" in edit:
            _validate_xform(edit["xform"], f"{label}.xform")


def _validate_metadata(metadata: Any, label: str) -> None:
    if not isinstance(metadata, Mapping) or not metadata:
        raise ValueError(f"{label} must be a non-empty dict")
    _reject_unknown(metadata, _METADATA_KEYS, label)
    for key in ("active", "hidden", "instanceable"):
        if key in metadata and not isinstance(metadata[key], bool):
            raise ValueError(f"{label}.{key} must be a boolean")
    for key in ("kind", "documentation", "comment"):
        if key in metadata:
            _plain_string(metadata[key], f"{label}.{key}")
    if "kind" in metadata and not _IDENT_RE.match(str(metadata["kind"])):
        raise ValueError(f"{label}.kind must be a USD token")
    if "custom_data" in metadata:
        _validate_custom_tree(metadata["custom_data"], f"{label}.custom_data")
    if "asset_info" in metadata:
        _validate_asset_info(metadata["asset_info"], f"{label}.asset_info")
    if "api_schemas" in metadata:
        schemas = metadata["api_schemas"]
        if not isinstance(schemas, (list, tuple)) or not schemas:
            raise ValueError(f"{label}.api_schemas must be a non-empty list of schema names")
        seen: set[str] = set()
        for name in schemas:
            token = _plain_string(name, f"{label}.api_schemas")
            if not _IDENT_RE.match(token):
                raise ValueError(f"{label}.api_schemas entries must be USD identifiers, got {name!r}")
            if token in seen:
                raise ValueError(f"Duplicate API schema {token!r}")
            seen.add(token)


def _validate_custom_tree(value: Any, label: str) -> None:
    if not isinstance(value, Mapping) or not value:
        raise ValueError(f"{label} must be a non-empty dict")
    for key, item in value.items():
        if not isinstance(key, str) or not key.strip() or any(ord(ch) < 32 for ch in key):
            raise ValueError(f"{label} keys must be non-empty strings, got {key!r}")
        child = f"{label}.{key}"
        if isinstance(item, Mapping):
            _validate_custom_tree(item, child)
        else:
            _custom_scalar(item, child)


def _validate_asset_info(value: Any, label: str) -> None:
    if not isinstance(value, Mapping) or not value:
        raise ValueError(f"{label} must be a non-empty dict")
    for key, item in value.items():
        if not isinstance(key, str) or not _IDENT_RE.match(key):
            raise ValueError(f"{label} keys must be USD identifiers, got {key!r}")
        if isinstance(item, str):
            _plain_string(item, f"{label}.{key}")
        elif isinstance(item, bool) or not isinstance(item, (int, float)):
            raise ValueError(f"{label}.{key} must be a string or finite number")
        else:
            _finite_number(item, f"{label}.{key}")


def _validate_variants(value: Any, label: str) -> None:
    if not isinstance(value, Mapping) or not value:
        raise ValueError(f"{label} must be a non-empty dict of variant set to selection")
    for name, selection in value.items():
        if not isinstance(name, str) or not _IDENT_RE.match(name):
            raise ValueError(f"{label} keys must be USD identifiers, got {name!r}")
        _plain_string(selection, f"{label}.{name}")


def _validate_attributes(value: Any, label: str) -> None:
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError(f"{label} must be a non-empty list")
    seen: set[str] = set()
    for index, attr in enumerate(value):
        item = f"{label}[{index}]"
        if not isinstance(attr, Mapping):
            raise TypeError(f"{item} must be a dict")
        _reject_unknown(attr, _ATTR_KEYS, item)
        name = _property_name(attr.get("name"), f"{item}.name")
        if name in seen:
            raise ValueError(f"Duplicate attribute {name!r} in {label}")
        seen.add(name)
        if "type" in attr:
            _type_name(str(attr["type"]), f"{item}.type")
        elif "value" in attr or "time_samples" in attr:
            pass
        if "custom" in attr and not isinstance(attr["custom"], bool):
            raise ValueError(f"{item}.custom must be a boolean")
        variability = attr.get("variability", "varying")
        if variability not in ("varying", "uniform"):
            raise ValueError(f"{item}.variability must be 'varying' or 'uniform'")
        if "interpolation" in attr and attr["interpolation"] not in ("linear", "held"):
            raise ValueError(f"{item}.interpolation must be 'linear' or 'held'")
        if variability == "uniform" and attr.get("time_samples"):
            raise ValueError(f"{item} is uniform and cannot author time samples")
        if variability == "uniform" and attr.get("interpolation"):
            raise ValueError(f"{item} is uniform and cannot set interpolation")
        if "value" not in attr and "time_samples" not in attr:
            raise ValueError(f"{item} must include 'value' and/or 'time_samples'")
        if "type" not in attr and ("value" in attr or "time_samples" in attr):
            # Type can come from an existing attribute. Shape checks wait for the stage.
            pass
        if "type" in attr and "value" in attr:
            _coerce(str(attr["type"]), attr["value"], f"{item}.value")
        if "time_samples" in attr:
            _validate_samples(attr["time_samples"], f"{item}.time_samples")
            if "type" in attr:
                for sample_index, sample in enumerate(attr["time_samples"]):
                    _coerce(str(attr["type"]), sample["value"], f"{item}.time_samples[{sample_index}].value")


def _validate_relationships(value: Any, label: str) -> None:
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError(f"{label} must be a non-empty list")
    seen: set[str] = set()
    for index, rel in enumerate(value):
        item = f"{label}[{index}]"
        if not isinstance(rel, Mapping):
            raise TypeError(f"{item} must be a dict")
        _reject_unknown(rel, _REL_KEYS, item)
        name = _property_name(rel.get("name"), f"{item}.name")
        if name in seen:
            raise ValueError(f"Duplicate relationship {name!r} in {label}")
        seen.add(name)
        mode = rel.get("mode", "prepend")
        if mode not in _REL_MODES:
            raise ValueError(f"{item}.mode must be one of {sorted(_REL_MODES)}")
        targets = rel.get("targets")
        if not isinstance(targets, (list, tuple)) or not targets:
            raise ValueError(f"{item}.targets must be a non-empty list of absolute prim paths")
        for target in targets:
            _canonical_prim(target, label=f"{item}.targets")
        if "custom" in rel and not isinstance(rel["custom"], bool):
            raise ValueError(f"{item}.custom must be a boolean")


def _validate_xform(value: Any, label: str) -> None:
    if not isinstance(value, Mapping) or not value:
        raise ValueError(f"{label} must be a non-empty dict")
    _reject_unknown(value, _XFORM_KEYS, label)
    if "precision" in value and value["precision"] not in ("double", "float", "half"):
        raise ValueError(f"{label}.precision must be 'double', 'float', or 'half'")
    has_channel = any(key in value for key in _XFORM_CHANNELS)
    has_ops = "ops" in value
    if has_channel and has_ops:
        raise ValueError(f"{label} must use either channel fields or 'ops', not both")
    if "time_samples" in value and has_ops:
        raise ValueError(f"{label}.time_samples belongs on each explicit op when 'ops' is set")
    if not has_channel and not has_ops:
        raise ValueError(f"{label} must name an xform channel or 'ops'")
    for channel, (_op, width) in _XFORM_CHANNELS.items():
        if channel in value:
            _expect_width(value[channel], width, f"{label}.{channel}")
    if "time_samples" in value:
        samples = value["time_samples"]
        if not isinstance(samples, Mapping) or not samples:
            raise ValueError(f"{label}.time_samples must be a non-empty dict of channel to samples")
        for channel, series in samples.items():
            if channel not in _XFORM_CHANNELS:
                raise ValueError(f"{label}.time_samples channel {channel!r} is not supported")
            _validate_samples(series, f"{label}.time_samples.{channel}")
            width = _XFORM_CHANNELS[channel][1]
            for index, sample in enumerate(series):
                _expect_width(sample["value"], width, f"{label}.time_samples.{channel}[{index}].value")
    if has_ops:
        ops = value["ops"]
        if not isinstance(ops, (list, tuple)) or not ops:
            raise ValueError(f"{label}.ops must be a non-empty list")
        for index, op in enumerate(ops):
            _validate_op(op, f"{label}.ops[{index}]")


def _validate_op(op: Any, label: str) -> None:
    if not isinstance(op, Mapping):
        raise TypeError(f"{label} must be a dict")
    _reject_unknown(op, _OP_KEYS, label)
    if "name" in op:
        _parse_op_name(str(op["name"]), label)
    elif "op" in op:
        if op["op"] not in _ADDER:
            raise ValueError(f"{label}.op must name a UsdGeom xform op, got {op['op']!r}")
        if "suffix" in op and op["suffix"] is not None and not _IDENT_RE.match(str(op["suffix"])):
            raise ValueError(f"{label}.suffix must be a USD identifier")
    else:
        raise ValueError(f"{label} requires 'name' or 'op'")
    if "inverse" in op and not isinstance(op["inverse"], bool):
        raise ValueError(f"{label}.inverse must be a boolean")
    if "precision" in op and op["precision"] not in ("double", "float", "half"):
        raise ValueError(f"{label}.precision must be 'double', 'float', or 'half'")
    if "value" not in op and "time_samples" not in op:
        raise ValueError(f"{label} must include 'value' and/or 'time_samples'")
    if "time_samples" in op:
        _validate_samples(op["time_samples"], f"{label}.time_samples")


def _validate_samples(value: Any, label: str) -> None:
    if not isinstance(value, (list, tuple)) or not value:
        raise ValueError(f"{label} must be a non-empty list of {{time, value}}")
    seen: set[float] = set()
    for index, sample in enumerate(value):
        item = f"{label}[{index}]"
        if not isinstance(sample, Mapping):
            raise TypeError(f"{item} must be a dict")
        _reject_unknown(sample, {"time", "value"}, item)
        if "time" not in sample or "value" not in sample:
            raise ValueError(f"{item} requires 'time' and 'value'")
        time = _finite_number(sample["time"], f"{item}.time")
        if time in seen:
            raise ValueError(f"Duplicate time sample {time} in {label}")
        seen.add(time)


def _validate_edits_on_stage(stage: Any, edits: Sequence[Mapping[str, Any]]) -> None:
    for index, edit in enumerate(edits):
        path = _canonical_prim(edit["prim_path"])
        prim = stage.GetPrimAtPath(path)
        if not prim or not prim.IsValid():
            raise ValueError(f"Prim {path} does not exist on the composed stage")
        if edit.get("variant_selections"):
            names = set(prim.GetVariantSets().GetNames())
            for set_name, selection in edit["variant_selections"].items():
                if set_name not in names:
                    raise ValueError(f"{path} has no variant set {set_name!r}")
                choices = list(prim.GetVariantSet(set_name).GetVariantNames())
                if selection not in choices:
                    raise ValueError(f"Variant {set_name}={selection!r} is not on {path}; choices are {choices}")
        for attr_index, attr in enumerate(edit.get("attributes") or []):
            _validate_existing_attr(prim, attr, f"edits[{index}].attributes[{attr_index}]")
        for rel_index, rel in enumerate(edit.get("relationships") or []):
            existing = prim.GetRelationship(str(rel["name"]))
            if rel.get("mode", "prepend") == "remove" and (not existing or not existing.IsValid()):
                raise ValueError(f"Relationship {rel['name']!r} does not exist on {path}")
            if existing and existing.IsValid() and "custom" in rel and bool(existing.IsCustom()) != bool(rel["custom"]):
                raise ValueError(f"Relationship {rel['name']!r} custom flag does not match the composed attribute")


def _validate_existing_attr(prim: Any, attr: Mapping[str, Any], label: str) -> None:
    _Gf, Sdf, _Usd, _UsdGeom, _Vt = _pxr()
    existing = prim.GetAttribute(str(attr["name"]))
    if not existing or not existing.IsValid():
        if "type" not in attr:
            raise ValueError(f"{label} requires 'type' because {attr['name']!r} is not on the composed prim")
        return
    actual = str(existing.GetTypeName())
    if "type" in attr and str(attr["type"]) != actual:
        raise ValueError(f"{label} type {attr['type']!r} does not match composed type {actual!r}")
    if "variability" in attr:
        current = "uniform" if existing.GetVariability() == Sdf.VariabilityUniform else "varying"
        if attr["variability"] != current:
            raise ValueError(f"{label}.variability is {attr['variability']!r} but the composed attribute is {current}")
    if "custom" in attr and bool(existing.IsCustom()) != bool(attr["custom"]):
        raise ValueError(f"{label}.custom does not match the composed attribute")
    if existing.GetVariability() == Sdf.VariabilityUniform and attr.get("time_samples"):
        raise ValueError(f"{label} is uniform and cannot author time samples")
    if "value" in attr:
        _coerce(actual, attr["value"], f"{label}.value")
    if attr.get("time_samples"):
        for index, sample in enumerate(attr["time_samples"]):
            _coerce(actual, sample["value"], f"{label}.time_samples[{index}].value")


def _refresh_shape_extent(prim):
    """Resolve the final dimensions after *all* edits, including weaker animation."""
    from pxr import Usd
    from . import usd_author
    from .worker import check_request_timeout

    if not prim or prim.GetTypeName() not in usd_author._SHAPES:
        raise ValueError("Expected a supported analytic USD shape to refresh extent")
    axis = prim.GetAttribute("axis")
    if axis and (axis.GetNumTimeSamples() or axis.Get() not in ("X", "Y", "Z")):
        raise ValueError(f"Expected a uniform shape axis at {prim.GetPath()}")
    dimensions = [prim.GetAttribute(name) for name in usd_author._SHAPES[prim.GetTypeName()]]
    times = set()
    for attr in dimensions:
        if attr.HasSpline() or attr.GetNumTimeSamples() > 65536:
            raise ValueError(f"Expected at most 65536 linear shape keys: {attr.GetPath()}")
        times.update(attr.GetTimeSamples())
    if len(times) > 65536:
        raise ValueError("Too many distinct times for shape extent")
    for time in [Usd.TimeCode.Default(), *map(Usd.TimeCode, sorted(times))]:
        check_request_timeout()
        for attr in dimensions:
            value = attr.Get(time)
            if value is None or not math.isfinite(value) or value <= 0:
                raise ValueError(f"Expected a positive shape dimension at {attr.GetPath()}, time {time}")
        usd_author._shape_extent(prim, time)


def _author_edit(stage: Any, edit: Mapping[str, Any]) -> None:
    path = _canonical_prim(edit["prim_path"])
    prim = stage.GetPrimAtPath(path)
    edit_layer = stage.GetEditTarget().GetLayer()
    if edit_layer.GetPrimAtPath(path) is None:
        prim = stage.OverridePrim(path)
    if edit.get("metadata"):
        _author_metadata(prim, edit["metadata"])
    if edit.get("variant_selections"):
        for name, selection in edit["variant_selections"].items():
            prim.GetVariantSet(str(name)).SetVariantSelection(str(selection))
    for attr in edit.get("attributes") or []:
        _author_attribute(prim, attr)
    for rel in edit.get("relationships") or []:
        _author_relationship(prim, rel)
    if edit.get("xform"):
        _author_xform(prim, edit["xform"])
    if edit.get("domain"):
        from .usd_domain_schemas import apply_domain, parse_domain

        apply_domain(prim, parse_domain(edit["domain"]))


def _author_metadata(prim: Any, metadata: Mapping[str, Any]) -> None:
    _Gf, _Sdf, Usd, _UsdGeom, _Vt = _pxr()
    if "active" in metadata:
        prim.SetActive(bool(metadata["active"]))
    if "hidden" in metadata:
        prim.SetMetadata("hidden", bool(metadata["hidden"]))
    if "instanceable" in metadata:
        prim.SetInstanceable(bool(metadata["instanceable"]))
    if "kind" in metadata:
        Usd.ModelAPI(prim).SetKind(str(metadata["kind"]))
    if "documentation" in metadata:
        prim.SetMetadata("documentation", str(metadata["documentation"]))
    if "comment" in metadata:
        prim.SetMetadata("comment", str(metadata["comment"]))
    if "custom_data" in metadata:
        for key, value in _iter_custom_items(metadata["custom_data"]):
            prim.SetCustomDataByKey(key, value)
    if "asset_info" in metadata:
        for key, value in metadata["asset_info"].items():
            prim.SetAssetInfoByKey(str(key), value)
    for schema in metadata.get("api_schemas") or []:
        prim.AddAppliedSchema(str(schema))


def _iter_custom_items(value: Mapping[str, Any], prefix: str = "") -> list[tuple[str, Any]]:
    items: list[tuple[str, Any]] = []
    for key, item in value.items():
        path = f"{prefix}:{key}" if prefix else str(key)
        if isinstance(item, Mapping):
            items.extend(_iter_custom_items(item, path))
        else:
            items.append((path, _custom_scalar(item, path)))
    return items


def _author_attribute(prim: Any, spec: Mapping[str, Any]) -> None:
    _Gf, Sdf, _Usd, _UsdGeom, _Vt = _pxr()
    name = str(spec["name"])
    attr = prim.GetAttribute(name)
    if not attr or not attr.IsValid():
        type_name = str(spec["type"])
        custom = bool(spec["custom"]) if "custom" in spec else True
        variability = Sdf.VariabilityUniform if spec.get("variability", "varying") == "uniform" else Sdf.VariabilityVarying
        attr = prim.CreateAttribute(name, _type_token(type_name), custom, variability)
        if not attr or not attr.IsValid():
            raise RuntimeError(f"Failed to create attribute {name!r} on {prim.GetPath()}")
    type_name = str(attr.GetTypeName())
    if "value" in spec:
        attr.Set(_coerce(type_name, spec["value"], name))
    if spec.get("time_samples"):
        if attr.GetVariability() == Sdf.VariabilityUniform:
            raise ValueError(f"Attribute {name!r} is uniform and cannot author time samples")
        for sample in sorted(spec["time_samples"], key=lambda item: float(item["time"])):
            attr.Set(_coerce(type_name, sample["value"], name), _time_code(sample["time"]))
    if spec.get("interpolation"):
        attr.SetMetadata("interpolation", str(spec["interpolation"]))


def _author_relationship(prim: Any, spec: Mapping[str, Any]) -> None:
    _Gf, Sdf, Usd, _UsdGeom, _Vt = _pxr()
    name = str(spec["name"])
    mode = str(spec.get("mode", "prepend"))
    targets = [Sdf.Path(_canonical_prim(target)) for target in spec["targets"]]
    rel = prim.GetRelationship(name)
    if not rel or not rel.IsValid():
        if mode == "remove":
            raise ValueError(f"Relationship {name!r} does not exist on {prim.GetPath()}")
        custom = bool(spec["custom"]) if "custom" in spec else True
        rel = prim.CreateRelationship(name, custom)
    if mode == "set":
        rel.SetTargets(targets)
        return
    if mode == "remove":
        for target in targets:
            rel.RemoveTarget(target)
        return
    position = Usd.ListPositionBackOfPrependList if mode == "prepend" else Usd.ListPositionBackOfAppendList
    for target in targets:
        rel.AddTarget(target, position)


def _author_xform(prim: Any, spec: Mapping[str, Any]) -> None:
    if spec.get("ops"):
        for op in spec["ops"]:
            _author_one_op(prim, _op_request_from_explicit(op, spec), op.get("value"), op.get("time_samples"))
        return
    planned: dict[str, dict[str, Any]] = {}
    for channel in _XFORM_CHANNELS:
        if channel in spec:
            planned.setdefault(_channel_op_name(channel), {})["value"] = spec[channel]
    for channel, series in (spec.get("time_samples") or {}).items():
        planned.setdefault(_channel_op_name(str(channel)), {})["time_samples"] = series
    precision = str(spec.get("precision", "double"))
    for op_name, payload in planned.items():
        request = {
            "name": op_name,
            "precision": precision,
            "inverse": False,
            "suffix": "",
            "op": _parse_op_name(op_name, op_name)[0],
        }
        _author_one_op(prim, request, payload.get("value"), payload.get("time_samples"))


def _op_request_from_explicit(op: Mapping[str, Any], parent: Mapping[str, Any]) -> dict[str, Any]:
    if "name" in op:
        op_type, suffix, inverse, canonical = _parse_op_name(str(op["name"]), "xform.ops.name")
        return {
            "name": canonical,
            "op": op_type,
            "suffix": suffix,
            "inverse": inverse,
            "precision": str(op.get("precision", parent.get("precision", "double"))),
        }
    suffix = "" if op.get("suffix") in (None, "") else str(op["suffix"])
    inverse = bool(op.get("inverse", False))
    op_type = str(op["op"])
    return {
        "name": _compose_op_name(op_type, suffix, inverse),
        "op": op_type,
        "suffix": suffix,
        "inverse": inverse,
        "precision": str(op.get("precision", parent.get("precision", "double"))),
    }


def _author_one_op(prim: Any, request: Mapping[str, Any], value: Any, samples: Any) -> None:
    _Gf, _Sdf, Usd, UsdGeom, _Vt = _pxr()
    op_name = str(request["name"])
    existing = _ordered_op_names(prim)
    attr = prim.GetAttribute(op_name)
    if op_name not in existing or not attr or not attr.IsValid():
        xf = UsdGeom.Xformable(prim)
        adder = getattr(xf, _ADDER[str(request["op"])])
        precision = _precision(str(request["precision"]))
        created = adder(precision, str(request.get("suffix") or ""), bool(request.get("inverse", False)))
        if not created:
            raise RuntimeError(f"Failed to add {op_name} on {prim.GetPath()}")
        attr = created.GetAttr()
    type_name = str(attr.GetTypeName())
    if value is not None:
        attr.Set(_coerce(type_name, value, op_name))
    if samples:
        for sample in sorted(samples, key=lambda item: float(item["time"])):
            attr.Set(_coerce(type_name, sample["value"], op_name), _time_code(sample["time"]))
    del Usd


def _ordered_op_names(prim: Any) -> list[str]:
    _Gf, _Sdf, _Usd, UsdGeom, _Vt = _pxr()
    order_attr = UsdGeom.Xformable(prim).GetXformOpOrderAttr()
    if not order_attr or not order_attr.IsValid():
        return []
    value = order_attr.Get()
    if not value:
        return []
    return [str(token) for token in value]


def _channel_op_name(channel: str) -> str:
    op_type = _XFORM_CHANNELS[channel][0]
    return _compose_op_name(op_type, "", False)


def _compose_op_name(op_type: str, suffix: str, inverse: bool) -> str:
    name = "xformOp:" + op_type
    if suffix:
        name = name + ":" + suffix
    if inverse:
        name = "!invert!" + name
    return name


def _parse_op_name(name: str, label: str) -> tuple[str, str, bool, str]:
    if not isinstance(name, str) or not name:
        raise ValueError(f"{label} must be an xform op name")
    inverse = name.startswith("!invert!")
    body = name[len("!invert!") :] if inverse else name
    if not body.startswith("xformOp:"):
        raise ValueError(f"{label} must look like 'xformOp:translate', got {name!r}")
    rest = body[len("xformOp:") :]
    for candidate in _OP_TYPES_BY_LENGTH:
        if rest == candidate:
            return candidate, "", inverse, _compose_op_name(candidate, "", inverse)
        prefix = candidate + ":"
        if rest.startswith(prefix):
            suffix = rest[len(prefix) :]
            if not suffix or not _IDENT_RE.match(suffix):
                break
            return candidate, suffix, inverse, _compose_op_name(candidate, suffix, inverse)
    raise ValueError(f"{label} is not a supported xform op, got {name!r}")


def _precision(name: str) -> Any:
    _Gf, _Sdf, _Usd, UsdGeom, _Vt = _pxr()
    table = {
        "double": UsdGeom.XformOp.PrecisionDouble,
        "float": UsdGeom.XformOp.PrecisionFloat,
        "half": UsdGeom.XformOp.PrecisionHalf,
    }
    if name not in table:
        raise ValueError(f"precision must be 'double', 'float', or 'half', got {name!r}")
    return table[name]


def _time_code(value: Any) -> Any:
    _Gf, _Sdf, Usd, _UsdGeom, _Vt = _pxr()
    return Usd.TimeCode(_finite_number(value, "time"))


def _inspect_prim(
    prim: Any,
    *,
    UsdGeom: Any,
    include_composition: bool,
    include_attributes: bool,
    include_relationships: bool,
    include_variants: bool,
    include_xform: bool,
    include_metadata: bool,
    max_samples: int,
    max_array_items: int,
    sample_at: float | None,
) -> dict[str, Any]:
    stack = list(prim.GetPrimStack())
    record: dict[str, Any] = {
        "path": str(prim.GetPath()),
        "name": prim.GetName(),
        "type": str(prim.GetTypeName()),
        "specifier": _specifier_name(stack[0].specifier) if stack else None,
        "specifier_layer": stack[0].layer.identifier if stack else None,
        "active": bool(prim.IsActive()),
        "defined": bool(prim.IsDefined()),
        "instanceable": bool(prim.IsInstanceable()),
        "instance_proxy": bool(prim.IsInstanceProxy()) if hasattr(prim, "IsInstanceProxy") else False,
    }
    if include_metadata:
        record["metadata"] = _prim_metadata(prim)
    if include_variants:
        record["variant_sets"] = _variant_sets(prim)
    if include_composition:
        record["composition"] = _composition(prim)
    if include_attributes:
        record["attributes"] = [
            _attribute_record(attr, max_samples=max_samples, max_array_items=max_array_items, sample_at=sample_at)
            for attr in prim.GetAttributes()
        ]
    if include_relationships:
        record["relationships"] = [_relationship_record(rel) for rel in prim.GetRelationships()]
    if include_xform and prim.IsA(UsdGeom.Xformable):
        record["xform"] = _xform_record(prim, UsdGeom, max_samples=max_samples, max_array_items=max_array_items)
    else:
        record["xform"] = None
    from . import usd_geom_lux_shade
    from .usd_domain_schemas import summarize_prim

    schemas = usd_geom_lux_shade.inspect_prim(prim)
    if schemas:
        record["schemas"] = schemas
    summary = summarize_prim(prim)
    if summary:
        record["domain"] = summary
    return record


def _prim_metadata(prim: Any) -> dict[str, Any]:
    _Gf, _Sdf, Usd, _UsdGeom, _Vt = _pxr()
    metadata: dict[str, Any] = {}
    for key in ("documentation", "comment", "hidden", "kind"):
        if prim.HasMetadata(key):
            metadata[key] = _to_jsonable(prim.GetMetadata(key))
    if prim.HasAuthoredMetadata("active"):
        metadata["active"] = bool(prim.IsActive())
    custom = prim.GetCustomData()
    if custom:
        metadata["custom_data"] = _to_jsonable(custom)
    asset = prim.GetAssetInfo()
    if asset:
        metadata["asset_info"] = _to_jsonable(asset)
    schemas = list(prim.GetAppliedSchemas())
    if schemas:
        metadata["api_schemas"] = [str(name) for name in schemas]
    kind = Usd.ModelAPI(prim).GetKind()
    if kind and "kind" not in metadata:
        metadata["kind"] = str(kind)
    return metadata


def _variant_sets(prim: Any) -> list[dict[str, Any]]:
    sets = []
    variant_sets = prim.GetVariantSets()
    for name in variant_sets.GetNames():
        variant_set = prim.GetVariantSet(name)
        sets.append(
            {
                "name": str(name),
                "selection": str(variant_set.GetVariantSelection() or ""),
                "variants": [str(item) for item in variant_set.GetVariantNames()],
            }
        )
    return sets


def _composition(prim: Any) -> dict[str, Any]:
    _Gf, _Sdf, Usd, _UsdGeom, _Vt = _pxr()
    arcs = []
    query = Usd.PrimCompositionQuery(prim)
    for arc in query.GetCompositionArcs():
        arc_type = str(arc.GetArcType())
        if "ArcType" in arc_type:
            arc_type = arc_type.split("ArcType", 1)[1].lower()
        if arc_type == "root":
            continue
        intro = arc.GetIntroducingLayer()
        target = arc.GetTargetLayer()
        entry = {
            "type": arc_type,
            "introducing_layer": None if intro is None else intro.identifier,
            "introducing_prim": str(arc.GetIntroducingPrimPath()),
            "target_layer": None if target is None else target.identifier,
            "target_prim": str(arc.GetTargetPrimPath()),
        }
        if arc_type in {"reference", "payload"}:
            # The map includes time-code rate conversion and all ancestor
            # arcs. An authored scale alone cannot predict a stage seek.
            timing = arc.GetTargetNode().mapToRoot.timeOffset
            entry["time_to_stage"] = {"offset": timing.offset, "scale": timing.scale}
            _, item = arc.GetIntroducingListEditor()
            if item is not None:
                entry["asset_path"] = item.assetPath
                entry["layer_offset"] = {"offset": item.layerOffset.offset, "scale": item.layerOffset.scale}
        arcs.append(entry)
        if len(arcs) >= 32:
            break
    return {
        "arcs": arcs,
        "has_authored_references": bool(prim.HasAuthoredReferences()),
        "has_authored_payloads": bool(prim.HasAuthoredPayloads()),
        "has_authored_inherits": bool(prim.HasAuthoredInherits()),
        "has_authored_specializes": bool(prim.HasAuthoredSpecializes()),
        "has_variant_sets": bool(prim.GetVariantSets().GetNames()),
    }


def _attribute_record(attr: Any, *, max_samples: int, max_array_items: int, sample_at: float | None) -> dict[str, Any]:
    _Gf, Sdf, Usd, _UsdGeom, _Vt = _pxr()
    times = [float(item) for item in attr.GetTimeSamples()]
    shown = times[:max_samples]
    record: dict[str, Any] = {
        "name": attr.GetName(),
        "type": str(attr.GetTypeName()),
        "custom": bool(attr.IsCustom()),
        "variability": "uniform" if attr.GetVariability() == Sdf.VariabilityUniform else "varying",
        "default": _to_jsonable(attr.Get(), max_items=max_array_items),
        "time_sample_count": len(times),
        "time_samples_truncated": len(times) > max_samples,
        "time_samples": [
            {"time": time, "value": _to_jsonable(attr.Get(time), max_items=max_array_items)} for time in shown
        ],
        "strongest_layer": _strongest_property_layer(attr),
    }
    if attr.HasMetadata("interpolation"):
        record["interpolation"] = str(attr.GetMetadata("interpolation"))
    if sample_at is not None:
        record["sampled_value"] = _to_jsonable(attr.Get(Usd.TimeCode(sample_at)), max_items=max_array_items)
    return record


def _relationship_record(rel: Any) -> dict[str, Any]:
    targets = [str(target) for target in rel.GetTargets()]
    return {
        "name": rel.GetName(),
        "custom": bool(rel.IsCustom()),
        "targets": targets,
        "strongest_layer": _strongest_property_layer(rel),
    }


def _xform_record(prim: Any, UsdGeom: Any, *, max_samples: int, max_array_items: int) -> dict[str, Any]:
    xf = UsdGeom.Xformable(prim)
    ops = []
    for op in xf.GetOrderedXformOps():
        times = [float(item) for item in op.GetTimeSamples()]
        shown = times[:max_samples]
        ops.append(
            {
                "name": str(op.GetOpName()),
                "op_type": _op_type_name(op.GetOpType()),
                "precision": _precision_name(op.GetPrecision()),
                "inverse": bool(op.IsInverseOp()) if hasattr(op, "IsInverseOp") else False,
                "value": _to_jsonable(op.Get(), max_items=max_array_items),
                "time_sample_count": len(times),
                "time_samples": [
                    {"time": time, "value": _to_jsonable(op.Get(time), max_items=max_array_items)} for time in shown
                ],
            }
        )
    order = _ordered_op_names(prim)
    return {"order": order, "reset_stack": bool(xf.GetResetXformStack()), "ops": ops}


def _strongest_property_layer(prop: Any) -> str | None:
    _Gf, _Sdf, Usd, _UsdGeom, _Vt = _pxr()
    getter = getattr(prop, "GetPropertyStack", None)
    if getter is None:
        return None
    try:
        stack = list(getter(Usd.TimeCode.Default()))
    except Exception:
        return None
    if not stack:
        return None
    layer = stack[0].layer
    return None if layer is None else layer.identifier


def _layer_stack(stage: Any) -> list[dict[str, Any]]:
    records = []
    for layer in stage.GetLayerStack():
        records.append(
            {
                "identifier": layer.identifier,
                "real_path": layer.realPath or None,
                "anonymous": bool(layer.anonymous),
            }
        )
    return records


def _snapshot(layer: Any) -> dict[str, dict[str, Any]]:
    records: dict[str, dict[str, Any]] = {}

    def walk(spec: Any) -> None:
        path = str(spec.path)
        if path != "/":
            metadata: dict[str, Any] = {}
            for key in spec.ListInfoKeys():
                if key in ("specifier", "nameChildren", "properties", "typeName"):
                    continue
                metadata[str(key)] = _serialize_info(spec.GetInfo(key))
            properties: dict[str, Any] = {}
            for prop in spec.properties:
                fields = {str(key): _serialize_info(prop.GetInfo(key)) for key in prop.ListInfoKeys()}
                properties[str(prop.name)] = fields
            records[path] = {
                "specifier": _specifier_name(spec.specifier),
                "type_name": str(spec.typeName) if spec.typeName else "",
                "metadata": metadata,
                "properties": properties,
            }
        for child in spec.nameChildren:
            walk(child)

    walk(layer.pseudoRoot)
    return records


def _diff_snapshots(before: Mapping[str, Mapping[str, Any]], after: Mapping[str, Mapping[str, Any]]) -> list[dict[str, Any]]:
    changed: list[dict[str, Any]] = []
    for path in sorted(set(before) | set(after)):
        previous = before.get(path)
        current = after.get(path)
        if previous == current:
            continue
        if current is None:
            changed.append({"path": path, "removed": True, "specifier": None, "type_name": "", "structural_only": False, "metadata": {}, "properties": []})
            continue
        previous_meta = {} if previous is None else previous["metadata"]
        previous_props = {} if previous is None else previous["properties"]
        metadata = {
            key: current["metadata"].get(key)
            for key in sorted(set(previous_meta) | set(current["metadata"]))
            if previous_meta.get(key) != current["metadata"].get(key)
        }
        properties = sorted(
            name
            for name in set(previous_props) | set(current["properties"])
            if previous_props.get(name) != current["properties"].get(name)
        )
        changed.append(
            {
                "path": path,
                "removed": False,
                "specifier": current["specifier"],
                "type_name": current["type_name"],
                "structural_only": not current["metadata"] and not current["properties"],
                "metadata": metadata,
                "properties": properties,
            }
        )
    return changed


def _specifier_counts(layer: Any) -> dict[str, int]:
    counts = {"over": 0, "def": 0, "class": 0}
    snap = _snapshot(layer)
    for record in snap.values():
        name = str(record["specifier"])
        if name in counts:
            counts[name] += 1
    return counts


def _specifier_name(specifier: Any) -> str:
    _Gf, Sdf, _Usd, _UsdGeom, _Vt = _pxr()
    if specifier == Sdf.SpecifierOver:
        return "over"
    if specifier == Sdf.SpecifierDef:
        return "def"
    if specifier == Sdf.SpecifierClass:
        return "class"
    return str(specifier)


def _hash_weaker_layers(stage: Any, edit_layer: Any) -> dict[str, str]:
    edit_path = os.path.realpath(edit_layer.realPath or edit_layer.identifier)
    hashes: dict[str, str] = {}
    for layer in stage.GetUsedLayers():
        if layer.anonymous:
            continue
        raw_path = layer.realPath or layer.identifier
        if not raw_path or not os.path.isfile(raw_path):
            continue
        path = os.path.realpath(raw_path)
        if path == edit_path:
            continue
        hashes[path] = _file_sha256(path)
    return hashes


def _file_sha256(path: str) -> str:
    return hashlib.sha256(_read_bytes(path)).hexdigest()


def _read_bytes(path: str) -> bytes:
    digest_file = open(path, "rb")
    try:
        return digest_file.read()
    finally:
        digest_file.close()


def _type_name(name: str, label: str) -> str:
    _require_pxr()
    assert _TYPE_NAMES is not None
    if name not in _TYPE_NAMES:
        raise ValueError(f"{label} must be a supported USD type, got {name!r}")
    return name


def _type_token(name: str) -> Any:
    assert _TYPE_NAMES is not None
    if name not in _TYPE_NAMES:
        raise ValueError(f"Unsupported USD type {name!r}")
    return _TYPE_NAMES[name]


def _coerce(type_name: str, value: Any, label: str) -> Any:
    Gf, Sdf, _Usd, _UsdGeom, Vt = _pxr()
    _type_name(type_name, label)
    array = type_name.endswith("[]")
    base = type_name[:-2] if array else type_name
    if array:
        if not isinstance(value, (list, tuple)):
            raise ValueError(f"{label} must be a list of {base} values")
        items = [_coerce(base, item, f"{label}[]") for item in value]
        vt_name = _VT_ARRAY.get(base)
        array_type = getattr(Vt, vt_name, None) if vt_name else None
        if array_type is not None:
            return array_type(items)
        return items
    if base == "bool":
        if not isinstance(value, bool):
            raise ValueError(f"{label} must be a boolean")
        return value
    if base in _INTS:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ValueError(f"{label} must be an integer")
        bounds = _INTS[base]
        if bounds is not None:
            low, high = bounds
            if low is not None and value < low:
                raise ValueError(f"{label} must be >= {low}")
            if high is not None and value > high:
                raise ValueError(f"{label} must be <= {high}")
        return int(value)
    if base in _FLOATS:
        return _finite_number(value, label)
    if base in ("string", "token"):
        return _plain_string(value, label)
    if base == "asset":
        text = _plain_string(value, label)
        if "@" in text:
            raise ValueError(f"{label} asset path must not contain '@'")
        return Sdf.AssetPath(text)
    if base in _VECS:
        vec_name, dim = _VECS[base]
        vec_type = getattr(Gf, vec_name, None)
        if vec_type is None:
            raise ValueError(f"USD build has no Gf.{vec_name} for {base}")
        numbers = _number_list(value, dim, label)
        return vec_type(*numbers)
    if base in _QUATS:
        quat_type = getattr(Gf, _QUATS[base])
        real, i_comp, j_comp, k_comp = _number_list(value, 4, label)
        return quat_type(real, i_comp, j_comp, k_comp)
    if base == "matrix4d":
        return _matrix4(value, label)
    raise ValueError(f"Unsupported USD type {type_name!r}")


def _matrix4(value: Any, label: str) -> Any:
    Gf, _Sdf, _Usd, _UsdGeom, _Vt = _pxr()
    if isinstance(value, (list, tuple)) and len(value) == 4 and all(isinstance(row, (list, tuple)) and len(row) == 4 for row in value):
        flat = [item for row in value for item in row]
    else:
        flat = list(value) if isinstance(value, (list, tuple)) else None
    if flat is None or len(flat) != 16:
        raise ValueError(f"{label} must be 16 numbers or a 4x4 matrix")
    numbers = [_finite_number(item, label) for item in flat]
    return Gf.Matrix4d(*numbers)


def _number_list(value: Any, width: int, label: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != width:
        raise ValueError(f"{label} must be {width} numbers, got {value!r}")
    return [_finite_number(item, label) for item in value]


def _expect_width(value: Any, width: int, label: str) -> None:
    if width == 16 and isinstance(value, (list, tuple)) and len(value) == 4 and all(
        isinstance(row, (list, tuple)) and len(row) == 4 for row in value
    ):
        for row in value:
            for item in row:
                _finite_number(item, label)
        return
    if width == 1:
        _finite_number(value, label)
        return
    _number_list(value, width, label)


def _custom_scalar(value: Any, label: str) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        return _plain_string(value, label)
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        return _finite_number(value, label)
    if isinstance(value, (list, tuple)):
        return [_custom_scalar(item, label) for item in value]
    raise ValueError(f"{label} must be a string, number, boolean, list, or dict")


def _plain_string(value: Any, label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{label} must be a string")
    if any(ord(ch) < 32 and ch not in "\n\r\t" for ch in value):
        raise ValueError(f"{label} contains unsupported control characters")
    return value


def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be a finite number")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be a finite number")
    return number


def _property_name(value: Any, label: str) -> str:
    if not isinstance(value, str) or not _PROP_RE.match(value):
        raise ValueError(f"{label} must be a USD property name, got {value!r}")
    return value


def _canonical_prim(value: Any, label: str = "prim_path") -> str:
    if not isinstance(value, str) or not value.startswith("/") or "{" in value or "}" in value:
        raise ValueError(f"{label} must be an absolute prim path without variant selections, got {value!r}")
    parts = [part for part in value.split("/") if part]
    if not parts or value != "/" + "/".join(parts):
        raise ValueError(f"Invalid prim path: {value!r}")
    for part in parts:
        if not _IDENT_RE.match(part):
            raise ValueError(f"Prim name {part!r} in {value!r} must be a USD identifier")
    return "/" + "/".join(parts)


def _split_prim_path(prim_path: str) -> list[str]:
    return [part for part in _canonical_prim(prim_path).split("/") if part]


def _serialize_info(value: Any) -> Any:
    try:
        return _to_jsonable(value, max_items=64)
    except Exception:
        return repr(value)


def _to_jsonable(value: Any, *, max_items: int = 8) -> Any:
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, int) and not isinstance(value, bool):
        return int(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return float(value)
    name = type(value).__name__
    if name == "Half":
        return float(value)
    if "ListOp" in name:
        listed = {}
        for key in ("prependedItems", "appendedItems", "deletedItems", "explicitItems", "addedItems", "orderedItems"):
            items = getattr(value, key, None)
            if items:
                listed[key] = [str(item) for item in items]
        return listed
    mapped = _mapping_items(value)
    if mapped is not None:
        return {str(key): _to_jsonable(item, max_items=max_items) for key, item in sorted(mapped, key=lambda pair: str(pair[0]))}
    if isinstance(value, (list, tuple)) or name.endswith("Array"):
        # Vt arrays can hold millions of vertices. Never box the tail into Python.
        size = len(value)
        converted = [_to_jsonable(value[i], max_items=max_items) for i in range(min(size, max_items))]
        if size > max_items:
            return {"length": size, "truncated": True, "items": converted}
        return converted
    if name.startswith("Vec"):
        return [float(value[index]) for index in range(len(value))]
    if name.startswith("Quat"):
        imaginary = value.GetImaginary()
        return [float(value.GetReal()), float(imaginary[0]), float(imaginary[1]), float(imaginary[2])]
    if name.startswith("Matrix"):
        width = len(value)
        return [float(value[row][col]) for row in range(width) for col in range(width)]
    if name == "AssetPath" or name.endswith("AssetPath"):
        return str(getattr(value, "path", value))
    if name == "Token":
        return str(value)
    return str(value)


def _mapping_items(value: Any) -> list[tuple[Any, Any]] | None:
    if isinstance(value, dict):
        return list(value.items())
    name = type(value).__name__
    if any(token in name for token in ("Dictionary", "Map")) and hasattr(value, "items"):
        return list(value.items())
    return None


def _op_type_name(op_type: Any) -> str:
    text = str(op_type)
    if "Type" in text:
        text = text.split("Type")[-1]
    return text[:1].lower() + text[1:] if text else text


def _precision_name(precision: Any) -> str:
    text = str(precision)
    if "Precision" in text:
        text = text.split("Precision")[-1]
    return text.lower()


__all__ = [
    "apply_sparse_overrides",
    "inspect_stage",
    "is_usd_python_available",
    "sample_attributes",
    "supported_value_types",
]
