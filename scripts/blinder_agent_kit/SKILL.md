---
name: blinder-3d-agent
description: >-
  Author, spatially validate, render, and export production USD/glTF assets with
  Blinder's declarative .blinder.json Scene IR. Use when creating or editing 3D
  scenes, PBR materials, Geometry Nodes, spatial layout, QA, or USD/glTF export
  through the Blinder MCP server (blinder -c mcp).
---

# Blinder 3D Agent

Blinder is a headless Blender 5.3 runtime. Persist editable scenes as plain-text **Scene IR** (`.blinder.json`). Exchange geometry as **OpenUSD** or **glTF 2.0**. Do not write `.blend` files.

Connect with `blinder -c mcp`. Read live IR from the resource `blinder://scene/ir` and presets from `blinder://materials/presets`.

## Workflow

1. **Author** with `blinder_compile_scene` (inline spec) or `blinder_load_scene` (path). Surgical edits go through `blinder_patch_scene` (`metadata`, `upsert_materials`, `remove_materials`, `upsert_objects`, `remove_objects`, `set_constraints`, `add_constraints`, `set_animation`, `set_rigs`, `set_exports`). Articulate hinges and robot links with `blinder_rig` or a Scene IR `rigs` entry.
2. **Save** the source of truth with `blinder_save_scene` to a `.blinder.json` path. Re-read it with `blinder_load_scene` or `blinder://scene/ir`.
3. **Shade** with `blinder_build_shader`: one curated preset or a `{nodes, links}` graph. Presets: `brushed_metal`, `wood`, `concrete`, `frosted_glass`, `ceramic`, `fabric`, `matte_plastic`, `emissive_neon`. Build modifiers and Geometry Nodes with `blinder_build_geometry_nodes`.
4. **Place** with `blinder_spatial_place` (`snap_to_ground`, `place_on_top`, `align`). Confirm with `blinder_spatial_check` (`has_intersections` false, `all_grounded_or_supported` true).
5. **Look** with `blinder_render_view` or `blinder_render_multiview`. Modes: `beauty`, `clay`, `face_orientation`, `uv_checker`, `wireframe`, `object_id`. Orbit a subject with `blinder_render_turntable` (`frames`, `elevation_deg`, `resolution`, `samples`, `mode`, `contact_sheet`, `sheet_columns`). Keyframe a spin first with `blinder_animate` (`action: "turntable"`, `axis`, `frames`, `mode: "object"|"camera"`) and set `use_scene_animation: true` on the render when you want those evaluated frames.
6. **Optimize** a heavy mesh with `blinder_optimize_mesh`. `cleanup` welds doubles and fixes outward normals. `decimate` hits `ratio` or `target_triangles` and keeps UVs. `remesh` rebuilds a watertight voxel surface. `lod_chain` writes LOD0..N (a ratio of 1.0 copies the source) and can bake tangent normals from LOD0 onto the lower LODs. `usd_lod` writes `#usda 1.0` layers plus `<name>_lods.usda` with `variantSets = "LOD"`. The same `optimize` block (`cleanup`, `decimate`, `remesh`) can live on a Scene IR object and runs during compile.
7. **Review** with `blinder_generate_report` (or `blinder -c report scene.blinder.json -o review.html --json`). One HTML file embeds the beauty contact sheet, diagnostic renders, turntable strip, QA findings, and Scene IR. It has no external images, scripts, or stylesheets.
8. **Gate** with `blinder_qa_validate` (`game_realtime`, `web_gltf`, `print_3d`, `film_vfx`, `raw_mesh`), then `blinder_export_asset(..., qa_strict=true)`.
9. **Compose** non-destructive USD with `blinder_usd_stage`: `inspect` reads a stage, `compose` writes a `#usda 1.0` sublayer wrapper, `variant_set` authors a VariantSet, `material_override` writes a UsdPreviewSurface lookdev layer. None of these replace the `.blinder.json` source.

`web_gltf` (the default gate for `gltf_glb`) errors when a material does not connect a Principled BSDF to the surface. Presets other than `emissive_neon` already do. For neon that must pass strict glTF export, put `Emission Color` / `Emission Strength` on a Principled BSDF graph. Keep the `emissive_neon` preset in the library for looks where that rule is only a warning (`game_realtime`).

## Scene IR

`schema_version` is `"1.0"`. Top-level keys: `name`, `units` (`"meters"`), `qa_preset`, `materials`, `objects`, `constraints`, `animation`, `rigs`, `exports`. Omit `animation` or `rigs` and they compile as empty lists.

