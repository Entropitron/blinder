# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""``blinder_retopo`` geometry: a new quad object, the source left untouched.

Prep runs on a duplicate and calls ``meshtools.repair`` (weld, degenerate
edges shorter than 0.0003 m, floaters, non-manifold, holes). Dissolving those
edges opens the surface, so the same close and clean run again, then normals.
It does not grow a second repair stack. A repair helper that cannot run is a
``PREP_FALLBACK`` warning; QuadriFlow still
runs when the copy is a closed manifold.

The copy is presimplified when it has more than 12 triangles per requested
face, through ``optimize.decimate_mesh``. QuadriFlow is
``remesh.remesh_quadriflow``. ``preserve_boundary`` and ``use_mesh_symmetry``
stay off unless the call asks for them.

``density.regions`` becomes a POINT float attribute on the copy (1 = default,
2 = smaller quads, edge length about ``1/sqrt(2)``) and is passed as
``density=``. ``density.adaptive`` maps to ``use_mesh_curvature`` only when
that operator property exists. ``USE_MESH_CURVATURE`` is off in this tree, so
adaptivity is reported as unsupported and is not applied.

``flow.align_to`` (anything other than omitted or ``none``) returns
``UNSUPPORTED_IN_V1`` and does not remesh. ``method:"learned"`` returns
``DEPENDENCY_MISSING``. The lite preset (no ``object.quadriflow_remesh``)
returns ``DEPENDENCY_MISSING`` and names the full agent preset. A cancelled
QuadriFlow remesh is ``QUADRIFLOW_REJECTED``, not a missing build.

The quality gate is quad ratio, poles per thousand faces, a closed manifold,
and Hausdorff from ``meshtools.compare``. After QuadriFlow, and before that
measurement, each result vertex is projected onto the source along its
normal. A ray that misses falls back to the nearest surface point. Faces
and edges stay as QuadriFlow left them. Moving along the normal keeps the
tangential spacing, so a density field is not stretched back toward uniform
edges. The default limit is 0.5% of the object-space radius.
``max_hausdorff_m`` replaces that limit with an absolute meter value.
``max_hausdorff_rel`` replaces it with a fraction of the object-space radius.
When both are set, the stricter (smaller) meter limit is used. Hausdorff is the
worse of the two directions, so a snap that moves faces off a source vertex
can miss a remesh that was already inside the limit. The snap is kept when
it meets the gate or is strictly closer. Otherwise the remesh positions are
restored. A snap that cannot run leaves the remesh as it is, records
``SNAP_FAILED``, and the gate still applies. A miss retries once at 1.5
times the face target, then returns ``QUALITY_GATE`` with the numbers.
``project`` is still rejected.

``focus`` optionally subdivides a region after that snap. ``focus.masks`` names
vertex groups or sculpt masks on the source (``face``, ``paws``). ``focus.levels``
is 1 or 2. Those faces are subdivided. The ring around them is rebuilt as a
2:1 quad step when it pairs, and as a 3:1 step otherwise. A second level
refines the interior of that patch. The new vertices are shrinkwrapped onto the source
with a light smooth. Original vertices stay put. The refinement is kept only
when it is strictly closer or it clears a gate the remesh missed, and only
when the mesh stays all quads and manifold. With no masks, the worst-error
patch is refined when the Hausdorff gate misses, and whenever ``focus`` is
set. The fidelity report records max, p95, p99, and the location of the max.

``transfer_normals`` copies the source mesh's custom split normals onto the
result loops. A source without that layer contributes its vertex normals.
Positions do not move. A baked ``normal_tangent`` map is stored on the result
and linked into its material, which is what QA beauty renders. Clay renders
read the same map.

``uv`` false or omitted does not unwrap. A source that had a UV layer then
gets a ``UV_LOST`` warning, because the remesh replaces the mesh datablock.
``uv`` as an object runs ``meshtools.uv_pipeline`` on the new object after
QuadriFlow. This module does not unwrap on its own.

``bake`` runs after those UVs. ``normal_tangent``, ``displacement``, ``ao``,
and ``curvature`` call ``sculpt.transfer`` action ``bake``, which is
``bake_transfer_maps``, from the untouched source onto the new object.
``base_color``, ``metallic``, ``roughness``, and ``opacity`` call
``blinder.bake.bake_pbr`` with ``source_objects`` set to that same source.
The low mesh is the bake target and must already have UVs. ``pack`` may be
``orm``, ``mrao``, or ``unity_mask``. ORM packing needs ao, roughness, and
metallic; missing channels are baked so the packed file can be written.
When ``cage`` is omitted, extrusion is 1% of the new object's world
bounding-box diagonal and the ray distance is 2%. Those numbers are passed
into the existing bake values. Maps are reported by name, path, and size. A
failed bake is an error on this result.

