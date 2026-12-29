---
name: blinder-3d-agent
description: >-
  Author, measure, revise, and deliver glTF/USD assets with Blinder Scene IR.
  Use when an agent should connect with compact --no-python MCP discovery
  over stdio or Streamable HTTP, optionally limit tools with --profile /
  --strict-profile / --compact-schemas, run trusted Python, revise a
  Scene IR v1.1 recipe, compare scenes or renders, read reference
  uncertainty, call a provider, publish a verified package, or budget a
  world streaming path.
---

# Blinder 3D Agent

Blinder is a headless 3D production engine with its own API. One MCP process holds one live scene. Persist the editable source as plain-text Scene IR (`.blinder.json`). Deliver glTF, GLB, USD, USDA, USDC, USDZ, STEP, texture maps, and runtime JSON. Paths in tool arguments are on the server filesystem. There is no GUI and no `.blend` workflow. The live catalog is 274 MCP tools, including 212 production tools from `ops_registry/` and shared writers in `material_common.py`.

Do not treat a frozen tool catalog as complete. In compact mode, discover an operation and read its `inputSchema` before calling it.

## Verification

`tests/blinder/run_suite.py --tier smoke|fast|all` selects CI catalogs; `--include-all` runs every adjacent `*_test.py` and `benchmark_suite.py`. `--list` prints the selected paths. After packaging a relocatable archive, `python3 tests/blinder/verify_install.py dist/*-linux-x64.tar.gz` (or the macOS arm64 tarball) unpacks it on a clean host. Release measurements, hashes, and caveats live in `tests/blinder/RELEASE_GATES.md`.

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

- `blinder_discover`. Omit `query` for `{"operations": ["blinder_...", ...]}`. A keyword `query` such as `"calibrate camera"` returns matching names mapped to descriptions clipped at 140 characters. An exact operation name returns that operation's tool definition, including `inputSchema` (`additionalProperties` is false). Optional `profile` and `prefix` filters narrow the catalog. When the server is started with `--profile`, matches stay inside that profile; an exact name outside the profile is omitted, and `--strict-profile` marks that filtered result. `blinder_run_python` is never in this index.
- `blinder_invoke` with `{"operation": "<name>", "arguments": {...}}`. Unknown argument names are rejected. It cannot run `blinder_run_python`.

Read the JSON text in the tool result. Omit `--compact` to advertise every operation schema directly. `--no-python` still hides `blinder_run_python`.

`--profile` accepts `full`, `core`, `cad`, `character`, `lookdev`, `game`, `video`, or a comma-separated union and limits `tools/list`. `tools/call` still accepts any registered tool unless `--strict-profile` is set. `--compact-schemas` shortens listed descriptions and schemas. Search the full catalog with `blinder_discover_tools` by keyword, profile, or prefix; pass `include_schema` to retrieve a matched tool's `inputSchema`. The same settings can come from `BLINDER_MCP_PROFILE`, `BLINDER_MCP_STRICT_PROFILE`, and `BLINDER_MCP_COMPACT_SCHEMAS`.

Default transport is stdio. Streamable HTTP uses `blinder -c mcp --transport http --host 127.0.0.1 --port 8765 --auth-token ...`. POST JSON-RPC to `/mcp`. After `initialize`, send `Mcp-Session-Id`. When a token is set, send `Authorization: Bearer`. SSE progress notifications use `event: message` when the client accepts `text/event-stream` and the request includes a `progressToken`. Untrusted browser `Origin` values are rejected. A non-loopback `--host` needs `--auth-token` or `BLINDER_MCP_AUTH_TOKEN` unless `--allow-unauthenticated` is set. `--path` defaults to `/mcp`. `--port 0` asks the OS for an ephemeral port. Scene work stays on the main thread: poll `GET /jobs` or `blinder_session_jobs` while a heavy call runs, or send `Blinder-Async: 1` to receive a job id immediately. `blinder_run_pipeline` runs a step DAG with content-hashed caching and named checkpoint branching.

Live resources: `blinder://scene/ir`, `blinder://scene/summary`, `blinder://info`, `blinder://api/reference`, `blinder://export/profiles`, `blinder://materials/presets`, `blinder://lighting/presets`.

For a trusted agent, remove `--no-python` to allow arbitrary Python in the same process as the scene. In compact mode call `blinder_run_python` directly, not through `blinder_invoke`. Python can change files and the scene; an exception does not undo those edits. This is not a sandbox: use a dedicated workspace and trusted providers. BLINDER_NO_PYTHON set to 1, true, yes, or on disables Python even when the flag is omitted.

`blinder_run_python` takes `code`. Assign `result` to return JSON. `blinder` is already in scope (`blinder.data`, `blinder.ops`, `blinder.create_mesh`). Use `blinder`, not `bpy` (`bpy` does not exist). Convert `mathutils` values (`Vector`, `Matrix`, `Euler`, `Quaternion`) and `numpy` scalars or arrays to plain Python `float`, `int`, or `list` before assigning `result`, so JSON serialization succeeds. A saved recipe is not a lossless archive of arbitrary Python edits, and revision hashes do not track those edits or external file bytes.

## Revise a recipe

