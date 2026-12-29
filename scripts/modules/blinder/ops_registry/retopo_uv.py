# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Retopo, hero transfer, UV pipeline, and reference map tools."""

from __future__ import annotations

from ..meshtools.retopo import DESCRIPTION as _RETOPO_DESCRIPTION
from ..meshtools.uvpipe import DESCRIPTION as _UV_PIPELINE_DESCRIPTION
from ..uv_metric import DESCRIPTION as _UV_METRIC_DESCRIPTION
from ..uv_tube import DESCRIPTION as _UV_TUBE_DESCRIPTION
from ..uv_region import DESCRIPTION as _UV_REGION_DESCRIPTION
from ..uv_qa import DESCRIPTION as _UV_QA_DESCRIPTION
from ..meshtools.refmaps import DESCRIPTION as _REF_MAPS_DESCRIPTION
from ..refcompare import DESCRIPTION as _REF_COMPARE_DESCRIPTION
from .core import (
    Operation,
    _STRING,
    _BOOL,
    _UNIT,
    _NUMBER,
    _MAP_OR_SCALAR,
    _INT,
    _NAMES,
    _CONTROL,
    _BAKE,
    _vector,
    _INDEX,
    _USD_SHAPE,
    _GLTF_SURFACE,
    _CORNERS,
    _ANCHOR,
    _ANCHORS,
    _SAMPLE_FRAME,
    _FRAMES,
    _OBSTRUCTION_VIEW,
    _RENDER_MODE,
    _ATTRIBUTE_PROPS,
    _SCAN_VIEW,
    _SPECULAR_VIEW,
    _VIEW,
    _INTRINSICS,
    _DISTORTION,
    _BOARD_VIEW,
    _BUDGETS,
    _BASIS_TARGET,
    _DELIVERY,
    _SCULPT_RENDERS,
)