``lods`` builds a chain from the LOD0 retopo mesh. Each later level is a
duplicate of that mesh, decimated with ``optimize.decimate_mesh`` (collapse,
UVs kept when LOD0 has them). ``preset="game_lod"`` uses ratios
``[1.0, 0.5, 0.25, 0.1]`` when ``lods`` is omitted. Specs are ratios in
``(0, 1]``, integers ``>= 4`` as target triangle counts, or dicts with
``ratio`` / ``target_faces`` / ``target_tris`` and optional ``name`` or
``suffix``. Objects are named ``<out>_LOD0``, ``<out>_LOD1``, ... unless a
spec overrides the name. The result lists each LOD's name, level, counts,
ratio, and Hausdorff versus LOD0.
"""

from __future__ import annotations

import hashlib
import math

import numpy as np

from .quadriflow_errors import classify_quadriflow_failure

DESCRIPTION = (
    "Retopologize one mesh into a new quad object. The source object is not modified. "
    "Prep copies the mesh and runs blinder_mesh_repair steps weld, remove_degenerate "
    "(edges shorter than 0.0003 m), remove_floaters, fix_non_manifold, and fill_holes. "
    "The dissolve can open the mesh, so remove_degenerate, fix_non_manifold, and "
    "fill_holes run again, then fix_normals. QuadriFlow still rejects edges shorter "
    "than 0.0001 m. A helper that cannot run is a "
    "PREP_FALLBACK warning; the copy is still remeshed when it is a closed manifold. "
    "The copy is decimated (presimplify) when it has more than 12 triangles per requested face. "
    "The default backend is Weft v6.2 ONNX with dino_tier off (--no-dino, no PyTorch): triangle features, "
    "the bundled ONNX cross field, then ring_parameterizer and qex_extract. "
    "dino_tier off is the default and never imports torch. "
    "dinov2-small, dinov2-base, dinov2-large, and dinov2-giant compute DINOv2 sem_feats "
    "when PyTorch, the DINOv2 weights, and a Weft checkpoint are available in an optional environment "
    "(BLINDER_WEFT_TORCH_ENV, BLINDER_WEFT_CHECKPOINT, or weft_checkpoint and dino_cache_dir). "
    "A requested tier that is not installed returns DEPENDENCY_MISSING with install steps and does not "
    "fall back to --no-dino or QuadriFlow. "
    "backend quadriflow, or method quadriflow, keeps QuadriFlow as the explicit fallback. "
    "If the Weft model or native drivers are missing and QuadriFlow is available, an omitted "
    "backend falls back to QuadriFlow and reports WEFT_UNAVAILABLE. If neither is available the "
    "call returns DEPENDENCY_MISSING and names the full agent preset. "
    "symmetry is off, auto (default), force, or exact. auto uses an X=0 half mesh when the source "
    "is already symmetric and otherwise solves the full mesh. exact requires that symmetry. "
    "force centers the detected plane on X=0 and restores the pose. It solves the half when the "
    "mesh has at most 3000 triangles, and the full mesh when the mesh is denser. "
    "sharp_edges locks artist edges; sharp_angle (default 90) and min_crease (default 2) feed "
    "the parameterizer. sharp_edges false disables automatic crease locking. "
    "flow.guides locks sharp edges, creases, or caller-supplied edge pairs and polylines "
    "through the same Weft sharp-edge file. "
    "flow.guides.polylines are object-local coordinates by default. "
    "flow.guides.space world transforms those points through the inverse of the source matrix_world. "
    "weft_model is {path, sha256?} for a per-call Weft ONNX model verified against MODEL_SPEC.json. "
    "weft_field is a precomputed direction-field .npz with direction_u. "
    "When weft_field is set, prep.repair defaults off and automatic presimplify is skipped "
    "unless prep.presimplify_tris is set, so the field stays aligned to the source triangles. "
    "Weft accepts an open or non-manifold proxy and fails only when the mesh has no triangles. "
    "QuadriFlow still requires a closed manifold. "
    "time_limit defaults to 1200 seconds and workers defaults to 2. "
    "collar_sizes, protrusion_collars, and solver_symmetry override lcqremesh only when set. "
    "quad_cleanup defaults true and keeps vertex valence at most 6. "
    "planar_simplify is off (default), quads, or ngons, with planar_angle_deg (default 1.5) "
    "and planar_min_quads (default 25). "
    "preserve_boundary and use_mesh_symmetry default off on the QuadriFlow path. "
    "density.regions writes a POINT float attribute (scale 1 = default quad size, "
    "scale 2 = smaller quads, edge length about 1/sqrt(2)) and passes its name as density. "
    "On Weft the same weights scale the predicted face density. "
    "density.adaptive turns on use_mesh_curvature only when that operator property exists. "
    "USE_MESH_CURVATURE is off in this build, so adaptivity is unsupported and is not applied. "
    "flow.align_to other than none returns UNSUPPORTED_IN_V1 and does not remesh. "
    "method learned returns DEPENDENCY_MISSING (no model). "
    "A cancelled QuadriFlow remesh is QUADRIFLOW_REJECTED (the mesh is not a consistent manifold). "
    "After the remesh, each vertex is projected onto the source along its normal "
    "before the gate. A ray that misses falls back to the nearest surface point. "
    "Faces and edges are unchanged. Projecting along the normal keeps tangential spacing, "
    "so a density field is not stretched back toward uniform edges. "
    "The snap is kept when it meets the gate or is "
    "strictly closer than the remesh; otherwise the remesh positions are restored. "
    "The gate is quad ratio >= 0.95, poles_per_1k < 20, "
    "a closed manifold, and Hausdorff under 0.5% of the object-space radius "
    "(half the longest bounding-box side) via blinder_mesh_compare. "
    "max_hausdorff_m is an optional absolute meter limit that replaces that default. "
    "max_hausdorff_rel is an optional fraction of the object-space radius; 0.005 is the default. "
    "If both are set, the stricter (smaller) meter limit is used. "
    "The success report and QUALITY_GATE details include the limit that was applied. "
    "A snap that cannot run is SNAP_FAILED and the gate still applies to the remesh. "
    "A miss retries once at 1.5x faces, then QUALITY_GATE with the numbers. "
    "project is not accepted. "
    "focus.masks names source vertex groups or sculpt masks. focus.levels is 1 or 2. "
    "The masked faces are subdivided and the ring around them becomes a 2:1 quad step-down "
    "when that ring pairs, otherwise a 3:1 step. A second level refines the interior of that patch. "
    "New vertices are shrinkwrapped onto the source and smoothed lightly. "
    "The refinement is kept when it is closer or it clears a missed gate, and the mesh stays quads and manifold. "
    "With no masks, the worst-error patch is refined when Hausdorff misses the gate, and whenever focus is set. "
    "fidelity.error records max, p95, p99, and the location of the max. "
    "transfer_normals copies the source custom split normals onto the result. "
    "Without that layer, vertex normals are copied instead. Positions do not move. "
    "A baked normal_tangent map is linked into the result material for QA beauty renders, "
    "and clay renders sample that same map. "
    "uv false or omitted does not unwrap. A source that had a UV layer then gets a UV_LOST warning, "
    "because the remesh replaces the mesh datablock. "
    "uv as an object runs meshtools.uv_pipeline on the new object after QuadriFlow and does not add a second unwrap. "
    "bake, after those UVs, writes maps from the untouched source onto the new object. "
    "normal_tangent, displacement, ao, and curvature call sculpt bake_transfer_maps "
    "(the blinder_sculpt_transfer bake action). "
    "base_color, metallic, roughness, and opacity call blinder.bake.bake_pbr with source_objects=[source]. "
    "The low mesh is the bake target and must already have UVs. "
    "pack may be orm, mrao, or unity_mask. ORM packing needs ao, roughness, and metallic; "
    "missing channels are baked so the packed file can be written. "
    "Omitted cage uses extrusion 1% of the new object's world bounding-box diagonal and max_ray_distance 2%. "
    "The result reports each map's name, path, width, and height. A failed bake is an error on this result. "
    "lods is a list of ratios in (0, 1], integers >= 4 as target triangle counts, or dicts with "
    "ratio, target_faces, or target_tris and optional name or suffix. "
    "preset game_lod uses ratios [1.0, 0.5, 0.25, 0.1] when lods is omitted. "
    "Each later LOD is a duplicate of the retopo mesh, collapse-decimated with UVs kept when LOD0 has them, "
    "unless lod_mode is quad: limited dissolve keeps quads, then join_triangles, and collapse is the fallback. "
    "placed in the same collection and parent, and named <out>_LOD0, <out>_LOD1, ... unless a spec overrides the name. "
    "The result lods array reports name, level, vertices, faces, triangles, ratio, and hausdorff_m versus LOD0. "
    "Errors are {ok: false, error: {code, message, path, details}}."
)

_TOP_KEYS = (
    "source",
    "preset",
    "method",
    "target",
    "density",
    "flow",
    "prep",
    "output",
    "uv",
    "bake",
    "lods",
    "lod_mode",
    "project",
    "focus",
    "transfer",
    "transfer_normals",
    "verify",
    "dry_run",
    "seed",
    "request_id",
    "backend",
    "sharp_edges",
    "sharp_angle",
    "min_crease",
    "symmetry",
    "quad_cleanup",
    "planar_simplify",
    "planar_angle_deg",
    "planar_min_quads",
    "dino_tier",
    "weft_checkpoint",
    "dino_cache_dir",
    "weft_model",
    "weft_field",
    "time_limit",
    "workers",
    "collar_sizes",
    "protrusion_collars",
    "solver_symmetry",
    "max_hausdorff_m",
    "max_hausdorff_rel",
)
_BACKENDS = ("weft", "quadriflow")
_SYMMETRY_MODES = ("off", "auto", "force", "exact")
_PLANAR_MODES = ("off", "quads", "ngons")
_PRESETS = (
    "generic_quad",
    "groom_base",
    "deformation",
    "game_lod",
    "hard_surface",
    "sculpt_base",
)
_METHODS = ("quadriflow", "voxel_quad", "decimate_tri", "learned")
_TARGET_KEYS = ("faces", "edge_length", "ratio", "tris")
_DENSITY_KEYS = ("adaptive", "regions", "min_edge", "max_edge")
_FLOW_KEYS = ("guides", "align_to", "axis", "symmetry", "preserve", "sharp_deg", "pole_policy", "pole_avoid")
_PREP_KEYS = ("repair", "presmooth", "presimplify_tris")
_OUTPUT_KEYS = ("name", "collection", "hide_source")
_ALIGN = ("principal_curvature", "axis", "none")
_PRESERVE = ("boundary", "sharp", "uv_seams", "material_boundaries")
# QuadriFlow's manifold check rejects edges shorter than 1e-4 (object_remesh.cc).
# Prep dissolves a wider band. Edges under 0.3 mm still tangle the remesh, and
# dissolving them opens boundaries, so the close and clean run a second time.
_QUADRIFLOW_MIN_EDGE_M = 1e-4
_PREP_SHORT_EDGE_M = 3e-4
_PREP_STEPS = (
    {"op": "weld"},
    {"op": "remove_degenerate", "min_edge": _PREP_SHORT_EDGE_M},
    {"op": "remove_floaters", "mode": "small"},
    {"op": "fix_non_manifold", "strategy": "auto"},
    {"op": "fill_holes"},
    {"op": "remove_degenerate", "min_edge": _PREP_SHORT_EDGE_M},
    {"op": "fix_non_manifold", "strategy": "auto"},
    {"op": "fill_holes"},
    {"op": "fix_normals"},
)
# Preset geometry defaults. Projection is not applied.
# uv runs meshtools.uv_pipeline on the new object. bake calls sculpt transfer.
# game_lod uses the same remesh defaults as generic_quad, then builds the LOD chain.
_PRESET_ADAPTIVE = {
    "generic_quad": 0.3,
    "groom_base": 0.0,
    "deformation": 0.0,
    "game_lod": 0.3,
    "hard_surface": 0.8,
    "sculpt_base": 0.2,
}
_PRESET_PRESERVE = {
    "generic_quad": ("sharp",),
    "groom_base": (),
    "deformation": (),
    "game_lod": ("sharp",),
    "hard_surface": ("sharp",),
    "sculpt_base": (),
}
_SYMMETRY_AUTO = ("generic_quad", "groom_base", "deformation", "game_lod", "sculpt_base")
_GAME_LOD_RATIOS = (1.0, 0.5, 0.25, 0.1)
_GAME_LOD_DEFAULT_TARGET = {"ratio": 0.25}
_LOD_DICT_KEYS = ("suffix", "name", "ratio", "target_faces", "target_tris", "faces", "tris")
_LOD_TARGET_KEYS = ("ratio", "target_faces", "target_tris", "faces", "tris")
_QUAD_FRAC_MIN = 0.95
_POLES_PER_1K_MAX = 20.0
_HAUSDORFF_OF_RADIUS = 0.005
_PRESIMPLIFY_TRIS_PER_FACE = 12
_RETRY_FACTOR = 1.5
_DENSITY_NAME = "_blinder_retopo_density"
_LITE_MESSAGE = (
    "QuadriFlow is not available in this Blinder build (WITH_QUADRIFLOW=OFF). "
    "Rebuild the full agent preset to enable blinder_retopo."
)
_ADAPTIVE_UNSUPPORTED = (
    "density.adaptive is unsupported in this build "
    "(USE_MESH_CURVATURE is off; object.quadriflow_remesh has no use_mesh_curvature) "
    "and was not applied."
)
# Keys of blinder_uv_pipeline except object, dry_run, and request_id.
# Retopo always runs the pipeline for real on the new object and forwards its own request_id.
_UV_KEYS = (
    "preset",
    "seams",
    "unwrap",
    "scale",
    "pack",
    "layer",
    "verify",
)
_BAKE_KEYS = (
    "maps",
    "resolution",
    "cage",
    "samples",
    "margin_px",
    "output_dir",
    "format",
    "normal_green",
    "pack",
)
_BAKE_CAGE_KEYS = ("extrusion", "max_ray_distance")
# Spec names that sculpt transfer bake already writes. The transfer action calls them normal, not normal_tangent.
_BAKE_MAP_TO_TRANSFER = {
    "normal_tangent": "normal",
    "displacement": "displacement",
    "ao": "ao",
    "curvature": "curvature",
}
# Color and ORM maps baked by blinder.bake.bake_pbr from the untouched source.
_BAKE_PBR_MAPS = ("base_color", "metallic", "roughness", "opacity")
_BAKE_PACKS = ("orm", "mrao", "unity_mask")
_BAKE_PACK_CHANNELS = ("ao", "roughness", "metallic")
_CAGE_EXTRUSION_OF_DIAGONAL = 0.01
_CAGE_RAY_OF_DIAGONAL = 0.02


class RetopoError(Exception):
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
    raise RetopoError(code, message, path, details)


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


def _number(value, path: str, *, low: float | None = None, high: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        _fail("INVALID_PARAM", f"{path} must be a finite number.", path, {})
    number = float(value)
    if low is not None and number < low:
        _fail("INVALID_PARAM", f"{path} must be >= {low}.", path, {})
    if high is not None and number > high:
        _fail("INVALID_PARAM", f"{path} must be <= {high}.", path, {})
    return number


def _positive_hausdorff(value, path: str):
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        _fail("INVALID_PARAM", f"{path} must be a finite number.", path, {})
    number = float(value)
    if number <= 0.0:
        _fail("INVALID_PARAM", f"{path} must be > 0.", path, {})
    return number


def _hausdorff_limit(radius: float, max_hausdorff_m=None, max_hausdorff_rel=None) -> float:
    """Meter limit for the retopo Hausdorff gate.

    Omitted overrides keep 0.5% of the object-space radius. An absolute meter
    limit or a relative fraction replaces that default. When both overrides
    are set, the stricter (smaller) meter limit is used.
    """
    limits = []
    if max_hausdorff_m is not None:
        limits.append(float(max_hausdorff_m))
    if max_hausdorff_rel is not None:
        limits.append(float(max_hausdorff_rel) * float(radius))
    if not limits:
        return float(_HAUSDORFF_OF_RADIUS) * float(radius)
    return float(min(limits))


def _positive_int(value, path: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        _fail("INVALID_PARAM", f"{path} must be an integer >= 1.", path, {})
    return value


def _vec3(value, path: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        _fail("INVALID_PARAM", f"{path} must be [x, y, z].", path, {})
    return [_number(item, f"{path}[{index}]") for index, item in enumerate(value)]


def _lookup(name: str):
    import blinder

    if not isinstance(name, str) or not name:
        _fail("INVALID_PARAM", "source must be a non-empty string.", "source", {})
    obj = blinder.data.objects.get(name)
    if obj is None:
        _fail("OBJECT_NOT_FOUND", f"No object named {name!r}.", "source", {})
    if obj.type != "MESH" or not isinstance(obj.data, blinder.types.Mesh):
        _fail("NOT_A_MESH", f"Object {name!r} is {obj.type}, not a mesh.", "source", {"type": str(obj.type)})
    if len(obj.data.polygons) < 1:
        _fail("INVALID_PARAM", f"Object {name!r} has no faces to retopologize.", "source", {})
    return obj


def _has_uvs(mesh) -> bool:
    layers = getattr(mesh, "uv_layers", None)
    return layers is not None and len(layers) > 0


def _fingerprint(obj) -> dict:
    mesh = obj.data
    count = len(mesh.vertices)
    co = np.empty(count * 3, dtype=np.float64)
    if count:
        mesh.vertices.foreach_get("co", co)
    loops = len(mesh.loops)
    index = np.empty(loops, dtype=np.int32)
    if loops:
        mesh.loops.foreach_get("vertex_index", index)
    hasher = hashlib.sha256()
    hasher.update(np.ascontiguousarray(co).tobytes())
    hasher.update(np.ascontiguousarray(index).tobytes())
    hasher.update(np.int64(len(mesh.polygons)).tobytes())
    return {
        "hash": hasher.hexdigest(),
        "vertices": int(count),
        "faces": int(len(mesh.polygons)),
    }


def _triangle_count(mesh) -> int:
    count = len(mesh.polygons)
    if count == 0:
        return 0
    totals = np.empty(count, dtype=np.int32)
    mesh.polygons.foreach_get("loop_total", totals)
    return int(np.maximum(totals.astype(np.int64) - 2, 0).sum())


def _radius(obj) -> float:
    mesh = obj.data
    count = len(mesh.vertices)
    if count == 0:
        return 0.0
    co = np.empty((count, 3), dtype=np.float64)
    mesh.vertices.foreach_get("co", co.ravel())
    extent = co.max(axis=0) - co.min(axis=0)
    return float(0.5 * np.max(extent))


def _area(obj) -> float:
    from ..sculpt.mesh import from_object

    mesh = from_object(obj)
    if mesh.triangle_count == 0:
        return 0.0
    pos = mesh.positions
    tri = mesh.triangles
    cross = np.cross(pos[tri[:, 1]] - pos[tri[:, 0]], pos[tri[:, 2]] - pos[tri[:, 0]])
    return float(0.5 * np.linalg.norm(cross, axis=1).sum())


def _topology(obj) -> dict:
    import bmesh

    bm = bmesh.new()
    try:
        bm.from_mesh(obj.data)
        quads = tris = ngons = 0
        for face in bm.faces:
            n = len(face.verts)
            if n == 4:
                quads += 1
            elif n == 3:
                tris += 1
            elif n > 4:
                ngons += 1
        poles_3 = poles_5 = 0
        for vert in bm.verts:
            n = len(vert.link_edges)
            if n == 3:
                poles_3 += 1
            elif n >= 5:
                poles_5 += 1
        faces = len(bm.faces)
        closed = bool(bm.faces) and bool(bm.verts) and all(
            vert.is_manifold and vert.link_edges for vert in bm.verts
        ) and all(
            len(edge.link_faces) == 2 and edge.is_manifold and edge.is_contiguous for edge in bm.edges
        )
        boundary = sum(1 for edge in bm.edges if len(edge.link_faces) == 1)
        non_manifold_edges = sum(
            1 for edge in bm.edges if len(edge.link_faces) != 2 or not edge.is_manifold
        )
        return {
            "faces": int(faces),
            "quads": int(quads),
            "tris_faces": int(tris),
            "ngons": int(ngons),
            "quad_frac": float(quads / faces) if faces else 0.0,
            "poles_3": int(poles_3),
            "poles_5plus": int(poles_5),
            "poles_per_1k_faces": float((poles_3 + poles_5) / faces * 1000.0) if faces else 0.0,
            "closed_manifold": bool(closed),
            "boundary_edges": int(boundary),
            "non_manifold_edges": int(non_manifold_edges),
            "triangle_count": int(sum(max(len(face.verts) - 2, 0) for face in bm.faces)),
        }
    finally:
        bm.free()


def _discard(obj) -> None:
    import blinder

    if obj is None:
        return
    try:
        name = obj.name
    except ReferenceError:
        return
    if name not in blinder.data.objects:
        return
    mesh = obj.data if getattr(obj, "type", None) == "MESH" else None
    blinder.data.objects.remove(obj, do_unlink=True)
    if mesh is not None:
        try:
            users = mesh.users
        except ReferenceError:
            return
        if users == 0:
            blinder.data.meshes.remove(mesh)


def _free_name(base: str) -> str:
    import blinder

    text = base.encode("utf-8")[:59].decode("utf-8", "ignore") or "Retopo"
    if blinder.data.objects.get(text) is None:
        return text
    for index in range(1, 1000):
        suffix = f".{index:03d}"
        candidate = text.encode("utf-8")[: 63 - len(suffix)].decode("utf-8", "ignore") + suffix
        if blinder.data.objects.get(candidate) is None:
            return candidate
    _fail("INVALID_PARAM", f"No free object name near {base!r}.", "output.name", {})
    return text


def _result_name(source_name: str, output: dict | None) -> str:
    import blinder

    requested = None if output is None else output.get("name")
    if requested is None:
        base = f"{source_name}_retopo"
        if len(base.encode("utf-8")) > 63:
            keep = 63 - len("_retopo")
            base = source_name.encode("utf-8")[:keep].decode("utf-8", "ignore") + "_retopo"
        if base == source_name:
            base = _free_name(source_name + "_r")
        return _free_name(base)
    if not isinstance(requested, str) or not requested:
        _fail("INVALID_PARAM", "output.name must be a non-empty string.", "output.name", {})
    if len(requested.encode("utf-8")) > 63:
        _fail("INVALID_PARAM", "output.name must be at most 63 UTF-8 bytes.", "output.name", {})
    if requested == source_name:
        _fail("INVALID_PARAM", "output.name must be a new object, not the source.", "output.name", {})
    if blinder.data.objects.get(requested) is not None:
        _fail("INVALID_PARAM", f"Object {requested!r} already exists.", "output.name", {})
    return requested


def _quadriflow_ready() -> bool:
    import blinder

    return hasattr(blinder.ops.object, "quadriflow_remesh")


def _require_target_shape(target) -> None:
    """Reject a target that is missing or has the wrong key, before any remesh."""
    block = _keys(target, "target", _TARGET_KEYS)
    present = [key for key in _TARGET_KEYS if key in block]
    if len(present) != 1:
        _fail(
            "INVALID_PARAM",
            "target needs exactly one of faces, edge_length, ratio, tris.",
            "target",
            {"valid_keys": list(_TARGET_KEYS)},
        )
    key = present[0]
    if key in ("faces", "tris"):
        _positive_int(block[key], f"target.{key}")
    else:
        number = _number(block[key], f"target.{key}")
        if number <= 0.0:
            _fail("INVALID_PARAM", f"target.{key} must be > 0.", f"target.{key}", {})


def _parse_target(target, prepared) -> dict:
    block = _keys(target, "target", _TARGET_KEYS)
    present = [key for key in _TARGET_KEYS if key in block]
    if len(present) != 1:
        _fail(
            "INVALID_PARAM",
            "target needs exactly one of faces, edge_length, ratio, tris.",
            "target",
            {"valid_keys": list(_TARGET_KEYS)},
        )
    key = present[0]
    if key == "faces":
        faces = _positive_int(block["faces"], "target.faces")
        return {"target_faces": faces, "from": "faces"}
    if key == "tris":
        tris = _positive_int(block["tris"], "target.tris")
        # A quad is two triangles. QuadriFlow's target is a face count.
        faces = max(1, int(round(tris / 2.0)))
        return {"target_faces": faces, "from": "tris", "tris": tris}
    if key == "ratio":
        ratio = _number(block["ratio"], "target.ratio", low=0.0)
        if ratio <= 0.0:
            _fail("INVALID_PARAM", "target.ratio must be > 0.", "target.ratio", {})
        current = len(prepared.data.polygons)
        return {
            "target_faces": max(1, int(round(ratio * current))),
            "from": "ratio",
            "ratio": ratio,
        }
    length = _number(block["edge_length"], "target.edge_length", low=0.0)
    if length <= 0.0:
        _fail("INVALID_PARAM", "target.edge_length must be > 0.", "target.edge_length", {})
    area = _area(prepared)
    faces = max(1, int(round(area / (length * length)))) if area > 0.0 else 1
    return {"target_faces": faces, "from": "edge_length", "edge_length": length, "area_m2": area}


def _parse_flow(flow, preset: str) -> dict:
    preserve = list(_PRESET_PRESERVE.get(preset, ()))
    symmetry = False
    sharp_deg = None
    align = None
    if flow is None:
        return {
            "preserve": preserve,
            "preserve_boundary": "boundary" in preserve,
            "preserve_sharp": "sharp" in preserve,
            "use_mesh_symmetry": False,
            "sharp_deg": None,
            "align": None,
            "ignored_preserve": [],
            "symmetry_unsupported": None,
            "symmetry_requested": "auto" if preset in _SYMMETRY_AUTO else None,
            "guides": None,
        }
    block = _keys(flow, "flow", _FLOW_KEYS)
    guides = _parse_guides(block["guides"]) if "guides" in block else None
    if "pole_policy" in block or "pole_avoid" in block:
        key = "pole_policy" if "pole_policy" in block else "pole_avoid"
        _fail(
            "INVALID_PARAM",
            f"flow.{key} is not part of this geometry unit.",
            f"flow.{key}",
            {},
        )
    if "align_to" in block:
        align = block["align_to"]
        if align not in _ALIGN:
            _fail(
                "INVALID_PARAM",
                f"flow.align_to must be one of {list(_ALIGN)}.",
                "flow.align_to",
                {"valid_values": list(_ALIGN)},
            )
    if "axis" in block:
        _vec3(block["axis"], "flow.axis")
        if align != "axis":
            _fail(
                "UNSUPPORTED_IN_V1",
                "flow.axis is only used with flow.align_to 'axis', which is not in v1. "
                "QuadriFlow has no orientation field.",
                "flow.axis",
                {"hint": "Omit flow.align_to or set it to none."},
            )
    if align not in (None, "none"):
        _fail(
            "UNSUPPORTED_IN_V1",
            "flow.align_to is not in v1. QuadriFlow has no orientation field. "
            "Omit flow.align_to or set it to none.",
            "flow.align_to",
            {"value": align, "hint": "Omit flow.align_to or set it to none."},
        )
    if "preserve" in block:
        raw = block["preserve"]
        if not isinstance(raw, list) or not all(isinstance(item, str) and item for item in raw):
            _fail("INVALID_PARAM", "flow.preserve must be a list of strings.", "flow.preserve", {})
        for item in raw:
            if item in _PRESERVE or item.startswith("mask:"):
                continue
            _fail(
                "INVALID_PARAM",
                f"Unknown flow.preserve value {item!r}.",
                "flow.preserve",
                {"valid": list(_PRESERVE) + ["mask:<name>"]},
            )
        preserve = list(raw)
    if "sharp_deg" in block:
        sharp_deg = _number(block["sharp_deg"], "flow.sharp_deg")
    if "symmetry" in block:
        symmetry_value = block["symmetry"]
        if isinstance(symmetry_value, bool):
            symmetry = symmetry_value
        elif symmetry_value in ("none", "off"):
            symmetry = False
        else:
            # "auto" and Symmetry objects are not an operator axis list.
            symmetry = False
            block["_symmetry_unsupported"] = symmetry_value
    return {
        "preserve": preserve,
        "preserve_boundary": "boundary" in preserve,
        "preserve_sharp": "sharp" in preserve,
        "use_mesh_symmetry": symmetry,
        "sharp_deg": sharp_deg,
        "align": align,
        "ignored_preserve": [item for item in preserve if item not in ("boundary", "sharp")],
        "symmetry_unsupported": block.get("_symmetry_unsupported"),
        "symmetry_requested": block.get("symmetry", "auto" if preset in _SYMMETRY_AUTO else None),
        "guides": guides,
    }


_GUIDE_KEYS = ("sharp", "creases", "angle", "edges", "polylines", "space")
_GUIDE_SPACES = ("local", "world")


def _guide_point(value, path: str) -> list[float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        _fail("INVALID_PARAM", f"{path} must be [x, y, z].", path, {})
    point = []
    for axis, item in enumerate(value):
        point.append(_number(item, f"{path}[{axis}]"))
    return point


def _guide_polyline(value, path: str) -> list[list[float]]:
    if not isinstance(value, (list, tuple)) or len(value) < 2:
        _fail("INVALID_PARAM", f"{path} must be a polyline of at least two [x, y, z] points.", path, {})
    return [_guide_point(point, f"{path}[{index}]") for index, point in enumerate(value)]


def _guide_edge(value, path: str) -> list[int]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        _fail("INVALID_PARAM", f"{path} must be an [i, j] edge pair.", path, {})
    if any(isinstance(item, bool) or not isinstance(item, int) for item in value):
        _fail("INVALID_PARAM", f"{path} indices must be integers.", path, {})
    return [int(value[0]), int(value[1])]


def _parse_guides(guides):
    """Normalize flow.guides into sharp/crease locks plus edge pairs and polylines."""
    if guides is None or guides is False:
        return None
    spec = {"sharp": False, "creases": False, "angle": None, "edges": [], "polylines": [], "space": "local"}
    if guides is True:
        spec["sharp"] = True
        spec["creases"] = True
        return spec
    if isinstance(guides, dict):
        block = _keys(guides, "flow.guides", _GUIDE_KEYS)
        if "sharp" in block:
            spec["sharp"] = _bool(block["sharp"], "flow.guides.sharp")
        if "creases" in block:
            spec["creases"] = _bool(block["creases"], "flow.guides.creases")
        if "angle" in block:
            spec["angle"] = _number(block["angle"], "flow.guides.angle", low=0.0, high=180.0)
        if "space" in block:
            space = block["space"]
            if space not in _GUIDE_SPACES:
                _fail(
                    "INVALID_PARAM",
                    "flow.guides.space must be local or world.",
                    "flow.guides.space",
                    {"valid_values": list(_GUIDE_SPACES)},
                )
            spec["space"] = space
        if "edges" in block:
            raw = block["edges"]
            if not isinstance(raw, (list, tuple)):
                _fail("INVALID_PARAM", "flow.guides.edges must be a list of [i, j] pairs.", "flow.guides.edges", {})
            spec["edges"] = [_guide_edge(item, f"flow.guides.edges[{index}]") for index, item in enumerate(raw)]
        if "polylines" in block:
            raw = block["polylines"]
            if not isinstance(raw, (list, tuple)):
                _fail("INVALID_PARAM", "flow.guides.polylines must be a list of polylines.", "flow.guides.polylines", {})
            spec["polylines"] = [
                _guide_polyline(item, f"flow.guides.polylines[{index}]") for index, item in enumerate(raw)
            ]
        if not (spec["sharp"] or spec["creases"] or spec["edges"] or spec["polylines"] or spec["angle"] is not None):
            _fail(
                "INVALID_PARAM",
                "flow.guides needs sharp, creases, edges, polylines, or angle.",
                "flow.guides",
                {"valid_keys": list(_GUIDE_KEYS)},
            )
        if spec["angle"] is not None and not (spec["sharp"] or spec["creases"]):
            spec["sharp"] = True
            spec["creases"] = True
        return spec
    if isinstance(guides, (list, tuple)):
        if not guides:
            _fail("INVALID_PARAM", "flow.guides list must not be empty.", "flow.guides", {})
        for index, item in enumerate(guides):
            path = f"flow.guides[{index}]"
            if isinstance(item, (list, tuple)) and len(item) == 2 and all(
                isinstance(v, int) and not isinstance(v, bool) for v in item
            ):
                spec["edges"].append(_guide_edge(item, path))
            elif isinstance(item, (list, tuple)):
                spec["polylines"].append(_guide_polyline(item, path))
            elif isinstance(item, dict):
                nested = _parse_guides(item)
                if nested is None:
                    continue
                spec["sharp"] = spec["sharp"] or nested["sharp"]
                spec["creases"] = spec["creases"] or nested["creases"]
                if nested["angle"] is not None:
                    spec["angle"] = nested["angle"]
                spec["edges"].extend(nested["edges"])
                spec["polylines"].extend(nested["polylines"])
                if nested.get("space") == "world":
                    spec["space"] = "world"
            else:
                _fail(
                    "INVALID_PARAM",
                    "flow.guides entries must be [i, j] edges, polylines, or guide objects.",
                    path,
                    {},
                )
        return spec
    _fail(
        "INVALID_PARAM",
        "flow.guides must be a boolean, a guide object, or a list of edges and polylines.",
        "flow.guides",
        {},
    )


def _region_density(obj, regions: list) -> np.ndarray:
    from ..sculpt.mesh import from_object
    from ..sculpt.regions import InputError, evaluate

    mesh = from_object(obj)
    diagonal = float(mesh.diagonal_m)
    values = np.ones(mesh.vertex_count, dtype=np.float64)
    for index, item in enumerate(regions):
        path = f"density.regions[{index}]"
        if not isinstance(item, dict):
            _fail("INVALID_PARAM", "A density region must be an object.", path, {})
        unknown = sorted(set(item) - {"region", "scale"})
        if unknown:
            _fail(
                "INVALID_PARAM",
                f"Unknown key {unknown[0]!r}. Valid keys: ['region', 'scale'].",
                f"{path}.{unknown[0]}",
                {"valid_keys": ["region", "scale"]},
            )
        if "region" not in item or "scale" not in item:
            _fail("INVALID_PARAM", "A density region needs region and scale.", path, {})
        scale = _number(item["scale"], f"{path}.scale")
        if scale <= 0.0:
            _fail("INVALID_PARAM", f"{path}.scale must be > 0.", f"{path}.scale", {})
        try:
            weights = evaluate(item["region"], mesh, obj, diagonal, f"{path}.region")
        except InputError as exc:
            _fail(exc.code, exc.message, exc.path, exc.details)
        weights = np.clip(np.asarray(weights, dtype=np.float64), 0.0, 1.0)
        if not np.any(weights > 0.0):
            _fail(
                "INVALID_PARAM",
                "density region matches no vertices.",
                f"{path}.region",
                {},
            )
        values = (1.0 - weights) * values + weights * scale
    return values


def _write_density(mesh, values: np.ndarray) -> str:
    existing = mesh.attributes.get(_DENSITY_NAME)
    if existing is not None:
        mesh.attributes.remove(existing)
    attr = mesh.attributes.new(name=_DENSITY_NAME, type="FLOAT", domain="POINT")
    attr.data.foreach_set("value", np.ascontiguousarray(values, dtype=np.float32))
    return _DENSITY_NAME


def _default_repair() -> list:
    return [dict(step) for step in _PREP_STEPS]


def _run_repair(worker, obj, steps, seed, request_id, warnings: list) -> dict:
    from .repair import RepairError, repair

    try:
        report = repair(
            worker,
            object=obj.name,
            pipeline=steps,
            dry_run=False,
            checkpoint=False,
            request_id=request_id,
            seed=seed,
        )
    except RepairError as exc:
        report = exc.as_dict(request_id)
    except Exception as exc:
        warnings.append({
            "code": "PREP_FALLBACK",
            "message": (
                f"mesh repair could not run ({exc}). The copy was left as duplicated. "
                "QuadriFlow still runs when that copy is a closed manifold."
            ),
            "path": "prep.repair",
        })
        return {"ok": False, "fallback": True}
    if not isinstance(report, dict):
        warnings.append({
            "code": "PREP_FALLBACK",
            "message": "mesh repair returned nothing. The copy was left as duplicated.",
            "path": "prep.repair",
        })
        return {"ok": False, "fallback": True}
    if report.get("ok") is False:
        error = report.get("error") if isinstance(report.get("error"), dict) else {}
        code = error.get("code")
        if code == "INVALID_PARAM":
            _fail(code, error.get("message", "repair rejected the prep steps."), error.get("path", "prep.repair"), error.get("details") or {})
        if code == "INVALID_MESH":
            _fail("SOURCE_NOT_CLEAN", error.get("message", "The copy is not a usable mesh."), "prep.repair", error.get("details") or {})
        warnings.append({
            "code": "PREP_FALLBACK",
            "message": (
                f"mesh repair did not finish ({code or 'error'}: {error.get('message', '')}). "
                "The copy was left as duplicated. QuadriFlow still runs when that copy is a closed manifold."
            ),
            "path": "prep.repair",
        })
        return {"ok": False, "fallback": True, "error": error}
    return report


def _presmooth(obj, iterations: int, warnings: list) -> dict:
    if iterations == 0:
        return {"applied": False, "iterations": 0}
    import bmesh

    try:
        bm = bmesh.new()
        try:
            bm.from_mesh(obj.data)
            for _ in range(iterations):
                bmesh.ops.smooth_vert(bm, verts=list(bm.verts), factor=0.5)
            bm.to_mesh(obj.data)
        finally:
            bm.free()
        obj.data.update()
    except Exception as exc:
        warnings.append({
            "code": "PREP_FALLBACK",
            "message": f"presmooth could not run ({exc}). The copy was left unsmoothed.",
            "path": "prep.presmooth",
        })
        return {"applied": False, "iterations": iterations, "fallback": True}
    return {"applied": True, "iterations": iterations}


def _presimplify(obj, target_faces: int, explicit, warnings: list) -> dict:
    from ..optimize import decimate_mesh

    tris = _triangle_count(obj.data)
    if explicit is None:
        cap = _PRESIMPLIFY_TRIS_PER_FACE * int(target_faces)
        reason = (
            f"{tris} triangles is not above {_PRESIMPLIFY_TRIS_PER_FACE} per requested face ({cap})."
        )
    else:
        cap = int(explicit)
        reason = f"{tris} triangles is not above presimplify_tris {cap}."
    if tris <= cap:
        return {"applied": False, "triangles_before": tris, "cap": cap, "reason": reason}
    try:
        result = decimate_mesh(obj, target_triangles=cap, preserve_uvs=False)
    except Exception as exc:
        warnings.append({
            "code": "PREP_FALLBACK",
            "message": (
                f"presimplify could not run ({exc}). QuadriFlow will use the denser copy."
            ),
            "path": "prep.presimplify_tris",
        })
        return {"applied": False, "triangles_before": tris, "cap": cap, "fallback": True}
    return {
        "applied": True,
        "triangles_before": tris,
        "triangles_after": int(result["after_triangles"]),
        "cap": cap,
        "faces_after": len(obj.data.polygons),
    }


def _adaptive_report(requested: float) -> dict:
    from ..remesh import quadriflow_has_property

    if requested <= 0.0:
        return {"requested": float(requested), "applied": False, "status": "off"}
    if not quadriflow_has_property("use_mesh_curvature"):
        return {
            "requested": float(requested),
            "applied": False,
            "status": "unsupported",
            "reason": _ADAPTIVE_UNSUPPORTED,
        }
    return {
        "requested": float(requested),
        "applied": True,
        "status": "use_mesh_curvature",
        "reason": (
            "The operator exposes a boolean, so adaptive > 0 enables use_mesh_curvature. "
            "It does not take the numeric scale."
        ),
    }


def _vertex_positions(obj) -> np.ndarray:
    mesh = obj.data
    count = len(mesh.vertices)
    co = np.empty(count * 3, dtype=np.float32)
    if count:
        mesh.vertices.foreach_get("co", co)
    return co


def _write_positions(obj, co: np.ndarray) -> None:
    mesh = obj.data
    mesh.vertices.foreach_set("co", np.ascontiguousarray(co, dtype=np.float32).ravel())
    mesh.update()


def _snap_to_source(result, source_name: str) -> None:
    """Project result vertices onto the source along their normals.

    The face and edge graph stays. Nearest-surface shrinkwrap can slide a
    vertex sideways onto another part of the source, which keeps Hausdorff
    small while stretching the short edges a density field just made. A hit
    along the normal leaves that tangential spacing alone. A ray that misses
    falls back to the nearest surface point for that vertex.
    """
    import blinder
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    source = blinder.data.objects[source_name]
    if source.type != "MESH":
        raise RuntimeError(f"post-remesh snap source {source_name!r} is not a mesh")
    faces = len(result.data.polygons)
    verts = len(result.data.vertices)
    src_mesh = source.data
    src_world = source.matrix_world
    coords = [src_world @ Vector(vert.co) for vert in src_mesh.vertices]
    polygons = [tuple(poly.vertices) for poly in src_mesh.polygons]
    if not coords or not polygons:
        raise RuntimeError("post-remesh snap source has no surface")
    tree = BVHTree.FromPolygons(coords, polygons)
    span = max(coords, key=lambda item: item.length).length
    limit = max(span * 4.0, 1.0)
    result_world = result.matrix_world
    # Inverse-transpose takes a non-uniform object scale into the normal.
    normal_world = result_world.to_3x3().inverted().transposed()
    inverse = result_world.inverted()
    mesh = result.data
    mesh.update()
    epsilon = 1e-5
    flat = np.empty(verts * 3, dtype=np.float64)
    for index, vert in enumerate(mesh.vertices):
        origin = result_world @ vert.co
        direction = normal_world @ vert.normal
        hit = None
        best = None
        if direction.length > 1e-12:
            direction.normalize()
            for sense in (direction, -direction):
                start = origin - sense * epsilon
                location, _normal, _index, _distance = tree.ray_cast(start, sense, limit)
                if location is None:
                    continue
                travel = (location - origin).length
                if best is None or travel < best:
                    best = travel
                    hit = location
        if hit is None:
            location, _normal, _index, _distance = tree.find_nearest(origin)
            if location is None:
                raise RuntimeError("post-remesh snap found no point on the source")
            hit = location
        local = inverse @ hit
        flat[index * 3:index * 3 + 3] = (local.x, local.y, local.z)
    mesh.vertices.foreach_set("co", np.ascontiguousarray(flat, dtype=np.float32))
    mesh.update()
    if len(mesh.polygons) != faces or len(mesh.vertices) != verts:
        raise RuntimeError("post-remesh snap changed the vertex or face count")


def _closer(candidate: float | None, other: float | None) -> bool:
    """True when candidate is a measured distance and strictly under other."""
    if candidate is None:
        return False
    if other is None:
        return True
    return candidate < other


def _error_block(distance: dict, hausdorff_m: float | None) -> dict:
    """max, p95, p99, and the point where the max was measured."""
    source_to_result = distance.get("a_to_b") or {}
    result_to_source = distance.get("b_to_a") or {}
    worst = distance.get("worst") or []
    top = worst[0] if worst else None
    side = None
    if isinstance(top, dict):
        side = {"a": "source", "b": "result"}.get(top.get("side"))
    owner = source_to_result if side == "source" else result_to_source

    def _tail(block: dict) -> dict:
        return {
            "max_m": block.get("max"),
            "p95_m": block.get("p95"),
            "p99_m": block.get("p99"),
        }

    return {
        "max_m": hausdorff_m,
        "p95_m": owner.get("p95"),
        "p99_m": owner.get("p99"),
        "max_location_m": list(top["point"]) if isinstance(top, dict) and isinstance(top.get("point"), list) else None,
        "max_on": side,
        "source_to_result": _tail(source_to_result),
        "result_to_source": _tail(result_to_source),
    }


def _measure(source_name: str, result_name: str, radius: float, limit: float | None = None) -> dict:
    from .compare import compare

    topo = _topology_by_name(result_name)
    report = compare(source_name, result_name, metrics=["hausdorff", "volume"])
    misses = []
    hausdorff_m = None
    hausdorff_rel_diagonal = None
    volume_delta_pct = None
    distance = None
    if not isinstance(report, dict) or report.get("ok") is False:
        error = report.get("error") if isinstance(report, dict) else {}
        misses.append("hausdorff")
        compare_error = error
    else:
        compare_error = None
        distance = (report.get("stats") or {}).get("distance") or {}
        volume = (report.get("stats") or {}).get("volume") or {}
        if "hausdorff_m" not in distance:
            misses.append("hausdorff")
        else:
            hausdorff_m = float(distance["hausdorff_m"])
            hausdorff_rel_diagonal = float(distance.get("hausdorff_rel") or 0.0)
        if volume:
            volume_delta_pct = float(volume.get("delta_pct") or 0.0)
    if limit is None:
        limit = _hausdorff_limit(radius)
    if hausdorff_m is None or hausdorff_m >= limit:
        if "hausdorff" not in misses:
            misses.append("hausdorff")
    if topo["quad_frac"] < _QUAD_FRAC_MIN:
        misses.append("quad_frac")
    if not topo["closed_manifold"]:
        misses.append("manifold")
    if topo["poles_per_1k_faces"] >= _POLES_PER_1K_MAX:
        misses.append("poles_per_1k")
    return {
        "topology": topo,
        "hausdorff_m": hausdorff_m,
        "hausdorff_limit_m": float(limit),
        "hausdorff_rel_diagonal": hausdorff_rel_diagonal,
        "volume_delta_pct": volume_delta_pct,
        "misses": misses,
        "compare_error": compare_error,
        "error": _error_block(distance, hausdorff_m) if isinstance(distance, dict) else None,
    }


def _topology_by_name(name: str) -> dict:
    import blinder

    return _topology(blinder.data.objects[name])


def _attempt_record(target_faces: int, measured: dict) -> dict:
    topo = measured["topology"]
    record = {
        "target_faces": int(target_faces),
        "faces": topo["faces"],
        "quads": topo["quads"],
        "quad_frac": topo["quad_frac"],
        "poles_per_1k_faces": topo["poles_per_1k_faces"],
        "manifold": topo["closed_manifold"],
        "hausdorff_m": measured["hausdorff_m"],
        "hausdorff_limit_m": measured["hausdorff_limit_m"],
        "hausdorff_rel_diagonal": measured["hausdorff_rel_diagonal"],
        "volume_delta_pct": measured["volume_delta_pct"],
        "misses": list(measured["misses"]),
        "snapped": bool(measured.get("snapped")),
        "snap_hausdorff_m": measured.get("snap_hausdorff_m"),
        "raw_hausdorff_m": measured.get("raw_hausdorff_m"),
        "error": measured.get("error"),
    }
    if measured["compare_error"]:
        record["compare_error"] = measured["compare_error"]
    return record


def _under(prefix: str, path: str | None) -> str:
    text = path or prefix
    if text == prefix or text.startswith(prefix + "."):
        return text
    return f"{prefix}.{text}"


def _world_bbox_diagonal(obj) -> float:
    """World-space bounding-box diagonal, the length the bake cage measures."""
    mesh = obj.data
    count = len(mesh.vertices)
    if count == 0:
        return 0.0
    co = np.empty((count, 3), dtype=np.float64)
    mesh.vertices.foreach_get("co", co.ravel())
    hom = np.ones((count, 4), dtype=np.float64)
    hom[:, :3] = co.reshape(-1, 3)
    matrix = np.array(obj.matrix_world, dtype=np.float64)
    world = (hom @ matrix.T)[:, :3]
    extent = world.max(axis=0) - world.min(axis=0)
    return float(np.linalg.norm(extent))


def _parse_uv(uv):
    """``None`` when unwrap is off. Otherwise the kwargs for ``uv_pipeline``."""
    if uv is None or uv is False:
        return None
    if not isinstance(uv, dict):
        _fail(
            "INVALID_PARAM",
            "uv must be false or a blinder_uv_pipeline object.",
            "uv",
            {"valid_keys": list(_UV_KEYS)},
        )
    unknown = sorted(set(uv) - set(_UV_KEYS))
    if unknown:
        _fail(
            "INVALID_PARAM",
            f"Unknown key {unknown[0]!r}. Valid keys: {list(_UV_KEYS)}.",
            f"uv.{unknown[0]}",
            {"valid_keys": list(_UV_KEYS), "unknown": unknown},
        )
    return dict(uv)


def _bake_int(value, path: str, low: int) -> int:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value < low:
        _fail("INVALID_PARAM", f"{path} must be an integer >= {low}.", path, {})
    return int(value)


def _resolution_pair(value) -> tuple[int, int]:
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return (
            _bake_int(value[0], "bake.resolution[0]", 4),
            _bake_int(value[1], "bake.resolution[1]", 4),
        )
    if isinstance(value, (list, tuple)):
        _fail("INVALID_PARAM", "bake.resolution must be a number or [width, height].", "bake.resolution", {})
    side = _bake_int(value, "bake.resolution", 4)
    return side, side


def _bake_supported_maps() -> list[str]:
    return list(_BAKE_MAP_TO_TRANSFER) + list(_BAKE_PBR_MAPS)


def _parse_bake(bake):
    """``None`` when bake is off. Otherwise the bake arguments, minus the cage size."""
    if bake is None or bake is False:
        return None
    if not isinstance(bake, dict):
        _fail(
            "INVALID_PARAM",
            "bake must be false or an object.",
            "bake",
            {"valid_keys": list(_BAKE_KEYS)},
        )
    block = _keys(bake, "bake", _BAKE_KEYS)
    if "maps" not in block:
        _fail("INVALID_PARAM", "bake.maps is required.", "bake.maps", {"required": ["maps"]})
    maps = block["maps"]
    supported = _bake_supported_maps()
    if not isinstance(maps, list) or not maps:
        _fail(
            "INVALID_PARAM",
            f"bake.maps must list one or more of {supported}.",
            "bake.maps",
            {"valid": supported},
        )
    chosen: list[str] = []
    for item in maps:
        if not isinstance(item, str) or item not in supported:
            _fail(
                "INVALID_PARAM",
                f"Bake map {item!r} is not a supported retopo bake map. Supported maps: {supported}.",
                "bake.maps",
                {"valid": supported},
            )
        if item not in chosen:
            chosen.append(item)
    if "resolution" not in block:
        _fail("INVALID_PARAM", "bake.resolution is required.", "bake.resolution", {"required": ["resolution"]})
    width, height = _resolution_pair(block["resolution"])
    if "output_dir" not in block:
        _fail("INVALID_PARAM", "bake.output_dir is required.", "bake.output_dir", {"required": ["output_dir"]})
    output_dir = block["output_dir"]
    if not isinstance(output_dir, str) or not output_dir.strip():
        _fail("INVALID_PARAM", "bake.output_dir must be a non-empty directory path.", "bake.output_dir", {})
    image_format = block.get("format", "png")
    if image_format != "png":
        _fail(
            "INVALID_PARAM",
            "bake.format must be png. blinder_sculpt_transfer bake writes PNG.",
            "bake.format",
            {"valid": ["png"]},
        )
    green = block.get("normal_green", "+y")
    if green not in ("+y", "-y"):
        _fail(
            "INVALID_PARAM",
            "bake.normal_green must be +y or -y.",
            "bake.normal_green",
            {"valid": ["+y", "-y"]},
        )
    samples = 16
    if "samples" in block:
        samples = _bake_int(block["samples"], "bake.samples", 1)
    margin = 8
    if "margin_px" in block:
        margin = _bake_int(block["margin_px"], "bake.margin_px", 0)
    cage = None
    if "cage" in block:
        cage_block = _keys(block["cage"], "bake.cage", _BAKE_CAGE_KEYS)
        if not cage_block:
            _fail(
                "INVALID_PARAM",
                "bake.cage needs extrusion, max_ray_distance, or both. Omit cage to use the diagonal defaults.",
                "bake.cage",
                {"valid_keys": list(_BAKE_CAGE_KEYS)},
            )
        cage = {}
        if "extrusion" in cage_block:
            cage["extrusion"] = _number(cage_block["extrusion"], "bake.cage.extrusion", low=0.0)
        if "max_ray_distance" in cage_block:
            cage["max_ray_distance"] = _number(
                cage_block["max_ray_distance"], "bake.cage.max_ray_distance", low=0.0
            )
    pack = None
    if "pack" in block:
        pack = block["pack"]
        if not isinstance(pack, str) or pack not in _BAKE_PACKS:
            _fail(
                "INVALID_PARAM",
                f"bake.pack must be one of {list(_BAKE_PACKS)}, got {pack!r}.",
                "bake.pack",
                {"valid": list(_BAKE_PACKS)},
            )
    transfer_maps = [_BAKE_MAP_TO_TRANSFER[name] for name in chosen if name in _BAKE_MAP_TO_TRANSFER]
    pbr_maps = [name for name in chosen if name in _BAKE_PBR_MAPS]
    return {
        "maps": chosen,
        "transfer_maps": transfer_maps,
        "pbr_maps": pbr_maps,
        "pack": pack,
        "width": width,
        "height": height,
        "output_dir": output_dir,
        "samples": samples,
        "margin": margin,
        "normal_convention": "OPENGL" if green == "+y" else "DIRECTX",
        "cage": cage,
    }


def _take_error(payload: dict, prefix: str) -> RetopoError:
    err = payload.get("error") if isinstance(payload, dict) else None
    if not isinstance(err, dict):
        err = {}
    details = dict(err.get("details") or {})
    details["kept_object"] = False
    return RetopoError(
        str(err.get("code") or "BAKE_FAILED"),
        str(err.get("message") or "The step failed."),
        _under(prefix, err.get("path") if isinstance(err.get("path"), str) else None),
        details,
    )


def _merge_warnings(warnings: list, items, prefix: str) -> None:
    if not isinstance(items, list):
        return
    for item in items:
        if not isinstance(item, dict):
            continue
        warning = dict(item)
        path = warning.get("path")
        warning["path"] = _under(prefix, path if isinstance(path, str) else None)
        warnings.append(warning)


def _apply_uv(obj, uv_spec: dict, request_id, warnings: list) -> dict:
    from .uvpipe import uv_pipeline

    try:
        report = uv_pipeline(object=obj.name, request_id=request_id, **uv_spec)
    except Exception as exc:
        raise RetopoError("UV_UNWRAP_FAILED", str(exc), "uv", {"kept_object": False}) from exc
    if not isinstance(report, dict) or report.get("ok") is not True:
        code = "UV_UNWRAP_FAILED"
        if isinstance(report, dict) and isinstance(report.get("error"), dict):
            found = report["error"].get("code")
            if isinstance(found, str) and found:
                code = found
        failure = _take_error(report if isinstance(report, dict) else {}, "uv")
        raise RetopoError(code, failure.message, failure.path, failure.details)
    _merge_warnings(warnings, report.get("warnings"), "uv")
    block = report.get("uv")
    if not isinstance(block, dict):
        raise RetopoError(
            "UV_UNWRAP_FAILED",
            "blinder_uv_pipeline did not return a uv report.",
            "uv",
            {"kept_object": False},
        )
    layer = report.get("layer")
    if isinstance(layer, str) and layer:
        block = dict(block)
        block["active"] = layer
    return block


def _cage_distances(obj, cage: dict | None) -> dict:
    diagonal = _world_bbox_diagonal(obj)
    if not math.isfinite(diagonal) or diagonal <= 0.0:
        diagonal = 1e-4
    extrusion_default = cage is None or "extrusion" not in cage
    ray_default = cage is None or "max_ray_distance" not in cage
    extrusion = diagonal * _CAGE_EXTRUSION_OF_DIAGONAL if extrusion_default else float(cage["extrusion"])
    ray = diagonal * _CAGE_RAY_OF_DIAGONAL if ray_default else float(cage["max_ray_distance"])
    return {
        "extrusion_m": float(extrusion),
        "max_ray_distance_m": float(ray),
        "bbox_diagonal_m": float(diagonal),
        "extrusion_default": extrusion_default,
        "ray_default": ray_default,
    }


def _pbr_bake_maps(bake_spec: dict) -> list[str]:
    """PBR maps to bake, plus ORM channels that pack needs and the request omitted."""
    maps = list(bake_spec.get("pbr_maps") or [])
    if bake_spec.get("pack"):
        for channel in _BAKE_PACK_CHANNELS:
            if channel not in maps:
                maps.append(channel)
    return maps


def _map_entry(name: str, info: dict) -> dict:
    path = info.get("filepath") or info.get("path")
    width = info.get("width", info.get("w"))
    height = info.get("height", info.get("h"))
    if not isinstance(path, str) or not path or width is None or height is None:
        raise RetopoError(
            "BAKE_FAILED",
            f"Bake did not write {name}.",
            "bake.maps",
            {"map": name, "kept_object": False},
        )
    return {
        "name": name,
        "path": path,
        "w": int(width),
        "h": int(height),
    }


def _apply_bake(low, source_name: str, bake_spec: dict, request_id, uv_block: dict | None, warnings: list) -> dict:
    from ..sculpt.transfer import transfer

    distances = _cage_distances(low, bake_spec["cage"])
    uv_layer = None
    if isinstance(uv_block, dict):
        layer = uv_block.get("active")
        if isinstance(layer, str) and layer:
            uv_layer = layer
    written: dict[str, dict] = {}
    cage_report = None
    transfer_maps = list(bake_spec.get("transfer_maps") or [])
    if transfer_maps:
        try:
            baked = transfer(
                object=low.name,
                action="bake",
                source=source_name,
                maps=transfer_maps,
                output_dir=bake_spec["output_dir"],
                width=bake_spec["width"],
                height=bake_spec["height"],
                samples=bake_spec["samples"],
                margin=bake_spec["margin"],
                cage_extrusion=distances["extrusion_m"],
                max_ray_distance=distances["max_ray_distance_m"],
                uv_layer=uv_layer,
                normal_convention=bake_spec["normal_convention"],
                request_id=request_id,
            )
        except Exception as exc:
            raise RetopoError("BAKE_FAILED", str(exc), "bake", {"kept_object": False}) from exc
        if not isinstance(baked, dict) or baked.get("ok") is not True:
            failure = _take_error(baked if isinstance(baked, dict) else {}, "bake")
            raise failure
        _merge_warnings(warnings, baked.get("warnings"), "bake")
        transfer_written = baked.get("maps") if isinstance(baked.get("maps"), dict) else {}
        for spec_name, transfer_name in zip(
            [name for name in bake_spec["maps"] if name in _BAKE_MAP_TO_TRANSFER],
            transfer_maps,
        ):
            info = transfer_written.get(transfer_name)
            if not isinstance(info, dict) or not isinstance(info.get("filepath"), str) or not info["filepath"]:
                raise RetopoError(
                    "BAKE_FAILED",
                    f"Bake did not write {spec_name}.",
                    "bake.maps",
                    {"map": spec_name, "kept_object": False},
                )
            written[spec_name] = info
        found_cage = baked.get("cage")
        if isinstance(found_cage, dict):
            cage_report = found_cage

    pbr_maps = _pbr_bake_maps(bake_spec)
    packed_info = None
    if pbr_maps:
        from ..bake import bake_pbr

        kwargs = {
            "maps": pbr_maps,
            "width": bake_spec["width"],
            "height": bake_spec["height"],
            "samples": bake_spec["samples"],
            "margin": bake_spec["margin"],
            "source_objects": [source_name],
            "cage_extrusion": distances["extrusion_m"],
            "max_ray_distance": distances["max_ray_distance_m"],
            "normal_convention": bake_spec["normal_convention"],
            "prefix": f"{low.name}_pbr" if transfer_maps else low.name,
        }
        if uv_layer is not None:
            kwargs["uv_layer"] = uv_layer
        if bake_spec.get("pack"):
            kwargs["pack"] = bake_spec["pack"]
        try:
            baked_pbr = bake_pbr(low.name, bake_spec["output_dir"], **kwargs)
        except Exception as exc:
            raise RetopoError("BAKE_FAILED", str(exc), "bake", {"kept_object": False}) from exc
        if not isinstance(baked_pbr, dict):
            raise RetopoError("BAKE_FAILED", "bake_pbr did not return a report.", "bake", {"kept_object": False})
        pbr_written = baked_pbr.get("maps") if isinstance(baked_pbr.get("maps"), dict) else {}
        for name in pbr_maps:
            info = pbr_written.get(name)
            if not isinstance(info, dict):
                raise RetopoError(
                    "BAKE_FAILED",
                    f"Bake did not write {name}.",
                    "bake.maps",
                    {"map": name, "kept_object": False},
                )
            # Keep the transfer AO path when the caller asked for ao.
            if name not in written:
                written[name] = info
        packed_info = baked_pbr.get("packed") or baked_pbr.get("orm")
        if cage_report is None and isinstance(baked_pbr.get("cage"), dict):
            cage_report = baked_pbr.get("cage")

    maps_out = []
    reported = list(bake_spec["maps"])
    for name in pbr_maps:
        if name not in reported:
            reported.append(name)
    for spec_name in reported:
        info = written.get(spec_name)
        if not isinstance(info, dict):
            raise RetopoError(
                "BAKE_FAILED",
                f"Bake did not write {spec_name}.",
                "bake.maps",
                {"map": spec_name, "kept_object": False},
            )
        maps_out.append(_map_entry(spec_name, info))
    report = {
        "maps": maps_out,
        "margin_px": int(bake_spec["margin"]),
        "cage": distances,
    }
    if isinstance(cage_report, dict):
        report["baked_cage"] = cage_report
    if bake_spec.get("pack"):
        report["pack"] = bake_spec["pack"]
        if isinstance(packed_info, dict):
            report["packed"] = packed_info
            if bake_spec["pack"] == "orm":
                report["orm"] = packed_info
    return report


def _parse_transfer_normals(value) -> bool:
    if value is None or value is False:
        return False
    return _bool(value, "transfer_normals")


def _apply_transfer_normals(result, source) -> dict:
    from .normal_transfer import NormalTransferError, transfer_custom_normals

    try:
        return transfer_custom_normals(result, source)
    except NormalTransferError as exc:
        raise RetopoError("TRANSFER_NORMALS_FAILED", str(exc), "transfer_normals", {}) from exc


def _attach_baked_normal(result, bake_block: dict) -> None:
    from .normal_transfer import NormalTransferError, assign_baked_normal

    for item in bake_block.get("maps") or []:
        if item.get("name") != "normal_tangent":
            continue
        path = item.get("path")
        if not isinstance(path, str) or not path:
            continue
        try:
            assign_baked_normal(result, path)
        except NormalTransferError as exc:
            raise RetopoError("TRANSFER_NORMALS_FAILED", str(exc), "bake.maps", {"map": "normal_tangent"}) from exc
        bake_block["normal_map"] = path
        return


def _parse_focus(focus):
    """``None`` when omitted. Otherwise ``{masks, levels}``. Levels are 1 or 2."""
    if focus is None:
        return None
    if not isinstance(focus, dict):
        _fail("INVALID_PARAM", "focus must be an object.", "focus", {"valid_keys": ["masks", "levels"]})
    unknown = sorted(set(focus) - {"masks", "levels"})
    if unknown:
        _fail("INVALID_PARAM", f"Unknown key {unknown[0]!r}.", f"focus.{unknown[0]}", {})
    levels = focus.get("levels", 1)
    if isinstance(levels, float) and levels.is_integer():
        levels = int(levels)
    if isinstance(levels, bool) or not isinstance(levels, int) or levels not in (1, 2):
        _fail("INVALID_PARAM", "focus.levels must be 1 or 2.", "focus.levels", {})
    masks = focus.get("masks", [])
    if not isinstance(masks, list) or any(not isinstance(name, str) or not name for name in masks):
        _fail("INVALID_PARAM", "focus.masks must be a list of mask or vertex-group names.", "focus.masks", {})
    return {"masks": list(masks), "levels": int(levels)}


def _require_focus_masks(source, names: list[str]) -> None:
    from ..sculpt.fields import attribute_name

    missing = []
    for name in names:
        group = source.vertex_groups.get(name) if getattr(source, "vertex_groups", None) else None
        attribute = attribute_name(name)
        attr = source.data.attributes.get(attribute)
        if group is None and attr is None:
            missing.append(name)
    if missing:
        _fail(
            "FOCUS_NOT_FOUND",
            f"No vertex group or sculpt mask named {missing[0]!r} on {source.name}.",
            "focus.masks",
            {"missing": missing},
        )


def _keep_focus(before: dict, after: dict) -> bool:
    """Keep a refinement that stays quads and manifold and is closer, or that clears a miss."""
    if "manifold" in after["misses"] or "quad_frac" in after["misses"]:
        return False
    if "poles_per_1k" in after["misses"] and "poles_per_1k" not in before["misses"]:
        return False
    if _closer(after["hausdorff_m"], before["hausdorff_m"]):
        return True
    return (not after["misses"]) and bool(before["misses"])


def _restore_mesh(obj, backup) -> None:
    import blinder

    current = obj.data
    obj.data = backup
    blinder.data.meshes.remove(current)


def _focus_region(attempt, source_obj, spec: dict | None, radius: float) -> tuple[list[int], str]:
    from .focus_refine import mask_face_indices, worst_face_indices

    if spec is not None and spec["masks"]:
        missing, indices = mask_face_indices(attempt, source_obj, spec["masks"])
        if missing:
            _fail(
                "FOCUS_NOT_FOUND",
                f"No vertex group or sculpt mask named {missing[0]!r} on {source_obj.name}.",
                "focus.masks",
                {"missing": missing},
            )
        if not indices:
            _fail(
                "FOCUS_EMPTY",
                "focus.masks did not select any quad on the retopo mesh.",
                "focus.masks",
                {"masks": list(spec["masks"])},
            )
        return indices, "mask"
    return worst_face_indices(attempt, source_obj, radius=radius), "worst"


def _apply_focus(attempt, source_obj, measured: dict, spec: dict | None, radius: float, warnings: list, limit: float | None = None) -> tuple[dict, dict]:
    """Refine, then keep the result only when it is closer or it clears a miss."""
    import blinder
    from .focus_refine import FocusRefineError, refine_mesh

    topology_miss = [name for name in ("quad_frac", "manifold", "poles_per_1k") if name in measured["misses"]]
    if spec is None and (not measured["misses"] or topology_miss):
        reason = "gate passed" if not measured["misses"] else "topology gate missed"
        return measured, {"applied": False, "reason": reason}
    levels = 1 if spec is None else spec["levels"]
    try:
        indices, kind = _focus_region(attempt, source_obj, spec, radius)
    except RetopoError:
        raise
    except Exception as exc:
        warnings.append({
            "code": "FOCUS_FAILED",
            "message": f"Focus region could not be chosen ({exc}). The remesh was kept.",
            "path": "focus",
        })
        return measured, {"applied": False, "reason": "region failed"}
    if not indices:
        return measured, {"applied": False, "reason": "empty region", "kind": kind}
    backup = attempt.data.copy()
    try:
        info = refine_mesh(attempt, indices, levels=levels, source=source_obj)
    except (FocusRefineError, Exception) as exc:
        if attempt.data is not backup:
            _restore_mesh(attempt, backup)
        else:
            blinder.data.meshes.remove(backup)
        warnings.append({
            "code": "FOCUS_FAILED",
            "message": f"Focus refinement was reverted ({exc}).",
            "path": "focus",
        })
        return measured, {"applied": False, "reason": str(exc), "kind": kind}
    updated = _measure(source_obj.name, attempt.name, radius, limit)
    updated["snapped"] = measured.get("snapped")
    updated["snap_hausdorff_m"] = measured.get("snap_hausdorff_m")
    updated["raw_hausdorff_m"] = measured.get("raw_hausdorff_m")
    if _keep_focus(measured, updated):
        blinder.data.meshes.remove(backup)
        report = {
            "applied": True,
            "kind": kind,
            "levels": levels,
            "pattern": info.get("pattern"),
            "region_faces": info.get("region_faces"),
            "new_vertices": info.get("new_vertices"),
            "faces": info.get("faces"),
        }
        return updated, report
    _restore_mesh(attempt, backup)
    return measured, {
        "applied": False,
        "reason": "kept the closer mesh",
        "kind": kind,
        "levels": levels,
        "reverted": True,
    }


def _gate_message(attempts: list) -> str:
    last = attempts[-1]
    hausdorff = last["hausdorff_m"]
    hausdorff_text = "unavailable" if hausdorff is None else f"{hausdorff:.6g}"
    return (
        f"Quality gate missed after {len(attempts)} attempt(s). "
        f"quad_frac {last['quad_frac']:.4f} (min {_QUAD_FRAC_MIN}), "
        f"hausdorff_m {hausdorff_text} (limit {last['hausdorff_limit_m']:.6g}), "
        f"manifold {last['manifold']}, "
        f"poles_per_1k {last['poles_per_1k_faces']:.2f} (max {_POLES_PER_1K_MAX})."
    )


def _parse_weft_options(sharp_edges, sharp_angle, min_crease, symmetry, quad_cleanup, planar_simplify, planar_angle_deg, planar_min_quads):
    if symmetry is None:
        symmetry = "auto"
    if symmetry not in _SYMMETRY_MODES:
        _fail(
            "INVALID_PARAM",
            f"symmetry must be one of {list(_SYMMETRY_MODES)}.",
            "symmetry",
            {"valid_values": list(_SYMMETRY_MODES)},
        )
    if planar_simplify is None:
        planar_simplify = "off"
    if planar_simplify not in _PLANAR_MODES:
        _fail(
            "INVALID_PARAM",
            f"planar_simplify must be one of {list(_PLANAR_MODES)}.",
            "planar_simplify",
            {"valid_values": list(_PLANAR_MODES)},
        )
    if quad_cleanup is None:
        quad_cleanup = True
    else:
        quad_cleanup = _bool(quad_cleanup, "quad_cleanup")
    if sharp_angle is None:
        sharp_angle = 90.0
    else:
        sharp_angle = _number(sharp_angle, "sharp_angle", low=0.0, high=180.0)
    if min_crease is None:
        min_crease = 2.0
    else:
        min_crease = _number(min_crease, "min_crease", low=0.0)
    if planar_angle_deg is None:
        planar_angle_deg = 1.5
    else:
        planar_angle_deg = _number(planar_angle_deg, "planar_angle_deg", low=0.0)
    if planar_min_quads is None:
        planar_min_quads = 25
    elif isinstance(planar_min_quads, bool) or not isinstance(planar_min_quads, int) or planar_min_quads < 1:
        _fail("INVALID_PARAM", "planar_min_quads must be an integer >= 1.", "planar_min_quads", {})
    if sharp_edges is None or isinstance(sharp_edges, bool):
        edges = sharp_edges
    elif isinstance(sharp_edges, (list, tuple)):
        edges = []
        for index, item in enumerate(sharp_edges):
            if not isinstance(item, (list, tuple)) or len(item) != 2:
                _fail("INVALID_PARAM", "sharp_edges entries must be [i, j] pairs.", f"sharp_edges[{index}]", {})
            if any(isinstance(v, bool) or not isinstance(v, int) for v in item):
                _fail("INVALID_PARAM", "sharp_edges indices must be integers.", f"sharp_edges[{index}]", {})
            edges.append([int(item[0]), int(item[1])])
    else:
        _fail(
            "INVALID_PARAM",
            "sharp_edges must be a boolean or a list of [i, j] pairs.",
            "sharp_edges",
            {},
        )
    return {
        "sharp_edges": edges,
        "sharp_angle": float(sharp_angle),
        "min_crease": float(min_crease),
        "symmetry": symmetry,
        "quad_cleanup": quad_cleanup,
        "planar_simplify": planar_simplify,
        "planar_angle_deg": float(planar_angle_deg),
        "planar_min_quads": int(planar_min_quads),
    }


def _parse_solver_options(time_limit, workers, collar_sizes, protrusion_collars, solver_symmetry):
    if time_limit is None:
        time_limit = 1200.0
    else:
        time_limit = _number(time_limit, "time_limit", low=0.0)
        if time_limit <= 0.0:
            _fail("INVALID_PARAM", "time_limit must be > 0.", "time_limit", {})
    if workers is None:
        workers = 2
    elif isinstance(workers, bool) or not isinstance(workers, int) or workers < 1:
        _fail("INVALID_PARAM", "workers must be an integer >= 1.", "workers", {})
    if collar_sizes is not None:
        if not isinstance(collar_sizes, (list, tuple)) or not collar_sizes:
            _fail("INVALID_PARAM", "collar_sizes must be a non-empty list of integers >= 0.", "collar_sizes", {})
        parsed = []
        for index, item in enumerate(collar_sizes):
            if isinstance(item, bool) or not isinstance(item, int) or item < 0:
                _fail("INVALID_PARAM", "collar_sizes entries must be integers >= 0.", f"collar_sizes[{index}]", {})
            parsed.append(int(item))
        collar_sizes = parsed
    if protrusion_collars is not None:
        protrusion_collars = _bool(protrusion_collars, "protrusion_collars")
    if solver_symmetry is not None:
        solver_symmetry = _bool(solver_symmetry, "solver_symmetry")
    return {
        "time_limit": float(time_limit),
        "workers": int(workers),
        "collar_sizes": collar_sizes,
        "protrusion_collars": protrusion_collars,
        "solver_symmetry": solver_symmetry,
    }


def _guides_in_object_space(obj, guides):
    """Return guides with world polylines converted into the object's local frame."""
    if not guides or guides.get("space", "local") != "world" or not guides.get("polylines"):
        return guides
    from mathutils import Vector

    inverse = obj.matrix_world.inverted()
    local = dict(guides)
    local["polylines"] = []
    for poly in guides["polylines"]:
        points = []
        for point in poly:
            mapped = inverse @ Vector((float(point[0]), float(point[1]), float(point[2])))
            points.append([float(mapped.x), float(mapped.y), float(mapped.z)])
        local["polylines"].append(points)
    local["space"] = "local"
    return local