`schema_version` is `"1.0"` or `"1.1"`. Version `"1.0"` files still compile. Version `"1.1"` adds optional `lookdev` (color management, world, samples), `cameras[]` optics and DOF, `motion_blur`, CAD `solids` (`sketches`, `bodies`, `mates`, datums, and face tags), `metadata`, and `simulation`. Discover `blinder_compile_scene`, `blinder_load_scene`, `blinder_patch_scene`, and `blinder_save_scene` for the current fields. Patch keys include `set_lookdev`, `set_cameras`, `set_solids`, `set_scene_metadata`, `set_simulation`, and `set_motion_blur`. Materials use exactly one of `preset`, `pbr`, or `graph`. Save with `blinder_save_scene` and keep external maps beside the file.

`blinder_diff_scene` compares two Scene IR sources, or a saved document against the live scene. `blinder_visual_qa` scores a render against a reference with SSIM, edge alignment, silhouette IoU, RGB color distance, PSNR, and MAE. Optional `thresholds` (`min_ssim`, `min_edge_alignment`, `min_silhouette_iou`, `max_color_distance`) set `passed`. Optional `diff_output_path` writes a difference heatmap PNG.

`blinder_revise_materials` replaces whole authored PBR definitions by material name. The value is a definition that contains `pbr`, such as the object returned by `blinder_generate_surface`. Preview first (`preview: true`), check `objects`, then apply with `preview: false` and `expected_revision` set to `before`. A stale hash is refused. Absolute texture paths. This does not rebuild geometry or animation.

`blinder_bundle_recipe` writes a new directory with `scene.blinder.json`, `resources.json`, and content-addressed files under `resources/`. Pass `filepath`, a new `output_dir` and `expected_sha256` of the source file bytes. PBR images, UDIM tiles and HDRI paths become bundle-relative. Imports must be self-contained `.glb` files. Check `omissions` for removed exports. Graph image slots are refused. Move the whole directory and load `scene.blinder.json` to resume editing.

`blinder_revise_motion` replaces complete existing transform tracks by object name and/or whole runtime component maps by stable ID. Keep the channel set and the scene frame range. Preview first. Applying a change requires `expected_revision` equal to `before`. The report lists moving descendants. It does not rebuild geometry or materials. Recompile to add tracks, change channels, or replace a rig.

`blinder_probe_pixels` maps top-left pixel coordinates to the nearest evaluated triangle, barycentric coordinates, active UV, material, runtime ID, and stored recipe pointers. Misses are null. It ignores opacity and instances. When a recipe is loaded, `revision` is the hash to pass as `expected_revision`.

Keep each `hit.anchor` intact. Pass `anchors` and fractional `frames` to `blinder_track_anchors` to follow those points instead of raycasting the same pixels again. Add a fixed projection for visibility. Check every `samples[i].points[j].status`; `lost` and `ambiguous` require attention. Only scene + node runtime IDs can survive a restart. Do not reuse IDs for unrelated surfaces.

To protect a trajectory, pass `surface_lock` containing `anchors`, `frames`, `max_distance` (world units) and `max_normal_degrees` to **both** preview and apply of `blinder_revise_motion`. Inspect `surface_lock.ok` before applying. For another live, aligned mesh, pass the same fields directly to `blinder_transfer_anchors` with `target` and `bind_frame`. Save only `results` with `status:"ok"`. Include intermediate frames to catch sliding. Neither operation bounds errors between samples.

## Reference input and uncertainty

These operations measure supplied views. They do not infer an unknown product design, controls, or finish. Discover each schema before calling it. Use undistorted images unless the operation says otherwise.

