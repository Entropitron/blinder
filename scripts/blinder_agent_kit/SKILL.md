---
name: blinder-3d-agent
description: >-
  Author, measure, revise, and deliver glTF/USD assets with Blinder Scene IR.
  Use when an agent should connect with compact --no-python MCP discovery,
  optionally run trusted Python, revise a recipe, read reference uncertainty,
  call a provider, publish a verified package, or budget a world streaming path.
---

# Blinder 3D Agent

Blinder is a headless 3D production engine with its own API. One stdio process holds one live scene. Persist the editable source as plain-text Scene IR (`.blinder.json`). Deliver glTF, GLB, USD, USDA, USDC, USDZ, texture maps, and runtime JSON. Paths in tool arguments are on the server filesystem. There is no GUI and no `.blend` workflow.

Do not treat a frozen tool catalog as complete. In compact mode, discover an operation and read its `inputSchema` before calling it.

## Connect

Packaged configs and `print-mcp-config.sh` suggest:

```json
{
  "mcpServers": {
    "blinder": {
      "command": "/ABS/PATH/TO/blinder",
      "args": ["-c", "mcp", "--compact", "--no-python", "--default-timeout", "60", "--max-objects", "5000"]
    }
  }
}
```

`--default-timeout 60` is a per-request wall-clock limit in seconds. `--max-objects 5000` is a soft object budget. The server default for both is `0`, which disables that limit. `blinder -c mcp --help` lists the other limits.

Compact `--no-python` advertises two tools:

- `blinder_discover`. Omit `query` for `{"operations": ["blinder_...", ...]}`. A keyword `query` such as `"calibrate camera"` returns matching names mapped to descriptions clipped at 140 characters. An exact operation name returns that operation's tool definition, including `inputSchema` (`additionalProperties` is false). `blinder_run_python` is never in this index.
- `blinder_invoke` with `{"operation": "<name>", "arguments": {...}}`. Unknown argument names are rejected. It cannot run `blinder_run_python`.

Read the JSON text in the tool result. Omit `--compact` to advertise every operation schema directly. `--no-python` still hides `blinder_run_python`.

Live resources: `blinder://scene/ir`, `blinder://scene/summary`, `blinder://info`, `blinder://api/reference`, `blinder://export/profiles`, `blinder://materials/presets`, `blinder://lighting/presets`.

For a trusted agent, remove `--no-python` to allow arbitrary Python in the same process as the scene. In compact mode call `blinder_run_python` directly, not through `blinder_invoke`. Python can change files and the scene; an exception does not undo those edits. This is not a sandbox: use a dedicated workspace and trusted providers. BLINDER_NO_PYTHON set to 1, true, yes, or on disables Python even when the flag is omitted.

`blinder_run_python` takes `code`. Assign `result` to return JSON. `blinder` is already in scope (`blinder.data`, `blinder.ops`, `blinder.create_mesh`). `bpy` does not exist. A saved recipe is not a lossless archive of arbitrary Python edits, and revision hashes do not track those edits or external file bytes.

## Revise a recipe

`schema_version` is `"1.0"`. Discover `blinder_compile_scene`, `blinder_load_scene`, `blinder_patch_scene`, and `blinder_save_scene` for the current fields. Materials use exactly one of `preset`, `pbr`, or `graph`. Save with `blinder_save_scene` and keep external maps beside the file.

`blinder_revise_materials` replaces whole authored PBR definitions by material name. The value is a definition that contains `pbr`, such as the object returned by `blinder_generate_surface`. Preview first (`preview: true`), check `objects`, then apply with `preview: false` and `expected_revision` set to `before`. A stale hash is refused. Absolute texture paths. This does not rebuild geometry or animation.

`blinder_revise_motion` replaces complete existing transform tracks by object name and/or whole runtime component maps by stable ID. Keep the channel set and the scene frame range. Preview first. Applying a change requires `expected_revision` equal to `before`. The report lists moving descendants. It does not rebuild geometry or materials. Recompile to add tracks, change channels, or replace a rig.

`blinder_probe_pixels` maps top-left pixel coordinates to the nearest evaluated triangle, barycentric coordinates, active UV, material, runtime ID, and stored recipe pointers. Misses are null. It ignores opacity and instances. When a recipe is loaded, `revision` is the hash to pass as `expected_revision`.

## Reference input and uncertainty

These operations measure supplied views. They do not infer an unknown product design, controls, or finish. Discover each schema before calling it. Use undistorted images unless the operation says otherwise.