def _lod_int(value, path: str) -> int:
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    if isinstance(value, bool) or not isinstance(value, int) or value < 4:
        _fail("INVALID_PARAM", f"{path} must be an integer >= 4.", path, {})
    return int(value)


def _lod_ratio(value, path: str) -> float:
    number = _number(value, path)
    if number <= 0.0 or number > 1.0:
        _fail("INVALID_PARAM", f"{path} must be a ratio in (0, 1].", path, {})
    return float(number)


def _lod_name_text(value, path: str) -> str:
    if not isinstance(value, str) or not value:
        _fail("INVALID_PARAM", f"{path} must be a non-empty string.", path, {})
    if len(value.encode("utf-8")) > 63:
        _fail("INVALID_PARAM", f"{path} must be at most 63 UTF-8 bytes.", path, {})
    return value


def _parse_lod_spec(item, index: int) -> dict:
    path = f"lods[{index}]"
    spec = {
        "ratio": None,
        "target_faces": None,
        "target_tris": None,
        "name": None,
        "suffix": None,
    }
    if isinstance(item, bool) or item is None:
        _fail(
            "INVALID_PARAM",
            "A lods entry must be a ratio in (0, 1], an integer >= 4, or an object.",
            path,
            {},
        )
    if isinstance(item, int):
        if item == 1:
            spec["ratio"] = 1.0
            return spec
        spec["target_tris"] = _lod_int(item, path)
        return spec
    if isinstance(item, float):
        if item.is_integer() and int(item) >= 4:
            spec["target_tris"] = int(item)
            return spec
        spec["ratio"] = _lod_ratio(item, path)
        return spec
    if not isinstance(item, dict):
        _fail(
            "INVALID_PARAM",
            "A lods entry must be a ratio in (0, 1], an integer >= 4, or an object.",
            path,
            {},
        )
    unknown = sorted(set(item) - set(_LOD_DICT_KEYS))
    if unknown:
        _fail(
            "INVALID_PARAM",
            f"Unknown key {unknown[0]!r}. Valid keys: {list(_LOD_DICT_KEYS)}.",
            f"{path}.{unknown[0]}",
            {"valid_keys": list(_LOD_DICT_KEYS), "unknown": unknown},
        )
    present = [key for key in _LOD_TARGET_KEYS if key in item]
    if len(present) != 1:
        _fail(
            "INVALID_PARAM",
            "A lods object needs exactly one of ratio, target_faces, target_tris, faces, tris.",
            path,
            {"valid_keys": list(_LOD_TARGET_KEYS)},
        )
    key = present[0]
    if key == "ratio":
        spec["ratio"] = _lod_ratio(item["ratio"], f"{path}.ratio")
    elif key in ("target_faces", "faces"):
        spec["target_faces"] = _lod_int(item[key], f"{path}.{key}")
    else:
        spec["target_tris"] = _lod_int(item[key], f"{path}.{key}")
    if "name" in item and "suffix" in item:
        _fail("INVALID_PARAM", "A lods object cannot set both name and suffix.", path, {})
    if "name" in item:
        spec["name"] = _lod_name_text(item["name"], f"{path}.name")
    if "suffix" in item:
        spec["suffix"] = _lod_name_text(item["suffix"], f"{path}.suffix")
    return spec