- For each checkerboard image call `blinder_detect_board` with `image`, unique `name`, `grid` [columns, rows] of **inner intersections**, measured `square_size` and `corners`: four rough inner intersections in board order (0,0), (last,0), (last,last), (0,last). Keep this orientation across captures. Use top-left pixel coordinates with centers at half-integers. Aim within a third of a cell and leave ≥10 px between high-contrast grid lines. Inspect row-major `indices` and `rejected_indices`; pass `view` into the fit.
- Lens known? Call `blinder_pose_board` with one `view`, fixed `intrinsics`, and `distortion` only for raw marks. Inspect `warnings`, `radial_residual_rms_px`, `errors_px` and `rejected_indices` even at low inlier RMS. A weak pose or many discarded marks can hide bad calibration. `sigma_rotation_rad` and `sigma_translation` assume an exact lens and board, and noise `sigma_px`. Use `projection` on ideal images. Keep new views out of lens calibration when measuring generalization.
- `blinder_fit_board` recovers poses and one shared focal length from a measured flat XY board. Pass `resolution` `[width, height]` and 2–16 `views`, each with a unique `name`, `board_xy`, and matching `pixels` (6–512 marks). Use square pixels and include oblique views. Default: centered, undistorted. On raw marks set `estimate_distortion: true` for radial k1 and, if constrained, k2. For an off-center lens also set `estimate_principal_point: true` with ≥3 varied views. Inspect `rejected_views`, each view's `rejected_indices` (indices into its input), `sigma_focal_px`, and, for radial fits, `lens.k2_estimated`, `sigma_k1` and optional `sigma_k2` and `sigma_principal_px` under `lens`. Projections are ideal, in board units. Correct raw photos and masks before using these projections.
- `blinder_undistort_reference` takes fitted or known Brown-Conrady coefficients. Pass `image`, a new `output_dir`, `intrinsics` (`fx`, `fy`, `cx`, `cy`, optional `skew`) and `distortion` (`k1`, `k2`, `p1`, `p2`, `k3`; board fits set the last three to zero). It writes same-size `image.png` and `validity.png`. Color is premultiplied in linear light and stored as straight 8-bit sRGB. `categorical: true` uses the nearest pixel for a label or silhouette mask. Read `coverage` and `ideal_camera` (`distortion` is null; supplied coefficients are echoed on top-level `distortion`, `model` `"brown-conrady"`). Multiply `camera_matrix` by an extrinsic `[R|t]` for profile fit and projection. Folds, local scales outside 1/8 to 8, and HDR float images are rejected.
- `blinder_triangulate_landmarks` recovers named points from 2–16 calibrated 3×4 projections (XYZ to homogeneous pixels, positive depth). Omit hidden points. Use 1–128 nonempty IDs. A `measurement` (`between` two IDs, `meters`, optional `sigma_meters`) estimates scale; without it `scale` is null and points stay in camera-system units. Inspect `unresolved`, per-view residuals, and `sigma_xyz`. Uncertainty assumes fixed cameras and independent pixel errors.
- `blinder_fit_profile` measures one upright `cylinder` or `cone` from 2–16 calibrated masks (white on black or an alpha cutout). Read maximum and median contour errors before copying `kind`, `location`, and `params` into a recipe.
- `blinder_calibrate_camera` fits one pinhole projection from at least six matching non-coplanar XYZ landmarks and top-left pixels. It returns reprojection error.
- `blinder_match_plate_lighting` estimates HDRI yaw, key color, and strength from a plate's brightest region and applies them through `hdri_environment`. Optional `world`/`pixels` landmarks or a calibrated `projection` supply the camera basis. This is a practical brightest-region solve, not inverse rendering.
- Reserve test views before fitting. `blinder_extract_mask` thresholds an `image` of an object on a uniform backdrop into a new `output` PNG. Use `channel` (`luma`, `max` or `alpha`), `threshold` in 0–1, `invert` for dark objects, and equal `dilate_px` and `erode_px` to close small gaps. Check `touched_edges` and inspect the masks. For complex backgrounds supply masks from a segmentation provider instead.
- `blinder_visual_hull` takes `name`, calibrated `views` (each `mask` and `projection`), and `bounds` `[min_xyz,max_xyz]` in camera-system units. Default: every silhouette must support each voxel; cropped views truncate the hull. For example, with eight views use `"consensus":{"min_support":6,"max_background":1}` to require six foreground observations, ignoring crops but allowing just one background contradiction. Counts then describe each entire grid, not sequential removals. Inspect `confidence.frame_coverage`, `support_histogram` and `retained_with_contradictions`. Missing coverage or loose thresholds can inflate the hull. Scale is supplied; hidden concavities cannot be recovered.
- Use `surface:"nets"` for rounded features or default `"blocks"` for exact cell boundaries. Consensus and nets require `resolution` ≤160 on the longest axis. `inferred_volume` measures occupied cells. Check `blinder_inspect_mesh` for diagonal contacts, run `blinder_optimize_mesh` with `action:"decimate"` and a `target_triangles` budget, then `blinder_project_silhouette` with each reserved projection and `reference_path`. Score the reopened delivery, not just the source.
- If shadows make labels uncertain, call `blinder_compare_images` with `fit:false`, nominal masks as `reference_path` and `candidate_path`, and `reference_envelope:{"inner":"certain.png","outer":"possible.png"}`. The inner foreground must lie inside the nominal reference, which must lie inside the outer one. Report the nominal `metrics.silhouette_iou` alongside `metrics.silhouette_iou_bounds`. These extrema assume all unknown pixels can vary independently. They do not measure camera or 3D error.
- `blinder_project_reference` fuses up to 16 calibrated images onto one active UV tile in `[0, 1]` and writes a new directory. It does not reassign materials. Other renderable meshes occlude. Overlapping UV texels are rejected. `coverage` is the fraction of mapped texels observed, not the fraction of the object's area. `paths.color` includes lighting unless every view has a registered `white_reference` (a white diffuse pass at the same exposure); that ratio estimates diffuse color, not specular or roughness. Inspect `paths.unseen`. Optional `candidates` (name, projection, pixel resolution, no image) are ranked by visible missing texels weighted by squared angle cosine. A best score of zero means the proposed poses do not see missing texels.
- For non-tileable UV atlases, layer the projected image over a fallback in `blinder_compose_surface`. Use `paths.observed` for the layer mask and `paths.mapped` for `gutter.mask` with `gutter.radius_px` (1–32). This pads all six maps outside the footprint without painting over unseen parts of the surface. Leave room between UV islands.

`blinder_compose_surface` can keep an authored fallback under a projected color layer. Projection alone does not change the scene.

## Produce an asset

`blinder_generate_surface` writes tileable PNGs and a Scene IR `pbr` block. Presets: `chipped_enamel`, `brushed_metal`, `wood`, `stone`, `woven`, `pebbled_leather`. `color` is linear RGB. Albedo files are sRGB; metallic, roughness, OpenGL normals, height, and local height occlusion are data. Pass the returned `pbr` to `blinder_revise_materials`.

