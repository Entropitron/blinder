# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Zero-dependency Model Context Protocol (MCP) server for `blinder -c mcp`.

Exposes Blinder's persistent headless worker over MCP (JSON-RPC 2.0 on fd-isolated stdio,
or optional Streamable HTTP) with typed JSON-Schema tools, vision-native PNG image
responses for renders, live API/RNA introspection, resources, and workflow prompts.
"""

from __future__ import annotations

import argparse
import base64
import faulthandler
import json
import os
import shutil
import signal
import sys
import tempfile
import traceback
from collections import OrderedDict
from typing import Any, TextIO
from urllib.parse import unquote

import blinder

from . import production
from .mcp_profiles import (
    ProfileError,
    compact_tool,
    discover_registered_tools,
    env_flag_enabled,
    parse_profile_spec,
    rank_discover_names,
    resolve_profile_tools,
    resolve_runtime_profile,
)
from .render_modes import RENDER_MODES, mode_catalog_sentence
from .protocol import (
    ERR_INTERNAL,
    ERR_INVALID_PARAMS,
    ERR_INVALID_REQUEST,
    ERR_METHOD_NOT_FOUND,
    RpcError,
    format_error,
    format_result,
    parse_request_line,
    rpc_error_id_and_data,
    to_jsonable,
)
from .scene_ir_schema import SceneIRSchemaError, validate_instance
from .server import (
    DEFAULT_MAX_LINE_BYTES,
    _ShutdownSignal,
    _isolate_stdio_protocol_stream,
    _write_ready_file,
)
from .worker import BlinderWorker, WorkerConfig, python_exec_enabled

# Ordered newest-first; if client requests any supported version we echo it, else negotiate latest.
SUPPORTED_MCP_VERSIONS = (
    "2025-11-25",
    "2025-06-18",
    "2025-03-26",
    "2024-11-05",
)
DEFAULT_MCP_VERSION = "2025-03-26"
DEFAULT_MAX_INLINE_IMAGE_BYTES = 8 * 1024 * 1024  # 8 MiB
_MAX_CANCELLED_REQUEST_IDS = 256
_PRE_INIT_METHODS = frozenset({"initialize", "ping"})

SERVER_INSTRUCTIONS = (
    "Blinder is a headless-first, USD/glTF-native Blender 5.3 runtime built for AI agents. "
    "Prefer authoring and versioning scenes as declarative plain-text Scene IR (`.blinder.json`) using "
    "`blinder_compile_scene`, `blinder_patch_scene`, `blinder_save_scene`, and `blinder_load_scene` "
    "(inspect live state anytime via resource `blinder://scene/ir`). "
    "Build geometry with named tools: `blinder_compile_scene` for primitives and `blinder_build_geometry_nodes` for procedural meshes. "
    "Run Python in this process with `blinder_run_python`. The `blinder` module is the data API (`blinder.data`, `blinder.ops`) and the agent helpers (`blinder.create_mesh`). "
    "`bpy` does not exist; use `blinder`, not `bpy`. "
    "Convert `mathutils` (`Vector`, `Matrix`, `Euler`, `Quaternion`) and `numpy` scalars or arrays to plain Python `float`, `int`, or `list` before assigning `result`, so JSON serialization succeeds. "
    "Set `result` to return a JSON value. `--no-python` or `BLINDER_NO_PYTHON` hides that tool. "
    "Create checkpoints via `blinder_checkpoint_create` before major edits. "
    "Author Cycles/MaterialX materials declaratively with `blinder_build_shader` (supports 8 curated procedural PBR presets: "
    "brushed_metal, wood, concrete, frosted_glass, ceramic, fabric, matte_plastic, emissive_neon, or custom {nodes, links} graphs) "
    "and Geometry Nodes with `blinder_build_geometry_nodes` / `blinder_inspect_nodes` / `blinder_patch_nodes`. "
    "Bake any procedural material into a portable image-backed PBR material (base color, ORM, normal) with "
    "`blinder_bake_material` so glTF, USD, Unity, and Unreal match the Cycles look. "
    "Eliminate floating or clipping parts using `blinder_spatial_place` (`snap_to_ground`, `place_on_top`, `align`) "
    "and verify zero collisions/floating via `blinder_spatial_check` and `blinder_spatial_raycast`. "
    "Declared sockets return `contact_report`, which separates host-insert seating from insert-insert crossings. "
    "Before a delivery render, call `blinder_check_frame_obstruction` (or pass `check_frame_obstruction` to "
    "`blinder_render_multiview` / `blinder_qa_validate`) to catch foreground blockers and out-of-frame corners without Cycles. "
    "Orbit a subject in place with `blinder_render_preview_arc` (`isolate: true` hides every other renderable object, then restores `hide_render`). "
    "Light a subject with `blinder_setup_lighting` (studio three-point, product softbox, Blender 5.3 Nishita sky, "
    "dramatic rim, gallery spot, or an HDRI) and read presets from `blinder://lighting/presets`. "
    "Match a plate with `blinder_match_plate_lighting`, which estimates HDRI yaw, key color, and strength "
    "from the brightest region and applies them through the same HDRI world path. "
    "Visually verify assets with `blinder_render_view` / `blinder_render_multiview` (returns base64 PNGs directly; "
    "use `mode`: beauty, clay, face_orientation, uv_checker, wireframe, object_id, matcap, normal, or attribute). "
    "An existing Blinder lighting rig is respected by renders instead of being replaced by the fallback studio light. "
    "Keyframe transforms, set or sample the current frame, and spin a subject with `blinder_animate`, then render an orbit or animated contact sheet via `blinder_render_turntable`. "
    "Write that camera move to a movie with `blinder_render_video` (`move`: `turntable` orbits azimuth, `arc` changes azimuth and elevation, `scene` uses the scene camera across the timeline, `path` follows `camera_path` keyframes). `use_scene_animation` evaluates the scene on each frame. "
    "Each frame uses the same framing as `blinder_render_view` and is written by the direct movie writer. "
    "Import external 3D assets (`.usd`/`.usda`/`.usdc`/`.usdz`, `.glb`/`.gltf`, `.obj`, `.ply`, `.svg`) with `blinder_import_asset`. "
    "Pass `generator='direct3d'` for a Direct3D-V3 mesh and an optional sibling `.mp4`. "
    "Pass `max_triangles` to decimate an import that exceeds that triangle budget. "
    "Inspect, compose, author VariantSets, or write non-destructive material override layers with `blinder_usd_stage`, "
    "validate via `blinder_inspect_mesh` / `blinder_qa_validate`, export to USD/glTF/engine profiles via `blinder_export_asset`, "
    "Before delivering files, use `blinder_plan_delivery`, then `blinder_publish_asset` with required features. "
    "Write one self-contained HTML lookdev and QA review with `blinder_generate_report` "
    "(embedded beauty contact sheet, clay / face-orientation / UV / object-id diagnostics, turntable strip, findings, and Scene IR; no external assets). "
    "Generate watertight furniture and architecture with `blinder_generate_asset` "
    "(room shells, tables, chairs, cabinets, staircases, beveled enclosures) and populate surfaces with "
    "`blinder_scatter` (seeded BVH placement, no overlaps). "
    "Unwrap with `blinder_uv` (smart project, unwrap, cube, cylinder, sphere, seams, stretch, average scale, pack, texel density, repack_local, repair_overlaps, set_material_density, lightmap, export_layout). "
    "Optimize meshes with `blinder_optimize_mesh`: weld and fix normals (`cleanup`), fill holes and drop small islands (`repair`), hit a triangle budget "
    "(`decimate`), rebuild a watertight surface (`remesh`), build an LOD chain with optional high-to-low normal bakes "
    "(`lod_chain`), or write a USDA LOD VariantSet that references each LOD layer (`usd_lod`). "
    "Cut, join, or intersect meshes with `blinder_boolean` (Exact GMP, Float, or Manifold solver; the result is baked into the target). "
    "Articulate mechanical assemblies with `blinder_rig`: build an armature, bind rigid links or a smooth skin, "
    "pose and keyframe joints, reset the pose, or inspect rest and posed world-space bones. "
    "Set mesh shading with `blinder_set_normals`: smooth, flat, or by-angle (`Mesh.set_sharp_from_angle`, degrees). "
    "On geometry-nodes objects it shades the evaluated mesh. "
    "Generate a tileable PNG with `blinder_make_texture` (noise, voronoi, fbm, ridged, crystal, domain warp, bricks, scratches, tiles, weave; grayscale or 16-bit). "
    "Call a host image generator with `blinder_generate_image` (HTTP `/v1/images/generations` or a local CLI; set `BLINDER_IMAGE_GEN_URL` or `BLINDER_IMAGE_GEN_CMD`). "
    "Pass `normal` to also write the OpenGL height-to-normal map. `height_to_normal` on `blinder_process_texture` is unchanged. "
    "Build collision proxy meshes with `blinder_collision` (convex hull per island, bounding box, bounding sphere, capsule, or CoACD parts capped by max_hulls). "
    "Export writes KHR_implicit_shapes and KHR_physics_rigid_bodies on glTF, and UsdPhysics collision, rigid body, and mass on USD. "
    "Use mesh morph_targets for sparse animated shapes, or edit individual keys with `blinder_shape_key`. "
    "glTF exports them as morph targets and USD as blend shapes. "
    "Bake mesh curvature, thickness, and object-space position with `blinder_bake_geometry`, to vertex colors or UV images. "
    "The position vertex color is named displayColor and is the render color, so glTF writes it as COLOR_0. "
    "Edit a mesh with `blinder_edit_mesh`: select faces by normal cone, local bbox, material slot, "
    "face island, face area, or vertex group, then extrude, inset, bevel, bridge, dissolve, delete, "
    "split (island, material, or normal), mirror, symmetrize, or bisect. "
    "`normalize` scales to target dimensions or a max size, moves the origin to the bounds center or the bottom center, and applies the transform. "
    "Process images with `blinder_process_texture`: height-to-normal, levels, ORM pack, seamless edges, or resize. "
    "Remesh a mesh to quads with `blinder_remesh` (QuadriFlow: target face count, preserve sharp edges, seed, optional per-vertex density). "
    "Drape a cloth mesh onto a collider with `blinder_cloth_drape` and bake the drop as shape keys. "
    "Fracture one mesh into separate Voronoi pieces with `blinder_fracture`. Closed pieces stay closed, and cut faces get their own material slot. "
    "Grow a curve groom with `blinder_groom`, restyle it with `blinder_groom_update`, and drive it from guide curves with `blinder_groom_guides`. "
    "`blinder_hair_cards` turns those curves into clump or strand cards, a strand atlas, and coarser LOD meshes. "
    "`blinder_fur_shells` bakes concentric shell meshes with a fur mask when cards are not wanted. "
    "USD writes the curves as BasisCurves. glTF has no curve primitive, so it exports the cards and the report says the curves were omitted. "
    "Register a reference image for an object and view with `blinder_reference`, then pass `compare_to` to "
    "`blinder_render_view` to get the silhouette intersection-over-union against that image. "
    "Query live Blender 5.3 APIs/operators/RNA/node sockets via `blinder_introspect`. "
    "`blinder_introspect` kind `scene_ir` returns the Scene IR JSON Schema. "
    "Note: legacy `.blend` files are retired from Blinder's public scene format; persist editable scenes as `.blinder.json` and exchange geometry as USD or glTF."
)


def _tool_def(
    name: str,
    description: str,
    properties: dict[str, Any],
    *,
    required: list[str] | None = None,
    read_only: bool = False,
    destructive: bool = False,
    idempotent: bool = False,
) -> dict[str, Any]:
    schema: dict[str, Any] = {
        "type": "object",
        "properties": properties,
        "additionalProperties": False,
    }
    if required:
        schema["required"] = required
    return {
        "name": name,
        "description": description,
        "inputSchema": schema,
        "annotations": {
            "readOnlyHint": read_only,
            "destructiveHint": destructive,
            "idempotentHint": idempotent,
            "openWorldHint": False,
        },
    }


_RENDER_MODE_SCHEMA = {
    "type": "string",
    "enum": list(RENDER_MODES),
    "default": "beauty",
    "description": mode_catalog_sentence(),
}
_ATTRIBUTE_SCHEMA = {
    "attribute": {
        "type": "string",
        "description": (
            "Mesh attribute name. Required when mode is 'attribute'. "
            "FLOAT_COLOR and BYTE_COLOR are shown as stored. "
            "FLOAT, INT, INT8, and BOOLEAN are mapped through attribute_range and attribute_palette. "
            "Point, corner, and face domains are read by the Attribute shader node. "
            "A mesh that lacks the attribute renders magenta and is listed in attribute_missing."
        ),
    },
    "attribute_range": {
        "type": "array",
        "items": {"type": "number"},
        "minItems": 2,
        "maxItems": 2,
        "description": (
            "Scalar map range [min, max]. Default is the attribute's own min and max "
            "over the rendered meshes. Only valid when mode is 'attribute'."
        ),
    },
    "attribute_palette": {
        "type": "string",
        "enum": ["gray", "turbo", "diverging"],
        "description": (
            "Scalar palette: 'gray' (default, black to white), 'turbo' "
            "(fixed blue-cyan-green-yellow-red stops), or 'diverging' (blue-white-red). "
            "Only valid when mode is 'attribute'."
        ),
    },
}


MCP_TOOLS: list[dict[str, Any]] = [
    _tool_def(
        "blinder_info",
        "Return Blinder version, build options (Cycles, USD, I/O), memory RSS, worker limits, and current scene summary.",
        {},
        read_only=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_scene_summary",
        "Return a concise summary of all objects, counts, render engine, and current frame in the live scene. "
        "Mesh entries include base `vertices`/`polygons` and evaluated `evaluated_vertices`/`evaluated_polygons` "
        "(geometry nodes and modifiers).",
        {},
        read_only=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_scene_inspect",
        "Return detailed structural inspection (transforms, world bounds, modifiers, materials, mesh/evaluated counts) for one object or the whole scene.",
        {
            "name": {"type": "string", "description": "Optional object name. Omit to inspect all objects."},
            "evaluated": {"type": "boolean", "default": True, "description": "Include evaluated modifier geometry."},
        },
        read_only=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_inspect_mesh",
        "Run world-space geometric & topological diagnostics on one mesh object (watertight/manifold, non-manifold/boundary/wire edges, volume, surface area, UVs, issues).",
        {
            "name": {"type": "string", "description": "Mesh object name."},
            "evaluated": {"type": "boolean", "default": True, "description": "Inspect evaluated mesh after modifiers."},
        },
        required=["name"],
        read_only=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_inspect_scene",
        "Run holistic geometric & semantic diagnostics across all meshes in the scene, including global bounds and aggregated issues.",
        {
            "evaluated": {"type": "boolean", "default": True, "description": "Inspect evaluated meshes after modifiers."},
        },
        read_only=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_scene_reset",
        "Reset the scene to a clean empty factory state and establish a fresh baseline checkpoint.",
        {},
        destructive=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_checkpoint_create",
        "Save a named `memfile_undo` checkpoint of the current scene so you can roll back later.",
        {
            "name": {"type": "string", "description": "Checkpoint name (max 63 UTF-8 bytes)."},
        },
        required=["name"],
    ),
    _tool_def(
        "blinder_checkpoint_list",
        "List all available checkpoints on the undo stack and the active checkpoint index.",
        {},
        read_only=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_checkpoint_restore",
        "Restore the scene to a previously saved checkpoint by name or index.",
        {
            "name": {"type": "string", "description": "Checkpoint name to restore (most recent match)."},
            "index": {"type": "integer", "minimum": 0, "description": "Checkpoint index to restore (alternative to name)."},
        },
        destructive=True,
    ),
    _tool_def(
        "blinder_render_probe",
        "Probe compiled Cycles GPU/CPU backends (Metal, OptiX, CUDA, HIP, oneAPI, CPU) and features (OpenImageDenoise, Embree, OSL).",
        {
            "prefer_gpu": {"type": "boolean", "default": True},
            "apply": {"type": "boolean", "default": False, "description": "Apply the selected backend to scene Cycles preferences."},
        },
        read_only=True,
    ),
    _tool_def(
        "blinder_render_view",
        "Render a diagnostic still of the scene or specific target objects from a named or custom camera angle, "
        "returning a PNG image directly in the tool output for visual inspection. "
        "`format` may be png, jpeg, or exr. Optional `color_management`, `bloom`, and `aovs` apply to beauty renders. "
        "The camera frames the targets unless `look_at` and `distance` are both set, or `camera` names an existing camera. "
        + mode_catalog_sentence(),
        {
            "filepath": {"type": "string", "description": "Optional output PNG path. If omitted, renders to a managed session file."},
            "targets": {"type": "array", "items": {"type": "string"}, "description": "Optional object names to frame. Defaults to all scene meshes."},
            "view": {"type": "string", "default": "iso", "description": "Named view: front, right, back, left, top, bottom, iso, iso_back, iso_left, iso_front_left, iso_top."},
            "azimuth_deg": {"type": "number", "description": "Custom camera azimuth in degrees (overrides view)."},
            "elevation_deg": {"type": "number", "description": "Custom camera elevation in degrees."},
            "resolution": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2, "default": [512, 512], "description": "[width, height] in pixels."},
            "samples": {"type": "integer", "minimum": 1, "maximum": 4096, "default": 16, "description": "Cycles samples per pixel."},
            "lens": {"type": "number", "default": 50.0},
            "margin": {"type": "number", "default": 1.15},
            "transparent": {"type": "boolean", "default": False},
            "auto_light": {"type": "boolean", "default": True},
            "lighting_preset": {"type": "string", "description": "Optional lighting preset applied only for this render, then removed. Existing Blinder lighting rigs are kept when this is omitted."},
            "background_color": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 4, "description": "Optional RGB/RGBA background color when auto_light creates a world."},
            "device": {"type": "string", "default": "AUTO", "description": "'AUTO', 'GPU', or 'CPU'."},
            "use_denoising": {"type": "boolean", "default": False},
            "mode": _RENDER_MODE_SCHEMA,
            **_ATTRIBUTE_SCHEMA,
            "inline_image": {"type": "boolean", "default": True, "description": "Include base64 PNG image directly in MCP tool content."},
            "compare_to": {
                "type": "string",
                "description": "Object name of a reference registered with blinder_reference. The render uses the same named view. The result includes silhouette_iou.",
            },
            "look_at": {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 3,
                "maxItems": 3,
                "description": "World point the camera aims at. Set together with distance to skip bounds framing.",
            },
            "distance": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "Camera distance from look_at along the view direction.",
            },
            "camera": {
                "type": "string",
                "description": "Existing camera object to render through. Its transform is left unchanged.",
            },
            "dof": {
                "type": "object",
                "description": "Optional depth of field: enabled, fstop > 0, focus_target object name or [x, y, z], focus_distance > 0, blades >= 0, ratio.",
            },
            "motion_blur": {"type": "boolean", "description": "Enable Cycles motion blur for this render."},
            "shutter": {"type": "number", "exclusiveMinimum": 0, "description": "Motion blur shutter. Defaults to 0.5 when motion_blur is set."},
            "sensor_width": {"type": "number", "exclusiveMinimum": 0, "description": "Camera sensor width in millimeters."},
            "shift_x": {"type": "number", "description": "Horizontal lens shift."},
            "shift_y": {"type": "number", "description": "Vertical lens shift."},
            "format": {
                "type": "string",
                "enum": ["png", "jpeg", "exr"],
                "description": "Still format. exr writes linear OpenEXR and keeps values above 1.",
            },
            "color_management": {
                "type": "object",
                "description": "Optional view transform override: view_transform, look, exposure (EV), gamma. Restored after the render.",
                "properties": {
                    "view_transform": {"type": "string", "description": "AgX, Khronos PBR Neutral, Filmic, or Standard, if the OCIO config provides it."},
                    "look": {"type": "string"},
                    "exposure": {"type": "number"},
                    "gamma": {"type": "number", "exclusiveMinimum": 0},
                },
            },
            "bloom": {
                "type": "object",
                "description": "Linear-space bloom before the display transform. enabled, threshold, intensity, radius.",
                "properties": {
                    "enabled": {"type": "boolean"},
                    "threshold": {"type": "number"},
                    "intensity": {"type": "number"},
                    "radius": {"type": "number", "exclusiveMinimum": 0},
                },
            },
            "aovs": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Pass names: depth, normal, object_id, ao, albedo, cryptomatte, cryptomatte_object, cryptomatte_material, motion, emission.",
            },
            "passes": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Alias of aovs.",
            },
            "multilayer_exr": {
                "description": "True writes a multilayer EXR beside the beauty file. A string is the output path.",
            },
            "aov_format": {"type": "string", "enum": ["exr", "png"], "default": "exr"},
            "post": {
                "description": "Declarative post chain on the EXR/PNG beauty path: tonemap, glare/bloom, color_balance, vignette.",
            },
            "timeout_s": {"type": "number", "minimum": 0},
        },
        read_only=True,
    ),
    _tool_def(
        "blinder_render_multiview",
        "Render auto-framed multi-angle diagnostic views and stitch them into a contact sheet PNG returned directly in the tool output. "
        + mode_catalog_sentence(),
        {
            "output_dir": {"type": "string", "description": "Optional output directory. If omitted, uses a managed session directory."},
            "targets": {"type": "array", "items": {"type": "string"}, "description": "Optional object names to frame."},
            "views": {"type": "array", "description": "List of named views (e.g. ['front','right','back','iso']), the preset 'front_side_back' (front, side/right, back), or {name, azimuth_deg, elevation_deg} dicts."},
            "resolution": {"type": "array", "items": {"type": "integer"}, "minItems": 2, "maxItems": 2, "default": [384, 384], "description": "Per-view [width, height] in pixels."},
            "samples": {"type": "integer", "minimum": 1, "maximum": 4096, "default": 16},
            "lens": {"type": "number", "default": 50.0},
            "margin": {"type": "number", "default": 1.15},
            "transparent": {"type": "boolean", "default": False},
            "auto_light": {"type": "boolean", "default": True},
            "lighting_preset": {"type": "string", "description": "Optional lighting preset applied only for this render, then removed."},
            "background_color": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 4},
            "device": {"type": "string", "default": "AUTO"},
            "use_denoising": {"type": "boolean", "default": False},
            "contact_sheet": {"type": "boolean", "default": True},
            "contact_sheet_cols": {"type": "integer", "minimum": 1},
            "prefix": {"type": "string", "default": "view"},
            "look_at": {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 3,
                "maxItems": 3,
                "description": "World point the camera aims at. Set together with distance to skip bounds framing.",
            },
            "distance": {"type": "number", "exclusiveMinimum": 0},
            "camera": {"type": "string", "description": "Existing camera object. Its transform is left unchanged."},
            "mode": _RENDER_MODE_SCHEMA,
            **_ATTRIBUTE_SCHEMA,
            "inline_image": {"type": "boolean", "default": True, "description": "Include contact sheet (or first view) PNG directly in MCP tool content."},
            "check_frame_obstruction": {
                "type": "boolean",
                "default": False,
                "description": "Before rendering, raycast each view for foreground blockers and out-of-frame corners. Attaches frame_obstruction. Does not skip the render.",
            },
            "max_obstructed_fraction": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.05},
            "obstruction_grid": {"type": "integer", "minimum": 1, "maximum": 64, "default": 8},
            "projection": {
                "type": "string",
                "enum": ["perspective", "orthographic"],
                "default": "perspective",
                "description": "Camera projection. Default perspective. Orthographic views share one ortho_scale.",
            },
            "ortho_scale": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "Orthographic camera scale in metres. When omitted in orthographic mode, frames the targets with margin.",
            },
            "timeout_s": {"type": "number", "minimum": 0},
        },
        read_only=True,
    ),
    _tool_def(
        "blinder_bake_pbr",
        "Synchronously bake PBR texture maps (base_color, metallic, roughness, normal, ao, emit, emissive, opacity, coat, sheen, height, glossy, diffuse) and an optional packed texture. "
        "`pack` is `orm` (R=AO, G=roughness, B=metallic), `mrao` (R=metallic, G=roughness, B=AO), or `unity_mask` (R=metallic, G=AO, B=detail, A=smoothness).",
        {
            "target": {"type": "string", "description": "Target low-poly mesh object name (must have UVs)."},
            "output_dir": {"type": "string", "description": "Directory to write baked texture PNGs."},
            "maps": {"type": "array", "items": {"type": "string"}, "description": "List of maps to bake (default: ['base_color','metallic','roughness','normal','ao'])."},
            "width": {"type": "integer", "minimum": 4, "maximum": 8192, "default": 1024},
            "height": {"type": "integer", "minimum": 4, "maximum": 8192, "default": 1024},
            "samples": {"type": "integer", "minimum": 1, "maximum": 4096, "default": 16},
            "margin": {"type": "integer", "minimum": 0, "default": 8},
            "uv_layer": {"type": "string"},
            "source_objects": {"type": "array", "items": {"type": "string"}, "description": "High-poly source object names for selected-to-active baking."},
            "cage_extrusion": {"type": "number", "default": 0.05},
            "max_ray_distance": {"type": "number", "default": 0.0},
            "cage_object": {"type": "string"},
            "normal_convention": {"type": "string", "enum": ["OPENGL", "DIRECTX"], "default": "OPENGL"},
            "pack_orm": {"type": "boolean", "default": False, "description": "Pack a glTF ORM PNG. Prefer pack."},
            "pack": {"type": "string", "enum": ["orm", "mrao", "unity_mask"], "description": "Channel pack preset."},
            "device": {"type": "string", "default": "AUTO"},
            "prefix": {"type": "string"},
            "material_slots": {
                "type": "array",
                "items": {"type": ["string", "integer"]},
                "description": "Optional material slot names or indices to bake.",
            },
            "per_material": {
                "type": "boolean",
                "default": False,
                "description": "Bake each material slot into its own texture set with zero cross-slot UV overwrite.",
            },
            "auto_cage": {
                "type": "boolean",
                "default": False,
                "description": "Auto-generate a self-intersection-clamped bake cage for this bake and clean it up afterward.",
            },
            "per_material_extrusion": {
                "type": "object",
                "additionalProperties": {"type": "number", "minimum": 0},
                "description": "Optional per-material-slot cage extrusion distances keyed by material name or slot index.",
            },
            "clamp_self_intersections": {
                "type": "boolean",
                "default": True,
                "description": "Clamp auto-generated cage vertices to eliminate opposing-surface self-intersections.",
            },
            "source_map": {
                "type": "object",
                "additionalProperties": {"type": "array", "items": {"type": "string"}},
                "description": "Optional per-material-slot source object filter keyed by material name or slot index.",
            },
            "check_coverage": {
                "type": "boolean",
                "default": False,
                "description": "Compute BVH ray coverage and baked normal UV texel fill diagnostics.",
            },
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["target", "output_dir"],
    ),
    _tool_def(
        "blinder_bake_material",
        "Bake procedural Cycles materials into portable image-backed PBR materials (base color, roughness, metallic, normal, AO, and glTF ORM) that export to glTF, USD, Unity, and Unreal.",
        {
            "action": {
                "type": "string",
                "enum": ["bake_material", "bake_scene", "inspect"],
                "description": "'bake_material' bakes one mesh, 'bake_scene' bakes every mesh into per-object folders, 'inspect' audits image textures versus procedural nodes.",
            },
            "target": {"type": "string", "description": "Mesh or material name. Required for bake_material and inspect."},
            "output_dir": {"type": "string", "description": "Directory for baked PNGs. Required for bake_material and bake_scene."},
            "targets": {"type": "array", "items": {"type": "string"}, "description": "Optional mesh names for bake_scene. Defaults to every mesh except lighting rigs."},
            "resolution": {"type": "integer", "minimum": 4, "maximum": 8192, "default": 512},
            "samples": {"type": "integer", "minimum": 1, "maximum": 4096, "default": 16},
            "maps": {
                "type": "array",
                "items": {"type": "string"},
                "description": "PBR maps to bake. Default: base_color, roughness, metallic, normal, ao.",
            },
            "pack_orm": {"type": "boolean", "default": True, "description": "Pack R=AO, G=Roughness, B=Metallic and wire that ORM texture."},
            "material_name": {"type": "string", "description": "Name of the baked Principled material. Defaults to '<object>_BakedPBR'."},
            "assign": {"type": "boolean", "default": True, "description": "Assign the baked material to the mesh. The original material datablock is kept."},
            "auto_uv": {"type": "boolean", "default": True, "description": "Smart-project UVs when the mesh has no UV map."},
            "pack_into_blend": {"type": "boolean", "default": False, "description": "Pack baked images into the current Blinder session."},
            "margin": {"type": "integer", "minimum": 0, "maximum": 64, "default": 8},
            "per_material": {
                "type": "boolean",
                "default": False,
                "description": "Bake each material slot into its own portable PBR material and preserve slot assignments.",
            },
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["action"],
    ),
    _tool_def(
        "blinder_qa_validate",
        "Run deterministic pre-export QA validation on target objects (or whole scene) using a preset (game_realtime, web_gltf, print_3d, film_vfx, raw_mesh) and optional budget/rule overrides.",
        {
            "targets": {"type": "array", "items": {"type": "string"}, "description": "Optional object names to validate."},
            "preset": {"type": "string", "default": "game_realtime", "enum": ["game_realtime", "web_gltf", "print_3d", "film_vfx", "raw_mesh"]},
            "evaluated": {"type": "boolean", "default": True},
            "max_triangles": {"type": "integer", "minimum": 1},
            "max_vertices": {"type": "integer", "minimum": 1},
            "min_dimension": {"type": "number", "minimum": 0},
            "max_dimension": {"type": "number", "exclusiveMinimum": 0},
            "max_material_slots_per_mesh": {"type": "integer", "minimum": 1},
            "rules": {"type": "object", "description": "Optional dict mapping QA rule names to 'error', 'warning', or null."},
            "fail_on_warnings": {"type": "boolean", "default": False},
            "include_mesh_reports": {"type": "boolean", "default": False},
            "allow_exact_uv_stacks": {
                "type": "boolean",
                "default": True,
                "description": "Treat coincident or mirrored UV stacks as intentional. They stay in exact_stack_faces and are omitted from overlap errors.",
            },
            "cross_material_uv_overlaps": {
                "type": "boolean",
                "default": False,
                "description": "Count faces that overlap only because separate materials reuse [0, 1].",
            },
            "max_uv_stretch": {"type": "number", "exclusiveMinimum": 0, "default": 8.0},
            "max_texel_density_spread": {"type": "number", "exclusiveMinimum": 0, "default": 8.0},
            "per_material_texel_density": {
                "type": "boolean",
                "default": True,
                "description": "Compare texel density and stretch inside each material atlas instead of across slots.",
            },
            "stacked_materials": {
                "type": "array",
                "items": {"anyOf": [{"type": "integer"}, {"type": "string"}]},
                "description": "Material indices or names whose exact UV stacks are always allowed.",
            },
            "tiled_uv_layers": {
                "type": "array",
                "items": {"anyOf": [{"type": "integer"}, {"type": "string"}]},
                "description": "UV layer names or indices that may tile outside [0, 1].",
            },
            "check_frame_obstruction": {
                "type": "boolean",
                "default": False,
                "description": "Also run blinder_check_frame_obstruction on the targets and attach frame_obstruction. Does not change passed.",
            },
            "max_obstructed_fraction": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.05},
            "obstruction_grid": {"type": "integer", "minimum": 1, "maximum": 64, "default": 8},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        read_only=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_export_asset",
        "Export scene or target objects using a standardized profile (gltf_glb, gltf_separate, gltf_game, gltf_draco, gltf_meshopt, gltf_webp, gltf_ktx2, usd_standard, usd_ascii, usd_arkit) with pre-export QA gating, SHA-256 verification, and optional manifest. The result reads primitive, material, and image counts plus up axis and units from the written file. "
        "UDIM tiles on a pbr image export as one <UDIM> asset path in USD. glTF 2.0 has no UDIM, so the result sets udim.gltf_fallback to one_material_per_tile: each tile becomes its own material and mesh primitive.",
        {
            "filepath": {"type": "string", "description": "Destination file path."},
            "profile": {
                "type": "string",
                "enum": [
                    "gltf_glb",
                    "gltf_separate",
                    "gltf_game",
                    "gltf_draco",
                    "gltf_meshopt",
                    "gltf_webp",
                    "gltf_ktx2",
                    "usd_standard",
                    "usd_ascii",
                    "usd_arkit",
                ],
                "description": "Standardized export profile name. Omitted profiles are inferred from the file extension.",
            },
            "auto_uv": {
                "type": "boolean",
                "default": True,
                "description": "Smart-project UVs with blinder_uv before export when a mesh has faces and no UV map.",
            },
            "targets": {"type": "array", "items": {"type": "string"}, "description": "Optional object names to export (preserves scene selection)."},
            "qa_enabled": {"type": "boolean", "default": True},
            "qa_preset": {"type": "string"},
            "qa_strict": {"type": "boolean", "default": True, "description": "Block export if QA fails."},
            "triangulate_ngons": {
                "type": "boolean",
                "default": False,
                "description": (
                    "When glTF tangents are exported, split only n-gon faces (>4 vertices) so "
                    "mesh.calc_tangents() can write TANGENT. Default false. If false, an explicit "
                    "export_tangents=True on a profile that does not already export tangents fails "
                    "qa_strict. gltf_game already exports tangents; n-gon caps there are a warning "
                    "so existing scenes still publish, and the exporter omits TANGENT on those "
                    "primitives. Names each object and its n-gon count. Also accepted inside options."
                ),
            },
            "qa_options": {"type": "object"},
            "options": {"type": "object", "description": "Per-call exporter keyword overrides."},
            "create_dirs": {"type": "boolean", "default": True},
            "write_manifest": {"type": "boolean", "default": False},
            "post_export_audit": {
                "type": "boolean",
                "description": "Run the binary glTF geometry audit on the written file and attach gltf_audit.",
            },
            "audit_strict": {
                "type": "boolean",
                "description": "Raise when post_export_audit reports geometry errors.",
            },
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["filepath"],
    ),
    _tool_def(
        "blinder_introspect",
        "Inspect live Blinder Python API signatures, Blender 5.3 operator kwargs, blinder.types RNA properties & node sockets, available Shader/Geometry node types, standardized export profiles, or the Scene IR JSON Schema (kind 'scene_ir').",
        {
            "kind": {
                "type": "string",
                "enum": ["api", "operator", "rna", "nodes", "profiles", "scene_ir"],
                "description": "What to introspect: 'api' (blinder.* Python API), 'operator' (blinder.ops.<cat>.<name>), 'rna' (blinder.types.<Name> + live node sockets), 'nodes' (search Shader/Geometry node bl_idnames), 'profiles' (export profiles & QA presets), or 'scene_ir' (the Scene IR JSON Schema).",
            },
            "name": {"type": "string", "description": "Target name for kind='operator' (e.g. 'mesh.bevel'), kind='rna' (e.g. 'GeometryNodeMeshCube' or 'BevelModifier'), or optional profile name for kind='profiles'."},
            "module": {"type": "string", "description": "Optional module filter for kind='api' (api, inspect, spatial, generators, nodes, scene_ir, usd_tools, animation, lighting, render, bake, textures, optimize, rigging, report, qa, export, introspect)."},
            "tree_type": {"type": "string", "enum": ["ALL", "SHADER", "GEOMETRY", "FUNCTION", "COMPOSITOR"], "default": "ALL", "description": "Tree filter for kind='nodes'."},
            "search": {"type": "string", "description": "Optional case-insensitive substring filter."},
            "include_sockets": {"type": "boolean", "default": True, "description": "Include live input/output sockets when kind='rna' targets a node type."},
            "limit": {"type": "integer", "minimum": 1, "maximum": 1000, "default": 100},
        },
        required=["kind"],
        read_only=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_spatial_check",
        "Check 3D spatial integrity across meshes: exact BVH mesh-vs-mesh intersections/clipping and grounding/support status (grounded, supported, floating, sinking). "
        "min_overlap_depth is the smallest bounding-box overlap; penetration_depth is the closed-mesh depth, or null with a reason. "
        "Declared host/insert sockets are seating, not intersections. When any socket is declared, intersections.contact_report separates "
        "host_insert_seating (seated, touching, detached), insert_crossings (two inserts penetrating; still listed in intersections), "
        "and unclassified_intersections.",
        {
            "targets": {"type": "array", "items": {"type": "string"}, "description": "Optional mesh names. Defaults to all scene meshes."},
            "check_intersections": {"type": "boolean", "default": True},
            "check_grounding": {"type": "boolean", "default": True},
            "ground_z": {"type": "number", "default": 0.0},
            "tolerance": {"type": "number", "default": 0.001, "minimum": 0},
            "touch_epsilon": {"type": "number", "default": 0.0001, "minimum": 0},
            "ignore_parent_child": {"type": "boolean", "default": False},
            "include_touching": {"type": "boolean", "default": False},
            "socket_pairs": {
                "type": "array",
                "items": {"type": "array", "items": {"type": "string"}, "minItems": 2, "maxItems": 2},
                "description": "Optional [host, part] pairs declared as intentional anatomical sockets (not counted as intersections; flags detached sockets).",
            },
            "respect_socket_metadata": {"type": "boolean", "default": True},
            "include_socketed": {"type": "boolean", "default": False},
            "include_contact_report": {
                "type": "boolean",
                "default": False,
                "description": "Always attach contact_report. Socket declarations attach it even when this is false.",
            },
            "evaluated": {"type": "boolean", "default": True},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        read_only=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_spatial_raycast",
        "Cast a world-space ray against evaluated scene meshes (or specific targets) using exact BVH trees.",
        {
            "origin": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "max_distance": {"type": "number", "default": 1000.0, "exclusiveMinimum": 0},
            "targets": {"type": "array", "items": {"type": "string"}},
            "evaluated": {"type": "boolean", "default": True},
        },
        required=["origin", "direction"],
        read_only=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_spatial_place",
        "Deterministically position meshes without floating or clipping: 'snap_to_ground', 'place_on_top' (raycast onto support surface), or 'align' (MIN/CENTER/MAX/DISTRIBUTE along X/Y/Z).",
        {
            "action": {"type": "string", "enum": ["snap_to_ground", "place_on_top", "align"]},
            "targets": {"type": "array", "items": {"type": "string"}, "description": "Target mesh names for 'snap_to_ground' or 'align'."},
            "target": {"type": "string", "description": "Target mesh name for 'place_on_top'."},
            "support": {"type": "string", "description": "Supporting mesh name for 'place_on_top'."},
            "ground_z": {"type": "number", "default": 0.0},
            "offset": {"type": "number", "default": 0.0, "description": "Vertical offset for 'place_on_top'."},
            "align_xy": {"type": "string", "enum": ["center"], "description": "Optional XY centering for 'place_on_top'."},
            "axis": {"type": "string", "enum": ["X", "Y", "Z"], "default": "X"},
            "mode": {"type": "string", "enum": ["MIN", "CENTER", "MAX", "DISTRIBUTE"], "default": "CENTER"},
            "reference": {"type": "string", "description": "Optional reference mesh for 'align'."},
            "evaluated": {"type": "boolean", "default": True},
        },
        required=["action"],
        destructive=True,
    ),
    _tool_def(
        "blinder_build_shader",
        "Build a Cycles material declaratively from either a curated procedural PBR preset (brushed_metal, wood, concrete, frosted_glass, ceramic, fabric, matte_plastic, emissive_neon) or a full node-graph spec {nodes, links} with automatic Blender 5.3 socket resolution and layout.",
        {
            "name": {"type": "string", "description": "Material name (optional when using a preset; defaults to Mat_<preset>)."},
            "preset": {
                "type": "string",
                "enum": [
                    "brushed_metal",
                    "wood",
                    "concrete",
                    "frosted_glass",
                    "ceramic",
                    "fabric",
                    "matte_plastic",
                    "emissive_neon",
                ],
                "description": "Curated procedural PBR material preset. Mutually exclusive with 'spec'.",
            },
            "params": {"type": "object", "description": "Optional parameter overrides when using 'preset'."},
            "spec": {"type": "object", "description": "Declarative shader graph spec {'nodes': [...], 'links': [...]}. Mutually exclusive with 'preset'."},
            "assign_to": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional object names to assign the created material to.",
            },
            "replace": {"type": "boolean", "default": True},
        },
        destructive=True,
    ),
    _tool_def(
        "blinder_build_geometry_nodes",
        "Compile a declarative Geometry Nodes graph {interface, nodes, links} into a GeometryNodeTree, optionally attach it as a NODES modifier on a target object, bind named Blender 5.3 modifier_inputs, and optionally apply it.",
        {
            "name": {"type": "string", "description": "Geometry node group name."},
            "spec": {"type": "object", "description": "Declarative Geometry Nodes spec {'interface': {...}, 'nodes': [...], 'links': [...]}."},
            "target": {"type": "string", "description": "Optional target object name to attach the Geometry Nodes modifier to."},
            "modifier_name": {"type": "string", "description": "Optional modifier name on 'target'."},
            "modifier_inputs": {"type": "object", "description": "Optional named input values for the attached Geometry Nodes modifier."},
            "apply_modifier": {"type": "boolean", "default": False},
            "replace": {"type": "boolean", "default": True},
        },
        required=["name", "spec"],
        destructive=True,
    ),
    _tool_def(
        "blinder_inspect_nodes",
        "Serialize an existing material's shader tree, a node group, or an object's Geometry Nodes modifier into Blinder's declarative JSON spec format (nodes, inputs, color ramps, interface sockets, links, and modifier inputs).",
        {
            "target": {"type": "string", "description": "Material name, node group name, or object name."},
            "tree_type": {"type": "string", "enum": ["AUTO", "SHADER", "GEOMETRY", "NODE_GROUP"], "default": "AUTO"},
            "modifier_name": {"type": "string", "description": "Optional Geometry Nodes modifier name when targeting an object."},
        },
        required=["target"],
        read_only=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_patch_nodes",
        "Incrementally edit an existing Shader or Geometry node tree (add/remove/update nodes, inputs, properties, color ramps, links, or Geometry Nodes modifier_inputs) without rebuilding from scratch.",
        {
            "target": {"type": "string", "description": "Material name, node group name, or object name."},
            "patch": {"type": "object", "description": "Patch object with optional add_interface, remove_links, remove_nodes, add_nodes, update_nodes, add_links, modifier_inputs."},
            "tree_type": {"type": "string", "enum": ["AUTO", "SHADER", "GEOMETRY", "NODE_GROUP"], "default": "AUTO"},
            "modifier_name": {"type": "string", "description": "Optional Geometry Nodes modifier name when targeting an object."},
        },
        required=["target", "patch"],
        destructive=True,
    ),
    _tool_def(
        "blinder_import_asset",
        "Import an external 3D asset (glTF/GLB, OBJ, PLY, SVG, or USD when compiled) into the current scene without mutating selection state. "
        "SVG logos import as one 2D curve. `options.as_mesh` fills the logo into a mesh, and `options.scale` defaults to 0.01. "
        "`generator` `direct3d` imports a Direct3D-V3 mesh (`.glb` by default; also `.obj` and `.ply`) and records a sibling `.mp4` when that file exists. "
        "A missing preview still imports. No model weights are bundled, and the MP4 is not decoded. "
        "`max_triangles` decimates when any imported mesh, or the imported total, exceeds that count, then Direct3D cleanup still runs. "
        "`preserve_normals` keeps incoming custom/split normals: Direct3D cleanup skips recalc and does not shade-smooth a mesh that already has custom normals. "
        "Direct3D imports return `stage_metrics` for the raw mesh, the decimated mesh when `max_triangles` is set, and the mesh after cleanup, plus `normals_preserved`. "
        "`retain_metrics` also stores that JSON on each mesh as `blinder_stage_metrics`. "
        "Returns newly imported object names, world bounds, and the preview path when present. "
        "When `max_triangles` is set, `triangles` reports `raw_triangles`, `final_triangles`, and `decimated`.",
        {
            "filepath": {"type": "string", "description": "Path to the 3D asset file to import."},
            "format": {
                "type": "string",
                "enum": ["AUTO", "GLTF", "OBJ", "PLY", "USD", "SVG"],
                "default": "AUTO",
            },
            "collection": {"type": "string", "description": "Optional collection name to place imported objects into."},
            "options": {
                "type": "object",
                "description": "Format-specific importer options. glTF bone_heuristic: BLENDER (default), "
                "TEMPERANCE (axis-aligned) or FORTUNE (aim at children; reports joint axes adjusted to preserve scale).",
            },
            "generator": {
                "type": "string",
                "enum": ["direct3d"],
                "description": "Optional generator cleanup. `direct3d` is Direct3D-V3.",
            },
            "max_triangles": {
                "type": "integer",
                "minimum": 1,
                "description": "Optional triangle budget. Meshes above this count, or a total above it, are decimated.",
            },
            "preserve_normals": {
                "type": "boolean",
                "default": False,
                "description": "Direct3D import: keep incoming custom/split normals instead of recalculating them and shade-smoothing over them.",
            },
            "retain_metrics": {
                "type": "boolean",
                "default": False,
                "description": "Direct3D import: also store stage_metrics JSON on each mesh as the blinder_stage_metrics custom property.",
            },
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["filepath"],
        destructive=True,
    ),
    _tool_def(
        "blinder_compile_scene",
        "Compile a declarative Blinder Scene IR JSON spec ({blinder_ir, materials, objects, constraints, exports}) directly into the live headless scene with transactional rollback on error. "
        "The spec matches the Scene IR JSON Schema from `blinder_introspect` kind `scene_ir` "
        "(object kinds and their params, shade, auto_uv, booleans, geometry_nodes, modifiers, material vs material_slots, preset/pbr/graph materials, node_groups). "
        "Set frame_rate: {fps: 30, fps_base: 1.001} for 30000/1001 fps. Omit to use 24 fps on replacement or inherit on append. "
        "Mesh morph_targets: [{name, deltas:[{vertex,offset:[x,y,z]}], keyframes:[{frame,value}]}]. "
        "A pbr image is a path, or {path, udim:[1001, 1002]} when the path contains <UDIM>. pbr.udim is that tile list for every <UDIM> path. "
        "Enum values match in either case. A geometry_nodes object does not need a placeholder mesh.",
        {
            "spec": {
                "type": "object",
                "description": (
                    "Declarative Scene IR object (materials, objects, constraints, exports). "
                    "A kind 'mesh' object may set material_slots (ordered material names), "
                    "face_materials (one slot index per face), groups (name to face indices, "
                    "stored as face boolean attributes), and sharp_angle_deg (shade smooth, then "
                    "Mesh.set_sharp_from_angle). Extract writes sharp_edges (vertex pairs) when "
                    "edges are sharp and no angle was stored. "
                    "kind 'geometry_nodes' creates an empty mesh and attaches the object's geometry_nodes list, "
                    "so no placeholder primitive is required. kind 'groom' rebuilds a hair curves object from "
                    "surface, groom node parameters, optional guides, and its Principled Hair material. "
                    "Top-level node_groups holds shared geometry-node "
                    "specs referenced by GeometryNodeGroup nodes via node_group (a group name). "
                    "modifiers run before geometry nodes unless after_geometry_nodes is true. "
                    "uv_project on an object with live geometry nodes is applied to the evaluated mesh. "
                    "The full document schema is `blinder_introspect` kind `scene_ir`."
                ),
            },
            "clear": {"type": "boolean", "default": True, "description": "Clear existing scene before compiling."},
            "base_dir": {"type": "string", "description": "Optional base directory for resolving relative import/export paths."},
            "run_exports": {"type": "boolean", "default": False, "description": "Run declared export entries after compilation."},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["spec"],
        destructive=True,
    ),
    _tool_def(
        "blinder_save_scene",
        "Save the current scene (or an explicit Scene IR spec) as a human-readable, git-diffable `.blinder.json` Scene IR file and return byte size and SHA-256.",
        {
            "filepath": {"type": "string", "description": "Destination `.blinder.json` path."},
            "spec": {"type": "object", "description": "Optional explicit Scene IR spec to save instead of extracting the live scene."},
            "freeze_uvs": {"type": "boolean", "default": False,
                           "description": "Save live mesh primitives as explicit base meshes and keep packed UV layers without reprojecting or repacking on load. Not for generators, imports, live geometry nodes, boolean recipes or explicit specs."},
            "include_node_graphs": {"type": "boolean", "default": True},
            "create_dirs": {"type": "boolean", "default": True},
        },
        required=["filepath"],
        destructive=True,
    ),
    _tool_def(
        "blinder_load_scene",
        "Load a `.blinder.json` Scene IR file from disk and compile it cleanly into the live Blinder session.",
        {
            "filepath": {"type": "string", "description": "Path to the `.blinder.json` Scene IR file."},
            "clear": {"type": "boolean", "default": True},
            "run_exports": {"type": "boolean", "default": False},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["filepath"],
        destructive=True,
    ),
    _tool_def(
        "blinder_patch_scene",
        "Apply a structured diff patch (`metadata`, `upsert_materials`, `remove_materials`, `upsert_objects`, `remove_objects`, `set_constraints`, `add_constraints`, `set_animation`, `set_lighting`, `set_exports`) to the current Scene IR or a `.blinder.json` file, returning the diff and recompiling. Mesh object fields material_slots, face_materials, groups, sharp_angle_deg, and sharp_edges travel on the object records upsert_objects merges. "
        "set_frame_rate changes playback speed without moving keys (null restores 24 fps). "
        "Patched documents match the Scene IR JSON Schema from `blinder_introspect` kind `scene_ir`.",
        {
            "patch": {"type": "object", "description": "Structured Scene IR patch dict."},
            "filepath": {"type": "string", "description": "Optional `.blinder.json` file to patch (and save back to disk when save=true). Omit to patch the live session IR."},
            "spec": {
                "type": "object",
                "description": "Optional inline Scene IR spec to patch instead of filepath or live scene. Schema: `blinder_introspect` kind `scene_ir`.",
            },
            "save": {"type": "boolean", "default": True},
            "recompile": {"type": "boolean", "default": True},
            "clear": {"type": "boolean", "default": True},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["patch"],
        destructive=True,
    ),
    _tool_def(
        "blinder_usd_stage",
        "Inspect an OpenUSD stage (`action: 'inspect'`), compose a non-destructive sublayer stage (`action: 'compose'`), author a VariantSet (`action: 'variant_set'`), or write a non-destructive UsdPreviewSurface material override layer (`action: 'material_override'`).",
        {
            "action": {
                "type": "string",
                "enum": ["inspect", "compose", "variant_set", "material_override"],
                "description": "USD stage operation.",
            },
            "filepath": {"type": "string", "description": "USD file path to inspect, or destination `.usda` path for compose / variant_set / material_override."},
            "output_usda": {"type": "string", "description": "Destination `.usda` path for compose, variant_set, or material_override."},
            "max_prims": {"type": "integer", "minimum": 1, "default": 500, "description": "Max prims returned for action='inspect'."},
            "sublayers": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Ordered USD layer paths (strongest opinion first) for action='compose'.",
            },
            "prim_path": {"type": "string", "description": "Absolute prim path that receives the VariantSet (action='variant_set')."},
            "variant_set_name": {"type": "string", "description": "VariantSet name (action='variant_set')."},
            "variants": {
                "type": "object",
                "description": "Map of variant name to spec ({reference|payload, color|base_color, metallic, roughness, attributes}) for action='variant_set'.",
            },
            "default_variant": {"type": "string", "description": "Variant selected by default (action='variant_set')."},
            "base_layer": {"type": "string", "description": "Optional weaker sublayer referenced by a variant set stage."},
            "target_layer": {"type": "string", "description": "USD layer sublayered under a material override (action='material_override')."},
            "bindings": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Material bindings ({prim_path, material_name, base_color?, metallic?, roughness?, emissive_color?, opacity?}) for action='material_override'.",
            },
            "up_axis": {"type": "string", "enum": ["Y", "Z"], "default": "Y"},
            "meters_per_unit": {"type": "number", "exclusiveMinimum": 0, "default": 1.0},
            "default_prim": {"type": "string"},
            "relative_paths": {"type": "boolean", "default": True},
            "create_dirs": {"type": "boolean", "default": True},
        },
        required=["action"],
        destructive=True,
    ),
    _tool_def(
        "blinder_animate",
        "Author headless animation: insert transform keyframes (`action: 'set_keyframes'`), set the playhead and read evaluated transforms (`action: 'set_frame'`), build an object or camera turntable (`action: 'turntable'`), or clear animation (`action: 'clear'`). Rotation values are radians; keyframes may also use `rotation_degrees`.",
        {
            "action": {
                "type": "string",
                "enum": ["set_keyframes", "set_frame", "turntable", "clear"],
                "description": "Animation operation.",
            },
            "target": {"type": "string", "description": "Object name for action='set_keyframes'."},
            "frame": {
                "type": "integer",
                "description": "Scene frame to evaluate for action='set_frame'.",
            },
            "targets": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Object names for action='turntable' or 'clear'. Omit to use all meshes (turntable) or every scene object (clear).",
            },
            "keyframes": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Keyframe dicts {frame, location?, rotation?, rotation_degrees?, scale?} for action='set_keyframes'.",
            },
            "interpolation": {"type": "string", "default": "LINEAR"},
            "frame_start": {"type": "integer"},
            "frame_end": {"type": "integer"},
            "frames": {"type": "integer", "minimum": 1, "default": 36, "description": "Turntable frame count."},
            "start_frame": {"type": "integer", "default": 1},
            "axis": {"type": "string", "enum": ["X", "Y", "Z", "x", "y", "z"], "default": "Z"},
            "revolutions": {"type": "number", "default": 1.0},
            "mode": {"type": "string", "enum": ["object", "camera"], "default": "object"},
            "rig_name": {"type": "string", "default": "BlinderTurntableRig"},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["action"],
        destructive=True,
    ),
    _tool_def(
        "blinder_render_turntable",
        "Render evenly spaced turntable frames (or evaluated scene-animation frames) and return an optional stitched contact-sheet PNG inline, just like `blinder_render_multiview`. "
        + mode_catalog_sentence(),
        {
            "output_dir": {"type": "string", "description": "Optional output directory. If omitted, uses a managed session directory."},
            "targets": {"type": "array", "items": {"type": "string"}, "description": "Optional object names to frame."},
            "frames": {"type": "integer", "minimum": 1, "default": 8},
            "elevation_deg": {"type": "number", "default": 25.0},
            "resolution": {
                "type": "array",
                "items": {"type": "integer"},
                "minItems": 2,
                "maxItems": 2,
                "default": [256, 256],
            },
            "samples": {"type": "integer", "minimum": 1, "maximum": 4096, "default": 8},
            "mode": _RENDER_MODE_SCHEMA,
            **_ATTRIBUTE_SCHEMA,
            "engine": {"type": "string", "default": "CYCLES"},
            "contact_sheet": {"type": "boolean", "default": True},
            "sheet_columns": {"type": "integer", "minimum": 1, "default": 4},
            "start_angle_deg": {"type": "number", "default": 0.0},
            "use_scene_animation": {"type": "boolean", "default": False},
            "frame_start": {"type": "integer"},
            "frame_end": {"type": "integer"},
            "inline_image": {"type": "boolean", "default": True, "description": "Include the contact sheet (or first frame) PNG directly in MCP tool content."},
            "timeout_s": {"type": "number", "minimum": 0},
            "lighting_preset": {"type": "string", "description": "Optional lighting preset applied for the turntable frames, then removed."},
        },
        read_only=True,
    ),
    _tool_def(
        "blinder_render_video",
        "Render a camera move to one movie file. `move` `turntable` orbits azimuth across `frames` and holds elevation. "
        "`move` `arc` interpolates azimuth and elevation from the start pose to `azimuth_end_deg` and `elevation_end_deg`. "
        "`move` `scene` renders through `camera` or `scene.camera`, or a static auto-framed view, and advances the timeline. "
        "`move` `path` interpolates `camera_path` keyframes with location, look_at, and optional lens, fstop, focus_distance, and roll. "
        "`use_scene_animation` evaluates armatures, shape keys, and drivers on each output frame. "
        "Each frame uses the `blinder_render_view` camera framing unless a scene camera or path pose replaces it. "
        "Optional `dof`, `motion_blur`, `shutter`, `sensor_width`, and lens shift apply to the render. "
        "Frames are written by the direct movie writer. The default format is mp4. "
        "The result includes a probe of the file (codec, color tags, and audio fields). Omit `colorspace` for BT.709. "
        "Optional `audio` mixes tracks into mp4 or mov. "
        + mode_catalog_sentence(),
        {
            "filepath": {"type": "string", "description": "Output movie path."},
            "move": {
                "type": "string",
                "enum": ["turntable", "arc", "scene", "path"],
                "default": "turntable",
                "description": "turntable orbits azimuth. arc changes azimuth and elevation. scene uses the scene camera. path follows camera_path.",
            },
            "frames": {"type": "integer", "minimum": 1, "maximum": 2400, "default": 8, "description": "Output frame count. Turntable and arc stay within 512 unless use_scene_animation is true. Animation clips may use up to 2400."},
            "fps": {"type": "number", "exclusiveMinimum": 0, "maximum": 240, "default": 24},
            "format": {
                "type": "string",
                "enum": ["mp4", "mov", "apng"],
                "default": "mp4",
            },
            "colorspace": {
                "type": "string",
                "description": "Optional movie colorspace. Omit for BT.709.",
            },
            "targets": {"type": "array", "items": {"type": "string"}, "description": "Optional object names to frame."},
            "view": {"type": "string", "default": "iso", "description": "Start view when azimuth_deg or elevation_deg is omitted."},
            "azimuth_deg": {"type": "number", "description": "Start azimuth in degrees."},
            "elevation_deg": {"type": "number", "description": "Start elevation in degrees. Held for a turntable."},
            "azimuth_end_deg": {"type": "number", "description": "Arc end azimuth. Defaults to the start plus 90 degrees."},
            "elevation_end_deg": {"type": "number", "description": "Arc end elevation. Defaults to the start plus 25 degrees."},
            "resolution": {
                "type": "array",
                "items": {"type": "integer"},
                "minItems": 2,
                "maxItems": 2,
                "default": [512, 512],
                "description": "[width, height] in pixels.",
            },
            "samples": {"type": "integer", "minimum": 1, "maximum": 4096, "default": 32},
            "lens": {"type": "number", "default": 50.0},
            "margin": {"type": "number", "default": 1.18},
            "auto_light": {"type": "boolean", "default": True},
            "background_color": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 4},
            "device": {"type": "string", "default": "AUTO", "description": "'AUTO', 'GPU', or 'CPU'."},
            "use_denoising": {"type": "boolean", "default": False},
            "mode": _RENDER_MODE_SCHEMA,
            **_ATTRIBUTE_SCHEMA,
            "transparent": {"type": "boolean", "default": False},
            "audio": {
                "description": "Optional audio path, track dict, or list of tracks mixed into mp4 or mov.",
            },
            "use_scene_animation": {"type": "boolean", "default": False, "description": "Advance the scene frame for each output frame."},
            "frame_start": {"type": "integer", "description": "First scene frame. Defaults to the scene frame start when animation is on."},
            "frame_end": {"type": "integer", "description": "Last scene frame, inclusive. When omitted, `frames` samples start at frame_start."},
            "frame_step": {"type": "integer", "minimum": 1, "default": 1},
            "camera": {"type": "string", "description": "Camera object for move='scene'. Defaults to scene.camera."},
            "camera_path": {
                "type": "array",
                "description": "Keyframes for move='path'. Each item has location, look_at, and optional frame or t, lens, fstop, focus_distance, and roll_deg.",
            },
            "dof": {
                "type": "object",
                "description": "Optional depth of field: enabled, fstop > 0, focus_target object name or [x, y, z], focus_distance > 0, blades >= 0, ratio.",
            },
            "motion_blur": {"type": "boolean", "description": "Enable Cycles motion blur for this render."},
            "shutter": {"type": "number", "exclusiveMinimum": 0, "description": "Motion blur shutter. Defaults to 0.5 when motion_blur is set."},
            "sensor_width": {"type": "number", "exclusiveMinimum": 0, "description": "Camera sensor width in millimeters."},
            "shift_x": {"type": "number", "description": "Horizontal lens shift."},
            "shift_y": {"type": "number", "description": "Vertical lens shift."},
            "color_management": {
                "type": "object",
                "description": "Optional view transform override: view_transform, look, exposure (EV), gamma. Restored after the render.",
                "properties": {
                    "view_transform": {"type": "string"},
                    "look": {"type": "string"},
                    "exposure": {"type": "number"},
                    "gamma": {"type": "number", "exclusiveMinimum": 0},
                },
            },
            "bloom": {
                "type": "object",
                "description": "Linear-space bloom applied to each frame before the display transform.",
                "properties": {
                    "enabled": {"type": "boolean"},
                    "threshold": {"type": "number"},
                    "intensity": {"type": "number"},
                    "radius": {"type": "number", "exclusiveMinimum": 0},
                },
            },
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["filepath"],
        read_only=True,
    ),
    _tool_def(
        "blinder_setup_lighting",
        "Set up, clear, or list curated headless lighting rigs and lookdev backdrops. "
        "`action: 'setup'` builds an auto-scaled preset (studio_three_point, softbox_product, outdoor_sun_sky Nishita sky, "
        "dramatic_rim, gallery_top, or hdri_environment). `action: 'clear'` removes only tagged Blinder lighting rig objects. "
        "`action: 'presets'` returns the catalog. Optional backdrop builds a curved studio cyclorama under the subject.",
        {
            "action": {
                "type": "string",
                "enum": ["setup", "clear", "presets"],
                "description": "Lighting operation.",
            },
            "preset": {"type": "string", "description": "Preset name for action='setup' (default studio_three_point)."},
            "targets": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Optional subject object names. Omit to fit all non-rig meshes (or unit bounds if the scene is empty).",
            },
            "intensity": {"type": "number", "minimum": 0, "default": 1.0},
            "rotation_deg": {"type": "number", "default": 0.0, "description": "Yaw of area/spot rigs, added to Nishita sun rotation, or HDRI Z rotation."},
            "color_temp_shift": {"type": "number", "default": 0.0, "description": "Warm (positive) or cool (negative) shift for rig lights, roughly -1 to 1."},
            "background_color": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 4},
            "backdrop": {"type": "boolean", "default": False, "description": "Add a matte curved cyclorama under the subject."},
            "backdrop_color": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 4},
            "backdrop_roughness": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.65},
            "hdri_path": {"type": "string", "description": "Required for preset hdri_environment. HDR, EXR, or other environment image."},
            "sun_elevation_deg": {"type": "number", "default": 35.0, "description": "Nishita sun elevation in degrees for outdoor_sun_sky."},
            "sun_rotation_deg": {"type": "number", "default": 45.0, "description": "Nishita sun rotation in degrees for outdoor_sun_sky."},
            "air_density": {"type": "number", "minimum": 0, "default": 1.0},
            "dust_density": {"type": "number", "minimum": 0, "default": 1.0, "description": "Nishita aerosol/dust density (Blender 5.3 RNA aerosol_density)."},
            "strength": {"type": "number", "minimum": 0, "default": 1.0, "description": "World background strength multiplier."},
            "collection_name": {"type": "string", "default": "BlinderLightingRig"},
            "replace": {"type": "boolean", "default": True, "description": "Replace an existing Blinder lighting rig in collection_name."},
            "reset_world": {"type": "boolean", "default": False, "description": "When action='clear', also remove the tagged lighting world."},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["action"],
        destructive=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_generate_asset",
        "Generate a watertight parametric assembly (room_shell, table, chair, cabinet, staircase, beveled_enclosure, tree, cable, rock, fence, terrain, impostor, profile_extrude, lathe, sweep, loft, grille) or list the generator catalog. "
        "Lathe params include preserve_z and caps. "
        "Assemblies rest on z=0, use outward normals, unit scale, and UVs, and do not interpenetrate.",
        {
            "action": {
                "type": "string",
                "enum": ["generate", "catalog"],
                "default": "generate",
                "description": "Use 'catalog' to list generators. Omit or use 'generate' with 'kind' to build an assembly.",
            },
            "kind": {
                "type": "string",
                "enum": ["room_shell", "table", "chair", "cabinet", "staircase", "beveled_enclosure", "tree", "cable", "rock", "fence", "terrain", "impostor", "profile_extrude", "lathe", "sweep", "loft", "grille"],
                "description": "Parametric assembly kind. Required unless action is 'catalog'.",
            },
            "name": {"type": "string", "description": "Root object name."},
            "params": {"type": "object", "description": "Kind-specific dimensions and flags (see the catalog)."},
            "location": {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 3,
                "maxItems": 3,
                "description": "World location of the footprint center. Parts rest on this Z.",
            },
            "materials": {
                "type": "object",
                "description": "Optional map of part role to a material name, RGB(A) color, or PBR dict.",
            },
            "collection": {"type": "string", "description": "Optional collection name."},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        destructive=True,
    ),
    _tool_def(
        "blinder_scatter",
        "Deterministically scatter prototype meshes onto the upward-facing surface of an object using BVH raycasts. "
        "Instances sit flush on the hit (offset by local min_z) and are rejected when they violate min_spacing.",
        {
            "surface": {"type": "string", "description": "Mesh or assembly root to scatter onto."},
            "prototypes": {
                "type": "array",
                "items": {"type": "string"},
                "minItems": 1,
                "description": "Prototype mesh object names to duplicate.",
            },
            "count": {"type": "integer", "minimum": 1, "default": 12},
            "seed": {"type": "integer", "default": 42, "description": "RNG seed. The same seed reproduces the same placements."},
            "min_spacing": {"type": "number", "minimum": 0, "default": 0.15},
            "margin": {"type": "number", "minimum": 0, "default": 0.05},
            "align_to_normal": {"type": "boolean", "default": True},
            "random_yaw": {"type": "boolean", "default": True},
            "scale_range": {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 2,
                "maxItems": 2,
                "default": [0.85, 1.15],
            },
            "max_attempts": {"type": "integer", "minimum": 1},
            "collection": {"type": "string"},
            "prefix": {"type": "string", "default": "Scatter"},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["surface", "prototypes"],
        destructive=True,
    ),
    _tool_def(
        "blinder_optimize_mesh",
        "Clean, decimate, voxel-remesh, or build an automatic LOD chain for one mesh, including a USD LOD VariantSet. "
        "`cleanup` welds doubles, drops loose geometry, dissolves degenerates, and recalculates outward normals. "
        "It reports non-manifold, boundary, and wire edges plus whether the mesh stayed watertight. "
        "`guard_topology` discards a cleanup that adds those edges or opens a watertight mesh and leaves the original mesh in place. "
        "`repair` fills holes, deletes small face islands, recalculates flipped normals, mirrors negative UV islands, and dissolves degenerates. "
        "`decimate` collapses to `ratio` or `target_triangles` and keeps existing UVs. "
        "`remesh` runs a voxel remesh and reports whether the result is watertight. "
        "`lod_chain` writes LOD0..N copies (ratio 1.0 copies the source), stores a screen-coverage threshold, and can bake tangent normals from LOD0 into that LOD's material at a lower resolution. "
        "`usd_lod` exports each LOD as a #usda 1.0 layer and a master file with variantSets = \"LOD\" plus blinder:screenCoverage. "
        "`gltf_lod` writes one GLB and records the lower LODs with MSFT_lod on the LOD0 node.",
        {
            "action": {
                "type": "string",
                "enum": ["cleanup", "decimate", "remesh", "lod_chain", "usd_lod", "gltf_lod", "repair"],
                "description": "Optimization operation.",
            },
            "target": {"type": "string", "description": "Mesh object name."},
            "merge_distance": {"type": "number", "minimum": 0, "default": 0.0001},
            "remove_loose": {"type": "boolean", "default": True},
            "dissolve_degenerate": {"type": "boolean", "default": True},
            "recalc_normals": {"type": "boolean", "default": True},
            "triangulate": {"type": "boolean", "default": False},
            "guard_topology": {
                "type": "boolean",
                "default": False,
                "description": "When true, keep the original mesh if cleanup adds non-manifold, boundary, or wire edges, or opens a watertight mesh. The result then sets reverted and attempted_after.",
            },
            "target_triangles": {
                "description": "Triangle budget. An integer for decimate, or an array of integers aligned with ratios for lod_chain.",
            },
            "ratio": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "description": "Collapse ratio in (0, 1]."},
            "mode": {
                "type": "string",
                "enum": ["COLLAPSE", "UNSUBDIVIDE", "DISSOLVE"],
                "default": "COLLAPSE",
            },
            "preserve_uvs": {"type": "boolean", "default": True},
            "copy_name": {"type": "string", "description": "Duplicate the mesh under this name before decimate or remesh."},
            "voxel_size": {"type": "number", "exclusiveMinimum": 0, "default": 0.05},
            "adaptivity": {"type": "number", "minimum": 0, "maximum": 1, "default": 0},
            "smooth_normals": {"type": "boolean", "default": True},
            "project_uvs": {"type": "boolean", "default": True},
            "ratios": {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 1,
                "description": "LOD ratios relative to the source. 1.0 copies the source as that LOD.",
            },
            "prefix": {"type": "string", "description": "LOD object name prefix. Defaults to the source object name."},
            "collection": {"type": "string"},
            "keep_source": {"type": "boolean", "default": True},
            "bake_normals": {"type": "boolean", "default": False},
            "bake_output_dir": {"type": "string", "description": "Directory for high-to-low tangent normal maps. Required when bake_normals is true."},
            "bake_resolution": {"type": "integer", "minimum": 1, "default": 512},
            "filepath": {"type": "string", "description": "Destination GLB for gltf_lod."},
            "output_dir": {"type": "string", "description": "Directory for usd_lod layers and the master VariantSet."},
            "name": {"type": "string", "description": "Asset name used for LOD filenames. Defaults to the object name."},
            "profile": {"type": "string", "default": "usd_ascii", "description": "Export profile. usd_ascii always yields #usda 1.0 layers."},
            "prim_path": {"type": "string", "default": "/Asset"},
            "default_variant": {"type": "string", "default": "LOD0"},
            "clean_temp_lods": {"type": "boolean", "default": True, "description": "Delete generated LOD objects after usd_lod export."},
            "fill_holes": {"type": "boolean", "default": True},
            "hole_sides": {"type": "integer", "minimum": 0, "default": 0, "description": "Max edges of a hole to fill. 0 fills every boundary."},
            "min_island_area": {"type": "number", "minimum": 0, "description": "Delete face islands smaller than this area, except the largest island."},
            "min_island_faces": {"type": "integer", "minimum": 1, "description": "Delete face islands with fewer faces than this, except the largest island."},
            "fix_flipped": {"type": "boolean", "default": True},
            "degenerate_distance": {"type": "number", "minimum": 0, "default": 1e-6},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["action", "target"],
        destructive=True,
    ),
    _tool_def(
        "blinder_uv",
        "Unwrap and pack one mesh. Actions call the UV operators: smart_project, unwrap, cube_project, "
        "cylinder_project, sphere_project, seams_from_islands, minimize_stretch, average_islands_scale, and pack. "
        "unwrap, pack, seams_from_islands, minimize_stretch, average_islands_scale, and texel_density accept "
        "material_slots, face_indices, and island_ids; omitted scope still edits the whole mesh. "
        "texel_density scales each UV island so texture_size * sqrt(uv_area / world_area) matches density. "
        "repack_local packs only that scope into [0, 1] and leaves other materials and UV layers in place. "
        "repair_overlaps splits unintentional overlaps, including a chart that overlaps itself, "
        "and repacks until those overlaps are gone. Exact stacks stay when allow_exact_uv_stacks is true. "
        "It returns before_overlaps, after_overlaps, repaired_materials, and repaired_faces. "
        "smart_project and pack keep the requested margin on small island sets. On a dense island set, "
        "adaptive_margin (the default) caps that margin so gutters cannot collapse the charts, and the "
        "result includes margin_report with the effective margin. "
        "set_material_density applies material_densities per slot, with optional relative weights and repack. "
        "lightmap unwraps charts into a second layer (default Lightmap), packs every name in `names` with uv.pack_islands, "
        "and restores each mesh's editing and render UV selections. "
        "export_layout writes the UV layout to `filepath` as PNG or SVG (`mode`), the headless equivalent of uv.export_layout.",
        {
            "action": {
                "type": "string",
                "enum": [
                    "smart_project",
                    "unwrap",
                    "cube_project",
                    "cylinder_project",
                    "sphere_project",
                    "seams_from_islands",
                    "minimize_stretch",
                    "average_islands_scale",
                    "pack",
                    "texel_density",
                    "lightmap",
                    "export_layout",
                    "repack_local",
                    "repair_overlaps",
                    "set_material_density",
                ],
            },
            "target": {"type": "string", "description": "Mesh object name."},
            "names": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Meshes packed into one lightmap atlas. Defaults to target.",
            },
            "uv_layer": {"type": "string"},
            "angle_limit_deg": {"type": "number", "default": 66},
            "island_margin": {"type": "number", "minimum": 0, "default": 0.02},
            "margin": {"type": "number", "minimum": 0},
            "adaptive_margin": {
                "type": "boolean",
                "default": True,
                "description": "Cap island_margin or margin when the island count would make SCALED padding collapse charts. smart_project, pack, repack_local, and repair_overlaps.",
            },
            "margin_budget": {
                "type": "number",
                "exclusiveMinimum": 0,
                "exclusiveMaximum": 1,
                "default": 0.25,
                "description": "Largest fraction of each UV axis that adaptive gutters may occupy.",
            },
            "max_unwrap_faces": {
                "type": "integer",
                "minimum": 0,
                "default": 4096,
                "description": "repair_overlaps skips the local unwrap when more offending faces than this need repair.",
            },
            "method": {"type": "string", "enum": ["ANGLE_BASED", "CONFORMAL"], "default": "ANGLE_BASED"},
            "cube_size": {"type": "number", "exclusiveMinimum": 0},
            "iterations": {"type": "integer", "minimum": 1, "default": 16},
            "blend": {"type": "number", "minimum": 0, "maximum": 1, "default": 0},
            "mark_seams": {"type": "boolean", "default": True},
            "mark_sharp": {"type": "boolean", "default": False},
            "rotate": {"type": "boolean", "default": True},
            "scale": {"type": "boolean", "default": True},
            "density": {"type": "number", "exclusiveMinimum": 0, "description": "Target texels per world unit for texel_density."},
            "texture_size": {"type": "number", "exclusiveMinimum": 0, "default": 1024},
            "material_slots": {
                "type": "array",
                "items": {"anyOf": [{"type": "integer"}, {"type": "string"}]},
                "description": "Material indices or names. Limits unwrap, pack, seams, stretch, average scale, texel density, repack_local, repair_overlaps, and set_material_density.",
            },
            "face_indices": {"type": "array", "items": {"type": "integer"}, "description": "Face indices to edit. Intersected with the other scope filters."},
            "island_ids": {"type": "array", "items": {"type": "integer"}, "description": "UV island indices, ordered by the lowest face index in each island."},
            "keep_stacks": {"type": "boolean", "default": False, "description": "repack_local: keep coincident or mirrored islands on the same destination."},
            "allow_exact_uv_stacks": {"type": "boolean", "default": True, "description": "repair_overlaps: leave intentional exact or mirrored stacks stacked."},
            "cross_material": {"type": "boolean", "default": False, "description": "repair_overlaps: also separate faces that overlap across material slots."},
            "stacked_materials": {
                "type": "array",
                "items": {"anyOf": [{"type": "integer"}, {"type": "string"}]},
                "description": "Materials whose exact UV stacks repair_overlaps must keep.",
            },
            "stack_tolerance": {"type": "number", "exclusiveMinimum": 0, "default": 1e-4},
            "split_seams": {"type": "boolean", "default": True},
            "unwrap": {"type": "boolean", "default": True, "description": "repair_overlaps: locally unwrap the offending faces before repacking."},
            "material_densities": {
                "type": "object",
                "additionalProperties": {"type": "number"},
                "description": "set_material_density: map of material name or index to a texel density, or to a relative weight when relative is true.",
            },
            "relative": {"type": "boolean", "default": False},
            "base_density": {"type": "number", "exclusiveMinimum": 0, "description": "Density multiplied by relative weights. Defaults to texture_size."},
            "repack": {"type": "boolean", "default": False, "description": "set_material_density: repack each edited material into [0, 1] after scaling."},
            "filepath": {"type": "string", "description": "PNG or SVG path for action='export_layout'."},
            "mode": {"type": "string", "enum": ["PNG", "SVG"], "default": "PNG"},
            "size": {"type": "integer", "minimum": 16, "maximum": 2048, "default": 256},
            "opacity": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.25},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["action", "target"],
        destructive=True,
    ),
    _tool_def(
        "blinder_rig",
        "Author articulated mechanical rigs. `action: 'create'` builds an armature from bone head/tail pairs "
        "(optional parent, connected, roll, XYZ or quaternion rotation mode, and degree rotation limits). "
        "`bind_rigid` attaches one mesh to a bone with a glTF/USD-ready vertex group (`method: 'weights'`, the default) "
        "or `parent_type='BONE'` (`method: 'bone_parent'`). `bind_skinned` computes distance or surface weights "
        "and adds an Armature modifier. `set_pose` writes pose channels "
        "and, when `frame` is set, inserts linearly interpolated joint keyframes. `reset_pose` restores identity. "
        "`inspect` returns rest and posed world-space joints, constraints, and bound meshes.",
        {
            "action": {
                "type": "string",
                "enum": ["create", "bind_rigid", "bind_skinned", "set_pose", "reset_pose", "inspect"],
                "description": "Rig operation.",
            },
            "name": {"type": "string", "description": "Armature name for action='create'."},
            "bones": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Bone dicts {name, head, tail, parent?, connected?, roll?, rotation_mode?, limits?} for action='create'.",
            },
            "location": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "rotation": {
                "type": "array",
                "items": {"type": "number"},
                "minItems": 3,
                "maxItems": 3,
                "description": "Armature object rotation in radians (XYZ).",
            },
            "collection": {"type": "string"},
            "replace": {"type": "boolean", "default": True},
            "mesh": {"type": "string", "description": "Mesh object to bind."},
            "armature": {"type": "string", "description": "Armature object name."},
            "bone": {"type": "string", "description": "Bone name for action='bind_rigid'."},
            "method": {
                "type": "string",
                "description": "bind_rigid: weights (default) or bone_parent. bind_skinned: envelope (default), "
                               "nearest_bone, diffusion, or harmonic interpolation from weight_locks on every island.",
            },
            "keep_transform": {"type": "boolean", "default": True},
            "falloff": {"type": "number", "exclusiveMinimum": 0, "default": 1.0},
            "max_influences": {"type": "integer", "minimum": 1, "maximum": 32,
                               "description": "Keep the strongest N weights per vertex and renormalize. Use 4 for mobile."},
            "weight_locks": {
                "type": "array", "minItems": 1,
                "description": "bind_skinned: replace selected vertices' automatic weights. Use disjoint zero-based "
                               "indices and complete bone maps summing to one; e.g. lock soles to foot joints.",
                "items": {"type": "object", "additionalProperties": False, "required": ["vertices", "weights"],
                          "properties": {
                              "vertices": {"type": "array", "minItems": 1, "items": {"type": "integer", "minimum": 0}},
                              "weights": {"type": "object", "additionalProperties": {
                                  "type": "number", "exclusiveMinimum": 0, "maximum": 1}},
                          }},
            },
            "poses": {
                "type": "object",
                "description": "Map of bone name to {location?, rotation?, rotation_degrees?, scale?} for action='set_pose'.",
            },
            "frame": {"type": "integer", "description": "When set, insert pose keyframes on this frame."},
            "interpolation": {"type": "string", "default": "LINEAR"},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["action"],
        destructive=True,
    ),
    _tool_def(
        "blinder_boolean",
        "Apply a mesh boolean and bake it into the target. `operation` is DIFFERENCE (default), UNION, or INTERSECT. "
        "`solver` is EXACT (GMP, default), FLOAT, or MANIFOLD. "
        "Cutters are applied in order. `delete_cutters` removes them; `hide_cutters` hides them from viewport and render. "
        "Scene IR `booleans` run the same operation after placement constraints and are kept on save so load rebuilds the cut.",
        {
            "target": {"type": "string", "description": "Mesh object that receives the boolean."},
            "cutters": {
                "description": "Cutter mesh name, or a list of cutter mesh names applied in order.",
            },
            "operation": {
                "type": "string",
                "enum": ["DIFFERENCE", "UNION", "INTERSECT"],
                "default": "DIFFERENCE",
            },
            "solver": {
                "type": "string",
                "enum": ["EXACT", "FLOAT", "MANIFOLD"],
                "default": "EXACT",
            },
            "delete_cutters": {"type": "boolean", "default": False},
            "hide_cutters": {"type": "boolean", "default": False},
            "hole_tolerant": {
                "type": "boolean",
                "default": False,
                "description": "Exact solver only. Slower, better when operands have holes.",
            },
            "use_self": {"type": "boolean", "default": False, "description": "Allow self-intersection in the operands."},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["target", "cutters"],
        destructive=True,
    ),
    _tool_def(
        "blinder_set_normals",
        "Set shading on one mesh. `mode` is `smooth` (shared vertex normals; sharp edges cleared), "
        "`flat` (one normal per face), or `angle` (shade smooth, then mark edges with "
        "`Mesh.set_sharp_from_angle`). `angle_deg` is degrees in [0, 180] and is required for `angle`. "
        "On an object with live geometry nodes the shading is appended at the end of the modifier stack "
        "so it affects the evaluated mesh.",
        {
            "name": {"type": "string", "description": "Mesh object name."},
            "mode": {
                "type": "string",
                "enum": ["smooth", "flat", "angle"],
                "description": "smooth, flat, or by-angle shading.",
            },
            "angle_deg": {
                "type": "number",
                "minimum": 0,
                "maximum": 180,
                "description": "Degrees. Required when mode is 'angle'. Edges sharper than this are marked sharp.",
            },
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["name", "mode"],
        destructive=True,
        idempotent=True,
    ),
    _tool_def(
        "blinder_make_texture",
        "Write a tileable procedural texture with numpy. "
        "`kind` is `noise`, `voronoi`, `fbm`, `ridged`, `crystal` (Worley F2-F1), `domain_warp`, `bricks`, `scratches`, "
        "`tiles` (grout grid over brick and Voronoi), or `weave` (two perpendicular ridged bands multiplied into height). "
        "`size` is the square pixel count. The same `seed` repeats the same pixels. "
        "`tile_size` is the tile width as a fraction of the image. `grout` is the line width as a fraction of one tile. "
        "`variation` tints each tile. `threads` and `thickness` shape the weave. "
        "`minimum` and `maximum` clamp the field into that range (0 to 1). Opposite edges are the same sample, so the image tiles. "
        "`grayscale` writes one channel. `depth` is 8 or 16 bits per sample. "
        "Sample 0 stores 0.0 and the full-scale sample stores 1.0. "
        "`normal` also writes an OpenGL height-to-normal map (green is up) and the result returns both paths. "
        "`blinder_process_texture` action `height_to_normal` is unchanged.",
        {
            "filepath": {"type": "string", "description": "Destination .png path."},
            "kind": {
                "type": "string",
                "enum": ["noise", "voronoi", "fbm", "ridged", "crystal", "domain_warp", "bricks", "scratches", "tiles", "weave"],
                "default": "noise",
            },
            "size": {"type": "integer", "minimum": 2, "maximum": 2048, "default": 256},
            "seed": {"type": "integer", "minimum": 0, "default": 0},
            "minimum": {"type": "number", "minimum": 0, "maximum": 1, "default": 0},
            "maximum": {"type": "number", "minimum": 0, "maximum": 1, "default": 1},
            "cells": {"type": "integer", "minimum": 1, "maximum": 256, "default": 8, "description": "Lattice cells per side."},
            "octaves": {"type": "integer", "minimum": 1, "maximum": 8, "default": 4, "description": "fbm and ridged octave count."},
            "persistence": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.5},
            "warp": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.2, "description": "domain_warp offset as a fraction of the image."},
            "tile_size": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "default": 0.25, "description": "Tile width as a fraction of the image."},
            "grout": {"type": "number", "minimum": 0, "maximum": 0.49, "default": 0.08, "description": "Grout width as a fraction of one tile."},
            "variation": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.35, "description": "Per-tile color variation."},
            "threads": {"type": "integer", "minimum": 1, "maximum": 64, "default": 8, "description": "Weave threads along each side."},
            "thickness": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "default": 0.45, "description": "Weave band width as a fraction of one thread."},
            "normal": {"type": "string", "description": "Also write an OpenGL height-to-normal PNG at this path."},
            "strength": {"type": "number", "minimum": 0, "default": 2, "description": "Slope scale for the normal preset."},
            "grayscale": {"type": "boolean", "default": False},
            "depth": {"type": "integer", "enum": [8, 16], "default": 8},
            "create_dirs": {"type": "boolean", "default": True},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["filepath"],
        idempotent=True,
    ),
    _tool_def(
        "blinder_edit_mesh",
        "Edit one mesh with a bmesh operator. `select` keeps faces that match every supplied filter: "
        "`normal` plus `normal_angle_deg` (cone around that direction), `bbox_min`/`bbox_max` (local face center), "
        "`material` (slot name or index), `island` (index or `largest`), `min_area`, and `group` (vertex group). "
        "An empty select uses every face. "
        "`extrude` moves the new faces along their average normal by `distance`. "
        "`inset` uses `thickness` and `depth`. `bevel` uses `offset` and `segments`. "
        "`bridge` connects the boundary edges of the selection. `dissolve` and `delete` remove the selected faces. "
        "`split` writes each island, material slot, or normal-axis group to its own object and keeps the first group on the source. "
        "`mirror` uses `axis` X, Y, or Z. `symmetrize` `direction` names the side that is kept and copied across: `-X` fills +X from the -X geometry. "
        "`bisect` cuts with `plane_co` and `plane_no` and can clear one side. "
        "`normalize` scales to `dimensions` or `max_size`, sets the origin to `bounds_center` or `bottom_center`, places that origin at the world origin, and applies rotation and scale.",
        {
            "name": {"type": "string", "description": "Mesh object name."},
            "action": {
                "type": "string",
                "enum": [
                    "extrude",
                    "inset",
                    "bevel",
                    "bridge",
                    "dissolve",
                    "delete",
                    "split",
                    "mirror",
                    "symmetrize",
                    "bisect",
                    "normalize",
                ],
            },
            "select": {
                "type": "object",
                "description": "Face filter. Keys combine with AND.",
                "properties": {
                    "normal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "normal_angle_deg": {"type": "number", "minimum": 0, "maximum": 180, "default": 30},
                    "bbox_min": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "bbox_max": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "material": {"description": "Material name or slot index."},
                    "island": {"description": "Island index, or the string largest."},
                    "min_area": {"type": "number", "minimum": 0},
                    "group": {"type": "string", "description": "Vertex group name. A face matches when every vertex has weight."},
                },
            },
            "distance": {"type": "number", "default": 0.1},
            "thickness": {"type": "number", "default": 0.1},
            "depth": {"type": "number", "default": 0},
            "offset": {"type": "number", "default": 0.05},
            "segments": {"type": "integer", "minimum": 1, "default": 1},
            "axis": {"type": "string", "enum": ["X", "Y", "Z"], "default": "X"},
            "direction": {"type": "string", "enum": ["-X", "-Y", "-Z", "X", "Y", "Z"], "default": "X"},
            "plane_co": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "plane_no": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "clear_outer": {"type": "boolean", "default": False},
            "clear_inner": {"type": "boolean", "default": False},
            "split_mode": {"type": "string", "enum": ["island", "material", "normal"], "default": "island"},
            "normal_angle_deg": {"type": "number", "minimum": 0, "maximum": 180, "default": 1},
            "merge_dist": {"type": "number", "minimum": 0, "default": 0},
            "dimensions": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "max_size": {"type": "number", "exclusiveMinimum": 0},
            "origin": {"type": "string", "enum": ["bottom_center", "bounds_center"], "default": "bounds_center"},
            "apply": {"type": "boolean", "default": True},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["name", "action"],
        destructive=True,
    ),
    _tool_def(
        "blinder_collision",
        "Create collision proxy meshes for one object. `kinds` chooses `hull` (convex hull per face island), "
        "`box` (axis-aligned bounds), `sphere` (center of that box, radius to the farthest vertex), "
        "`capsule` (longest box axis, or the bounding sphere when the cross-section circle is longer than the axis), and "
        "`coacd` (CoACD convex parts, capped by `max_hulls`). "
        "Each proxy copies the source world matrix, sets hide_render, and stores blinder_collision plus mass and inertia. "
        "`bind` parents those proxies to the visible object as one compound body that follows a parent or animated path. "
        "`release_frame` is the frame where a later rigid-body bake switches that body to simulated and keeps its velocity. "
        "glTF export adds KHR_implicit_shapes and KHR_physics_rigid_bodies. USD export adds collision, rigid-body, and mass schemas. "
        "CoACD needs the full agent build. OpenVDB preprocess is off, so the mesh must be a 2-manifold.",
        {
            "name": {"type": "string", "description": "Source mesh object."},
            "kinds": {
                "type": "array",
                "items": {"type": "string", "enum": ["hull", "box", "sphere", "capsule", "coacd"]},
                "default": ["hull", "box", "sphere", "capsule"],
            },
            "max_hulls": {"type": "integer", "minimum": 1, "default": 16, "description": "Maximum CoACD convex parts."},
            "threshold": {"type": "number", "exclusiveMinimum": 0, "maximum": 1, "default": 0.05},
            "seed": {"type": "integer", "minimum": 0, "default": 1},
            "bind": {"type": "boolean", "default": False, "description": "Parent the new proxies to the source as one compound body."},
            "release_frame": {"type": "integer", "description": "Frame where the bound body switches from animated to simulated."},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["name"],
        destructive=True,
    ),
    _tool_def(
        "blinder_remesh",
        "Replace one mesh with a QuadriFlow quad surface. `target_faces` is the requested quad count. "
        "`preserve_sharp` keeps sharp edges. `seed` changes the quad layout. "
        "`density` is an optional vertex group or POINT float attribute. "
        "1 keeps the default quad size, and 2 packs about twice as many quads per area there "
        "(edges near 1/sqrt(2) as long). Missing vertex-group weights are 1. "
        "Values outside 0.25 to 4 are clamped and reported. "
        "The mesh must be manifold with consistent normals. This build must be configured with WITH_QUADRIFLOW "
        "(the full agent preset). The lite preset returns the same missing-dependency error with or without density. "
        "The remesh replaces the mesh datablock, so UVs and shape keys on the old mesh are not kept. "
        "The density attribute is consumed and is not exported.",
        {
            "name": {"type": "string", "description": "Mesh object name."},
            "target_faces": {"type": "integer", "minimum": 1, "default": 400},
            "preserve_sharp": {"type": "boolean", "default": False},
            "seed": {"type": "integer", "minimum": 0, "default": 0},
            "density": {
                "type": "string",
                "description": (
                    "Vertex group or POINT float attribute of per-vertex density. "
                    "1 is the default quad size. 2 is about twice the face density "
                    "(edge length near 1/sqrt(2)). Missing group weights are 1. "
                    "Values outside 0.25 to 4 are clamped."
                ),
            },
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["name"],
        destructive=True,
    ),
    _tool_def(
        "blinder_cloth_drape",
        "Drop a cloth mesh onto a collider along world -Z and bake the motion. "
        "When `cloth` is omitted, a grid is built above the collider. "
        "Each frame becomes a shape key, keyed from frame 1 through `frames`. "
        "USD export with export_animation writes those weights as time samples. "
        "The mass-spring solver is not in this build; the drape is a ray drop.",
        {
            "collider": {"type": "string", "description": "Mesh the cloth lands on."},
            "cloth": {"type": "string", "description": "Optional cloth mesh. A grid is built when omitted."},
            "frames": {"type": "integer", "minimum": 2, "maximum": 32, "default": 6},
            "resolution": {"type": "integer", "minimum": 2, "maximum": 32, "default": 8},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["collider"],
        destructive=True,
    ),
    _tool_def(
        "blinder_rigidbody_bake",
        "Bake Bullet rigid-body motion to keyframes. Pass `name` for one active mesh, or `bodies` for several. "
        "`collider` or `colliders` are passive. When both are omitted, a floor is built. "
        "`frames` is the number of frames from `frame_start`, which defaults to the scene start. "
        "`shape` is BOX, SPHERE, CAPSULE, CONVEX_HULL, MESH, or COMPOUND. Active bodies cannot use MESH. "
        "The scene gravity is left unchanged. `releases` maps a body to the frame where it stops being kinematic. "
        "`overlap` is report, stop, or off. A multi-body convex hull uses a 0.002 m margin, and penetration within the smaller collision margin is contact, not an overlap. "
        "This build must be configured with WITH_BULLET. Rigid-body settings are removed after the bake "
        "so playback uses the keyframes. A failed, cancelled, or timed-out bake restores the previous keys and rigid-body settings. "
        "Stdio MCP reads a cancel notification between requests, so a cancel cannot arrive during a bake that is already running. "
        "A timeout can stop that bake.",
        {
            "name": {"type": "string", "description": "One mesh that falls. Omit this when `bodies` is set."},
            "bodies": {"type": "array", "items": {"type": "string"}, "minItems": 1, "description": "Active meshes simulated together."},
            "collider": {"type": "string", "description": "Optional passive mesh. A floor is built when omitted."},
            "colliders": {"type": "array", "items": {"type": "string"}, "description": "Passive meshes."},
            "frames": {"type": "integer", "minimum": 2, "maximum": 100000, "default": 16},
            "frame_start": {"type": "integer", "description": "First simulated frame. Defaults to the scene start."},
            "frame_end": {"type": "integer", "description": "Last simulated frame. Overrides `frames`."},
            "shape": {
                "type": "string",
                "enum": ["BOX", "SPHERE", "CAPSULE", "CONVEX_HULL", "MESH", "COMPOUND"],
                "default": "BOX",
            },
            "shapes": {"type": "object", "additionalProperties": {"type": "string"}, "description": "Per-mesh shape override."},
            "releases": {"type": "object", "additionalProperties": {"type": "integer"}, "description": "Body name to release frame."},
            "overlap": {"type": "string", "enum": ["report", "stop", "off"], "default": "report"},
            "keep_floor": {"type": "boolean", "default": True},
            "substeps_per_frame": {"type": "integer", "minimum": 1, "maximum": 1000},
            "solver_iterations": {"type": "integer", "minimum": 1, "maximum": 1000},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=[],
        destructive=True,
    ),
    _tool_def(
        "blinder_wrap_surface",
        "Shrinkwrap text or a decal mesh onto a curved target and apply the modifier. "
        "Set `text` to create a new mesh from the built-in font, or `source` to wrap an existing mesh. "
        "`method` is NEAREST_SURFACEPOINT (default), PROJECT (along Z), NEAREST_VERTEX, or TARGET_PROJECT. "
        "`offset` is the gap left above the surface.",
        {
            "target": {"type": "string", "description": "Curved mesh that receives the wrap."},
            "text": {"type": "string", "description": "Text to generate and wrap. Mutually exclusive with source."},
            "source": {"type": "string", "description": "Existing decal mesh to wrap. Mutually exclusive with text."},
            "name": {"type": "string", "description": "Name for a generated text mesh."},
            "method": {
                "type": "string",
                "enum": ["NEAREST_SURFACEPOINT", "PROJECT", "NEAREST_VERTEX", "TARGET_PROJECT"],
                "default": "NEAREST_SURFACEPOINT",
            },
            "offset": {"type": "number", "default": 0.0},
            "text_size": {"type": "number", "exclusiveMinimum": 0, "default": 0.35},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["target"],
        destructive=True,
    ),
    _tool_def(
        "blinder_sample_paint",
        "Sample a reference photo and set a Principled material's base color and flake paint. "
        "The body color is the median of the darker pixels. Brighter pixels become Coat Tint, "
        "and their share of the image sets Coat Weight and Metallic. "
        "Pass `target` to assign the material to a mesh.",
        {
            "filepath": {"type": "string", "description": "Reference photo. PNG is the tested format."},
            "material": {"type": "string", "description": "Material name. Defaults to the file stem."},
            "roughness": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.32},
            "target": {"type": "string", "description": "Optional mesh that receives the material."},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["filepath"],
        destructive=True,
    ),
    _tool_def(
        "blinder_fracture",
        "Split one mesh into separate Voronoi pieces, from 2 to 1000. "
        "On a closed mesh, seeds fall inside the solid and each piece is the Exact Boolean intersection "
        "with a convex Voronoi cell, so pieces stay closed and manifold with outward normals. "
        "On an open mesh, seeds fall on the surface, cuts stay open, and the result says the pieces are open. "
        "Pass `seeds` as local-space points to place cuts yourself. The same `seed` repeats generated seeds. "
        "Pieces keep the source materials, UVs, and parent, and the world position stays put. "
        "Cut faces use their own material slot: `cut_material` when given, otherwise the source material. "
        "A cell that comes apart into separate solids becomes one piece per solid. "
        "A cavity shell stays with the solid that contains it. "
        "The result reports pieces requested and made, whether they are closed, and volume against the source. "
        "The source object stays.",
        {
            "name": {"type": "string", "description": "Source mesh object."},
            "count": {"type": "integer", "minimum": 2, "maximum": 1000, "default": 6},
            "seed": {"type": "integer", "minimum": 0, "default": 0},
            "seeds": {
                "type": "array",
                "minItems": 2,
                "maxItems": 1000,
                "items": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                "description": "Optional seed points in the source object's local space.",
            },
            "cut_material": {"type": "string", "description": "Material for cut faces. Defaults to the source material."},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["name"],
        destructive=True,
    ),
    _tool_def(
        "blinder_groom",
        "Grow a poly-curve groom on one mesh and style it with the native hair geometry nodes. "
        "`count` strands, each with `points` control points, follow the sampled face normal for `length`. "
        "The same `seed` repeats the roots. Optional density, taper (`root_radius`, `tip_radius`, `taper`), "
        "`gravity` and `fall`, clump, frizz, curl, and `part` (plane or field) drive Generate, Shape, Clump, "
        "FrizzCurl, and Part. `deform_surface` adds Deform Curves on Surface. "
        "Optional `density_attribute`, `length_attribute`, and `direction_attribute` name surface point "
        "attributes sampled by Generate. Omit them to keep the scalar density, the scalar length, and the face normal. "
        "The curves object is parented to the mesh. Set Material assigns a Principled Hair material " 
        "on the generated strands, so they render with it. "
        "USD export writes it as BasisCurves.",
        {
            "name": {"type": "string", "description": "Surface mesh object."},
            "count": {"type": "integer", "minimum": 1, "maximum": 500000, "default": 24},
            "length": {"type": "number", "exclusiveMinimum": 0, "default": 0.08},
            "seed": {"type": "integer", "minimum": 0, "default": 0},
            "points": {"type": "integer", "minimum": 2, "maximum": 32, "default": 4},
            "groom_name": {"type": "string", "description": "Optional curves object name."},
            "density": {"type": "number", "minimum": 0, "default": 1},
            "density_attribute": {
                "type": "string",
                "description": (
                    "Point float attribute that scales how many strands land. "
                    "0 is none and 1 is the scalar density. Omit to use the scalar density everywhere."
                ),
            },
            "length_attribute": {
                "type": "string",
                "description": (
                    "Point float attribute that scales strand length in meters. "
                    "1 keeps the scalar length. Omit to use the scalar length everywhere."
                ),
            },
            "direction_attribute": {
                "type": "string",
                "description": (
                    "Point float3 tangent that replaces the face normal where the vector is non-zero. "
                    "Omit to grow along the face normal."
                ),
            },
            "root_radius": {"type": "number", "minimum": 0, "default": 0.002},
            "tip_radius": {"type": "number", "minimum": 0, "default": 0.0003},
            "taper": {"type": "number", "minimum": 0.05, "default": 1},
            "gravity": {
                "type": "array",
                "minItems": 3,
                "maxItems": 3,
                "items": {"type": "number"},
                "description": "Gravity direction. Length is ignored.",
            },
            "fall": {"type": "number", "minimum": 0, "default": 0, "description": "How far tips fall toward gravity."},
            "clump_strength": {"type": "number", "minimum": 0, "maximum": 1, "default": 0},
            "clump_count": {"type": "integer", "minimum": 1, "maximum": 100000, "default": 64},
            "frizz": {"type": "number", "minimum": 0, "default": 0},
            "curl": {"type": "number", "minimum": 0, "default": 0},
            "part": {
                "type": "object",
                "description": "Parting. mode plane uses point and normal. mode field uses id or attribute.",
                "properties": {
                    "mode": {"type": "string", "enum": ["plane", "field"]},
                    "point": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "normal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                    "id": {"type": "integer", "minimum": 0},
                    "attribute": {"type": "string"},
                    "push": {"type": "number", "minimum": 0},
                    "width": {"type": "number", "minimum": 0.001},
                },
            },
            "part_mode": {"type": "string", "enum": ["plane", "field"]},
            "part_point": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "part_normal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "part_id": {"type": "integer", "minimum": 0},
            "part_attribute": {"type": "string"},
            "part_push": {"type": "number", "minimum": 0},
            "part_width": {"type": "number", "minimum": 0.001},
            "deform_surface": {
                "type": "string",
                "description": "Mesh for Deform Curves on Surface. Omit to leave the deform node out.",
            },
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["name"],
        destructive=True,
    ),
    _tool_def(
        "blinder_groom_update",
        "Change styling on an existing groom. Updates the native hair node sockets and keeps "
        "`curve_id` and the surface UV attachment on the curves datablock. "
        "Unknown parameters are rejected the same way as blinder_groom.",
        {
            "name": {"type": "string", "description": "Existing groom curves object."},
            "count": {"type": "integer", "minimum": 1, "maximum": 500000},
            "length": {"type": "number", "exclusiveMinimum": 0},
            "seed": {"type": "integer", "minimum": 0},
            "points": {"type": "integer", "minimum": 2, "maximum": 32},
            "density": {"type": "number", "minimum": 0},
            "density_attribute": {
                "type": ["string", "null"],
                "description": "Point float density scale. Null clears it.",
            },
            "length_attribute": {
                "type": ["string", "null"],
                "description": "Point float length scale, in meters relative to the scalar length. Null clears it.",
            },
            "direction_attribute": {
                "type": ["string", "null"],
                "description": "Point float3 tangent that replaces the face normal. Null clears it.",
            },
            "root_radius": {"type": "number", "minimum": 0},
            "tip_radius": {"type": "number", "minimum": 0},
            "taper": {"type": "number", "minimum": 0.05},
            "gravity": {"type": "array", "minItems": 3, "maxItems": 3, "items": {"type": "number"}},
            "fall": {"type": "number", "minimum": 0},
            "clump_strength": {"type": "number", "minimum": 0, "maximum": 1},
            "clump_count": {"type": "integer", "minimum": 1, "maximum": 100000},
            "frizz": {"type": "number", "minimum": 0},
            "curl": {"type": "number", "minimum": 0},
            "part": {"type": "object"},
            "part_mode": {"type": "string", "enum": ["plane", "field"]},
            "part_point": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "part_normal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "part_id": {"type": "integer", "minimum": 0},
            "part_attribute": {"type": "string"},
            "part_push": {"type": "number", "minimum": 0},
            "part_width": {"type": "number", "minimum": 0.001},
            "deform_surface": {"type": ["string", "null"]},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["name"],
        destructive=True,
    ),
    _tool_def(
        "blinder_groom_guides",
        "Drive GeometryNodeInterpolateCurves on a surface groom from explicit guide curve objects. "
        "Guides stay curve objects in the scene; the groom node reads them through Object Info.",
        {
            "name": {"type": "string", "description": "Existing groom curves object."},
            "guides": {
                "description": "One curve object name, or a list of curve object names.",
                "anyOf": [
                    {"type": "string", "minLength": 1},
                    {
                        "type": "array",
                        "minItems": 1,
                        "items": {"type": "string", "minLength": 1},
                    },
                ],
            },
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["name", "guides"],
        destructive=True,
    ),
    _tool_def(
        "blinder_hair_cards",
        "Build hair cards for a groom and one strand-atlas PNG. Without a clump, one ribbon is built per curve. "
        "When the clump node wrote clump_id and clump strength is above zero, one card is built per clump, wide enough to cover it. "
        "The atlas is a grid of root-to-tip strand looks and each card samples one cell. "
        "lod_levels coarser meshes use fewer, wider cards and are parented to the base mesh. "
        "Cards copy the surface armature weights from surface_uv_coordinate. "
        "glTF exports these meshes and the atlas. It does not export the curves.",
        {
            "name": {"type": "string", "description": "Hair curves object from blinder_groom."},
            "width": {"type": "number", "exclusiveMinimum": 0, "default": 0.004},
            "atlas_path": {"type": "string", "description": "PNG path for the shared strand atlas."},
            "card_name": {"type": "string", "description": "Optional card mesh object name."},
            "lod_levels": {
                "type": "integer",
                "minimum": 0,
                "maximum": 4,
                "default": 2,
                "description": "Number of coarser card meshes. Each level has fewer, wider cards.",
            },
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["name", "atlas_path"],
        destructive=True,
    ),
    _tool_def(
        "blinder_fur_shells",
        "Bake a stack of concentric fur shell meshes offset along the surface normal. "
        "The shell PNG stores a fur mask in alpha. Shells copy the surface armature weights. "
        "Pass a groom or the surface mesh. This is the fallback when hair cards are not wanted.",
        {
            "name": {"type": "string", "description": "Groom curves object or the surface mesh."},
            "layers": {
                "type": "integer",
                "minimum": 2,
                "maximum": 8,
                "default": 3,
                "description": "Number of concentric shells.",
            },
            "thickness": {
                "type": "number",
                "exclusiveMinimum": 0,
                "default": 0.02,
                "description": "Distance from the surface to the outer shell.",
            },
            "atlas_path": {"type": "string", "description": "PNG path for the shell fur mask."},
            "shell_name": {"type": "string", "description": "Optional shell mesh object name."},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["name", "atlas_path"],
        destructive=True,
    ),
    _tool_def(
        "blinder_shape_key",
        "Create or update a mesh shape key. `add` creates Basis when the mesh has none, then the named key. "
        "`set` updates an existing key. `positions` replaces that key's vertex coordinates. `value` is the key weight. "
        "glTF export writes morph targets. USD export writes blend shapes.",
        {
            "name": {"type": "string", "description": "Mesh object name."},
            "action": {"type": "string", "enum": ["add", "set"]},
            "shape_key": {"type": "string", "description": "Shape key name."},
            "value": {"type": "number", "description": "Key weight. 0 is the basis and 1 is the full key."},
            "positions": {
                "type": "array",
                "items": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                "description": "One XYZ coordinate per mesh vertex.",
            },
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["name", "action", "shape_key"],
        destructive=True,
    ),
    _tool_def(
        "blinder_bake_geometry",
        "Bake mesh-derived curvature, thickness, and object-space position. "
        "`vertex_color` writes a color attribute per map. Position is stored as displayColor and set as the render color. "
        "glTF writes COLOR_0 when the material uses that attribute. USD writes displayColor. "
        "`image` rasterizes the same values through the active UV map into PNGs.",
        {
            "name": {"type": "string", "description": "Mesh object name."},
            "maps": {
                "type": "array",
                "items": {"type": "string", "enum": ["curvature", "thickness", "position"]},
                "default": ["curvature", "thickness", "position"],
            },
            "destination": {"type": "string", "enum": ["vertex_color", "image"], "default": "vertex_color"},
            "output_dir": {"type": "string", "description": "Required when destination is image."},
            "width": {"type": "integer", "minimum": 2, "maximum": 4096, "default": 64},
            "height": {"type": "integer", "minimum": 2, "maximum": 4096, "default": 64},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["name"],
        destructive=True,
    ),
    _tool_def(
        "blinder_process_texture",
        "Process a PNG with numpy. `action` is `height_to_normal` (OpenGL tangent-space, green is up), "
        "`levels` (remap in_min..in_max to out_min..out_max, then gamma), "
        "`orm` (pack occlusion, roughness, and metallic into R, G, and B; a missing map uses the matching constant), "
        "`seamless` (blend opposite edges so the image tiles), or `resize`.",
        {
            "filepath": {"type": "string", "description": "Source PNG. Omitted maps are constants when action is orm."},
            "output": {"type": "string", "description": "Destination .png path."},
            "action": {
                "type": "string",
                "enum": ["height_to_normal", "levels", "orm", "seamless", "resize"],
            },
            "strength": {"type": "number", "minimum": 0, "default": 2, "description": "Height-to-normal slope scale."},
            "in_min": {"type": "number", "minimum": 0, "maximum": 1, "default": 0},
            "in_max": {"type": "number", "minimum": 0, "maximum": 1, "default": 1},
            "out_min": {"type": "number", "minimum": 0, "maximum": 1, "default": 0},
            "out_max": {"type": "number", "minimum": 0, "maximum": 1, "default": 1},
            "gamma": {"type": "number", "exclusiveMinimum": 0, "default": 1},
            "occlusion": {"type": "string", "description": "Occlusion PNG for orm. Red channel of the output."},
            "roughness": {"type": "string", "description": "Roughness PNG for orm. Green channel of the output."},
            "metallic": {"type": "string", "description": "Metallic PNG for orm. Blue channel of the output."},
            "occlusion_value": {"type": "number", "minimum": 0, "maximum": 1, "default": 1},
            "roughness_value": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.5},
            "metallic_value": {"type": "number", "minimum": 0, "maximum": 1, "default": 0},
            "width": {"type": "integer", "minimum": 1, "maximum": 4096},
            "height": {"type": "integer", "minimum": 1, "maximum": 4096},
            "margin": {"type": "number", "exclusiveMinimum": 0, "maximum": 0.5, "default": 0.15, "description": "Seamless edge band as a fraction of the image."},
            "grayscale": {"type": "boolean", "default": False},
            "depth": {"type": "integer", "enum": [8, 16], "default": 8},
            "create_dirs": {"type": "boolean", "default": True},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["output", "action"],
        idempotent=True,
    ),
    _tool_def(
        "blinder_reference",
        "Register a PNG as the reference image for one object and named view. "
        "`blinder_render_view` with `compare_to` set to that object name compares the new render to this image "
        "and returns the silhouette intersection-over-union.",
        {
            "object": {"type": "string", "description": "Object name this reference belongs to."},
            "view": {
                "type": "string",
                "description": "Named view: front, right, back, left, top, bottom, iso, iso_back, iso_left, iso_front_left, iso_top.",
            },
            "filepath": {"type": "string", "description": "Existing PNG path."},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["object", "view", "filepath"],
        idempotent=True,
    ),
    _tool_def(
        "blinder_generate_report",
        "Write a single self-contained HTML5 visual QA and lookdev report for the current scene. "
        "Beauty (front, right, back, iso), optional diagnostics (clay, face_orientation, uv_checker, object_id with legend), "
        "an optional turntable strip, QA findings, spatial checks, and the extracted Scene IR are embedded as data-URI PNGs with no external assets. "
        "Untrusted object names are HTML-escaped.",
        {
            "output_html": {"type": "string", "description": "Destination .html path. Parent directories are created when create_dirs is true."},
            "title": {"type": "string", "description": "Report title. Defaults to the scene name."},
            "targets": {"type": "array", "items": {"type": "string"}, "description": "Optional mesh or object names. Defaults to the whole scene."},
            "qa_preset": {
                "type": "string",
                "enum": ["game_realtime", "web_gltf", "print_3d", "film_vfx", "raw_mesh"],
                "default": "game_realtime",
            },
            "ground_z": {"type": "number", "default": 0.0},
            "resolution": {
                "type": "array",
                "items": {"type": "integer", "minimum": 4, "maximum": 4096},
                "minItems": 2,
                "maxItems": 2,
                "default": [256, 256],
                "description": "Render width and height.",
            },
            "samples": {"type": "integer", "minimum": 1, "maximum": 4096, "default": 8},
            "include_turntable": {"type": "boolean", "default": True},
            "turntable_frames": {"type": "integer", "minimum": 1, "maximum": 1024, "default": 6},
            "include_diagnostics": {"type": "boolean", "default": True},
            "include_scene_ir": {"type": "boolean", "default": True},
            "lighting_preset": {
                "type": "string",
                "description": "Optional lighting preset for beauty and turntable renders (studio_three_point, softbox_product, outdoor_sun_sky, dramatic_rim, gallery_top, hdri_environment).",
            },
            "create_dirs": {"type": "boolean", "default": True},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["output_html"],
        idempotent=True,
    ),
    _tool_def(
        "blinder_run_python",
        "Execute Python in the Blinder worker. `blinder` is in scope: it is the data module (`blinder.data`, `blinder.ops`, `blinder.types`) and the agent API (`blinder.create_mesh`, `blinder.assign_material`). "
        "`bpy` does not exist; use `blinder`, not `bpy`. "
        "Convert `mathutils` (`Vector`, `Matrix`, `Euler`, `Quaternion`) and `numpy` scalars or arrays to plain Python `float`, `int`, or `list` before assigning `result`, so JSON serialization succeeds. "
        "Assign `result` to return a JSON-serializable value. stdout and stderr are captured. A raised exception returns its traceback and leaves the worker running. "
        "Hidden when the server is started with `--no-python` or `BLINDER_NO_PYTHON`.",
        {
            "code": {"type": "string", "description": "Python source to execute."},
            "timeout_s": {"type": "number", "minimum": 0},
        },
        required=["code"],
        destructive=True,
    ),
    _tool_def(
        "blinder_discover_tools",
        "Search every registered Blinder MCP tool by keyword, profile, or name prefix. "
        "Set include_schema to return each match's full inputSchema, including tools outside the active profile.",
        {
            "query": {
                "type": "string",
                "description": "Optional keywords. Every word must appear in the tool name or description.",
            },
            "profile": {
                "type": "string",
                "description": "Optional profile filter: full, core, cad, character, lookdev, game, video, or a comma-separated union.",
            },
            "prefix": {
                "type": "string",
                "description": "Optional tool-name prefix, for example blinder_solid_.",
            },
            "include_schema": {
                "type": "boolean",
                "default": False,
                "description": "When true, include the full inputSchema for each matched tool.",
            },
        },
        read_only=True,
        idempotent=True,
    ),
]

MCP_TOOLS.extend(
    _tool_def(
        name, operation.description,
        {**operation.properties, "timeout_s": {"type": "number", "minimum": 0}},
        required=list(operation.required), read_only=operation.read_only, idempotent=operation.read_only,
    )
    for name, operation in production.TOOLS.items()
)
_TOOL_INDEX = {t["name"]: t for t in MCP_TOOLS}
_TOOL_INDEX["blinder_submit_job"]["annotations"]["openWorldHint"] = True
_TOOL_INDEX["blinder_sweep"]["annotations"]["openWorldHint"] = True
_TOOL_INDEX["blinder_generate_image"]["annotations"]["openWorldHint"] = True

# Compact mode keeps execution of arbitrary Python a separate, explicitly
# advertised capability. The generic operation tool cannot invoke it.
_DISCOVER = _tool_def(
    "blinder_discover", "Find operations by keywords. Omit query for a name index. "
    "Pass an exact operation name as query to get its full input schema. "
    "Optional profile and prefix filters narrow the catalog; an active --profile "
    "already limits matches to that profile.",
    {
        "query": {"type": "string"},
        "profile": {
            "type": "string",
            "description": "Optional profile filter: full, core, cad, character, lookdev, game, video, or a comma-separated union.",
        },
        "prefix": {
            "type": "string",
            "description": "Optional tool-name prefix, for example blinder_solid_.",
        },
    },
    read_only=True,
    idempotent=True,
)
_INVOKE = _tool_def(
    "blinder_invoke", "Run a discovered operation with its named arguments. "
    "May change the scene, write files or run a configured provider.",
    {"operation": {"type": "string"}, "arguments": {"type": "object"}},
    required=["operation"], destructive=True,
)
_INVOKE["annotations"]["openWorldHint"] = True
_COMPACT_INSTRUCTIONS = (
    "Blinder is a headless 3D production engine. Discover operations by keyword, then ask blinder_discover "
    "for an exact name to see its input schema. Use blinder_invoke with operation and arguments. "
    "Compile a Scene IR recipe or import an asset, inspect and render, then plan and publish a delivery. "
    "Use blinder://scene/ir for the current recipe. No .blend files."
)

# Keep a short pointer in the default instructions so agents can find tools outside a profile.
SERVER_INSTRUCTIONS = (
    SERVER_INSTRUCTIONS
    + " Search the full catalog with `blinder_discover_tools` by keyword, profile, or prefix; "
    "pass `include_schema` to retrieve a matched tool's input schema. "
    "`--profile` limits `tools/list`; `tools/call` still accepts any registered tool unless `--strict-profile` is set."
)

MCP_RESOURCES: list[dict[str, Any]] = [
    {
        "uri": "blinder://info",
        "name": "Blinder Runtime & Capabilities",
        "description": "Live Blinder version, build options, render devices, memory usage, and worker limits.",
        "mimeType": "application/json",
    },
    {
        "uri": "blinder://scene/summary",
        "name": "Current Scene Summary",
        "description": "Live object list, counts, render engine, and frame info in the active scene.",
        "mimeType": "application/json",
    },
    {
        "uri": "blinder://scene/ir",
        "name": "Current Scene IR (.blinder.json)",
        "description": "Declarative, plain-text, git-diffable Scene IR snapshot of the active headless scene.",
        "mimeType": "application/json",
    },
    {
        "uri": "blinder://api/reference",
        "name": "Blinder Python API Reference",
        "description": "Live introspected signatures and docstrings for all public `blinder.*` functions.",
        "mimeType": "application/json",
    },
    {
        "uri": "blinder://export/profiles",
        "name": "Standardized Export Profiles & QA Presets",
        "description": "All export profiles (USD, MaterialX, glTF/Draco, engine targets) with live format availability and 5 QA presets.",
        "mimeType": "application/json",
    },
    {
        "uri": "blinder://materials/presets",
        "name": "Procedural PBR Material Presets",
        "description": "Curated procedural Cycles PBR material presets and customizable parameter defaults.",
        "mimeType": "application/json",
    },
    {
        "uri": "blinder://lighting/presets",
        "name": "Studio Lighting & Lookdev Presets",
        "description": "Curated headless lighting rigs (three-point, product softbox, Nishita sky, dramatic rim, gallery, HDRI) and default parameters.",
        "mimeType": "application/json",
    },
]

MCP_RESOURCE_TEMPLATES: list[dict[str, Any]] = [
    {
        "uriTemplate": "blinder://jobs/{id}",
        "name": "Provider Job Status",
        "description": "Live status for a provider job ID returned by blinder_submit_job.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "blinder://checkpoints/{name}",
        "name": "Named Scene Checkpoint",
        "description": "Undo-stack checkpoint metadata for a named checkpoint created by blinder_checkpoint_create.",
        "mimeType": "application/json",
    },
    {
        "uriTemplate": "blinder://objects/{name}",
        "name": "Scene Object Inspect",
        "description": "Live inspect payload for one named object in the active scene.",
        "mimeType": "application/json",
    },
]

MCP_PROMPTS: list[dict[str, Any]] = [
    {
        "name": "create_and_export_asset",
        "description": "Guided workflow for generating a clean 3D asset via Scene IR / procedural tools, verifying placement and visuals, QA-validating, and exporting to USD/glTF.",
        "arguments": [
            {"name": "asset_description", "description": "What 3D asset to build.", "required": True},
            {"name": "export_profile", "description": "Target export profile (default: gltf_glb).", "required": False},
            {"name": "output_path", "description": "Destination file path (default: asset.glb).", "required": False},
        ],
    },
    {
        "name": "inspect_and_fix_mesh",
        "description": "Guided workflow for diagnosing topology, normals, UVs, clipping/floating, and scale issues on a mesh and verifying fixes.",
        "arguments": [
            {"name": "object_name", "description": "Target mesh object name.", "required": True},
            {"name": "qa_preset", "description": "QA preset (default: game_realtime).", "required": False},
        ],
    },
    {
        "name": "import_review_and_reexport",
        "description": "Guided workflow for loading an existing Scene IR (`.blinder.json`) or 3D asset (`.usd`/`.usda`/`.glb`/`.gltf`), auditing geometry/spatial integrity/visuals, fixing defects, and re-exporting.",
        "arguments": [
            {"name": "input_path", "description": "Path to existing .blinder.json, .usd, .usda, .usdc, .usdz, .glb, or .gltf file.", "required": True},
            {"name": "output_path", "description": "Destination path for cleaned export (default: cleaned.glb).", "required": False},
            {"name": "export_profile", "description": "Target export profile (default: gltf_glb).", "required": False},
        ],
    },
    {
        "name": "cad_solid_assembly",
        "description": "Guided workflow for millimeter B-Rep CAD: sketches, features, booleans, mates, STEP I/O, tessellation, and assembly clearance.",
        "arguments": [
            {"name": "assembly_description", "description": "What CAD assembly or mechanical part to build.", "required": True},
            {"name": "step_path", "description": "Optional STEP file to import or export.", "required": False},
            {"name": "output_path", "description": "Destination mesh or STEP path (default: assembly.step).", "required": False},
        ],
    },
    {
        "name": "character_gnm_and_groom",
        "description": "Guided workflow for GNM Body v4 characters: head/body fit, autorig, groom, cards or fur shells, and lookdev renders.",
        "arguments": [
            {"name": "character_description", "description": "What character to build or revise.", "required": True},
            {"name": "reference_path", "description": "Optional reference image or mesh path.", "required": False},
            {"name": "output_path", "description": "Destination export path (default: character.glb).", "required": False},
        ],
    },
    {
        "name": "lookdev_video_and_aovs",
        "description": "Guided workflow for Cycles lookdev: lighting, color management, bloom, AOVs, turntables, FFmpeg edit, and audio mux.",
        "arguments": [
            {"name": "subject", "description": "Object or scene to lookdev.", "required": True},
            {"name": "output_dir", "description": "Directory for stills, AOVs, and movies (default: lookdev/).", "required": False},
            {"name": "audio_path", "description": "Optional audio file to mux onto the movie.", "required": False},
        ],
    },
    {
        "name": "concept_to_realitykit_usdz",
        "description": "Guided workflow from a concept image or brief to a RealityKit-checked USDZ package for Apple platforms.",
        "arguments": [
            {"name": "concept", "description": "Concept brief or image description.", "required": True},
            {"name": "concept_image", "description": "Optional concept image path for blinder_generate_image or reconstruction.", "required": False},
            {"name": "output_dir", "description": "Fresh delivery directory (default: realitykit/).", "required": False},
        ],
    },
]


def _json_text_block(payload: Any) -> dict[str, Any]:
    return {
        "type": "text",
        "text": json.dumps(to_jsonable(payload), indent=2, ensure_ascii=False),
    }


def _png_image_block(path: str, max_bytes: int) -> tuple[dict[str, Any] | None, str | None]:
    if not os.path.isfile(path):
        return None, f"Rendered image not found at {path!r}"
    size = os.path.getsize(path)
    if size <= 0:
        return None, f"Rendered image is empty: {path!r}"
    if size > max_bytes:
        return None, f"Rendered image ({size} bytes) exceeds max_inline_image_bytes ({max_bytes}); saved at {path!r}"
    with open(path, "rb") as fh:
        b64 = base64.b64encode(fh.read()).decode("ascii")
    return {"type": "image", "data": b64, "mimeType": "image/png"}, None


class BlinderMcpServer:
    """MCP 2025-03-26 JSON-RPC server backed by `BlinderWorker`."""

    def __init__(
        self,
        worker: BlinderWorker,
        *,
        work_dir: str | None = None,
        max_inline_image_bytes: int = DEFAULT_MAX_INLINE_IMAGE_BYTES,
        compact: bool = False,
        profile_names: tuple[str, ...] = ("full",),
        strict_profile: bool = False,
        compact_schemas: bool = False,
    ) -> None:
        self.worker = worker
        self.compact = compact
        self.profile_names = profile_names
        self.strict_profile = strict_profile
        self.compact_schemas = compact_schemas
        self.profile_tools = resolve_profile_tools(profile_names, _TOOL_INDEX)
        self.max_inline_image_bytes = max_inline_image_bytes
        self.initialized = False
        self.protocol_version = DEFAULT_MCP_VERSION
        self._render_counter = 0
        self._protocol_writer: TextIO | None = None
        self._cancelled_request_ids: OrderedDict[Any, None] = OrderedDict()
        self._active_request_id: Any = None
        self._active_request_cancelled = False
        self._active_progress_token: Any = None
        self._request_provider_jobs: list[str] = []
        self.worker.cancel_check = self.request_cancelled
        self.worker.note_provider_job = self._note_provider_job

        if work_dir:
            os.makedirs(work_dir, exist_ok=True)
            self.work_dir = os.path.abspath(work_dir)
            self._owns_work_dir = False
        else:
            self.work_dir = tempfile.mkdtemp(prefix="blinder_mcp_")
            self._owns_work_dir = True

    def close(self) -> None:
        if self._owns_work_dir and os.path.isdir(self.work_dir):
            shutil.rmtree(self.work_dir, ignore_errors=True)

    def bind_protocol_writer(self, writer: TextIO) -> None:
        self._protocol_writer = writer

    def emit_progress(
        self,
        progress_token: Any,
        progress: float,
        *,
        total: float | None = None,
        message: str | None = None,
    ) -> None:
        """Write a JSON-RPC notifications/progress frame to the MCP protocol stream."""
        writer = self._protocol_writer
        if writer is None or progress_token is None:
            return
        params: dict[str, Any] = {
            "progressToken": progress_token,
            "progress": progress,
        }
        if total is not None:
            params["total"] = total
        if message is not None:
            params["message"] = message
        frame = {
            "jsonrpc": "2.0",
            "method": "notifications/progress",
            "params": params,
        }
        writer.write(json.dumps(frame, separators=(",", ":"), ensure_ascii=False) + "\n")
        writer.flush()

    def _progress_token(self, params: dict[str, Any]) -> Any:
        meta = params.get("_meta")
        if isinstance(meta, dict) and "progressToken" in meta:
            return meta.get("progressToken")
        return None

    def _emit_job_progress(self, progress_token: Any, report: dict[str, Any]) -> None:
        fraction = report.get("fraction")
        if type(fraction) not in (int, float):
            fraction = 0.0 if report.get("state") in ("queued", "running") else 1.0
        message = report.get("stage") if isinstance(report.get("stage"), str) else report.get("state")
        self.emit_progress(
            progress_token,
            float(fraction),
            total=1,
            message=message if isinstance(message, str) else None,
        )

    def _forward_provider_progress(self, tool_name: str, args: dict[str, Any], result: Any) -> Any:
        """Emit the latest provider progress.json snapshot for this MCP call."""
        token = self._active_progress_token
        if token is None or not isinstance(result, dict):
            return result
        job_id = result.get("job_id") or args.get("job_id")
        if not isinstance(job_id, str) or not job_id:
            return result
        report = result
        if tool_name == "blinder_submit_job" and result.get("state") in (None, "queued", "running"):
            try:
                status = self.worker.providers.status(job_id)
            except Exception:
                status = result
            if isinstance(status, dict):
                report = status
        self._emit_job_progress(token, report)
        return result

    def _record_cancellation(self, params: dict[str, Any]) -> None:
        request_id = params.get("requestId")
        if isinstance(request_id, bool) or not isinstance(request_id, (str, int)):
            return
        if request_id in self._cancelled_request_ids:
            self._cancelled_request_ids.move_to_end(request_id)
        else:
            self._cancelled_request_ids[request_id] = None
            while len(self._cancelled_request_ids) > _MAX_CANCELLED_REQUEST_IDS:
                self._cancelled_request_ids.popitem(last=False)
        if self._active_request_id == request_id:
            self._active_request_cancelled = True
            self._cancel_request_provider_jobs()

    def _forget_cancellation(self, request_id: Any) -> None:
        if request_id is None:
            return
        self._cancelled_request_ids.pop(request_id, None)

    def _note_provider_job(self, job_id: Any) -> None:
        if isinstance(job_id, str) and job_id and job_id not in self._request_provider_jobs:
            self._request_provider_jobs.append(job_id)

    def _cancel_request_provider_jobs(self) -> None:
        jobs = list(self._request_provider_jobs)
        for job_id in jobs:
            try:
                self.worker.providers.cancel(job_id)
            except Exception:
                continue

    def request_cancelled(self, request_id: Any = None) -> bool:
        tracked = self._active_request_id if request_id is None else request_id
        if tracked is None:
            return self._active_request_cancelled
        return tracked in self._cancelled_request_ids or (
            tracked == self._active_request_id and self._active_request_cancelled
        )

    def _cancelled_tool_result(self, request_id: Any) -> dict[str, Any]:
        return {
            "content": [
                _json_text_block(
                    {
                        "error": f"Request {request_id!r} was cancelled",
                        "code": ERR_INVALID_REQUEST,
                        "cancelled": True,
                    }
                )
            ],
            "isError": True,
        }

    def _finalize_tool_result(self, response: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(response, dict) or response.get("isError"):
            return response
        if self.protocol_version < "2025-06-18":
            return response
        if "structuredContent" in response:
            structured = to_jsonable(response["structuredContent"])
            if not isinstance(structured, dict):
                structured = {"result": structured}
            response["structuredContent"] = structured
            return response
        payload: Any = {}
        for block in response.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "text" and isinstance(block.get("text"), str):
                try:
                    payload = json.loads(block["text"])
                except json.JSONDecodeError:
                    payload = {"text": block["text"]}
                break
        structured = to_jsonable(payload)
        if not isinstance(structured, dict):
            structured = {"result": structured}
        response["structuredContent"] = structured
        return response

    def _next_render_path(self, suffix: str) -> str:
        self._render_counter += 1
        return os.path.join(self.work_dir, f"render_{self._render_counter:04d}_{suffix}")

    def _handle_initialize(self, params: dict[str, Any]) -> dict[str, Any]:
        client_ver = params.get("protocolVersion")
        if isinstance(client_ver, str) and client_ver in SUPPORTED_MCP_VERSIONS:
            negotiated = client_ver
        else:
            negotiated = DEFAULT_MCP_VERSION
        self.protocol_version = negotiated
        self.initialized = True
        return {
            "protocolVersion": negotiated,
            "capabilities": {
                "tools": {"listChanged": False},
                "resources": {"subscribe": False, "listChanged": False, "templates": True},
                "prompts": {"listChanged": False},
            },
            "serverInfo": {
                "name": "blinder",
                "version": blinder.app.version_string,
            },
            "instructions": _COMPACT_INSTRUCTIONS if self.compact else SERVER_INSTRUCTIONS,
        }

    def _listed_tools(self) -> list[dict[str, Any]]:
        if self.compact:
            tools = [_DISCOVER, _INVOKE]
            if self.worker.config.python_enabled:
                tools.append(_TOOL_INDEX["blinder_run_python"])
        else:
            tools = list(MCP_TOOLS)
            if not self.worker.config.python_enabled:
                tools = [tool for tool in tools if tool["name"] != "blinder_run_python"]
            if self.profile_tools is not None:
                tools = [tool for tool in tools if tool["name"] in self.profile_tools]
        if self.compact_schemas:
            return [compact_tool(tool) for tool in tools]
        return tools

    def _profile_allows(self, tool_name: str) -> bool:
        if not self.strict_profile or self.profile_tools is None:
            return True
        if tool_name in ("blinder_discover", "blinder_invoke") and self.compact:
            return True
        return tool_name in self.profile_tools

    def _handle_tools_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"tools": self._listed_tools()}

    def _handle_resources_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"resources": MCP_RESOURCES}

    def _handle_resource_templates_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"resourceTemplates": MCP_RESOURCE_TEMPLATES}

    def _resource_template_payload(self, uri: str) -> Any | None:
        prefixes = (
            ("blinder://jobs/", "jobs"),
            ("blinder://checkpoints/", "checkpoints"),
            ("blinder://objects/", "objects"),
        )
        for prefix, kind in prefixes:
            if not uri.startswith(prefix):
                continue
            raw = uri[len(prefix) :]
            if not raw or "/" in raw:
                raise RpcError(ERR_INVALID_PARAMS, f"Invalid resource URI: {uri!r}")
            name = unquote(raw)
            if not name:
                raise RpcError(ERR_INVALID_PARAMS, f"Invalid resource URI: {uri!r}")
            if kind == "jobs":
                try:
                    return self.worker.providers.status(name)
                except (KeyError, ValueError) as exc:
                    raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
            if kind == "checkpoints":
                info = self.worker.dispatch("checkpoint.list", {})
                steps = info.get("steps") if isinstance(info, dict) else None
                if not isinstance(steps, list):
                    raise RpcError(ERR_INVALID_PARAMS, f"Unknown checkpoint: {name!r}")
                matched = [step for step in steps if isinstance(step, dict) and step.get("name") == name]
                if not matched:
                    raise RpcError(ERR_INVALID_PARAMS, f"Unknown checkpoint: {name!r}")
                return {
                    "name": name,
                    "active_index": info.get("active_index"),
                    "matches": matched,
                    "checkpoint": matched[-1],
                }
            return self.worker.dispatch("scene.inspect", {"name": name})
        return None

    def _handle_resources_read(self, params: dict[str, Any]) -> dict[str, Any]:
        uri = params.get("uri")
        if not isinstance(uri, str) or not uri:
            raise RpcError(ERR_INVALID_PARAMS, "'uri' must be a non-empty string")

        if uri == "blinder://info":
            payload = {
                "runtime": self.worker.dispatch("info", {}),
                "render_devices": self.worker.dispatch("render.probe", {"prefer_gpu": True, "apply": False}),
            }
        elif uri == "blinder://scene/summary":
            payload = self.worker.dispatch("scene.summary", {})
        elif uri == "blinder://scene/ir":
            payload = self.worker.dispatch("scene_ir.extract", {})
        elif uri == "blinder://api/reference":
            payload = self.worker.dispatch("introspect.api", {})
        elif uri == "blinder://export/profiles":
            payload = self.worker.dispatch("export.profiles", {})
        elif uri == "blinder://materials/presets":
            payload = self.worker.dispatch("nodes.presets", {})
        elif uri == "blinder://lighting/presets":
            payload = self.worker.dispatch("lighting.presets", {})
        else:
            payload = self._resource_template_payload(uri)
            if payload is None:
                raise RpcError(ERR_INVALID_PARAMS, f"Unknown resource URI: {uri!r}")

        return {
            "contents": [
                {
                    "uri": uri,
                    "mimeType": "application/json",
                    "text": json.dumps(to_jsonable(payload), indent=2, ensure_ascii=False),
                }
            ]
        }

    def _handle_prompts_list(self, _params: dict[str, Any]) -> dict[str, Any]:
        return {"prompts": MCP_PROMPTS}

    def _handle_prompts_get(self, params: dict[str, Any]) -> dict[str, Any]:
        name = params.get("name")
        if not isinstance(name, str) or not name:
            raise RpcError(ERR_INVALID_PARAMS, "'name' must be a non-empty prompt name")
        args = params.get("arguments") or {}
        if not isinstance(args, dict):
            raise RpcError(ERR_INVALID_PARAMS, "'arguments' must be an object")

        if name == "create_and_export_asset":
            desc = str(args.get("asset_description") or "a 3D asset")
            profile = str(args.get("export_profile") or "gltf_glb")
            out_path = str(args.get("output_path") or "asset.glb")
            text = (
                f"Create {desc} in Blinder and export it to `{out_path}` using profile `{profile}`.\n\n"
                "Recommended steps:\n"
                "1. Author the scene declaratively via `blinder_compile_scene` (`.blinder.json` Scene IR with primitives, materials, modifiers, and spatial constraints). Call `blinder_checkpoint_create` before a major edit.\n"
                "2. Build custom geometry with `blinder_build_geometry_nodes` and assign UVs through the Scene IR or geometry-node graph.\n"
                "3. Assign procedural PBR materials via `blinder_build_shader` (use presets like `brushed_metal`, `wood`, `ceramic`, `concrete`, `frosted_glass`, `fabric`, `matte_plastic`, `emissive_neon`, or a declarative graph). Bake them to portable image textures with `blinder_bake_material` before engine export.\n"
                "4. Position multi-part assemblies with `blinder_spatial_place` (`snap_to_ground`, `place_on_top`, `align`) and verify zero clipping/floating via `blinder_spatial_check`.\n"
                "5. Visually inspect via `blinder_render_multiview` (plus `mode: 'face_orientation'` or `'object_id'` if checking normals/parts).\n"
                "6. Persist the editable scene with `blinder_save_scene` (`.blinder.json`), validate via `blinder_qa_validate`, fix any defects, write a self-contained review with `blinder_generate_report`, and call `blinder_export_asset` with `qa_strict: true`."
            )
            return {
                "description": "Guided Blinder asset creation, spatial verification, and QA-gated export workflow.",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        if name == "inspect_and_fix_mesh":
            obj_name = str(args.get("object_name") or "")
            if not obj_name:
                raise RpcError(ERR_INVALID_PARAMS, "Prompt 'inspect_and_fix_mesh' requires 'object_name'")
            qa_preset = str(args.get("qa_preset") or "game_realtime")
            text = (
                f"Inspect mesh `{obj_name}` against QA preset `{qa_preset}` and fix any defects:\n"
                f"1. Run `blinder_inspect_mesh(name={obj_name!r})`, `blinder_spatial_check(targets=[{obj_name!r}])`, and `blinder_qa_validate(targets=[{obj_name!r}], preset={qa_preset!r})`.\n"
                f"2. Render `blinder_render_multiview(targets=[{obj_name!r}], mode='face_orientation')` and `mode='uv_checker'` to visually verify normals and UVs.\n"
                "3. Create a checkpoint with `blinder_checkpoint_create`.\n"
                "4. Fix each error via `blinder_compile_scene`, `blinder_patch_scene`, `blinder_build_shader`, `blinder_build_geometry_nodes`, or `blinder_spatial_place`.\n"
                "5. Re-run `blinder_qa_validate` and `blinder_render_multiview(mode='beauty')` to confirm the fix."
            )
            return {
                "description": "Guided mesh inspection, visual diagnostics, and remediation workflow.",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        if name == "import_review_and_reexport":
            in_path = str(args.get("input_path") or "")
            if not in_path:
                raise RpcError(ERR_INVALID_PARAMS, "Prompt 'import_review_and_reexport' requires 'input_path'")
            out_path = str(args.get("output_path") or "cleaned.glb")
            profile = str(args.get("export_profile") or "gltf_glb")
            lower_in = in_path.lower()
            load_step = (
                f"`blinder_load_scene(filepath={in_path!r})`"
                if lower_in.endswith(".blinder.json") or lower_in.endswith(".json")
                else f"`blinder_import_asset(filepath={in_path!r})`"
            )
            text = (
                f"Load `{in_path}`, audit it in Blinder, fix any geometry/spatial/material issues, and export to `{out_path}` ({profile}):\n"
                f"1. Load the asset using {load_step} and inspect via `blinder_inspect_scene` and `blinder_spatial_check`.\n"
                "2. Visually audit with `blinder_render_multiview` (`mode='beauty'` and `mode='face_orientation'`).\n"
                "3. Run `blinder_qa_validate` and create a checkpoint with `blinder_checkpoint_create` before applying fixes.\n"
                "4. Fix any inverted normals, unapplied transforms, floating/intersecting parts, or missing UVs/materials.\n"
                f"5. Optionally save the updated Scene IR with `blinder_save_scene`, then export cleanly with `blinder_export_asset(filepath={out_path!r}, profile={profile!r}, qa_strict=True)`."
            )
            return {
                "description": "Guided external asset or Scene IR load, audit, remediation, and re-export workflow.",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        if name == "cad_solid_assembly":
            desc = str(args.get("assembly_description") or "a CAD assembly")
            step_path = str(args.get("step_path") or "")
            out_path = str(args.get("output_path") or "assembly.step")
            import_step = (
                f"1. Import `{step_path}` with `blinder_solid_import_step` and inspect solids via `blinder_solid_inspect`.\n"
                if step_path
                else "1. Sketch profiles with `blinder_solid_sketch`, then create solids with `blinder_solid_create` or `blinder_solid_feature` (extrude, pocket, revolve, loft, sweep, shell).\n"
            )
            text = (
                f"Build {desc} as a millimeter B-Rep assembly in Blinder and deliver `{out_path}`.\n\n"
                "Recommended steps:\n"
                + import_step
                + "2. Add mechanical details with `blinder_solid_gear`, `blinder_solid_fastener`, and `blinder_solid_pattern`. Combine bodies with `blinder_solid_boolean` and finish edges with `blinder_solid_finish`.\n"
                "3. Place parts with `blinder_solid_mate` (coaxial, flush, pitch_tangent) and verify clearance with `blinder_assembly_check`.\n"
                "4. Tessellate stored solids with `blinder_solid_tessellate`, then inspect the mesh via `blinder_inspect_mesh` and `blinder_spatial_check`.\n"
                f"5. Export the B-Rep with `blinder_solid_export_step(filepath={out_path!r})` or tessellate and publish a mesh delivery after `blinder_qa_validate`."
            )
            return {
                "description": "Guided CAD solid modeling, mating, clearance, and STEP delivery workflow.",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        if name == "character_gnm_and_groom":
            desc = str(args.get("character_description") or "a character")
            reference = str(args.get("reference_path") or "")
            out_path = str(args.get("output_path") or "character.glb")
            ref_step = (
                f"1. Register `{reference}` with `blinder_reference` and fit the head via `blinder_gnm_fit` / `blinder_gnm_head`.\n"
                if reference
                else "1. Create the head with `blinder_gnm_head` and the body with `blinder_gnm_attach_body` (GNM Body v4, 88-bone rig).\n"
            )
            text = (
                f"Build {desc} in Blinder and export `{out_path}`.\n\n"
                "Recommended steps:\n"
                + ref_step
                + "2. Update identity or expression with `blinder_gnm_update`, retarget blendshapes with `blinder_gnm_retarget`, and bake speech with `blinder_gnm_lipsync` when needed.\n"
                "3. Project skin with `blinder_project_gnm_skin`, then autorig or refine with `blinder_autorig`, `blinder_rig`, and `blinder_skin_polish`.\n"
                "4. Groom hair or fur with `blinder_groom` / `blinder_groom_coat`, simulate guides with `blinder_groom_sim`, and convert to `blinder_groom_to_cards` or `blinder_groom_fur_shells` for realtime.\n"
                f"5. Light and render with `blinder_setup_lighting` and `blinder_render_multiview`, QA with `blinder_qa_validate`, then export `{out_path}`."
            )
            return {
                "description": "Guided GNM character, body, groom, and realtime conversion workflow.",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        if name == "lookdev_video_and_aovs":
            subject = str(args.get("subject") or "the hero asset")
            output_dir = str(args.get("output_dir") or "lookdev")
            audio_path = str(args.get("audio_path") or "")
            mux_step = (
                f"5. Mux `{audio_path}` onto the movie with `blinder_mux_audio`.\n"
                if audio_path
                else "5. Optionally mux a soundtrack with `blinder_mux_audio` after the picture edit.\n"
            )
            text = (
                f"Lookdev `{subject}` in Blinder and write stills, AOVs, and a movie under `{output_dir}`.\n\n"
                "Recommended steps:\n"
                "1. Light the subject with `blinder_setup_lighting` and assign lookdev materials via `blinder_build_shader`, `blinder_material_ball`, or a domain material tool.\n"
                "2. Render beauty and diagnostic views with `blinder_render_view` / `blinder_render_multiview`. Pass `color_management`, `bloom`, and `aovs` on beauty renders.\n"
                "3. Probe pixels with `blinder_probe_pixels` and compare plates with `blinder_compare_images`.\n"
                f"4. Write a camera move with `blinder_render_video` or `blinder_render_turntable`, then cut clips with native FFmpeg `blinder_edit_video` into `{output_dir}`.\n"
                + mux_step
            )
            return {
                "description": "Guided Cycles lookdev, AOV, video edit, and audio mux workflow.",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        if name == "concept_to_realitykit_usdz":
            concept = str(args.get("concept") or "a realtime asset")
            concept_image = str(args.get("concept_image") or "")
            output_dir = str(args.get("output_dir") or "realitykit")
            image_step = (
                f"1. Start from `{concept_image}`: call `blinder_generate_image` for variations if needed, reconstruct or import the mesh, and keep the concept as `blinder_reference`.\n"
                if concept_image
                else "1. Turn the brief into geometry with `blinder_compile_scene`, `blinder_generate_asset`, or a configured mesh provider. Use `blinder_generate_image` when a host image generator is configured.\n"
            )
            text = (
                f"Take {concept} to an Apple RealityKit USDZ delivery in `{output_dir}`.\n\n"
                "Recommended steps:\n"
                + image_step
                + "2. Retopo with `blinder_retopo` (Weft), unwrap with `blinder_uv_pipeline`, and bake PBR maps with `blinder_bake_pbr` or `blinder_material_pack`.\n"
                "3. Inspect with `blinder_inspect_mesh`, `blinder_qa_validate`, and `blinder_render_multiview`.\n"
                f"4. Plan and publish with `blinder_plan_delivery` / `blinder_publish_asset` using profile `realitykit` into `{output_dir}`, or package an existing stage with `blinder_package_usdz(profile='realitykit')`.\n"
                "5. Recheck the directory with `blinder_verify_delivery` and the same `realitykit` profile. Keep `manifest_sha256` separately from the package."
            )
            return {
                "description": "Guided concept-to-RealityKit USDZ delivery workflow.",
                "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
            }

        raise RpcError(ERR_INVALID_PARAMS, f"Unknown prompt: {name!r}")

    def _call_introspect_tool(self, args: dict[str, Any]) -> dict[str, Any]:
        kind = args.get("kind")
        if kind == "api":
            p: dict[str, Any] = {}
            if "module" in args:
                p["module"] = args["module"]
            if "search" in args:
                p["search"] = args["search"]
            return self.worker.dispatch("introspect.api", p)
        if kind == "operator":
            name = args.get("name")
            if not isinstance(name, str) or not name:
                raise RpcError(ERR_INVALID_PARAMS, "kind='operator' requires 'name' (e.g. 'mesh.bevel')")
            return self.worker.dispatch("introspect.operator", {"operator": name})
        if kind == "rna":
            name = args.get("name")
            if not isinstance(name, str) or not name:
                raise RpcError(ERR_INVALID_PARAMS, "kind='rna' requires 'name' (e.g. 'GeometryNodeMeshCube')")
            p = {"type_name": name}
            if "search" in args:
                p["search"] = args["search"]
            if "include_sockets" in args:
                p["include_sockets"] = args["include_sockets"]
            return self.worker.dispatch("introspect.rna", p)
        if kind == "nodes":
            p = {}
            for k in ("tree_type", "search", "limit"):
                if k in args:
                    p[k] = args[k]
            return self.worker.dispatch("introspect.nodes", p)
        if kind == "profiles":
            p = {}
            if "name" in args and args["name"] is not None:
                p["name"] = args["name"]
            return self.worker.dispatch("export.profiles", p)
        if kind == "scene_ir":
            return self.worker.dispatch("introspect.scene_ir", {})
        raise RpcError(ERR_INVALID_PARAMS, f"Unknown introspect kind: {kind!r}")

    def _discover_allowed_names(self, *, profile: str | None, prefix: str) -> list[str]:
        names = [name for name in _TOOL_INDEX if name != "blinder_run_python"]
        if self.profile_tools is not None:
            names = [name for name in names if name in self.profile_tools]
        if profile:
            selected = parse_profile_spec(profile)
            allowed = resolve_profile_tools(selected, _TOOL_INDEX)
            if allowed is not None:
                names = [name for name in names if name in allowed]
        if prefix:
            names = [name for name in names if name.startswith(prefix)]
        return names

    def _handle_compact_discover(self, args: dict[str, Any]) -> dict[str, Any]:
        extra = set(args) - {"query", "profile", "prefix"}
        if extra:
            raise RpcError(ERR_INVALID_PARAMS, "Expected a query string")
        query = args.get("query", "")
        profile = args.get("profile")
        prefix = args.get("prefix", "")
        if not isinstance(query, str):
            raise RpcError(ERR_INVALID_PARAMS, "Expected a query string")
        if profile is not None and not isinstance(profile, str):
            raise RpcError(ERR_INVALID_PARAMS, "'profile' must be a string")
        if not isinstance(prefix, str):
            raise RpcError(ERR_INVALID_PARAMS, "'prefix' must be a string")
        try:
            allowed_names = self._discover_allowed_names(profile=profile, prefix=prefix)
        except ProfileError as exc:
            raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
        allowed = set(allowed_names)
        ranked_names = rank_discover_names(allowed_names, _TOOL_INDEX, query)
        matches = [_TOOL_INDEX[name] for name in ranked_names]
        if query in _TOOL_INDEX and query != "blinder_run_python":
            outside_profile = self.profile_tools is not None and query not in self.profile_tools
            if query in allowed:
                payload: Any = _TOOL_INDEX[query]
            else:
                payload = {
                    "operations": [],
                    "query": query,
                    "filtered": True,
                    "profile": ",".join(self.profile_names),
                }
                if self.strict_profile and outside_profile:
                    payload["strict_profile"] = True
        elif query.strip():
            payload = {tool["name"]: tool["description"][:140] for tool in matches}
        else:
            payload = {"operations": [tool["name"] for tool in matches]}
        return {"content": [_json_text_block(payload)], "isError": False}

    def _schema_error_result(self, tool_name: str, message: str) -> dict[str, Any]:
        return {
            "content": [
                _json_text_block(
                    {
                        "error": message,
                        "code": ERR_INVALID_PARAMS,
                    }
                )
            ],
            "isError": True,
        }

    def _validate_tool_arguments(self, tool_name: str, args: dict[str, Any], schema: dict[str, Any]) -> dict[str, Any] | None:
        try:
            validate_instance(args, schema)
        except SceneIRSchemaError as exc:
            return self._schema_error_result(tool_name, f"Invalid arguments for {tool_name}: {exc}")
        return None

    def _maybe_cancelled_result(self) -> dict[str, Any] | None:
        if not self.request_cancelled():
            return None
        self._cancel_request_provider_jobs()
        return self._cancelled_tool_result(self._active_request_id)

    def _handle_tools_call(self, params: dict[str, Any]) -> dict[str, Any]:
        cancelled = self._maybe_cancelled_result()
        if cancelled is not None:
            return cancelled
        self._request_provider_jobs = []
        tool_name = params.get("name")
        if self.compact and tool_name in ("blinder_discover", "blinder_invoke"):
            args = params.get("arguments", {})
            if not isinstance(args, dict):
                raise RpcError(ERR_INVALID_PARAMS, "Expected an arguments object")
            if tool_name == "blinder_discover":
                schema_error = self._validate_tool_arguments("blinder_discover", args, _DISCOVER["inputSchema"])
                if schema_error is not None:
                    return schema_error
                return self._handle_compact_discover(args)
            schema_error = self._validate_tool_arguments("blinder_invoke", args, _INVOKE["inputSchema"])
            if schema_error is not None:
                return schema_error
            tool_name = args.get("operation")
            if tool_name == "blinder_run_python" or set(args) - {"operation", "arguments"}:
                raise RpcError(ERR_INVALID_PARAMS, "Expected a discovered operation and arguments")
            params = args
        if not isinstance(tool_name, str) or tool_name not in _TOOL_INDEX:
            raise RpcError(ERR_INVALID_PARAMS, f"Unknown tool: {tool_name!r}")
        if not self._profile_allows(tool_name):
            active = ",".join(self.profile_names)
            return {
                "content": [
                    _json_text_block(
                        {
                            "error": (
                                f"Tool {tool_name!r} is outside the active MCP profile ({active}). "
                                "Restart without --strict-profile, or call blinder_discover_tools."
                            ),
                            "code": ERR_INVALID_PARAMS,
                        }
                    )
                ],
                "isError": True,
            }
        if tool_name == "blinder_run_python" and not self.worker.config.python_enabled:
            return {
                "content": [
                    _json_text_block(
                        {
                            "error": "blinder_run_python is disabled",
                            "code": ERR_INVALID_PARAMS,
                        }
                    )
                ],
                "isError": True,
            }

        raw_args = params.get("arguments", {})
        if raw_args is None:
            raw_args = {}
        if not isinstance(raw_args, dict):
            raise RpcError(ERR_INVALID_PARAMS, "'arguments' must be a JSON object")

        schema_props = _TOOL_INDEX[tool_name]["inputSchema"]["properties"]
        unknown_args = set(raw_args.keys()) - set(schema_props.keys())
        if unknown_args:
            return {
                "content": [
                    _json_text_block(
                        {
                            "error": f"Unknown arguments for {tool_name}: {sorted(unknown_args)}",
                            "code": ERR_INVALID_PARAMS,
                        }
                    )
                ],
                "isError": True,
            }

        args = dict(raw_args)
        schema_error = self._validate_tool_arguments(tool_name, args, _TOOL_INDEX[tool_name]["inputSchema"])
        if schema_error is not None:
            return schema_error

        try:
            cancelled = self._maybe_cancelled_result()
            if cancelled is not None:
                return cancelled
            if tool_name == "blinder_discover_tools":
                query = args.get("query", "")
                profile = args.get("profile")
                prefix = args.get("prefix", "")
                include_schema = args.get("include_schema", False)
                if not isinstance(query, str):
                    raise RpcError(ERR_INVALID_PARAMS, "'query' must be a string")
                if profile is not None and not isinstance(profile, str):
                    raise RpcError(ERR_INVALID_PARAMS, "'profile' must be a string")
                if not isinstance(prefix, str):
                    raise RpcError(ERR_INVALID_PARAMS, "'prefix' must be a string")
                if not isinstance(include_schema, bool):
                    raise RpcError(ERR_INVALID_PARAMS, "'include_schema' must be a boolean")
                try:
                    result = discover_registered_tools(
                        _TOOL_INDEX,
                        query=query,
                        profile=profile,
                        prefix=prefix,
                        include_schema=include_schema,
                        python_enabled=self.worker.config.python_enabled,
                    )
                except ProfileError as exc:
                    raise RpcError(ERR_INVALID_PARAMS, str(exc)) from exc
                response = {"content": [_json_text_block(result)], "isError": False}
                if self.protocol_version >= "2025-06-18":
                    response["structuredContent"] = to_jsonable(result)
                return response

            if tool_name in production.TOOLS:
                result = self.worker.dispatch(production.TOOLS[tool_name].method, args)
                if tool_name in ("blinder_submit_job", "blinder_job_status"):
                    result = self._forward_provider_progress(tool_name, args, result)
                response = {"content": [_json_text_block(result)], "isError": False}
                if self.protocol_version >= "2025-06-18":
                    response["structuredContent"] = to_jsonable(result)
                return response

            if tool_name == "blinder_render_view":
                inline_image = args.pop("inline_image", True)
                if not isinstance(inline_image, bool):
                    raise RpcError(ERR_INVALID_PARAMS, "'inline_image' must be a boolean")
                if not args.get("filepath"):
                    raw_view = str(args.get("view", "iso"))
                    view_label = "".join(ch if (ch.isalnum() or ch in ("_", "-")) else "_" for ch in raw_view).strip("_") or "view"
                    args["filepath"] = self._next_render_path(f"{view_label}.png")
                args.setdefault("resolution", [512, 512])
                args.setdefault("samples", 16)
                result = self.worker.dispatch("render.view", args)
                content: list[dict[str, Any]] = []
                if inline_image:
                    view_info = result.get("view") if isinstance(result.get("view"), dict) else {}
                    img_path = view_info.get("filepath") or args["filepath"]
                    if isinstance(img_path, str) and not img_path.lower().endswith(".png"):
                        result["inline_image_warning"] = f"Inline preview is PNG only; saved at {img_path!r}"
                        img_block, warn = None, None
                    else:
                        img_block, warn = _png_image_block(img_path, self.max_inline_image_bytes)
                    if warn:
                        result["inline_image_warning"] = warn
                    content.append(_json_text_block(result))
                    if img_block is not None:
                        content.append(img_block)
                else:
                    content.append(_json_text_block(result))
                return {"content": content, "isError": False}

            if tool_name == "blinder_render_multiview":
                inline_image = args.pop("inline_image", True)
                if not isinstance(inline_image, bool):
                    raise RpcError(ERR_INVALID_PARAMS, "'inline_image' must be a boolean")
                if not args.get("output_dir"):
                    args["output_dir"] = self._next_render_path("multiview")
                args.setdefault("resolution", [384, 384])
                args.setdefault("samples", 16)
                args.setdefault("contact_sheet", True)
                result = self.worker.dispatch("render.multiview", args)
                content = []
                img_blocks: list[dict[str, Any]] = []
                if inline_image:
                    sheet_path = result.get("contact_sheet")
                    if isinstance(sheet_path, str) and sheet_path:
                        block, warn = _png_image_block(sheet_path, self.max_inline_image_bytes)
                        if warn:
                            result["inline_image_warning"] = warn
                        if block is not None:
                            img_blocks.append(block)
                    else:
                        warnings: list[str] = []
                        for view_entry in result.get("views", [])[:4]:
                            vpath = view_entry.get("filepath")
                            if isinstance(vpath, str):
                                block, warn = _png_image_block(vpath, self.max_inline_image_bytes)
                                if warn:
                                    warnings.append(warn)
                                if block is not None:
                                    img_blocks.append(block)
                        if warnings:
                            result["inline_image_warnings"] = warnings
                content.append(_json_text_block(result))
                content.extend(img_blocks)
                return {"content": content, "isError": False}

            if tool_name == "blinder_introspect":
                result = self._call_introspect_tool(args)
                return {"content": [_json_text_block(result)], "isError": False}

            if tool_name == "blinder_spatial_check":
                do_inter = args.get("check_intersections", True)
                do_ground = args.get("check_grounding", True)
                if not isinstance(do_inter, bool) or not isinstance(do_ground, bool):
                    raise RpcError(ERR_INVALID_PARAMS, "'check_intersections' and 'check_grounding' must be booleans")
                out: dict[str, Any] = {}
                if do_inter:
                    inter_p = {
                        k: args[k]
                        for k in (
                            "targets",
                            "evaluated",
                            "ignore_parent_child",
                            "touch_epsilon",
                            "include_touching",
                            "socket_pairs",
                            "respect_socket_metadata",
                            "include_socketed",
                            "include_contact_report",
                            "timeout_s",
                        )
                        if k in args
                    }
                    out["intersections"] = self.worker.dispatch("spatial.intersections", inter_p)
                if do_ground:
                    ground_p = {
                        k: args[k]
                        for k in ("targets", "ground_z", "tolerance", "evaluated", "timeout_s")
                        if k in args
                    }
                    out["grounding"] = self.worker.dispatch("spatial.grounding", ground_p)
                return {"content": [_json_text_block(out)], "isError": False}

            if tool_name == "blinder_spatial_raycast":
                result = self.worker.dispatch("spatial.raycast", args)
                return {"content": [_json_text_block(result)], "isError": False}

            if tool_name == "blinder_spatial_place":
                action = args.get("action")
                if action == "snap_to_ground":
                    p = {k: args[k] for k in ("targets", "ground_z", "evaluated") if k in args}
                    result = self.worker.dispatch("spatial.snap_to_ground", p)
                elif action == "place_on_top":
                    p = {k: args[k] for k in ("target", "support", "offset", "align_xy", "evaluated") if k in args}
                    result = self.worker.dispatch("spatial.place_on_top", p)
                elif action == "align":
                    p = {k: args[k] for k in ("targets", "axis", "mode", "reference", "evaluated") if k in args}
                    result = self.worker.dispatch("spatial.align", p)
                else:
                    raise RpcError(ERR_INVALID_PARAMS, f"Unknown spatial placement action: {action!r}")
                return {"content": [_json_text_block(result)], "isError": False}

            if tool_name == "blinder_build_shader":
                has_preset = "preset" in args and args["preset"] is not None
                has_spec = "spec" in args and args["spec"] is not None
                if has_preset == has_spec:
                    raise RpcError(ERR_INVALID_PARAMS, "Provide exactly one of 'preset' or 'spec'")
                if has_preset:
                    p = {k: args[k] for k in ("preset", "name", "params", "assign_to", "replace") if k in args}
                    result = self.worker.dispatch("nodes.create_material_preset", p)
                else:
                    if not args.get("name"):
                        raise RpcError(ERR_INVALID_PARAMS, "'name' is required when building from 'spec'")
                    p = {k: args[k] for k in ("name", "spec", "assign_to", "replace") if k in args}
                    result = self.worker.dispatch("nodes.build_shader", p)
                return {"content": [_json_text_block(result)], "isError": False}

            if tool_name == "blinder_usd_stage":
                action = args.get("action")
                if action == "inspect":
                    p = {k: args[k] for k in ("filepath", "max_prims") if k in args}
                    result = self.worker.dispatch("usd.inspect", p)
                elif action == "compose":
                    p = {
                        k: args[k]
                        for k in (
                            "output_usda",
                            "filepath",
                            "sublayers",
                            "up_axis",
                            "meters_per_unit",
                            "default_prim",
                            "relative_paths",
                            "create_dirs",
                        )
                        if k in args
                    }
                    result = self.worker.dispatch("usd.compose", p)
                elif action == "variant_set":
                    p = {
                        k: args[k]
                        for k in (
                            "output_usda",
                            "filepath",
                            "prim_path",
                            "variant_set_name",
                            "variants",
                            "default_variant",
                            "base_layer",
                            "up_axis",
                            "meters_per_unit",
                            "relative_paths",
                            "create_dirs",
                        )
                        if k in args
                    }
                    result = self.worker.dispatch("usd.variant_set", p)
                elif action == "material_override":
                    p = {
                        k: args[k]
                        for k in (
                            "output_usda",
                            "filepath",
                            "target_layer",
                            "bindings",
                            "up_axis",
                            "meters_per_unit",
                            "relative_paths",
                            "create_dirs",
                        )
                        if k in args
                    }
                    result = self.worker.dispatch("usd.material_override", p)
                else:
                    raise RpcError(ERR_INVALID_PARAMS, f"Unknown USD stage action: {action!r}")
                return {"content": [_json_text_block(result)], "isError": False}

            if tool_name == "blinder_animate":
                action = args.get("action")
                if action == "set_keyframes":
                    p = {
                        k: args[k]
                        for k in ("target", "keyframes", "interpolation", "frame_start", "frame_end", "timeout_s")
                        if k in args
                    }
                    result = self.worker.dispatch("anim.set_keyframes", p)
                elif action == "set_frame":
                    p = {k: args[k] for k in ("frame", "targets", "timeout_s") if k in args}
                    result = self.worker.dispatch("anim.set_frame", p)
                elif action == "turntable":
                    p = {
                        k: args[k]
                        for k in (
                            "targets",
                            "frames",
                            "start_frame",
                            "axis",
                            "revolutions",
                            "mode",
                            "rig_name",
                            "timeout_s",
                        )
                        if k in args
                    }
                    result = self.worker.dispatch("anim.turntable", p)
                elif action == "clear":
                    p = {k: args[k] for k in ("targets", "timeout_s") if k in args}
                    result = self.worker.dispatch("anim.clear", p)
                else:
                    raise RpcError(ERR_INVALID_PARAMS, f"Unknown animation action: {action!r}")
                return {"content": [_json_text_block(result)], "isError": False}

            if tool_name == "blinder_setup_lighting":
                action = args.get("action")
                if action == "presets":
                    result = self.worker.dispatch("lighting.presets", {})
                elif action == "setup":
                    p = {
                        k: args[k]
                        for k in (
                            "preset",
                            "targets",
                            "intensity",
                            "rotation_deg",
                            "color_temp_shift",
                            "background_color",
                            "backdrop",
                            "backdrop_color",
                            "backdrop_roughness",
                            "hdri_path",
                            "sun_elevation_deg",
                            "sun_rotation_deg",
                            "air_density",
                            "dust_density",
                            "strength",
                            "collection_name",
                            "replace",
                            "timeout_s",
                        )
                        if k in args
                    }
                    result = self.worker.dispatch("lighting.setup", p)
                elif action == "clear":
                    p = {k: args[k] for k in ("collection_name", "reset_world", "timeout_s") if k in args}
                    result = self.worker.dispatch("lighting.clear", p)
                else:
                    raise RpcError(ERR_INVALID_PARAMS, f"Unknown lighting action: {action!r}")
                return {"content": [_json_text_block(result)], "isError": False}

            if tool_name == "blinder_generate_asset":
                action = args.get("action", "generate")
                if action == "catalog" or not args.get("kind"):
                    result = self.worker.dispatch("generators.catalog", {})
                elif action == "generate":
                    p = {k: args[k] for k in ("kind", "name", "params", "location", "materials", "collection", "timeout_s") if k in args}
                    result = self.worker.dispatch("generators.generate", p)
                else:
                    raise RpcError(ERR_INVALID_PARAMS, f"Unknown generate action: {action!r}")
                return {"content": [_json_text_block(result)], "isError": False}

            if tool_name == "blinder_optimize_mesh":
                action = args.get("action")
                target = args.get("target")
                if not isinstance(target, str) or not target.strip():
                    raise RpcError(ERR_INVALID_PARAMS, "'target' must be an object name")
                if action == "cleanup":
                    keys = (
                        "target",
                        "merge_distance",
                        "remove_loose",
                        "dissolve_degenerate",
                        "recalc_normals",
                        "triangulate",
                        "guard_topology",
                        "timeout_s",
                    )
                    result = self.worker.dispatch("optimize.cleanup", {k: args[k] for k in keys if k in args})
                elif action == "decimate":
                    keys = (
                        "target",
                        "target_triangles",
                        "ratio",
                        "mode",
                        "preserve_uvs",
                        "triangulate",
                        "copy_name",
                        "timeout_s",
                    )
                    result = self.worker.dispatch("optimize.decimate", {k: args[k] for k in keys if k in args})
                elif action == "remesh":
                    keys = (
                        "target",
                        "voxel_size",
                        "adaptivity",
                        "smooth_normals",
                        "project_uvs",
                        "copy_name",
                        "timeout_s",
                    )
                    result = self.worker.dispatch("optimize.remesh", {k: args[k] for k in keys if k in args})
                elif action == "lod_chain":
                    keys = (
                        "target",
                        "ratios",
                        "target_triangles",
                        "prefix",
                        "collection",
                        "keep_source",
                        "bake_normals",
                        "bake_output_dir",
                        "bake_resolution",
                        "timeout_s",
                    )
                    result = self.worker.dispatch("optimize.lod_chain", {k: args[k] for k in keys if k in args})
                elif action == "usd_lod":
                    if not isinstance(args.get("output_dir"), str) or not args["output_dir"].strip():
                        raise RpcError(ERR_INVALID_PARAMS, "action='usd_lod' requires 'output_dir'")
                    keys = (
                        "target",
                        "output_dir",
                        "name",
                        "ratios",
                        "profile",
                        "prim_path",
                        "default_variant",
                        "clean_temp_lods",
                        "timeout_s",
                    )
                    result = self.worker.dispatch("optimize.usd_lod", {k: args[k] for k in keys if k in args})
                elif action == "gltf_lod":
                    if not isinstance(args.get("filepath"), str) or not args["filepath"].strip():
                        raise RpcError(ERR_INVALID_PARAMS, "action='gltf_lod' requires 'filepath'")
                    keys = (
                        "target",
                        "filepath",
                        "ratios",
                        "profile",
                        "prefix",
                        "bake_normals",
                        "bake_output_dir",
                        "bake_resolution",
                        "timeout_s",
                    )
                    result = self.worker.dispatch("optimize.gltf_lod", {k: args[k] for k in keys if k in args})
                elif action == "repair":
                    keys = (
                        "target",
                        "fill_holes",
                        "hole_sides",
                        "min_island_area",
                        "min_island_faces",
                        "fix_flipped",
                        "dissolve_degenerate",
                        "degenerate_distance",
                        "timeout_s",
                    )
                    result = self.worker.dispatch("optimize.repair", {k: args[k] for k in keys if k in args})
                else:
                    raise RpcError(ERR_INVALID_PARAMS, f"Unknown optimize action: {action!r}")
                return {"content": [_json_text_block(result)], "isError": False}

            if tool_name == "blinder_uv":
                action = args.get("action")
                target = args.get("target")
                if not isinstance(target, str) or not target.strip():
                    raise RpcError(ERR_INVALID_PARAMS, "'target' must be an object name")
                keys = (
                    "target",
                    "uv_layer",
                    "angle_limit_deg",
                    "island_margin",
                    "margin",
                    "adaptive_margin",
                    "margin_budget",
                    "max_unwrap_faces",
                    "method",
                    "cube_size",
                    "iterations",
                    "blend",
                    "mark_seams",
                    "mark_sharp",
                    "rotate",
                    "scale",
                    "density",
                    "texture_size",
                    "material_slots",
                    "face_indices",
                    "island_ids",
                    "keep_stacks",
                    "allow_exact_uv_stacks",
                    "cross_material",
                    "stacked_materials",
                    "stack_tolerance",
                    "split_seams",
                    "unwrap",
                    "material_densities",
                    "relative",
                    "base_density",
                    "repack",
                    "filepath",
                    "mode",
                    "size",
                    "opacity",
                    "timeout_s",
                )
                payload = {k: args[k] for k in keys if k in args}
                payload["action"] = action
                result = self.worker.dispatch("uv.apply", payload)
                return {"content": [_json_text_block(result)], "isError": False}

            if tool_name == "blinder_rig":
                action = args.get("action")
                if action == "create":
                    p = {k: args[k] for k in ("name", "bones", "location", "rotation", "collection", "replace", "timeout_s") if k in args}
                    result = self.worker.dispatch("rig.create", p)
                elif action == "bind_rigid":
                    p = {k: args[k] for k in ("mesh", "armature", "bone", "method", "keep_transform", "timeout_s") if k in args}
                    result = self.worker.dispatch("rig.bind_rigid", p)
                elif action == "bind_skinned":
                    p = {k: args[k] for k in ("mesh", "armature", "method", "falloff", "max_influences",
                                               "weight_locks", "timeout_s") if k in args}
                    result = self.worker.dispatch("rig.bind_skinned", p)
                elif action == "set_pose":
                    p = {k: args[k] for k in ("armature", "poses", "frame", "interpolation", "timeout_s") if k in args}
                    result = self.worker.dispatch("rig.set_pose", p)
                elif action == "reset_pose":
                    p = {k: args[k] for k in ("armature", "timeout_s") if k in args}
                    result = self.worker.dispatch("rig.reset_pose", p)
                elif action == "inspect":
                    p = {k: args[k] for k in ("armature", "timeout_s") if k in args}
                    result = self.worker.dispatch("rig.inspect", p)
                else:
                    raise RpcError(ERR_INVALID_PARAMS, f"Unknown rig action: {action!r}")
                return {"content": [_json_text_block(result)], "isError": False}

            if tool_name == "blinder_scatter":
                p = {
                    k: args[k]
                    for k in (
                        "surface",
                        "prototypes",
                        "count",
                        "seed",
                        "min_spacing",
                        "margin",
                        "align_to_normal",
                        "random_yaw",
                        "scale_range",
                        "max_attempts",
                        "collection",
                        "prefix",
                        "timeout_s",
                    )
                    if k in args
                }
                result = self.worker.dispatch("generators.scatter", p)
                return {"content": [_json_text_block(result)], "isError": False}

            if tool_name == "blinder_render_turntable":
                inline_image = args.pop("inline_image", True)
                if not isinstance(inline_image, bool):
                    raise RpcError(ERR_INVALID_PARAMS, "'inline_image' must be a boolean")
                if not args.get("output_dir"):
                    args["output_dir"] = self._next_render_path("turntable")
                args.setdefault("resolution", [256, 256])
                args.setdefault("samples", 8)
                args.setdefault("frames", 8)
                args.setdefault("contact_sheet", True)
                result = self.worker.dispatch("anim.render_turntable", args)
                content = []
                img_blocks: list[dict[str, Any]] = []
                if inline_image:
                    sheet_path = result.get("contact_sheet")
                    if isinstance(sheet_path, str) and sheet_path:
                        block, warn = _png_image_block(sheet_path, self.max_inline_image_bytes)
                        if warn:
                            result["inline_image_warning"] = warn
                        if block is not None:
                            img_blocks.append(block)
                    else:
                        warnings: list[str] = []
                        for frame_entry in result.get("frames", [])[:4]:
                            fpath = frame_entry.get("filepath")
                            if isinstance(fpath, str):
                                block, warn = _png_image_block(fpath, self.max_inline_image_bytes)
                                if warn:
                                    warnings.append(warn)
                                if block is not None:
                                    img_blocks.append(block)
                        if warnings:
                            result["inline_image_warnings"] = warnings
                content.append(_json_text_block(result))
                content.extend(img_blocks)
                return {"content": content, "isError": False}

            if tool_name == "blinder_bake_material":
                action = args.get("action")
                if action == "bake_material":
                    forwarded = {
                        key: args[key]
                        for key in (
                            "target",
                            "output_dir",
                            "resolution",
                            "samples",
                            "maps",
                            "pack_orm",
                            "material_name",
                            "assign",
                            "auto_uv",
                            "pack_into_blend",
                            "margin",
                            "per_material",
                            "timeout_s",
                        )
                        if key in args
                    }
                    result = self.worker.dispatch("textures.bake_material", forwarded)
                elif action == "bake_scene":
                    forwarded = {
                        key: args[key]
                        for key in (
                            "output_dir",
                            "targets",
                            "resolution",
                            "samples",
                            "maps",
                            "pack_orm",
                            "assign",
                            "auto_uv",
                            "per_material",
                            "timeout_s",
                        )
                        if key in args
                    }
                    result = self.worker.dispatch("textures.bake_scene", forwarded)
                elif action == "inspect":
                    forwarded = {key: args[key] for key in ("target", "timeout_s") if key in args}
                    result = self.worker.dispatch("textures.inspect", forwarded)
                else:
                    raise RpcError(ERR_INVALID_PARAMS, f"Unknown bake material action: {action!r}")
                return {"content": [_json_text_block(result)], "isError": False}

            direct_map = {
                "blinder_info": "info",
                "blinder_scene_summary": "scene.summary",
                "blinder_scene_inspect": "scene.inspect",
                "blinder_inspect_mesh": "inspect.mesh",
                "blinder_inspect_scene": "inspect.scene",
                "blinder_scene_reset": "scene.reset",
                "blinder_import_asset": "scene.import_asset",
                "blinder_compile_scene": "scene_ir.compile",
                "blinder_save_scene": "scene_ir.save",
                "blinder_load_scene": "scene_ir.load",
                "blinder_patch_scene": "scene_ir.patch",
                "blinder_checkpoint_create": "checkpoint.create",
                "blinder_checkpoint_list": "checkpoint.list",
                "blinder_checkpoint_restore": "checkpoint.restore",
                "blinder_render_probe": "render.probe",
                "blinder_bake_pbr": "bake.pbr",
                "blinder_qa_validate": "qa.validate",
                "blinder_boolean": "boolean.apply",
                "blinder_set_normals": "mesh.set_normals",
                "blinder_make_texture": "texture.make",
                "blinder_edit_mesh": "mesh.edit",
                "blinder_collision": "collision.proxy",
                "blinder_shape_key": "shape.key",
                "blinder_bake_geometry": "bake.geometry",
                "blinder_process_texture": "texture.process",
                "blinder_reference": "reference.register",
                "blinder_remesh": "mesh.remesh",
                "blinder_cloth_drape": "cloth.drape",
                "blinder_rigidbody_bake": "rigidbody.bake",
                "blinder_wrap_surface": "surface.wrap",
                "blinder_sample_paint": "paint.sample",
                "blinder_fracture": "mesh.fracture",
                "blinder_render_video": "render.video",
                "blinder_groom": "groom.create",
                "blinder_groom_update": "groom.update",
                "blinder_groom_guides": "groom.guides",
                "blinder_hair_cards": "groom.cards",
                "blinder_fur_shells": "groom.shells",
                "blinder_generate_report": "report.generate",
                "blinder_export_asset": "export.asset",
                "blinder_build_geometry_nodes": "nodes.build_geometry",
                "blinder_inspect_nodes": "nodes.inspect",
                "blinder_patch_nodes": "nodes.patch",
                "blinder_run_python": "python.exec",
            }
            rpc_method = direct_map[tool_name]
            result = self.worker.dispatch(rpc_method, args)
            cancelled = self._maybe_cancelled_result()
            if cancelled is not None:
                return cancelled
            return {"content": [_json_text_block(result)], "isError": False}

        except RpcError as exc:
            err_payload: dict[str, Any] = {
                "error": exc.message,
                "code": exc.code,
            }
            if exc.data:
                err_payload["data"] = exc.data
            return {
                "content": [_json_text_block(err_payload)],
                "isError": True,
            }
        except Exception as exc:
            return {
                "content": [
                    _json_text_block(
                        {
                            "error": f"{type(exc).__name__}: {exc}",
                            "code": ERR_INTERNAL,
                            "traceback": traceback.format_exc(),
                        }
                    )
                ],
                "isError": True,
            }

    def dispatch(
        self,
        method: str,
        params: dict[str, Any],
        *,
        is_notification: bool = False,
        request_id: Any = None,
    ) -> Any:
        if is_notification or method.startswith("notifications/"):
            if method == "notifications/cancelled":
                self._record_cancellation(params if isinstance(params, dict) else {})
            return None

        handlers = {
            "initialize": self._handle_initialize,
            "ping": lambda _p: {},
            "tools/list": self._handle_tools_list,
            "tools/call": self._handle_tools_call,
            "resources/list": self._handle_resources_list,
            "resources/templates/list": self._handle_resource_templates_list,
            "resources/read": self._handle_resources_read,
            "prompts/list": self._handle_prompts_list,
            "prompts/get": self._handle_prompts_get,
        }
        handler = handlers.get(method)
        if handler is None:
            raise RpcError(ERR_METHOD_NOT_FOUND, f"Unknown MCP method: {method!r}")
        if not self.initialized and method not in _PRE_INIT_METHODS:
            raise RpcError(
                ERR_INVALID_REQUEST,
                "MCP session is not initialized; send initialize before other requests",
            )

        previous_id = self._active_request_id
        previous_cancelled = self._active_request_cancelled
        previous_jobs = list(self._request_provider_jobs)
        self._active_request_id = request_id
        self._active_request_cancelled = self.request_cancelled(request_id)
        self._request_provider_jobs = []
        progress_token = self._progress_token(params) if method == "tools/call" else None
        previous_token = self._active_progress_token
        self._active_progress_token = progress_token
        try:
            if method == "tools/call" and self.request_cancelled(request_id):
                self._cancel_request_provider_jobs()
                return self._cancelled_tool_result(request_id)
            if progress_token is not None:
                self.emit_progress(progress_token, 0, total=1, message="started")
            try:
                result = handler(params)
            except RpcError:
                if method == "tools/call" and self.request_cancelled(request_id):
                    # Cycles and other native kernels have no cancel hook; cooperative
                    # cancellation stops at worker dispatch boundaries and provider jobs.
                    self._cancel_request_provider_jobs()
                    result = self._cancelled_tool_result(request_id)
                else:
                    raise
            if method == "tools/call":
                if self.request_cancelled(request_id):
                    # Cycles and other native kernels have no cancel hook; cooperative
                    # cancellation stops at worker dispatch boundaries and provider jobs.
                    self._cancel_request_provider_jobs()
                    result = self._cancelled_tool_result(request_id)
                result = self._finalize_tool_result(result)
            if progress_token is not None:
                self.emit_progress(progress_token, 1, total=1, message="completed")
            return result
        finally:
            self._forget_cancellation(request_id)
            self._active_request_id = previous_id
            self._active_request_cancelled = previous_cancelled
            self._active_progress_token = previous_token
            self._request_provider_jobs = previous_jobs


def _process_mcp_line(server: BlinderMcpServer, raw_line: str) -> str | None:
    req_id = None
    is_notification = False
    try:
        req_id, method, params, is_notification = parse_request_line(raw_line)
        result = server.dispatch(
            method, params, is_notification=is_notification, request_id=req_id
        )
        if is_notification:
            return None
        return format_result(req_id, result)
    except RpcError as exc:
        if is_notification:
            return None
        err_id, data = rpc_error_id_and_data(exc, req_id)
        return format_error(err_id, exc.code, exc.message, data)
    except Exception as exc:
        if is_notification:
            return None
        return format_error(
            req_id,
            ERR_INTERNAL,
            f"Internal MCP server error: {exc}",
            {"exception_type": type(exc).__name__, "traceback": traceback.format_exc()},
        )


def _serve_mcp_stream(
    server: BlinderMcpServer,
    reader: TextIO,
    writer: TextIO,
    max_line_bytes: int,
) -> None:
    server.bind_protocol_writer(writer)
    while not server.worker.shutdown_requested:
        line = reader.readline(max_line_bytes + 1)
        if not line:
            break
        if len(line) > max_line_bytes and not line.endswith("\n"):
            while True:
                chunk = reader.readline(65536)
                if not chunk or chunk.endswith("\n"):
                    break
            writer.write(
                format_error(
                    None,
                    ERR_INVALID_REQUEST,
                    f"MCP request frame exceeds max_line_bytes ({max_line_bytes})",
                )
                + "\n"
            )
            writer.flush()
            continue

        stripped = line.strip()
        if not stripped:
            continue

        response = _process_mcp_line(server, stripped)
        if response is not None:
            writer.write(response + "\n")
            writer.flush()


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="blinder -c mcp",
        description="Run Blinder as a native Model Context Protocol (MCP) server over stdio or Streamable HTTP.",
    )
    parser.add_argument(
        "--default-timeout",
        type=float,
        default=0.0,
        help="Default per-request wall-clock timeout in seconds (0 disables).",
    )
    parser.add_argument(
        "--max-rss-mb",
        type=float,
        default=0.0,
        help="Soft resident memory budget in MiB checked before/after exec (0 disables).",
    )
    parser.add_argument(
        "--max-objects",
        type=int,
        default=0,
        help="Soft maximum blinder.data.objects budget (0 disables).",
    )
    parser.add_argument(
        "--undo-steps",
        type=int,
        default=64,
        help="Maximum memfile undo checkpoint depth (default: 64).",
    )
    parser.add_argument(
        "--work-dir",
        default=None,
        help="Directory for auto-generated diagnostic renders (defaults to an auto-cleaned temp directory).",
    )
    parser.add_argument(
        "--max-inline-image-bytes",
        type=int,
        default=DEFAULT_MAX_INLINE_IMAGE_BYTES,
        help=f"Maximum PNG size in bytes to inline as base64 MCP image content (default: {DEFAULT_MAX_INLINE_IMAGE_BYTES}).",
    )
    parser.add_argument(
        "--max-line-bytes",
        type=int,
        default=DEFAULT_MAX_LINE_BYTES,
        help=f"Maximum JSON-RPC request frame size in bytes (default: {DEFAULT_MAX_LINE_BYTES}).",
    )
    parser.add_argument(
        "--ready-file",
        default=None,
        help="Write a JSON readiness payload to this path once the MCP server is ready.",
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="Advertise discovery and invocation instead of sending every operation schema up front.",
    )
    parser.add_argument(
        "--profile",
        default=None,
        help=(
            "Comma-separated MCP tool profile: full, core, cad, character, lookdev, game, video. "
            "Defaults to full. Also read from BLINDER_MCP_PROFILE when this flag is omitted."
        ),
    )
    parser.add_argument(
        "--strict-profile",
        action="store_true",
        help="Reject tools/call for tools outside the active profile. Also enabled by BLINDER_MCP_STRICT_PROFILE=1.",
    )
    parser.add_argument(
        "--compact-schemas",
        action="store_true",
        help="Shorten tools/list descriptions and schemas. Also enabled by BLINDER_MCP_COMPACT_SCHEMAS=1.",
    )
    parser.add_argument(
        "--no-python",
        action="store_true",
        help="Disable blinder_run_python. Also disabled when BLINDER_NO_PYTHON is 1, true, yes, or on.",
    )
    parser.add_argument(
        "--transport",
        choices=("stdio", "http"),
        default="stdio",
        help="MCP transport: 'stdio' (default, JSON-RPC on stdin/stdout) or 'http' (Streamable HTTP).",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="HTTP bind host when --transport http (default: 127.0.0.1).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="HTTP bind port when --transport http (default: 8765). Use 0 for an OS-assigned ephemeral port.",
    )
    parser.add_argument(
        "--path",
        default="/mcp",
        help="HTTP MCP endpoint path when --transport http (default: /mcp).",
    )
    parser.add_argument(
        "--auth-token",
        default=None,
        help="Bearer token for HTTP transport. Also read from BLINDER_MCP_AUTH_TOKEN when this flag is omitted.",
    )
    parser.add_argument(
        "--allow-unauthenticated",
        action="store_true",
        help="Allow --transport http on a non-loopback --host without an auth token (unsafe).",
    )
    return parser


def mcp_main(argv: list[str]) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    try:
        profile_names = resolve_runtime_profile(args.profile)
        resolve_profile_tools(profile_names, _TOOL_INDEX)
    except ProfileError as exc:
        print(str(exc), file=sys.stderr)
        return 2

    strict_profile = bool(args.strict_profile) or env_flag_enabled("BLINDER_MCP_STRICT_PROFILE")
    compact_schemas = bool(args.compact_schemas) or env_flag_enabled("BLINDER_MCP_COMPACT_SCHEMAS")

    if args.port < 0 or args.port > 65535:
        print("--port must be in [0, 65535]", file=sys.stderr)
        return 2

    http_auth_token = None
    if args.transport == "http":
        from .mcp_http import resolve_auth_token, validate_http_bind

        http_auth_token = resolve_auth_token(args.auth_token)
        bind_error = validate_http_bind(args.host, http_auth_token, bool(args.allow_unauthenticated))
        if bind_error:
            print(bind_error, file=sys.stderr)
            return 2

    try:
        faulthandler.enable(file=sys.stderr, all_threads=False)
    except Exception:
        pass

    proto_out: TextIO | None = None
    if args.transport == "stdio":
        proto_out = _isolate_stdio_protocol_stream()

    config = WorkerConfig(
        default_timeout_s=args.default_timeout,
        max_rss_mb=args.max_rss_mb,
        max_objects=args.max_objects,
        undo_steps=args.undo_steps,
        transport="mcp-http" if args.transport == "http" else "mcp-stdio",
        python_enabled=python_exec_enabled(cli_disabled=bool(args.no_python)),
    )
    worker = BlinderWorker(config)
    mcp_server = BlinderMcpServer(
        worker,
        compact=args.compact,
        work_dir=args.work_dir,
        max_inline_image_bytes=args.max_inline_image_bytes,
        profile_names=profile_names,
        strict_profile=strict_profile,
        compact_schemas=compact_schemas,
    )

    def _handle_stop_signal(_signum, _frame):
        worker.shutdown_requested = True
        raise _ShutdownSignal()

    prev_sigterm = signal.signal(signal.SIGTERM, _handle_stop_signal)
    prev_sigint = signal.signal(signal.SIGINT, _handle_stop_signal)

    try:
        if args.transport == "http":
            from .mcp_http import serve_mcp_http

            serve_mcp_http(
                mcp_server,
                host=args.host,
                port=args.port,
                path=args.path,
                auth_token=http_auth_token,
                max_line_bytes=args.max_line_bytes,
                ready_file=args.ready_file,
                ready_stream=sys.stdout,
            )
        else:
            if args.ready_file:
                _write_ready_file(args.ready_file, transport="mcp-stdio", socket_path=None)
            assert proto_out is not None
            _serve_mcp_stream(mcp_server, sys.stdin, proto_out, args.max_line_bytes)
    except (_ShutdownSignal, KeyboardInterrupt):
        pass
    finally:
        signal.signal(signal.SIGTERM, prev_sigterm)
        signal.signal(signal.SIGINT, prev_sigint)
        mcp_server.close()
        worker.close()
        if proto_out is not None:
            try:
                proto_out.flush()
                proto_out.close()
            except OSError:
                pass

    return 0


__all__ = [
    "BlinderMcpServer",
    "DEFAULT_MCP_VERSION",
    "MCP_PROMPTS",
    "MCP_RESOURCES",
    "MCP_RESOURCE_TEMPLATES",
    "MCP_TOOLS",
    "SUPPORTED_MCP_VERSIONS",
    "mcp_main",
]