def _identity_lod(spec: dict, lod0_faces: int | None = None, lod0_tris: int | None = None) -> bool:
    if spec.get("ratio") is not None and abs(float(spec["ratio"]) - 1.0) <= 1e-12:
        return True
    if lod0_faces is not None and spec.get("target_faces") is not None and int(spec["target_faces"]) >= int(lod0_faces):
        return True
    if lod0_tris is not None and spec.get("target_tris") is not None and int(spec["target_tris"]) >= int(lod0_tris):
        return True
    return False


def _parse_lods(lods, preset: str):
    """``None`` when no chain is requested. Otherwise a list of parsed specs, LOD0 first."""
    if lods is None or lods is False:
        if preset != "game_lod":
            return None
        lods = list(_GAME_LOD_RATIOS)
    if not isinstance(lods, list) or not lods:
        _fail("INVALID_PARAM", "lods must be a non-empty list of LOD specs.", "lods", {})
    parsed = [_parse_lod_spec(item, index) for index, item in enumerate(lods)]
    if not _identity_lod(parsed[0]):
        parsed = [{
            "ratio": 1.0,
            "target_faces": None,
            "target_tris": None,
            "name": None,
            "suffix": None,
        }, *parsed]
    previous = parsed[0]
    for index, spec in enumerate(parsed[1:], start=1):
        if spec["ratio"] is not None and previous["ratio"] is not None and spec["ratio"] >= previous["ratio"] - 1e-12:
            _fail(
                "INVALID_PARAM",
                "lods ratios must strictly decrease after LOD0.",
                f"lods[{index}]",
                {"ratio": spec["ratio"], "previous": previous["ratio"]},
            )
        previous = spec
    return parsed