For measured matte swatches, `blinder_scan_surface` needs 4–16 registered square sRGB PNGs, a fixed orthographic camera and one calibrated distant white light per capture. Supply `span_m` (full crop width), `roughness` and `views` with `image`, unit `direction` towards the source (+X right, +Y up, +Z towards camera) and optional `intensity` (linear response of white at normal incidence). No ambient or tone mapping. Prefer eight or more lights. Inspect `coverage`, `observed` and `support_histogram`; retake missing regions and check a withheld light. The six-map result is not tileable. Height is integrated, AO approximate, metallic zero and roughness supplied.

For `pebbled_leather`, `span_mm` is the tile width in millimetres (default 40, at most 500). `pebble_mm` and `pore_mm` are millimetres at `scale` 1 (defaults 5 and 0.9). `scale` packs more pebbles and creases into that span. `grain` is `u` or `v`. Each pebble has one follicle pore. Creases and burnish come from the same height. Height is centred on 0.5 and one height unit is one millimetre. `wear` polishes high crowns. Fewer than two pebble cells, a pore wider than 0.45 of the spacing, or fewer than three texels per pebble or crease is refused. The default normal strength follows the span; an explicit `normal_strength` is kept.

`blinder_compose_surface` stacks up to 16 layers, bottom to top, at one square resolution. `blinder_downsample_surface` writes a lower tier from the six master files with `factor` 2, 4, or 8. Set `tileable` only when opposite edges already match.

For measured relief, compose with a base `height` (0.5 is neutral) and both `height_scale` and `span_m` in metres instead of `normal_strength`. When downsampling, pass the source `pbr.height_scale` as `height_scale`; pebbled leather uses 0.001. The Scene IR scale sets the world-space displacement node, not the rendering method. `blinder_bind_usd_finish` converts this scale to stage units unless you override it with top-level `height_scale` in stage units. Core glTF uses the normal map, not displacement.

`blinder_generate_style` writes a Godot 4 shader document (`files.document`) for profile `cel`, `toon`, `painterly`, or `ink`. Publishing can pass that document through `style_bakes` on `gltf_game`. The unlit GLB bakes bands at the base pose; it does not relight, add rim light, or add brush grain at runtime. `godot_material: true` also writes portable Godot 4 resources. `blinder_styles.gd` binds them when the delivery and `delivery.json` stay in the project. If a binding cannot be resolved the adapter returns −1 and the GLB remains usable on its own.

For Sable, load `courier.py`'s recipe. Run `python3 courier.py --styles /work/ramps` and pass each named value to `blinder_generate_style`. Build `style_bakes` under those same seven names. For each value set `style_path` to that response's `files.document`, `light_local` to `[-0.6,0.75,-0.65]` in glTF mesh coordinates and `godot_material` to `true`. On Wool, Leather, Poppy and Paper add `outline: {"width_px":1.8,"color":[0.075,0.063,0.129]}`. Publish with `batch_rigid: true` and Walk (1–25) and Wave (25–49) clips. Outlines use a second back-face pass per selected surface outside the GLB draw budget. Split normals and open surfaces can interrupt strokes.

After Godot imports the project, use `apply(model, "res://courier", true)` to check the packaged source hashes against the trusted manifest and install all eight surface overrides. Use the model loaded from that GLB; the adapter matches source material names, not geometry. Use two arguments when exports remap sources, and verify the package before importing. Call `restore(model)` before changing deliveries. It removes only installed overrides still in place. Keep each revision in its own directory to avoid stale imported resources.

`blinder.duplicate` and `Object.copy()` keep the source action by default. A keyed `hide_render` (or any other keyed property) is written again when the frame changes, so a later `dup.hide_render = True` does not stick. Pass `animation="clear"` to `blinder.duplicate` when the copy should drop that action. There is no MCP duplicate tool; object copies go through the Python API.

Discover geometry, UV, rig, glTF, and USD operations by keyword (`optimize`, `uv`, `rig`, `gltf`, `stage`, `finish`). `blinder_derive_gltf` writes a sibling and checks source hashes; keeping unknown extension bytes is not the same as evaluating them. Use `variants: [{"name":"Patina","bindings":[{"mesh":0,"primitive":1,"material":3}]}]` for selectable finishes on existing slots. In a separate derivation use `variant: "Patina"` to replace mapped defaults.

CAD solids are millimeter B-Rep bodies on `nanocct`. Discover `blinder_solid_sketch` (`constrain` solves named 2D points), `blinder_solid_feature`, `blinder_solid_boolean`, `blinder_solid_finish`, `blinder_solid_fastener`, `blinder_solid_mate`, `blinder_assembly_check`, `blinder_solid_export_step`, `blinder_solid_import_step`, `blinder_solid_export_iges`, `blinder_solid_import_iges`, `blinder_solid_export_brep`, `blinder_solid_import_brep`, `blinder_solid_drawing`, `blinder_solid_bom`, and `blinder_solid_explode`. Tessellate a stored solid before mesh QA. Scene IR v1.1 can persist those sketches, bodies, datums, face tags, and mates in `solids`.