Materials choose **exactly one** of `preset`, `pbr`, or `graph`. Preset overrides live in `params`. A `pbr` block accepts `base_color`, `metallic`, `roughness`, `emission`, `emission_strength`. A `graph` block is `{nodes, links}` with `"links": [["from.Socket", "to.Socket"]]`.

Object `kind`: `cube`, `uv_sphere`, `icosphere`, `cylinder`, `cone`, `plane`, `grid`, `empty`, `camera`, `light`, `mesh`, `import`, `generator`. Meshes need `verts` and `faces`. Dimensions go in `params` (`size`, `radius`, `depth`, `segments`, …). Use `location` / `rotation` (radians) / `scale`, `apply_scale: true` for non-uniform scale, `uv_project: "smart"`, `material`, `modifiers` (`{type, name, params, apply}`), `geometry_nodes` (`{name, group_name, spec, inputs, apply_modifier}`), and `optimize` (`{"cleanup": {}, "decimate": {"ratio": 0.5}, "remesh": {"voxel_size": 0.05}}`).

Constraints:

- `{"type": "snap_to_ground", "targets": ["A"], "ground_z": 0.0}`
- `{"type": "place_on_top", "target": "A", "support": "B", "offset": 0.0, "align_xy": "center"}`
- `{"type": "align", "targets": ["A", "B"], "axis": "X", "mode": "CENTER", "reference": "C"}` (`axis` `X|Y|Z`, `mode` `MIN|CENTER|MAX|DISTRIBUTE`)

Stack parts with constraints instead of hand-tuned Z. Flush contact is not an intersection. Leave a real gap when volumes would cross (wall corners, props on a slope).

`animation` is a list of clips. Removing an object drops keyframe clips that target it and drops that name from turntable `targets`. A turntable with no explicit `targets` is removed when no mesh-like objects remain.

- `{"type": "keyframes", "target": "Plinth", "interpolation": "LINEAR", "keyframes": [{"frame": 1, "location": [0, 0, 0]}, {"frame": 12, "rotation_degrees": [0, 0, 90]}], "frame_start": 1, "frame_end": 24}`
  `rotation` is radians. `rotation_degrees` is optional and must not appear on the same key as `rotation`. Interpolation is one of `CONSTANT`, `LINEAR`, `BEZIER`, `SINE`, `QUAD`, `CUBIC`, `QUART`, `QUINT`, `EXPO`, `CIRC`, `BACK`, `BOUNCE`, `ELASTIC`.
- `{"type": "turntable", "targets": ["Plinth"], "frames": 36, "start_frame": 1, "axis": "Z", "revolutions": 1.0, "mode": "object", "rig_name": "BlinderTurntableRig"}`
  `mode` is `object` (spin the root objects; children stay parented and are not keyed again) or `camera` (orbit a camera). Omit `targets` to use every mesh. `frames` is at least 1. The loop ends on `start_frame + frames - 1` so the 360° pose is not repeated.

Replace the whole list with `set_animation`.

`rigs` is a list of articulated armatures. Each rig has `name`, `bones` (`{name, head, tail, parent?, connected?, roll?, rotation_mode?, limits?}`), optional `location` / `rotation`, and `bindings`. A binding is `{mesh, bone, method}` with `method` `weights` (default, one vertex group plus an Armature modifier, glTF/USD skin) or `bone_parent`. Omit `bone` and set `method` to `envelope` or `nearest_bone` to skin every deform bone with distance weights. `poses` is `[{frame, poses: {Bone: {rotation_degrees: [x, y, z]}}}]`. `rotation_mode` defaults to `XYZ`. `limits` uses degree keys such as `use_limit_x`, `min_x_deg`, and `max_x_deg`. Replace the list with `set_rigs` (null clears it). Removing an object drops bindings that reference it.

### Minimal file

```json
{
  "schema_version": "1.0",
  "name": "MiniProp",
  "units": "meters",
  "qa_preset": "web_gltf",
  "materials": {
    "Oak": {"preset": "wood", "params": {"scale": 5.0}}
  },
  "objects": [
    {
      "name": "Plinth",
      "kind": "cube",
      "params": {"size": 0.4},
      "location": [0.0, 0.0, 1.0],
      "uv_project": "smart",
      "material": "Oak"
    }
  ],
  "constraints": [
    {"type": "snap_to_ground", "targets": ["Plinth"], "ground_z": 0.0}
  ]
}
```

## MCP tools

`blinder -c mcp` exposes these 57 tools:

`blinder_info`, `blinder_scene_summary`, `blinder_scene_inspect`, `blinder_inspect_mesh`, `blinder_inspect_scene`, `blinder_scene_reset`, `blinder_checkpoint_create`, `blinder_checkpoint_list`, `blinder_checkpoint_restore`, `blinder_render_probe`, `blinder_render_view`, `blinder_render_multiview`, `blinder_bake_pbr`, `blinder_bake_material` (`bake_material`, `bake_scene`, `inspect`), `blinder_qa_validate`, `blinder_generate_report`, `blinder_export_asset`, `blinder_introspect`, `blinder_spatial_check`, `blinder_spatial_raycast`, `blinder_spatial_place`, `blinder_build_shader`, `blinder_build_geometry_nodes`, `blinder_inspect_nodes`, `blinder_patch_nodes`, `blinder_import_asset` (SVG as a curve, or a mesh with `as_mesh`), `blinder_compile_scene`, `blinder_save_scene`, `blinder_load_scene`, `blinder_patch_scene`, `blinder_usd_stage` (`inspect`, `compose`, `variant_set`, `material_override`), `blinder_animate` (`set_keyframes`, `turntable`, `clear`), `blinder_render_turntable`, `blinder_setup_lighting` (`setup`, `clear`, `presets`), `blinder_generate_asset`, `blinder_scatter`, `blinder_optimize_mesh` (`cleanup`, `repair`, `decimate`, `remesh`, `lod_chain`, `usd_lod`), `blinder_uv` (`smart_project`, `unwrap`, `cube_project`, `cylinder_project`, `sphere_project`, `seams_from_islands`, `minimize_stretch`, `average_islands_scale`, `pack`, `texel_density`, `lightmap`), `blinder_boolean` (`DIFFERENCE`, `UNION`, `INTERSECT`; solvers `EXACT` and `FLOAT`), `blinder_rig` (`create`, `bind_rigid`, `bind_skinned`, `set_pose`, `reset_pose`, `inspect`), `blinder_run_python`, `blinder_set_normals` (`smooth`, `flat`, `angle`), `blinder_edit_mesh` (`extrude`, `inset`, `bevel`, `bridge`, `dissolve`, `delete`, `split`, `mirror`, `symmetrize`, `bisect`, `normalize`), `blinder_sample_paint` (reference photo to base color and flake coat), `blinder_wrap_surface` (`text` or `source`, `NEAREST_SURFACEPOINT` or `PROJECT`), `blinder_rigidbody_bake`, `blinder_cloth_drape` (`collider`, `cloth`, `frames`, `resolution`), `blinder_fracture` (`count`, `seed`), `blinder_collision` (`hull`, `box`, `sphere`, `capsule`, `coacd`), `blinder_shape_key` (`add`, `set`), `blinder_bake_geometry` (`curvature`, `thickness`, `position`), `blinder_make_texture` (`noise`, `voronoi`, `fbm`, `ridged`, `crystal`, `domain_warp`, `bricks`, `scratches`, `tiles`, `weave`; `normal` also writes the OpenGL height-to-normal map), `blinder_process_texture` (`height_to_normal`, `levels`, `orm`, `seamless`, `resize`), `blinder_reference`, `blinder_remesh` (`target_faces`, `preserve_sharp`, `seed`), `blinder_groom` (`count`, `length`, `seed`, `points`), `blinder_hair_cards` (`width`, `atlas_path`).

`bpy` does not exist; use `blinder` (`blinder.data`, `blinder.ops`, `blinder.create_mesh`). `blinder` is already in scope in `blinder_run_python`.

Before exporting a procedural material to glTF, USD, Unity, or Unreal, call `blinder_bake_material` (`action: "bake_material"` or `"bake_scene"`). It unwraps missing UVs, bakes base color / roughness / metallic / normal / AO, packs a glTF ORM texture, and assigns a portable image-backed Principled material. `action: "inspect"` reports whether a material is still procedural. `blinder_generate_report` writes one self-contained HTML review with embedded PNGs and escaped text.

## Starter templates

Shipped next to this skill in `templates/`:

| File | Preset | What it shows |
| --- | --- | --- |
| `studio_prop.blinder.json` | `game_realtime` | Ceramic and brushed-metal trophy lamp on a wood pedestal, custom glaze graph, bevel, snap / place / align |
| `architectural_room.blinder.json` | `web_gltf` | Sunlit alcove: concrete shell, wood plinth, ceramic frame, principled neon floor lamp |
| `hard_surface_console.blinder.json` | `game_realtime` | Beveled metal chassis, angled plastic deck, emissive screen, Geometry Nodes fin array |

Load with `blinder_load_scene`, check `blinder_spatial_check`, validate with the file's `qa_preset`, and export `profile: "gltf_glb"` with `qa_strict: true`.