def _lod_base_name(result_name: str) -> str:
    suffix = "_LOD0"
    if result_name.endswith(suffix) and len(result_name) > len(suffix):
        return result_name[: -len(suffix)]
    return result_name


def _clip_object_name(text: str) -> str:
    clipped = text.encode("utf-8")[:63].decode("utf-8", "ignore")
    return clipped or "Retopo"


def _planned_lod_name(base: str, spec: dict, level: int) -> str:
    if spec.get("name"):
        return spec["name"]
    if spec.get("suffix"):
        return _clip_object_name(base + spec["suffix"])
    return _clip_object_name(f"{base}_LOD{level}")


def _require_free_lod_names(base: str, specs: list, source_name: str) -> list[str]:
    import blinder

    names = [_planned_lod_name(base, spec, level) for level, spec in enumerate(specs)]
    if len(set(names)) != len(names):
        _fail("INVALID_PARAM", "LOD object names must be unique.", "lods", {"names": names})
    for level, name in enumerate(names):
        if name == source_name:
            _fail("INVALID_PARAM", "A LOD name must be a new object, not the source.", f"lods[{level}]", {"name": name})
        if blinder.data.objects.get(name) is not None:
            _fail("INVALID_PARAM", f"Object {name!r} already exists.", f"lods[{level}]", {"name": name})
    return names