- `blinder_fit_board` recovers poses and one shared focal length from a measured flat XY board. Pass `resolution` `[width, height]` and 2–16 views, each with a unique `name`, `board_xy`, and matching top-left `pixels` (6–512 marks). Include oblique views. The lens is centered and pixels are square. Check `rejected_views`, each view's `rejected_indices`, and `sigma_focal_px`. Returned projections use board units.
- `blinder_triangulate_landmarks` recovers named points from 2–16 calibrated 3×4 projections (XYZ to homogeneous pixels, positive depth). Omit hidden points. Use 1–128 nonempty IDs. A `measurement` (`between` two IDs, `meters`, optional `sigma_meters`) estimates scale; without it `scale` is null and points stay in camera-system units. Inspect `unresolved`, per-view residuals, and `sigma_xyz`. Uncertainty assumes fixed cameras and independent pixel errors.
- `blinder_fit_profile` measures one upright `cylinder` or `cone` from 2–16 calibrated masks (white on black or an alpha cutout). Read maximum and median contour errors before copying `kind`, `location`, and `params` into a recipe.
- `blinder_calibrate_camera` fits one pinhole projection from at least six matching non-coplanar XYZ landmarks and top-left pixels. It returns reprojection error.
- `blinder_visual_hull` intersects calibrated silhouettes inside supplied `bounds` into a mesh blockout. Check `confidence.frame_coverage`. Cropped views truncate the hull; out-of-frame samples are not evidence of empty space. Silhouettes do not recover hidden concavities. Scale is the bounds you supply.
- `blinder_project_reference` fuses up to 16 calibrated images onto one active UV tile in `[0, 1]` and writes a new directory. It does not reassign materials. Other renderable meshes occlude. Overlapping UV texels are rejected. `coverage` is the fraction of mapped texels observed, not the fraction of the object's area. `paths.color` includes lighting unless every view has a registered `white_reference` (a white diffuse pass at the same exposure); that ratio estimates diffuse color, not specular or roughness. Inspect `paths.unseen`. Optional `candidates` (name, projection, pixel resolution, no image) are ranked by visible missing texels weighted by squared angle cosine. A best score of zero means the proposed poses do not see missing texels.

`blinder_compose_surface` can keep an authored fallback under a projected color layer. Projection alone does not change the scene.

## Produce an asset

`blinder_generate_surface` writes tileable PNGs and a Scene IR `pbr` block. Presets: `chipped_enamel`, `brushed_metal`, `wood`, `stone`, `woven`. `color` is linear RGB. Albedo files are sRGB; metallic, roughness, OpenGL normals, height, and local height occlusion are data. Pass the returned `pbr` to `blinder_revise_materials`.

`blinder_compose_surface` stacks up to 16 layers, bottom to top, at one square resolution. `blinder_downsample_surface` writes a lower tier from the six master files with `factor` 2, 4, or 8. Set `tileable` only when opposite edges already match.

`blinder_generate_style` writes a Godot 4 shader document (`files.document`) for profile `cel`, `toon`, `painterly`, or `ink`. Publishing can pass that document through `style_bakes` on `gltf_game`. The unlit GLB bakes bands at the base pose; it does not relight, add rim light, or add brush grain at runtime. `godot_material: true` also writes portable Godot 4 resources. `blinder_styles.gd` binds them when the delivery and `delivery.json` stay in the project. If a binding cannot be resolved the adapter returns −1 and the GLB remains usable on its own.

Discover geometry, UV, rig, glTF, and USD operations by keyword (`optimize`, `uv`, `rig`, `gltf`, `stage`, `finish`). `blinder_derive_gltf` writes a sibling and checks source hashes; keeping unknown extension bytes is not the same as evaluating them. `blinder_validate_stage` runs the installed OpenUSD validators on the composed stage. A USDZ publish can require those validators with `usd_checks`. A missing validator blocks delivery. `strict` also blocks warnings. That check does not certify player or Quick Look playback.

`blinder_plan_delivery` and publication check that requested features are present. They do not guarantee identical playback. Draw and residency figures are not GPU measurements.

Templates in `templates/`:

| File | `qa_preset` | Contents |
| --- | --- | --- |
| `studio_prop.blinder.json` | `game_realtime` | Ceramic and brushed-metal trophy lamp on a wood pedestal |
| `architectural_room.blinder.json` | `web_gltf` | Sunlit alcove: concrete shell, wood plinth, ceramic frame, floor lamp |
| `hard_surface_console.blinder.json` | `game_realtime` | Beveled metal chassis, angled plastic deck, emissive screen, fin array |

Load with `blinder_load_scene`, then `blinder_spatial_check`. `drafting_lamp.py`, `courier.py`, `quadruped.py`, and `sonde.py` print Scene IR recipes; they are host Python scripts, not MCP tools. Sonde's controls, trim, and finish are procedural. The images support measurements; they do not infer that design.

For a looping clip in Godot 4, call `blinder_events.gd`'s `bind(root, state, duration)` after `GLTFDocument.generate_scene(state)`. Pass a single `{time_seconds, action}` object or an array under `game:event` on the scene or a node. Check `issues` after binding. Advance with `play_delta(seconds)` for ordered crossings, including wraps. `seek(seconds)` emits nothing. Handle each action in game code; the adapter only decodes data.

## Providers

