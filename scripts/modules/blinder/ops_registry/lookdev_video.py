# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reference fitting, surfaces, organic reconstruction, lookdev renders, and video tools."""

from __future__ import annotations

from ..render_modes import mode_catalog_sentence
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
    "blinder_project_silhouette": Operation(
        "reconstruct.project_silhouette",
        "Rasterize live targets, gltf_path (TRIANGLES; include gltf_animation index and gltf_seconds "
        "for animated transforms, morphs and skinning), or usd_path (visible default/render polygon "
        "meshes, optional usd_time_code, otherwise USD default values) to a new silhouette PNG at [width,height]. "
        "File geometry is converted to Z-up metres without import, up to 4M triangles including instances. "
        "USD supports point animation, UsdSkel and PointInstancer copies with local prototypes. "
        "Tessellate subdivisions first. "
        "Use the same 3x4 projection "
        "convention as visual_hull. Optional reference_path scores an unseen view without aligning it. "
        "All vertices must be in front of the camera. Ignores material transparency.",
        {"targets": _NAMES, "gltf_path": _STRING, "usd_path": _STRING, "usd_time_code": {"type": "number"},
         "gltf_animation": {"type": "integer", "minimum": 0}, "gltf_seconds": {"type": "number"},
         "projection": _VIEW["properties"]["projection"], "output": _STRING,
         "resolution": {"type": "array", "items": _INT, "minItems": 2, "maxItems": 2},
         "reference_path": _STRING}, ("projection", "resolution", "output"),
    ),
    "blinder_fit_cameras": Operation(
        "reference_fit.fit_calibrated_cameras",
        "Fit poses for known camera intrinsics (shared or per view) and at least six noncoplanar points. "
        "Returns OpenCV extrinsics and projection matrices ready for blinder_visual_hull.",
        {"intrinsics": _INTRINSICS, "views": {"type": "array", "minItems": 1, "items": {
            "type": "object", "required": ["points_2d", "points_3d"], "additionalProperties": False,
            "properties": {"name": _STRING, "intrinsics": _INTRINSICS,
                           "points_2d": {"type": "array", "items": _vector(2), "minItems": 6},
                           "points_3d": {"type": "array", "items": _vector(3), "minItems": 6}},
        }}}, ("views",), read_only=True,
    ),
    "blinder_compare_images": Operation(
        "reference_fit.compare_images",
        "Measure silhouette IoU, contour distances, landmark and regional errors. Coordinates are top-left "
        "pixels. By default fits uniform scale and translation; use fit=false for held-out measurements.",
        {"reference_path": _STRING, "candidate_path": _STRING, "mask": _STRING, "reference_mask": _STRING,
         "candidate_mask": _STRING, "fit": _BOOL, "overlay_dir": _STRING,
         "reference_envelope": {
             "type": "object", "required": ["inner", "outer"], "additionalProperties": False,
             "properties": {"inner": _STRING, "outer": _STRING},
             "description": "With fit=false, bound IoU for any foreground between inner and outer mask "
                            "PNGs, including the nominal reference. Conditional bounds, not confidence intervals."},
         "landmarks": {"type": "array", "items": {
             "type": "object", "required": ["reference", "candidate"],
             "properties": {"reference": _vector(2), "candidate": _vector(2)},
         }},
         "regions": {"type": "array", "items": {
             "type": "object", "required": ["name", "bbox"],
             "properties": {"name": _STRING, "bbox": _vector(4)},
         }}}, ("reference_path", "candidate_path"),
    ),
    "blinder_downsample_surface": Operation(
        "surfaces.downsample_surface",
        "Reduce an existing six-map finish by an integer factor. Pass files from generate_surface or "
        "compose_surface. Area filter in linear space; normalize OpenGL normals and approximate unresolved "
        "normal variance with roughness. Pass the source pbr.height_scale in metres when present; "
        "files alone carry no physical units. Set tileable for matching borders. Use a new directory.",
        {"output_dir": _STRING, "tileable": _BOOL,
         "height_scale": {"type": "number", "minimum": 0},
         "files": {"type": "object", "additionalProperties": False,
                   "properties": {role: _STRING for role in ("base_color", "metallic", "roughness", "normal", "height", "ao")},
                   "required": ["base_color", "metallic", "roughness", "normal", "height", "ao"]},
         "factor": {"type": "integer", "enum": [2, 4, 8], "default": 2},
         "depth": {"type": "integer", "enum": [8, 16]}, "pack": {"type": "string", "enum": ["orm", "mrao"]}},
        ("output_dir", "files"),
    ),
    "blinder_scan_surface": Operation(
        "surface_scan.scan_surface",
        "Recover diffuse albedo, OpenGL normals and relative relief from 4–16 registered opaque square "
        "sRGB PNGs (16–2048). Fixed orthographic camera, one calibrated distant light per image, "
        "no ambient. Unit direction toward light: +X right, +Y image up, +Z toward camera. Intensity "
        "is linear response of unit white at normal incidence. span_m is full crop width (pitch span_m/N). "
        "Optional specular_views: 4–16 registered highlights at varied elevations to fit dielectric GGX "
        "roughness (0.12–1, F0=0.04). Supply isolated reflections or a combined image with a matched "
        "diffuse_image for linear subtraction. roughness supplies the fallback. "
        "Inspect roughness_coverage and roughness_observed. specular_holdout scores an unseen light. "
        "Metallic zero, AO approximate. Inspect coverage and observed mask before "
        "using the returned pbr; unsupported texels have black color and flat normals. Supply a holdout "
        "under a different light to score relighting without using it in the fit. Use a new directory.",
        {"output_dir": _STRING, "roughness": _UNIT,
         "span_m": {"type": "number", "minimum": 1e-9, "maximum": 100},
         "depth": {"type": "integer", "enum": [8, 16], "default": 16},
         "pack": {"type": "string", "enum": ["orm", "mrao"]},
         "views": {"type": "array", "minItems": 4, "maxItems": 16, "items": _SCAN_VIEW},
         "holdout": _SCAN_VIEW,
         "specular_views": {"type": "array", "minItems": 4, "maxItems": 16, "items": _SPECULAR_VIEW},
         "specular_holdout": _SPECULAR_VIEW}, ("output_dir", "views", "span_m", "roughness"),
    ),
    "blinder_compose_surface": Operation(
        "surfaces.compose_surface",
        "Build a six-map PBR set from bottom-to-top layers of constants or equal-sized PNGs. "
        "First layer requires base_color and no mask. Colors are linear triples or sRGB PNGs. "
        "Data and masks use linear constants or the PNG red channel. Alpha is ignored. "
        "Only supplied channels are replaced. Derive normals and AO from combined height. For physical "
        "normals pass height_scale (metres per height unit) and span_m (tile width in metres) instead of "
        "normal_strength. Set a base layer height, with 0.5 neutral. "
        "Tileable inputs must repeat opposite edges. For non-tileable UV atlases, optional gutter copies "
        "all six maps from the nearest mapped texel within radius_px (Euclidean, ties top then left). "
        "Use the full UV footprint PNG (red >= 0.5), not the observed subset. Use a new output directory.",
        {"output_dir": _STRING, "tileable": _BOOL,
         "resolution": {"type": "integer", "minimum": 16, "maximum": 4096, "default": 512},
         "depth": {"type": "integer", "enum": [8, 16]}, "pack": {"type": "string", "enum": ["orm", "mrao"]},
         "normal_strength": {"type": "number", "minimum": 0},
         "height_scale": {"type": "number", "minimum": 0}, "span_m": {"type": "number", "exclusiveMinimum": 0},
         "gutter": {"type": "object", "required": ["mask", "radius_px"], "additionalProperties": False,
                    "properties": {"mask": _STRING, "radius_px": {"type": "integer", "minimum": 1, "maximum": 32}}},
         "layers": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
             "type": "object", "additionalProperties": False,
             "properties": {
                 "base_color": {"anyOf": [_STRING, {**_vector(3), "items": _UNIT}]},
                 **{key: _MAP_OR_SCALAR for key in ("metallic", "roughness", "height", "mask")},
             },
         }}}, ("output_dir", "layers"),
    ),
    "blinder_generate_surface": Operation(
        "surfaces.generate_surface",
        "Write tileable PNGs for sRGB albedo, metallic, roughness, OpenGL normals, height and local "
        "height-based occlusion. Returns a Scene IR pbr definition. Use linear RGB color and metal. "
        "Enamel: chip, metal. Brushed metal: direction. Wood: rings. Stone: grains. "
        "Woven: color dyes warp; use weft_color, weave and either threads or scale. "
        "Pebbled leather: span_mm is the tile width; pebble_mm and pore_mm are millimetres at scale 1; "
        "grain is the crease direction (u or v). scale multiplies pebble and crease density on that span. "
        "Each pebble has one follicle pore. Creases and burnish are taken from the same height. "
        "Reptile scales: directional imbricated scales sized in millimetres (span_mm, scale_mm, aspect, "
        "overlap, direction, osteoderms, crevice_color, relief_mm). Sets pbr.height_scale = relief_mm / 1000.",
        {"output_dir": _STRING,
         "preset": {"type": "string", "enum": ["chipped_enamel", "brushed_metal", "wood", "stone", "woven", "pebbled_leather", "reptile_scales"]},
         "weft_color": _vector(3), "weave": {"type": "string", "enum": ["plain", "twill", "satin"]},
         "threads": {"type": "integer", "minimum": 2,
                     "description": "Per tile edge. Multiples of 2 (plain), 4 (twill), 5 (satin). At least 3 px per yarn."},
         "resolution": {"type": "integer", "minimum": 16, "maximum": 4096, "default": 512},
         "seed": {"type": "integer", "minimum": 0}, "depth": {"type": "integer", "enum": [8, 16]},
         "pack": {"type": "string", "enum": ["orm", "mrao"]}, "wear": _UNIT, "chip": _UNIT,
         "normal_strength": {"type": "number", "minimum": 0}, "color": _vector(3), "metal": _vector(3),
         "scale": {"type": "number", "exclusiveMinimum": 0, "maximum": 8},
         "direction": {"type": "string", "enum": ["u", "v"]},
         "rings": {"type": "integer", "minimum": 1, "maximum": 256},
         "grains": {"type": "integer", "minimum": 1, "maximum": 256},
         "span_mm": {"type": "number", "exclusiveMinimum": 0, "maximum": 500,
                     "description": "Physical tile width in millimetres (pebbled_leather default 40, reptile_scales default 80)."},
         "pebble_mm": {"type": "number", "exclusiveMinimum": 0, "maximum": 250,
                       "description": "Pebble spacing in millimetres at scale 1. Default 5."},
         "pore_mm": {"type": "number", "exclusiveMinimum": 0, "maximum": 40,
                     "description": "Follicle dimple radius in millimetres, one per pebble. Default 0.9."},
         "grain": {"type": "string", "enum": ["u", "v"],
                   "description": "Flex-crease direction. u runs along X, v along Y."},
         "scale_mm": {"type": "number", "exclusiveMinimum": 0, "maximum": 500,
                      "description": "Primary reptile scale width in millimetres at scale 1. Default 6."},
         "aspect": {"type": "number", "minimum": 0.5, "maximum": 3.0,
                    "description": "Reptile scale elongation along flow axis. Default 1.35."},
         "overlap": {**_UNIT, "description": "Directional imbrication/shingling along flow axis. Default 0.45."},
         "osteoderms": {**_UNIT, "description": "Density/prominence of raised dermal scutes. Default 0.15."},
         "crevice_color": {**_vector(3), "description": "Linear RGB tint for interstitial reptile skin crevices."},
         "relief_mm": {"type": "number", "exclusiveMinimum": 0, "maximum": 10,
                       "description": "Full 0..1 height displacement span in millimetres for reptile_scales. Default 1.5."}},
        ("output_dir", "preset"),
    ),
    "blinder_project_surface": Operation(
        "surfaces.project_surface_to_atlas",
        "Project a tileable six-map PBR surface (from surface_dir or files) onto a mesh UV atlas without "
        "UV seam discontinuities. Triplanar mode blends world XY/XZ/YZ planes scaled by 1/world_scale_m "
        "and writes OpenGL tangent-space normals with island gutter padding. Returns files, pbr, packed, "
        "stats, and gutter ready for create_pbr_material or blinder_revise_materials.",
        {"target": _STRING, "output_dir": _STRING, "surface_dir": _STRING,
         "files": {"type": "object", "additionalProperties": False,
                   "properties": {role: _STRING for role in ("base_color", "metallic", "roughness", "normal", "height", "ao")},
                   "required": ["base_color", "metallic", "roughness", "height"]},
         "resolution": {"type": "integer", "minimum": 16, "maximum": 4096, "default": 1024},
         "uv_layer": _STRING,
         "projection": {"type": "string", "enum": ["triplanar", "uv"], "default": "triplanar"},
         "world_scale_m": {"type": "number", "exclusiveMinimum": 0, "default": 0.25},
         "material_slot": {"anyOf": [{"type": "integer", "minimum": 0}, _STRING]},
         "gutter_px": {"type": "integer", "minimum": 0, "maximum": 64, "default": 8},
         "normal_strength": {"type": "number", "minimum": 0},
         "height_scale": {"type": "number", "minimum": 0},
         "depth": {"type": "integer", "enum": [8, 16]},
         "pack": {"type": "string", "enum": ["orm", "mrao"]}},
        ("target", "output_dir"),
    ),
    "blinder_project_reference": Operation(
        "reference_project.project",
        "Fuse calibrated images into color.png (sRGB) and mapped/observed/unseen masks on one active UV tile. "
        "Use positive-depth perspective projections with top-left pixels; optional masks are white or alpha "
        "cutouts. Supply a registered white diffuse pass for every image to divide out diffuse lighting. "
        "Other renderable meshes occlude. Writes a new directory; does not reassign materials.",
        {"target": _STRING, "output_dir": _STRING,
         "resolution": {"type": "integer", "minimum": 16, "maximum": 2048, "default": 512},
         "candidates": {"type": "array", "maxItems": 16,
                        "description": "Rank possible next views by visible missing texels weighted by "
                                       "cosine squared. Each resolution is [width,height] in pixels.",
                        "items": {"type": "object", "additionalProperties": False,
                                  "required": ["name", "projection", "resolution"],
                                  "properties": {"name": _STRING, "projection": _VIEW["properties"]["projection"],
                                                 "resolution": {"type": "array", "items": {**_INT, "minimum": 1},
                                                                "minItems": 2, "maxItems": 2}}}},
         "views": {"type": "array", "minItems": 1, "maxItems": 16, "items": {
             "type": "object", "additionalProperties": False, "required": ["image", "projection"],
             "properties": {**_VIEW["properties"], "image": _STRING, "white_reference": _STRING},
         }}}, ("target", "views", "output_dir"),
    ),
    "blinder_project_gnm_skin": Operation(
        "reference_project.project_gnm_skin",
        "Project one portrait onto the skin faces of a GNM head, UDIM tile 1001. "
        "The camera is the fitted GNM camera stored on the scene camera, or the named camera. "
        "Writes the same color and mask maps as blinder_project_reference. Does not reassign materials.",
        {
            "target": _STRING,
            "image": _STRING,
            "output_dir": _STRING,
            "camera": _STRING,
            "resolution": {"type": "integer", "minimum": 16, "maximum": 2048, "default": 512},
        },
        ("target", "image", "output_dir"),
    ),
    "blinder_probe_pixels": Operation(
        "pixel_probe.probe",
        "Trace top-left image coordinates (pixel centers at half-integers) to the nearest evaluated "
        "triangle, UV, material, runtime ID, recipe pointers and surface anchor. Null for misses. Ignores opacity "
        "and instances. For orthographic cameras supply the world-space direction into the image.",
        {"projection": _VIEW["properties"]["projection"], "direction": _vector(3), "targets": _NAMES,
         "pixels": {"type": "array", "minItems": 1, "maxItems": 256, "items": _vector(2)}},
        ("projection", "pixels"), read_only=True,
    ),
    "blinder_track_anchors": Operation(
        "surface_anchor.track",
        "Follow probe anchors at fractional scene frames (default current; max 4096 anchor/frame pairs). "
        "Returns world position, geometric normal, active UV and material, or lost/ambiguous per point. "
        "Recipe scene and node IDs survive renames; anchors without both are session-local. Supply a fixed "
        "projection for top-left pixels and geometric visibility against all meshes, ignoring opacity and "
        "instances. Orthographic cameras need direction. Restores the current frame.",
        {"anchors": _ANCHORS, "frames": _FRAMES, "projection": _VIEW["properties"]["projection"],
         "direction": _vector(3)}, ("anchors",), read_only=True,
    ),
    "blinder_transfer_anchors": Operation(
        "surface_anchor.transfer",
        "Bind probe anchors to the nearest compatible surface of another live mesh (target name) at "
        "bind_frame (default current). Verify the same corner weights across optional fractional frames. "
        "Distances are in world units. Reports lost or ambiguous instead of returning a failed attachment. "
        "Both meshes must be present and aligned. Restores the current frame.",
        {"anchors": _ANCHORS, "target": _STRING, "bind_frame": _SAMPLE_FRAME, "frames": _FRAMES,
         "max_distance": {**_NUMBER, "exclusiveMinimum": 0},
         "max_normal_degrees": {**_NUMBER, "minimum": 0, "maximum": 180, "default": 30},
         "ambiguity_distance": {**_NUMBER, "minimum": 0, "default": 1e-6,
                                "description": "Extra distance from the closest match to look for ties."}},
        ("anchors", "target", "max_distance"), read_only=True,
    ),
    "blinder_calibrate_camera": Operation(
        "reconstruct.calibrate",
        "Fit a pinhole world-to-pixel projection from at least six matching non-coplanar XYZ and "
        "top-left-origin pixel landmarks. Returns reprojection errors; use undistorted input.",
        {"world": {"type": "array", "items": _vector(3), "minItems": 6},
         "pixels": {"type": "array", "items": _vector(2), "minItems": 6}},
        ("world", "pixels"), read_only=True,
    ),
    "blinder_match_plate_lighting": Operation(
        "plate_lighting.match_plate_lighting",
        "Estimate world lighting from a plate image and apply it through the existing HDRI world path. "
        "Finds the brightest region, treats image up as +Z unless a camera projection, landmark "
        "calibration, or the active scene camera supplies a basis, and maps that region's azimuth to HDRI yaw. "
        "Returns rotation, color, and strength. This is a practical brightest-region solve, not inverse rendering. "
        "If hdri_path is omitted, writes a small lat-long HDR the existing loader can read. "
        "Optional shadow_catcher marks a ground or proxy mesh as a Cycles shadow catcher for plate lookdev.",
        {"plate_path": _STRING, "output_dir": _STRING, "hdri_path": _STRING,
         "world": {"type": "array", "items": _vector(3), "minItems": 6},
         "pixels": {"type": "array", "items": _vector(2), "minItems": 6},
         "projection": {"type": "array", "items": _vector(4), "minItems": 3, "maxItems": 3},
         "camera": {},
         "apply": {**_BOOL, "default": True},
         "shadow_catcher": _STRING},
        ("plate_path", "output_dir"),
    ),
    "blinder_undistort_reference": Operation(
        "lens.undistort_reference",
        "Remove supplied Brown-Conrady distortion (k1, k2, p1, p2, k3) from one reference image. "
        "Intrinsics fx, fy, cx, cy use top-left pixel units with centers at half-integers, matching "
        "calibrated camera fits. Coefficients are not estimated. Writes a same-size image and a "
        "conservative validity mask, and returns the ideal pinhole and coverage for board fit, "
        "profile fit and projection. Color is premultiplied in linear light and written as "
        "straight-alpha 8-bit sRGB. Categorical masks use nearest samples. HDR float input is rejected.",
        {"image": _STRING, "output_dir": _STRING, "intrinsics": _INTRINSICS,
         "distortion": _DISTORTION,
         "categorical": {
             **_BOOL,
             "description": "Nearest-neighbor for label or silhouette masks. Color images stay premultiplied bilinear.",
         }},
        ("image", "output_dir", "intrinsics", "distortion"),
    ),
    "blinder_detect_board": Operation(
        "board_detect.detect_board",
        "Measure a checkerboard in an image from four rough INNER corner hints. Supply [columns,rows] "
        "of intersections and the side length of one square. Order the hints by board coordinates "
        "(0,0), (last,0), (last,last), (0,last) consistently across views, not by image orientation. "
        "Use top-left pixel coordinates with centers at half-integers. Pass the returned view directly "
        "to blinder_fit_board. Occluded or ambiguous marks are omitted, not interpolated.",
        {"image": _STRING, "name": _STRING,
         "grid": {"type": "array", "items": {"type": "integer", "minimum": 3},
                  "minItems": 2, "maxItems": 2},
         "square_size": {"type": "number", "exclusiveMinimum": 0},
         "corners": {"type": "array", "items": _vector(2), "minItems": 4, "maxItems": 4}},
        ("image", "name", "grid", "square_size", "corners"), read_only=True,
    ),
    "blinder_pose_board": Operation(
        "board_fit.pose_board",
        "Locate one new view of a flat XY board using a fixed lens. Supply a view from blinder_detect_board "
        "or 6+ board marks and top-left pixel pairs. Use known intrinsics, or reuse intrinsics and distortion "
        "from blinder_fit_board. Omit distortion for corrected images. Returns an ideal projection, camera "
        "pose, rejected indices and errors in the original input pixels. Check warnings for weak orientation "
        "or radial residuals. If alternate_pose is present, compare both at an off-plane point. "
        "sigma_px sets the assumed measurement noise, not the inlier cutoff.",
        {"view": _BOARD_VIEW, "intrinsics": _INTRINSICS, "distortion": _DISTORTION,
         "sigma_px": {"type": "number", "exclusiveMinimum": 0, "default": .5},
         "threshold_px": {"type": "number", "exclusiveMinimum": 0, "default": 2}},
        ("view", "intrinsics"), read_only=True,
    ),
    "blinder_fit_board": Operation(
        "board_fit.fit_board",
        "Recover camera poses and one shared unknown focal length from a measured flat XY board. "
        "Provide 6+ matching marks per view, spread across the board; include oblique views. "
        "By default the marks are undistorted, the lens is centered, and pixels are square. "
        "Set estimate_distortion to fit one shared Brown-Conrady k1, plus k2 when the radial "
        "sample is well conditioned. Intrinsics and distortion are then ready for "
        "blinder_undistort_reference. Tangential terms and k3 stay zero. Returns projections in "
        "board units, uncertainty and rejected observations. Use with triangulate_landmarks or "
        "project_silhouette.",
        {"resolution": {"type": "array", "items": {"type": "integer", "minimum": 1},
                        "minItems": 2, "maxItems": 2},
         "views": {"type": "array", "minItems": 2, "maxItems": 16, "items": _BOARD_VIEW},
         "threshold_px": {"type": "number", "exclusiveMinimum": 0, "default": 2},
         "sigma_px": {"type": "number", "exclusiveMinimum": 0, "default": .5},
         "estimate_principal_point": {
             **_BOOL, "default": False,
             "description": "With estimate_distortion, solve for the optical center rather than fixing it at "
                            "the image center. Use three or more varied oblique views of the same lens.",
         },
         "estimate_distortion": {
             **_BOOL,
             "description": "Opt in to a shared k1 fit, and k2 when that coefficient is identifiable. "
                            "Default keeps the pinhole model.",
         }},
        ("views", "resolution"), read_only=True,
    ),
    "blinder_triangulate_landmarks": Operation(
        "landmarks.triangulate",
        "Recover named 3D points from matching top-left [x,y] pixel observations. Each calibrated 3x4 "
        "camera maps XYZ to homogeneous pixels with positive depth. Omit hidden points. Returns inliers, "
        "reprojection errors, unresolved IDs and uncertainty assuming fixed cameras. Supply a known "
        "distance between two IDs to estimate meters per scene unit. No scene changes.",
        {"views": {"type": "array", "minItems": 2, "maxItems": 16, "items": {
            "type": "object", "additionalProperties": False, "required": ["name", "projection", "pixels"],
            "properties": {"name": _STRING, "projection": _VIEW["properties"]["projection"],
                           "pixels": {"type": "object", "additionalProperties": _vector(2)}},
        }},
         "sigma_px": {"type": "number", "exclusiveMinimum": 0, "default": 1},
         "threshold_px": {"type": "number", "exclusiveMinimum": 0, "default": 3},
         "measurement": {"type": "object", "additionalProperties": False, "required": ["between", "meters"],
                         "properties": {"between": {**_NAMES, "minItems": 2, "maxItems": 2},
                                        "meters": {"type": "number", "exclusiveMinimum": 0},
                                        "sigma_meters": {"type": "number", "minimum": 0}}}},
        ("views",), read_only=True,
    ),
    "blinder_fit_profile": Operation(
        "profile_fit.fit_profile",
        "Measure an upright cylinder or truncated cone from 2+ calibrated full-part masks. Use white on "
        "black or alpha cutouts. Returns editable Scene IR parameters, placement and per-view contour "
        "errors. Z axis parallel to part, positive camera depth. No scene changes.",
        {"views": {"type": "array", "minItems": 2, "maxItems": 16, "items": _VIEW},
         "kind": {"type": "string", "enum": ["cylinder", "cone"], "default": "cone"},
         "max_error_px": {"type": "number", "exclusiveMinimum": 0, "default": 2}},
        ("views",), read_only=True,
    ),
    "blinder_extract_mask": Operation(
        "photo_mask.extract_mask",
        "Threshold a studio photo against a plain backdrop. Select encoded RGB luma, max RGB or alpha. "
        "Pixels >= threshold are foreground before optional inversion. Dilate then erode with square "
        "neighborhoods clipped at image edges. Write a new grayscale PNG and report edge contacts.",
        {"image": _STRING, "output": _STRING, "threshold": {**_UNIT, "default": .19},
         "channel": {"type": "string", "enum": ["luma", "max", "alpha"], "default": "luma"},
         "invert": {**_BOOL, "default": False},
         **{key: {**_INT, "minimum": 0, "maximum": 32, "default": 0} for key in ("dilate_px", "erode_px")}},
        ("image", "output"),
    ),
    "blinder_extract_ortho_profiles": Operation(
        "organic.extract_ortho_profiles",
        "Extract longitudinal anatomical cross-section stations from 1-3 uncalibrated orthographic reference "
        "images (side/left/right, optional top, optional front/back). Handles RGBA transparent cutouts, plain "
        "light/dark backdrops (auto-detected when threshold is omitted), and binary masks. Returns world-scaled "
        "stations directly consumable by blinder_loft_organic.",
        {
            "views": {
                "anyOf": [
                    {
                        "type": "object",
                        "additionalProperties": {
                            "anyOf": [
                                _STRING,
                                {
                                    "type": "object",
                                    "additionalProperties": False,
                                    "required": ["image"],
                                    "properties": {"image": _STRING},
                                },
                            ]
                        },
                    },
                    {
                        "type": "array",
                        "minItems": 1,
                        "maxItems": 6,
                        "items": {
                            "type": "object",
                            "additionalProperties": False,
                            "required": ["view", "image"],
                            "properties": {
                                "view": {"type": "string", "enum": ["side", "left", "right", "front", "back", "top"]},
                                "image": _STRING,
                            },
                        },
                    },
                ],
            },
            "target_length_m": {"type": "number", "exclusiveMinimum": 0},
            "target_height_m": {"type": "number", "exclusiveMinimum": 0},
            "num_stations": {**_INT, "minimum": 3, "maximum": 512, "default": 24},
            "primary_axis": {"type": "string", "enum": ["X", "Y"], "default": "Y"},
            "threshold": _UNIT,
            "invert": {**_BOOL, "default": False},
            "min_aspect_ratio": {"type": "number", "exclusiveMinimum": 0, "maximum": 10, "default": 0.35},
        },
        ("views",),
        read_only=True,
    ),
    "blinder_loft_organic": Operation(
        "organic.create_profile_loft",
        "Create a closed, manifold, quad-dominant organic mesh object from cross-section stations "
        "(from blinder_extract_ortho_profiles or hand-authored spine/limb/tail/snout stations). "
        "Uses twist-free parallel-transport frames, optional superellipse/dorsal crest/ventral flatten, "
        "end caps, subdivision, X-mirror, and cylindrical UVs.",
        {
            "name": _STRING,
            "stations": {
                "type": "array",
                "minItems": 2,
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "required": ["center", "rx"],
                    "properties": {
                        "t": _NUMBER,
                        "center": _vector(3),
                        "rx": {"type": "number", "exclusiveMinimum": 0},
                        "rz": {"type": "number", "exclusiveMinimum": 0},
                        "dorsal_z": _NUMBER,
                        "ventral_z": _NUMBER,
                        "superellipse": {"type": "number", "exclusiveMinimum": 0, "default": 2.0},
                        "dorsal_crest": {**_UNIT, "default": 0.0},
                        "ventral_flatten": {**_UNIT, "default": 0.0},
                        "twist_deg": {**_NUMBER, "default": 0.0},
                        "tangent": _vector(3),
                    },
                },
            },
            "ring_segments": {**_INT, "minimum": 4, "maximum": 256, "default": 20},
            "cap_ends": {"type": "string", "enum": ["rounded", "flat", "open"], "default": "rounded"},
            "smooth_shade": {**_BOOL, "default": True},
            "subdiv_levels": {**_INT, "minimum": 0, "maximum": 4, "default": 0},
            "mirror_x": {**_BOOL, "default": False},
            "auto_uv": {**_BOOL, "default": True},
            "location": {**_vector(3), "default": [0.0, 0.0, 0.0]},
            "material": _STRING,
        },
        ("name", "stations"),
    ),
    "blinder_merge_anatomical": Operation(
        "organic.merge_anatomical_parts",
        "Merge multiple intersecting/adjacent organic mesh parts into one seamless, watertight, manifold "
        "mesh via Voxel Remesh, anatomical seam smoothing, optional QuadriFlow retopology, and nearest-surface "
        "material preservation.",
        {
            "parts": _NAMES,
            "name": _STRING,
            "voxel_size": {"type": "number", "exclusiveMinimum": 0},
            "target_resolution": {**_INT, "minimum": 8, "maximum": 512, "default": 96},
            "adaptivity": {**_UNIT, "default": 0.0},
            "smooth_iterations": {**_INT, "minimum": 0, "maximum": 100, "default": 4},
            "smooth_factor": {**_UNIT, "default": 0.5},
            "quadriflow_faces": {**_INT, "minimum": 4},
            "preserve_materials": {**_BOOL, "default": True},
            "keep_originals": {**_BOOL, "default": False},
            "auto_uv": {**_BOOL, "default": False},
        },
        ("parts", "name"),
    ),
    "blinder_visual_hull": Operation(
        "reconstruct.visual_hull",
        "Create a mesh blockout by intersecting calibrated silhouettes. Each mask is white on black or "
        "alpha cut out. Supply 3x4 projection matrices mapping world XYZ to homogeneous top-left pixels "
        "with positive depth. Bounds are [min_xyz, max_xyz]. By default crops truncate geometry. "
        "For partial or noisy masks set consensus to count support separately from background and "
        "unseen voxels. Absolute scale is supplied. Surface nets round voxel edges.",
        {"name": _STRING, "views": {"type": "array", "minItems": 2, "items": _VIEW},
         "bounds": {"type": "array", "items": _vector(3), "minItems": 2, "maxItems": 2},
         "resolution": {"type": "integer", "minimum": 8, "maximum": 640, "default": 64,
                        "description": "Above 160 requires strict upright orthographic blocks; maximum 128M voxels."},
         "surface": {"type": "string", "enum": ["blocks", "nets"], "default": "blocks"},
         "consensus": {"type": "object", "additionalProperties": False, "required": ["min_support"],
                       "description": "2–128 views. Keep centers with at least min_support foreground votes "
                                      "and at most max_background in-frame contradictions. Cropped views abstain.",
                       "properties": {"min_support": {**_INT, "minimum": 2, "maximum": 128},
                                      "max_background": {**_INT, "minimum": 0, "maximum": 126, "default": 0}}}},
        ("name", "views", "bounds"),
    ),
    "blinder_check_frame_obstruction": Operation(
        "render.check_frame_obstruction",
        "Geometric pre-delivery check. Cast a grid of rays from each camera through the target's "
        "projected bounds and test the target's 8 world AABB corners against the frustum. Reports "
        "obstructed_fraction, blocking_objects, clipped_corners, and out_of_frame_corners per view. "
        "ok is true when the fraction is within max_obstructed_fraction (default 0.05) and every corner "
        "is inside the frustum. Defaults to front, side, and three-quarter. No Cycles render.",
        {
            "targets": _NAMES,
            "views": {"type": "array", "items": _OBSTRUCTION_VIEW, "minItems": 1},
            "camera": _STRING,
            "look_at": _vector(3),
            "distance": {"type": "number", "exclusiveMinimum": 0},
            "grid": {"type": "integer", "minimum": 1, "maximum": 64, "default": 8},
            "max_obstructed_fraction": {"type": "number", "minimum": 0, "maximum": 1, "default": 0.05},
            "resolution": {"type": "array", "items": {"type": "integer", "minimum": 4, "maximum": 4096},
                           "minItems": 2, "maxItems": 2},
            "lens": {"type": "number", "exclusiveMinimum": 0, "default": 50},
            "margin": {"type": "number", "exclusiveMinimum": 0, "default": 1.18},
            "evaluated": {"type": "boolean", "default": True},
        },
        (),
        read_only=True,
    ),
    "blinder_render_preview_arc": Operation(
        "render.render_preview_arc",
        "Orbit a temporary camera through an azimuth arc and write PNG frames plus an optional contact sheet. "
        "Does not move scene objects or keyframes. isolate=true hides renderable non-targets for the arc "
        "and restores every hide_render value afterward, including when a frame fails. "
        "start_deg and end_deg are inclusive. steps is the frame count. "
        + mode_catalog_sentence(),
        {
            "output_dir": _STRING,
            "targets": _NAMES,
            "start_deg": {"type": "number", "default": 0},
            "end_deg": {"type": "number", "default": 90},
            "steps": {"type": "integer", "minimum": 1, "maximum": 256, "default": 8},
            "elevation_deg": {"type": "number", "default": 15},
            "distance": {"type": "number", "exclusiveMinimum": 0},
            "look_at": _vector(3),
            "resolution": {"type": "array", "items": {"type": "integer", "minimum": 4, "maximum": 4096},
                           "minItems": 2, "maxItems": 2},
            "samples": {"type": "integer", "minimum": 1, "maximum": 4096, "default": 4},
            "lens": {"type": "number", "exclusiveMinimum": 0, "default": 50},
            "margin": {"type": "number", "exclusiveMinimum": 0, "default": 1.1},
            "isolate": {"type": "boolean", "default": False},
            "contact_sheet": {"type": "boolean", "default": True},
            "prefix": _STRING,
            "mode": _RENDER_MODE,
            "transparent": _BOOL,
            "auto_light": {"type": "boolean", "default": True},
            "device": _STRING,
            "use_denoising": _BOOL,
            **_ATTRIBUTE_PROPS,
        },
        ("output_dir",),
    ),
    "blinder_edit_video": Operation(
        "movie.edit",
        "Stitch an ordered list of video or still clips with the linked FFmpeg libraries. "
        "Each clip may set trim_start, trim_end or duration, transition (cut, crossfade, "
        "fade_black), mute_audio, and audio_volume. Still images need a duration. "
        "A clip path may also be a numbered image directory or filename pattern with fps. "
        "Optional width, height, fps, format, crf, and a master audio track list are mixed "
        "to 48 kHz stereo. overlay, pip, slate, and overlays composite onto the edit. "
        "Each overlay may set start, end, and duration. subtitles burn in or mux "
        "when the bundled FFmpeg supports it. encoder nvenc or videotoolbox is probed when requested; "
        "the current writer still encodes software libx264 and reports used=software. "
        "Returns output path, duration, frames, size, clip count, and audio probe fields.",
        {
            "clips": {"type": "array", "minItems": 1},
            "output_path": _STRING,
            "width": {"type": "integer", "minimum": 2},
            "height": {"type": "integer", "minimum": 2},
            "fps": {"type": "number", "exclusiveMinimum": 0},
            "format": {"type": "string", "enum": ["mp4", "mov", "webm"]},
            "crf": {"type": "number", "minimum": 0},
            "quality": {"type": "number", "minimum": 0},
            "audio": {},
            "overlay": {},
            "pip": {},
            "slate": {},
            "overlays": {"type": "array"},
            "subtitles": {},
            "encoder": {"type": "string", "enum": ["software", "nvenc", "videotoolbox", "libx264"]},
        },
        ("clips", "output_path"),
    ),
    "blinder_mux_audio": Operation(
        "movie.mux_audio",
        "Stream-copy the video track of an mp4 or mov and mux mixed AAC audio. "
        "audio is a path, a track dict, or a list of tracks. keep_existing_audio mixes "
        "the movie's current audio under the new tracks. Returns probe and the track summary.",
        {
            "video_path": _STRING,
            "output_path": _STRING,
            "audio": {},
            "keep_existing_audio": _BOOL,
        },
        ("video_path", "output_path", "audio"),
    ),
}