def _mesh_has_valid_normals(mesh) -> bool:
    count = len(mesh.vertices)
    if count == 0 or len(mesh.polygons) == 0:
        return False
    mesh.update()
    normals = np.empty(count * 3, dtype=np.float64)
    mesh.vertices.foreach_get("normal", normals)
    lengths = np.linalg.norm(normals.reshape(-1, 3), axis=1)
    return bool(np.all(np.isfinite(lengths)) and float(lengths.min()) > 1e-8)


def _uvs_in_range(mesh) -> bool:
    if not _has_uvs(mesh):
        return True
    layer = mesh.uv_layers.active or mesh.uv_layers[0]
    count = len(mesh.loops)
    if count == 0:
        return False
    coords = np.empty(count * 2, dtype=np.float64)
    layer.data.foreach_get("uv", coords)
    return bool(np.all(np.isfinite(coords)))


def _hausdorff_vs(reference: str, other: str) -> float | None:
    from .compare import compare

    if reference == other:
        return 0.0
    report = compare(reference, other, metrics=["hausdorff"])
    if not isinstance(report, dict) or report.get("ok") is False:
        return None
    distance = (report.get("stats") or {}).get("distance") or {}
    if "hausdorff_m" not in distance:
        return None
    return float(distance["hausdorff_m"])


def _lod_ratio_of(spec: dict, lod0_faces: int, lod0_tris: int, triangles: int) -> float:
    if spec.get("ratio") is not None:
        return float(spec["ratio"])
    if lod0_tris > 0:
        return float(triangles) / float(lod0_tris)
    if spec.get("target_faces") is not None and lod0_faces > 0:
        return float(spec["target_faces"]) / float(lod0_faces)
    return 1.0


def _parse_lod_mode(value) -> str:
    if value is None:
        return "collapse"
    if value not in ("collapse", "quad"):
        _fail(
            "INVALID_PARAM",
            "lod_mode must be collapse or quad.",
            "lod_mode",
            {"valid_values": ["collapse", "quad"]},
        )
    return str(value)


def _quad_lod(obj, spec: dict, previous_tris: int, lod0_faces: int, lod0_tris: int, keep_uvs: bool) -> None:
    """Keep quads with limited dissolve, then join triangles. Collapse only if the count does not drop."""
    import bmesh

    target = previous_tris - 1
    if spec.get("ratio") is not None:
        target = max(4, int(round(float(lod0_tris) * float(spec["ratio"]))))
    elif spec.get("target_tris") is not None:
        target = max(4, min(int(spec["target_tris"]), previous_tris - 1))
    elif spec.get("target_faces") is not None:
        target = max(4, int(spec["target_faces"]) * 2)
    target = min(target, previous_tris - 1)

    mesh = obj.data
    angle = 1.0
    best = None
    while angle <= 40.0:
        bm = bmesh.new()
        try:
            bm.from_mesh(mesh)
            bmesh.ops.dissolve_limit(
                bm,
                angle_limit=math.radians(angle),
                use_dissolve_boundaries=False,
                verts=list(bm.verts),
                edges=list(bm.edges),
            )
            bmesh.ops.join_triangles(
                bm,
                faces=list(bm.faces),
                angle_face_threshold=math.radians(max(angle, 5.0)),
                angle_shape_threshold=math.radians(max(angle, 5.0)),
            )
            bm.to_mesh(mesh)
        finally:
            bm.free()
        mesh.update()
        current = _triangle_count(mesh)
        if current < previous_tris:
            best = current
            if current <= target:
                break
        angle *= 1.6
    current = _triangle_count(mesh)
    if current >= previous_tris:
        _decimate_lod(obj, spec, previous_tris, lod0_faces, lod0_tris, keep_uvs)
        return
    if current >= previous_tris:
        _fail(
            "LOD_FAILED",
            f"LOD {obj.name!r} has {current} triangles, which is not below the previous LOD ({previous_tris}).",
            "lods",
            {"triangles": current, "previous_triangles": previous_tris, "lod_mode": "quad"},
        )


def _decimate_lod(obj, spec: dict, previous_tris: int, lod0_faces: int, lod0_tris: int, keep_uvs: bool) -> None:
    from ..optimize import decimate_mesh

    kwargs = {"mode": "COLLAPSE", "preserve_uvs": bool(keep_uvs), "triangulate": False}
    if spec.get("ratio") is not None:
        ratio = float(spec["ratio"])
        if ratio < 1.0 - 1e-8:
            decimate_mesh(obj, ratio=ratio, **kwargs)
    elif spec.get("target_tris") is not None:
        target = min(int(spec["target_tris"]), max(4, previous_tris - 1))
        if target < lod0_tris:
            decimate_mesh(obj, target_triangles=target, **kwargs)
    elif spec.get("target_faces") is not None:
        target_faces = int(spec["target_faces"])
        ratio = min(1.0, float(target_faces) / float(max(lod0_faces, 1)))
        if ratio < 1.0 - 1e-8:
            decimate_mesh(obj, ratio=ratio, **kwargs)
    current = _triangle_count(obj.data)
    if current >= previous_tris:
        forced = max(4, previous_tris - 1)
        if forced < current:
            decimate_mesh(obj, target_triangles=forced, mode="COLLAPSE", preserve_uvs=bool(keep_uvs), triangulate=False)
        current = _triangle_count(obj.data)
    if current >= previous_tris:
        _fail(
            "LOD_FAILED",
            f"LOD {obj.name!r} has {current} triangles, which is not below the previous LOD ({previous_tris}).",
            "lods",
            {"triangles": current, "previous_triangles": previous_tris},
        )


def _build_lod_chain(kept, specs: list, names: list[str], collection: str | None, lod_mode: str = "collapse"):
    """Rename LOD0 and reduce later levels from copies of that mesh."""
    from ..api import duplicate

    created = []
    try:
        if kept.name != names[0]:
            kept.name = names[0]
        lod0 = kept
        keep_uvs = _has_uvs(lod0.data)
        lod0_faces = len(lod0.data.polygons)
        lod0_tris = _triangle_count(lod0.data)
        previous_tris = lod0_tris
        report = []
        objects = [lod0]
        for level, spec in enumerate(specs):
            if level == 0:
                lod_obj = lod0
            else:
                lod_obj = duplicate(lod0, name=names[level], collection=collection)
                created.append(lod_obj)
                lod_obj.parent = lod0.parent
                if lod0.parent is not None:
                    lod_obj.matrix_parent_inverse = lod0.matrix_parent_inverse.copy()
                if lod_mode == "quad":
                    _quad_lod(lod_obj, spec, previous_tris, lod0_faces, lod0_tris, keep_uvs)
                else:
                    _decimate_lod(lod_obj, spec, previous_tris, lod0_faces, lod0_tris, keep_uvs)
                objects.append(lod_obj)
            mesh = lod_obj.data
            triangles = _triangle_count(mesh)
            if keep_uvs and not _has_uvs(mesh):
                _fail("LOD_FAILED", f"LOD {lod_obj.name!r} lost its UV layers.", "lods", {"name": lod_obj.name})
            if not _uvs_in_range(mesh):
                _fail("LOD_FAILED", f"LOD {lod_obj.name!r} has invalid UVs.", "lods", {"name": lod_obj.name})
            if not _mesh_has_valid_normals(mesh):
                _fail("LOD_FAILED", f"LOD {lod_obj.name!r} has invalid normals.", "lods", {"name": lod_obj.name})
            hausdorff = _hausdorff_vs(lod0.name, lod_obj.name)
            report.append({
                "name": lod_obj.name,
                "level": int(level),
                "vertices": int(len(mesh.vertices)),
                "faces": int(len(mesh.polygons)),
                "triangles": int(triangles),
                "ratio": _lod_ratio_of(spec, lod0_faces, lod0_tris, triangles),
                "hausdorff_m": hausdorff,
                "lod_mode": lod_mode,
                "quads": int(sum(1 for poly in mesh.polygons if len(poly.vertices) == 4)),
            })
            previous_tris = triangles
        return lod0, created, report, objects
    except Exception:
        for obj in created:
            _discard(obj)
        raise


def _parse_weft_model(weft_model):
    if weft_model is None:
        return None
    if not isinstance(weft_model, dict):
        _fail("INVALID_PARAM", "weft_model must be an object with path and optional sha256.", "weft_model", {})
    unknown = sorted(set(weft_model) - {"path", "sha256"})
    if unknown:
        _fail(
            "INVALID_PARAM",
            f"Unknown key {unknown[0]!r}. Valid keys: ['path', 'sha256'].",
            f"weft_model.{unknown[0]}",
            {"valid_keys": ["path", "sha256"]},
        )
    path = weft_model.get("path")
    if not isinstance(path, str) or not path.strip():
        _fail("INVALID_PARAM", "weft_model.path must be a non-empty path.", "weft_model.path", {})
    sha256 = weft_model.get("sha256")
    if sha256 is not None and (not isinstance(sha256, str) or not sha256.strip()):
        _fail("INVALID_PARAM", "weft_model.sha256 must be a hex digest string.", "weft_model.sha256", {})
    from ..weft.onnx_predict import ModelError, verify_model

    try:
        resolved = verify_model(path, sha256)
    except ModelError as exc:
        _fail("INVALID_PARAM", str(exc), "weft_model", exc.details)
    return {"path": str(resolved), "sha256": sha256}


def _require_source_mesh(manifold, backend, obj) -> None:
    if backend == "weft":
        if int(manifold["faces"]) < 1 or _triangle_count(obj.data) < 1:
            _fail(
                "SOURCE_NOT_CLEAN",
                "Weft needs a mesh with triangles.",
                "source",
                {"faces": manifold["faces"], "hint": "Provide a mesh that has at least one triangle."},
            )
        return
    if not manifold["closed_manifold"]:
        _fail(
            "SOURCE_NOT_CLEAN",
            "Prep could not produce a closed manifold for QuadriFlow.",
            "prep",
            {
                "boundary_edges": manifold["boundary_edges"],
                "non_manifold_edges": manifold["non_manifold_edges"],
                "faces": manifold["faces"],
                "hint": "Run blinder_mesh_repair with stronger steps on a copy, then retopo.",
            },
        )


def _validate_dry_run(obj, *, backend, repair_steps, explicit_cap, weft_field) -> None:
    """Match the checks real execution can make without mutating a prep copy."""
    manifold = _topology(obj)
    if backend == "weft":
        _require_source_mesh(manifold, backend, obj)
    elif repair_steps is None:
        _require_source_mesh(manifold, backend, obj)
    if weft_field is None or repair_steps is not None or explicit_cap is not None:
        return
    from ..weft.pipeline import WeftError, load_direction_field

    try:
        load_direction_field(weft_field, face_count=_triangle_count(obj.data))
    except WeftError as exc:
        _fail(exc.code, str(exc), "weft_field", {})


def _parse_weft_field(weft_field):
    if weft_field is None:
        return None
    if not isinstance(weft_field, str) or not weft_field.strip():
        _fail("INVALID_PARAM", "weft_field must be a non-empty .npz path.", "weft_field", {})
    from ..weft.pipeline import WeftError, load_direction_field

    try:
        load_direction_field(weft_field)
    except WeftError as exc:
        _fail(exc.code, str(exc), "weft_field", {})
    return weft_field