The host sets `BLINDER_PROVIDERS` to a registry file. Only the host chooses commands. The server does not select a vendor or supply credentials. A provider process inherits the host environment and filesystem access. It is not sandboxed, it does not receive the live scene, and it may send declared input files to an external service. Keep the registry and cache private.

`blinder_providers` lists tasks, output types, and parameter schemas. `blinder_submit_job` returns `job_id` and runs independently of the current scene. Poll `blinder_job_status` until `queued`, `running`, `completed`, `cancelled`, or `failed` settles. `blinder_cancel_job` only requests cancellation. On completion, join `directory` with each `result.artifacts[].path`. Protocol, offline `finish.py` / `mesh.py` / `motion.py` examples, and `replay.py` are in `providers/README.md`. Provenance hashes inputs, outputs, and the executable and script bytes. Declare model weights and other indirect inputs, or bump the provider version when they change.

## Verified delivery

1. `blinder_plan_delivery` with `profile` and any `required` features. It writes nothing. `blocked` must be empty before publishing.
2. `blinder_publish_asset` to a new `output_dir`, with the same profile and requirements. It runs strict QA, checks the written file, and writes a SHA-256 manifest. Provide UVs first. Publishing is local. A failed build does not replace a previous package. USD animation stays off unless `options.export_animation` is true. glTF clips use `options.export_animations`.
3. `blinder_verify_runtime` checks the asset SHA-256, stable IDs, and embedded components against the `.runtime.json` sidecar.

`delivery.json` records node indices or prim paths, per-file checksums, and losses the request accepted (for example a transmission fallback or a style bake). `blinder_analyze_realtime` can budget a written glTF before or after publish. Unknown or excessive requested costs block publication. `max_influences` counts nonzero weights, not padded slots.

Set `runtime.scene` and `runtime.nodes` in the recipe when the consumer needs stable IDs. Keep component keys namespaced (`game:socket`).

## World path budgets

`street.py --layout` prints Lumen Lane's placement list, storefront collision boxes and four load boxes. `street.py --recipe storefront` prints the shop recipe. Repeat for `planter`, `tree`, `sidewalk`, and `road`. Compile each, publish `gltf_game` and `usd_arkit` pairs, and pass the paths as `prototypes` keyed by those names. Use `transmission_fallback: {"Glass": 0.18}` for the game storefront and supply collision boxes only on that prototype.

`blinder_compile_world` builds a USD master and runtime cell JSON from paired Y-up metre GLB/USDZ prototypes and unique instance IDs. Partitioning uses each origin on the X/Z plane. `point_instancing: true` packs bounded static cells that have no collision boxes into a USD PointInstancer. Cells with `collision_boxes` stay individual placements. `previous_dir` reuses unchanged cell layers only when those layers still verify.

`blinder_query_payloads` plans one load box. `blinder_analyze_world_path` budgets an ordered route before loading. Each entry of `load_aabbs` is a minimum and maximum corner in Y-up metres, not a camera frustum (1–256 boxes):

```json
{
  "world_dir": "/work/plaza",
  "load_aabbs": [[[0, 0, 0], [8, 6, 8]], [[12, 0, 0], [20, 6, 8]]],
  "cache_scope": "cell",
  "batch_points": true,
  "budgets": {"max_draws": 6, "max_load_bytes": 1048576, "max_triangles": 20000}
}
```

Budget keys are `max_cells`, `max_instances`, `max_collision_boxes`, `max_draws`, `max_triangles`, `max_resident_bytes`, `max_staging_bytes`, and `max_load_bytes`. `steps` reports `load`, `unload`, `prior_sha256`, counts, draws, triangles, mipmapped texture bytes, and incoming bytes. `peak` is the worst value of each metric. `budget_errors` entries include the zero-based `step`, `budget`, `limit`, `actual`, and `code` (`over_budget` or `missing_metric`). A null cost fails a requested limit. `ok` is false when any budget error exists. Stale cells and missing or hash-mismatched GLBs raise and stop the analysis.

`cache_scope` defaults to `world`, which shares identical GLBs across resident cells. `cell` models independent imports, including `blinder_cell.gd`. Both evict unused assets after each step. `total_load_bytes` sums new cell JSON and GLBs, including a reload after eviction. The response `limitations` string states the rest: every resident placement is counted, batching assumes compatible point-cell prototypes, residency is mipmapped textures only, loading omits the index, USD, and protocol overhead, and there is no device timing.

For a bounded static world, replay `steps` in order with `blinder_cell.gd` `apply_delta(parent, directory, step, batch_points)` on a dedicated empty node. Use the same batching flag as the plan. The adapter checks `prior_sha256` against the current cell keys and stages incoming cells before unloading. It returns false without retiring the previous cells when that check or a load fails. `staging_bytes` includes outgoing and incoming textures during the handoff; `resident_bytes` counts textures after it. `load_cell` verifies cell and GLB hashes and returns null on a mismatch. Use it on a trusted, bounded static cell. Batching is for opaque static mesh hierarchies; if the adapter rejects another feature, load that cell without batching.
