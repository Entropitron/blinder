# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``blinder_uv_pipeline``: seams, unwrap, texel density, and packing.

This is a declarative pipeline over the existing ``blinder_uv`` actions. It
does not add a solver. Charts come from ``uv_smart_project``, ``uv_unwrap``,
``uv_cube_project``, ``uv_cylinder_project``, or ``uv_sphere_project``.
Cube projection can write the same UV segment on a shared edge, so the box
path then shifts each face and leaves one island per face for the packer.
``uv_average_islands_scale`` is the uniform scale mode. ``uv_set_texel_density``
is the texel-density mode, including a per-face weight: a region is the faces
whose every corner weight is at least 0.5, passed as ``face_indices``.
``uv_pack_islands`` packs. ``uv_seams_from_islands`` writes the island
boundaries onto mesh seams. ``uv_minimize_stretch`` runs only when unwrap
method is ``minimum_stretch`` and ``iterations`` is set.

The active UV map is left named as it was. A mesh with no UV map gets
``UVMap``. Passing ``layer`` selects or creates that map and does not rename
any existing map. USD ``st`` export follows the active map, which stays
``UVMap`` unless the caller names another layer.

Stretch, overlap, and texel density are read back through ``uv_islands`` and
``uv_quality``. Texel density is ``texture_size * sqrt(uv_area / world_area)``.
Stretch is each face's ``uv_area / world_area`` divided by the median face.
Coverage is the sum of UV polygon areas (the chart area). ``uv_quality`` also
supplies its raster coverage, overlap area, and stretch summary.

