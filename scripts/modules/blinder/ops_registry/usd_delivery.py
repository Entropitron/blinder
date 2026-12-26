# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""USD authoring, stage edits, realtime analysis, and LOD derivation tools."""

from __future__ import annotations

from .. import usd_author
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
    "blinder_derive_pose_lod": Operation(
        "pose_lod.derive",
        "Derive a new sibling .blinder.json from the exact loaded skinned mesh recipe. Supply 1–10 "
        "representative pose frames. Retain original skin rows, chart seams and material boundaries. "
        "Use protect_materials to lock contact geometry. No morphs or additional modifiers. Check "
        "target_met; the requested per-material triangle ratio is not guaranteed.",
        {"filepath": _STRING, "output": _STRING, "target": _STRING, "protect_materials": _NAMES,
         "frames": {"type": "array", "items": _INT, "minItems": 1, "maxItems": 10},
         "max_deviation": {"type": "number", "exclusiveMinimum": 0,
                           "description": "Optional local-unit distance at vertices and face centers, both "
                                          "directions, on the supplied frames. Retries with additional locks."},
         "ratio": {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 1, "default": .5},
         "error_limit": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "default": .02}},
        ("filepath", "output", "target", "frames"),
    ),
    "blinder_derive_rigid_lod": Operation(
        "rigid_lod.derive",
        "Derive a new sibling .blinder.json from the exact loaded rigid assembly. Each part supplies its "
        "triangle ratio, attribute error limit and optional protected vertex indices. Materials under "
        "small_material_triangles stay locked. Morph deltas are remapped sparsely; object animation is "
        "copied unchanged. Face groups, sharp edges, authored UVs and used material slots are kept, or "
        "the write is refused. Skins are not rewritten. Check target_met per part; fewer triangles can "
        "still miss the requested ratio.",
        {"filepath": _STRING, "output": _STRING,
         "frames": {"type": "array", "items": _INT, "minItems": 1, "maxItems": 10},
         "parts": {"type": "array", "minItems": 1, "items": {
             "type": "object", "additionalProperties": False, "required": ["name", "ratio", "error_limit"],
             "properties": {
                 "name": _STRING,
                 "ratio": {"type": "number", "exclusiveMinimum": 0, "exclusiveMaximum": 1},
                 "error_limit": {"type": "number", "exclusiveMinimum": 0, "maximum": 1},
                 "max_deviation": {"type": "number", "exclusiveMinimum": 0,
                                   "description": "Optional local-unit distance limit sampled at vertices and "
                                                  "triangle centers in both directions on the supplied frames."},
                 "protect": {"type": "array", "items": {"type": "integer", "minimum": 0},
                             "description": "Vertex indices that must survive."},
             },
         }},
         "small_material_triangles": {
             "type": "integer", "minimum": 0, "default": 24,
             "description": "Lock every vertex of a material with fewer triangles than this. Zero disables it.",
         }},
        ("filepath", "output", "frames", "parts"),
    ),
    "blinder_analyze_realtime": Operation(
        "realtime.analyze",
        "Inspect a written glTF or GLB for topology, instancing, skin, draw and texture costs. "
        "Report unknown metrics and budget violations. This does not measure actual frame time.",
        {"filepath": _STRING, "scene": _INT, "budgets": _BUDGETS, "generate_mips": _BOOL,
         "basis_target": _BASIS_TARGET},
        ("filepath",), read_only=True,
    ),
    "blinder_create_stage": Operation(
        "usd_author.create_stage",
        "Create a new native USDA or USDC file directly from ordered prims. No live scene changes. "
        "Reference and Payload compose a local asset_path (relative to output), optionally targeting "
        "target_prim and overriding matching custom attributes. Scale multiplies the destination/source "
        "time-code rate ratio; offset is added last. time_codes_per_second defaults to fps. "
        "On Mesh, Points and BasisCurves add ordered point_samples to default points for fixed-count "
        "deformation with sampled extents. For Cube, Sphere, Cone, Plane, Cylinder, Capsule, Cylinder_1 "
        "and Capsule_1, set positive dimensions in stage units. Optional dimension_samples supply time "
        "and all dimensions at each key. Axis is fixed. CylinderLight, DomeLight and DomeLight_1 extend "
        "UsdLux lighting; Class prims with inherits and specializes compose LIVRPS overrides. "
        "Omit explicit normals on a deforming mesh. "
        "Mesh face subsets use the materialBind family as partition or nonOverlapping and stay "
        "unbound until a finish targets those subset paths. "
        "Define parents before children. Use indexed mesh primvars for UVs, typed custom attributes "
        "for game data, and ordered xform_ops with samples in stage time codes. BasisCurves default to "
        "linear; cubic requires a basis (bezier, bspline or catmullRom). Set widths_interpolation for "
        "varying widths at segment boundaries. Use pinned wrap for bspline or catmullRom to reach both ends.",
        usd_author.PROPERTIES, usd_author.REQUIRED,
    ),
    "blinder_build_usd_clips": Operation(
        "usd_clips.build",
        "Split a self-contained animated USD layer with one default root prim into a new portable "
        "directory. Open stage.usda; keep its topology, manifest and USDC segments together. "
        "Each segment spans samples_per_clip distinct source time intervals, plus bracketing keys. "
        "Single keys and defaults stay in topology. No resampling, flattening or live scene changes.",
        {"filepath": _STRING, "output_dir": _STRING,
         "samples_per_clip": {"type": "integer", "minimum": 1, "default": 24}},
        ("filepath", "output_dir"),
    ),
    "blinder_bind_usd_skin": Operation(
        "usd_bind.bind_skin",
        "Add a Skeleton under an existing unrigged Xform, promoting that parent to SkelRoot in a new "
        "stronger layer. Supply parent-first joint paths, local rest TRS in stage units, and static mesh "
        "bindings beneath the root. Use one rigid_joint, weights in point order, or sparse weight_locks "
        "on every island for harmonic interpolation over edges (max_influences defaults to 4). "
        "Use 1-8 distinct influences per row summing to one. Optional blend_shapes use mesh-local offsets in point "
        "order or sparse increasing point_indices. Bind space is computed from mesh transforms. "
        "Use blinder_edit_usd_motion with new_takes to animate.",
        {"filepath": _STRING, "output_layer": _STRING, "skeleton_path": _STRING,
         "joints": {"type": "array", "minItems": 1, "maxItems": 4096, "items": {
             "type": "object", "additionalProperties": False, "required": ["joint", "translation"],
             "properties": {"joint": _STRING, "translation": _vector(3), "rotation_xyzw": _vector(4),
                            "scale": _vector(3)}}},
         "bindings": {"type": "array", "minItems": 1, "maxItems": 256, "items": {
             "type": "object", "additionalProperties": False, "required": ["mesh_path"],
             "properties": {"mesh_path": _STRING, "rigid_joint": _STRING,
                            "max_influences": {**_INT, "minimum": 1, "maximum": 8},
                            "weight_locks": {"type": "array", "minItems": 1, "items": {
                                "type": "object", "additionalProperties": False, "required": ["vertices", "weights"],
                                "properties": {"vertices": {"type": "array", "items": _INDEX, "minItems": 1},
                                               "weights": {"type": "object", "additionalProperties": _UNIT}}}},
                            "blend_shapes": {"type": "array", "minItems": 1, "maxItems": 256, "items": _USD_SHAPE},
                            "weights": {"type": "array", "minItems": 1, "maxItems": 1000000, "items": {
                                "type": "array", "minItems": 1, "maxItems": 8, "items": {
                                    "type": "object", "additionalProperties": False,
                                    "required": ["joint", "weight"],
                                    "properties": {"joint": _STRING, "weight": _UNIT}}}}}}}},
        ("filepath", "output_layer", "skeleton_path", "joints", "bindings"),
    ),
    "blinder_sample_usd_motion": Operation(
        "usd_motion.sample_motion",
        "Read local joint translation (stage units), rotation_xyzw, scale and expression weight arrays "
        "in requested token order at stage time_codes. Omit both selectors for all animation channels. "
        "At most 16384 channel-time pairs. For posed world points use blinder_sample_usd_vertices.",
        {"filepath": _STRING, "animation_path": _STRING, "joints": _NAMES, "blend_shapes": _NAMES,
         "time_codes": {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 256}},
        ("filepath", "animation_path", "time_codes"), read_only=True,
    ),
    "blinder_edit_usd_motion": Operation(
        "usd_motion.edit_motion",
        "Patch named SkelAnimation keys into a new stronger USD layer. Supply an animation prim path, "
        "stage time code and either an exact joint token with local translation (stage units), unit "
        "rotation_xyzw or scale, or a blend_shape token and weight. Values replace, not offset. "
        "Rewrites the composed samples of touched array properties, including value clips, preserving "
        "other channels and original knots. Use new_takes to bind a new action directly below each selected "
        "skeleton, initialized from rest transforms and zero blend weights. Optional time_range changes "
        "the stage playback range for new takes. Optional bounds replaces each named SkelRoot extent "
        "with a local union of mesh poses at default, keys and substeps across the playback range. "
        "max_step is in time codes (default 0.5), padding in stage units. Not a continuous bound.",
        {"filepath": _STRING, "output_layer": _STRING, "time_range": _vector(2),
         "bounds": {"type": "object", "additionalProperties": False, "required": ["root_paths"],
                    "properties": {"root_paths": {"type": "array", "minItems": 1, "maxItems": 64,
                                                  "items": _STRING},
                                   "max_step": {**_NUMBER, "exclusiveMinimum": 0},
                                   "padding": {**_NUMBER, "minimum": 0}}},
         "new_takes": {"type": "array", "minItems": 1, "maxItems": 64, "items": {
             "type": "object", "additionalProperties": False, "required": ["animation_path", "skeleton_path"],
             "properties": {"animation_path": _STRING, "skeleton_path": _STRING}}},
         "edits": {"type": "array", "minItems": 1, "maxItems": 4096, "items": {
             "type": "object", "additionalProperties": False, "required": ["animation_path", "time"],
             "properties": {"animation_path": _STRING, "time": _NUMBER, "joint": _STRING,
                            "translation": _vector(3), "rotation_xyzw": _vector(4), "scale": _vector(3),
                            "blend_shape": _STRING, "weight": _NUMBER},
         }}},
        ("filepath", "output_layer", "edits"),
    ),
    "blinder_package_usdz": Operation(
        "usd_package.package_usdz",
        "Pack an existing local USD, USDA or USDC stage, its layers, value clips and textures into "
        "asset.usdz in a new output directory without flattening. Supply project_root if inputs "
        "extend beyond the root layer's directory. Use trusted files: OpenUSD resolves dependencies "
        "before the inclusion check. Runs the installed validators. Omit profile for a generic USDZ. "
        "Set profile to realitykit to also enforce Apple RealityKit, Quick Look, and visionOS checks.",
        {
            "filepath": _STRING, "output_dir": _STRING, "project_root": _STRING,
            "profile": {
                **_STRING,
                "description": "Optional USDZ delivery profile. realitykit, apple, quicklook, visionos, or usd_arkit "
                               "runs Apple RealityKit checks after packaging. Omit for the generic USDZ package. "
                               "webgl, unreal, unity, and print3d are verify-only profiles for blinder_verify_delivery.",
            },
            "limits": {
                "type": "object", "additionalProperties": False,
                "description": "Optional tighter RealityKit budgets. Requires profile.",
                "properties": {
                    "max_texture_resolution": {"type": "integer", "minimum": 0},
                    "max_textures": {"type": "integer", "minimum": 0},
                    "max_texture_memory_bytes": {"type": "integer", "minimum": 0},
                    "max_joints": {"type": "integer", "minimum": 0},
                    "max_influences": {"type": "integer", "minimum": 0},
                    "max_blendshapes": {"type": "integer", "minimum": 0},
                    "max_spatial_audio": {"type": "integer", "minimum": 0},
                    "max_physics_bodies": {"type": "integer", "minimum": 0},
                    "max_colliders": {"type": "integer", "minimum": 0},
                },
            },
            "strict": {
                "type": "boolean", "default": True,
                "description": "When a RealityKit profile is set, fail packaging if any profile check fails.",
            },
        },
        ("filepath", "output_dir"),
    ),
    "blinder_compile_usd_morph": Operation(
        "usd_morph.compile_morph",
        "Convert one smooth USD mesh point cache (including USDZ value clips) to a new self-contained "
        "animated GLB. Fixed triangles/quads, static transforms, optional st and six-map Preview Surface. "
        "Bound position and smooth normal errors at keys and interval midpoints in Y-up metres. "
        "Keep scalar game: attributes as node extras. No authored normals, skinning or material subsets. "
        "Omitting displacement requires approval. Set max_targets to the player's limit. "
        "Check max_active_targets and weight_range; playback may require negative weights or weights above one.",
        {"filepath": _STRING, "prim_path": _STRING, "output_path": _STRING,
         "max_targets": {"type": "integer", "minimum": 1, "maximum": 32, "default": 8},
         "max_error_m": {"type": "number", "exclusiveMinimum": 0, "default": .0005},
         "max_normal_degrees": {"type": "number", "exclusiveMinimum": 0, "maximum": 180, "default": 3},
         "allow_displacement_loss": _BOOL, "budgets": _BUDGETS},
        ("filepath", "prim_path", "output_path"),
    ),
    "blinder_validate_stage": Operation(
        "stage_validation.validate_stage",
        "Run the installed OpenUSD validators on a USD/USDA/USDC/USDZ stage with payloads and current "
        "variants. Return issue IDs, paths, counts and the exact checks run. Unavailable or missing "
        "required validators fail the check. strict also fails warnings. Not a playback check.",
        {"filepath": _STRING, "required_validators": _NAMES, "strict": _BOOL,
         "max_issues": {"type": "integer", "minimum": 0, "maximum": 500}},
        ("filepath",), read_only=True,
    ),
    "blinder_bind_usd_finish": Operation(
        "usd_finish.bind",
        "Bind a new UsdPreviewSurface to mesh prims or materialBind face subsets in a new stronger "
        "layer, without flattening. Subset targets must already exist and pass family validation. "
        "Pass the pbr object from generate_surface. Texture paths become relative, not copied. "
        "Height is centered at 0.5. Convert pbr.height_scale from metres using metersPerUnit, or "
        "override with height_scale in stage units (including zero). Defaults to zero if neither "
        "is supplied. Use OpenGL normals.",
        {"filepath": _STRING, "output_layer": _STRING, "material_path": _STRING, "targets": _NAMES,
         "uv": _STRING, "height_scale": {"type": "number", "minimum": 0},
         "pbr": {"type": "object", "additionalProperties": False, "properties": {
             "base_color": {"type": "array", "items": _UNIT, "minItems": 4, "maxItems": 4},
             "metallic": _UNIT, "roughness": _UNIT, "clearcoat": _UNIT, "clearcoatRoughness": _UNIT,
             "ior": {"type": "number", "minimum": 1},
             "normal_convention": {"type": "string", "const": "OPENGL"},
             "height_scale": {"type": "number", "minimum": 0},
             **{k + "_image": _STRING for k in ("base_color", "metallic", "roughness", "normal", "height", "ao")},
         }}},
        ("filepath", "output_layer", "targets", "material_path", "pbr"),
    ),
    "blinder_inspect_stage": Operation(
        "stage_edits.inspect_stage",
        "Inspect a composed USD layer stack, prims, variants, relationships, samples and transforms "
        "without converting or flattening it. Reference and payload arcs report authored layer_offset "
        "and composed time_to_stage (stage time = target time * scale + offset). "
        "Narrow by absolute prim_path and limit returned arrays.",
        {"filepath": _STRING, "prim_path": _STRING, "max_prims": _INT, "time_code": _NUMBER,
         "include_composition": _BOOL, "include_attributes": _BOOL, "include_relationships": _BOOL,
         "include_variants": _BOOL, "include_xform": _BOOL, "include_metadata": _BOOL,
         "max_samples": _INT, "max_array_items": _INT},
        ("filepath",), read_only=True,
    ),
    "blinder_sample_usd_attributes": Operation(
        "stage_edits.sample_attributes",
        "Seek specific USD attributes at stage time codes without enumerating the timeline. "
        "Pass absolute property paths, e.g. /Shot/Spray.points. Returns values, their resolution "
        "sources and newly used clip layers, which can include the declaration manifest. "
        "Limit paths × times to 2048 and paths × times × max_array_items to 32768. "
        "Use validate_stage separately to check all dependencies.",
        {"filepath": _STRING,
         "paths": {**_NAMES, "maxItems": 128},
         "time_codes": {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 128},
         "max_array_items": {"type": "integer", "minimum": 0, "maximum": 256, "default": 8}},
        ("filepath", "paths", "time_codes"), read_only=True,
    ),
    "blinder_sample_usd_curve": Operation(
        "usd_curve.sample",
        "Evaluate one strand of a composed BasisCurves prim in stage world coordinates. "
        "Use normalized parameters in [0,1] with equal intervals per segment, not arc length. "
        "Returns points, unit tangents (zero for stationary points) and optional local widths. "
        "Supports linear, cubic Bezier, B-spline and Catmull-Rom, periodic or nonperiodic, "
        "plus pinned B-spline and Catmull-Rom. "
        "Omit time_code for default values.",
        {"filepath": _STRING, "prim_path": _STRING,
         "curve_index": {"type": "integer", "minimum": 0, "default": 0}, "time_code": _NUMBER,
         "parameters": {"type": "array", "minItems": 1, "maxItems": 1024, "items": _UNIT}},
        ("filepath", "prim_path", "parameters"), read_only=True,
    ),
    "blinder_override_stage": Operation(
        "stage_edits.apply_sparse_overrides",
        "Author sparse overrides in a NEW USD layer that sublayers the source. A stronger attribute "
        "default masks weaker time samples. Set refresh_shape_extent on analytic shape edits to update "
        "local bounds at all composed dimension keys. Use existing prim paths. Edits never flatten the stage.",
        {"filepath": _STRING, "output_layer": _STRING, "relative_paths": _BOOL,
         "edits": {"type": "array", "minItems": 1, "items": {
             "type": "object", "required": ["prim_path"], "additionalProperties": False,
             "properties": {
                 "prim_path": _STRING, "metadata": {"type": "object"}, "xform": {"type": "object"},
                 "refresh_shape_extent": _BOOL,
                 "variant_selections": {"type": "object", "additionalProperties": _STRING},
                 "attributes": {"type": "array", "items": {
                     "type": "object", "required": ["name"],
                     "properties": {"name": _STRING, "type": _STRING, "value": {}, "custom": _BOOL,
                                    "variability": _STRING, "time_samples": {"type": "array"}},
                 }},
                 "relationships": {"type": "array", "items": {
                     "type": "object", "required": ["name", "targets"],
                     "properties": {"name": _STRING, "targets": {"type": "array", "items": _STRING},
                                    "mode": {"type": "string", "enum": ["prepend", "append", "set", "remove"]}},
                 }},
                 "domain": {"type": "object"},
             },
         }}}, ("filepath", "output_layer", "edits"),
    ),
    "blinder_generate_style": Operation(
        "stylize.generate_style",
        "Create a reusable Godot 4 shader, material and cel ramp plus an unlit glTF swatch. Choose a "
        "palette (anime, gouache, oil, watercolor, ink_wash, fresco, moss, sunset) or 2–8 shadow-to-light "
        "sRGB triples in [0,1]. Use the style document in blinder_derive_gltf for a flat-color fallback.",
        {"output_dir": _STRING, "profile": {"type": "string", "enum": ["cel", "toon", "painterly", "ink"]},
         "name": _STRING, "palette": {"anyOf": [_STRING, {"type": "array", "items": _vector(3),
                                                          "minItems": 2, "maxItems": 8}]},
         "bands": _INT, "rim": _UNIT, "rim_power": _NUMBER, "highlight": _UNIT, "highlight_size": _UNIT,
         "wrap": _UNIT, "painterly": _UNIT, "roughness": _UNIT, "seed": _INT, "size": _INT,
         "albedo": _vector(3), "rim_color": _vector(3), "highlight_color": _vector(3)}, ("output_dir",),
    ),
}
