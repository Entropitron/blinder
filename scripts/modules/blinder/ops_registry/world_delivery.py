# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""World streaming, glTF inspection, recipe revision, and asset delivery tools."""

from __future__ import annotations

from .. import gltf_document, gltf_extensions, gltf_materials, gltf_optics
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
    "blinder_verify_runtime": Operation(
        "runtime_metadata.verify",
        "Verify an exported asset's SHA-256, stable IDs and embedded components against its .runtime.json sidecar.",
        {"filepath": _STRING, "sidecar_path": _STRING}, ("filepath",), read_only=True,
    ),
    "blinder_compile_actors": Operation(
        "actors.compile_actors",
        "Plan or publish an always-resident crowd or traffic layer alongside streamed cells. Each self-contained "
        "GLB needs a named in-place loop and game:locomotion[clip].translation_m_yup on the runtime scene. "
        "Use Y-up metres, local XYZ full box size about a bottom-centre origin, yaw_degrees about +Y, "
        "phase in [0,1) cycles and speed as a positive playback multiplier. Sweep moving boxes continuously "
        "for horizon_s against one another and optionally world_dir static proxies. No floor or mesh checks. "
        "Omit output_dir for preview. Conflicts or exceeded budgets block publication; inspect ok and first_hit.",
        {"output_dir": _STRING, "world_dir": _STRING, "horizon_s": {"type": "number", "exclusiveMinimum": 0},
         "basis_target": _BASIS_TARGET,
         "prototypes": {"type": "array", "minItems": 1, "maxItems": 512, "items": {
             "type": "object", "additionalProperties": False, "required": ["id", "glb", "clip", "size"],
             "properties": {"id": _STRING, "glb": _STRING, "clip": _STRING, "size": _vector(3),
                            "expected_sha256": _STRING}}},
         "instances": {"type": "array", "minItems": 1, "maxItems": 512, "items": {
             "type": "object", "additionalProperties": False, "required": ["id", "prototype", "position"],
             "properties": {"id": _STRING, "prototype": _STRING, "position": _vector(3), "yaw_degrees": _NUMBER,
                            "phase": {"type": "number", "minimum": 0, "exclusiveMaximum": 1},
                            "speed": {"type": "number", "exclusiveMinimum": 0}, "components": {"type": "object"}}}},
         "budgets": {"type": "object", "additionalProperties": False, "properties": {
             key: {"type": "integer", "minimum": 0} for key in (
                 "max_draws", "max_triangles", "max_resident_bytes", "max_glb_bytes")}}},
        ("prototypes", "instances", "horizon_s"),
    ),
    "blinder_compile_world": Operation(
        "world.compile_world",
        "Build a USD master with streamable payloads and matching runtime cell JSON from paired, "
        "self-contained Y-up metre GLB/USDZ assets. Cells use X/Z origin; yaw is about +Y. "
        "point_instancing=true packs bounded static cells without collision boxes into USD PointInstancers. "
        "Optional prototype collision_boxes are fixed local Y-up metre boxes (full size) attached to each "
        "placement as invisible USD Physics colliders and included in the runtime JSON and streaming bounds. "
        "Pass a trusted previous_dir to reuse verified, unchanged cell layers.",
        {"output_dir": _STRING, "previous_dir": _STRING, "cell_size": {"type": "number", "default": 32},
         "point_instancing": _BOOL,
         "prototypes": {"type": "object", "additionalProperties": {
             "type": "object", "properties": {"glb": _STRING, "usdz": _STRING,
                 "collision_boxes": {"type": "array", "minItems": 1, "items": {
                     "type": "object", "additionalProperties": False, "required": ["id", "center", "size"],
                     "properties": {"id": _STRING, "center": _vector(3), "size": _vector(3)},
                 }}},
             "additionalProperties": False, "required": ["glb", "usdz"],
         }},
         "instances": {"type": "array", "minItems": 1, "items": {
             "type": "object", "required": ["id", "prototype", "position"], "additionalProperties": False,
             "properties": {"id": _STRING, "prototype": _STRING, "position": _vector(3),
                            "scale": {"type": "number"}, "yaw_degrees": {"type": "number"},
                            "components": {"type": "object"}},
         }}},
        ("output_dir", "prototypes", "instances"),
    ),
    "blinder_query_payloads": Operation(
        "world.query_payloads",
        "Plan cell residency for a Y-up world-space box [min_xyz, max_xyz] in metres. Pass the last "
        "overlap list as prior_ids to get load/unload deltas. Unbounded cells stay resident. "
        "Stale cells are never culled; rebuild them before loading. No stage or scene changes.",
        {"world_dir": _STRING, "load_aabb": {"type": "array", "items": _vector(3), "minItems": 2, "maxItems": 2},
         "prior_ids": {"type": "array", "items": _STRING}},
        ("world_dir", "load_aabb"), read_only=True,
    ),
    "blinder_check_world_clearance": Operation(
        "world_clearance.check",
        "Sweep a world-axis-aligned actor box (full XYZ size) between bottom-center feet positions in Y-up "
        "metres. Report the first intersected static collision box per zero-based segment and fractional "
        "entry/exit times. Face contact within 1 nm is allowed. Checks authored proxies only, not floors "
        "for support, rendered geometry, moving objects or engine physics margins.",
        {"world_dir": _STRING, "size": _vector(3),
         "feet": {"type": "array", "minItems": 2, "maxItems": 256, "items": _vector(3)}},
        ("world_dir", "feet", "size"), read_only=True,
    ),
    "blinder_plan_world_route": Operation(
        "world_route.plan",
        "Find a level route for an axis-aligned box in a published Y-up world. Supply full XYZ size, "
        "bottom-center start and goal at equal height, XZ bounds [[minX,minZ],[maxX,maxZ]] for the feet "
        "and grid spacing in metres. Each leg is swept continuously against authored static proxies. "
        "Check found and instances_without_boxes; no floor, moving obstacle or render mesh tests. "
        "Failure to find a route at this spacing does not prove the world impassable.",
        {"world_dir": _STRING, "size": _vector(3), "start": _vector(3), "goal": _vector(3),
         "bounds": {"type": "array", "minItems": 2, "maxItems": 2, "items": _vector(2)},
         "spacing": {"type": "number", "minimum": 1e-6}},
        ("world_dir", "size", "start", "goal", "bounds", "spacing"), read_only=True,
    ),
    "blinder_analyze_world_path": Operation(
        "world_path.analyze",
        "Estimate GLB streaming costs over up to 256 ordered Y-up load boxes in metres. Report peak and "
        "per-step placements, collisions, triangles, draws, mipmapped texture bytes and new GLB + cell bytes. "
        "staging_bytes includes textures of outgoing cells during each load. "
        "cache_scope=world shares identical GLBs while resident, cell models independent cell imports. "
        "batch_points assumes compatible opaque point cells only. Stale cells or reached GLBs block analysis. "
        "Optional lod models apply_delta then update_lod: one viewer xyz per box, 0 <= near_m < far_m, "
        "tiers keyed by cell content key with each bake's directory and returned manifest_sha256. "
        "Optional actors pins a separately loaded moving layer. Count its files once on step zero and its "
        "instances, draws, triangles and texture residency on every step; no actor physics bodies. "
        "Not a device measurement or frustum test.",
        {"world_dir": _STRING, "load_aabbs": {"type": "array", "minItems": 1, "maxItems": 256,
             "items": {"type": "array", "items": _vector(3), "minItems": 2, "maxItems": 2}},
         "batch_points": _BOOL, "cache_scope": {"type": "string", "enum": ["world", "cell"]},
         "basis_target": _BASIS_TARGET,
         "actors": {"type": "object", "additionalProperties": False, "required": ["directory", "manifest_sha256"],
                    "properties": {"directory": _STRING, "manifest_sha256": _STRING}},
         "lod": {"type": "object", "additionalProperties": False,
                 "required": ["viewers", "near_m", "far_m", "tiers"], "properties": {
                     "viewers": {"type": "array", "items": _vector(3), "minItems": 1, "maxItems": 256},
                     "near_m": {"type": "number", "minimum": 0}, "far_m": {"type": "number", "minimum": 0},
                     "tiers": {"type": "object", "additionalProperties": {
                         "type": "object", "additionalProperties": False,
                         "required": ["directory", "manifest_sha256"],
                         "properties": {"directory": _STRING, "manifest_sha256": _STRING},
                     }},
                 }},
         "budgets": {"type": "object", "additionalProperties": False, "properties": {
             key: {"type": "integer", "minimum": 0} for key in (
                 "max_cells", "max_instances", "max_collision_boxes", "max_draws", "max_triangles",
                 "max_resident_bytes", "max_staging_bytes", "max_load_bytes")}}},
        ("world_dir", "load_aabbs"), read_only=True,
    ),
    "blinder_build_cell_hlod": Operation(
        "world_hlod.build",
        "Bake one trusted, bounded, static point cell into a world-space GLB and hlod.json. "
        "Opaque untextured flat PBR triangles keep node and placement scale and yaw. Shared factors "
        "become one draw, with base color in COLOR_0 when it differs. Normals use the inverse transpose "
        "and a negative determinant flips winding. Rejects stale, unbounded, textured, or non-point cells. "
        "Writes the new output directory atomically. Keep the returned manifest_sha256 separately to "
        "pin hlod.json for runtime tier switching. No scene import or triangle simplification.",
        {"world_dir": _STRING, "key": _STRING, "output_dir": _STRING},
        ("world_dir", "key", "output_dir"),
    ),
    "blinder_bake_impostor": Operation(
        "impostor.bake_impostor",
        "Bake a prelit orthographic impostor atlas of one static mesh and its static mesh children. "
        "Cameras orbit +Z at elevation 0, azimuth 0 from -Y, on a transparent background. "
        "A fixed world sun shades every tile. The atlas is not relightable: display the selected "
        "tile unlit as a far stand-in, such as a Lumen Lane tree. Not for close-ups, wind, skinning, "
        "or a moving sun. output_dir must not already exist. The package is written "
        "in a unique directory beside it and renamed into place in one step, with "
        "no overwrite. A failure removes that directory and restores the scene. "
        "manifest_digest is the SHA-256 of the exact impostor.json bytes, including "
        "the trailing newline. receipt remains the manifest hash with that field removed. "
        "Rejects animated, modified, hidden, linked, or empty targets and leaves the scene unchanged.",
        {"output_dir": _STRING, "target": _STRING,
         "views": {"type": "integer", "minimum": 4, "maximum": 16},
         "resolution": {"type": "integer", "minimum": 16, "maximum": 128},
         "padding": {"type": "integer", "minimum": 1, "maximum": 8},
         "samples": {"type": "integer", "minimum": 1, "maximum": 4},
         "holdout_azimuths": {"type": "array", "maxItems": 2, "items": {"type": "number"}}},
        ("output_dir", "target"),
    ),
    "blinder_repack_impostor": Operation(
        "impostor.repack_impostor",
        "Replace a blinder_bake_impostor package's lighting with target-renderer captures in a new "
        "output_dir. Keep the original manifest_digest. Render one transparent orthographic 8-bit "
        "straight RGBA sRGB PNG per manifest azimuth_deg, matching its frame, axes and tile size. "
        "Include each file's SHA-256. Reject missing views and silhouettes below min_iou (default 0.8). "
        "The new atlas is prelit and must be drawn unlit. No live scene required.",
        {"source_dir": _STRING, "manifest_digest": _STRING, "output_dir": _STRING, "min_iou": _UNIT,
         "captures": {"type": "array", "minItems": 4, "maxItems": 16, "items": {
             "type": "object", "additionalProperties": False, "required": ["azimuth_deg", "filepath", "sha256"],
             "properties": {"azimuth_deg": _NUMBER, "filepath": _STRING, "sha256": _STRING},
         }}},
        ("source_dir", "manifest_digest", "output_dir", "captures"),
    ),
    "blinder_inspect_gltf": Operation(
        "gltf_document.inspect",
        "Inventory a glTF 2.0 or GLB document, including required extensions, variants, material indices, "
        "clips and revision hash. extension_report lists known Khronos, archived, and vendor extension "
        "objects by location (root, asset, scene, node, mesh, primitive, material, texture, image, buffer, "
        "bufferView, accessor, animation) with their key fields. extensionsUsed-only flags such as "
        "GODOT_single_root are included. Page a section named in counts (e.g. meshes for accessor indices). "
        "lights pages the KHR_lights_punctual array. Data URIs are elided. resources=true hashes local "
        "buffer and image files. audit=true attaches gltf_audit, a binary check of normals, tangents, "
        "triangle winding, and texture-coordinate bindings. No scene import.",
        {"filepath": _STRING, "section": _STRING, "start": _INT, "limit": _INT, "resources": _BOOL,
         "audit": _BOOL,
         "max_normal_tangent_dot": {**_NUMBER, "exclusiveMinimum": 0}},
        ("filepath",), read_only=True,
    ),
    "blinder_audit_gltf": Operation(
        "gltf_audit.audit_gltf",
        "Read a .glb or .gltf file and audit active-scene mesh primitives without importing a scene. "
        "Checks normal and tangent finiteness, unit length, tangent handedness, |N·T| orthogonality, "
        "triangle winding against vertex normals, closed-shell signed volume, and material texCoord "
        "bindings including KHR_texture_transform. Draco and meshopt primitives are decoded. An "
        "undecodable primitive is reported as skipped and does not abort the rest of the file.",
        {"filepath": _STRING,
         "max_normal_tangent_dot": {**_NUMBER, "exclusiveMinimum": 0},
         "max_unit_error": {**_NUMBER, "exclusiveMinimum": 0},
         "require_tangents_for_normal_map": _BOOL,
         "max_offenders": {**_INT, "minimum": 1, "maximum": 256},
         "scene": _INT},
        ("filepath",), read_only=True,
    ),
    "blinder_read_gltf_accessor": Operation(
        "gltf_data.read_accessor",
        "Read up to 1024 elements (default 64) by accessor index, one array per element. Matrices are "
        "column-major. raw=true disables normalization. Local resources only. Native meshopt and Draco "
        "triangle streams share a 256 MiB data budget per request. Draco decodes the mesh before paging. "
        "Supply mesh and primitive indices to disambiguate shared Draco accessors.",
        {"filepath": _STRING, "index": _INT, "start": _INT, "limit": _INT, "raw": _BOOL,
         "mesh": _INDEX, "primitive": _INDEX},
        ("filepath", "index"), read_only=True,
    ),
    "blinder_sample_gltf": Operation(
        "gltf_animation.sample",
        "Sample native glTF local animation channels at seconds, clamped to each track. Optional paths "
        "select JSON pointers, e.g. /nodes/0/rotation or /cameras/0/perspective/yfov. "
        "Returns XYZW for rotations. Use blinder_sample_gltf_vertices for evaluated skinning.",
        {"filepath": _STRING, "animation": _INT, "paths": _NAMES,
         "seconds": {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 256}},
        ("filepath", "animation", "seconds"), read_only=True,
    ),
    "blinder_sample_gltf_vertices": Operation(
        "gltf_vertices.sample",
        "Probe selected glTF POSITION accessor rows in world metres (Y up) without importing a scene. "
        "Returns positions[time][vertex][xyz] in request order after morphs, skinning and parent motion. "
        "Use node and primitive indices, not triangle offsets. Omit animation for static defaults. "
        "Supply instance for EXT_mesh_gpu_instancing. Supports Draco TRIANGLES. At most 16384 vertex-time pairs.",
        {"filepath": _STRING, "node": _INDEX, "primitive": _INDEX, "animation": _INDEX, "instance": _INDEX,
         "vertices": {"type": "array", "items": _INDEX, "minItems": 1, "maxItems": 1024},
         "seconds": {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 256}},
        ("filepath", "node", "vertices", "seconds"), read_only=True,
    ),
    "blinder_sample_usd_vertices": Operation(
        "usd_projection.sample",
        "Probe USD mesh point indices at stage time_codes (not seconds). Returns positions[time][vertex][xyz] "
        "in request order in glTF world metres (Y up) for comparison with blinder_sample_gltf_vertices. "
        "Includes point animation, UsdSkel blends, joints and ancestors, not subdivision or displacement. "
        "Use an absolute mesh prim_path. Up to 16384 returned pairs and 4M evaluated point-poses.",
        {"filepath": _STRING, "prim_path": _STRING,
         "vertices": {"type": "array", "items": _INDEX, "minItems": 1, "maxItems": 1024},
         "time_codes": {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 256}},
        ("filepath", "prim_path", "vertices", "time_codes"), read_only=True,
    ),
    "blinder_compare_gltf_lod": Operation(
        "gltf_lod.compare",
        "Check two delivered glTF TRIANGLES primitives against max_distance in world metres (Y up). "
        "Select node and optional primitive (default 0), animation index (omit for default pose) and GPU "
        "instance per file. At each time in seconds, probe vertices, edge midpoints and face centers "
        "against the other surface in both directions, without alignment. Reports worst pose and location. "
        "Sampled geometry only, not a continuous bound. Up to 1M vertex-poses and 500k triangle-poses per side.",
        {"reference": _GLTF_SURFACE, "candidate": _GLTF_SURFACE,
         "seconds": {"type": "array", "items": _NUMBER, "minItems": 1, "maxItems": 256},
         "max_distance": {**_NUMBER, "minimum": 0}},
        ("reference", "candidate", "seconds", "max_distance"), read_only=True,
    ),
    "blinder_derive_gltf": Operation(
        "gltf_document.derive",
        "Edit static node TRS (rotation XYZW), optional KHR_node_visibility, KHR_node_selectability and "
        "KHR_node_hoverability flags, PBR factors, KHR_texture_transform on existing core "
        "PBR texture slots, existing camera or KHR_lights_punctual parameters, "
        "set a KHR_materials_variants default, append variants for existing primitives, append a "
        "KHR_xmp_json_ld packet, or derive a flat unlit "
        "fallback from style_path on untextured "
        "materials. Sheen, iridescence, anisotropy, clearcoat, and volume also accept "
        "existing textureInfo slots. Material extensions also merge KHR_materials_retroreflection "
        "(retroreflectionFactor, retroreflectionRoughnessFactor, retroreflectionTexture) and archived "
        "KHR_materials_pbrSpecularGlossiness factors and texture infos. extension_edits merges vendor "
        "payloads at a documented attachment point and can mark one extension required. splats writes "
        "KHR_gaussian_splatting on a POINTS primitive, including official and underscore splat attributes. "
        "interactivity appends or edits KHR_interactivity graphs, declarations, nodes, variables, events, "
        "types, and the selected graph index. migrate_xmp copies legacy KHR_xmp packets into "
        "KHR_xmp_json_ld and retargets packet indices. Known extensions stay in place during strict edits, "
        "including extensionsUsed, extensionsRequired, extra accessors, and bufferViews. "
        "Node flags and XMP packets are optional extensions: they are added to extensionsUsed "
        "and left out of extensionsRequired. Cameras are merged by index and must match perspective or orthographic. Punctual lights "
        "are merged by index: point, directional and spot color, intensity, range and cone angles. "
        "Write a sibling in the original format. Keeps binary payloads and indices without scene conversion. "
        "dense_sparse appends dense copies of sparse accessors (32 MiB maximum) for loaders with "
        "sparse/interleaved issues. strict rejects opaque extensions and needs expected_resources from "
        "inspection's resource_sha256 for external buffers/images.",
        {"filepath": _STRING, "output": _STRING, "expected_sha256": _STRING, "variant": _STRING,
         "variants": {
             "type": "array", "minItems": 1,
             "description": "Append KHR_materials_variants names and primitive mappings. Does not change "
                            "the active material; pass variant to select one. Not together with variant.",
             "items": {
                 "type": "object", "additionalProperties": False, "required": ["name", "bindings"],
                 "properties": {
                     "name": _STRING,
                     "bindings": {"type": "array", "minItems": 1, "items": {
                         "type": "object", "additionalProperties": False,
                         "required": ["mesh", "primitive", "material"],
                         "properties": {"mesh": _INT, "primitive": _INT, "material": _INT},
                     }},
                 },
             },
         },
         "dense_sparse": _BOOL, "strict": _BOOL, "expected_resources": {"type": "object", "additionalProperties": _STRING},
         "add_animation": {
             "type": "object", "additionalProperties": False, "required": ["name", "channels"],
             "description": "Append a named native clip. Times in seconds. Path: /nodes/i/translation, "
                            "rotation (XYZW), scale or weights. KHR_animation_pointer also supports existing "
                            "emissive or metallic-roughness factors under /materials/i, /cameras/i/perspective/yfov "
                            "(radians), and /extensions/KHR_lights_punctual/lights/i/color or intensity. "
                            "One vector per key, including [scalar]. CUBICSPLINE takes in tangent, value, "
                            "out tangent per key. Pointer ranges include interior spline extrema.",
             "properties": {"name": _STRING, "channels": {"type": "array", "minItems": 1, "items": {
                 "type": "object", "additionalProperties": False, "required": ["path", "times", "values"],
                 "properties": {
                     "path": _STRING, "times": {"type": "array", "items": _NUMBER, "minItems": 1},
                     "values": {"type": "array", "items": {"type": "array", "items": _NUMBER}},
                     "interpolation": {"type": "string", "enum": ["STEP", "LINEAR", "CUBICSPLINE"]},
                 },
             }}},
         },
         "nodes": {"type": "array", "items": {
             "type": "object", "additionalProperties": False, "required": ["index"],
             "properties": {
                 "index": _INT, "translation": _vector(3), "rotation": _vector(4), "scale": _vector(3),
                 "extensions": gltf_document.NODE_EXTENSIONS,
                 "instances": {
                     "type": "array", "minItems": 1,
                     "description": "Replace this node's single draw with EXT_mesh_gpu_instancing copies, "
                                    "relative to its transform. ID order is in extras.blinder_instances.ids.",
                     "items": {"type": "object", "required": ["id", "translation"], "additionalProperties": False,
                               "properties": {"id": _STRING, "translation": _vector(3),
                                              "rotation": _vector(4), "scale": _vector(3)}},
                 },
             },
         }},
         "materials": {"type": "array", "items": {
             "type": "object", "additionalProperties": False, "required": ["index"],
             "properties": {
                 "index": {"type": "integer"}, "baseColorFactor": _vector(4),
                 "metallicFactor": {"type": "number"}, "roughnessFactor": {"type": "number"},
                 "emissiveFactor": _vector(3), "doubleSided": _BOOL,
                 "extensions": gltf_materials.SCHEMA,
                 "texture_transforms": gltf_materials.TEXTURES,
                 "style_path": _STRING,
             },
         }},
         "cameras": {"type": "array", "items": gltf_optics.CAMERA},
         "lights": {"type": "array", "items": gltf_optics.LIGHT},
         "xmp": gltf_document.XMP,
         "extension_edits": {"type": "array", "minItems": 1, "items": gltf_extensions.EDIT},
         "splats": gltf_extensions.SPLATS,
         "interactivity": gltf_extensions.INTERACTIVITY_EDIT,
         "migrate_xmp": _BOOL,
        },
        ("filepath", "output", "expected_sha256"),
    ),
    "blinder_revise_motion": Operation(
        "scene_ir.revise_motion",
        "Replace complete existing object transform tracks by name, and/or runtime component maps by "
        "stable ID. Preserve the channel set and scene range. Preview first, then pass before as "
        "expected_revision. Reports moving descendants; does not rebuild geometry or materials. Repeat "
        "surface_lock on preview and apply to reject motion that moves protected points beyond tolerance.",
        {"tracks": {"type": "object", "additionalProperties": {
            "type": "object", "additionalProperties": False, "required": ["keyframes"],
            "properties": {
                "interpolation": _STRING,
                "keyframes": {"type": "array", "minItems": 1, "items": {
                    "type": "object", "additionalProperties": False, "required": ["frame"],
                    "properties": {"frame": _INT, "location": _vector(3), "scale": _vector(3),
                                   "rotation": _vector(3), "rotation_degrees": _vector(3)},
                }},
            },
        }},
         "components": {"type": "object", "additionalProperties": {"type": "object"}},
         "surface_lock": {
             "type": "object", "additionalProperties": False,
             "description": "Compare probe anchor positions (world units) and geometric normals before and "
                            "after this edit at the supplied frames only. Preview returns surface_lock.ok.",
             "required": ["anchors", "frames", "max_distance", "max_normal_degrees"],
             "properties": {"anchors": _ANCHORS, "frames": _FRAMES,
                            "max_distance": {**_NUMBER, "minimum": 0},
                            "max_normal_degrees": {**_NUMBER, "minimum": 0, "maximum": 180}},
         },
         "expected_revision": _STRING, "preview": _BOOL},
        (),
    ),
    "blinder_revise_materials": Operation(
        "scene_ir.revise_materials",
        "Replace authored PBR definitions by name without recompiling the model. Use preview=true to get "
        "affected objects and pass the returned before hash as expected_revision to apply. Use absolute "
        "texture paths. The hash tracks the authored recipe, not arbitrary Python edits or file contents.",
        {"materials": {"type": "object", "additionalProperties": {"type": "object"}},
         "expected_revision": _STRING, "preview": _BOOL},
        ("materials",),
    ),
    "blinder_bundle_recipe": Operation(
        "recipe_bundle.bundle",
        "Snapshot a .blinder.json recipe and its external inputs into a new directory: scene.blinder.json, "
        "resources.json, and content-addressed files under resources/. Preserves runtime IDs, geometry, motion, "
        "and PBR roles. Relative and absolute images, UDIM tile groups, and an HDRI path are copied and rewritten "
        "relative to the bundle. Identical bytes are stored once. Imports must be self-contained GLB files. "
        "Scheduled exports are omitted and reported as a loss. Shader-graph images and other unsupported file "
        "slots are refused. expected_sha256 is the SHA-256 of the source file bytes. The manifest has no "
        "machine-local paths. The live scene is unchanged.",
        {"filepath": _STRING, "output_dir": _STRING, "expected_sha256": _STRING},
        ("filepath", "output_dir"),
    ),
    "blinder_plan_delivery": Operation(
        "delivery.plan",
        "Preflight a package without writing files. Lists animated objects, cameras, lights, morphs, "
        "disabled features and blocking requirements.",
        _DELIVERY, ("profile",), read_only=True,
    ),
    "blinder_publish_asset": Operation(
        "delivery.publish",
        "Export locally to a NEW directory, with strict QA, required feature checks on the written file "
        "and a SHA-256 manifest. Provide UVs before publishing. No network access.",
        {**_DELIVERY, "output_dir": _STRING, "qa_preset": _STRING},
        ("output_dir", "profile"),
    ),
    "blinder_bake_cage": Operation(
        "bake.cage",
        "Generate a topology-matched Cycles bake cage with automatic per-material extrusion and "
        "self-intersection clamping (action='generate'), or analyze world-space BVH ray coverage "
        "from a cage/extruded target onto high-poly sources (action='analyze_coverage').",
        {
            "action": {
                "type": "string",
                "enum": ["generate", "analyze_coverage"],
                "default": "generate",
                "description": "'generate' creates a bake cage mesh; 'analyze_coverage' checks ray hit rates and miss diagnostics.",
            },
            "target": _STRING,
            "extrusion": {**_NUMBER, "minimum": 0},
            "material_slots": {"type": "array", "items": {"type": ["string", "integer"]}, "minItems": 1},
            "per_material_extrusion": {"type": "object", "additionalProperties": {**_NUMBER, "minimum": 0}},
            "smooth_normals": {**_BOOL, "default": True},
            "clamp_self_intersections": {**_BOOL, "default": True},
            "auto_scale_factor": {**_NUMBER, "exclusiveMinimum": 0, "default": 0.015},
            "name": _STRING,
            "source_objects": _NAMES,
            "cage_object": _STRING,
            "cage_extrusion": {**_NUMBER, "minimum": 0, "default": 0.05},
            "max_ray_distance": {**_NUMBER, "minimum": 0, "default": 0.0},
            "source_map": {"type": "object", "additionalProperties": _NAMES},
            "samples_per_face": {**_INT, "minimum": 1},
        },
        ("target",),
    ),
    "blinder_verify_delivery": Operation(
        "delivery_verify.blinder_verify_delivery",
        "Re-open a published directory after it has been moved. Check the delivery.json SHA-256, "
        "listed files including external glTF resources, feature counts, named clips, the profile "
        "filename, and the runtime sidecar scene id and bindings when one was published. Pass budgets "
        "to recheck equal or stricter glTF limits with the recorded Basis target. Pass profile "
        "realitykit to also check Apple USDZ shader, texture, skinning, blendshape, and archive rules. "
        "Pass webgl, unreal, unity, or print3d to run those opt-in delivery checks on glTF, USD, STL, "
        "OBJ, or 3MF assets. A package directory without delivery.json can be checked when a profile is set. "
        "Read-only. Does not sign the package. Use trusted inputs; USD resolution is not isolated.",
        {
            "output_dir": _STRING,
            "expected_manifest_sha256": {
                "type": "string", "minLength": 64,
                "description": "64 lowercase hex SHA-256 of the raw delivery.json bytes. "
                               "Same digest publish returns as manifest_sha256. Not stored in the file.",
            },
            "budgets": _BUDGETS,
            "profile": {
                **_STRING,
                "description": "Optional delivery profile: realitykit, apple, quicklook, visionos, usd_arkit, "
                               "webgl, threejs, web, unreal, ue5, nanite, unity, urp, hdrp, print3d, "
                               "manufacturing, 3dprint, or stl. Omit to keep the existing manifest verification only.",
            },
            "limits": {
                "type": "object", "additionalProperties": False,
                "description": "Optional tighter profile budgets. Requires profile.",
                "properties": {
                    "max_texture_resolution": {"type": "integer", "minimum": 0},
                    "max_textures": {"type": "integer", "minimum": 0},
                    "max_texture_memory_bytes": {"type": "integer", "minimum": 0},
                    "max_joints": {"type": "integer", "minimum": 0},
                    "max_influences": {"type": "integer", "minimum": 0},
                    "max_blendshapes": {"type": "integer", "minimum": 0},
                    "warn_file_bytes": {"type": "integer", "minimum": 0},
                    "max_file_bytes": {"type": "integer", "minimum": 0},
                    "max_draws": {"type": "integer", "minimum": 0},
                    "max_triangles": {"type": "integer", "minimum": 0},
                    "draco_triangle_threshold": {"type": "integer", "minimum": 0},
                    "min_extent_m": {"type": "number", "minimum": 0},
                    "max_extent_m": {"type": "number", "minimum": 0},
                    "lod_triangle_threshold": {"type": "integer", "minimum": 0},
                    "max_bones": {"type": "integer", "minimum": 0},
                    "min_dimension_mm": {"type": "number", "minimum": 0},
                    "max_build_mm": {"type": "number", "minimum": 0},
                    "overhang_degrees": {"type": "number", "minimum": 0},
                    "max_overhang_ratio": {"type": "number", "minimum": 0},
                    "min_wall_mm": {"type": "number", "minimum": 0},
                    "max_spatial_audio": {"type": "integer", "minimum": 0},
                    "max_physics_bodies": {"type": "integer", "minimum": 0},
                    "max_colliders": {"type": "integer", "minimum": 0},
                },
            },
        },
        ("output_dir",),
        read_only=True,
    ),
}