``uv_set_texel_density`` scales a whole face set by one factor. It cannot put
two densities on one face. A region that covers no face completely is reported
in ``limits`` and is not given its own scaler. Packing uses one scale for
every island, so a per-face factor survives packing.
"""

from __future__ import annotations

import math

import numpy as np

DESCRIPTION = (
    "Declarative UV pipeline over the existing blinder_uv actions. "
    "No second UV solver. "
    "seams.strategy auto or angle calls uv_smart_project (angle_deg default 66). "
    "projection kind box, cylinder, or sphere calls uv_cube_project, uv_cylinder_project, or uv_sphere_project. "
    "Box then shifts each face so a shared edge that landed on the same UV segment is its own island. "
    "planar has no blinder_uv action and returns INVALID_PARAM. "
    "from_edges marks those edge indices as seams, from_parts marks the boundary of regions, then uv_unwrap. "
    "curvature has no seam operator and uses uv_smart_project; the result says so. "
    "unwrap.method angle_based, conformal, or minimum_stretch is passed to uv_unwrap. "
    "iterations calls uv_minimize_stretch after a minimum_stretch unwrap. "
    "uv_unwrap does not take fill_holes, so that key is reported and not applied. "
    "scale.mode uniform calls uv_average_islands_scale. "
    "texel_density and relative call uv_set_texel_density. "
    "weights are {region, factor}: faces whose every corner weight is >= 0.5 are scaled to factor times the target. "
    "A region that covers no complete face is reported in limits and is not scaled on its own. "
    "The action cannot weight part of one face. "
    "pack calls uv_pack_islands. margin_px (default 4) plus padding_px is divided by the texture resolution and passed as the margin fraction. "
    "That fraction is Blender's SCALED margin, not an ADD pixel gutter. "
    "rotate defaults to false. 90 enables rotation; the packer is not locked to 90 degree steps. "
    "to_bounds defaults to true (scale islands into the unit square). "
    "shape method is not an argument of uv_pack_islands. "
    "pack.tiles is a tile count or {udim: [1001, ...]} and packs islands across those UDIM tiles. "
    "Omitted tiles keep the single-tile unit-square pack. "
    "mirror_overlap is not an existing action and returns INVALID_PARAM. "
    "After packing, uv_seams_from_islands marks island boundaries. "
    "If the packed mean texel density is below the target, the result warns TEXEL_DENSITY_UNREACHABLE and reports the shortfall. "
    "Verification uses uv_quality and uv_islands: stretch, overlap, coverage, and texel density (mean, p5, p95, cv). "
    "layer defaults to the active UV map and does not rename it. A mesh with no UV map gets UVMap. "
    "Naming layer selects or creates that map and leaves every existing name unchanged. "
    "Presets box, cylinder, sphere, angle, and unwrap only choose those actions. An explicit seams object overrides the preset. "
    "Default strategy is auto (smart project) when preset and seams are omitted. "
    "dry_run runs the pipeline and restores UV layers, coordinates, and seams. committed is false. "
    "Errors are {ok: false, error: {code, message, path, details}}."
)

_TOP_KEYS = (
    "object",
    "preset",
    "seams",
    "unwrap",
    "scale",
    "pack",
    "layer",
    "verify",
    "dry_run",
    "request_id",
)
_PRESETS = ("box", "angle", "cylinder", "sphere", "unwrap")
_SEAM_KEYS = (
    "strategy",
    "angle_deg",
    "edges",
    "parts",
    "seam_hidden_bias",
    "projection",
    "keep_existing",
)
_STRATEGIES = ("auto", "from_edges", "from_parts", "angle", "curvature", "projection", "unwrap")
_PROJECTION_KEYS = ("kind", "axis", "region")
_PROJECTION_KINDS = ("box", "cylinder", "sphere")
_UNWRAP_KEYS = ("method", "fill_holes", "iterations")
_UNWRAP_METHODS = {
    "angle_based": "ANGLE_BASED",
    "conformal": "CONFORMAL",
    "minimum_stretch": "MINIMUM_STRETCH",
}
_SCALE_KEYS = ("mode", "texel_per_m", "resolution", "weights", "match_to")
_SCALE_MODES = ("texel_density", "uniform", "relative")
_WEIGHT_KEYS = ("region", "factor")
_PACK_KEYS = (
    "margin_px",
    "padding_px",
    "rotate",
    "method",
    "tiles",
    "mirror_overlap",
    "to_bounds",
)
_PACK_METHODS = ("shape_aware", "bounding_box")
_VERIFY_KEYS = ("max_stretch", "min_coverage", "max_density_variation", "renders")
_RESERVED_LAYER_NAMES = {
    "position",
    "material_index",
    "velocity",
    "crease_vert",
    "custom_normal",
    "sharp_face",
    "sharp_edge",
}
_CORNER_INSIDE = 0.5
_OUTSIDE_EPS = 1e-4
# uv_islands treats UV edges within 1e-5 as one island. Pack and smart project
# need a wider gap or a flush shared edge welds two cube faces.
_PACK_WELD_GAP = 2.0e-4
_DEFAULT_TEXEL_PER_M = 512.0
_DEFAULT_RESOLUTION = 1024.0
_SHORTFALL_FRACTION = 0.01


class UVPipeError(Exception):
    def __init__(self, code: str, message: str, path: str, details: dict | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path
        self.details = details or {}

    def as_dict(self, request_id=None) -> dict:
        return {
            "ok": False,
            "request_id": request_id,
            "committed": False,
            "error": {
                "code": self.code,
                "message": self.message,
                "path": self.path,
                "details": self.details,
            },
        }


def _fail(code: str, message: str, path: str, details: dict | None = None) -> None:
    raise UVPipeError(code, message, path, details)


def _keys(value, path: str, allowed: tuple[str, ...]) -> dict:
    if not isinstance(value, dict):
        _fail("INVALID_PARAM", f"{path} must be an object.", path, {"valid_keys": list(allowed)})
    unknown = sorted(set(value) - set(allowed))
    if unknown:
        _fail(
            "INVALID_PARAM",
            f"Unknown key {unknown[0]!r}. Valid keys: {list(allowed)}.",
            f"{path}.{unknown[0]}",
            {"valid_keys": list(allowed), "unknown": unknown},
        )
    return value


def _bool(value, path: str) -> bool:
    if not isinstance(value, bool):
        _fail("INVALID_PARAM", f"{path} must be a boolean.", path, {})
    return value


def _number(value, path: str, *, low: float | None = None, high: float | None = None, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        _fail("INVALID_PARAM", f"{path} must be a finite number.", path, {})
    number = float(value)
    if positive and number <= 0.0:
        _fail("INVALID_PARAM", f"{path} must be > 0.", path, {})
    if low is not None and number < low:
        _fail("INVALID_PARAM", f"{path} must be >= {low}.", path, {})
    if high is not None and number > high:
        _fail("INVALID_PARAM", f"{path} must be <= {high}.", path, {})
    return number


def _string(value, path: str) -> str:
    if not isinstance(value, str) or not value.strip():
        _fail("INVALID_PARAM", f"{path} must be a non-empty string.", path, {})
    return value


def _lookup(name: str):
    import blinder

    if not isinstance(name, str) or not name.strip():
        _fail("INVALID_PARAM", "object must be a non-empty string.", "object", {})
    obj = blinder.data.objects.get(name)
    if obj is None:
        _fail("OBJECT_NOT_FOUND", f"No object named {name!r}.", "object", {})
    if obj.type != "MESH" or not isinstance(obj.data, blinder.types.Mesh):
        _fail("NOT_A_MESH", f"Object {name!r} is {obj.type}, not a mesh.", "object", {"type": str(obj.type)})
    if len(obj.data.polygons) < 1:
        _fail("INVALID_PARAM", f"Object {name!r} has no faces to unwrap.", "object", {})
    return obj


def _valid_layer_name(name: str) -> bool:
    if not isinstance(name, str) or not name.strip() or "\0" in name or len(name.encode()) > 63:
        return False
    if name.startswith((".", "skel:", "blinder_group_")):
        return False
    return name not in _RESERVED_LAYER_NAMES


def _layer_names(mesh) -> list[str]:
    return [uv.name for uv in mesh.uv_layers]


def _capture(mesh) -> dict:
    layers = []
    active = mesh.uv_layers.active.name if mesh.uv_layers.active else None
    count = len(mesh.loops)
    for uv in mesh.uv_layers:
        arr = np.empty(count * 2, dtype=np.float32)
        uv.data.foreach_get("uv", arr)
        layers.append({
            "name": uv.name,
            "active": uv.name == active,
            "render": bool(uv.active_render),
            "uv": arr.copy(),
        })
    seams = [bool(edge.use_seam) for edge in mesh.edges]
    return {"layers": layers, "seams": seams, "names": [item["name"] for item in layers]}


def _restore(mesh, snap: dict) -> None:
    wanted = [item["name"] for item in snap["layers"]]
    for uv in list(mesh.uv_layers):
        if uv.name not in wanted:
            mesh.uv_layers.remove(uv)
    for item in snap["layers"]:
        uv = mesh.uv_layers.get(item["name"])
        if uv is None:
            uv = mesh.uv_layers.new(name=item["name"])
        uv.data.foreach_set("uv", np.ascontiguousarray(item["uv"], dtype=np.float32))
    for item in snap["layers"]:
        uv = mesh.uv_layers[item["name"]]
        if item["active"]:
            mesh.uv_layers.active = uv
        uv.active_render = bool(item["render"])
    for edge, flag in zip(mesh.edges, snap["seams"]):
        edge.use_seam = bool(flag)
    mesh.update()


def _call(action: str, fn):
    try:
        return fn()
    except UVPipeError:
        raise
    except (RuntimeError, ValueError, TypeError, KeyError) as exc:
        _fail("UV_UNWRAP_FAILED", f"{action} failed: {exc}", action, {"action": action})


def _preset_seams(preset: str) -> dict:
    if preset == "box":
        return {"strategy": "projection", "projection": [{"kind": "box"}]}
    if preset == "cylinder":
        return {"strategy": "projection", "projection": [{"kind": "cylinder"}]}
    if preset == "sphere":
        return {"strategy": "projection", "projection": [{"kind": "sphere"}]}
    if preset == "unwrap":
        return {"strategy": "unwrap"}
    return {"strategy": "angle", "angle_deg": 66.0}


def _parse_seams(seams, limits: list) -> dict:
    if seams is None:
        return {"strategy": "auto", "angle_deg": 66.0, "keep_existing": False}
    block = _keys(seams, "seams", _SEAM_KEYS)
    strategy = block.get("strategy", "auto")
    if strategy not in _STRATEGIES:
        _fail(
            "INVALID_PARAM",
            f"Unknown seams.strategy {strategy!r}. Valid values: {list(_STRATEGIES)}.",
            "seams.strategy",
            {"valid": list(_STRATEGIES)},
        )
    angle = 66.0
    if "angle_deg" in block:
        angle = _number(block["angle_deg"], "seams.angle_deg", low=0.0, high=180.0)
    keep = False
    if "keep_existing" in block:
        keep = _bool(block["keep_existing"], "seams.keep_existing")
    if "seam_hidden_bias" in block:
        bias = _number(block["seam_hidden_bias"], "seams.seam_hidden_bias", low=0.0, high=1.0)
        if bias != 0.0:
            limits.append({
                "code": "SEAM_BIAS_IGNORED",
                "message": (
                    "seam_hidden_bias has no blinder_uv action. "
                    "Seams come from smart project, projection, edge indices, or part boundaries."
                ),
                "path": "seams.seam_hidden_bias",
            })
    edges = None
    if "edges" in block:
        edges = _index_list(block["edges"], "seams.edges")
    parts = None
    if "parts" in block:
        parts = block["parts"]
        if not isinstance(parts, list) or not parts:
            _fail("INVALID_PARAM", "seams.parts must be a non-empty list of regions.", "seams.parts", {})
    projections = None
    if "projection" in block:
        projections = _parse_projections(block["projection"], limits)
    if strategy == "from_edges" and not edges:
        _fail("INVALID_PARAM", "seams.strategy from_edges requires edges.", "seams.edges", {})
    if strategy == "from_parts" and not parts:
        _fail("INVALID_PARAM", "seams.strategy from_parts requires parts.", "seams.parts", {})
    if strategy == "projection" and not projections:
        projections = [{"kind": "box", "axis": None, "region": None}]
    if strategy == "curvature":
        limits.append({
            "code": "CURVATURE_USES_SMART_PROJECT",
            "message": (
                "blinder_uv has no curvature seam operator. "
                "strategy curvature calls uv_smart_project with angle_deg."
            ),
            "path": "seams.strategy",
        })
    return {
        "strategy": strategy,
        "angle_deg": angle,
        "keep_existing": keep,
        "edges": edges,
        "parts": parts,
        "projections": projections,
    }


def _index_list(values, path: str) -> list[int]:
    if isinstance(values, (str, bytes)) or not isinstance(values, list) or not values:
        _fail("INVALID_PARAM", f"{path} must be a non-empty list of indices.", path, {})
    out = []
    for index, item in enumerate(values):
        if isinstance(item, bool) or not isinstance(item, int) or item < 0:
            _fail("INVALID_PARAM", f"{path}[{index}] must be an integer >= 0.", f"{path}[{index}]", {})
        out.append(int(item))
    return out


def _parse_projections(value, limits: list) -> list[dict]:
    if not isinstance(value, list) or not value:
        _fail("INVALID_PARAM", "seams.projection must be a non-empty list.", "seams.projection", {})
    parsed = []
    for index, item in enumerate(value):
        path = f"seams.projection[{index}]"
        block = _keys(item, path, _PROJECTION_KEYS)
        if "kind" not in block:
            _fail("INVALID_PARAM", f"{path} requires kind.", f"{path}.kind", {"valid": list(_PROJECTION_KINDS)})
        kind = block["kind"]
        if kind == "planar":
            _fail(
                "INVALID_PARAM",
                "projection kind 'planar' has no blinder_uv action. Valid kinds: box, cylinder, sphere.",
                f"{path}.kind",
                {"valid": list(_PROJECTION_KINDS)},
            )
        if kind not in _PROJECTION_KINDS:
            _fail(
                "INVALID_PARAM",
                f"Unknown projection kind {kind!r}. Valid kinds: {list(_PROJECTION_KINDS)}.",
                f"{path}.kind",
                {"valid": list(_PROJECTION_KINDS)},
            )
        if "axis" in block:
            _vec3(block["axis"], f"{path}.axis")
            limits.append({
                "code": "PROJECTION_AXIS_IGNORED",
                "message": (
                    "uv_cube_project, uv_cylinder_project, and uv_sphere_project take no axis. "
                    "The axis was not applied."
                ),
                "path": f"{path}.axis",
            })
        if "region" in block:
            if not isinstance(block["region"], dict):
                _fail("INVALID_PARAM", f"{path}.region must be an object.", f"{path}.region", {})
            limits.append({
                "code": "PROJECTION_REGION_IGNORED",
                "message": (
                    "The project actions unwrap the whole mesh. "
                    "A projection region was not applied."
                ),
                "path": f"{path}.region",
            })
        parsed.append({"kind": kind})
    if len(parsed) > 1:
        limits.append({
            "code": "MULTIPLE_PROJECTIONS_IGNORED",
            "message": (
                "blinder_uv project actions are whole-mesh and run once. "
                f"Only the first projection ({parsed[0]['kind']}) was applied."
            ),
            "path": "seams.projection",
        })
    return parsed


def _vec3(value, path: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        _fail("INVALID_PARAM", f"{path} must be [x, y, z].", path, {})
    return [_number(item, f"{path}[{index}]") for index, item in enumerate(value)]


def _parse_unwrap(unwrap, limits: list) -> dict | None:
    if unwrap is None:
        return None
    block = _keys(unwrap, "unwrap", _UNWRAP_KEYS)
    method = block.get("method", "angle_based")
    if method not in _UNWRAP_METHODS:
        _fail(
            "INVALID_PARAM",
            f"Unknown unwrap.method {method!r}. Valid values: {list(_UNWRAP_METHODS)}.",
            "unwrap.method",
            {"valid": list(_UNWRAP_METHODS)},
        )
    iterations = None
    if "iterations" in block:
        iterations = block["iterations"]
        if isinstance(iterations, bool) or not isinstance(iterations, int) or iterations < 1:
            _fail("INVALID_PARAM", "unwrap.iterations must be an integer >= 1.", "unwrap.iterations", {})
        if method != "minimum_stretch":
            _fail(
                "INVALID_PARAM",
                "unwrap.iterations is passed to uv_minimize_stretch and requires method minimum_stretch.",
                "unwrap.iterations",
                {},
            )
    if "fill_holes" in block:
        _bool(block["fill_holes"], "unwrap.fill_holes")
        limits.append({
            "code": "FILL_HOLES_IGNORED",
            "message": "uv_unwrap does not take fill_holes. The operator default was used.",
            "path": "unwrap.fill_holes",
        })
    return {"method": method, "operator": _UNWRAP_METHODS[method], "iterations": iterations}


def _parse_scale(scale) -> dict:
    if scale is None:
        return {
            "mode": "texel_density",
            "texel_per_m": _DEFAULT_TEXEL_PER_M,
            "resolution": _DEFAULT_RESOLUTION,
            "weights": [],
            "match_to": None,
        }
    block = _keys(scale, "scale", _SCALE_KEYS)
    mode = block.get("mode", "texel_density")
    if mode not in _SCALE_MODES:
        _fail(
            "INVALID_PARAM",
            f"Unknown scale.mode {mode!r}. Valid values: {list(_SCALE_MODES)}.",
            "scale.mode",
            {"valid": list(_SCALE_MODES)},
        )
    texel = None
    if "texel_per_m" in block:
        texel = _number(block["texel_per_m"], "scale.texel_per_m", positive=True)
    resolution = _DEFAULT_RESOLUTION
    resolution_note = None
    if "resolution" in block:
        resolution, resolution_note = _parse_resolution(block["resolution"])
    match_to = None
    if "match_to" in block:
        match_to = _string(block["match_to"], "scale.match_to")
        if texel is not None:
            _fail(
                "INVALID_PARAM",
                "Pass scale.texel_per_m or scale.match_to, not both.",
                "scale.match_to",
                {},
            )
    weights = []
    if "weights" in block:
        weights = _parse_weights(block["weights"])
    if mode == "relative" and not weights:
        _fail("INVALID_PARAM", "scale.mode relative requires weights.", "scale.weights", {})
    if mode == "texel_density" and texel is None and match_to is None:
        texel = _DEFAULT_TEXEL_PER_M
    if mode == "uniform" and (texel is not None or match_to is not None or weights):
        _fail(
            "INVALID_PARAM",
            "scale.mode uniform calls uv_average_islands_scale and does not take texel_per_m, match_to, or weights.",
            "scale.mode",
            {},
        )
    return {
        "mode": mode,
        "texel_per_m": texel,
        "resolution": resolution,
        "resolution_note": resolution_note,
        "weights": weights,
        "match_to": match_to,
    }


def _parse_resolution(value) -> tuple[float, str | None]:
    if isinstance(value, bool):
        _fail("INVALID_PARAM", "scale.resolution must be a number or [width, height].", "scale.resolution", {})
    if isinstance(value, (int, float)):
        return _number(value, "scale.resolution", positive=True), None
    if isinstance(value, (list, tuple)) and len(value) == 2:
        width = _number(value[0], "scale.resolution[0]", positive=True)
        height = _number(value[1], "scale.resolution[1]", positive=True)
        note = None
        if width != height:
            note = (
                "uv_set_texel_density takes one texture_size. "
                "A non-square resolution uses the shorter side."
            )
        return min(width, height), note
    _fail("INVALID_PARAM", "scale.resolution must be a number or [width, height].", "scale.resolution", {})


def _parse_weights(value) -> list[dict]:
    if not isinstance(value, list) or not value:
        _fail("INVALID_PARAM", "scale.weights must be a non-empty list.", "scale.weights", {})
    parsed = []
    for index, item in enumerate(value):
        path = f"scale.weights[{index}]"
        block = _keys(item, path, _WEIGHT_KEYS)
        if "region" not in block or "factor" not in block:
            _fail("INVALID_PARAM", f"{path} requires region and factor.", path, {})
        if not isinstance(block["region"], dict):
            _fail("INVALID_PARAM", f"{path}.region must be an object.", f"{path}.region", {})
        factor = _number(block["factor"], f"{path}.factor", positive=True)
        parsed.append({"region": block["region"], "factor": factor})
    return parsed


def _parse_pack(pack, limits: list) -> dict:
    if pack is None:
        pack = {}
    block = _keys(pack, "pack", _PACK_KEYS)
    margin_px = 4.0
    if "margin_px" in block:
        margin_px = _number(block["margin_px"], "pack.margin_px", low=0.0)
    padding_px = 0.0
    if "padding_px" in block:
        padding_px = _number(block["padding_px"], "pack.padding_px", low=0.0)
    rotate = False
    if "rotate" in block:
        raw = block["rotate"]
        if raw == 90:
            rotate = True
            limits.append({
                "code": "ROTATE_NOT_LOCKED",
                "message": (
                    "uv_pack_islands rotate is a boolean. "
                    "90 enables rotation. The packer is not locked to 90 degree steps."
                ),
                "path": "pack.rotate",
            })
        else:
            rotate = _bool(raw, "pack.rotate")
    if "method" in block:
        method = block["method"]
        if method not in _PACK_METHODS:
            _fail(
                "INVALID_PARAM",
                f"Unknown pack.method {method!r}. Valid values: {list(_PACK_METHODS)}.",
                "pack.method",
                {"valid": list(_PACK_METHODS)},
            )
        limits.append({
            "code": "PACK_METHOD_IGNORED",
            "message": (
                "uv_pack_islands has no shape-method argument. "
                "The operator default packer was used."
            ),
            "path": "pack.method",
        })
    tiles = None
    if "tiles" in block:
        tiles = _parse_tiles(block["tiles"])
    if "mirror_overlap" in block:
        mirror = _bool(block["mirror_overlap"], "pack.mirror_overlap")
        if mirror:
            _fail(
                "INVALID_PARAM",
                "pack.mirror_overlap has no blinder_uv action and is not this unit.",
                "pack.mirror_overlap",
                {},
            )
    to_bounds = True
    if "to_bounds" in block:
        to_bounds = _bool(block["to_bounds"], "pack.to_bounds")
    return {
        "margin_px": margin_px,
        "padding_px": padding_px,
        "rotate": rotate,
        "to_bounds": to_bounds,
        "tiles": tiles,
    }


def _udim_origin(tile: int) -> tuple[int, int]:
    offset = int(tile) - 1001
    return offset % 10, offset // 10


def _udim_axis_tile(value: float) -> int:
    """Tile index for one UV axis. The closed far edge (1, 2, ...) stays on that tile."""
    nearest = round(float(value))
    snapped = float(value)
    if nearest >= 1 and abs(float(value) - nearest) <= _OUTSIDE_EPS:
        snapped = nearest - _OUTSIDE_EPS
    return int(math.floor(snapped))


def _parse_tiles(value) -> list[int]:
    """``pack.tiles`` is a count or ``{udim: [1001, ...]}``."""
    if isinstance(value, bool):
        _fail("INVALID_PARAM", "pack.tiles must be a tile count or {udim: [...]}.", "pack.tiles", {})
    if isinstance(value, int):
        if value < 1 or value > 100:
            _fail("INVALID_PARAM", "pack.tiles count must be from 1 to 100.", "pack.tiles", {})
        return [1001 + (index % 10) + 10 * (index // 10) for index in range(int(value))]
    if isinstance(value, dict):
        unknown = sorted(set(value) - {"udim"})
        if unknown:
            _fail(
                "INVALID_PARAM",
                f"Unknown key {unknown[0]!r}. Valid keys: ['udim'].",
                f"pack.tiles.{unknown[0]}",
                {"valid_keys": ["udim"]},
            )
        raw = value.get("udim")
        if isinstance(raw, (str, bytes)) or not isinstance(raw, list) or not raw:
            _fail("INVALID_PARAM", "pack.tiles.udim must be a non-empty list of UDIM numbers.", "pack.tiles.udim", {})
        tiles = []
        seen = set()
        for index, item in enumerate(raw):
            if isinstance(item, bool) or not isinstance(item, int) or item < 1001 or item > 1100:
                _fail(
                    "INVALID_PARAM",
                    f"pack.tiles.udim[{index}] must be an integer from 1001 to 1100.",
                    f"pack.tiles.udim[{index}]",
                    {},
                )
            if item in seen:
                continue
            seen.add(item)
            tiles.append(int(item))
        return tiles
    _fail("INVALID_PARAM", "pack.tiles must be a tile count or {udim: [...]}.", "pack.tiles", {})


def _parse_verify(verify) -> dict | None:
    if verify is None:
        return None
    block = _keys(verify, "verify", _VERIFY_KEYS)
    if "renders" in block:
        renders = block["renders"]
        if renders:
            _fail(
                "INVALID_PARAM",
                "verify.renders is not this unit. The pipeline reports numbers and does not render.",
                "verify.renders",
                {},
            )
    parsed = {}
    if "max_stretch" in block:
        parsed["max_stretch"] = _number(block["max_stretch"], "verify.max_stretch", positive=True)
    if "min_coverage" in block:
        parsed["min_coverage"] = _number(block["min_coverage"], "verify.min_coverage", low=0.0, high=1.0)
    if "max_density_variation" in block:
        parsed["max_density_variation"] = _number(
            block["max_density_variation"], "verify.max_density_variation", low=0.0
        )
    return parsed


def _clear_seams(mesh) -> None:
    for edge in mesh.edges:
        edge.use_seam = False


def _mark_edge_indices(mesh, indices: list[int]) -> None:
    count = len(mesh.edges)
    for index in indices:
        if index >= count:
            _fail(
                "INVALID_PARAM",
                f"seams.edges entry {index} is outside 0..{count - 1}.",
                "seams.edges",
                {"edges": count},
            )
        mesh.edges[index].use_seam = True
    mesh.update()


def _region_vertex_weights(obj, region, path: str) -> np.ndarray:
    from ..sculpt.mesh import from_object
    from ..sculpt.regions import InputError, evaluate

    arrays = from_object(obj)
    try:
        weights = evaluate(region, arrays, obj, float(arrays.diagonal_m), path)
    except InputError as exc:
        _fail(exc.code, exc.message, exc.path, exc.details)
    return np.clip(np.asarray(weights, dtype=np.float64), 0.0, 1.0)


def _faces_by_weight(mesh, weights: np.ndarray) -> tuple[list[int], list[int]]:
    """Faces with every corner inside, and faces only partly inside."""
    inside: list[int] = []
    partial: list[int] = []
    for poly in mesh.polygons:
        corner = [float(weights[int(index)]) for index in poly.vertices]
        if min(corner) >= _CORNER_INSIDE:
            inside.append(int(poly.index))
        elif max(corner) >= _CORNER_INSIDE:
            partial.append(int(poly.index))
    return inside, partial


def _mark_part_seams(obj, parts: list) -> None:
    import bmesh

    mesh = obj.data
    weights = np.zeros(len(mesh.vertices), dtype=np.float64)
    for index, region in enumerate(parts):
        if not isinstance(region, dict):
            _fail("INVALID_PARAM", "seams.parts entries must be region objects.", f"seams.parts[{index}]", {})
        part = _region_vertex_weights(obj, region, f"seams.parts[{index}]")
        weights = np.maximum(weights, part)
    inside, _partial = _faces_by_weight(mesh, weights)
    if not inside:
        _fail(
            "INVALID_PARAM",
            "seams.parts covers no face whose every corner is inside the region.",
            "seams.parts",
            {},
        )
    inside_set = set(inside)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        bm.edges.ensure_lookup_table()
        for edge in bm.edges:
            linked = [int(face.index) for face in edge.link_faces]
            owned = [index for index in linked if index in inside_set]
            if owned and len(owned) != len(linked):
                edge.seam = True
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def _split_cube_faces(obj) -> None:
    """One island per face after ``uv_cube_project``.

    The operator copies vertex positions into loop UVs. On a cube, a shared
    edge can receive the same UV segment from both faces, and ``uv_islands``
    then welds those faces. An integer shift can land another shared edge on
    the same segment again. Each face is moved onto its own row, with a gap
    wider than that face, so no shared edge can meet. Pack places them.
    """
    import bmesh

    mesh = obj.data
    if not mesh.uv_layers:
        return
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        layer = bm.loops.layers.uv.active
        if layer is None:
            return
        bm.faces.ensure_lookup_table()
        charts = []
        widest = 1.0
        for face in bm.faces:
            loops = list(face.loops)
            coords = [(float(loop[layer].uv.x), float(loop[layer].uv.y)) for loop in loops]
            min_u = min(u for u, _v in coords)
            min_v = min(v for _u, v in coords)
            width = max(u for u, _v in coords) - min_u
            widest = max(widest, width)
            charts.append((loops, coords, min_u, min_v))
        gap = widest + 1.0
        for index, (loops, coords, min_u, min_v) in enumerate(charts):
            base = float(index) * gap
            for loop, (u, v) in zip(loops, coords):
                loop[layer].uv = (base + (u - min_u), v - min_v)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def _chart(obj, seams: dict, unwrap: dict | None, layer_arg, actions: list, limits: list) -> None:
    from .. import api as blinder_api

    strategy = seams["strategy"]
    needs_unwrap = strategy in ("from_edges", "from_parts", "unwrap") or unwrap is not None
    if strategy in ("auto", "angle", "curvature"):
        _call(
            "smart_project",
            lambda: blinder_api.uv_smart_project(
                obj,
                angle_limit_deg=float(seams["angle_deg"]),
                island_margin=_PACK_WELD_GAP,
                scale_to_bounds=False,
                uv_layer=layer_arg,
                adaptive_margin=False,
            ),
        )
        actions.append("smart_project")
    elif strategy == "projection":
        kind = seams["projections"][0]["kind"]
        if kind == "box":
            _call("cube_project", lambda: blinder_api.uv_cube_project(obj, uv_layer=layer_arg))
            actions.append("cube_project")
            if unwrap is None:
                _split_cube_faces(obj)
        elif kind == "cylinder":
            _call("cylinder_project", lambda: blinder_api.uv_cylinder_project(obj, uv_layer=layer_arg))
            actions.append("cylinder_project")
        else:
            _call("sphere_project", lambda: blinder_api.uv_sphere_project(obj, uv_layer=layer_arg))
            actions.append("sphere_project")
    elif strategy == "from_edges":
        if not seams["keep_existing"]:
            _clear_seams(obj.data)
        _mark_edge_indices(obj.data, seams["edges"])
        actions.append("mark_seams")
    elif strategy == "from_parts":
        if not seams["keep_existing"]:
            _clear_seams(obj.data)
        _mark_part_seams(obj, seams["parts"])
        actions.append("mark_seams")
    if needs_unwrap:
        method = "ANGLE_BASED"
        iterations = None
        if unwrap is not None:
            method = unwrap["operator"]
            iterations = unwrap["iterations"]
        _call(
            "unwrap",
            lambda: blinder_api.uv_unwrap(obj, method=method, margin=0.0, uv_layer=layer_arg),
        )
        actions.append("unwrap")
        if iterations is not None:
            _call(
                "minimize_stretch",
                lambda: blinder_api.uv_minimize_stretch(obj, iterations=int(iterations), uv_layer=layer_arg),
            )
            actions.append("minimize_stretch")
    if limits is not None and strategy == "projection" and unwrap is not None:
        limits.append({
            "code": "UNWRAP_AFTER_PROJECTION",
            "message": "unwrap ran after the projection, so the project UVs were replaced.",
            "path": "unwrap",
        })


def _target_density(obj, scale: dict, layer_arg) -> float | None:
    if scale["mode"] == "uniform":
        return None
    if scale["match_to"] is not None:
        return _median_density(scale["match_to"], scale["resolution"], None)
    if scale["mode"] == "relative" and scale["texel_per_m"] is None:
        return _median_density(obj.name, scale["resolution"], layer_arg)
    return float(scale["texel_per_m"])


def _median_density(name: str, texture_size: float, layer_arg) -> float:
    import bmesh

    from ..uv_islands import uv_quality

    other = _lookup(name)
    mesh = other.data
    if layer_arg is not None:
        if layer_arg not in mesh.uv_layers:
            _fail(
                "INVALID_PARAM",
                f"Object {name!r} has no UV map {layer_arg!r} to match.",
                "scale.match_to",
                {"layers": _layer_names(mesh)},
            )
        mesh.uv_layers.active = mesh.uv_layers[layer_arg]
    if not mesh.uv_layers:
        _fail("INVALID_PARAM", f"Object {name!r} has no UV map to match.", "scale.match_to", {})
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        layer = bm.loops.layers.uv.active
        if layer is None:
            _fail("INVALID_PARAM", f"Object {name!r} has no UV coordinates to match.", "scale.match_to", {})
        quality = uv_quality(bm, layer, texture_size=float(texture_size))
    finally:
        bm.free()
    median = float(quality["texel_density"]["median"])
    if median <= 0.0:
        _fail("INVALID_PARAM", f"Object {name!r} has no positive texel density to match.", "scale.match_to", {})
    return median


def _apply_scale(obj, scale: dict, layer_arg, actions: list, limits: list) -> dict:
    from .. import api as blinder_api

    if scale.get("resolution_note"):
        limits.append({
            "code": "RESOLUTION_SHORTER_SIDE",
            "message": scale["resolution_note"],
            "path": "scale.resolution",
        })
    texture_size = float(scale["resolution"])
    if scale["mode"] == "uniform":
        _call(
            "average_islands_scale",
            lambda: blinder_api.uv_average_islands_scale(obj, uv_layer=layer_arg),
        )
        actions.append("average_islands_scale")
        return {"mode": "uniform", "target": None, "texture_size": texture_size, "applied": []}
    target = _target_density(obj, scale, layer_arg)
    _call(
        "texel_density",
        lambda: blinder_api.uv_set_texel_density(
            obj,
            float(target),
            texture_size=texture_size,
            uv_layer=layer_arg,
        ),
    )
    actions.append("texel_density")
    applied = []
    for index, weight in enumerate(scale["weights"]):
        path = f"scale.weights[{index}].region"
        vertex_weights = _region_vertex_weights(obj, weight["region"], path)
        faces, partial = _faces_by_weight(obj.data, vertex_weights)
        if not faces:
            limits.append({
                "code": "WEIGHT_NOT_APPLIED",
                "message": (
                    "uv_set_texel_density scales whole faces through face_indices. "
                    "It cannot put two densities on one face. "
                    "This region covers no face whose every corner weight is >= 0.5, so it was not scaled."
                ),
                "path": path,
                "partial_faces": len(partial),
            })
            applied.append({
                "factor": weight["factor"],
                "faces": [],
                "partial_faces": len(partial),
                "applied": False,
            })
            continue
        factor = float(weight["factor"])
        face_list = [int(face) for face in faces]
        _call(
            "texel_density",
            lambda faces=face_list, density=float(target) * factor: blinder_api.uv_set_texel_density(
                obj,
                density,
                texture_size=texture_size,
                uv_layer=layer_arg,
                face_indices=faces,
            ),
        )
        applied.append({
            "factor": factor,
            "faces": face_list,
            "partial_faces": len(partial),
            "applied": True,
        })
    return {"mode": scale["mode"], "target": float(target), "texture_size": texture_size, "applied": applied}


def _island_boxes(obj, layer_name: str) -> list[dict]:
    import bmesh

    from ..uv_islands import uv_islands

    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        layer = bm.loops.layers.uv.get(layer_name) if layer_name else bm.loops.layers.uv.active
        if layer is None:
            _fail("UV_UNWRAP_FAILED", "The mesh has no UV map to pack.", "pack", {})
        boxes = []
        for island in uv_islands(bm, layer):
            loops = [loop for face in island for loop in face.loops]
            us = [float(loop[layer].uv.x) for loop in loops]
            vs = [float(loop[layer].uv.y) for loop in loops]
            boxes.append({
                "faces": [int(face.index) for face in island],
                "min_u": min(us),
                "min_v": min(vs),
                "max_u": max(us),
                "max_v": max(vs),
            })
        return boxes
    finally:
        bm.free()


def _shift_island(obj, layer_name: str, faces: list[int], du: float, dv: float, scale: float = 1.0, origin=None) -> None:
    import bmesh

    mesh = obj.data
    wanted = set(int(index) for index in faces)
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        layer = bm.loops.layers.uv.get(layer_name) if layer_name else bm.loops.layers.uv.active
        if layer is None:
            return
        ou, ov = (0.0, 0.0) if origin is None else (float(origin[0]), float(origin[1]))
        for face in bm.faces:
            if int(face.index) not in wanted:
                continue
            for loop in face.loops:
                u = float(loop[layer].uv.x)
                v = float(loop[layer].uv.y)
                loop[layer].uv = (ou + (u - ou) * scale + du, ov + (v - ov) * scale + dv)
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()


def _pack_udim(obj, pack: dict, margin: float, layer_arg) -> dict:
    """Place already-unwrapped islands onto the requested UDIM tiles.

    Each island keeps its packed size when it fits. An island larger than one
    tile is scaled down to that tile. ``to_bounds`` then scales the occupied
    layout so it fills the requested tile grid.
    """
    tiles = list(pack["tiles"])
    layer_name = layer_arg
    if layer_name is None:
        active = obj.data.uv_layers.active
        layer_name = active.name if active is not None else None
    boxes = _island_boxes(obj, layer_name)
    if not boxes:
        return {"tiles": tiles, "placed": [], "scale": 1.0}
    gap = max(float(margin), _PACK_WELD_GAP)
    ordered = sorted(boxes, key=lambda item: -((item["max_u"] - item["min_u"]) * (item["max_v"] - item["min_v"])))
    shelves = {tile: {"x": gap, "y": gap, "row_h": 0.0} for tile in tiles}
    placed = []
    tile_index = 0
    for box in ordered:
        width = max(box["max_u"] - box["min_u"], 1e-8)
        height = max(box["max_v"] - box["min_v"], 1e-8)
        fit = 1.0
        if width + 2.0 * gap > 1.0 or height + 2.0 * gap > 1.0:
            fit = min((1.0 - 2.0 * gap) / width, (1.0 - 2.0 * gap) / height)
            width *= fit
            height *= fit
        chosen = None
        for _attempt in range(len(tiles)):
            tile = tiles[tile_index % len(tiles)]
            shelf = shelves[tile]
            if shelf["x"] + width + gap > 1.0:
                shelf["x"] = gap
                shelf["y"] += shelf["row_h"] + gap
                shelf["row_h"] = 0.0
            if shelf["y"] + height + gap <= 1.0 + 1e-9:
                chosen = tile
                break
            tile_index += 1
        if chosen is None:
            chosen = tiles[tile_index % len(tiles)]
            shelf = shelves[chosen]
            shelf["x"] = gap
            shelf["y"] = gap
            shelf["row_h"] = 0.0
            fit *= min((1.0 - 2.0 * gap) / max(width, 1e-8), (1.0 - 2.0 * gap) / max(height, 1e-8), 1.0)
            width = (box["max_u"] - box["min_u"]) * fit
            height = (box["max_v"] - box["min_v"]) * fit
        shelf = shelves[chosen]
        u0, v0 = _udim_origin(chosen)
        du = (u0 + shelf["x"]) - box["min_u"]
        dv = (v0 + shelf["y"]) - box["min_v"]
        _shift_island(
            obj,
            layer_name,
            box["faces"],
            du,
            dv,
            scale=fit,
            origin=(box["min_u"], box["min_v"]),
        )
        shelf["x"] += width + gap
        shelf["row_h"] = max(shelf["row_h"], height)
        placed.append({"tile": int(chosen), "faces": list(box["faces"]), "scale": float(fit)})
        tile_index += 1
    layout_scale = 1.0
    if pack["to_bounds"] and placed:
        layout_scale = _scale_udim_to_bounds(obj, layer_name, tiles, gap)
    used = sorted({item["tile"] for item in placed})
    return {"tiles": used, "requested": tiles, "placed": len(placed), "scale": float(layout_scale)}


def _scale_udim_to_bounds(obj, layer_name: str, tiles: list[int], margin: float) -> float:
    boxes = _island_boxes(obj, layer_name)
    if not boxes:
        return 1.0
    origins = [_udim_origin(tile) for tile in tiles]
    min_u = min(origin[0] for origin in origins)
    min_v = min(origin[1] for origin in origins)
    max_u = max(origin[0] for origin in origins) + 1.0
    max_v = max(origin[1] for origin in origins) + 1.0
    used_min_u = min(box["min_u"] for box in boxes)
    used_min_v = min(box["min_v"] for box in boxes)
    used_max_u = max(box["max_u"] for box in boxes)
    used_max_v = max(box["max_v"] for box in boxes)
    span_u = max(used_max_u - used_min_u, 1e-8)
    span_v = max(used_max_v - used_min_v, 1e-8)
    target_u = max((max_u - min_u) - 2.0 * margin, 1e-8)
    target_v = max((max_v - min_v) - 2.0 * margin, 1e-8)
    scale = min(target_u / span_u, target_v / span_v)
    if abs(scale - 1.0) <= 1e-6 and abs(used_min_u - (min_u + margin)) <= 1e-6:
        return 1.0
    import bmesh

    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        layer = bm.loops.layers.uv.get(layer_name) if layer_name else bm.loops.layers.uv.active
        if layer is None:
            return 1.0
        for face in bm.faces:
            for loop in face.loops:
                u = float(loop[layer].uv.x)
                v = float(loop[layer].uv.y)
                loop[layer].uv = (
                    min_u + margin + (u - used_min_u) * scale,
                    min_v + margin + (v - used_min_v) * scale,
                )
        bm.to_mesh(mesh)
    finally:
        bm.free()
    mesh.update()
    return float(scale)


def _apply_pack(obj, pack: dict, texture_size: float, layer_arg, actions: list) -> dict:
    from .. import api as blinder_api

    margin = (float(pack["margin_px"]) + float(pack["padding_px"])) / float(texture_size)
    # uv_islands welds a shared edge within 1e-5. A zero margin lets the packer
    # lay two faces on that segment, so a cube comes back one island short.
    if margin < _PACK_WELD_GAP:
        margin = _PACK_WELD_GAP
    if margin > 1.0:
        _fail(
            "INVALID_PARAM",
            "pack margin_px + padding_px must be <= the texture resolution.",
            "pack.margin_px",
            {"margin": margin, "resolution": texture_size},
        )
    tiles = pack.get("tiles")
    multi = bool(tiles) and not (len(tiles) == 1 and int(tiles[0]) == 1001)
    _call(
        "pack",
        lambda: blinder_api.uv_pack_islands(
            obj,
            margin=float(margin),
            rotate=bool(pack["rotate"]),
            scale=bool(pack["to_bounds"]) and not multi,
            uv_layer=layer_arg,
        ),
    )
    actions.append("pack")
    report = {"margin": float(margin), "rotate": bool(pack["rotate"]), "scale": bool(pack["to_bounds"])}
    if tiles:
        report["tiles"] = list(tiles)
    if multi:
        udim = _pack_udim(obj, pack, margin, layer_arg)
        report["udim"] = udim
        actions.append("pack_udim")
    return report


def _finish_layer(mesh, requested, original_active: str | None) -> str:
    if not mesh.uv_layers:
        _fail("UV_UNWRAP_FAILED", "The pipeline did not create a UV map.", "layer", {})
    if requested is None:
        if original_active and original_active in mesh.uv_layers:
            mesh.uv_layers.active = mesh.uv_layers[original_active]
        elif mesh.uv_layers.active is None:
            mesh.uv_layers.active = mesh.uv_layers[0]
    else:
        if requested not in mesh.uv_layers:
            _fail(
                "UV_UNWRAP_FAILED",
                f"UV map {requested!r} is missing after the pipeline.",
                "layer",
                {"layers": _layer_names(mesh)},
            )
        mesh.uv_layers.active = mesh.uv_layers[requested]
    active = mesh.uv_layers.active
    active.active_render = True
    return active.name


def _polygon_area(coords: list[tuple[float, float]]) -> float:
    if len(coords) < 3:
        return 0.0
    area = 0.0
    x0, y0 = coords[0]
    for index in range(1, len(coords) - 1):
        x1, y1 = coords[index]
        x2, y2 = coords[index + 1]
        area += (x1 - x0) * (y2 - y0) - (y1 - y0) * (x2 - x0)
    return abs(area) * 0.5


def _quantile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    index = min(len(ordered) - 1, max(0, int(round(q * (len(ordered) - 1)))))
    return ordered[index]


def _measure(obj, active_name: str, texture_size: float) -> dict:
    import bmesh

    from ..uv_islands import uv_islands, uv_quality

    mesh = obj.data
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
        bm.faces.ensure_lookup_table()
        layer = bm.loops.layers.uv.get(active_name)
        if layer is None:
            _fail("UV_UNWRAP_FAILED", f"UV map {active_name!r} has no coordinates.", "layer", {})
        quality = uv_quality(
            bm,
            layer,
            texture_size=float(texture_size),
            uv_layer=active_name,
        )
        islands = uv_islands(bm, layer)
        ratios: list[float] = []
        densities: list[float] = []
        per_face = [0.0] * len(bm.faces)
        areas = []
        outside = 0
        tiles_seen = set()
        for face in bm.faces:
            coords = [(float(loop[layer].uv.x), float(loop[layer].uv.y)) for loop in face.loops]
            for u, v in coords:
                tile_u = _udim_axis_tile(u)
                tile_v = _udim_axis_tile(v)
                local_u = u - tile_u
                local_v = v - tile_v
                if tile_u < 0 or tile_v < 0 or tile_u > 9 or tile_v > 9:
                    outside += 1
                elif local_u < -_OUTSIDE_EPS or local_v < -_OUTSIDE_EPS or local_u > 1.0 + _OUTSIDE_EPS or local_v > 1.0 + _OUTSIDE_EPS:
                    outside += 1
                else:
                    tiles_seen.add(1001 + int(tile_u) + 10 * int(tile_v))
            uv_area = _polygon_area(coords)
            world = float(face.calc_area())
            areas.append(uv_area)
            if world > 1e-12 and uv_area > 1e-12:
                ratio = uv_area / world
                density = float(texture_size) * math.sqrt(ratio)
                ratios.append(ratio)
                densities.append(density)
                per_face[int(face.index)] = density
    finally:
        bm.free()
    median_ratio = _quantile(ratios, 0.5)
    if median_ratio > 1e-12:
        normalized = [ratio / median_ratio for ratio in ratios]
    else:
        normalized = []
    mean_stretch = sum(normalized) / len(normalized) if normalized else 0.0
    p95_stretch = _quantile(normalized, 0.95) if normalized else 0.0
    mean_density = sum(densities) / len(densities) if densities else 0.0
    if densities and mean_density > 0.0:
        variance = sum((value - mean_density) ** 2 for value in densities) / len(densities)
        cv = math.sqrt(variance) / mean_density
    else:
        cv = 0.0
    overlap_area = 0.0
    for entry in quality["by_material"].values():
        overlap_area += float(entry.get("overlap_area") or 0.0)
    chart_area = float(sum(areas))
    overlap_frac = overlap_area / chart_area if chart_area > 0.0 else 0.0
    helper_stretch = quality["stretch"]
    return {
        "islands": len(islands),
        "coverage": chart_area,
        "uv_coverage_pct": float(quality["uv_coverage_pct"]),
        "overlap_area": overlap_area,
        "overlap_area_frac": overlap_frac,
        "overlapping_uv_faces": int(quality["overlapping_uv_faces"]),
        "out_of_range": int(outside),
        "udim_tiles": sorted(tiles_seen),
        "out_of_unit_square": bool(quality["out_of_unit_square"]),
        "stretch": {
            "mean": float(mean_stretch),
            "p95": float(helper_stretch["p95_over_median"]),
            "p95_normalized": float(p95_stretch),
            "median": float(helper_stretch["median"]),
            "p95_over_median": float(helper_stretch["p95_over_median"]),
        },
        "texel_density_values": {
            "mean": float(mean_density),
            "p5": float(_quantile(densities, 0.05)) if densities else 0.0,
            "p95": float(_quantile(densities, 0.95)) if densities else 0.0,
            "cv": float(cv),
            "min": float(quality["texel_density"]["min"]),
            "max": float(quality["texel_density"]["max"]),
            "median": float(quality["texel_density"]["median"]),
            "spread": float(quality["texel_density"]["spread"]),
        },
        "per_face": per_face,
        "quality_overlap": int(quality["unintentional_overlap_faces"]),
    }


def _seam_report(obj) -> dict:
    mesh = obj.data
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    length = 0.0
    count = 0
    for edge in mesh.edges:
        if not edge.use_seam:
            continue
        count += 1
        points = []
        for vertex_index in edge.vertices:
            co = mesh.vertices[int(vertex_index)].co
            points.append(matrix @ np.array([float(co.x), float(co.y), float(co.z), 1.0], dtype=np.float64))
        delta = points[0][:3] - points[1][:3]
        length += float(np.linalg.norm(delta))
    return {"seam_edges": count, "seam_length_m": length}


def _weight_summary(applied: list, per_face: list[float]) -> list[dict]:
    summaries = []
    for item in applied:
        faces = [int(index) for index in item["faces"]]
        if not item["applied"]:
            summaries.append({
                "factor": float(item["factor"]),
                "faces": 0,
                "partial_faces": int(item["partial_faces"]),
                "applied": False,
                "mean": None,
                "rest_mean": None,
                "ratio": None,
            })
            continue
        chosen = set(faces)
        inside = [per_face[index] for index in faces if per_face[index] > 0.0]
        rest = [value for index, value in enumerate(per_face) if index not in chosen and value > 0.0]
        mean = sum(inside) / len(inside) if inside else 0.0
        rest_mean = sum(rest) / len(rest) if rest else 0.0
        ratio = mean / rest_mean if rest_mean > 0.0 else None
        summaries.append({
            "factor": float(item["factor"]),
            "faces": len(faces),
            "partial_faces": int(item["partial_faces"]),
            "applied": True,
            "mean": float(mean),
            "rest_mean": float(rest_mean) if rest else None,
            "ratio": None if ratio is None else float(ratio),
        })
    return summaries


def _verify_report(spec: dict | None, measured: dict, warnings: list) -> dict | None:
    if spec is None:
        return None
    stretch = measured["stretch"]
    density = measured["texel_density_values"]
    report = {}
    failed = False
    if "max_stretch" in spec:
        ok = float(stretch["mean"]) <= float(spec["max_stretch"]) and float(stretch["p95"]) <= float(spec["max_stretch"])
        report["max_stretch"] = float(spec["max_stretch"])
        report["stretch_ok"] = ok
        failed = failed or not ok
    if "max_density_variation" in spec:
        ok = float(density["cv"]) <= float(spec["max_density_variation"])
        report["max_density_variation"] = float(spec["max_density_variation"])
        report["density_ok"] = ok
        failed = failed or not ok
    if "min_coverage" in spec:
        ok = float(measured["coverage"]) >= float(spec["min_coverage"])
        report["min_coverage"] = float(spec["min_coverage"])
        report["coverage_ok"] = ok
        failed = failed or not ok
    if failed:
        warnings.append({
            "code": "VERIFY_MISSED",
            "message": "A verify threshold was missed. The numbers are in uv and verify.",
            "path": "verify",
        })
    return report


def _guard_names(before: list[str], mesh) -> None:
    after = _layer_names(mesh)
    missing = [name for name in before if name not in after]
    if missing:
        _fail(
            "UV_UNWRAP_FAILED",
            f"UV map {missing[0]!r} was renamed or removed.",
            "layer",
            {"before": before, "after": after},
        )


def uv_pipeline(
    object: str,
    preset: str | None = None,
    seams=None,
    unwrap=None,
    scale=None,
    pack=None,
    layer: str | None = None,
    verify=None,
    dry_run: bool = False,
    request_id: str | None = None,
    **extra,
):
    """Run the UV pipeline on ``object``. Returns the report, or ``{ok: false, error}``."""
    rid = request_id if isinstance(request_id, str) else None
    try:
        return _run(
            object=object,
            preset=preset,
            seams=seams,
            unwrap=unwrap,
            scale=scale,
            pack=pack,
            layer=layer,
            verify=verify,
            dry_run=dry_run,
            request_id=rid,
            extra=extra,
        )
    except UVPipeError as exc:
        return exc.as_dict(rid)


def _run(*, object, preset, seams, unwrap, scale, pack, layer, verify, dry_run, request_id, extra):
    if extra:
        unknown = sorted(extra)
        _fail(
            "INVALID_PARAM",
            f"Unknown key {unknown[0]!r}. Valid keys: {list(_TOP_KEYS)}.",
            unknown[0],
            {"valid_keys": list(_TOP_KEYS), "unknown": unknown},
        )
    if request_id is not None and not request_id:
        _fail("INVALID_PARAM", "request_id must be a non-empty string.", "request_id", {})
    dry_run = _bool(dry_run, "dry_run")
    if preset is not None and preset not in _PRESETS:
        _fail(
            "INVALID_PARAM",
            f"Unknown preset {preset!r}. Valid values: {list(_PRESETS)}.",
            "preset",
            {"valid": list(_PRESETS)},
        )
    if layer is not None and not _valid_layer_name(layer):
        _fail(
            "INVALID_PARAM",
            "layer must be a UV map name of at most 63 bytes, not a reserved attribute name.",
            "layer",
            {},
        )
    obj = _lookup(object)
    mesh = obj.data
    snap = _capture(mesh)
    try:
        report = _execute(
            obj,
            preset=preset,
            seams=seams,
            unwrap=unwrap,
            scale=scale,
            pack=pack,
            layer=layer,
            verify=verify,
            dry_run=dry_run,
            request_id=request_id,
            snap=snap,
        )
    except Exception:
        try:
            _restore(mesh, snap)
        except Exception:
            pass
        raise
    return report


def _execute(obj, *, preset, seams, unwrap, scale, pack, layer, verify, dry_run, request_id, snap):
    from .. import api as blinder_api

    mesh = obj.data
    limits: list = []
    warnings: list = []
    actions: list = []
    if preset is not None and seams is None:
        seams = _preset_seams(preset)
    elif preset is not None and seams is not None:
        limits.append({
            "code": "PRESET_OVERRIDDEN",
            "message": f"preset {preset!r} was not applied because seams was passed.",
            "path": "preset",
        })
    seam_spec = _parse_seams(seams, limits)
    unwrap_spec = _parse_unwrap(unwrap, limits)
    scale_spec = _parse_scale(scale)
    pack_spec = _parse_pack(pack, limits)
    verify_spec = _parse_verify(verify)
    layer_arg = layer
    original_active = mesh.uv_layers.active.name if mesh.uv_layers.active else None
    before_names = list(snap["names"])
    _chart(obj, seam_spec, unwrap_spec, layer_arg, actions, limits)
    _guard_names(before_names, mesh)
    scale_report = _apply_scale(obj, scale_spec, layer_arg, actions, limits)
    _guard_names(before_names, mesh)
    pack_report = _apply_pack(obj, pack_spec, scale_report["texture_size"], layer_arg, actions)
    _guard_names(before_names, mesh)
    active_name = _finish_layer(mesh, layer, original_active)
    _guard_names(before_names, mesh)
    seam_action = _call(
        "seams_from_islands",
        lambda: blinder_api.uv_seams_from_islands(obj, uv_layer=active_name),
    )
    actions.append("seams_from_islands")
    _guard_names(before_names, mesh)
    mesh.uv_layers.active = mesh.uv_layers[active_name]
    mesh.uv_layers.active.active_render = True
    if mesh.uv_layers.active.name != active_name:
        _fail(
            "UV_UNWRAP_FAILED",
            f"The active UV map is {mesh.uv_layers.active.name!r}, not {active_name!r}.",
            "layer",
            {},
        )
    measured = _measure(obj, active_name, scale_report["texture_size"])
    seams_out = _seam_report(obj)
    target = scale_report["target"]
    achieved = float(measured["texel_density_values"]["mean"])
    shortfall = 0.0
    if target is not None and achieved + 1e-9 < float(target) * (1.0 - _SHORTFALL_FRACTION):
        shortfall = float(target) - achieved
        warnings.append({
            "code": "TEXEL_DENSITY_UNREACHABLE",
            "message": (
                f"Packed mean texel density is {achieved:.6g} against target {float(target):.6g} "
                f"(shortfall {shortfall:.6g})."
            ),
            "path": "scale.texel_per_m",
        })
    weighting = _weight_summary(scale_report["applied"], measured["per_face"])
    verify_out = _verify_report(verify_spec, measured, warnings)
    produced_maps = _layer_names(mesh)
    if dry_run:
        _restore(mesh, snap)
    density = measured["texel_density_values"]
    uv_report = {
        "maps": produced_maps,
        "active": active_name,
        "islands": int(measured["islands"]),
        "coverage": float(measured["coverage"]),
        "uv_coverage_pct": float(measured["uv_coverage_pct"]),
        "overlap_area_frac": float(measured["overlap_area_frac"]),
        "overlapping_uv_faces": int(measured["overlapping_uv_faces"]),
        "stretch": {
            "mean": float(measured["stretch"]["mean"]),
            "p95": float(measured["stretch"]["p95"]),
            "median": float(measured["stretch"]["median"]),
            "p95_over_median": float(measured["stretch"]["p95_over_median"]),
        },
        "texel_density": {
            "target": None if target is None else float(target),
            "mean": achieved,
            "p5": float(density["p5"]),
            "p95": float(density["p95"]),
            "cv": float(density["cv"]),
            "min": float(density["min"]),
            "max": float(density["max"]),
            "median": float(density["median"]),
            "spread": float(density["spread"]),
            "shortfall": float(shortfall),
            "texture_size": float(scale_report["texture_size"]),
        },
        "seam_length_m": float(seams_out["seam_length_m"]),
        "seam_edges": int(seams_out["seam_edges"]),
        "out_of_range": int(measured["out_of_range"]),
        "udim_tiles": list(measured.get("udim_tiles") or []),
    }
    report = {
        "ok": True,
        "committed": not dry_run,
        "request_id": request_id,
        "object": obj.name,
        "preset": preset,
        "layer": active_name,
        "actions": actions,
        "pack": pack_report,
        "uv": uv_report,
        "weighting": {
            "action": "uv_set_texel_density",
            "scope": "face_indices",
            "face_rule": "every corner weight >= 0.5",
            "regions": weighting,
        },
        "seams_changed": bool(seam_action.get("changed")) if isinstance(seam_action, dict) else None,
        "warnings": warnings,
        "limits": limits,
    }
    if verify_out is not None:
        report["verify"] = verify_out
    return report