def _parse_dino(dino_tier, weft_checkpoint, dino_cache_dir):
    from ..weft.semantic import DINO_TIERS, SemanticError, normalize_tier

    try:
        tier = normalize_tier(dino_tier)
    except SemanticError as exc:
        _fail(exc.code, str(exc), "dino_tier", {"valid_values": list(DINO_TIERS)})
    for key, value in (("weft_checkpoint", weft_checkpoint), ("dino_cache_dir", dino_cache_dir)):
        if value is None:
            continue
        if not isinstance(value, str) or not value.strip():
            _fail("INVALID_PARAM", f"{key} must be a non-empty path.", key, {})
    return tier, weft_checkpoint, dino_cache_dir


def _mesh_triangles(obj):
    mesh = obj.data
    coords = np.empty(len(mesh.vertices) * 3, dtype=np.float64)
    mesh.vertices.foreach_get("co", coords)
    mesh.calc_loop_triangles()
    tris = np.empty((len(mesh.loop_triangles), 3), dtype=np.int64)
    mesh.loop_triangles.foreach_get("vertices", tris.ravel())
    return coords.reshape(-1, 3), tris


def _install_faces(obj, vertices, faces) -> None:
    import blinder

    mesh = blinder.data.meshes.new(obj.data.name)
    mesh.from_pydata(np.asarray(vertices, dtype=np.float64).tolist(), [], faces)
    mesh.update()
    old = obj.data
    obj.data = mesh
    if old.users == 0:
        blinder.data.meshes.remove(old)


def _remesh_weft(obj, *, target_faces, vertex_density, seed, flow, options):
    from ..weft.pipeline import remesh_triangles

    vertices, triangles = _mesh_triangles(obj)
    result = remesh_triangles(
        vertices,
        triangles,
        target_quads=int(target_faces),
        symmetry=options["symmetry"],
        sharp_edges=options["sharp_edges"],
        sharp_angle=options["sharp_angle"],
        min_crease=options["min_crease"],
        quad_cleanup=options["quad_cleanup"],
        planar_simplify=options["planar_simplify"],
        planar_angle_deg=options["planar_angle_deg"],
        planar_min_quads=options["planar_min_quads"],
        vertex_density=vertex_density,
        time_limit=options["time_limit"],
        workers=options["workers"],
        collar_sizes=options.get("collar_sizes"),
        protrusion_collars=options.get("protrusion_collars"),
        solver_symmetry=options.get("solver_symmetry"),
        dino_tier=options["dino_tier"],
        weft_checkpoint=options["weft_checkpoint"],
        dino_cache_dir=options["dino_cache_dir"],
        weft_model=options.get("weft_model"),
        weft_field=options.get("weft_field"),
        guides=_guides_in_object_space(obj, flow.get("guides")),
    )
    _install_faces(obj, result["vertices"], result["faces"])
    info = result["info"]
    return {
        "target_faces": int(target_faces),
        "faces": int(info["faces"]),
        "quads": int(info["quads"]),
        "verts": int(info["verts"]),
        "preserve_sharp": bool(flow["preserve_sharp"]),
        "preserve_boundary": bool(flow["preserve_boundary"]),
        "use_mesh_symmetry": bool(flow["use_mesh_symmetry"]),
        "seed": int(seed),
        "weft": info,
    }


def retopo(
    worker,
    source: str,
    preset: str | None = None,
    method: str | None = None,
    target=None,
    density=None,
    flow=None,
    prep=None,
    output=None,
    uv=None,
    bake=None,
    lods=None,
    lod_mode=None,
    project=None,
    focus=None,
    transfer=None,
    transfer_normals=None,
    verify=None,
    dry_run: bool = False,
    seed: int = 0,
    request_id: str | None = None,
    backend: str | None = None,
    sharp_edges=None,
    sharp_angle: float | None = None,
    min_crease: float | None = None,
    symmetry: str | None = None,
    quad_cleanup: bool | None = None,
    planar_simplify: str | None = None,
    planar_angle_deg: float | None = None,
    planar_min_quads: int | None = None,
    dino_tier: str | None = None,
    weft_checkpoint: str | None = None,
    dino_cache_dir: str | None = None,
    weft_model=None,
    weft_field: str | None = None,
    time_limit=None,
    workers=None,
    collar_sizes=None,
    protrusion_collars=None,
    solver_symmetry=None,
    max_hausdorff_m=None,
    max_hausdorff_rel=None,
    **extra,
):
    """Build a new quad object from ``source``. Returns the envelope, or ``{ok: false, error}``."""
    rid = request_id if isinstance(request_id, str) else None
    try:
        return _retopo(
            worker,
            source=source,
            preset=preset,
            method=method,
            target=target,
            density=density,
            flow=flow,
            prep=prep,
            output=output,
            uv=uv,
            bake=bake,
            lods=lods,
            lod_mode=lod_mode,
            project=project,
            focus=focus,
            transfer=transfer,
            transfer_normals=transfer_normals,
            verify=verify,
            dry_run=dry_run,
            seed=seed,
            request_id=rid,
            backend=backend,
            sharp_edges=sharp_edges,
            sharp_angle=sharp_angle,
            min_crease=min_crease,
            symmetry=symmetry,
            quad_cleanup=quad_cleanup,
            planar_simplify=planar_simplify,
            planar_angle_deg=planar_angle_deg,
            planar_min_quads=planar_min_quads,
            dino_tier=dino_tier,
            weft_checkpoint=weft_checkpoint,
            dino_cache_dir=dino_cache_dir,
            weft_model=weft_model,
            weft_field=weft_field,
            time_limit=time_limit,
            workers=workers,
            collar_sizes=collar_sizes,
            protrusion_collars=protrusion_collars,
            solver_symmetry=solver_symmetry,
            max_hausdorff_m=max_hausdorff_m,
            max_hausdorff_rel=max_hausdorff_rel,
            extra=extra,
        )
    except RetopoError as exc:
        return exc.as_dict(rid)