`blinder_cloth_sim` runs a vectorized XPBD cloth solver with pins, wind, and capsule collision, then writes a USD point cache, glTF morphs, and a VAT. `blinder_fluid_domain`, `blinder_fluid_flow`, `blinder_fluid_effector`, and `blinder_fluid_bake` set up and bake a Mantaflow liquid or gas simulation. Liquid exports a mesh sequence to USD and GLB. Gas exports OpenVDB grids to USD volumes. `blinder_sweep` expands `grid`, `random`, `lhs`, or `sobol` designs through the provider pool. `blinder_contact_sheet` accepts `turntable` views and `heatmap` shading (`displacement`, `curvature`, or `attribute`). `blinder_sculpt` symmetry accepts `radial`, `tiled`, and `combo`; `mirror_copy` copies one side of a mirror plane, and `break_symmetry` applies a seeded offset.

`blinder_uv_metric` unwraps dense meshes with one world-space island per face, or normalizes existing UV islands, so every listed object matches one texels-per-metre density. `blinder_uv_tube` unwraps a tube or face region along a centerline with a rotation-minimizing frame; `seam` names the seam side. Nested shells follow the outer shell, a folded lip is cut at the turnaround, and a branch or a region that is not tube-like is an error. Default U is angle times the station radius and default V is arc length, both in world metres at metric density; U is centered on zero, with angle zero on the seam side. Optional `pattern_repeat` is a world-metre length, off by default; when set, U is in repeats, centered on zero, and spans one whole number of repeats from the median circumference so a tiled pattern meets at the seam, V is arc length divided by `pattern_repeat` so one UV unit is one repeat, and density varies with taper. When the option is off, V stays arc length at metric density. `blinder_uv_region` splits a mesh into body, spout, handle, and lid, fits the revolution axis from the body (the axis need not pass through the origin), and matches density with the metric normalize path. A handle meets the body at both ends and a spout at one; taper is measured along the centerline, and faces that still match the body profile stay in the body. `blinder_uv_qa` renders a UV checker from hero, front, back, top, low 3/4, and side through `blinder_contact_sheet` and reports per-region stretch, angle distortion, and density. `blinder_uv` `pack.tiles` is a count or `{udim: [1001, ...]}` and packs islands across those UDIM tiles; omit it to keep the unit-square pack. `blinder_bake` writes `<UDIM>` maps when UVs leave tile 1001 and can attach a coverage heatmap. `blinder_mesh_repair` `fill_holes` accepts `curvature_aware`, and `fix_self_intersections` accepts `remove_and_fill` or `voxel_resolve`. `blinder_retopo` can run Weft v6.2 through the packaged ONNX runtime; `sharp_edges: true` writes crease edges, `lod_mode: "quad"` keeps quads on later LODs, and `BLINDER_WEFT_ONNX_THREADS` / `BLINDER_WEFT_RASTER_THREADS` set thread counts. Characters use `blinder_gnm_head` (pass `variant: "body"` to create a GNM Body v4), `blinder_gnm_attach_body` to stitch an existing face armature onto a body armature (it loads no weights), and the groom tools. An `actionmesh_v2` provider job imports the animated mesh on the first completed status unless the request opts out. UniMate, Kimodo, EMAGE, and MoCapAnything jobs retarget onto `parameters.target`. SkinTokens binds `parameters.mesh`. Audio2Face bakes `curves.json` onto `parameters.target`. `blinder_motion_loop` seals a clip, and `blinder_motion_layer` combines locomotion with an overlay.

Beauty renders accept `color_management`, `bloom`, and `aovs`. Write camera moves with `blinder_render_video`, cut clips with native FFmpeg `blinder_edit_video`, and mux a soundtrack with `blinder_mux_audio`. `blinder_generate_image` calls a host image generator when `BLINDER_IMAGE_GEN_URL` or `BLINDER_IMAGE_GEN_CMD` is set.

`add_animation` can also target an existing perspective `yfov` (`/cameras/i/perspective/yfov`, radians in `(0, pi)`) and an existing punctual-light linear RGB `color` (three components in `[0, 1]`) or nonnegative `intensity` (`/extensions/KHR_lights_punctual/lights/i/color` or `.../intensity`). Use the camera or light index, not the node index. Scalar keys are one-element vectors. `blinder_sample_gltf` returns those pointer paths with the other channels.

For a moving contact, call `blinder_sample_gltf_vertices` with `filepath`, mesh **node** index, `primitive` (default 0), `vertices` (POSITION row indices, not triangle offsets), `seconds` and optional `animation` index. Omit animation for static defaults. Supply `instance` for a GPU instance. Read `positions[time][vertex]` in glTF world metres (Y up), including morph and joint motion. Request at most 16,384 vertex-time pairs. This neither imports a scene nor needs arbitrary Python.

`blinder_create_stage` supports linear `BasisCurves` or `curve_type: "cubic"` with `basis` `bezier`, `bspline` or `catmullRom`. Split `points` by `curve_vertex_counts`. Use `widths_interpolation: "varying"` for segment boundaries. Pass `filepath`, `prim_path`, `curve_index`, optional `time_code` and up to 1,024 normalized `parameters` to `blinder_sample_usd_curve`. Intervals follow segments, not arc length. Points and tangents are in stage world space; widths are local diameters.

For fixed-count `Mesh`, `Points` or `BasisCurves` motion keep default `points` and add ordered `point_samples` entries `{"time":1,"value":[[0,1,2],[1,2,3]]}` matching the point count. Omit explicit mesh normals. Blinder samples the local extent with the positions.

