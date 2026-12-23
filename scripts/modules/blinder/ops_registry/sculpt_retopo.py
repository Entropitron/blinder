# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Sculpt measure, brush, recipe, layers, mask, topology, and transfer tools."""

from __future__ import annotations

from ..sculpt.fields import DESCRIPTION as _SCULPT_MASK_DESCRIPTION
from ..sculpt.layers import DESCRIPTION as _SCULPT_LAYERS_DESCRIPTION
from ..sculpt.measure import DESCRIPTION as _SCULPT_MEASURE_DESCRIPTION
from ..sculpt.brushes import DESCRIPTION as _SCULPT_BRUSH_DESCRIPTION
from ..sculpt.jobs import DESCRIPTION as _SCULPT_JOB_DESCRIPTION
from ..sculpt.recipes import DESCRIPTION as _SCULPT_RECIPE_DESCRIPTION
from ..sculpt.run import DESCRIPTION as _SCULPT_RUN_DESCRIPTION
from ..sculpt.topology import DESCRIPTION as _SCULPT_TOPOLOGY_DESCRIPTION
from ..sculpt.transfer import DESCRIPTION as _SCULPT_TRANSFER_DESCRIPTION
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
    "blinder_sculpt_measure": Operation(
        "sculpt.measure",
        _SCULPT_MEASURE_DESCRIPTION,
        {
            "object": {
                **_STRING,
                "description": "Mesh object name. Positions are read in object space and are not modified.",
            },
            "region_stats": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "object"},
                "description": (
                    "One stats entry per region. Region keys: all, volume (sphere, ellipsoid, capsule, box, "
                    "half_space), vertex_group, part, anchor plus radius, not, and, or, sub, grow, shrink, blur, "
                    "field, geodesic, curvature, cavity, height, normal_dir. "
                    "Optional falloff curve smooth, linear, or constant, hardness 0..1, "
                    "on volume, anchor, grow, shrink, geodesic."
                ),
            },
            "measure": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "object"},
                "description": (
                    "Each item has exactly one key: distance, volume, area, width, height, or depth. "
                    "distance is two points, each [x,y,z] or {vertex: index}. "
                    "volume, area, width, height, and depth take an optional region. "
                    "width, height, and depth are object-axis bounding-box extents in metres. "
                    "silhouette_iou takes {views: [{mask, projection}]} and is the mean IoU from project_silhouette."
                ),
            },
            "band_energy": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "object"},
                "description": (
                    "Items are {region, cutoff_m, bands_m}. bands_m is a list of [low_m, high_m]. "
                    "Umbrella iterations n = min(64, round((cutoff_m / mean_edge_m)^2))."
                ),
            },
            "symmetry": {
                "description": "x, y, or z, or {plane: {point, normal} or x|y|z, tolerance_m}. Default tolerance is 0.001 m.",
                "anyOf": [{"type": "string"}, {"type": "object"}],
            },
            "compare": {
                "type": "object",
                "description": "{with: mesh name}. Same vertex count and order, compared in object space.",
            },
            "list_fields": {
                **_BOOL,
                "description": "When true, list vertex group names and .sculpt_ or sculpt. attribute names.",
            },
        },
        ("object",),
        read_only=True,
    ),
    "blinder_sculpt": Operation(
        "sculpt.run",
        _SCULPT_RUN_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object name. Positions are edited in object space."},
            "ops": {
                "type": "array",
                "minItems": 1,
                "items": {"type": "object"},
                "description": (
                    "Ordered ops. Each object has op smooth, detail_smooth, inflate, symmetrize, "
                    "fit_silhouette, match_measurements, match_volume, fit_mesh, clay, crease, pinch, stroke, "
                    "draw, offset, grab, scale_region, rotate, twist, bend, flatten, fill, scrape, relax, blob, "
                    "noise_displace, scatter_stamp, wear, pattern, mirror_copy, or break_symmetry. "
                    "symmetrize takes plane (x, y, z, auto_x, auto_y, auto_z, or {point, normal}) and "
                    "direction (copy_left_to_right, copy_right_to_left, or both). "
                    "mirror_copy takes plane or axis and direction +to- (default) or -to+. "
                    "break_symmetry takes axis, side, amount_m, and seed. "
                    "fit_silhouette takes views (1 to 8 of {mask, projection}), "
                    "iterations (1 to 30, default 30), and allow_worse (boolean, default false). "
                    "match_measurements takes measurements of {girth: {target_m, axis}}. "
                    "match_volume takes volume_m3. fit_mesh takes target, another mesh object name. "
                    "A worse goal step is refused with GOAL_WORSE unless allow_worse is true. "
                    "clay takes amount_m (metres). crease takes depth_m. pinch takes pinch. "
                    "stroke takes brush, directory, and path. Lengths are metres. "
                    "An unknown brush name is INVALID_PARAM and lists the names in the directory."
                ),
            },
            "guards": {
                "type": "object",
                "description": "keep_out is a region held at the start positions. max_displacement_m caps distance from the start.",
            },
            "dry_run": {**_BOOL, "default": False, "description": "Compute stats and write nothing."},
            "checkpoint": {
                "description": "true (default when not a dry_run), false, or an undo name of at most 63 UTF-8 bytes.",
                "anyOf": [{"type": "boolean"}, {"type": "string", "minLength": 1}],
            },
            "request_id": {**_STRING, "description": "Echoed. Used in the checkpoint name when checkpoint is not a string."},
            "on_error": {
                "type": "string",
                "enum": ["abort", "skip_op"],
                "default": "abort",
                "description": "abort leaves the mesh unchanged. skip_op skips an empty region and continues.",
            },
            "seed": {
                "type": "integer",
                "default": 0,
                "description": "Echoed. These ops do not draw random numbers.",
            },
            "symmetry": {
                "description": (
                    "none, x, y, z, auto_x, auto_y, or auto_z, "
                    "or {mirror: {plane: {point, normal} or x|y|z, tolerance_m, mode}}. "
                    "mode is both (default), copy_left_to_right, or copy_right_to_left. "
                    "Mirrors the region field before each op. "
                    "radial is {axis, count} with count >= 2. tiled is {axes, step_m}. "
                    "combo composes mirror, radial, and tiled on the existing vertices."
                ),
                "anyOf": [{"type": "string"}, {"type": "object"}],
            },
            "layer": {
                "description": (
                    "Optional layer name. The call's net displacement is stored as the float vector "
                    "attribute .sculpt_layer_<name> and the mesh is left at the evaluated stack. "
                    "Omit to write positions and create no layer attribute. "
                    "dry_run does not create or change a layer."
                ),
                "anyOf": [{"type": "string"}, {"type": "object"}],
            },
            "device": {
                "type": "string",
                "description": (
                    "auto (default), cpu, cuda, or mps. "
                    "cpu is the numpy path and does not start a provider. "
                    "cuda and mps run smooth, detail_smooth, inflate, fit_silhouette, clay, crease, pinch, "
                    "offset, grab, scale_region, rotate, twist, bend, flatten, draw, fill, scrape, relax, blob, "
                    "noise_displace, scatter_stamp, wear, pattern, fit_mesh, and stroke "
                    "in the external helper "
                    "configured by /etc/blinder/sculpt_accel.json. "
                    "fit_silhouette on cuda or mps is a differentiable soft-silhouette step, re-scored on cpu before commit. "
                    "cpu, and auto with no helper, keep the distance-field fit_silhouette. "
                    "auto uses the helper when sculpt_accel is configured and otherwise falls back to cpu "
                    "with a warning. symmetrize, match_measurements, and match_volume stay on cpu. "
                    "fit_mesh on cuda or mps runs the closest-point search and the chamfer goal loop in the helper. "
                    "cpu, and auto with no helper, keep the numpy fit_mesh. "
                    "stroke on cuda or mps loads the brush on the host and runs the dabs in the helper. "
                    "An unknown value is INVALID_PARAM and lists auto, cpu, cuda, and mps."
                ),
            },
            "async": {
                **_BOOL,
                "description": (
                    "When true, a helper run returns job_id and does not write the mesh. "
                    "Follow it with blinder_sculpt_job. "
                    "cpu, and auto with no accelerator, stay synchronous and do not return a job_id. "
                    "Default false waits and commits in this call. "
                    "A synchronous base mismatch is BASE_CHANGED. The job result mismatch is EPOCH_MISMATCH."
                ),
            },
            "renders": _SCULPT_RENDERS,
        },
        ("object", "ops"),
    ),
    "blinder_sculpt_job": Operation(
        "sculpt.job",
        _SCULPT_JOB_DESCRIPTION,
        {
            "job_id": {
                **_STRING,
                "description": "job_id returned by blinder_sculpt with async true on a helper run.",
            },
            "action": {
                "type": "string",
                "description": (
                    "status, cancel, or result. "
                    "status reports progress and does not write the mesh. "
                    "cancel leaves positions bit-equal to the start. "
                    "result commits on the scene thread when the base hash still matches. "
                    "A changed base is EPOCH_MISMATCH and names that hash. "
                    "A second result returns the same report and does not apply the displacement again. "
                    "An unknown action is INVALID_PARAM and lists status, cancel, and result."
                ),
            },
        },
        ("job_id", "action"),
    ),
    "blinder_sculpt_brush": Operation(
        "sculpt.brush",
        _SCULPT_BRUSH_DESCRIPTION,
        {
            "action": {
                "type": "string",
                "description": (
                    "define, list, or preview. "
                    "define writes <directory>/<name>.json. "
                    "list returns the brush names in directory. "
                    "preview writes one stamp PNG at filepath. "
                    "An unknown action is INVALID_PARAM and lists define, list, and preview."
                ),
            },
            "directory": {
                **_STRING,
                "description": (
                    "Directory of brush JSON files. The caller chooses it. "
                    "It is not a path inside the package. define creates it if needed."
                ),
            },
            "name": {
                **_STRING,
                "description": (
                    "Brush name for define and preview. "
                    "The file is <directory>/<name>.json. "
                    "Letters, digits, underscore, and hyphen, at most 64 characters."
                ),
            },
            "brush": {
                "type": "object",
                "description": (
                    "Brush object for define. Required fields: base, falloff, alpha, mapping, noise. "
                    "base.op is clay, crease, or pinch. "
                    "falloff.curve is smooth, linear, or constant. radius_m is metres. "
                    "alpha.image is an optional PNG path. "
                    "mapping.mode is stamp or tube. "
                    "noise.kind is none or value. amplitude_m and scale_m are metres."
                ),
            },
            "filepath": {
                **_STRING,
                "description": "Preview PNG path. The file is 8-bit gray, 128 by 128.",
            },
        },
        ("action", "directory"),
    ),
    "blinder_sculpt_recipe": Operation(
        "sculpt.recipe",
        _SCULPT_RECIPE_DESCRIPTION,
        {
            "action": {
                "type": "string",
                "description": (
                    "save, list, or run. "
                    "save writes <directory>/<name>.json, a list of sculpt ops. "
                    "A value may be {\"$param\": \"<name>\"} instead of a literal. "
                    "list returns recipe names. It includes directory when one is given, "
                    "and always includes the built-in names. "
                    "run substitutes params and applies the expanded op list through blinder_sculpt. "
                    "The result includes determinism.result_hash. "
                    "An unknown action is INVALID_PARAM and lists save, list, and run."
                ),
            },
            "directory": {
                **_STRING,
                "description": (
                    "Directory of recipe JSON files. The caller chooses it. "
                    "It is not a path inside the package. "
                    "save creates it if needed. "
                    "list and run include it when it is given. "
                    "Built-in recipes are available with no directory."
                ),
            },
            "name": {
                **_STRING,
                "description": (
                    "Recipe name for save and run. The file is <directory>/<name>.json. "
                    "Letters, digits, underscore, and hyphen, at most 64 characters. "
                    "Built-ins: ai_mesh_cleanup, bulk_up, symmetrize_and_clean."
                ),
            },
            "ops": {
                "type": "array",
                "items": {"type": "object"},
                "description": (
                    "Op list for save. Each object is one blinder_sculpt op. "
                    "A value may be {\"$param\": \"<name>\"} instead of a literal. "
                    "Lengths are metres."
                ),
            },
            "params": {
                "type": "object",
                "description": (
                    "Values substituted for {\"$param\": \"<name>\"} on run. "
                    "A missing required param is INVALID_PARAM and lists the required param names. "
                    "The mesh is not written."
                ),
            },
            "object": {
                **_STRING,
                "description": "Mesh object name for run. Positions are edited in object space.",
            },
            "guards": {
                "type": "object",
                "description": "Passed to blinder_sculpt. keep_out holds a region. max_displacement_m caps distance from the start.",
            },
            "dry_run": {
                **_BOOL,
                "description": "Passed to blinder_sculpt. Compute stats and write nothing.",
            },
            "checkpoint": {
                "description": "Passed to blinder_sculpt. true, false, or an undo name of at most 63 UTF-8 bytes.",
                "anyOf": [{"type": "boolean"}, {"type": "string", "minLength": 1}],
            },
            "request_id": {
                **_STRING,
                "description": "Passed to blinder_sculpt. Echoed, and used in the checkpoint name when checkpoint is not a string.",
            },
            "on_error": {
                "type": "string",
                "description": "Passed to blinder_sculpt. abort (default) or skip_op.",
            },
            "seed": {
                "type": "integer",
                "description": "Passed to blinder_sculpt. Echoed. These ops do not draw random numbers.",
            },
            "symmetry": {
                "description": "Passed to blinder_sculpt. none, x, y, z, auto_x, auto_y, auto_z, or a mirror object.",
                "anyOf": [{"type": "string"}, {"type": "object"}],
            },
            "layer": {
                "description": "Passed to blinder_sculpt. Optional layer name for the call's net displacement.",
                "anyOf": [{"type": "string"}, {"type": "object"}],
            },
            "device": {
                "type": "string",
                "description": "Passed to blinder_sculpt. auto (default), cpu, cuda, or mps.",
            },
            "async": {
                **_BOOL,
                "description": (
                    "Passed to blinder_sculpt. "
                    "When true, a helper run returns job_id and does not write the mesh."
                ),
            },
        },
        ("action",),
    ),
    "blinder_sculpt_layers": Operation(
        "sculpt.layers",
        _SCULPT_LAYERS_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object name."},
            "action": {
                "type": "string",
                "description": (
                    "list, set, reorder, rename, delete, merge, bake, to_shape_key, or from_shape_key. "
                    "to_shape_key copies one layer into a relative shape key and leaves live coordinates unchanged. "
                    "from_shape_key stores one Basis-relative shape key as a layer and evaluates the stack."
                ),
            },
            "layer": {
                "type": "string",
                "description": (
                    "Layer name for set, rename, delete, or to_shape_key. "
                    "from_shape_key reads the shape key of this name. "
                    "The attribute is .sculpt_layer_<name>."
                ),
            },
            "name": {
                "type": "string",
                "description": "New name for rename, or the combined layer name for merge.",
            },
            "strength": {
                **_NUMBER,
                "description": "Finite number from 0 to 1. 0.5 is the midpoint of the base and the full layer.",
            },
            "enabled": {**_BOOL, "description": "When false, the layer does not move vertices."},
            "order": {
                "type": "array",
                "items": _STRING,
                "description": "Full ordered list of layer names for reorder.",
            },
            "layers": {
                "type": "array",
                "items": _STRING,
                "description": "Layer names for delete, merge, or bake. Bake defaults to every layer.",
            },
        },
        ("object", "action"),
    ),
    "blinder_sculpt_mask": Operation(
        "sculpt.mask",
        _SCULPT_MASK_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object name."},
            "action": {
                "type": "string",
                "description": "create, combine, edit, inspect, list, delete, face_sets, or export. list returns the mask names and does not take a name.",
            },
            "name": {
                "type": "string",
                "description": "Mask name. The stored attribute is .sculpt_mask_<name>. The opt-in export attribute is _sculpt_mask_<name>.",
            },
            "region": {
                "type": "object",
                "description": (
                    "Region stored by create, or by edit when op is replace. "
                    "Includes field, geodesic, curvature, cavity, height, and normal_dir."
                ),
            },
            "op": {
                "type": "string",
                "description": "combine: min, max, sub, or add. edit: invert, clear, or replace.",
            },
            "masks": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Mask names for combine, or the masks to export. Export defaults to every mask.",
            },
            "filepath": {
                "type": "string",
                "description": "Export path. The mask attribute is written only for this action, as _sculpt_mask_<name>.",
            },
            "renders": _SCULPT_RENDERS,
        },
        ("object", "action"),
    ),
    "blinder_sculpt_topology": Operation(
        "sculpt.topology",
        _SCULPT_TOPOLOGY_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Mesh object name. Lengths are metres in object space."},
            "action": {
                "type": "string",
                "description": "voxel, quad, decimate, or fix. voxel wraps optimize.remesh_voxel. quad wraps QuadriFlow. decimate wraps optimize.decimate_mesh. fix runs blinder_mesh_repair.",
            },
            "feature_m": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "Requested feature size in metres. Below min_feature (2.5 * local mean edge length) returns RESOLUTION_INSUFFICIENT and does not remesh.",
            },
            "voxel_size": {
                "type": "number",
                "exclusiveMinimum": 0,
                "description": "Voxel size in metres for action voxel. Default 0.05.",
            },
            "adaptivity": {"type": "number", "minimum": 0, "maximum": 1, "description": "Voxel adaptivity from 0 to 1. Default 0."},
            "smooth_normals": {**_BOOL, "description": "Shade smooth after a voxel remesh. Default true."},
            "target_faces": {"type": "integer", "minimum": 1, "description": "QuadriFlow target face count. Default 400."},
            "preserve_sharp": {**_BOOL, "description": "Keep sharp edges in QuadriFlow. Default false."},
            "seed": {"type": "integer", "minimum": 0, "description": "QuadriFlow seed. Default 0."},
            "target_triangles": {"type": "integer", "minimum": 1, "description": "Decimate triangle budget. Pass this or ratio, not both."},
            "ratio": {
                "type": "number",
                "exclusiveMinimum": 0,
                "maximum": 1,
                "description": "Decimate ratio in (0, 1]. Pass this or target_triangles, not both.",
            },
            "mode": {"type": "string", "description": "Decimate mode COLLAPSE, UNSUBDIVIDE, or DISSOLVE. Default COLLAPSE."},
            "triangulate": {**_BOOL, "description": "Triangulate during a collapse decimate. Default false."},
            "preset": {"type": "string", "description": "Repair preset for action fix: ai_generated, scan, or minimal. Default minimal when pipeline is omitted."},
            "pipeline": {
                "type": "array",
                "items": {"type": "object"},
                "description": "Repair steps for action fix. Same ops as blinder_mesh_repair. Overrides preset.",
            },
            "request_id": {**_STRING, "description": "Echoed on the result."},
        },
        ("object", "action"),
    ),
    "blinder_sculpt_transfer": Operation(
        "sculpt.transfer",
        _SCULPT_TRANSFER_DESCRIPTION,
        {
            "object": {**_STRING, "description": "Low-poly mesh object name. The mesh that receives the bake, the detail, or the displacement. Lengths are metres."},
            "action": {
                "type": "string",
                "description": "bake, project_detail, or apply_displacement.",
            },
            "source": {
                **_STRING,
                "description": "High mesh, the evaluated sculpt. Required for bake and project_detail.",
            },
            "maps": {
                "type": "array",
                "items": {"type": "string"},
                "description": "bake maps: normal, displacement, ao (ambient occlusion), curvature. Default is all four.",
            },
            "output_dir": {**_STRING, "description": "Directory for baked maps. Required for bake."},
            "width": {"type": "integer", "minimum": 4, "description": "Bake width in pixels. Default 128."},
            "height": {"type": "integer", "minimum": 4, "description": "Bake height in pixels. Default 128."},
            "samples": {"type": "integer", "minimum": 1, "description": "Cycles samples for normal and ambient occlusion. Default 16."},
            "margin": {"type": "integer", "minimum": 0, "description": "Bake margin in pixels. Default 8."},
            "cage_extrusion": {
                "type": "number",
                "minimum": 0,
                "description": "Cage extrusion in metres. Omit to let generate_bake_cage choose from the mesh size.",
            },
            "max_ray_distance": {
                "type": "number",
                "minimum": 0,
                "description": "Bake ray distance in metres. 0 means no limit. Default 0.",
            },
            "uv_layer": {**_STRING, "description": "UV map name. Default is the active UV map."},
            "normal_convention": {
                "type": "string",
                "description": "OPENGL or DIRECTX for the normal map. Default OPENGL.",
            },
            "cutoff_m": {
                "type": "number",
                "minimum": 0,
                "description": "Detail cutoff in metres for project_detail. Wavelengths shorter than this move. Form does not.",
            },
            "filepath": {**_STRING, "description": "Displacement image for apply_displacement. Read as Non-Color. The red channel is the sample."},
            "scale_m": {
                "type": "number",
                "description": "Metres per sample unit. Default 1, so a sample of 1 is 1 metre. Height is (sample - midlevel) * scale_m.",
            },
            "midlevel": {
                "type": "number",
                "description": "Sample value that means zero displacement. Default 0.",
            },
            "request_id": {**_STRING, "description": "Echoed on the result."},
        },
        ("object", "action"),
    ),
}
