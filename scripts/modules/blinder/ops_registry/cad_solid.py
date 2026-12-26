# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""B-Rep solid modeling, assembly, and STEP I/O tools."""

from __future__ import annotations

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
    "blinder_solid_create": Operation(
        "solid.create",
        "Create a named B-Rep solid in millimeters: box, cylinder, cone, sphere, torus, "
        "or a regular prism. Optional origin_mm and rotation_deg place the solid. "
        "material tags every face. tessellate true also writes a Scene IR mesh in meters.",
        {
            "name": _STRING,
            "kind": {"type": "string", "enum": ["box", "cylinder", "cone", "sphere", "torus", "prism"]},
            "size_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "radius2_mm": {"type": "number", "minimum": 0},
            "height_mm": {"type": "number", "exclusiveMinimum": 0},
            "major_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "minor_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "sides": {"type": "integer", "minimum": 3},
            "origin_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "rotation_deg": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "material": _STRING,
            "tessellate": _BOOL,
        },
        ("name", "kind"),
    ),
    "blinder_solid_tessellate": Operation(
        "solid.tessellate",
        "Tessellate a named B-Rep solid into a Blinder mesh. Coordinates convert from "
        "millimeters to meters. linear_deflection_mm and angular_deflection_deg control "
        "the mesh. Per-face material tags become material slots, and edges sharper than "
        "crease_angle_deg stay sharp. Returns vertex and triangle counts, face groups, "
        "the meter bounding box, and a watertight check.",
        {
            "name": _STRING,
            "linear_deflection_mm": {"type": "number", "exclusiveMinimum": 0},
            "angular_deflection_deg": {"type": "number", "exclusiveMinimum": 0},
            "mesh_name": _STRING,
            "crease_angle_deg": {"type": "number", "minimum": 0, "maximum": 180},
        },
        ("name",),
    ),
    "blinder_solid_inspect": Operation(
        "solid.inspect",
        "Inspect one named solid, or list every solid in the session store. Reports "
        "validity, volume in mm^3, area in mm^2, bounding box in mm, topology counts, "
        "an edge summary, and per-face and per-edge descriptors including type, size, "
        "centroid, normal or axis, dihedral angle, adjacent faces, and material tag.",
        {"name": _STRING},
        (),
        read_only=True,
    ),
    "blinder_solid_sketch": Operation(
        "solid.sketch",
        "Create, offset, import, inspect, or delete a named planar sketch in millimeters. "
        "action create builds a closed profile or a segment chain, with optional hole "
        "profiles, on XY, XZ, YZ, or a custom origin, normal, and x_dir. action offset "
        "moves the outline by distance_mm, positive outward, with arc or intersection joins. "
        "action from_svg reads an SVG file or SVG document through the existing SVG parser "
        "and keeps outer contours and holes. action inspect lists sketches or reports plane, "
        "wire count, hole count, area in mm^2, perimeter in mm, bounding box in mm, and validity. "
        "action delete removes one sketch. action constrain solves coincident, horizontal, "
        "vertical, and driving-distance constraints on named 2D points.",
        {
            "action": {"type": "string", "enum": ["create", "offset", "from_svg", "inspect", "delete", "constrain"]},
            "name": _STRING,
            "plane": {"anyOf": [{"type": "string", "enum": ["XY", "XZ", "YZ", "custom"]}, {"type": "object"}]},
            "origin_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "normal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "x_dir": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "profile": {"type": "object"},
            "segments": {"type": "array", "items": {"type": "object"}},
            "holes": {"type": "array", "items": {"type": "object"}},
            "distance_mm": {"type": "number"},
            "join": {"type": "string", "enum": ["arc", "intersection"]},
            "result_name": _STRING,
            "filepath": _STRING,
            "svg": _STRING,
            "scale": {"type": "number"},
            "fit_width_mm": {"type": "number", "exclusiveMinimum": 0},
            "points": {"anyOf": [{"type": "object"}, {"type": "array", "items": {"type": "object"}}]},
            "constraints": {"type": "array", "items": {"type": "object"}, "minItems": 1},
        },
        ("action",),
    ),
    "blinder_solid_feature": Operation(
        "solid.feature",
        "Build a named B-Rep solid in millimeters from sketches and solids. "
        "operation extrude pads a sketch along its plane normal or direction by distance_mm, "
        "with optional symmetric and draft_angle_deg. operation pocket cuts a sketch into target "
        "by depth_mm or through_all. operation revolve turns a sketch around axis_origin and "
        "axis_direction by angle_deg. operation loft skins sketches into a solid, with an optional "
        "ruled surface. operation sweep moves a profile along a spline, helix, or Archimedean spiral; "
        "mode is frenet, corrected_frenet, or fixed_binormal. operation shell hollows target by "
        "thickness_mm, negative inward, and can open top, bottom, or face indices. "
        "auto_tessellate also writes a Scene IR mesh in meters.",
        {
            "operation": {
                "type": "string",
                "enum": ["extrude", "pocket", "revolve", "loft", "sweep", "shell"],
            },
            "name": _STRING,
            "sketch": _STRING,
            "sketches": {"type": "array", "items": _STRING, "minItems": 2},
            "target": _STRING,
            "distance_mm": {"type": "number", "exclusiveMinimum": 0},
            "depth_mm": {"type": "number", "exclusiveMinimum": 0},
            "through_all": _BOOL,
            "symmetric": _BOOL,
            "draft_angle_deg": {"type": "number"},
            "direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "axis_origin": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "axis_direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "angle_deg": {"type": "number"},
            "ruled": _BOOL,
            "solid": _BOOL,
            "spine": {"type": "string", "enum": ["spline", "helix", "spiral"]},
            "points": {
                "type": "array",
                "items": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
                "minItems": 2,
            },
            "radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "pitch_mm": {"type": "number"},
            "turns": {"type": "number", "exclusiveMinimum": 0},
            "taper_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "inner_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "outer_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "plane": {"type": "string", "enum": ["XY", "XZ", "YZ"]},
            "origin_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "thickness_mm": {"type": "number"},
            "remove_faces": {
                "anyOf": [
                    {"type": "string", "enum": ["top", "bottom"]},
                    {
                        "type": "array",
                        "items": {
                            "anyOf": [
                                {"type": "integer", "minimum": 0},
                                {"type": "string", "enum": ["top", "bottom"]},
                            ]
                        },
                    },
                ]
            },
            "mode": {"type": "string", "enum": ["frenet", "corrected_frenet", "fixed_binormal"]},
            "binormal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "auto_tessellate": _BOOL,
        },
        ("operation",),
    ),
    "blinder_solid_boolean": Operation(
        "solid.boolean",
        "Combine named B-Rep solids in millimeters. operation union fuses, cut subtracts, "
        "and intersect keeps the overlap. tool names one solid, or tools names several for "
        "a multi-union, multi-cut, or multi-intersect. fuzzy_mm defaults to 0 for an exact "
        "boolean. simplify merges coplanar faces. The result is stored under output_name, "
        "or replaces name. keep_tools false removes the tool solids. auto_tessellate also "
        "writes a Scene IR mesh in meters.",
        {
            "operation": {"type": "string", "enum": ["union", "cut", "intersect"]},
            "name": _STRING,
            "tool": _STRING,
            "tools": {"type": "array", "items": _STRING, "minItems": 1},
            "output_name": _STRING,
            "fuzzy_mm": {"type": "number", "minimum": 0},
            "simplify": _BOOL,
            "keep_tools": _BOOL,
            "auto_tessellate": _BOOL,
        },
        ("operation", "name"),
    ),
    "blinder_solid_finish": Operation(
        "solid.finish",
        "Fillet or chamfer selected edges of a named solid in millimeters. operation fillet "
        "uses radius_mm. operation chamfer uses a symmetric distance_mm, asymmetric "
        "distance1_mm and distance2_mm, or distance_mm plus angle_deg for an anglage bevel. "
        "selector is all, top, bottom, vertical, horizontal, outer, inner, concave, convex, "
        "or indices. axis aims vertical and horizontal. face chooses the plane for outer and "
        "inner. min_length_mm, max_length_mm, and z_range_mm filter any selector. "
        "tolerance_mm defaults to 0.01. The result reports matched edge count, volume, face "
        "count, and validity. auto_tessellate also writes a Scene IR mesh in meters.",
        {
            "operation": {"type": "string", "enum": ["fillet", "chamfer"]},
            "name": _STRING,
            "output_name": _STRING,
            "selector": {
                "type": "string",
                "enum": [
                    "all",
                    "top",
                    "bottom",
                    "vertical",
                    "horizontal",
                    "outer",
                    "inner",
                    "concave",
                    "convex",
                    "indices",
                ],
            },
            "indices": {"type": "array", "items": {"type": "integer", "minimum": 0}, "minItems": 1},
            "radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "distance_mm": {"type": "number", "exclusiveMinimum": 0},
            "distance1_mm": {"type": "number", "exclusiveMinimum": 0},
            "distance2_mm": {"type": "number", "exclusiveMinimum": 0},
            "angle_deg": {"type": "number"},
            "axis": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "face": {"anyOf": [{"type": "string", "enum": ["top", "bottom"]}, {"type": "integer", "minimum": 0}]},
            "min_length_mm": {"type": "number", "minimum": 0},
            "max_length_mm": {"type": "number", "exclusiveMinimum": 0},
            "z_range_mm": {"type": "array", "items": {"type": "number"}, "minItems": 2, "maxItems": 2},
            "tolerance_mm": {"type": "number", "exclusiveMinimum": 0},
            "auto_tessellate": _BOOL,
        },
        ("operation", "name"),
    ),
    "blinder_solid_gear": Operation(
        "solid.gear",
        "Generate a named mechanical or watch gear in millimeters. kind involute builds a "
        "spur gear or pinion from teeth, module_mm, and thickness_mm. kind cycloidal builds "
        "a watch wheel with an epicycloidal addendum. kind escape_wheel builds a Swiss lever "
        "escape wheel. kind pallet_fork builds the matching pallet fork. Optional spokes cut "
        "a watch wheel. The result reports pitch, outer, and root radii, and for an involute "
        "gear the base radius, meshing center distance, and phase offset. auto_tessellate "
        "also writes a Scene IR mesh in meters.",
        {
            "kind": {"type": "string", "enum": ["involute", "cycloidal", "escape_wheel", "pallet_fork"]},
            "name": _STRING,
            "teeth": {"type": "integer", "minimum": 6},
            "module_mm": {"type": "number", "exclusiveMinimum": 0},
            "thickness_mm": {"type": "number", "exclusiveMinimum": 0},
            "pressure_angle_deg": {"type": "number"},
            "bore_radius_mm": {"type": "number", "minimum": 0},
            "spokes": {"type": "integer", "minimum": 2},
            "rim_width_mm": {"type": "number", "exclusiveMinimum": 0},
            "hub_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "backlash_mm": {"type": "number", "minimum": 0},
            "mate_teeth": {"type": "integer", "minimum": 6},
            "outer_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "center_to_escape_mm": {"type": "number", "exclusiveMinimum": 0},
            "length_mm": {"type": "number", "exclusiveMinimum": 0},
            "origin_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "rotation_deg": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "auto_tessellate": _BOOL,
        },
        ("kind", "name", "thickness_mm"),
    ),
    "blinder_solid_fastener": Operation(
        "solid.fastener",
        "Generate a named watch fastener, jewel, or ISO metric hex fastener in millimeters. "
        "kind slotted_screw builds a slotted screw with a flat or domed head. kind jewel_bearing "
        "builds a ruby jewel with a bore and oil sink. kind chaton builds a flanged setting ring. "
        "kind hex_bolt, hex_nut, and washer build simple ISO metric B-Rep fasteners without "
        "cosmetic threads. size accepts M3 through M10. auto_tessellate also writes a Scene IR "
        "mesh in meters.",
        {
            "kind": {
                "type": "string",
                "enum": ["slotted_screw", "jewel_bearing", "chaton", "hex_bolt", "hex_nut", "washer"],
            },
            "name": _STRING,
            "head_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "head_height_mm": {"type": "number", "exclusiveMinimum": 0},
            "shank_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "shank_length_mm": {"type": "number", "exclusiveMinimum": 0},
            "slot_width_mm": {"type": "number", "exclusiveMinimum": 0},
            "slot_depth_mm": {"type": "number", "exclusiveMinimum": 0},
            "head_chamfer_mm": {"type": "number", "minimum": 0},
            "head_style": {"type": "string", "enum": ["flat", "domed"]},
            "tip_chamfer_mm": {"type": "number", "minimum": 0},
            "outer_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "bore_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "inner_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "height_mm": {"type": "number", "exclusiveMinimum": 0},
            "oil_sink_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "oil_sink_depth_mm": {"type": "number", "exclusiveMinimum": 0},
            "flange_radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "flange_height_mm": {"type": "number", "exclusiveMinimum": 0},
            "size": {"type": "string", "enum": ["M3", "M4", "M5", "M6", "M8", "M10"]},
            "length_mm": {"type": "number", "exclusiveMinimum": 0},
            "across_flats_mm": {"type": "number", "exclusiveMinimum": 0},
            "diameter_mm": {"type": "number", "exclusiveMinimum": 0},
            "thickness_mm": {"type": "number", "exclusiveMinimum": 0},
            "inner_diameter_mm": {"type": "number", "exclusiveMinimum": 0},
            "outer_diameter_mm": {"type": "number", "exclusiveMinimum": 0},
            "origin_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "rotation_deg": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "auto_tessellate": _BOOL,
        },
        ("kind", "name"),
    ),
    "blinder_solid_pattern": Operation(
        "solid.pattern",
        "Replicate a named solid in millimeters. kind polar copies it around axis_origin and "
        "axis_direction by count over total_angle_deg. kind linear copies it along direction "
        "by spacing_mm, with an optional second grid direction. fuse true unions the copies "
        "into one solid. fuse false stores a compound and numbered solids. auto_tessellate "
        "also writes a Scene IR mesh in meters.",
        {
            "kind": {"type": "string", "enum": ["polar", "linear"]},
            "name": _STRING,
            "source": _STRING,
            "count": {"type": "integer", "minimum": 1},
            "axis_origin": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "axis_direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "total_angle_deg": {"type": "number"},
            "include_end": _BOOL,
            "direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "spacing_mm": {"type": "number", "exclusiveMinimum": 0},
            "direction2": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "spacing2_mm": {"type": "number", "exclusiveMinimum": 0},
            "count2": {"type": "integer", "minimum": 1},
            "fuse": _BOOL,
            "auto_tessellate": _BOOL,
        },
        ("kind", "name", "source", "count"),
    ),
    "blinder_solid_mate": Operation(
        "solid.mate",
        "Define a named datum on a solid, or mate one solid to another in millimeters. "
        "kind define stores an axis, plane, or shoulder. kind coaxial aligns a moving axis "
        "or shoulder to a target axis, with optional flip, axial_offset_mm, and spin_deg. "
        "kind flush seats a moving plane or shoulder on a target plane, anti-parallel by "
        "default, with optional flip and offset_mm. kind pitch_tangent places a gear so its "
        "pitch circle is tangent to a target gear at angle_deg, using pitch radii plus "
        "radial_clearance_mm and a tooth phase that meshes without penetration. The stored "
        "B-Rep and any tessellated mesh are updated, and the mate is recorded for assembly checks.",
        {
            "kind": {"type": "string", "enum": ["define", "coaxial", "flush", "pitch_tangent"]},
            "name": _STRING,
            "datum": _STRING,
            "datum_kind": {"type": "string", "enum": ["axis", "plane", "shoulder"]},
            "origin_mm": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "direction": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "normal": {"type": "array", "items": {"type": "number"}, "minItems": 3, "maxItems": 3},
            "radius_mm": {"type": "number", "exclusiveMinimum": 0},
            "target": _STRING,
            "moving_datum": _STRING,
            "target_datum": _STRING,
            "flip": _BOOL,
            "axial_offset_mm": {"type": "number"},
            "spin_deg": {"type": "number"},
            "offset_mm": {"type": "number"},
            "angle_deg": {"type": "number"},
            "radial_clearance_mm": {"type": "number"},
            "phase_offset_deg": {"type": "number"},
            "auto_tessellate": _BOOL,
        },
        ("kind", "name"),
    ),
    "blinder_assembly_check": Operation(
        "solid.assembly_check",
        "Check named solids, or every solid in the store, for B-Rep penetration and optional "
        "minimum clearance. Each pair reports minimum distance and overlap volume. Declared "
        "mates are checked against the current datums. ignore_pairs skips listed solid pairs.",
        {
            "names": {"type": "array", "items": _STRING, "minItems": 1},
            "ignore_pairs": {
                "type": "array",
                "items": {"type": "array", "items": _STRING, "minItems": 2, "maxItems": 2},
            },
            "contact_tolerance_mm": {"type": "number", "minimum": 0},
            "min_clearance_mm": {"type": "number", "minimum": 0},
        },
        (),
        read_only=True,
    ),
    "blinder_solid_export_step": Operation(
        "solid.export_step",
        "Export one named solid, a list of solids, or every stored solid to a STEP file in "
        "millimeters. schema defaults to AP214 and also accepts AP203 and AP242. CAF export "
        "writes part names and, when present, surface color and layer. CAF failure raises "
        "instead of dropping names. The result reports the path, exported names, solid count, "
        "and file size.",
        {
            "filepath": _STRING,
            "name": _STRING,
            "names": {"type": "array", "items": _STRING, "minItems": 1},
            "schema": {"type": "string", "enum": ["AP203", "AP214", "AP242"]},
        },
        ("filepath",),
    ),
    "blinder_solid_import_step": Operation(
        "solid.import_step",
        "Import a STEP file and store its solids in millimeters. Length units in the file are "
        "converted to millimeters. split_solids true, the default, registers each solid under "
        "its STEP part name or name_1, name_2. split_solids false stores the imported compound "
        "under name. auto_tessellate true, the default, also writes meter-scale meshes. The "
        "CAF import keeps part names and, when the file provides them, colors and layers. "
        "CAF failure raises instead of falling back to an unnamed control reader. The result "
        "reports imported names, solid count, total volume, bounding box, detected units, "
        "and validity warnings.",
        {
            "filepath": _STRING,
            "name": _STRING,
            "split_solids": _BOOL,
            "auto_tessellate": _BOOL,
            "linear_deflection_mm": {"type": "number", "exclusiveMinimum": 0},
            "angular_deflection_deg": {"type": "number", "exclusiveMinimum": 0},
        },
        ("filepath",),
    ),
    "blinder_solid_export_iges": Operation(
        "solid.export_iges",
        "Export one named solid, a list of solids, or every stored solid to an IGES file in "
        "millimeters. CAF export writes part names and, when present, color and layer.",
        {
            "filepath": _STRING,
            "name": _STRING,
            "names": {"type": "array", "items": _STRING, "minItems": 1},
        },
        ("filepath",),
    ),
    "blinder_solid_import_iges": Operation(
        "solid.import_iges",
        "Import an IGES file and store its solids in millimeters. CAF import keeps part names "
        "and, when present, colors and layers. split_solids and auto_tessellate match STEP import.",
        {
            "filepath": _STRING,
            "name": _STRING,
            "split_solids": _BOOL,
            "auto_tessellate": _BOOL,
            "linear_deflection_mm": {"type": "number", "exclusiveMinimum": 0},
            "angular_deflection_deg": {"type": "number", "exclusiveMinimum": 0},
        },
        ("filepath",),
    ),
    "blinder_solid_export_brep": Operation(
        "solid.export_brep",
        "Export stored solids to a native OCCT .brep file in millimeters. The format stores "
        "geometry only; names, colors, and layers are not written.",
        {
            "filepath": _STRING,
            "name": _STRING,
            "names": {"type": "array", "items": _STRING, "minItems": 1},
        },
        ("filepath",),
    ),
    "blinder_solid_import_brep": Operation(
        "solid.import_brep",
        "Import a native OCCT .brep file and store its solids in millimeters. BREP has no part "
        "names, so imported solids use name or the file stem.",
        {
            "filepath": _STRING,
            "name": _STRING,
            "split_solids": _BOOL,
            "auto_tessellate": _BOOL,
            "linear_deflection_mm": {"type": "number", "exclusiveMinimum": 0},
            "angular_deflection_deg": {"type": "number", "exclusiveMinimum": 0},
        },
        ("filepath",),
    ),
    "blinder_solid_drawing": Operation(
        "solid.drawing",
        "Write an SVG drawing of stored solids using OCCT hidden-line removal. views defaults "
        "to front, top, right, and iso. hidden_lines true draws occluded edges dashed.",
        {
            "filepath": _STRING,
            "name": _STRING,
            "names": {"type": "array", "items": _STRING, "minItems": 1},
            "views": {
                "type": "array",
                "items": {"type": "string", "enum": ["front", "top", "right", "iso"]},
                "minItems": 1,
            },
            "hidden_lines": _BOOL,
        },
        ("filepath",),
    ),
    "blinder_solid_bom": Operation(
        "solid.bom",
        "Build a bill of materials from stored solids. format json or csv. filepath writes the "
        "BOM to disk. Each row reports name, kind, quantity, volume, area, material tag, color, "
        "and layer.",
        {
            "names": {"type": "array", "items": _STRING, "minItems": 1},
            "filepath": _STRING,
            "format": {"type": "string", "enum": ["json", "csv"]},
        },
        (),
    ),
    "blinder_solid_explode": Operation(
        "solid.explode",
        "Offset assembly parts into an exploded view. Parts move along mate axes when a mate "
        "exists, otherwise along the vector from the assembly bounding-box center to the part "
        "center. keep_originals true stores copies under output_prefix. filepath writes a STEP.",
        {
            "names": {"type": "array", "items": _STRING, "minItems": 1},
            "distance_mm": {"type": "number", "minimum": 0},
            "factor": {"type": "number"},
            "output_prefix": _STRING,
            "filepath": _STRING,
            "keep_originals": _BOOL,
        },
        (),
    ),
}