To stream a self-contained animated layer with one default root, call `blinder_build_usd_clips` with `filepath`, a fresh `output_dir` and optional `samples_per_clip` (24 distinct time intervals by default). Move the whole directory and open `stage.usda`. Use `blinder_sample_usd_attributes` with `filepath`, absolute `paths` such as `["/Shot/Spray.points"]`, and `time_codes` for targeted seeks. Full timeline inspection can load every segment. Validate the moved stage separately.

To deliver a composed USD stage as one file, use `blinder_package_usdz` with `filepath` (USD, USDA or USDC), a fresh `output_dir` and `project_root` covering all dependencies (defaults to the input's directory). It writes `asset.usdz` and returns its SHA-256. A verified source runtime sidecar is rebound to the archive. Omit `profile` for generic USDZ. Pass `profile: "realitykit"` to enforce Apple RealityKit, Quick Look, and visionOS shader, texture, skinning, and archive checks, then recheck the directory with `blinder_verify_delivery` and the same profile. Use trusted inputs: OpenUSD resolves files before checking what can be included.

To play a smooth USD mesh point cache in a glTF engine, call `blinder_compile_usd_morph` with `filepath`, `prim_path` and a new `.glb` `output_path`. Set `max_targets` to the player's limit (default 8), `max_error_m` and `max_normal_degrees`. Check `weight_range` for unclamped playback and `max_active_targets` for simultaneous nonzero weights, including between keys. Some players allocate slots for every target. Don't raise the cap after a failed fit without testing the engine. Six-map finishes require `allow_displacement_loss: true` to omit displacement. Keep the original stage.

`blinder_validate_stage` runs the installed OpenUSD validators on the composed stage. A USDZ publish can require those validators with `usd_checks`. A missing validator blocks delivery. `strict` also blocks warnings. That check does not certify player or Quick Look playback.

`blinder_plan_delivery` and publication check that requested features are present. They do not guarantee identical playback. Draw and residency figures are not GPU measurements.

Templates in `templates/`:

| File | `qa_preset` | Contents |
| --- | --- | --- |
| `studio_prop.blinder.json` | `game_realtime` | Ceramic and brushed-metal trophy lamp on a wood pedestal |
| `architectural_room.blinder.json` | `web_gltf` | Sunlit alcove: concrete shell, wood plinth, ceramic frame, floor lamp |
| `hard_surface_console.blinder.json` | `game_realtime` | Beveled metal chassis, angled plastic deck, emissive screen, fin array |
| `cad_bracket_lookdev.blinder.json` | `game_realtime` | Scene IR v1.1 mounting bracket: sketch, holes, extrude, fillet, studio lookdev, DOF camera |
| `product_turntable_v1_1.blinder.json` | `game_realtime` | Scene IR v1.1 hero product: ceramic body, metal cap, wood plinth, lookdev, DOF camera |

Load with `blinder_load_scene`, then `blinder_spatial_check`. `drafting_lamp.py`, `courier.py`, `quadruped.py`, and `sonde.py` print Scene IR recipes; they are host Python scripts, not MCP tools. Sonde's controls, trim, and finish are procedural. The images support measurements; they do not infer that design.

For a mobile courier, load the unmodified recipe, then pass the JSON from
`python3 courier.py --lod-request /work/sable.blinder.json /work/mobile.blinder.json`
to `blinder_derive_rigid_lod`. Use a new sibling file. Sample 1–10 frames
including expression peaks. Pin contact vertices with `protect`; sparse
morph deltas follow surviving vertices. Optional `max_deviation` samples
local surface distances, not world-space drift. Inspect `target_met` per
part and check the whole asset's budget separately. Load the output before
publishing, then replay both clips and verify the soles and sockets.
For a skinned mesh use `blinder_derive_pose_lod` instead.

For a looping clip in Godot 4, call `blinder_events.gd`'s `bind(root, state, duration)` after `GLTFDocument.generate_scene(state)`. Pass a single `{time_seconds, action}` object or an array under `game:event` on the scene or a node. Check `issues` after binding. Advance with `play_delta(seconds)` for ordered crossings, including wraps. `seek(seconds)` emits nothing. Handle each action in game code; the adapter only decodes data.

## Providers

The host may set `BLINDER_PROVIDERS` to a registry file. When that variable is unset, Blinder discovers adapters under `scripts/blinder_agent_kit/providers/` and packaged `agent-kit/providers`. `BLINDER_PROVIDERS` still overrides or adds providers. Only the host chooses commands. The server does not select a vendor or supply credentials. A provider process inherits the host environment and filesystem access. It is not sandboxed, it does not receive the live scene, and it may send declared input files to an external service. Keep the registry and cache private.

`blinder_generate_image` calls a host image or texture generator. Set `BLINDER_IMAGE_GEN_URL` to an OpenAI-compatible `/v1/images/generations` endpoint or a local JSON endpoint, or set `BLINDER_IMAGE_GEN_CMD` to a local CLI. Pass `prompt`, and optionally `negative_prompt`, `width`, `height`, `seed`, `tileable`, `reference_image`, and `output_path`. `load_image`, `material`, and `object` attach the written image to the current scene. An unconfigured, timed-out, or failed generator returns `ok: false` with `code` and `error`. The same adapter can be registered as provider `image_gen`.

A `pbr_maps` job takes one reference or albedo image and writes `base_color`, `normal`, `roughness`, `metallic`, and optional `ao` or `height` maps from `BLINDER_PBR_MAPS_URL` or stub mode. Submit it with `blinder_submit_job`. The first completed `blinder_job_status` builds a Principled BSDF material unless `import_material` is false, and `assign_to` assigns that material to a mesh.

`blinder_providers` lists tasks, output types, and parameter schemas. `blinder_provider_doctor` reports adapter path, stub versus real, missing weights or paths, GPU lease state, and `install_error`. It does not download weights. `blinder_submit_job` returns `job_id` and runs independently of the current scene. Poll `blinder_job_status` until `queued`, `running`, `completed`, `cancelled`, or `failed` settles. A running Direct3D-V3 job includes `fraction` from 0 to 1 and `stage` (`starting`, `vecshape`, `enhance`, `sampling-512`, `sampling-1024`, `sampling-1536`, or `export`). Sampling stages also include `step` and `steps`. A completed job's metadata includes `timing.stages` (seconds), `peak_vram_mib` when nvidia-smi reported memory, `stage_metrics.simplified` for the written mesh, and `stage_metrics.marching_cubes_triangles` for the pre-simplify face count. `blinder_cancel_job` only requests cancellation. On completion, join `directory` with each `result.artifacts[].path`, or read `absolute_path`. Direct3D-V3 `output_path` copies the mesh out of the provider cache, and `import_mesh: true` imports it on the first completed status. `coarse_seed` varies only the VecShape coarse mesh. Omitting it keeps the single `seed` for VecShape, Qwen, and Direct3D. `enhance_strength` from 0 to 1 blends the Qwen image toward the original. 1 is the current full enhance, and 0 skips Qwen the same way `no_enhance` does. Protocol, offline `finish.py` / `mesh.py` / `motion.py` examples, and `replay.py` are in `providers/README.md`. Provenance hashes inputs, outputs, and the executable and script bytes. Declare model weights and other indirect inputs, or bump the provider version when they change.

## Verified delivery

1. `blinder_plan_delivery` with `profile` and any `required` features. It writes nothing. `blocked` must be empty before publishing.
2. `blinder_publish_asset` to a new `output_dir`, with the same profile and requirements. It runs strict QA, checks the written file, and writes a SHA-256 manifest. Provide UVs first. Publishing is local. A failed build does not replace a previous package. USD animation stays off unless `options.export_animation` is true. glTF clips use `options.export_animations`.
3. `blinder_verify_runtime` checks the asset SHA-256, stable IDs, and embedded components against the `.runtime.json` sidecar.
4. Keep the publisher's `manifest_sha256` separately. After a move, pass it as `expected_manifest_sha256` to `blinder_verify_delivery` with the new `output_dir`. A mismatch stops before the asset opens. Require `ok` and inspect `errors`, `files`, `features`, `clips` and `runtime` on failure. For glTF only, pass `budgets` to recheck equal or tighter limits. Optional `profile` values are `realitykit`, `webgl`, `unreal`, `unity`, and `print3d`. Use trusted packages. Verification does not authenticate the sender or isolate USD resolution.

`delivery.json` records node indices or prim paths, per-file checksums, and losses the request accepted (for example a transmission fallback or a style bake). `blinder_analyze_realtime` can budget a written glTF before or after publish. Unknown or excessive requested costs block publication. `max_influences` counts nonzero weights, not padded slots.

Set `runtime.scene` and `runtime.nodes` in the recipe when the consumer needs stable IDs. Keep component keys namespaced (`game:socket`).

## World path budgets

Run Godot scripts with `--path` set to a directory containing `project.godot`. Without a project Godot 4.8 can leave editor-only importer meshes in the loaded scene.

`street.py --layout` prints Lumen Lane's placement list, storefront collision boxes and four load boxes. `street.py --recipe storefront` prints the shop recipe. Repeat for `planter`, `tree`, `sidewalk`, and `road`. Compile each, publish `gltf_game` and `usd_arkit` pairs, and pass the paths as `prototypes` keyed by those names. Use `transmission_fallback: {"Glass": 0.18}` for the game storefront and supply collision boxes only on that prototype.

Keep moving actors separate. Publish `van.py` as `gltf_game` with `batch_rigid: true` and `clips: [{"name":"Roll","frame_start":1,"frame_end":25}]`. Preview `blinder_compile_actors` with `world_dir`, `horizon_s: 4`, `prototypes: [{"id":"van","clip":"Roll","size":[1.6,2.1,3.6],"glb":"/work/van/asset.glb"}]` and `instances: [{"id":"parcel.east","prototype":"van","position":[3.8,0.08,7.6],"yaw_degrees":-90}]`. Give each actor a unique ID and bottom-center position. Set `phase` in cycles and `speed` as a playback multiplier. The GLB needs a closed pose loop and `game:locomotion` stride. Check `first_hit`, budget estimates and missing static boxes. Only straight, level proxy motion up to the horizon is checked. Repeat with a fresh `output_dir`, require `published`, retain `manifest_sha256` and move the entire directory. In Godot use `blinder_actors.gd` to `mount(parent, directory)` and `seek(seconds)` independently of the static cell loader.

For a walk-in ground floor use `street.py --recipe storefront --entrance open`, `street.py --recipe interior` and `street.py --layout --furnish shop.0`. Publish both recipes as above. Use layout `collision_boxes` on the storefront (including floor and window display) and `interior_boxes` on the separate `interior` prototype. All three shops share the open shell; only the selected one receives furniture. Keep placement ID and position fixed when replacing the interior. Pass `previous_dir` on the next compile to reuse unaffected cells.

For distant static foliage, compile the tree by itself and call `blinder_bake_impostor` with `target: "Shell"`, a fresh `output_dir`, 4–16 `views` around +Z (0° from −Y), 16–128 px `resolution`, 1–8 px `padding`, 1–4 `samples` and optionally up to two non-tile `holdout_azimuths`. Save both SHA-256 values separately. In Godot, call `blinder_impostor.gd`'s `load_card(directory, manifest_digest, atlas_digest)`, not the internal `receipt`. Parent the returned node and pass `apply_view(card, parent.to_local(camera.global_position))` whenever the viewer moves. Use unlit, ground-level, far views only. The sun is baked in. Compare silhouettes against the holdouts before choosing switch distances. This adapter does not replace geometry in streamed cells automatically.

To match a fixed engine light, render one straight-alpha 8-bit RGBA sRGB PNG per original manifest view with identical orthographic framing and axes. Pass `source_dir`, `manifest_digest`, a new `output_dir` and `captures` (`azimuth_deg`, `filepath`, `sha256`) to `blinder_repack_impostor`. Reject low `silhouette_iou`, retain both new digests and test the switch against the live mesh at unseen angles. This still bakes lighting.

`blinder_compile_world` builds a USD master and runtime cell JSON from paired Y-up metre GLB/USDZ prototypes and unique instance IDs. Partitioning uses each origin on the X/Z plane. `point_instancing: true` packs bounded static cells that have no collision boxes into a USD PointInstancer. Cells with `collision_boxes` stay individual placements. `previous_dir` reuses unchanged cell layers only when those layers still verify.

To check a doorway, call `blinder_check_world_clearance` with `world_dir`, `size: [0.6,1.8,0.4]` (full XYZ dimensions) and `feet: [[2,0.26,1],[2,0.26,-1]]` (2–256 bottom-center waypoints in Y-up metres). The actor stays axis-aligned. `first_hit_per_segment` reports the leading blocker on each obstructed leg, including the instance, box, zero-based segment, entry and exit fractions and the foot position at entry. Face contact is allowed. `clear_of_boxes` only covers authored collision boxes. Check `instances_without_boxes`; the tool does not check floor support, rendered triangles, physics margins or moving objects.

`blinder_build_cell_hlod` bakes one such point cell into a new directory (`hlod.glb` and `hlod.json`). Pass `world_dir`, the 64-hex cell `key`, and a new `output_dir`. The cell must be bounded and static (`usd_layout` `"points"`) and must not have collision boxes. Stale, unbounded, textured, transparent, morphed, or non-point cells are refused, as are Draco, unlit, specular-glossiness, and variant materials. Draws merge when every factor except base color matches; that color is then `COLOR_0`. Normals use the inverse transpose, and a negative determinant flips winding. Texture coordinates and tangents are omitted. There is no lighting, occlusion, collision, or frustum culling. The bake stops above 1,000,000 triangles. `placements[].triangles` gives `draw`, `start`, and `count` for picking. `comparison` reports source and output draws and triangles. A failure does not create the directory. This is not a streaming or playback check.

For Godot, pass `tiers[key] = {"directory": bake_directory, "manifest_sha256": receipt}` with the digest returned by the bake, not the manifest's internal `signature`. After `apply_delta`, call `update_lod(parent, directory, tiers, parent.to_local(camera.global_position), near_m, far_m, batch_points)` on the same adapter. Require `0 <= near_m < far_m`. It switches at the distance from the nearest point on the cell bounds, retaining the current tier between thresholds. Missing entries request the original tier. Failed swaps leave all active cells intact.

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

To budget HLOD swaps, supply `lod` with the same `tiers`, `near_m`, `far_m` and `viewers` (one xyz per load box). Use server paths for the bake directories. Each step reports the sorted active `far` keys and the `to_far` and `to_near` switches. The plan charges for loading new cells at full detail before switching, even on the first step.

`cache_scope` defaults to `world`, which shares identical GLBs across resident cells. `cell` models independent imports, including `blinder_cell.gd`. Both evict unused assets after each phase. `total_load_bytes` sums new JSON and GLBs, including a reload after eviction. The response `limitations` string states the rest: every resident placement is counted, batching assumes compatible point-cell prototypes, residency is mipmapped textures only, loading omits the index, USD, and protocol overhead, and there is no device timing.

For a bounded static world, replay `steps` in order with `blinder_cell.gd` `apply_delta(parent, directory, step, batch_points)` on a dedicated empty node. Use the same batching flag as the plan. The adapter checks `prior_sha256` against the current cell keys and stages incoming cells before unloading. It returns false without retiring the previous cells when that check or a load fails. `staging_bytes` includes outgoing and incoming textures during the handoff; `resident_bytes` counts textures after it. `load_cell` verifies cell and GLB hashes and returns null on a mismatch. Use it on a trusted, bounded static cell. Batching is for opaque static mesh hierarchies; if the adapter rejects another feature, load that cell without batching.