TOOLS = {
    "blinder_retopo": Operation(
        "meshtools.retopo",
        _RETOPO_DESCRIPTION,
        {
            "source": {**_STRING, "description": "Mesh object to retopologize. It is not modified."},
            "preset": {
                "type": "string",
                "enum": ["generic_quad", "groom_base", "deformation", "game_lod", "hard_surface", "sculpt_base"],
                "description": (
                    "Geometry preset. Default generic_quad. "
                    "game_lod remeshes LOD0, then builds a LOD chain. "
                    "When lods is omitted, game_lod uses ratios [1.0, 0.5, 0.25, 0.1] "
                    "and, when target is omitted, target ratio 0.25."
                ),
            },
            "method": {
                "type": "string",
                "enum": ["quadriflow", "voxel_quad", "decimate_tri", "learned"],
                "description": (
                    "Optional. Omitted uses backend weft (Weft v6.2 ONNX, --no-dino). "
                    "quadriflow selects the QuadriFlow fallback. learned returns DEPENDENCY_MISSING. "
                    "voxel_quad and decimate_tri return INVALID_PARAM."
                ),
            },
            "backend": {
                "type": "string",
                "enum": ["weft", "quadriflow"],
                "description": (
                    "weft (default) is Weft v6.2 ONNX with dino_tier off (--no-dino, no PyTorch). "
                    "quadriflow is the explicit QuadriFlow fallback. "
                    "An omitted backend falls back to QuadriFlow when Weft's model or native drivers are missing "
                    "and QuadriFlow is in the build. If neither is available the error is DEPENDENCY_MISSING."
                ),
            },
            "sharp_edges": {
                "description": (
                    "Weft sharp-edge lock. false disables automatic crease locking. "
                    "true or omitted keeps sharp_angle detection. "
                    "A list of [i, j] pairs marks edges of the prepared mesh (0-based) and still uses sharp_angle."
                ),
                "anyOf": [
                    {"type": "boolean"},
                    {
                        "type": "array",
                        "items": {
                            "type": "array",
                            "minItems": 2,
                            "maxItems": 2,
                            "items": {"type": "integer", "minimum": 0},
                        },
                    },
                ],
            },
            "sharp_angle": {
                "type": "number",
                "minimum": 0,
                "maximum": 180,
                "default": 90,
                "description": "Weft automatic crease angle in degrees, passed to ring_parameterizer. Default 90. 0 or 180 disables detection.",
            },
            "min_crease": {
                "type": "number",
                "minimum": 0,
                "default": 2,
                "description": "Weft minimum crease length in quad edges. Shorter chains are not locked. Default 2.",
            },
            "symmetry": {
                "type": "string",
                "enum": ["off", "auto", "force", "exact"],
                "default": "auto",
                "description": (
                    "Weft symmetry. off solves the full mesh with no partial-symmetry coupling. "
                    "auto (default) uses an X=0 half mesh when the source is already symmetric, otherwise the full mesh. "
                    "exact requires that X=0 symmetry or returns INVALID_PARAM. "
                    "force rotates the detected plane onto X=0, solves the half, mirrors, and restores the pose."
                ),
            },
            "quad_cleanup": {
                **_BOOL,
                "default": True,
                "description": "Weft quad cleanup. Default true. Keeps vertex valence at most 6.",
            },
            "planar_simplify": {
                "type": "string",
                "enum": ["off", "quads", "ngons"],
                "default": "off",
                "description": "Weft planar simplify. off (default), quads, or ngons.",
            },
            "planar_angle_deg": {
                "type": "number",
                "minimum": 0,
                "default": 1.5,
                "description": "Weft planar angle in degrees. Default 1.5.",
            },
            "planar_min_quads": {
                "type": "integer",
                "minimum": 1,
                "default": 25,
                "description": "Weft minimum quads in a planar patch. Default 25.",
            },
            "dino_tier": {
                "type": "string",
                "enum": ["off", "dinov2-small", "dinov2-base", "dinov2-large", "dinov2-giant"],
                "default": "off",
                "description": (
                    "Weft semantic tier. off (default) is ONNX --no-dino and does not import PyTorch. "
                    "dinov2-small, dinov2-base, dinov2-large, and dinov2-giant compute DINOv2 sem_feats "
                    "when an optional PyTorch environment, cached weights, and a Weft checkpoint are present. "
                    "A missing tier returns DEPENDENCY_MISSING with install steps and does not fall back to --no-dino or QuadriFlow."
                ),
            },
            "weft_checkpoint": {
                "type": "string",
                "minLength": 1,
                "description": (
                    "Optional path to v6_2_best_model.pt. Used only when dino_tier is not off. "
                    "Overrides BLINDER_WEFT_CHECKPOINT. The checkpoint holds sem_pca_mean, sem_pca_components, "
                    "or tier_adapters. It is not in the base bundle."
                ),
            },
            "dino_cache_dir": {
                "type": "string",
                "minLength": 1,
                "description": (
                    "Optional Hugging Face or torch.hub cache that holds the requested DINOv2 weights. "
                    "Overrides BLINDER_WEFT_DINO_CACHE. PyTorch itself comes from BLINDER_WEFT_TORCH_ENV "
                    "or an already-installed torch, never from the base Blinder prefix."
                ),
            },
            "weft_model": {
                "type": "object",
                "additionalProperties": False,
                "required": ["path"],
                "description": (
                    "Per-call Weft ONNX model. path is the model file. Optional sha256 is checked against "
                    "the file bytes. The model I/O is verified against MODEL_SPEC.json. A missing, invalid, "
                    "or mismatched model returns INVALID_PARAM. This is not weft_checkpoint, which is the "
                    "optional DINOv2 .pt file."
                ),
                "properties": {
                    "path": {"type": "string", "minLength": 1, "description": "Path to a Weft ONNX model."},
                    "sha256": {
                        "type": "string",
                        "minLength": 64,
                        "maxLength": 71,
                        "description": "Optional SHA-256 hex digest of the model file. A mismatch returns INVALID_PARAM.",
                    },
                },
            },
            "weft_field": {
                "type": "string",
                "minLength": 1,
                "description": (
                    "Path to a precomputed Weft direction-field .npz. Required key direction_u is (faces, 3) "
                    "in the prepared mesh loop-triangle order. Optional confidence and density_scale are length faces. "
                    "When set, Weft skips ONNX inference and remeshes from this field. A missing or invalid file "
                    "returns INVALID_PARAM. prep.repair then defaults off, and automatic presimplify is skipped "
                    "unless prep.presimplify_tris is set, so the field stays aligned to the source triangles. "
                    "dry_run checks that direction_u face count matches the mesh when repair is off and "
                    "presimplify_tris is omitted."
                ),
            },
            "time_limit": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 1200,
                "description": "Weft solver time limit in seconds. Default 1200. QuadriFlow rejects this key.",
            },
            "workers": {
                "type": "integer",
                "minimum": 1,
                "default": 2,
                "description": "Weft solver worker count passed to lcqremesh. Default 2. QuadriFlow rejects this key.",
            },
            "collar_sizes": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "integer", "minimum": 0},
                "description": (
                    "Optional lcqremesh collar_sizes override. Omitted leaves the native default [0, 4, 8, 12]. "
                    "QuadriFlow rejects this key."
                ),
            },
            "protrusion_collars": {
                **_BOOL,
                "description": (
                    "Optional lcqremesh protrusion_collars override. Omitted leaves the native default true. "
                    "QuadriFlow rejects this key."
                ),
            },
            "solver_symmetry": {
                **_BOOL,
                "description": (
                    "Optional lcqremesh symmetry.enabled override. This is the solver's own mirror symmetry, "
                    "not the Weft half-mesh symmetry mode. Omitted leaves the native default true. "
                    "QuadriFlow rejects this key."
                ),
            },
            "target": {
                "type": "object",
                "description": "Exactly one of faces, edge_length, ratio, tris. faces is the QuadriFlow face count. tris is a triangle budget (face target is tris/2).",
            },
            "density": {
                "type": "object",
                "description": (
                    "adaptive is 0..1 curvature adaptivity. It is unsupported when use_mesh_curvature is compiled out. "
                    "regions is [{region, scale}] with scale > 1 meaning smaller quads. "
                    "min_edge and max_edge are ignored."
                ),
            },
            "flow": {
                "type": "object",
                "description": (
                    "align_to other than none returns UNSUPPORTED_IN_V1 and does not remesh. "
                    "preserve can include boundary and sharp. symmetry true sets use_mesh_symmetry. "
                    "guides locks sharp edges, creases, or caller-supplied edge pairs and polylines "
                    "through the Weft sharp-edge file. true locks automatic creases. An object may set "
                    "sharp, creases, angle, edges ([[i, j], ...]), polylines ([[[x, y, z], ...], ...]), "
                    "and space (local or world). Polyline points are object-local by default. "
                    "space world transforms those points through the inverse of the source matrix_world "
                    "before Weft locks them. A list may mix [i, j] pairs and polylines. "
                    "pole_policy returns INVALID_PARAM."
                ),
            },
            "prep": {
                "type": "object",
                "description": (
                    "repair defaults to true (weld, degenerate edges under 0.0001 m, floaters, non-manifold, holes, normals) on a copy. "
                    "When weft_field is set, repair defaults off unless prep.repair is passed. "
                    "presmooth is {iterations}. presimplify_tris decimates the copy when it is denser than that. "
                    "Automatic presimplify is skipped when weft_field is set and presimplify_tris is omitted."
                ),
            },
            "output": {
                "type": "object",
                "description": "name for the new object, collection, and hide_source (default false).",
            },
            "focus": {
                "type": "object",
                "description": (
                    "Local quad refinement after the snap. masks are vertex group or sculpt mask names on the source. "
                    "levels is 1 or 2. Masked faces are subdivided and the ring around them becomes a 2:1 quad step-down when it pairs, otherwise a 3:1 step. A second level refines the interior of that patch. "
                    "New vertices are shrinkwrapped onto the source and smoothed lightly. "
                    "With no masks, the worst-error patch is refined. "
                    "Omitted focus refines that patch only when Hausdorff misses the gate of 0.5% of the object-space radius, or the override from max_hausdorff_m or max_hausdorff_rel. "
                    "The result is kept when it is closer or it clears a missed gate, and the mesh stays quads and manifold."
                ),
            },
            "transfer_normals": {
                **_BOOL,
                "description": (
                    "Copy the source mesh's custom split normals onto the result loops. "
                    "A source without that layer contributes its vertex normals. Positions do not move. "
                    "A baked normal_tangent map is linked into the result material, which QA beauty renders use. "
                    "Clay renders sample that same map."
                ),
            },
            "uv": {
                "description": (
                    "false or omitted: do not unwrap. A source UV layer then adds a UV_LOST warning. "
                    "An object is blinder_uv_pipeline params (preset, seams, unwrap, scale, pack, layer, verify) "
                    "run on the new object after the remesh. There is no second unwrap."
                ),
                "anyOf": [
                    {"const": False},
                    {
                        "type": "object",
                        "properties": {
                            "preset": {"type": "string"},
                            "seams": {"type": "object"},
                            "unwrap": {"type": "object"},
                            "scale": {"type": "object"},
                            "pack": {"type": "object"},
                            "layer": {"type": "string"},
                            "verify": {"type": "object"},
                        },
                    },
                ],
            },
            "bake": {
                "description": (
                    "false or omitted: do not bake. Otherwise, after UVs exist, bake from the untouched source onto the new object. "
                    "maps: normal_tangent, displacement, ao, and curvature go through blinder_sculpt_transfer bake "
                    "(bake_transfer_maps). base_color, metallic, roughness, and opacity go through blinder.bake.bake_pbr "
                    "with source_objects set to the untouched source. The low mesh is the bake target and must already have UVs. "
                    "pack may be orm, mrao, or unity_mask. ORM packing writes R=AO, G=roughness, B=metallic and bakes any of "
                    "those channels that the request omitted. "
                    "resolution is a number or [width, height]. "
                    "cage is {extrusion, max_ray_distance} in metres. "
                    "Omitted cage uses extrusion 1% of the new object's world bounding-box diagonal and max_ray_distance 2%. "
                    "format png. normal_green +y is OpenGL and -y is DirectX. "
                    "The result lists each map's name, path, width, and height. A failed bake is an error on this result. "
                    "normal_tangent is also stored on the result and linked into its material for QA beauty and clay renders."
                ),
                "anyOf": [
                    {"const": False},
                    {
                        "type": "object",
                        "properties": {
                            "maps": {
                                "type": "array",
                                "minItems": 1,
                                "items": {
                                    "type": "string",
                                    "enum": [
                                        "normal_tangent",
                                        "displacement",
                                        "ao",
                                        "curvature",
                                        "base_color",
                                        "metallic",
                                        "roughness",
                                        "opacity",
                                    ],
                                },
                            },
                            "resolution": {
                                "anyOf": [
                                    {"type": "integer", "minimum": 4},
                                    {
                                        "type": "array",
                                        "minItems": 2,
                                        "maxItems": 2,
                                        "items": {"type": "integer", "minimum": 4},
                                    },
                                ],
                            },
                            "cage": {"type": "object"},
                            "samples": {"type": "integer", "minimum": 1},
                            "margin_px": {"type": "integer", "minimum": 0},
                            "output_dir": {"type": "string", "minLength": 1},
                            "format": {"type": "string", "enum": ["png"]},
                            "normal_green": {"type": "string", "enum": ["+y", "-y"]},
                            "pack": {
                                "type": "string",
                                "enum": ["orm", "mrao", "unity_mask"],
                                "description": (
                                    "Optional packed texture. orm is R=AO, G=roughness, B=metallic. "
                                    "mrao and unity_mask use the same bake_pbr presets. "
                                    "Missing ao, roughness, or metallic channels are baked so the packed file can be written."
                                ),
                            },
                        },
                    },
                ],
            },
            "lod_mode": {
                "type": "string",
                "enum": ["collapse", "quad"],
                "description": (
                    "collapse (default) uses collapse decimate. "
                    "quad keeps quads with limited dissolve and join_triangles, then collapse if the count does not drop."
                ),
            },
            "lods": {
                "type": "array",
                "minItems": 1,
                "description": (
                    "LOD chain built from the retopo mesh. Each entry is a ratio in (0, 1] relative to LOD0, "
                    "an integer >= 4 as a target triangle count, or an object with exactly one of "
                    "ratio, target_faces, target_tris, faces, tris, plus optional name or suffix. "
                    "preset game_lod uses [1.0, 0.5, 0.25, 0.1] when lods is omitted. "
                    "LOD0 is the retopo result. Later levels are collapse-decimated copies that keep UVs when LOD0 has them. "
                    "Objects share the result collection and parent and are named <out>_LOD0, <out>_LOD1, ... "
                    "unless a spec sets name or suffix. The result lods array reports name, level, vertices, faces, "
                    "triangles, ratio, and hausdorff_m versus LOD0."
                ),
                "items": {
                    "anyOf": [
                        {"type": "number", "exclusiveMinimum": 0, "maximum": 1},
                        {"type": "integer", "minimum": 4},
                        {
                            "type": "object",
                            "properties": {
                                "suffix": {"type": "string", "minLength": 1},
                                "name": {"type": "string", "minLength": 1},
                                "ratio": {"type": "number", "exclusiveMinimum": 0, "maximum": 1},
                                "target_faces": {"type": "integer", "minimum": 4},
                                "target_tris": {"type": "integer", "minimum": 4},
                                "faces": {"type": "integer", "minimum": 4},
                                "tris": {"type": "integer", "minimum": 4},
                            },
                        },
                    ],
                },
            },
            "max_hausdorff_m": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": (
                    "Optional absolute Hausdorff gate in meters. Replaces the default gate of "
                    "0.5% of the object-space radius. If max_hausdorff_rel is also set, the "
                    "stricter (smaller) meter limit is used. The success report and QUALITY_GATE "
                    "details include the limit that was applied."
                ),
            },
            "max_hausdorff_rel": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": (
                    "Optional Hausdorff gate as a positive fraction of the object-space radius. "
                    "0.005 is the default gate of 0.5% of the object-space radius. "
                    "If max_hausdorff_m is also set, the stricter (smaller) meter limit is used. "
                    "The success report and QUALITY_GATE details include the limit that was applied."
                ),
            },
            "dry_run": {
                **_BOOL,
                "description": "Validate and return the plan. Creates no object. The target/4 quality probe is not run.",
            },
            "seed": {"type": "integer", "default": 0, "description": "QuadriFlow seed."},
            "request_id": {**_STRING, "description": "Echoed."},
        },
        ("source",),
    ),
    "blinder_hero_transfer": Operation(
        "meshtools.hero_transfer",
        "Finish a quad cage against a high-res source. "
        "Outward normals are repaired without changing faces. "
        "The cage is shrinkwrapped onto the source and surface distance is reported. "
        "Missing UVs are packed, then maps are baked onto a Principled material. "
        "normal, displacement, ao, and curvature go through sculpt transfer. "
        "base_color, metallic, roughness, and opacity go through bake_pbr from the untouched source. "
        "pack may be orm, mrao, or unity_mask. "
        "glTF and USDZ are written, and a 4-view contact sheet is optional.",
        {
            "cage": {**_STRING, "description": "Quad cage mesh object name."},
            "source": {**_STRING, "description": "High-res source mesh object name."},
            "output_dir": {**_STRING, "description": "Directory for maps and exports."},
            "maps": {
                "type": "array",
                "items": {
                    "type": "string",
                    "enum": [
                        "normal",
                        "displacement",
                        "ao",
                        "curvature",
                        "base_color",
                        "metallic",
                        "roughness",
                        "opacity",
                    ],
                },
                "description": (
                    "Maps to bake. Default is normal, displacement, ao, and curvature. "
                    "base_color, metallic, roughness, and opacity are baked with bake_pbr."
                ),
            },
            "pack": {
                "type": "string",
                "enum": ["orm", "mrao", "unity_mask"],
                "description": (
                    "Optional packed texture. orm is R=AO, G=roughness, B=metallic. "
                    "Missing ao, roughness, or metallic channels are baked so the packed file can be written."
                ),
            },
            "width": {"type": "integer", "minimum": 4, "description": "Bake width. Default 64."},
            "height": {"type": "integer", "minimum": 4, "description": "Bake height. Default 64."},
            "samples": {"type": "integer", "minimum": 1, "description": "Bake samples. Default 4."},
            "contact_sheet": {**_BOOL, "description": "Render a 4-view QA sheet. Default false."},
            "export": {**_BOOL, "description": "Write GLB and USDZ. Default true."},
        },
        ("cage", "source", "output_dir"),
    ),
    "blinder_uv_metric": Operation(
        "meshtools.uv_metric",
        _UV_METRIC_DESCRIPTION,
        {
            "objects": {
                "type": "array",
                "minItems": 1,
                "items": _STRING,
                "description": "Mesh object names. unwrap and normalize edit each mesh in place.",
            },
            "action": {
                "type": "string",
                "enum": ["unwrap", "normalize"],
                "description": (
                    "unwrap writes one planar island per face at the target density. "
                    "normalize scales existing UV islands to that density. Default unwrap."
                ),
            },
            "density": {
                **_NUMBER,
                "description": "Target texels per world metre. Default 512.",
            },
            "texture_size": {
                **_NUMBER,
                "description": "Square texture size used by density = texture_size * sqrt(uv_area / world_area). Default 1024.",
            },
            "uv_layer": {**_STRING, "description": "UV map to write or scale. Omitted uses the active map, or creates UVMap."},
            "request_id": {**_STRING, "description": "Echoed."},
        },
        ("objects",),
    ),
    "blinder_uv_tube": Operation(
        "meshtools.uv_tube",
        _UV_TUBE_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object. The named faces, or the whole mesh, are edited in place."},
            "faces": {
                "type": "array",
                "items": {**_INT, "minimum": 0},
                "description": "Optional face indices of the tube region. Omitted uses every face.",
            },
            "centerline": {
                "type": "array",
                "minItems": 2,
                "items": _vector(3),
                "description": "Optional world-space centerline samples. Omitted extracts a centerline from the region.",
            },
            "seam": {
                **_vector(3),
                "description": "World direction naming the seam side. Default [1, 0, 0].",
            },
            "density": {**_NUMBER, "description": "Target texels per world metre. Default 512."},
            "texture_size": {
                **_NUMBER,
                "description": "Square texture size used by density = texture_size * sqrt(uv_area / world_area). Default 1024.",
            },
            "uv_layer": {**_STRING, "description": "UV map to write. Omitted uses the active map, or creates UVMap."},
            "pattern_repeat": {
                **_NUMBER,
                "description": "Optional pattern repeat in world metres. Off by default. When set, U is in repeats, centered on zero, and spans one whole number of repeats from the median circumference. V is arc length divided by pattern_repeat, so one UV unit is one repeat. In that mode V is one value per vertex, including past an open centerline end and on a closed end cap. Density varies with taper. Must be positive.",
            },
            "request_id": {**_STRING, "description": "Echoed."},
        },
        ("object",),
    ),
    "blinder_uv_region": Operation(
        "meshtools.uv_region",
        _UV_REGION_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object. Edited in place."},
            "regions": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["faces", "projection"],
                    "properties": {
                        "name": _STRING,
                        "label": _STRING,
                        "faces": {"type": "array", "minItems": 1, "items": {**_INT, "minimum": 0}},
                        "projection": {"type": "string", "enum": ["cylinder", "tube", "radial"]},
                    },
                },
                "description": "Optional caller regions. Omitted detects body, spout, handle, and lid from geometry.",
            },
            "density": {**_NUMBER, "description": "Target texels per world metre. Default 512."},
            "texture_size": {
                **_NUMBER,
                "description": "Square texture size used by density = texture_size * sqrt(uv_area / world_area). Default 1024.",
            },
            "uv_layer": {**_STRING, "description": "UV map to write. Omitted uses the active map, or creates UVMap."},
            "seam": {**_vector(3), "description": "World direction naming the seam side. Default [1, 0, 0]."},
            "request_id": {**_STRING, "description": "Echoed."},
        },
        ("object",),
    ),
    "blinder_uv_qa": Operation(
        "meshtools.uv_qa",
        _UV_QA_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object with a UV map. Materials and render settings are restored."},
            "regions": {
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["faces"],
                    "properties": {
                        "name": _STRING,
                        "label": _STRING,
                        "faces": {"type": "array", "minItems": 1, "items": {**_INT, "minimum": 0}},
                    },
                },
                "description": "Optional regions to score. Omitted scores the whole mesh as one region.",
            },
            "output_path": {**_STRING, "description": "PNG path for the checker sheet. Default a file under /tmp."},
            "texture_size": {
                **_NUMBER,
                "description": "Square texture size used by density = texture_size * sqrt(uv_area / world_area). Default 1024.",
            },
            "cell_px": {"type": "integer", "minimum": 16, "description": "Contact-sheet cell size. Default 96."},
            "samples": {"type": "integer", "minimum": 1, "description": "Cycles samples per view. Default 2."},
            "request_id": {**_STRING, "description": "Echoed."},
        },
        ("object",),
    ),
    "blinder_uv_pipeline": Operation(
        "meshtools.uv_pipeline",
        _UV_PIPELINE_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object. Edited in place. dry_run restores UV layers, coordinates, and seams."},
            "preset": {
                "type": "string",
                "enum": ["box", "angle", "cylinder", "sphere", "unwrap"],
                "description": (
                    "Chooses existing blinder_uv actions. box is cube_project. "
                    "angle is smart_project at 66 degrees. cylinder and sphere are those projections. "
                    "unwrap is uv_unwrap. An explicit seams object overrides the preset."
                ),
            },
            "seams": {
                "type": "object",
                "description": (
                    "strategy auto or angle calls uv_smart_project. "
                    "projection kind box, cylinder, or sphere calls that project action. planar returns INVALID_PARAM. "
                    "from_edges marks edges, from_parts marks region boundaries, then uv_unwrap. "
                    "curvature uses smart_project and is reported in limits. "
                    "angle_deg defaults to 66. seam_hidden_bias is reported and not applied."
                ),
            },
            "unwrap": {
                "type": "object",
                "description": (
                    "method angle_based, conformal, or minimum_stretch is passed to uv_unwrap. "
                    "iterations calls uv_minimize_stretch after minimum_stretch. "
                    "fill_holes is not an argument of uv_unwrap and is reported in limits."
                ),
            },
            "scale": {
                "type": "object",
                "description": (
                    "mode uniform calls uv_average_islands_scale. "
                    "texel_density and relative call uv_set_texel_density. "
                    "texel_per_m defaults to 512 at resolution 1024 when mode is texel_density. "
                    "resolution is a number or [width, height]; a pair uses the shorter side. "
                    "weights is [{region, factor}] on faces whose every corner weight is >= 0.5. "
                    "A region that covers no complete face is reported in limits. "
                    "match_to copies another object's median texel density. Do not pass it with texel_per_m."
                ),
            },
            "pack": {
                "type": "object",
                "description": (
                    "uv_pack_islands. margin_px defaults to 4 and, with padding_px, is divided by the texture resolution. "
                    "rotate defaults to false. 90 enables rotation and is not locked to 90 degree steps. "
                    "to_bounds defaults to true. method is reported and not applied. "
                    "tiles is a count or {udim: [1001, ...]} and packs across those UDIM tiles. "
                    "mirror_overlap true returns INVALID_PARAM."
                ),
            },
            "layer": {
                **_STRING,
                "description": (
                    "UV map to edit. Omitted keeps the active map and does not rename it. "
                    "A mesh with no UV map gets UVMap. Naming a layer selects or creates it and leaves existing names unchanged."
                ),
            },
            "verify": {
                "type": "object",
                "description": (
                    "max_stretch, min_coverage, and max_density_variation are checked against uv_quality numbers. "
                    "A miss is a VERIFY_MISSED warning and still returns the numbers. renders returns INVALID_PARAM."
                ),
            },
            "dry_run": {
                **_BOOL,
                "default": False,
                "description": "Run the pipeline and restore the mesh. committed is false.",
            },
            "request_id": {**_STRING, "description": "Echoed."},
        },
        ("object",),
    ),
    "blinder_ref_maps": Operation(
        "meshtools.ref_maps",
        _REF_MAPS_DESCRIPTION,
        {
            "action": {
                "type": "object",
                "description": (
                    "Exactly one of sample, inspect, edit, export, to_groom. "
                    "sample writes visible mesh attributes (default prefix ref_): "
                    "ref_color, ref_density, ref_length, ref_direction, ref_confidence, ref_length_source. "
                    "They are not exported. Color is sampled from reference images through the camera projection. "
                    "Direction is a structure tensor at scale_px, lifted to the tangent plane, and averaged with "
                    "doubled-angle tensors. The sign comes from priors.direction_root. "
                    "textures and export need a UV map and return NO_UV when the mesh has none. "
                    "to_groom is route (a): it builds guide curves from direction, length, and density and describes "
                    "a blinder_groom_guides call. dry_run returns guide_count and that call and creates no curves."
                ),
                "properties": {
                    "sample": {
                        "type": "object",
                        "description": (
                            "object, references[{image, camera, mask, weight, name, white_balance, exposure, role}], "
                            "kind, maps, region, regions, priors, blend, fill, color, direction, density, length, "
                            "attributes, textures, verify, write, dry_run, request_id."
                        ),
                    },
                    "inspect": {
                        "type": "object",
                        "description": "object and optional maps. Stats of attributes already on the mesh. Warns MAPS_STALE when the surface revision changed.",
                    },
                    "edit": {
                        "type": "object",
                        "description": "object, map, region, op set|scale|blend|smooth|clamp|symmetrize, value, amount.",
                    },
                    "export": {
                        "type": "object",
                        "description": "object, maps, resolution, uv, dir, format png|exr, margin_px. Returns NO_UV without a UV map.",
                    },
                    "to_groom": {
                        "type": "object",
                        "description": (
                            "object, optional groom, optional mapping, dry_run. "
                            "dry_run reports guide_count and the blinder_groom_guides call and does not create curves or touch groom state."
                        ),
                    },
                },
            },
        },
        ("action",),
    ),
    "blinder_ref_compare": Operation(
        "refcompare.run",
        _REF_COMPARE_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object name to render at 64 px. Not needed when candidate is given."},
            "reference": {
                "type": "object",
                "additionalProperties": False,
                "required": ["image"],
                "properties": {
                    "image": {**_STRING, "description": "Reference image path."},
                    "landmarks": {"type": "array", "items": {"type": "object"}, "description": "[{reference: [x, y], candidate: [x, y]}], top-left pixels."},
                },
            },
            "candidate": {**_STRING, "description": "Candidate image path. When omitted the object is rendered once."},
            "align": {
                "description": "none (no new alignment), landmarks, or camera (bbox or landmark align). fit and manual are later.",
                "anyOf": [{"type": "string"}, {"type": "object"}],
            },
            "overlay": {**_STRING, "description": "Directory for the overlay images from blinder_compare_images."},
            "request_id": _STRING,
        },
        ("reference",),
        read_only=True,
    ),
}