def _retopo(worker, *, source, preset, method, target, density, flow, prep, output, uv, bake, lods, lod_mode, project, focus, transfer, transfer_normals, verify, dry_run, seed, request_id, backend, sharp_edges, sharp_angle, min_crease, symmetry, quad_cleanup, planar_simplify, planar_angle_deg, planar_min_quads, dino_tier, weft_checkpoint, dino_cache_dir, weft_model, weft_field, time_limit, workers, collar_sizes, protrusion_collars, solver_symmetry, max_hausdorff_m, max_hausdorff_rel, extra):
    from ..api import duplicate
    from ..remesh import remesh_quadriflow
    from ..weft.pipeline import WeftError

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
    if isinstance(seed, bool) or not isinstance(seed, int):
        _fail("INVALID_PARAM", "seed must be an integer.", "seed", {})
    dry_run = _bool(dry_run, "dry_run")
    max_hausdorff_m = _positive_hausdorff(max_hausdorff_m, "max_hausdorff_m")
    max_hausdorff_rel = _positive_hausdorff(max_hausdorff_rel, "max_hausdorff_rel")
    focus_spec = _parse_focus(focus)
    copy_normals = _parse_transfer_normals(transfer_normals)
    uv_spec = _parse_uv(uv)
    bake_spec = _parse_bake(bake)
    if project is not None:
        _fail("INVALID_PARAM", "project is not part of this geometry unit.", "project", {})
    if transfer is not None:
        _fail("INVALID_PARAM", "transfer is not part of this geometry unit.", "transfer", {})
    if verify is not None:
        _fail("INVALID_PARAM", "verify is not part of this geometry unit.", "verify", {})
    if method is not None and method not in _METHODS:
        _fail(
            "INVALID_PARAM",
            f"method must be one of {list(_METHODS)}.",
            "method",
            {"valid_values": list(_METHODS)},
        )
    if method == "learned":
        _fail(
            "DEPENDENCY_MISSING",
            "No learned retopology model is registered. method 'learned' returns DEPENDENCY_MISSING until one is.",
            "method",
            {},
        )
    if method not in (None, "quadriflow"):
        _fail(
            "INVALID_PARAM",
            f"method {method!r} is not part of this geometry unit. Use quadriflow, or omit method to use Weft.",
            "method",
            {"valid_values": ["quadriflow", "learned"]},
        )
    backend_explicit = backend is not None
    if backend is None:
        backend = "quadriflow" if method == "quadriflow" else "weft"
    elif backend not in _BACKENDS:
        _fail(
            "INVALID_PARAM",
            f"backend must be one of {list(_BACKENDS)}.",
            "backend",
            {"valid_values": list(_BACKENDS)},
        )
    elif method == "quadriflow" and backend != "quadriflow":
        _fail(
            "INVALID_PARAM",
            "method 'quadriflow' and backend disagree. Omit method, or set backend to quadriflow.",
            "backend",
            {},
        )
    weft_options = _parse_weft_options(
        sharp_edges, sharp_angle, min_crease, symmetry, quad_cleanup, planar_simplify,
        planar_angle_deg, planar_min_quads,
    )
    dino_name, dino_checkpoint, dino_cache = _parse_dino(dino_tier, weft_checkpoint, dino_cache_dir)
    weft_options["dino_tier"] = dino_name
    weft_options["weft_checkpoint"] = dino_checkpoint
    weft_options["dino_cache_dir"] = dino_cache
    weft_options["weft_model"] = _parse_weft_model(weft_model)
    weft_options["weft_field"] = _parse_weft_field(weft_field)
    weft_options.update(_parse_solver_options(time_limit, workers, collar_sizes, protrusion_collars, solver_symmetry))
    if preset is None:
        preset = "generic_quad"
    if preset not in _PRESETS:
        _fail(
            "INVALID_PARAM",
            f"preset must be one of {list(_PRESETS)}.",
            "preset",
            {"valid_values": list(_PRESETS)},
        )
    lod_specs = _parse_lods(lods, preset)
    lod_mode_name = _parse_lod_mode(lod_mode)
    if target is None and preset == "game_lod":
        target = dict(_GAME_LOD_DEFAULT_TARGET)
    # align_to fails before any remesh and before the lite-preset check.
    parsed_flow = _parse_flow(flow, preset)
    weft_fallback = None
    weft_only = []
    if weft_options["weft_model"] is not None:
        weft_only.append("weft_model")
    if weft_options["weft_field"] is not None:
        weft_only.append("weft_field")
    if parsed_flow.get("guides") is not None:
        weft_only.append("flow.guides")
    for key, value in (
        ("time_limit", time_limit),
        ("workers", workers),
        ("collar_sizes", collar_sizes),
        ("protrusion_collars", protrusion_collars),
        ("solver_symmetry", solver_symmetry),
    ):
        if value is not None:
            weft_only.append(key)
    if weft_only and backend != "weft":
        _fail(
            "INVALID_PARAM",
            f"{weft_only[0]} requires backend weft. QuadriFlow does not use Weft models, fields, guides, or solver settings.",
            weft_only[0],
            {"backend": backend, "keys": weft_only},
        )
    if dino_name != "off" and backend != "weft":
        _fail(
            "INVALID_PARAM",
            "dino_tier other than off requires backend weft. QuadriFlow does not use DINOv2 features.",
            "dino_tier",
            {"backend": backend, "dino_tier": dino_name},
        )
    if dino_name != "off":
        from ..weft.semantic import SemanticError, validate as validate_dino

        try:
            validate_dino(dino_name, dino_checkpoint, dino_cache)
        except SemanticError as exc:
            _fail(exc.code, str(exc), "dino_tier", {"dino_tier": dino_name})
    if backend == "weft":
        from ..weft.pipeline import weft_available

        model_path = None if weft_options["weft_model"] is None else weft_options["weft_model"]["path"]
        # Default availability checks keep the previous zero-argument call.
        if model_path is None and weft_options["weft_field"] is None:
            available, reason = weft_available()
        else:
            available, reason = weft_available(
                model_file=model_path,
                require_model=weft_options["weft_field"] is None,
            )
        if not available:
            # A requested DINOv2 tier must not silently become QuadriFlow or --no-dino.
            if dino_name != "off" or backend_explicit or weft_only or not _quadriflow_ready():
                message = reason if _quadriflow_ready() else f"{reason} {_LITE_MESSAGE}"
                _fail("DEPENDENCY_MISSING", message, "backend", {"weft": reason, "dino_tier": dino_name})
            weft_fallback = reason
            backend = "quadriflow"
    elif not _quadriflow_ready():
        _fail("DEPENDENCY_MISSING", _LITE_MESSAGE, "method", {})

    obj = _lookup(source)
    if focus_spec is not None and focus_spec["masks"]:
        _require_focus_masks(obj, focus_spec["masks"])
    source_name = obj.name
    source_faces = len(obj.data.polygons)
    source_uvs = _has_uvs(obj.data)
    before = _fingerprint(obj)
    warnings: list[dict] = []
    if weft_fallback:
        warnings.append({
            "code": "WEFT_UNAVAILABLE",
            "message": f"{weft_fallback} Falling back to QuadriFlow.",
            "path": "backend",
        })
    if parsed_flow["sharp_deg"] is not None:
        warnings.append({
            "code": "SHARP_DEG_IGNORED",
            "message": (
                "flow.sharp_deg is not an object.quadriflow_remesh input. "
                "preserve_sharp is a boolean and the angle was not applied."
            ),
            "path": "flow.sharp_deg",
        })
    if parsed_flow.get("symmetry_unsupported") is not None:
        warnings.append({
            "code": "SYMMETRY_IGNORED",
            "message": (
                "flow.symmetry other than true or false is not applied. "
                "use_mesh_symmetry stays off. Preset symmetry auto is not detected in this unit."
            ),
            "path": "flow.symmetry",
        })
    for item in parsed_flow["ignored_preserve"]:
        warnings.append({
            "code": "PRESERVE_IGNORED",
            "message": f"flow.preserve {item!r} is not a QuadriFlow input in this unit and was not applied.",
            "path": "flow.preserve",
        })

    density_block = None
    adaptive_requested = float(_PRESET_ADAPTIVE[preset])
    regions = None
    if density is not None:
        density_block = _keys(density, "density", _DENSITY_KEYS)
        if "adaptive" in density_block:
            adaptive_requested = _number(density_block["adaptive"], "density.adaptive", low=0.0, high=1.0)
        if "min_edge" in density_block or "max_edge" in density_block:
            warnings.append({
                "code": "EDGE_LIMITS_IGNORED",
                "message": "density.min_edge and density.max_edge are not QuadriFlow inputs in this unit and were not applied.",
                "path": "density",
            })
        if "regions" in density_block:
            regions = density_block["regions"]
            if not isinstance(regions, list) or not regions:
                _fail("INVALID_PARAM", "density.regions must be a non-empty list.", "density.regions", {})
    if parsed_flow["use_mesh_symmetry"] and regions:
        _fail(
            "INVALID_PARAM",
            "density.regions cannot be combined with use_mesh_symmetry. "
            "Symmetry bisects the mesh and would drop the density field.",
            "flow.symmetry",
            {},
        )
    adaptive = _adaptive_report(adaptive_requested)
    if adaptive["status"] == "unsupported":
        adaptive_path = "density.adaptive" if isinstance(density_block, dict) and "adaptive" in density_block else "preset"
        warnings.append({
            "code": "ADAPTIVITY_UNSUPPORTED",
            "message": _ADAPTIVE_UNSUPPORTED,
            "path": adaptive_path,
        })

    prep_block = _keys(prep, "prep", _PREP_KEYS) if prep is not None else {}
    # A precomputed field is indexed by the source triangles. Leave repair off unless asked.
    repair_steps = None if weft_options["weft_field"] is not None else _default_repair()
    if "repair" in prep_block:
        repair_flag = prep_block["repair"]
        if isinstance(repair_flag, bool):
            repair_steps = _default_repair() if repair_flag else None
        elif isinstance(repair_flag, list):
            if not repair_flag:
                _fail("INVALID_PARAM", "prep.repair list must not be empty. Pass false to skip.", "prep.repair", {})
            repair_steps = repair_flag
        else:
            _fail("INVALID_PARAM", "prep.repair must be a boolean or a list of repair steps.", "prep.repair", {})
    presmooth_iterations = 0
    if "presmooth" in prep_block:
        smooth = prep_block["presmooth"]
        if not isinstance(smooth, dict) or "iterations" not in smooth:
            _fail("INVALID_PARAM", "prep.presmooth must be {iterations: n}.", "prep.presmooth", {})
        unknown = sorted(set(smooth) - {"iterations"})
        if unknown:
            _fail("INVALID_PARAM", f"Unknown key {unknown[0]!r}.", f"prep.presmooth.{unknown[0]}", {})
        iterations = smooth["iterations"]
        if isinstance(iterations, bool) or not isinstance(iterations, int) or iterations < 0:
            _fail("INVALID_PARAM", "prep.presmooth.iterations must be an integer >= 0.", "prep.presmooth.iterations", {})
        presmooth_iterations = iterations
    explicit_cap = None
    if "presimplify_tris" in prep_block:
        explicit_cap = _positive_int(prep_block["presimplify_tris"], "prep.presimplify_tris")

    output_block = _keys(output, "output", _OUTPUT_KEYS) if output is not None else {}
    hide_source = False
    if "hide_source" in output_block:
        hide_source = _bool(output_block["hide_source"], "output.hide_source")
    collection = output_block.get("collection")
    if collection is not None and (not isinstance(collection, str) or not collection):
        _fail("INVALID_PARAM", "output.collection must be a collection name.", "output.collection", {})
    _require_target_shape(target)
    result_name = _result_name(source_name, output_block)
    lod_base = _lod_base_name(result_name)
    lod_names = None
    if lod_specs is not None:
        lod_names = _require_free_lod_names(lod_base, lod_specs, source_name)
    if collection is not None:
        import blinder

        if blinder.data.collections.get(collection) is None:
            _fail("INVALID_PARAM", f"No collection named {collection!r}.", "output.collection", {})

    radius = _radius(obj)
    hausdorff_limit = _hausdorff_limit(radius, max_hausdorff_m, max_hausdorff_rel)

    if dry_run:
        _validate_dry_run(
            obj,
            backend=backend,
            repair_steps=repair_steps,
            explicit_cap=explicit_cap,
            weft_field=weft_options["weft_field"],
        )
        if _fingerprint(obj) != before:
            _fail("SOURCE_MUTATED", "The source object changed during retopo.", "source", {})
        return {
            "ok": True,
            "request_id": request_id,
            "committed": False,
            "dry_run": True,
            "source": source_name,
            "objects": [],
            "method_used": backend,
            "retried": False,
            "quality_probe": "not run in this geometry unit",
            "plan": {
                "preset": preset,
                "preserve_boundary": parsed_flow["preserve_boundary"],
                "preserve_sharp": parsed_flow["preserve_sharp"],
                "use_mesh_symmetry": parsed_flow["use_mesh_symmetry"],
                "adaptive": adaptive,
                "repair": repair_steps is not None,
                "presimplify_tris": explicit_cap,
                "output_name": result_name,
                "focus": None if focus_spec is None else {
                    "masks": list(focus_spec["masks"]),
                    "levels": focus_spec["levels"],
                },
                "transfer_normals": copy_normals,
                "uv": False if uv_spec is None else {"keys": sorted(uv_spec)},
                "bake": False if bake_spec is None else {
                    "maps": list(bake_spec["maps"]),
                    "resolution": [bake_spec["width"], bake_spec["height"]],
                },
                "lods": None if lod_specs is None else [
                    {
                        "level": level,
                        "name": lod_names[level],
                        "ratio": spec.get("ratio"),
                        "target_faces": spec.get("target_faces"),
                        "target_tris": spec.get("target_tris"),
                    }
                    for level, spec in enumerate(lod_specs)
                ],
                "lod_mode": lod_mode_name,
                "hausdorff_limit_m": float(hausdorff_limit),
                "radius_m": radius,
            },
            "warnings": warnings,
            "source_unchanged": True,
            "source_hash": before["hash"],
        }

    prep_obj = None
    attempt = None
    kept = None
    lod_created = []
    try:
        prep_name = _free_name(f"{source_name}_retopo_prep")
        prep_obj = duplicate(obj, name=prep_name)
        repair_report = None
        if repair_steps is not None:
            repair_report = _run_repair(worker, prep_obj, repair_steps, seed, request_id, warnings)
        smooth_report = _presmooth(prep_obj, presmooth_iterations, warnings)
        # Target faces that depend on the mesh are measured after prep.
        parsed_target = _parse_target(target, prep_obj)
        target_faces = int(parsed_target["target_faces"])
        if weft_options["weft_field"] is not None and explicit_cap is None:
            tris = _triangle_count(prep_obj.data)
            simplify_report = {
                "applied": False,
                "triangles_before": tris,
                "cap": None,
                "reason": "weft_field keeps the prepared triangle order, so automatic presimplify is skipped.",
            }
        else:
            simplify_report = _presimplify(prep_obj, target_faces, explicit_cap, warnings)
        manifold = _topology(prep_obj)
        _require_source_mesh(manifold, backend, prep_obj)
        density_values = _region_density(prep_obj, regions) if regions else None
        attempts = []
        faces_now = target_faces
        retried = False
        focus_report = {"applied": False, "reason": "not run"}
        while True:
            import blinder

            chosen = result_name if blinder.data.objects.get(result_name) is None else _free_name(f"{result_name}_try")
            attempt = duplicate(prep_obj, name=chosen, collection=collection)
            if density_values is not None:
                _write_density(attempt.data, density_values)
            try:
                if backend == "weft":
                    stats = _remesh_weft(
                        attempt,
                        target_faces=faces_now,
                        vertex_density=density_values,
                        seed=seed,
                        flow=parsed_flow,
                        options=weft_options,
                    )
                else:
                    stats = remesh_quadriflow(
                        attempt,
                        target_faces=faces_now,
                        preserve_sharp=parsed_flow["preserve_sharp"],
                        seed=seed,
                        density=_DENSITY_NAME if density_values is not None else None,
                        preserve_boundary=parsed_flow["preserve_boundary"],
                        use_mesh_symmetry=parsed_flow["use_mesh_symmetry"],
                        use_mesh_curvature=bool(adaptive["applied"]),
                    )
            except WeftError as exc:
                _discard(attempt)
                attempt = None
                _fail(exc.code, str(exc), "backend", {})
            except AttributeError as exc:
                _discard(attempt)
                attempt = None
                _fail("DEPENDENCY_MISSING", _LITE_MESSAGE, "method", {"error": str(exc)})
            except RuntimeError as exc:
                text = str(exc)
                _discard(attempt)
                attempt = None
                code = classify_quadriflow_failure(text)
                if code == "DEPENDENCY_MISSING":
                    _fail("DEPENDENCY_MISSING", _LITE_MESSAGE, "method", {"error": text})
                _fail(
                    code,
                    text,
                    "target",
                    {"hint": "Retry with a lower target or prep.presimplify_tris.", "target_faces": faces_now},
                )
            except ValueError as exc:
                _discard(attempt)
                attempt = None
                _fail("INVALID_PARAM", str(exc), "density", {})
            raw_positions = _vertex_positions(attempt)
            snap_positions = None
            try:
                _snap_to_source(attempt, source_name)
                snap_positions = _vertex_positions(attempt)
            except Exception as exc:
                warnings.append({
                    "code": "SNAP_FAILED",
                    "message": (
                        "Post-remesh snap onto the source failed "
                        f"({exc}). The Hausdorff gate still applies to the remesh."
                    ),
                    "path": "quality",
                })
                _write_positions(attempt, raw_positions)
            if snap_positions is None:
                measured = _measure(source_name, attempt.name, radius, hausdorff_limit)
                measured["snapped"] = False
                measured["snap_hausdorff_m"] = None
                measured["raw_hausdorff_m"] = measured["hausdorff_m"]
            else:
                snapped = _measure(source_name, attempt.name, radius, hausdorff_limit)
                _write_positions(attempt, raw_positions)
                raw = _measure(source_name, attempt.name, radius, hausdorff_limit)
                snap_h = snapped["hausdorff_m"]
                raw_h = raw["hausdorff_m"]
                closer = _closer(snap_h, raw_h)
                # Keep the snap when it clears the gate, and when it misses but is closer.
                # The flag is true only for the closer case.
                if not snapped["misses"] or closer:
                    _write_positions(attempt, snap_positions)
                    measured = snapped
                else:
                    measured = raw
                measured["snapped"] = closer
                measured["snap_hausdorff_m"] = snap_h
                measured["raw_hausdorff_m"] = raw_h
            measured, focus_report = _apply_focus(attempt, obj, measured, focus_spec, radius, warnings, hausdorff_limit)
            attempts.append(_attempt_record(faces_now, measured))
            if not measured["misses"]:
                if attempt.name != result_name and blinder.data.objects.get(result_name) is None:
                    attempt.name = result_name
                kept = attempt
                attempt = None
                result_name = kept.name
                break
            _discard(attempt)
            attempt = None
            if retried:
                _fail(
                    "QUALITY_GATE",
                    _gate_message(attempts),
                    "quality",
                    {
                        "retried": True,
                        "attempts": attempts,
                        "radius_m": radius,
                        "hausdorff_limit_m": float(hausdorff_limit),
                        "warnings": warnings,
                    },
                )
            retried = True
            faces_now = max(faces_now + 1, int(round(target_faces * _RETRY_FACTOR)))

        after = _fingerprint(obj)
        if after != before:
            _discard(kept)
            kept = None
            _fail("SOURCE_MUTATED", "The source object changed during retopo.", "source", {})
        uv_block = None
        bake_block = None
        normals_report = {"applied": False}
        try:
            if copy_normals:
                normals_report = _apply_transfer_normals(kept, obj)
            if uv_spec is not None:
                uv_block = _apply_uv(kept, uv_spec, request_id, warnings)
            elif source_uvs:
                warnings.append({
                    "code": "UV_LOST",
                    "message": (
                        f"{'Weft' if backend == 'weft' else 'QuadriFlow'} replaces the mesh datablock, "
                        "so UV layers on the source are not on the result."
                    ),
                    "path": "uv",
                })
            if bake_spec is not None:
                bake_block = _apply_bake(kept, source_name, bake_spec, request_id, uv_block, warnings)
                _attach_baked_normal(kept, bake_block)
        except RetopoError:
            _discard(kept)
            kept = None
            if _fingerprint(obj) != before:
                _fail("SOURCE_MUTATED", "The source object changed during retopo.", "source", {})
            raise
        after = _fingerprint(obj)
        if after != before:
            _discard(kept)
            kept = None
            _fail("SOURCE_MUTATED", "The source object changed during retopo.", "source", {})
        lod_report = None
        lod_objects = [kept]
        try:
            if lod_specs is not None:
                kept, lod_created, lod_report, lod_objects = _build_lod_chain(
                    kept, lod_specs, lod_names, collection, lod_mode_name,
                )
                result_name = kept.name
        except RetopoError:
            for lod_obj in lod_created:
                _discard(lod_obj)
            lod_created = []
            _discard(kept)
            kept = None
            if _fingerprint(obj) != before:
                _fail("SOURCE_MUTATED", "The source object changed during retopo.", "source", {})
            raise
        except Exception as exc:
            for lod_obj in lod_created:
                _discard(lod_obj)
            lod_created = []
            _discard(kept)
            kept = None
            raise RetopoError("LOD_FAILED", str(exc), "lods", {"kept_object": False}) from exc
        after = _fingerprint(obj)
        if after != before:
            for lod_obj in lod_created:
                _discard(lod_obj)
            lod_created = []
            _discard(kept)
            kept = None
            _fail("SOURCE_MUTATED", "The source object changed during retopo.", "source", {})
        if hide_source:
            obj.hide_viewport = True
            obj.hide_render = True
        topo = _topology(kept)
        last = attempts[-1]
        quad_stats = remesh_stats_view(stats, topo)
        objects_payload = []
        if lod_report is None:
            objects_payload.append({
                "name": kept.name,
                "role": "base",
                "faces": topo["faces"],
                "quads": topo["quads"],
                "tris": topo["triangle_count"],
            })
        else:
            for lod_obj, entry in zip(lod_objects, lod_report):
                lod_topo = _topology(lod_obj)
                objects_payload.append({
                    "name": lod_obj.name,
                    "role": f"lod{entry['level']}",
                    "faces": lod_topo["faces"],
                    "quads": lod_topo["quads"],
                    "tris": lod_topo["triangle_count"],
                })
        payload = {
            "ok": True,
            "request_id": request_id,
            "committed": True,
            "dry_run": False,
            "source": source_name,
            "source_faces": int(source_faces),
            "source_unchanged": True,
            "source_hash": before["hash"],
            "objects": objects_payload,
            "method_used": backend,
            "preset": preset,
            "retried": retried,
            "quad_quality": {
                "quad_frac": topo["quad_frac"],
                "tri_count": topo["tris_faces"],
                "ngon_count": topo["ngons"],
                "poles_3": topo["poles_3"],
                "poles_5plus": topo["poles_5plus"],
                "poles_per_1k_faces": topo["poles_per_1k_faces"],
            },
            "fidelity": {
                "hausdorff_m": last["hausdorff_m"],
                "hausdorff_limit_m": last["hausdorff_limit_m"],
                "hausdorff_rel": (float(last["hausdorff_m"]) / radius) if radius and last["hausdorff_m"] is not None else None,
                "hausdorff_rel_diagonal": last.get("hausdorff_rel_diagonal"),
                "radius_m": radius,
                "volume_delta_pct": last.get("volume_delta_pct"),
                "snapped": bool(last.get("snapped")),
                "snap_hausdorff_m": last.get("snap_hausdorff_m"),
                "raw_hausdorff_m": last.get("raw_hausdorff_m"),
                "error": last.get("error"),
            },
            "focus": focus_report,
            "transfer_normals": normals_report,
            "manifold": True,
            "adaptive": adaptive,
            "flow_applied": {
                "preserve_sharp": parsed_flow["preserve_sharp"],
                "preserve_boundary": parsed_flow["preserve_boundary"],
                "use_mesh_symmetry": parsed_flow["use_mesh_symmetry"],
                "sharp_deg": parsed_flow["sharp_deg"],
                "symmetry_requested": parsed_flow.get("symmetry_requested"),
            },
            "target": parsed_target,
            "prep": {
                "repair": "fallback" if isinstance(repair_report, dict) and repair_report.get("fallback") else (
                    "skipped" if repair_steps is None else "ran"
                ),
                "presmooth": smooth_report,
                "presimplify": simplify_report,
            },
            "remesh": quad_stats,
            "warnings": warnings,
            "attempts": attempts,
            "weft": stats.get("weft"),
        }
        if uv_block is not None:
            payload["uv"] = uv_block
        if bake_block is not None:
            payload["bake"] = bake_block
        if lod_report is not None:
            payload["lods"] = lod_report
        return payload
    finally:
        _discard(prep_obj)
        if attempt is not None and attempt is not kept:
            _discard(attempt)


def remesh_stats_view(stats: dict, topo: dict) -> dict:
    """JSON-safe slice of the QuadriFlow stats plus the gate topology."""
    kept = {
        "target_faces": int(stats["target_faces"]),
        "faces": int(stats["faces"]),
        "quads": int(stats["quads"]),
        "verts": int(stats["verts"]),
        "preserve_sharp": bool(stats["preserve_sharp"]),
        "preserve_boundary": bool(stats["preserve_boundary"]),
        "use_mesh_symmetry": bool(stats["use_mesh_symmetry"]),
        "seed": int(stats["seed"]),
        "closed_manifold": bool(topo["closed_manifold"]),
    }
    if "density" in stats:
        kept["density"] = stats["density"]
        kept["density_clamped"] = int(stats.get("density_clamped") or 0)
    if stats.get("use_mesh_curvature"):
        kept["use_mesh_curvature"] = True
    return kept
