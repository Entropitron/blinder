<!--
SPDX-FileCopyrightText: 2026 Entropitron
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Blinder production guide

[Connect to Blinder](README.md#connect-an-agent) · [Build on Linux x64](README.md#building-on-linux-x64) · [Build on macOS arm64](README.md#building-on-macos-arm64) · [Release evidence](tests/blinder/RELEASE_GATES.md)

Run shell commands from the checkout root. Use paths visible to the server
and new output directories. Examples give operation names and arguments;
in compact MCP mode pass them to `blinder_invoke` as `operation` and `arguments`.
The examples describe the development branch, not the older packaged release.

- [Build an animated lamp](#build-an-animated-lamp)
- [Test a moving linkage](#test-a-moving-linkage)
- [Animate a character](#animate-a-character)
- [Reconstruct a photographed object](#reconstruct-a-photographed-object)
- [Reconstruct a lamp from segmented views](#reconstruct-a-lamp-from-segmented-views)
- [Scan a matte material under moving lights](#scan-a-matte-material-under-moving-lights)
- [Fit a workshop instrument from calibrated images](#fit-a-workshop-instrument-from-calibrated-images)
- [Geometry, materials and runtime data](#geometry-materials-and-runtime-data)
- [Stream a world](#stream-a-world)
- [Author native USD without a scene conversion](#author-native-usd-without-a-scene-conversion)
- [Stream a USD animation](#stream-a-usd-animation)
- [Package a composed USD stage](#package-a-composed-usd-stage)
- [Edit glTF without a scene conversion](#edit-gltf-without-a-scene-conversion)
- [Publish a stylized mesh](#publish-a-stylized-mesh)
- [Make a custom surface](#make-a-custom-surface)
- [Bring your own generator](#bring-your-own-generator)
- [Connect, inspect, and persist 2.0 scenes](#connect-inspect-and-persist-20-scenes)
- [Verify a build](#verify-a-build)

## Build an animated lamp

The [example recipe](tests/blinder/fixtures/task_lamp.blinder.json) describes
a 42 cm task lamp, a hinge, a bulb socket and a switch event. Try this brief:

> Load the task lamp. Give the base and shade chipped blue enamel and leave
> the steel alone. Show me the affected parts before applying the change.
> Keep the hinge animation. Deliver a game GLB and an animated USDA, then
> verify the socket.

Here are the calls in full-catalog mode. Paths refer to the server filesystem.

1. `blinder_load_scene` with `{"filepath":"/repo/tests/blinder/fixtures/task_lamp.blinder.json"}`.
2. `blinder_generate_surface` with `{"preset":"chipped_enamel","color":[0.01,0.08,0.5],"seed":42,"pack":"orm","output_dir":"/work/blue"}`.
3. `blinder_revise_materials` with `materials.Enamel.pbr` set to the returned
   `pbr` object and `preview: true`. Check that the affected objects are
   `Base` and `Shade`. Repeat with `preview: false` and `expected_revision`
   set to `before`. This replaces the finish without rebuilding the motion.
4. `blinder_plan_delivery` with `{"profile":"gltf_game","required":["animation"]}`.
   If `blocked` is empty, pass the same fields and `"output_dir":"/work/game"`
   to `blinder_publish_asset`. For `usd_ascii` choose another output directory
   and pass `{"options":{"export_animation":true}}`. USD animation is off by default.
5. `blinder_verify_runtime` with `{"filepath":"/work/game/asset.glb"}`.
   Check `ok` and the ID `lamp.socket`.

`blinder_save_scene` writes an editable `.blinder.json` recipe. Keep external
maps with it. A recipe is not a lossless archive of arbitrary Python edits.
Use [the Scene IR schema](scripts/modules/blinder/scene_ir.schema.json) and
`blinder_introspect` to discover supported fields and available profiles.

To hand off **editable inputs**, call `blinder_bundle_recipe` with the saved
recipe's `filepath`, a new `output_dir` and its file digest as `expected_sha256`.
Move the whole directory. Check `resources.json` and load `scene.blinder.json`
in the next session. The bundle includes PBR images, UDIM tiles, HDRI and
self-contained GLB imports under `resources/`. It rejects graph image slots
and imports with external URIs. It leaves runtime components untouched and
reports removed export destinations in `omissions`. See the
[three-session example](tests/blinder/handoff_test.py).

To retime the switch and change the tilt together, preview
`blinder_revise_motion` with:

```json
{
  "preview": true,
  "tracks": {"Hinge": {"keyframes": [
    {"frame": 1, "rotation_degrees": [0, 0, 0]},
    {"frame": 25, "rotation_degrees": [0, 45, 0]}
  ]}},
  "components": {"lamp": {"game:event": {"time_seconds": 0.75, "action": "switch"}}}
}
```

Check the affected descendants and repeat with `preview: false` and
`expected_revision` set to the returned `before` hash. Track keys are object
names. Each component entry replaces the **whole** component map for a stable
scene or node ID. Keep the existing channels and scene frame range. Recompile
to add tracks, change channels or replace a rig. Meshes and materials stay
in place during a motion revision.

In Godot 4, the [event adapter](scripts/blinder_agent_kit/blinder_events.gd)
reads the scene and node `game:event` payloads from the imported GLB. Call
`bind(root, state, clip.length)` after `generate_scene(state)`. Pass the same
forward time step to `play_delta(seconds)` as to the animation player. Each
crossing returns the stable ID, owner, action, time and payload. Use `seek`
to scrub silently. The [lamp consumer](tests/blinder/consumers/lamp.gd)
uses the `switch` action to toggle a light attached to `BulbSocket`.

## Test a moving linkage

[Kestrel](scripts/blinder_agent_kit/drafting_lamp.py) is a second fixture with
a rotating base, two arms, a tilting light panel and a pair of helical springs.
The springs follow the pins by geometry, not a force simulation. Generate the
recipe with `python3 scripts/blinder_agent_kit/drafting_lamp.py > kestrel.blinder.json`.
Load it with `blinder_load_scene`, then call `blinder_publish_asset`:

```json
{
  "profile": "gltf_game",
  "output_dir": "/work/kestrel",
  "batch_rigid": true,
  "clips": [
    {"name": "Reach", "frame_start": 1, "frame_end": 25},
    {"name": "Return", "frame_start": 25, "frame_end": 49}
  ],
  "budgets": {
    "max_visible_triangles": 12000, "max_draws": 4,
    "max_influences": 1, "max_resident_bytes": 16777216
  }
}
```

Each named clip plays all moving parts together, starting at zero seconds.
Ranges include both endpoints and may share a frame. Named clips support
dense transform and morph-weight samples in `gltf_game`. To animate facial
expressions alongside poses, keep `export_morph` enabled, include `"morphs"`
in `required` and budget separately for each morph surface. For a continuous USDZ take,
use `usd_arkit` with `options.export_animation` enabled, omitting `clips`,
`batch_rigid` and `budgets`. The [playback test](tests/blinder/drafting_lamp_test.py)
compares the elbow, wrist, light socket and spring attachment with calculated
positions in a fresh USD reader and optional independent glTF players.

`batch_rigid` combines compatible rigid parts into a skinned mesh. Kestrel
uses six joints and one active weight per vertex. In Godot 4.8 this reduces
18 draws to four with the same 11,032 triangles and the same runtime IDs.
It costs extra buffer memory and removes independent part visibility and
culling. Omit `batch_rigid` and allow 18 draws to keep separate parts.
This option is for `gltf_game` only. It needs at least one rigid mesh.
Keep rigid hierarchies independent of existing armatures; bone-parented
attachments are unsupported. Existing skins keep their joints, weights,
inverse binds and separate draws. A morphing mesh stays on its original
node, including when its parent becomes a joint. For a single-root rig,
`options: {"export_armature_object_remove": true}` can remove a redundant
parent above the skinned mesh. Bind runtime references to joints in that case.

For smaller `gltf_game` clips, add this option to `blinder_publish_asset`:

```json
{
  "key_reduction": {
    "translation_m": 0.00005, "rotation_degrees": 0.015,
    "weights": 0.000001, "protected_frames": [13, 37]
  }
}
```

Use scene frame numbers to preserve contacts or events. Each named clip
keeps both endpoints and every STEP change. Tolerances default to zero.
They bound local translation distance, rotation angle and absolute per-component
`scale` or morph `weights` errors at the original keys, not world-space
vertex motion between samples. Check the result in your target engine.
`delivery.json` reports the candidate key counts, errors and GLB sizes before
runtime annotation under `motion_packing`. Blinder keeps the original if
the candidate is no smaller. Omit `key_reduction` to keep dense keys.

Set `"frame_rate": {"fps": 30000, "fps_base": 1001}` at the top of
the recipe for 29.97 fps, or `{"fps": 60}` for 60 fps. Replacing the
scene defaults to 24 fps. Omit the rate on append to inherit it;
an incompatible rate is rejected before adding objects. Use
`blinder_patch_scene` with `{"patch": {"set_frame_rate": {"fps": 48}}}`
to change playback speed without moving keys, or `null` in place of the
rate object to restore 24 fps. Check event times expressed in seconds
separately; a rate change does not rewrite custom metadata.

glTF sampler times are seconds from the start of each clip. If your
engine resamples on import, read `animation.extras.blinder_timing` on
named `gltf_game` clips. It records the inclusive source `frame_start`
and `frame_end`, `fps` and `fps_base` even after key reduction. Pass
`fps / fps_base` as the bake rate to [Godot's `generate_scene`](tests/blinder/consumers/courier.gd).
For example, baking a 24 fps performance at 30 fps interpolates between
the authored poses, which can shift a foot or attachment at contact.

## Animate a character

[Sable](scripts/blinder_agent_kit/courier.py) is a courier with a satchel,
parcel, three attachment sockets and two eye shapes. Use the Kestrel
request with `Walk` (1–25), `Wave` (25–49), `"required": ["animation",
"morphs"]` and `max_draws: 8`. Walk is an in-place cycle. Read
`game:locomotion.Walk` from the scene components: translate the actor by
`translation_m_yup` (0, 0, −0.44 m) times the elapsed cycle fraction,
accumulating travel across loops. Wave has no travel. See the
[Three.js example](tests/blinder/consumers/courier.mjs) for contact checks.

Use `python3 courier.py --roll > sable-roll.blinder.json` for heel strike
and toe-off. Keep the same clips and travel. `game:motion.roll` carries
the heel and toe pivots in **ankle-local Y-up metres**. During each foot's
stance, use the heel for the first three of 12 frame intervals, hold
both edges flat through interval eight, then use the toe. During Wave
both shoes settle flat for frames 31–43 and return to the shared pose.
The `Contact_L` and `Contact_R` markers beneath the ankles are not
stationary while the shoes pitch. See the [rolling playback test](tests/blinder/consumers/courier_roll.mjs)
for an example that follows the actual skinned sole vertices instead.

`python3 courier.py --roll --coat > sable-coat.blinder.json` adds a
four-bone coat tail with authored motion and up to three weights per
vertex. Use the same clips, `batch_rigid: true` and
`"options": {"export_armature_object_remove": true}`. Allow 10 draws,
4,916 triangles and 36 joints. The tail, the batched body and the
morphing eyes stay separate. This is keyed deformation, not a cloth
simulation. The `--lod-request` command reads the source recipe and
skips rig-bound meshes. With the coat, it also pins the rear wool panel
under the yoke. Allow 2,972 triangles for that tier: 2,900 selected by
the reducer plus the 72 triangles of the unchanged garment.

For a lighter articulated asset, load the source with `blinder_load_scene`
and call `blinder_derive_rigid_lod`. For example, to simplify only the cap
while keeping a particular vertex:

```json
{
  "filepath": "/work/sable.blinder.json",
  "output": "/work/cap-test.blinder.json",
  "frames": [1, 13, 25],
  "parts": [
    {"name": "Cap", "ratio": 0.6, "error_limit": 0.05, "max_deviation": 0.003, "protect": [0]}
  ]
}
```

Use a new sibling path. The original stays loaded. `protect` uses zero-based
source vertex indices. `error_limit` includes attribute error; optional
`max_deviation` checks local distances in both directions at vertices and
triangle centers on the sampled poses. Neither guarantees world-space
contact. Totals cover only selected meshes. `shrunk` means fewer triangles;
`target_met` means **every** selected part met its own ratio.

For the whole courier, `python3 courier.py --lod-request /work/sable.blinder.json /work/mobile.blinder.json`
prints the tool arguments, including sole protections. Load the new recipe
before publishing it. To compare the two geometry tiers, run
`python3 tests/blinder/sable_mobile_test.py /path/to/blinder --consumers --output /tmp/sable-tiers`
with the [consumer dependencies](tests/blinder/consumers) installed.
Both simplification and publication run through MCP with arbitrary Python
disabled. Compare `high/asset.glb` and `low/asset.glb`:
the smaller tier retains both clips, expressions and sockets. It reduces
the triangle count, not the number of material draws.

To transfer Sable's exported motion to a shorter articulated character,
call `blinder_retarget_gait`. The [test](tests/blinder/gait_test.py) builds
a neutral rig with different thigh and shin lengths. The following request
uses the original donor names:

```json
{
  "source": "/work/sable/asset.glb",
  "filepath": "/work/short.blinder.json",
  "output": "/work/walking.blinder.json",
  "root": "Pelvis",
  "legs": [
    {"side": "L", "hip": "Hip_L", "knee": "Knee_L", "ankle": "Ankle_L", "contact": "Contact_L"},
    {"side": "R", "hip": "Hip_R", "knee": "Knee_R", "ankle": "Ankle_R", "contact": "Contact_R"}
  ],
  "clips": [
    {"animation": 0, "name": "Walk", "loop": true, "translation_m_yup": [0, 0, -0.44],
     "stance_phase": {"L": [0, 0.5], "R": [0.5, 1]}},
    {"animation": 1, "name": "Wave", "loop": true}
  ]
}
```

Use `source_names` to map differing target names to donor names. The
destination is an unanimated object hierarchy in meters with a runtime
scene, neutral rotations and no existing motion metadata. Use matching
local axes, straight standing legs and a contact marker beneath each
ankle at Z=0. Both legs need the same overall length ratio. This does
not retarget arbitrary bone axes or armatures. Clips are resampled at
24 Hz, up to 10 seconds each. A missing stance schedule with zero travel
means both feet stay planted. `loop` rejects a mismatched final pose.

The operation writes a new sibling recipe. Load it, publish using the
returned clip ranges and apply the returned stride during playback.
`stride_scale` multiplies the automatic leg-length adjustment. An
unreachable step fails without writing the output; try a shorter stride.

[Pebble](scripts/blinder_agent_kit/quadruped.py) is a river otter with a
25-joint armature and up to four influences per vertex. Generate the
recipe with `python3 agent-kit/quadruped.py > pebble.blinder.json`.
Use `gltf_game`, `Walk` (1–25), `Idle` (25–49), and
`"options": {"export_armature_object_remove": true}`. This puts the skin
at the scene root and omits the armature container. Do not use
`batch_rigid`. The Walk stride is −0.136 m on glTF Z. To publish the
continuous USDZ take, use `usd_arkit` with `export_animation: true`
and omit `clips`. The [playback test](tests/blinder/quadruped_test.py)
compares both exports before and after saving and reopening the recipe.

To make a lower-detail sibling, load Pebble and call `blinder_derive_pose_lod`:

```json
{
  "filepath": "/work/pebble.blinder.json", "output": "/work/low.blinder.json",
  "target": "Body", "frames": [1, 7, 13, 19, 31, 43],
  "ratio": 0.5, "protect_materials": ["Pad"], "error_limit": 0.035, "max_deviation": 0.005
}
```

The live scene stays at full detail. Load and publish the new recipe
separately. The native simplifier scores pose changes and preserves the
skin weights of retained vertices. Authored UV seams and protected contacts
can prevent a requested ratio: check `target_met`. `max_deviation` samples
vertices and triangle centers in local units on the specified frames only.
Check intermediate poses after export. This path requires a raw mesh with
one armature and no morphs or other modifiers.

Use `blinder_compare_gltf_lod` on the exported files to check a reduction
in motion. For example, compare Sable's wool panel during Walk:

```json
{
  "reference": {"filepath": "/work/game/asset.glb", "node": 42, "primitive": 0, "animation": 0},
  "candidate": {"filepath": "/work/compact/asset.glb", "node": 42, "primitive": 0, "animation": 0},
  "seconds": [0, 0.25, 0.5, 0.75, 1],
  "max_distance": 0.001
}
```

Select each default-scene node independently. `primitive` defaults to 0
and must be a triangle list. Omit `animation` for the default pose; supply
`instance` for GPU copies. The tool applies morphs, skinning and world
transforms without aligning the meshes. It tests referenced vertices,
edge midpoints and face centers against the opposite surface in both
directions, skipping collapsed faces. `passed` compares the largest
sampled gap in metres with the inclusive limit. Inspect `frames` for the
two peaks per pose and `worst` for the probe, nearest point and opposite
triangle in glTF coordinates. This does not guarantee clearance between
samples or check UVs, normals, material identity or vertex correspondence.
Check each panel separately. Batch at most 256 times, one million vertex
poses and 500,000 triangle poses per side.

For editable expressions, add `morph_targets` to a `kind: "mesh"` object:

```json
{
  "morph_targets": [{
    "name": "Blink",
    "deltas": [{"vertex": 7, "offset": [0, 0, -0.008]}],
    "keyframes": [{"frame": 1, "value": 0}, {"frame": 9, "value": 1}, {"frame": 11, "value": 0}]
  }]
}
```

Offsets are relative to the base mesh in local coordinates; omitted vertices
stay fixed. Use increasing integer frames, weights from 0 to 1 and `LINEAR`
(default) or `CONSTANT` interpolation, or a single `value` without a track.
Use a fixed topology without modifiers, applied scale or remeshing. Exports
sample the tracks; players can interpolate between samples. Saving a parented
mesh records its `parent_inverse` so that reopening an animated hierarchy
does not treat the current pose as the bind pose.

## Reconstruct a photographed object

Reserve several views before fitting. Supply the camera matrices and
object bounds in the same coordinate system. For an undistorted image
on a black background, start with:

```json
{"image":"/work/frame.png","output":"/work/mask.png","threshold":0.19,"dilate_px":7,"erode_px":7}
```

Pass this to `blinder_extract_mask`. White pixels are foreground. Equal
square dilation and erosion radii close small gaps but may fill real
holes. Check `touched_edges` for possible cropping. Use an external
segmentation provider for complex backgrounds.

Call `blinder_visual_hull` with `name`, `bounds` (`[min_xyz,max_xyz]`) and
`views` (one `mask` path and 3×4 `projection` per input). Each matrix maps
world XYZ to homogeneous top-left pixel coordinates with positive depth.
With eight distinct views, try `"consensus":{"min_support":6,"max_background":1}`.
A voxel needs six foreground votes and at most one background vote.
Out-of-frame and behind-camera samples abstain. Inspect
`confidence.retained_with_contradictions` and `confidence.support_histogram`.
Without `consensus`, even a single crop can remove a real feature.

Use `"surface":"nets"` for rounded geometry. Both options support up to
160 cells on the longest axis. Diagonal contacts may need a voxel remesh
before decimation. Inspect the topology again and reopen the delivered
asset. Call `blinder_project_silhouette` for each reserved camera. Compare
with `blinder_compare_images` and `fit:false` to prevent realignment.
If labels are uncertain, pass `reference_envelope` with `inner` and
`outer` mask paths enclosing the reference foreground. Report the raw
score alongside `metrics.silhouette_iou_bounds`, not just the upper bound.
See the [offline photo replays](tests/blinder/RELEASE_GATES.md#photographed-objects)
for measured results and limitations.

## Reconstruct a lamp from segmented views

The [reference test](tests/blinder/reference_lamp_test.py) measures three
round parts from three views and checks the result against a fourth. It
knows the type of each part and where to attach the hinge and socket.

1. Photograph a measured flat XY board with the object. Keep the lens fixed
   and include oblique views. Call `blinder_fit_board` with `resolution`
   `[width, height]` and 2–16 `views`, each with a `name`, `board_xy` and
   matching top-left `pixels`. Supply six or more distinct marks per view.
   For checkerboards, `blinder_detect_board` can measure those marks:

   ```json
   {"image":"front.jpg","name":"front","grid":[7,6],"square_size":0.02,
    "corners":[[472,264],[280,256],[272,96],[480,88]]}
   ```

   `grid` counts **inner intersections**, not squares. Give the first and
   last intersections of the first row, then the last and first of the
   last row, in the same physical order across photos. The hints should
   predict marks within a third of a square. Use an opaque, high-contrast
   board with at least 10 pixels between lines. Pass each returned `view`
   directly into `views`. `indices` maps observations to the row-major
   grid. Missing marks are not filled in. Measure the square for real scale.

   Board fitting assumes square pixels. For undistorted marks the default
   fixes the optical center at the image center. For raw photos set
   `estimate_distortion: true` to fit a shared radial `k1` and, when
   constrained, `k2`. To estimate the optical center too, add
   `estimate_principal_point: true` and use at least three varied tilted
   views covering the field. Inspect `rejected_views`, `rejected_indices`,
   `sigma_focal_px` and `lens.k2_estimated`. The returned `projection`
   matrices are **ideal**: use the fitted `intrinsics` and `distortion` to
   correct the original photos and masks before using those matrices.

   `blinder_undistort_reference` also accepts known Brown-Conrady calibration
   directly, without estimating the lens. Pass `image`, a new
   `output_dir`, `intrinsics` (`fx`, `fy`, `cx`, `cy`, optional `skew`) in
   top-left pixel units with centers at half-integers, and `distortion`
   (`k1`, `k2`, `p1`, `p2`, `k3`). The board solver fixes the last three at zero.
   The tool writes same-size `image.png` and `validity.png`. Color is
   filtered as premultiplied linear RGB and stored as straight 8-bit sRGB.
   Set `categorical: true` for a label or silhouette mask, which uses the
   nearest source pixel. `coverage` is the fraction of output pixels whose
   sample support lies inside the capture. Multiply `ideal_camera.camera_matrix`
   by an extrinsic `[R|t]` for profile fit and projection. Folds, local scales
   outside 1/8 to 8, and HDR float images are rejected.

   Once the lens is known, locate each additional camera with
   `blinder_pose_board`. Pass a single `view` and `intrinsics`. Include
   `distortion` for raw marks only. This fits the pose without changing the
   lens. `errors_px` are measured against the input marks, while `projection`
   always applies to the ideal image. The lamp test uses this to locate
   the fourth view from board marks without aligning to the lamp.
   Check `warnings` and `rejected_indices` even when the inlier RMS is
   small. A wrong lens can leave a radial pattern (`radial_residual_rms_px`)
   or discard the outer marks. `sigma_rotation_rad` and `sigma_translation`
   estimate local uncertainty from `sigma_px` (default 0.5), assuming
   exact lens and board geometry. If `alternate_pose` is non-null, a
   different tilt fits the same marks within the noise allowance. Compare
   the two projections at a known **off-plane** point or move closer and
   measure again. This second fit tests one reflected starting pose;
   a null result does not establish uniqueness.
2. For each upright round part, call `blinder_fit_profile` with `kind`
   `cylinder` or `cone` and `views` pairing each returned `projection`
   with a `mask` image path. Use white on black or an alpha cutout.
   Inspect the maximum as well as median contour errors. Copy `kind`,
   `location` and `params` into the recipe. Units come from the board.
3. After compiling, call `blinder_probe_pixels` with a `projection` and
   `pixels`, e.g. `[[568.5,355.5],[469.5,514.5]]`. Each hit identifies
   the evaluated triangle, barycentric coordinates, active UV and material,
   with runtime ID and stored recipe pointers where available. Misses are
   null. This is a geometry query, not a trace through glass or instances.
   Use `revision` as `expected_revision` in a finish or motion edit.
4. To transfer color, call `blinder_project_reference` with `target`,
   `resolution` (16–2048), a new `output_dir` and up to 16 `views`.
   Each pairs a perspective `projection` with an `image` path and
   optional `mask`. Use sRGB images or linear float buffers. The tool
   checks occlusion against the evaluated scene, rejects overlapping
   UV texels and blends front-facing samples in linear light. Use the
   active UV tile in [0, 1]. `coverage` is the fraction of mapped texels
   observed, not the fraction of the object's area. Check `atlas.fill`
   (fraction of the tile occupied) and `atlas.triangles_without_texels`.
   `atlas.area_fraction_without_texels` is the share of evaluated world
   surface area on triangles owning no texel centers. Even 100% coverage
   misses those triangles. Repack or raise resolution before adding photos.
5. If another capture is possible, include `candidates`: up to 16
   proposed cameras with `name`, `projection` and pixel `resolution`
   `[width, height]`, without images. The response ranks them by visible
   missing texels weighted by squared angle cosine. `potential_texels`
   is the unweighted estimate before masks and exposure. If the best
   score is zero, change the proposed poses. Otherwise add the chosen
   image to `views` and bake to a new directory.

`paths.color` includes lighting unless you supply a registered
`white_reference` in every view: a white diffuse pass under identical
lighting and exposure. That ratio estimates diffuse color, not specular
or roughness. Inspect `paths.unseen`. To keep an authored fallback in
missing regions, call `blinder_compose_surface` at the same resolution
with an unmasked first layer and a second layer using `paths.color` as
`base_color` and `paths.observed` as `mask`. Projection alone changes
neither the scene nor its materials.

For a non-repeating UV atlas, add `"gutter":{"mask":"/work/bake/mapped.png","radius_px":4}`
to `blinder_compose_surface`. Use `paths.mapped`, **not** `paths.observed`:
the footprint includes unseen surfaces where you want to keep the fallback.
The composer extends height before computing normals and occlusion, then
copies all six channels from the nearest chart texel into empty space
within the chosen radius (1–32 px). It reports `options.gutter` counts.
This reduces bleed at linear filter boundaries. Leave space between charts:
padding cannot separate touching islands or protect every mip level.

## Follow a surface point through motion

Suppose the spot you liked on the lamp shade must stay put during a
hinge edit. Load the [task lamp](tests/blinder/fixtures/task_lamp.blinder.json)
at frame 1. In compact mode, pass this to `blinder_invoke`:

```json
{"operation":"blinder_probe_pixels","arguments":{"targets":["Shade"],"pixels":[[350.5,142.5]],"projection":[[1000,0,0,256],[0,0,-1000,512],[0,0,0,1]],"direction":[0,1,0]}}
```

Save `hits[0].anchor` as JSON. Use the **whole object**, not the pixel,
as the first element of `anchors` in `blinder_track_anchors`. Include
`"frames":[1,1.5,13,25]` and the same `projection` and `direction`.
The point on `lamp.head` moves to about `[311.48,229.09]` at frame 25.
Probing the original pixel again would ask what is there **now**.

- `samples[i].points[j]` follows the input frame and anchor order.
  `status:"ok"` gives world `location`, geometric `normal`, active
  chart `uv` and current material. Omit `frames` for the current pose.
  Batch at most 256 points, 512 frames and 4096 point/frame pairs.
- With a fixed projection, check `pixel` and `visibility`. A closer
  mesh gives `occluded` and `occluder` without changing the attachment.
  `behind_camera` has no pixel; `unresolved` means a depth check could
  not confirm the hit. This tests geometry against **all** meshes, not
  visibility inside an image crop, shader opacity or generated instances.
- With both scene and node runtime IDs, the binding can survive a rename
  or process restart. Otherwise it belongs to the original live object.
  `lost` and `ambiguous` are not matches. The topology hash covers vertex
  count and ordered polygon corners, not coordinates; the chosen triangle
  must still use the same corners. Triangulate deforming n-gons first.
  Reusing IDs and connectivity for unrelated geometry is not detectable.

### Protect a trajectory during an edit

Preview replacing `Hinge`'s last Y rotation with 45° instead of 60°.
This compact request uses the shade anchor from the task lamp. Use the
actual `hits[0].anchor` from your own probe when adapting it. Distances
are in world units (metres here).

```json
{
  "operation": "blinder_revise_motion",
  "arguments": {
    "preview": true,
    "tracks": {"Hinge": {"keyframes": [
      {"frame": 1, "rotation_degrees": [0,0,0]},
      {"frame": 25, "rotation_degrees": [0,45,0]}
    ]}},
    "surface_lock": {
      "frames": [1,13,25], "max_distance": 0.001, "max_normal_degrees": 1,
      "anchors": [{
        "version": 1, "scope": "scene:lamp", "id": "lamp.head", "object": "Shade",
        "topology": "5109e382a3d0bcf29ef1f934d671297099fcb4c23f5f13887555b0639416b7a1",
        "face": 14, "triangle": 28, "loops": [56,57,58], "vertices": [28,29,31],
        "barycentric": [0.42083337903022766,0.5280277729034424,0.05113885551691055]
      }]
    }
  }
}
```

The first violation is at frame 13. `surface_lock.ok` is false and
the peak deviations are about 24.8 mm and 6.26°. A preview restores
the original actions.
For an acceptable change, repeat the same lock on apply with `preview:false`
and `expected_revision` set to `before`. A violation rolls back the tracks
and runtime components together. Locks apply only to the submitted edit
and sampled times; they don't constrain arbitrary Python or later calls.

### Move an anchor to a different LOD

Keep both meshes in the same scene, aligned and animated. Pass the
original `anchors`, the lower-detail mesh name as `target`, `bind_frame`,
`max_distance`, `max_normal_degrees` and test `frames` to
`blinder_transfer_anchors`. Binding finds the closest surface at one
pose. `ambiguity_distance` controls the extra search distance for
competing matches. The tool then follows **fixed** triangle weights on
both meshes; it never slides the target to minimize each frame's error.
Only use `results[j].anchor` when `status` is `ok`. Review the measured
peak errors. If the transfer is ambiguous, choose a point away from a
seam or separate overlapping surfaces. This is a geometric check, not
proof that the two materials or UV layouts match.

## Scan a matte material under moving lights

`blinder_scan_surface` separates diffuse color from shading on a flat
swatch with shallow relief. Lock an orthographic camera, exposure and
white balance. Move **only the light**, not the swatch. Use 4–16
registered square sRGB PNGs (16–2048 pixels), one distant white light at
a time, with no ambient, tone mapping or automatic contrast. For example:

```json
{
  "output_dir": "stone-master", "span_m": 0.064,
  "roughness": 0.68, "depth": 16, "pack": "orm",
  "views": [
    {"image":"right.png", "direction":[0.6,0,0.8]},
    {"image":"left.png",  "direction":[-0.6,0,0.8]},
    {"image":"top.png",   "direction":[0,0.6,0.8]},
    {"image":"bottom.png","direction":[0,-0.6,0.8]}
  ]
}
```

Each unit direction points **towards** the source: right, up, towards
the camera. Optional `intensity` is the linear response for a white
diffuse surface facing the light (default 1). `span_m` is the width of
the full crop, so pixel centers are `span_m / resolution` metres apart.
Use more than four lights to tolerate shadows and clipping.

Check `coverage` and the white pixels of `observed.png`. Each needs at
least four consistent exposures. Missing pixels get black albedo and
flat normals; zero slope there can bias nearby heights. Repeat the scan
if large regions are missing. `support_histogram[k]` counts texels with
`k` accepted lights. `p95_max_rgb_residual` uses intensity-corrected
linear RGB on accepted samples only. To score a separate light without
using it in the fit, pass e.g. `"holdout":{"image":"front.png",
"direction":[0,0,1]}`. Check `holdout.coverage` (supported and unclipped
pixels), `linear_rgb_mae` and `p95_max_rgb_error`. `error_image` points
to absolute linear RGB errors clipped to 1, with unscored pixels transparent.
The test includes shadows in the holdout. Do not reuse a training capture.

The returned `pbr` uses measured OpenGL normals and sRGB diffuse color.
Height is relative to the mean: `(height - 0.5) * pbr.height_scale` in
metres. Its integration does not wrap. Occlusion approximates local
cavities. Metallic is zero. Pass `files` and `pbr.height_scale` as
`height_scale` to `blinder_downsample_surface` for an 8-bit game tier.
Leave `tileable` off.

### Measure roughness from highlights

By default `roughness` is a constant. To measure it, keep the **diffuse**
`views` above and add `specular_views`: 4–16 images of isolated reflections
from the same crop. Use different light elevations as well as azimuths,
including a near-camera light. Reduce `intensity` for bright highlights
and calibrate each gain. A ring at one elevation can give identical readings
for glossy and matte surfaces. Example entries:

```json
[
  {"image":"reflection.png", "direction":[0,0,1], "intensity":0.2},
  {"image":"combined.png", "diffuse_image":"diffuse-only.png",
   "direction":[0.6,0,0.8], "intensity":1}
]
```

With `diffuse_image`, Blinder subtracts that image from the combined
exposure in linear light. Match the exposure, registration and diffuse
throughput of the pair first; raw polarizer images may need calibration.
Clipping in either image invalidates the sample. Use `specular_holdout`
in either form to score a new light. Its `linear_rgb_mae` and `error_image`
score only supported, unclipped texels, independently of diffuse `holdout`.

The fit assumes isotropic dielectric GGX, perceptual roughness 0.12–1,
Schlick Fresnel (F0 0.04) and separable Smith masking. It is not a model
for metals, anisotropy, transmission or layered clearcoat. Check
`roughness_coverage` separately from `coverage`. White pixels in
`roughness_observed` have a measured normal and at least four useful
highlight samples. The roughness map and ORM use the supplied fallback
on black pixels, including ambiguous fits and insufficient angular range.
If no roughness is observable, the operation fails without publishing.

## Fit a workshop instrument from calibrated images

[Sonde](scripts/blinder_agent_kit/sonde.py) is a portable oscilloscope with
a curved enclosure, chipped enamel, a glass screen and eight fasteners.
The [fixture](tests/blinder/sonde_test.py) measures the fastener centers in
four synthetic images and reserves a fifth for scoring. It fits the three
shell dimensions of a known design. The controls, trim and finish are
procedural, not inferred from the images.

For your own measurements, pass `views` to `blinder_triangulate_landmarks`.
Each view has a unique `name`, a 3×4 `projection` from XYZ to homogeneous
pixels with positive depth, and a `pixels` map from shared point IDs to
top-left `[x, y]` coordinates. Omit hidden points. Use 2–16 calibrated
views and up to 128 IDs. For metric scale, supply a `measurement`, e.g.
`{"between":["front.left.low","front.right.low"],"meters":0.363,"sigma_meters":0.0002}`.
Without it `scale` is null. Points stay in camera-system units. Inspect
`unresolved`, per-view residuals and `sigma_xyz` before fitting; uncertainty
assumes fixed cameras and independent pixel errors.

For loaders that ignore `KHR_materials_transmission`, publish a separate
`gltf_game` package with `"transmission_fallback": {"Glass": 0.09}`. This
replaces refraction with alpha blending on the named pane and records the
loss in `delivery.json`. It requires constant, unmasked thin glass without
a base color texture or volume, and cannot be combined with `batch_rigid`.
Omit the option to keep transmission.

## Geometry, materials and runtime data

- **References:** Fit a pinhole projection from 3D landmarks and matching
  pixels. Use `blinder_extract_mask` for a plain studio backdrop or supply
  your own masks. `blinder_visual_hull` intersects calibrated silhouettes
  inside supplied bounds. Crops truncate the result by default. With eight
  cameras, for example, `"consensus":{"min_support":6,"max_background":1}`
  requires six foreground votes, allows one background vote and ignores
  out-of-frame samples. `"surface":"nets"` rounds the voxel edges. Check
  topology and score withheld views after export with `blinder_project_silhouette`.
  Pass `gltf_path` instead of `targets` to measure a delivered GLB or
  glTF while leaving the working scene alone. Use the same Z-up projection;
  the tool converts the file's Y-up coordinates. It projects the default
  scene's triangle lists (up to four million triangles including instances).
  For motion pass both `gltf_animation` (zero-based clip index) and
  `gltf_seconds` (seconds on that clip, clamped per track). The tool
  evaluates morph weights before skinning and follows the joint hierarchy.
  For example, compare `gltf_animation: 0, gltf_seconds: 0.5` with
  `usd_time_code: 12` on a matching 24 time-codes-per-second stage starting
  at zero. Use the same camera and the first mask as `reference_path` for
  the second call. GPU-instanced skins and optional geometry codecs with
  ambiguous fallbacks are refused.
  For a composed `.usd`, `.usda`, `.usdc` or `.usdz`, use `usd_path`.
  This projects visible default/render polygon meshes, including native
  scene instances, after applying transforms, stage units and up axis.
  Supply `usd_time_code` in stage time codes (not seconds) to sample
  transform and point animation, or UsdSkel meshes under a `SkelRoot`.
  The tool resolves blend channels in mesh order and applies them before
  joint skinning at the requested time, without baking into the stage.
  Omitting time requests USD default values, not the first key.
  Point instancers with descendant prototypes (including compiled world
  cells) use the composed transforms and active ID mask. Expand nested
  instancers or external prototype roots and tessellate subdivisions first.
  Each instancer is limited to one million placements before masking.
  The same triangle limit applies; each face may have up to 4096 corners.
  Material opacity and displacement are not evaluated.
  Silhouettes cannot recover hidden concavities or determine physical scale.
- **Geometry and motion:** Author primitives, meshes, node graphs and
  booleans. Remesh, lay out UVs, bake maps, build collision proxies and LODs.
  `blinder.duplicate` matches `Object.copy()` and keeps the source action.
  Keyed values such as `hide_render` are evaluated again on frame change, so
  set `animation="clear"` when the duplicate must keep a later assignment.
  The catalog has no MCP duplicate tool.
  On a raw mesh, use `uvs` for one `UVMap` or `uv_layers` for up to eight
  ordered sets. For example, on a single triangle:

  ```json
  {"uv_layers":[
    {"name":"Paint","active_render":true,"uvs":[[0,0],[1,0],[0,1]]},
    {"name":"Lightmap","active":true,"uvs":[[0.1,0.1],[0.9,0.1],[0.1,0.9]]}
  ]}
  ```

  Supply one pair per face corner (including repeated vertices), in face
  order. Use distinct, non-reserved names up to 63 UTF-8 bytes. `active`
  selects the editing layer and `active_render` selects the default shading
  layer; each defaults to the first. Don't combine `uv_layers` with `uvs`
  or `uv_project`. USD normally renames the render set `st`. Set
  `options.rename_uvmaps` to `false` to retain valid USD identifiers.
  Keep names distinct after USD identifier conversion.

  In a material's `pbr` block, pair image paths with
  `"uv_bindings":{"base_color_image":"Paint","emission_image":"Lightmap"}`
  to route color and glow independently. Every mesh using this material
  must have both sets. Omitted slots use the render set. When both channels
  are supplied, use matching bindings for metallic and roughness, and for
  base color and opacity: glTF packs each pair into one texture.

  Use `blinder_save_scene` with `{"filepath":"packed.blinder.json","freeze_uvs":true}`
  on a live scene to hand off a packed atlas without rerunning projection
  or lightmap packing. Keep the editable source separately: the saved copy
  expands mesh primitives into explicit base meshes and can be much larger.
  This captures base UVs, not evaluated modifier output or tangents. It
  rejects explicit `spec`, imports, generators, live geometry nodes and
  replayed booleans. Ordinary saves keep procedural lightmap instructions.

  Bind rigid parts or diffuse weights along connected edges. Set
  `max_influences` for the runtime. Add IK, aim and copy constraints,
  bake a pose and check joint targets with `blinder_inspect_motion`.
  For contact surfaces, add `weight_locks` to a skinned recipe binding
  or `blinder_rig`'s `bind_skinned` action. For example,
  `[{"vertices":[8,9,10],"weights":{"Toe_L":1}}]` replaces three rows
  after automatic skinning. Use disjoint, zero-based vertex indices and
  positive bone weights summing to one. Update indices if topology changes.
  With `method: "harmonic"` the painted rows instead **drive** all
  neighboring weights. Pin at least one point per connected component;
  keep `falloff` at 1. Each free vertex interpolates its edge neighbors
  with inverse-length weights in armature space. Coincident points on
  separate sheets do not influence each other. Only joints in the
  constraints participate. The strongest influences are retained and
  renormalized after solving; ties favor earlier joints.
- **Materials:** Generate chipped enamel, brushed metal, wood, stone,
  woven cloth, or pebbled leather. For fabric, set `preset: "woven"`, `weave` (`plain`, `twill`
  or `satin`) and separate linear RGB `color` and `weft_color`. `threads`
  sets the yarn count across each tile; use multiples of 2, 4 or 5
  respectively. At 0.5 mm pitch, 40 threads span a 20 mm UV tile.
  For leather, set `preset: "pebbled_leather"`. `span_mm` is the tile width
  in millimetres (default 40, maximum 500). `pebble_mm` and `pore_mm` are
  millimetres at `scale` 1 (defaults 5 and 0.9). `scale` packs more pebbles
  and creases into that same span; it does not change the tile width.
  `grain` is `u` or `v`, the flex-crease direction. Each pebble has one
  follicle pore. Creases and burnish are taken from the same height. Height
  is centred on 0.5, and one height unit is one millimetre (`relief_mm`).
  The returned `pbr.height_scale` is `0.001` in metres. This sets the
  world-space displacement node scale, not the subdivision or displacement
  method. Core glTF has no displacement slot.
  `wear` polishes high crowns and leaves the hide in place. The call is
  refused when the pebble spacing yields fewer than two cells, when
  `pore_mm` is wider than 0.45 of that spacing, or when the resolution has
  fewer than three texels per pebble or crease. The default
  `normal_strength` follows the resolved span so the height step stays a
  millimetre slope; an explicit value is kept unchanged.
  Albedo is sRGB; metallic, roughness, tangent-space normal, local occlusion
  and height are data. Optional ORM packs occlusion, roughness and metallic
  into R, G and B. Bake geometry-specific occlusion separately.
  `blinder_generate_style` creates cel, toon, painterly or ink shaders
  for Godot 4. `blinder_derive_gltf` can substitute a flat color. To keep
  diffuse bands on the actual mesh, use `style_bakes` below.
- **Interchange:** Inspect and derive sibling glTF files without rebuilding
  unknown extension data. Preservation is not evaluation. Ask for a required
  feature explicitly: preflight checks source settings, then publication
  checks presence in the output. Neither guarantees identical playback.
  Use `blinder_inspect_stage` to inspect composed USD and
  `blinder_override_stage` to put edits in a stronger layer without flattening.
  `blinder_validate_stage` runs the installed OpenUSD checks on the composed
  stage and current variant selections. To validate **before** publishing,
  include `"usd_checks": {"strict": true, "required_validators": ["usdUtilsValidators:UsdzPackageValidator"]}`
  in a USDZ delivery request. Missing validators block delivery; `strict`
  also blocks warnings. This does not certify Quick Look playback.
- **Performance:** `blinder_analyze_realtime` reports glTF geometry, draw,
  skinning and texture costs. Budget checks block publication on unknown
  or excessive requested costs. Draw and residency estimates are not GPU
  measurements. `max_influences` counts nonzero weights, not padded slots.
- **Runtime data:** Set `runtime.scene` and `runtime.nodes` in the recipe.
  Keep IDs unique and stable. Use namespaced component keys like `game:socket`.
  Publication writes glTF extras or USD custom data, a hash-bound
  `.runtime.json` sidecar and a `delivery.json` manifest with node indices
  or prim paths and per-file checksums. Store the returned `manifest_sha256`
  separately. After copying the package, call `blinder_verify_delivery`
  with the new `output_dir` and this receipt as `expected_manifest_sha256`.
  It checks the manifest before opening the asset, verifies the inventory,
  recounts features and compares clip names and runtime bindings. For glTF,
  pass `budgets` to recheck the same or tighter limits. Require `ok: true`.
  Use trusted packages: a digest is not a signature, and this check does
  not isolate USD dependency resolution or validate a whole stage.

## Stream a world

`blinder_compile_world` takes paired GLB/USDZ prototypes and Y-up metre
placements with unique instance IDs. It writes a master USD stage with
cell payloads and a runtime JSON index. Partitioning uses each origin on
the X/Z plane. Pass `previous_dir` to reuse unchanged cell layers.
`point_instancing: true` packs bounded static cells into a USD
`PointInstancer` instead of individual editable placement prims. Its
`primvars:blinder:id` strings match the runtime IDs. Numeric point IDs
survive reordering. Other cells retain individual references. Check
`usd_layout` per cell in `world.json`.

Call `blinder_query_payloads` with `world_dir`, a world-space `load_aabb`
such as `[[-4,0,-4],[4,8,4]]` and the previous `overlap` IDs as `prior_ids`.
Use `load` and `unload` for changes. Static bounds include both GLB and
composed USD geometry beyond the cell edge. Animated or unmeasurable cells
stay resident. Rebuild `stale` cells before loading. This is a planning
query that verifies payload hashes; use the published index in a game loop.

For fixed obstacles, put `collision_boxes` beside `glb` and `usdz` in a
world prototype. Give each box a local ID, center and full XYZ dimensions
in Y-up metres. For example, a doorway can use separate posts:

```json
{
  "glb": "/work/arch/asset.glb",
  "usdz": "/work/arch/asset.usdz",
  "collision_boxes": [
    {"id": "west", "center": [-1.75, 1.375, 0], "size": [0.5, 2.75, 0.8]},
    {"id": "east", "center": [1.75, 1.375, 0], "size": [0.5, 2.75, 0.8]}
  ]
}
```

Blinder includes these boxes in streaming bounds even outside the visual
mesh. Cells with collision use individual USD placements with invisible
`PhysicsCollisionAPI` cubes. They do not use point instancing. The runtime
JSON retains the boxes on the prototype; the source GLB is unchanged.
In Godot 4, use the kit's [cell adapter](scripts/blinder_agent_kit/blinder_cell.gd)
to call `load_cell(directory, key)` on a trusted, bounded static cell.
Run scripts with `--path` pointing to a directory containing `project.godot`.
Without a project, Godot 4.8 can leave imported meshes in editor form,
which the runtime batcher cannot use.
Add the returned node to the world and free it to unload visuals and physics.
The synchronous adapter verifies cell and GLB hashes and returns `null` on
a mismatch. Each static body's `blinder_id` and `blinder_collider` metadata
identify the placement and box hit. See the [ray tests](tests/blinder/consumers/world.gd).

For large repeated sets, `load_cell(directory, key, true)` batches `points`
cells into Godot `MultiMesh` draws by GLB and mesh part. Look up a placement
by instance index in each batch's `blinder_instances` metadata. This mode
trades per-copy visibility and culling for fewer draws. Use it only for
opaque static mesh hierarchies. If the adapter rejects a light, camera,
transparent material or other unsupported feature, retry without batching.
Reference cells, including collision boxes, keep their placement nodes.

For neighboring point cells that repeat the same GLB, enable both
`batch_points` and `share_points` on every transition:

```gdscript
if adapter.apply_delta(cells, world_directory, step, true, true):
    var eye := cells.to_local(camera.global_position)
    var ok := adapter.update_lod(cells, world_directory, tiers, eye, 6.0, 10.0, true, true)
```

Each cell still has its own transforms, instance buffers and IDs. Treat
shared meshes, materials and textures as immutable. A verified GLB is
reused by digest within one parent and directory, including a swap
where the last old user is about to unload. Cache hits do not reread
the GLB. Cell JSON is always verified on load. Once no near cell uses
a prototype the adapter forgets it; the next load checks its file again.
Separate parents do not share this cache. Leave sharing off for assets
that require isolated materials or a fresh file check on every import.

`blinder_build_cell_hlod` bakes one cell to a new directory with `hlod.glb`
and `hlod.json`. Pass `world_dir`, the cell's 64-hex `key`, and a new
`output_dir`. The cell must already be a bounded static point cell
(`usd_layout` `"points"`) with no `collision_boxes`. Stale, unbounded, and
non-point cells are refused. Source meshes must be opaque untextured
triangle lists with positions and normals. Material extensions, textures,
morphs, unlit, specular-glossiness, and material variants are refused.
Required Draco streams can supply indexed triangle positions and normals.
Draws merge when every factor except base color matches; a
differing base color is written to `COLOR_0`. Normals use the inverse
transpose of the node and placement transform, and a negative determinant
flips winding. Texture coordinates and tangents are not copied. The bake
has no lighting, occlusion, collision, or frustum culling, and it stops
above 1,000,000 triangles. `hlod.json` records `placements` (`id`,
`prototype`, and `triangles` ranges with `draw`, `start`, and `count`),
`counts`, a `comparison` of source and output draws and triangles,
`output_sha256`, `limitations`, and `signature`. This combines draws, not
triangles. It expands repeated geometry and can cost more memory than
instancing.

For Godot 4, keep each bake's returned `manifest_sha256` with the cell key
and the path to the bake. After `apply_delta`, call the adapter on the same
parent and with the same batching option:

```gdscript
var tiers := {}
tiers[key] = {"directory": bake_directory, "manifest_sha256": receipt}
var eye := cells.to_local(camera.global_position)
var ok := adapter.update_lod(cells, world_directory, tiers, eye, 6.0, 10.0, true)
```

Distance is measured to the closest point on the cell's box. At 10 m or
more the adapter loads the baked mesh. At 6 m or less it restores individual
placements or batches. Between those distances it keeps the current version
to avoid flicker. Cells without an entry use the original representation.
The switch is synchronous. A bad receipt, wrong cell key or failed import
returns `false` and leaves the current set intact. Far cells retain
`blinder_cell` and store the manifest in `blinder_hlod` metadata. Read
`placements` there instead of searching for individual child nodes.

Use `blinder_analyze_world_path` to budget an ordered route **before**
loading the world. Each pair is a minimum and maximum load corner in
Y-up metres, not a camera frustum:

```json
{
  "world_dir": "/work/plaza",
  "load_aabbs": [
    [[0, 0, 0], [8, 6, 8]],
    [[12, 0, 0], [20, 6, 8]]
  ],
  "cache_scope": "cell",
  "batch_points": true,
  "budgets": {"max_draws": 6, "max_load_bytes": 1048576, "max_triangles": 20000}
}
```

`steps` reports cell keys to load and unload, instance and collision counts,
draws, triangles, mipmapped texture bytes and incoming bytes. `peak` reports
each metric's worst step; `budget_errors` includes the zero-based step and
actual value. An unknown metric fails its requested limit. Stale cells or
missing or changed GLBs along the route stop the analysis.

To include distance switches, add an `lod` object with `near_m`, `far_m`,
`viewers` (one `[x, y, z]` per load box) and `tiers` (the same key-to-bake
map as above, using paths accessible to the server). Each step reports the
active `far` keys and the transitions `to_far` and `to_near`. The estimate
charges for both phases: a new cell first loads at full detail, even if it
immediately switches to the bake. Returning to near detail reloads the cell
JSON and any evicted GLBs. Replaying the plan requires calling `update_lod`
after each successful `apply_delta`.

The default `world` cache models shared GLBs across resident cells.
It matches the Godot sharing option for batched point-only routes
without repeated far bakes. Reference cells and HLOD imports remain
independent. Use `cell` for the default adapter or a conservative
estimate on mixed routes. Both
models evict unused assets after each phase. `total_load_bytes` counts
new JSON and GLB payloads, including repeat loads after eviction. The
estimates assume every resident placement is drawn and `batch_points`
requires compatible meshes. They exclude GPU timing, shadows, the world
index, USD payloads and memory other than textures.

For bounded static worlds, replay `steps` in order with the Godot adapter's
`apply_delta(parent, directory, step, true)` on a dedicated empty `Node3D`.
Use the same batching flag as the plan. The adapter checks the prior set
of cell IDs and stages incoming cells before unloading anything. On `false`
the previous cells remain in place. Set `max_staging_bytes` to limit the
estimated textures held **during** this overlap, and `max_resident_bytes`
for textures **after** each step. Neither includes decoder scratch space
or deferred frees by the engine.

### Build and revise a street

[Lumen Lane](scripts/blinder_agent_kit/street.py) uses five prototypes for
25 placements. The bookshops share one mesh with a display interior, glass,
awning and upper facade. Each placement has a role and stable ID. Use
`python3 scripts/blinder_agent_kit/street.py --layout` to inspect the
placements, collision boxes and streaming route. `--recipe storefront`
prints a recipe for `blinder_compile_scene`.

To generate both finishes and check the edit in Godot and OpenUSD:

```bash
xvfb-run -a python3 tests/blinder/street_test.py "$bin" \
  --output /tmp/lumen-lane --godot /path/to/godot --usd-python /path/to/usd/bin/python
```

Use a fresh output directory. Open `world/world.usda` and
`world-lagoon/world.usda` with their sibling files intact. Compare
`facade.png` with `lagoon.png`: the test applies the residency delta from
`blinder_query_payloads` to replace the shops without unloading the
pavement. `full.png` and `far.png` show the same view before and after
switching the three unchanged street cells to their consolidated GLBs.
The road, trees and planters are visual only. The ground-floor
walls and steps have collision boxes; the door and window openings stay
passable. Omit both reader flags to build without a display or external USD.

For a walk-in shop, use `street.py --recipe storefront --entrance open`,
`--recipe interior` and `--layout --furnish shop.0`. The furniture is a
separate prototype. [The bookshop example](tests/blinder/bookshop_test.py)
adds it without rebuilding neighboring cells. `blinder_check_world_clearance`
sweeps a box between foot positions and reports the first obstruction on
each segment. It tests authored collision boxes, not visual meshes or
floor support. For example, to check the aisle in the stocked package:

```json
{
  "world_dir": "/work/bookshop/stocked",
  "size": [0.6, 1.8, 0.4],
  "feet": [[2, 0.28, 1.5], [2, 0.28, -1.4], [2, 0.28, -3.8]]
}
```

The first leg clears the entrance. The second reaches the rear bookcase
at Z = −2.19 m. All coordinates are in Y-up metres; the actor stays
axis-aligned. A face touching another face is not an obstruction.

For a detour around the sales counter, call `blinder_plan_world_route`:

```json
{
  "world_dir": "/work/bookshop/stocked", "size": [0.64, 1.8, 0.44],
  "start": [2, 0.28, -1.4], "goal": [4.8, 0.28, -2.1],
  "bounds": [[1, -2.5], [5, -0.4]], "spacing": 0.05
}
```

This adds 2 cm of horizontal margin around the box above. `bounds`
constrains the foot center in XZ, not the outer edges. The fixed-height
search includes the exact start and goal, sweeps each move and shortens
the path with clear shortcuts. It does not check for a floor. Require
`found` and inspect `instances_without_boxes` before following `feet`.
`start_blocked` or `goal_blocked` means the box already intersects a
proxy. `no_grid_route` means no route at this spacing inside these bounds.
Try a smaller spacing or a wider window. Split long searches: limits are
65,536 grid points, 65,536 nearby proxies, four million candidate segment
and proxy pairs, and 256 output waypoints. A stale cell is an error.

### Add moving actors

Keep animated actors outside static cells so a residency change won't
restart a walk or reset a wheel. For a small example, load the JSON from
[`van.py`](scripts/blinder_agent_kit/van.py) with `blinder_load_scene`.
Publish with `profile: "gltf_game"`, `batch_rigid: true` and
`clips: [{"name":"Roll","frame_start":1,"frame_end":25}]`. Preview with
`blinder_compile_actors`:

```json
{
  "world_dir": "/work/street", "horizon_s": 4,
  "prototypes": [
    {"id":"van", "glb":"/work/van/asset.glb", "size":[1.6,2.1,3.6], "clip":"Roll"}
  ],
  "instances": [
    {"id":"parcel.east", "prototype":"van", "position":[3.8,0.08,7.6], "yaw_degrees":-90},
    {"id":"parcel.west", "prototype":"van", "position":[14.2,0.08,10.55],
     "yaw_degrees":90, "phase":0.3, "speed":1.1, "components":{"dispatch:route":"west"}}
  ]
}
```

Use self-contained GLBs. Supply a unique named in-place loop and a
`game:locomotion` scene component such as
`{"Roll":{"translation_m_yup":[0,0,-1.8849555921538759]}}`. The stride is
local travel per cycle, here the circumference of a 30 cm radius tire.
Clock duration comes from the animation samples. `phase` offsets the pose
in cycles, not the initial position. `speed` multiplies both playback
and travel. `position` is the bottom center in Y-up metres, `size` the
full local box dimensions. Yaw is fixed about +Y.

Check `ok`, `first_hit` and `static_instances_without_boxes`. The sweep
tests continuous straight-line travel over `horizon_s` against the other
actors and, if supplied, `world_dir` proxies. It doesn't check the floor,
limbs, visual triangles or motion beyond the horizon. Rerun after a
world edit. Set `budgets` with `max_glb_bytes`, `max_resident_bytes`
(estimated texture bytes), `max_draws` or `max_triangles`. Geometry work
counts every instance, file size counts each distinct GLB once. These
aren't measured draw calls or GPU timings.

Repeat with a new `output_dir` and optionally pin each input with
`expected_sha256`. Require `published` and keep `manifest_sha256`.
Move `actors.json` and the hash-named GLBs together. In Godot instantiate
[`blinder_actors.gd`](scripts/blinder_agent_kit/blinder_actors.gd),
call `mount(parent, directory, manifest_sha256)` once and
`seek(elapsed_seconds)` with an absolute clock. Omitting the digest skips
the manifest check but still verifies every GLB. Wait a process frame
before reading bones. Check both returns and `last_error`. Use `actor(id)` for
the carrier, not a node path inferred from the GLB. Call `clear()` to
remove the layer.

For no-display playback, run Godot with `--headless --path <project>`
where the directory contains `project.godot`. Without a project, Godot
4.8 can start `--script` in editor mode and leave mesh imports as
`ImporterMeshInstance3D`, breaking blend-shape tracks. A standalone
script can register `GLTFDocumentExtensionConvertImporterMesh` before
loading either adapter, as in [the playback test](tests/blinder/consumers/traffic.gd).

For a combined streaming budget, pass
`actors: {"directory":"/work/traffic","manifest_sha256":"…"}` to
`blinder_analyze_world_path`. The first step loads the manifest and
its GLBs. Actor draws, triangles, placements and estimated texture bytes
stay in the totals even when every static cell unloads. The actor boxes
are for offline clearance, not extra engine physics bodies.

### Bake a distant tree

Compile `street.py --recipe tree`, then call `blinder_bake_impostor`:

```json
{"target":"Shell","output_dir":"/tmp/tree-card","views":8,
 "resolution":48,"padding":2,"samples":1,"holdout_azimuths":[22.5]}
```

Choose a new directory under an existing parent. The bake isolates the
static mesh and its mesh descendants in a temporary scene. `atlas.png`
stores prelit sRGB color and alpha. `impostor.json` records the card
dimensions, pivot, UV rectangles and view directions. `holdout_0.png` is
an extra reference render, not an atlas tile. Retain `manifest_digest`
and `atlas_digest` from the tool result separately from the package.

If the card changes brightness when the engine switches from the mesh,
capture the mesh **in the target renderer** under the intended light.
Match the manifest's orthographic camera axes, `pivot.card_center`,
`scale.width_m` and tile resolution. Use a transparent background and
straight-alpha, 8-bit RGBA sRGB PNGs. Call `blinder_repack_impostor` with
the original `source_dir`, its `manifest_digest`, a new `output_dir` and
one `{azimuth_deg, filepath, sha256}` in `captures` per manifest view.
Order does not matter. Each capture must meet `min_iou` (default 0.8)
against the corresponding baked alpha silhouette. Use the **new** digests
to load this package. Check color and coverage at intermediate angles
separately: the silhouette check does not measure lighting.

In Godot 4, load [the adapter](scripts/blinder_agent_kit/blinder_impostor.gd)
and attach one card under the placement node. To prepare `captures`
offline, first keep the original card detached. Put the near mesh under a
rigid placement in a dedicated `SubViewport` with `own_world_3d`, a
dedicated camera, fixed lights and no other geometry. With rendering
enabled, call `await adapter.capture_views(card, placement, camera, directory)`.
Use a new absolute directory. This sets the viewport size, transparent
background and orthographic camera. An empty array means failure; inspect
`adapter.last_error`. After repacking, load the new card for playback:

```gdscript
var card = adapter.load_card(directory, manifest_digest, atlas_digest)
if card != null:
    placement.add_child(card)
    adapter.apply_view(card, placement.to_local(camera.global_position))
```

Repeat `apply_view` as the camera moves. The adapter converts Z-up to
Y-up, turns the vertical quad and selects the nearest azimuth. It does
not handle distance switches for you. Use the original geometry nearby
or for high camera angles, wind, animation or changing light.

## Author native USD without a scene conversion

For existing layers, use `blinder_usd_stage` with `action: "compose"`,
`output_usda` and `sublayers` ordered strongest first. Use a distinct
output path. With OpenUSD installed, the first local layer with an
explicit rate supplies the root clock. `timeCodesPerSecond` and
`framesPerSecond` can differ. Blinder converts the layers' explicit
start and end times to root time codes and takes their union. It does
not infer a range from keys or rewrite the sources. Missing files do
not contribute timing. Use `action: "inspect"` to check the resolved
values; without OpenUSD the text writer cannot infer a clock.

`blinder_create_stage` writes a new `.usda` or `.usdc` under an existing
directory. Define parents first and select a root prim as the default.
For example, to move a camera one metre in one second:

```json
{
  "output_path": "shot.usda", "default_prim": "/Shot", "fps": 24,
  "prims": [
    {"path": "/Shot", "type": "Xform"},
    {"path": "/Shot/Camera", "type": "Camera", "focal_length": 35,
     "xform_ops": [{"op": "translate", "time_samples": [
       {"time": 0, "value": [0, 1, 3]}, {"time": 24, "value": [1, 1, 3]}
     ]}]}
  ]
}
```

The default is Y-up and one metre per unit. Transform operations are
ordered; angles use degrees and `orient` uses `[w,x,y,z]`. Use `Mesh`
with `subdivision_scheme: "none"` for polygons, `Points`, linear or cubic
`BasisCurves`, analytic shapes (`Cube`, `Sphere`, `Plane`, `Cone`,
`Cylinder`, `Capsule`, `Cylinder_1`, `Capsule_1` with optional
`dimension_samples`), `SphereLight`, `DistantLight`, `CylinderLight`,
`DomeLight`, and `DomeLight_1`. For area lighting use `RectLight` with
`width` and `height`, or `DiskLight` with `radius`.
Sizes are in local stage units, before transforms. Area lights emit along
local −Z; `CylinderLight` lies along local X. To apply a color temperature,
set `enable_color_temperature: true` and `color_temperature` in kelvin
(1,000–10,000). Define `Class` prims and attach `inherits` or `specializes`
targets to compose LIVRPS overrides. See the
[stage example](tests/blinder/usd_author_test.py) for indexed face-varying
UVs, vertex colors, relationships and typed game attributes. Transforms,
custom attributes, analytic dimensions and point positions can vary over
time. Use `blinder_override_stage` (with `refresh_shape_extent: true` when
overriding analytic shape dimensions) for edits to existing files.

For the remaining OpenUSD schema families — `UsdGeom` curves/NURBS/TetMesh
and APIs, `UsdShade`, `UsdLux` filters and light APIs, `UsdVol`
OpenVDB/Field3D volumes, `UsdPhysics`, `UsdVol` `ParticleField` / 3D
Gaussian Splats, `UsdRender`, `UsdMedia` (including 26.11 `AuthorshipAPI`),
`UsdUI`, `UsdLod`, `UsdProc`, `UsdHydra` (including 26.11 `HydraPrimAPI`),
`UsdRi`, `UsdSemantics`, and `UsdProfiles` (`ClaimsAPI`) — see
[usd_geom_lux_shade_test.py](tests/blinder/usd_geom_lux_shade_test.py) and
[usd_domain_schemas_test.py](tests/blinder/usd_domain_schemas_test.py) for
complete `blinder_create_stage`, `blinder_override_stage`, and
`blinder_inspect_usd_stage` payloads validated against OpenUSD 26.08 and
26.11.

To reuse that camera at a different rate, create another stage:

```json
{
  "output_path": "cut.usdc", "default_prim": "/Take",
  "fps": 24, "time_codes_per_second": 48,
  "prims": [
    {"path": "/Take", "type": "Reference", "asset_path": "shot.usda",
     "target_prim": "/Shot/Camera", "offset": 6, "scale": 0.5}
  ]
}
```

`Reference` and `Payload` keep the source schema and write relative paths
from the output folder. Omit `target_prim` to use the asset's default prim.
An arc may override matching custom attributes of the same type and
variability. `Payload` lets downstream readers defer loading the target.
The inferred range includes local samples and mapped authored source ranges,
which can extend beyond one selected prim. Keep the layers together when moving them.

For this cut, 24 source time codes span 24 destination time codes:
`0.5 × 48 / 24 = 1`. The camera moves from time 6 to 30. Display `fps`
does not override an explicit `time_codes_per_second`. On each reference
or payload arc, `blinder_inspect_stage` returns the authored `layer_offset`
and the effective `time_to_stage`, including any enclosing arcs. Seek at
`time_to_stage.offset + time_to_stage.scale × source_time` with
`blinder_sample_usd_attributes`.

For a deforming `Mesh`, `Points` or `BasisCurves`, keep `points` as the
default pose. Add ordered `point_samples` with a fixed number of points.
For example, this prim moves two particles in opposite directions:

```json
{"path":"/Shot/Spray","type":"Points","ids":[71,93],"widths":[0.1,0.2],
 "points":[[0,0,0],[1,0,0]],
 "point_samples":[
   {"time":-1.5,"value":[[0,0,0],[1,0,0]]},
   {"time":0,"value":[[0,1,0],[1,-1,0]]},
   {"time":3.25,"value":[[0,2,0],[1,-2,0]]}]}
```

Use stage time codes. Blinder includes the keys in the stage range
and writes a local `extent` at each sample. A supplied extent must
enclose the default and the entire motion. Widths, IDs, connectivity
and primvars are static. Omit explicit mesh normals for deforming meshes.

For cables, paths or hair guides, supply one `points` array and the
number of controls per strand in `curve_vertex_counts`. For example:

```json
{"path":"/Model/Cable","type":"BasisCurves","curve_type":"cubic",
 "basis":"bezier","points":[[0,1,0],[0,0,0],[1,0,0],[1,1,0]],
 "curve_vertex_counts":[4],"widths":[0.02,0.01],"widths_interpolation":"varying"}
```

Linear is the default; omit `basis` for it. Open and periodic cubic
strands need at least four controls. `bezier` uses 3n+1 for an open
strand or 3n for `wrap: "periodic"`. `bspline` and `catmullRom` advance
one control at a time. For those two, `wrap: "pinned"` reaches the first
and last points with as few as two controls; do not append phantom points.
Widths are local diameters. Supply one for the whole prim,
one per strand or one per control. Use explicit `varying` for one
per segment boundary, sharing the seam on closed curves.
For periodic **linear** curves, the writer and sampler also accept
OpenUSD 26's extra boundary value per strand. In this layout parameter 1
uses that final diameter, even if it differs from the diameter at 0.
Use the same layout for every strand in a prim.

To query a composed curve without importing it, call
`blinder_sample_usd_curve` with `filepath`, `prim_path`, zero-based
`curve_index`, optional `time_code` and `parameters` such as `[0,0.5,1]`.
Each segment occupies an equal interval, **not** equal distance. Results
include world-space points and unit tangents (zero at stationary points)
in the stage's axes and units. Widths remain local before transforms.

To finish only part of a mesh, add `subset_family_type` and `subsets` to
the `Mesh` prim in `blinder_create_stage`. For example, on a three-face mesh:

```json
{"subset_family_type":"partition","subsets":[
  {"name":"Panel","indices":[0,2]}, {"name":"Trim","indices":[1]}]}
```

Use zero-based **face** indices, not vertex or corner indices. A `partition`
must cover every face exactly once. `nonOverlapping` allows gaps. Neither
permits a face in two subsets. The result lists unbound `materialBind`
children such as `/Model/Body/Trim` on `/Model/Body`.

To give several meshes or face subsets one finish, call `blinder_bind_usd_finish` with the
source `filepath`, a new `output_layer`, prim paths in `targets`, a new
`material_path` such as `/Model/Looks/Copper` and the `pbr` object returned
by `blinder_generate_surface`. Meshes need a UV primvar (`st` by default)
for texture maps. The Preview Surface uses sRGB base color, raw data maps
and OpenGL tangent normals. Height is centered at 0.5. The binder converts
`pbr.height_scale` from metres to stage units. A top-level `height_scale`
overrides it in **stage units**, including zero to disable displacement.
If neither is present the USD scale is zero. Keep the source and textures with
the stronger layer: references are relative, not embedded.

## Stream a USD animation

Use `blinder_build_usd_clips` for a long point cache, rig or other
time-sampled take. This is temporal paging of **one** animation, not a
list of independently selectable game clips. For instance:

```json
{"filepath":"spray.usdc","output_dir":"spray-stream","samples_per_clip":24}
```

Open `spray-stream/stage.usda`. Move the directory as a unit. The root
references `topology.usdc`, which keeps the original hierarchy, defaults,
relationships and single keys. `manifest.usda` declares the animated
properties so a reader need not scan the segments to discover them.
`clip-*.usdc` stores the varying values. No dependency on the original
file remains. Use a new output directory for each revision.

If the source has a `.runtime.json` next to it, Blinder verifies it,
compares the composed scene and node records, then writes a new
`stage.usda.runtime.json`. A stale sidecar stops publication. The new
sidecar hash covers `stage.usda` only, not the contents of every segment.

`samples_per_clip` counts intervals on the sorted union of multi-key
sample times, not seconds or display frames. Each segment also keeps
the surrounding keys of every property for interpolation. There can be
up to 4,096 segments. Sparse channels can gain composed sample times at
the cuts and interpolation may differ by float rounding. This trades
some additional storage for selective reads; it isn't compression.

For a bounded seek use `blinder_sample_usd_attributes`:

```json
{"filepath":"spray-stream/stage.usda",
 "paths":["/Shot/Spray.points","/Shot/Spray.ids"],
 "time_codes":[1.625,0,-1.5],"max_array_items":2}
```

The result keeps request order. Each value reports its source, such as
`valueClips` or `default`. `clip_layers` shows newly used layer identifiers,
including the manifest. Interpolation can open neighboring segments.
Request at most 128 paths and 128 times, with at most 2,048 path/time
pairs. The requested array preview size (0–256, default 8) times the
number of pairs must not exceed 32,768. Split larger reads across calls.
`blinder_inspect_stage` enumerates sample times and can read the whole take.
Use `blinder_validate_stage` before handoff: a successful isolated seek
doesn't establish that all the other files exist.

Supply one self-contained USD layer with a single root named by
`defaultPrim` (a single-layer USDZ also works). Don't supply referenced
assets, texture paths, sublayers, variants, existing clips, blocked keys
or uniform multi-key attributes. Segment the animation first and compose
materials and other layers over the result. A stronger default can hide
a weaker animation.

## Rig an existing USD asset

`blinder_bind_usd_skin` adds a new skeleton and binds meshes without
importing or copying their geometry. For example, given an `Xform`
named `/Asset`, a triangular fin and a separate rigid badge:

```json
{
  "filepath": "/work/prop.usda",
  "output_layer": "/work/rig.usdc",
  "skeleton_path": "/Asset/Rig",
  "joints": [
    {"joint": "Base", "translation": [1, 0, 0]},
    {"joint": "Base/Tip", "translation": [2, 0, 0]}
  ],
  "bindings": [
    {"mesh_path": "/Asset/Fin", "weights": [
      [{"joint": "Base", "weight": 1}],
      [{"joint": "Base", "weight": 0.25}, {"joint": "Base/Tip", "weight": 0.75}],
      [{"joint": "Base/Tip", "weight": 1}]
    ]},
    {"mesh_path": "/Asset/Badge", "rigid_joint": "Base/Tip"}
  ]
}
```

The parent becomes a `SkelRoot` in the output layer only. Supply joint
paths parent first. Rest translation is relative to the parent joint in
stage units, so the tip above pivots at `(3,0,0)` in skeleton space.
Optional `rotation_xyzw` and positive `scale` default to identity.
Use one row per mesh **point**, with one to eight distinct positive
influences summing to one. A rigid binding uses a single constant index
and weight irrespective of mesh size. The tool computes bind matrices
from the rest poses and the transforms below the root. Use static
meshes without existing skin bindings, animated local transforms or
transform-stack resets. To animate the result, pass `rig.usdc` as the
input to `blinder_edit_usd_motion` with `new_takes` as below.

For a fitted skin, replace the entire fin binding with:

```json
{
  "mesh_path": "/Asset/Fin",
  "max_influences": 2,
  "weight_locks": [
    {"vertices": [0], "weights": {"Base": 1}},
    {"vertices": [2], "weights": {"Base/Tip": 1}}
  ]
}
```

This solves the same harmonic field as `blinder_rig`, here using the
polygon edges in skeleton space. The USD influence cap defaults to four
and accepts one to eight. The solver needs a lock on every island and
nonzero edge lengths. It rejects unseeded islands and nonconvergence
instead of assigning a nearest joint. Split large meshes above 32 million
points × participating joints. Subdivision holes are not supported.

For expressions, a binding can include e.g.
`"blend_shapes": [{"name": "Flex", "point_indices": [2], "offsets": [[0.1, 0, 0]]}]`.
Offsets are local displacements before skinning. Supply strictly increasing
point indices or omit them and give one offset per point. Each name must
be a free child identifier of its mesh. Reuse it on several meshes to
drive their targets with one weight. These are position deltas only.

## Revise a native UsdSkel take

Use `blinder_inspect_stage` to find the `SkelAnimation` prim. Read its
**local** channels with `blinder_sample_usd_motion` before editing:

```json
{
  "filepath": "/work/coat/stage.usda",
  "animation_path": "/root/SableCoat/SableCoat/SableCoatAction",
  "joints": ["Waist/Hem", "Waist"],
  "time_codes": [6.5, 7, 7.5]
}
```

Each sample gives `translation`, `rotation_xyzw` and `scale` arrays in
the requested joint order, and `weight` in `blend_shapes` order. Omit
both selectors to discover all channels. Times are stage codes, not
seconds. Use full joint tokens, not leaf names or indices into a mesh's
skin. Rotations here are **XYZW** for direct reuse in the editor; the
generic USD attribute inspector reports the USD real component first.
Request up to 256 times and 16,384 channel-time pairs.

For example, to raise Sable's coat at code 7 by 20 mm and close the
eyes at the same instant, call `blinder_edit_usd_motion`:

```json
{
  "filepath": "/work/coat/stage.usda",
  "output_layer": "/work/coat/revision.usdc",
  "bounds": {"root_paths": ["/root/SableCoat", "/root/Pelvis/Spine/Chest/Neck/Head/Eyes"]},
  "edits": [
    {"animation_path": "/root/SableCoat/SableCoat/SableCoatAction",
     "time": 7, "joint": "Waist", "translation": [0, 0, 0.794]},
    {"animation_path": "/root/Pelvis/Spine/Chest/Neck/Head/Eyes/Skel/Anim",
     "time": 7, "blend_shape": "Blink", "weight": 1}
  ]
}
```

Values **replace** local components. The original translation here was
`[0, 0, 0.774]` in this rig's joint space. Translation uses stage units,
`rotation_xyzw` must be a unit quaternion and `scale` uses USD half
precision. The output is a new stronger layer referencing the input.
USD does not merge individual keys across layers: the editor writes all
composed samples of each touched array, keeping its other channels.
Untouched properties still resolve from the original layers and clips.
New knots for different joints are interpolated on each track's own
timeline. Default-only arrays use the authored playback endpoints as
anchors when available. For an isolated change, also supply the original
values at either side if they are not already keyed there.

To start a **different** action instead of modifying existing keys, use
`new_takes` in the same operation. Bind one new child action per skeleton:

```json
{
  "filepath": "/work/coat/stage.usda",
  "output_layer": "/work/coat/lift.usda",
  "time_range": [1, 9],
  "new_takes": [{"skeleton_path": "/root/SableCoat/SableCoat",
                 "animation_path": "/root/SableCoat/SableCoat/Lift"}],
  "edits": [{"animation_path": "/root/SableCoat/SableCoat/Lift",
             "time": 5, "joint": "Waist", "translation": [0, 0, 0.788]}]
}
```

The new binding starts with joint rest transforms and zero expression
weights, not a copy of the prior animation. Rest transforms must be
representable by UsdSkel TRS. The original action remains in the source.
`time_range` sets the output stage's playback range for **all** prims;
omit it to inherit an existing range. It is required for new takes on
stages with no authored range. The editor rejects unresolved dependencies,
instance-proxy edits, duplicate component keys and unknown tokens. Limit
each call to 4,096 edits, 65,536 source keys per touched property and
one million array elements across written samples. Verify posed points
with `blinder_sample_usd_vertices`. Regenerate runtime sidecars separately.

When motion changes, a viewer using a cached box can cull a visible character.
Use `bounds` to replace the `extent` on each listed `SkelRoot` in the
same layer. Each box encloses all the root's polygon meshes, including
unbound and hidden siblings, in root-local stage units. The editor samples
the default pose, playback endpoints and in-range joint, shape, transform
and point keys. It subdivides intervals longer than `max_step` (default
0.5 time codes). One static union avoids interpolating boxes across a
rotation. It only covers the **sampled** poses. Reduce `max_step` for fast
turns and add `padding` on all sides in stage units (default zero) for
extra clearance. Shader displacement is not evaluated.

This requires an authored playback range, mesh points at default time,
no nested roots, no reset transforms below the root and no conflicting
model `extentsHint` on the root or its ancestors. Limits: 4,096 timed poses
per root, four million points per mesh and 16 million point evaluations
per call. Unlisted roots and calls without `bounds` keep prior extents;
include every root affected by a shared action.

## Package a composed USD stage

Call `blinder_package_usdz` on the strongest `.usd`, `.usda` or `.usdc`
layer. For example, bind a finish above a value-clip stage, then package
the look layer with the sibling `maps/` and `clips/` directories:

```json
{"filepath":"/work/shot/looks/copper.usda",
 "project_root":"/work/shot","output_dir":"/work/publish/shot-01"}
```

Open `asset.usdz` in the new directory. Blinder follows USD dependencies,
not everything under `project_root`. The root defaults to the input's
parent. Use trusted local projects: OpenUSD resolves dependencies before
Blinder checks their inclusion. This is not a filesystem sandbox.

The archive keeps the layer structure; OpenUSD may rewrite paths and
member names. Blinder reopens it and checks resolution inside the archive,
the member list, uncompressed 64-byte alignment, non-layer file hashes
and installed validators. Missing dependencies, files outside the project,
failed checks or an existing destination stop publication. If the **input
root** has a verified `.runtime.json`, the new sidecar covers the entire
archive. Save the returned `sha256` separately.

Use loose files for incremental editing and a generic USDZ for handoff.
The [animated mesh test](tests/blinder/usd_deform_test.py) checks six
texture maps and clip-backed positions after relocation. The
[courier test](tests/blinder/usd_clips_test.py) also packages a nested
USDZ payload. Omit `profile` for a generic USDZ handoff. Pass
`profile: "realitykit"` to check the packaged USDZ for Xcode, Quick Look,
and visionOS: UsdPreviewSurface or supported MaterialX shaders, bundled
PNG/JPEG/EXR/AVIF textures, Y-up meters, UVs on textured meshes, at most
four skin influences per vertex, and the joint, blendshape, and texture
budgets. `blinder_verify_delivery` accepts the same profile, including a
`package_usdz` directory that has no `delivery.json`. These checks do not
play the asset in Quick Look. Use `blinder_publish_asset` for scene-based delivery.

## Convert a USD point cache to an animated GLB

For engines without a USD value-clip reader, give `blinder_compile_usd_morph`
one animated mesh from a trusted USD, USDA, USDC or USDZ. For example:

```json
{
  "filepath": "/work/gale.usdz",
  "prim_path": "/Gale/Flag",
  "output_path": "/work/flag.glb",
  "max_targets": 8,
  "max_error_m": 0.0005,
  "max_normal_degrees": 3,
  "budgets": {"max_triangles": 2500, "max_draws": 1, "max_textures": 3},
  "allow_displacement_loss": true
}
```

This creates a derivative, not a scene round trip. Blinder picks source
poses for target positions. `normal_fit` is `source` when their smooth
normals suffice or `refitted` when Blinder fits the normals over the
whole take and normalizes each target before export. One LINEAR weight
track drives positions, smooth normals and, for textures, tangents.
The first point key becomes time zero. Static ancestor transforms are
baked into Y-up metres. The tool
checks the encoded tracks against the composed USD at every point key
and interval midpoint. It rejects an over-budget result or an existing
output. The maxima are sampled errors, not continuous or GPU guarantees.
For large changes in surface angle between keys, sample the source motion
more densely.

Set `max_targets` from 1 to 32 (default 8) **before** fitting. Check
`weight_range` against the player: clamping negative weights or values
above one changes the motion. `max_active_targets` counts the largest
union of nonzero weights across adjacent keys, including targets that
overlap only during interpolation. Some engines reserve slots for all
`targets`. Babylon.js 9.39.0 in vertex attribute mode can drop weights
beyond eight active targets. Check device attribute limits separately:
a textured target adds position, normal and tangent streams. Even if the
loop closes exactly, enable looping in the player.

Use 2–512 point keys, at most four million point-key pairs, a fixed
triangle or quad mesh with `subdivisionScheme = "none"`, and no holes,
authored normals, skinning, animated transforms or material subsets.
Quads split on the first-to-third diagonal. Smooth normals are computed
before splitting indexed `st` seams. The GLB carries static scalar
`game:` attributes as **node extras**, not a new runtime registry.
Other primvars, scene hierarchy and unrelated prims are outside this
conversion. Supply either an unbound mesh or the six-map Preview Surface
from `blinder_bind_usd_finish`. Base color, tangent normals and packed
occlusion/roughness/metallic travel inside the GLB. Split mirrored UV
charts first. The generated tangents follow the mesh's U direction;
they are not a MikkTSpace bake. Check normal maps in the target engine:
Three.js 0.187.0 does not apply tangent morphs. Core glTF has no
displacement slot; keep the USD source and inspect `losses`.

## Edit glTF without a scene conversion

1. Call `blinder_inspect_gltf` with `filepath`, `resources: true` and
   `section: "meshes"`. Page any table named in `counts` using `start`
   and `limit`. Primitive attributes are accessor indices, not vertex data.
2. Pass `filepath` and `index` to `blinder_read_gltf_accessor`. Follow `next`
   as the next `start`. Each row is one element, even for scalars. Matrices
   are column-major. `raw: true` skips integer normalization. The reader
   handles interleaved, sparse, meshopt and Draco triangle data. If multiple
   compressed primitives share an accessor descriptor, pass both `mesh`
   and `primitive` indices from inspection. Each call decodes the compressed
   mesh once per buffer view and converts only requested rows. The 256 MiB
   data budget counts compressed Draco payloads and the declared sizes of
   requested streams, not the decoder's internal working memory.
   External files must be inside the source directory.
3. Use `blinder_derive_gltf` to write a **new sibling** with the same suffix.
   Pass `sha256` as `expected_sha256` and `resource_sha256` as
   `expected_resources`. `strict: true` also refuses opaque extensions.
   Source files and binary chunks stay intact. Shared external resources
   remain shared: these hashes check the edit, not future changes.

To add a selectable finish, include this field in `blinder_derive_gltf`:

```json
{"variants":[{"name":"Patina","bindings":[{"mesh":0,"primitive":1,"material":3}]}]}
```

Indices refer to existing meshes, their local primitive slots and the
material table. The new `KHR_materials_variants` entries leave fallback
materials and existing mappings intact. Inspect the sibling, then pass
`variant: "Patina"` in a **separate** edit to make those materials the
default for viewers without a selector. Unmapped primitives stay as-is.

To adjust texture placement without rewriting UV geometry, pass
`texture_transforms` on a material in `blinder_derive_gltf`:

```json
{"materials":[{"index":0,"texture_transforms":{
  "baseColorTexture":{"scale":[-1,1],"offset":[1,0],"texCoord":1},
  "normalTexture":{"rotation":0.2}
}}]}
```

This merges `KHR_texture_transform` into existing base color, metallic-roughness,
normal, occlusion or emissive slots. Rotation is in radians. Each primitive
using the material, including variants, needs the selected UV set (here
`TEXCOORD_1`). The original UV index remains the fallback. Specify the
same transform on all maps that must stay registered. An engine ignoring
this extension uses the original placement.

To adjust a shot, inspect `section: "cameras"` and `section: "lights"`.
Use the indices in those tables, **not** the node indices. For example,
include these fields in a derivation to narrow a perspective camera's
vertical field of view and adjust an existing spotlight:

```json
{
  "cameras": [{"index": 0, "perspective": {"yfov": 0.5, "znear": 0.25}}],
  "lights": [{"index": 2, "intensity": 16, "range": 9,
              "spot": {"innerConeAngle": 0.25, "outerConeAngle": 0.5}}]
}
```

Angles are radians. Edits affect every node sharing that definition.
Use `orthographic` for an orthographic camera. `KHR_lights_punctual`
supports linear RGB `color` and `intensity` on directional, point and spot
lights; only point and spot lights have `range`. Static edits cannot change
the type or overwrite an animated property.

For a layered finish, pass a material index and the physical factors to
merge. For example:

```json
{
  "materials": [{"index": 0, "extensions": {
    "KHR_materials_clearcoat": {"clearcoatFactor": 0.8, "clearcoatRoughnessFactor": 0.12},
    "KHR_materials_anisotropy": {"anisotropyStrength": 0.4, "anisotropyRotation": 1.57}
  }}]
}
```

This retains existing texture bindings and required flags. New layers are
optional; design the core PBR fallback for engines that ignore them. Supply
transmission with volume, and volume with dispersion. `KHR_materials_diffuse_transmission`
accepts `diffuseTransmissionFactor` and `diffuseTransmissionColorFactor`.
`KHR_materials_retroreflection` accepts `retroreflectionFactor`, optional
`retroreflectionRoughnessFactor`, and `retroreflectionTexture` (`index`, optional
`texCoord`). The pinned Khronos schema defines the factor and the texture;
roughness is stored when supplied so a later strict edit does not drop it.
Archived `KHR_materials_pbrSpecularGlossiness` accepts `diffuseFactor`,
`specularFactor`, `glossinessFactor`, and their texture infos on a material that
is not also using metallic-roughness extension layers.

`extension_edits` merges vendor payloads (`ADOBE_materials_*`, `AGI_*`,
`CESIUM_primitive_outline`, `EXT_lights_ies`, `EXT_lights_image_based`,
`EXT_mesh_manifold`, `EXT_mesh_primitive_edge_visibility`,
`EXT_mesh_primitive_restart`, `EXT_texture_astc`, `FB_geometry_metadata`,
`GODOT_single_root`, `GRIFFEL_bim_data`, `MPEG_*`, `MSFT_lod`, `MSFT_packing_*`,
`MSFT_texture_dds`, `NV_materials_mdl`) at the root, scene, node, mesh, primitive,
material, texture, image, buffer, bufferView, accessor, or animation. Named fields
replace that field and leave the rest of the object, `extensionsUsed`,
`extensionsRequired`, and extra accessors in place. `GODOT_single_root` is only a
flag on `extensionsUsed`. `splats` writes `KHR_gaussian_splatting` on a `POINTS`
primitive (`kernel`, `colorSpace`, `sortingMethod`, `projection`, and
`KHR_gaussian_splatting:` or underscore `_ROTATION`, `_SCALE`, `_OPACITY`,
`SH_DEGREE_*_COEF_*` attributes). `interactivity` appends or edits
`KHR_interactivity` graphs, including `declarations`, `nodes`, `variables`,
`events`, `types`, and the selected `graph` index. `migrate_xmp` copies legacy
`KHR_xmp` packets into `KHR_xmp_json_ld` and retargets packet indices. Archived
`KHR_techniques_webgl` is reported and kept through unrelated edits; Blinder does
not author technique programs. `blinder_inspect_gltf` reports these objects in
`extension_report`, including a flag that exists only in `extensionsUsed`.

Node edits also accept optional `KHR_node_visibility`, `KHR_node_selectability`,
and `KHR_node_hoverability` boolean flags under `nodes[].extensions`, and
top-level `xmp` appends a `KHR_xmp_json_ld` packet targeting `asset`, `scene`,
`node`, `material`, or `mesh`. Use `blinder_export_asset` with
`profile: "gltf_webp"` for `EXT_texture_webp` deliverables. Inspect `materials`
or `nodes` again after writing. A loader can expose factors without rendering them.

For example, include this field in a derivation to animate a node's local
translation in glTF metres, without changing the other clips:

```json
{
  "add_animation": {
    "name": "Rise",
    "channels": [{
      "path": "/nodes/2/translation",
      "times": [0, 0.5, 1],
      "values": [[0, 0, 0], [0, 0.25, 0], [0, 0, 0]]
    }]
  }
}
```

Use the returned `added_animation` index with `blinder_sample_gltf` and
`seconds: [0, 0.25, 1]`. It samples local TRS, morph weights and selected
`KHR_animation_pointer` material factors, not skinned world positions.
Rotations are XYZW. `CUBICSPLINE` takes in-tangent, value and out-tangent
vectors per key. A static edit to an animated property is refused.

The same `add_animation` can target an existing perspective `yfov` or an
existing punctual-light `color` or `intensity`. Use the definition index
from `section: "cameras"` or `section: "lights"`, not a node index:

```json
{
  "add_animation": {
    "name": "Iris",
    "channels": [
      {"path": "/cameras/0/perspective/yfov", "times": [0, 1], "values": [[0.7], [0.4]]},
      {"path": "/extensions/KHR_lights_punctual/lights/2/intensity", "times": [0, 1], "values": [[8], [40]]},
      {"path": "/extensions/KHR_lights_punctual/lights/2/color", "times": [0, 1],
       "values": [[1, 0.95, 0.85], [1, 0.7, 0.4]]}
    ]
  }
}
```

The static property must already be on that camera or light. `yfov` keys
are radians inside `(0, pi)`. Light `color` keys are linear RGB triples in
`[0, 1]`. `intensity` keys are nonnegative. `blinder_sample_gltf` returns
these pointer paths with the other sampled channels. For cubic material,
camera and light tracks, Blinder checks both the stored values and the
extrema between keys before writing. If a curve overshoots, reduce the
affected tangent (in units per second) or switch to `LINEAR`.

### Check glTF motion between keys

Use `blinder_sample_gltf` to inspect the file without importing it. Times
are seconds, rotations are XYZW and node values are local. For example,
this channel moves a node 0.5 m along X at one second, even though both
keys are at the origin:

```json
{
  "path": "/nodes/0/translation",
  "interpolation": "CUBICSPLINE",
  "times": [0, 2],
  "values": [
    [0, 0, 0], [0, 0, 0], [1, 0, 0],
    [-1, 0, 0], [0, 0, 0], [0, 0, 0]
  ]
}
```

Pass it in `add_animation.channels`. Each group is **incoming slope,
value, outgoing slope**. Supply slopes per second, not per frame or
per segment. Keep the signs of cubic quaternion keys and their slopes:
negating a key can change the path. For a shorter cubic channel, the
writer adds flat holds out to zero and the clip end so players that
extend tracks don't reuse an endpoint slope.

Use `blinder_import_asset` when you need to edit the scene or compare
its evaluation to the file. Import converts slopes to scene axes and
frame units. A glTF `LINEAR` rotation follows the shortest spherical arc.
Blinder fits wide arcs with independent slopes at the keys and up to
eight segments per turn of 180°, independent of the frame rate. Compare
the evaluated directions, not the number of keys or the raw quaternion
components. Check `reports` for morph ranges outside `[-10, 10]`:
scene playback clips at these limits even if only the curve between keys
exceeds them. Sampling the source file does not impose the slider limits.

For a GLB with an embedded `KHR_texture_basisu` alternative and a PNG
fallback, use the `gltf_ktx2` export profile. Check profile availability
first; it needs the libktx bridge. By default, `blinder_import_asset`
chooses the ordinary source if present. Pass
`"options": {"import_ktx_texture": true}` to inspect the compressed
version instead. A Basis-only texture needs no preference. Import
decodes the highest-resolution mip into a packed RGBA8 image; color
slots use sRGB and data slots use Non-Color. This does not preserve the
compressed payload or predict which GPU format a game engine will use.

`gltf_ktx2` writes the full mip chain down to 1 × 1 for newly encoded
textures. Both base dimensions must be positive multiples of four; they
need not be powers of two. Color mips average in linear light with alpha
weighting, packed data maps filter channels independently, and tangent
normals are renormalized. This does not preserve a specific alpha-test
coverage. To export just the base with a non-mip sampler, pass
`"options": {"export_ktx_mipmaps": false}`. Existing KTX2 payloads copied
through unchanged are not refiltered.

For a memory budget, tell `blinder_analyze_realtime` which format the
engine will transcode to. For example, to allow 16 MiB of texture data:

```json
{
  "filepath": "/work/prop.glb",
  "basis_target": "bc7_rgba",
  "budgets": {"max_resident_bytes": 16777216}
}
```

Choose `bc7_rgba`, `etc2_rgba`, `astc_4x4_rgba` or `rgba8`. Analysis
counts the selected `KHR_texture_basisu` image, not its PNG fallback.
For 2D ETC1S and UASTC it counts tightly packed blocks at each stored
mip, including a whole block for a 1 × 1 compressed level. This is a
header-based estimate, not a transcode, device capability check or
measurement of driver allocations. Without a target, Basis residency
is unknown and a required residency limit fails.

Pass the same top-level `basis_target` to `blinder_plan_delivery` and
`blinder_publish_asset` with `profile: "gltf_ktx2"`. The target is saved
in the manifest for `blinder_verify_delivery` budget rechecks; it does
not change the exported bytes. For streaming, supply it separately to
`blinder_compile_actors` and `blinder_analyze_world_path`. The latter
remeasures both static and moving assets for the requested platform.

To re-export editable quaternion curves without baking every frame, use
`blinder_export_asset` with these options on a compatible rig:

```json
{
  "filepath": "/work/motion.glb",
  "profile": "gltf_glb",
  "options": {
    "export_animation_mode": "ACTIONS",
    "export_force_sampling": false,
    "export_apply": false
  }
}
```

The exporter preserves the relative signs of cubic keys and transforms
the slopes without normalizing them. A fitted spherical arc can come
back as `CUBICSPLINE`. For `gltf_meshopt`, unsampled key times and cubic
rotation triples use lossless buffer compression. Positions and other
tracks can still be quantized. Compare world-space vertices between keys
with `blinder_sample_gltf_vertices` on both files; node indices can change.
Use sampled export for constraints or curves that require baking. A parent
transform with shear cannot in general be reproduced by rotation alone.

For a glTF rig, omit `options.bone_heuristic` for the default round-trip
axes. To aim bones toward their children, call `blinder_import_asset`
with, for example:

```json
{"filepath": "/work/rig.glb", "options": {"bone_heuristic": "FORTUNE"}}
```

An off-axis bone can turn unequal XYZ scale into shear, which the pose
channels cannot store. `FORTUNE` checks the rest scale, animation keys
and cubic slopes across all clips before choosing a fixed axis for each
joint. If necessary it aligns that joint to local axes and names it in
`reports`. An affected leaf need not redirect its parent. A rotation
within a plane whose two axes scale equally can keep its original aim.
Use `TEMPERANCE` to prefer local axes throughout. All three options work
with `--no-python`.

The tested pointer paths cover base color (including alpha on a blended
material), metallic, roughness, emission, point-light color and intensity,
and perspective `yfov`. Blinder approximates the angular curve with a
variable number of lens keys; compare vertical angles, not key counts or
focal lengths. These checks don't establish equivalent playback for
coupled texture offsets, orthographic magnitudes, spot cone ratios or
reciprocal volume attenuation.

### Probe a moving vertex without importing the scene

Use `blinder_sample_gltf_vertices` on the actual delivery, including with
`--no-python`. For example, on the eight-target Gale flag this checks a
pin and two free corners at the opening pose and two later times:

```json
{
  "filepath": "/work/gale.glb",
  "node": 0,
  "primitive": 0,
  "vertices": [0, 48, 1224],
  "animation": 0,
  "seconds": [0, 0.5, 1]
}
```

Read `positions[time_index][vertex_index]` in request order. The first
point stays at `[0, -0.5, 0]` metres. Half a second in, the second is
approximately `[1.542, -0.556, 0.118]`. glTF world coordinates are Y up;
compare `[x, -z, y]` to an imported Z-up scene in metres.

Find the node and its mesh with `blinder_inspect_gltf`. `node` is the
mesh **node**, not the mesh or skin number. `primitive` defaults to zero.
Use row indices into that primitive's `POSITION` accessor, not offsets
into a triangle index buffer. For `EXT_mesh_gpu_instancing` also pass
the zero-based `instance`. Omit `animation` to use the static pose,
including node morph weights in preference to mesh defaults. Otherwise,
tracks hold their first and last values outside their time range.

The probe applies position deltas before skinning, combines the joint
influence sets and evaluates joint ancestors with the inverse binds.
It returns positions, not normals, material displacement or rendered
pixels. It doesn't simulate a player's limit on active morphs or joints.
Request at most 1,024 rows, 256 times and 16,384 row-time pairs per call.
For a large hierarchy or many animated channels, split the times or the
selection further. Vertex probes automatically resolve the selected
primitive's Draco stream. GPU-instanced skins aren't supported by this path.

For USD use `blinder_sample_usd_vertices` with an absolute composed mesh
path and indices into `points`. For example, on Sable's weighted coat:

```json
{
  "filepath": "/work/usd/asset.usdz",
  "prim_path": "/root/SableCoat/CoatTail/CoatTail_Mesh",
  "vertices": [0, 17, 37],
  "time_codes": [1, 6.5, 19, 30.5, 43.5]
}
```

The result uses the **same Y-up world metres** and request order as the
glTF probe, even on Z-up stages. It evaluates the control points before
subdivision, regardless of mesh visibility. Use `time_codes_per_second`
and the clip start to align times: here Walk starts at 1 and Wave at 25,
so code 30.5 is `(30.5 - 25) / 24` seconds into Wave. Do not assume
matching vertex indices across files: seams can split one USD point into
several glTF rows. Establish correspondence once at rest and reuse it.
The same request limits apply, plus four million evaluated mesh points
summed over all requested times. Split long clips into smaller requests.

### Instance repeated meshes

For repeated static triangles, set `nodes: [{"index": 2, "instances":
[{"id":"oak.1","translation":[0,0,0]},{"id":"oak.2","translation":[4,0,0]}]}]`.
This requires `EXT_mesh_gpu_instancing` in the player and replaces the
node's original draw. Positions are relative to the node. Instance order
maps to `node.extras.blinder_instances.ids`. For players that misread
`sparse_interleaved` streams, `dense_sparse: true` appends dense copies
of sparse accessors (up to 32 MiB before base64). This increases file size.

## Publish a stylized mesh

Pass the `files.document` from `blinder_generate_style` to the game delivery:

```json
{
  "profile": "gltf_game",
  "output_dir": "/work/ink-game",
  "style_bakes": {
    "Ink": {"style_path": "/work/ink.style.json", "light_local": [-0.6, 0.75, 0.45], "godot_material": true}
  }
}
```

`Ink` is the source material name. Start with opaque, untextured core
materials, vertex normals, no vertex colors and a free second UV channel.
The GLB uses `KHR_materials_unlit` and a nearest-filtered palette. The
direction **toward** the light is local to each mesh in glTF Y-up axes.
Lighting is frozen at the base pose: no relighting, rim, highlights or
brush grain. The manifest records the replacements and losses.

For dynamic lighting, `godot_material: true` also writes portable Godot 4
resources. Copy the delivery and [adapter](scripts/blinder_agent_kit/blinder_styles.gd)
into the project, import the resources, then call
`preload("res://blinder_styles.gd").apply(model, "res://ink-game")`.
Keep `delivery.json` in exported builds. The result is the surface count,
or −1 if a binding cannot be resolved; the GLB stays usable on its own.

For a source project, a third argument of `true` verifies the GLB and
shader resources against the trusted manifest before applying overrides.
Call `restore(model)` to return to portable bands without removing later
application overrides. For an ink stroke, add
`"outline": {"width_px": 1.8, "color": [0.075, 0.063, 0.129]}` beside
`godot_material`. This adds a back-face pass per outlined surface, outside
the GLB budget. Split normals or open geometry can break the line.
`courier.py --styles /work/ramps` prints the seven style requests used in
the [animated example](tests/blinder/courier_style_test.py).

## Make a custom surface

`blinder_compose_surface` takes up to 16 layers, bottom to top. For example,
start with brushed metal and add a raised paint pattern from a provider or
a Python-generated mask:

```json
{
  "output_dir": "/work/painted",
  "resolution": 512,
  "pack": "orm",
  "layers": [
    {"base_color": "/work/brushed/base_color.png", "metallic": 1,
     "roughness": "/work/brushed/roughness.png", "height": "/work/brushed/height.png"},
    {"mask": "/work/paint.png", "base_color": [0.06, 0.42, 0.34],
     "metallic": 0, "roughness": 0.38, "height": 0.75}
  ]
}
```

Supply square PNGs at the requested resolution. Color constants are linear
RGB, color images are sRGB. Masks, height, metallic and roughness use linear
values or a PNG's red channel. Alpha is ignored. White replaces only the
supplied channels; black keeps the layer below. Roughness blends in squared
space. Normals and local occlusion come from the combined height. Set
`tileable: true` only for inputs with matching opposite edges. Pass the
returned `pbr` to `blinder_revise_materials`.

For physical relief, set `height_scale` to the full height range in
metres and `span_m` to the width of the square tile in metres. Supply
`height` on the base layer; 0.5 means no offset. For example, with
`height_scale: 0.001` and `span_m: 0.04`, raising the paint from 0.5 to
0.75 adds 0.25 mm on a 40 mm tile. Blinder derives the tangent normals
from that slope. For artistic control, omit both and use `normal_strength`.

For a lower-resolution tier, pass the six `files` from the master finish,
a new `output_dir` and a `factor` of 2, 4 or 8 to `blinder_downsample_surface`.
Also pass `height_scale` from the source `pbr` if present. The PNGs alone
do not specify the physical range.
It filters color in linear light, normalizes tangent normals and folds
unresolved normal variation into roughness. Set `tileable` for matching edges.

## Bring your own generator

Call `blinder_generate_image` for a reference sheet, concept image, or tileable texture. Point `BLINDER_IMAGE_GEN_URL` at a local HTTP endpoint, or `BLINDER_IMAGE_GEN_CMD` at a local CLI. The tool accepts `prompt`, optional `negative_prompt`, `width`, `height`, `seed`, `tileable`, `reference_image`, and `output_path`. `load_image`, `material`, and `object` attach the image to the current scene. With no generator configured the tool returns `ok: false` and does not stop the server. Register [`providers/image_gen.py`](scripts/blinder_agent_kit/providers/image_gen.py) when the same backend should also run as a provider job.

When `BLINDER_PROVIDERS` is unset, Blinder discovers adapters in the agent kit. Set `BLINDER_PROVIDERS` to the absolute path of a local registry to override or add providers. A trusted
executable can run a procedural tool, call a model or wrap an existing
pipeline. Only the host configures commands. The server does not select a
vendor or supply credentials. Providers can read input files and may send
data to external services. The [provider protocol and offline examples](scripts/blinder_agent_kit/providers/README.md)
cover mesh, finish, motion and replay. Job provenance includes input, output,
executable and script hashes. Declare model weights and other indirect inputs
explicitly, or bump the provider version when they change.

## Connect, inspect, and persist 2.0 scenes

The development catalog advertises **274** MCP tools: **62** core tools
and **212** production tools registered from
`scripts/modules/blinder/ops_registry/`. Shared material writers live in
`material_common.py`. Compact stdio remains the default client snippet.
`--profile`, `--strict-profile`, `--compact`, and `--compact-schemas`
limit or shorten that catalog.

For Streamable HTTP:

```bash
blinder -c mcp --transport http --host 127.0.0.1 --port 8765 --auth-token "$TOKEN"
```

POST JSON-RPC to `/mcp`. Keep `Mcp-Session-Id` after initialize. Send
`Authorization: Bearer` when a token is configured. SSE progress frames
are `event: message` when the client accepts `text/event-stream` and the
request carries a `progressToken`. Untrusted browser `Origin` values
receive HTTP 403. HTTP accept threads queue scene work onto the main
thread. Poll `GET /jobs` or `GET /jobs/{id}` (or call `blinder_session_jobs`)
for queued/running/done/failed status while a render, bake, or solve runs.
Send `Blinder-Async: 1` to return a job id immediately. `blinder_run_pipeline`
runs a step DAG with content-hashed caching and named checkpoint branching.

`blinder_diff_scene` compares two Scene IR sources, or a saved document
against the live scene. `blinder_visual_qa` scores `render_path` against
`reference_path` with SSIM, edge alignment, silhouette IoU, RGB color
distance, PSNR, and MAE. Optional `thresholds` set `passed`. Optional
`diff_output_path` writes a difference heatmap PNG.

`blinder_verify_delivery` accepts opt-in `profile` values `realitykit`,
`webgl`, `unreal`, `unity`, and `print3d`. Aliases include `threejs`,
`ue5`, `urp`, and `stl`.

Scene IR `schema_version` `"1.1"` keeps `"1.0"` files valid and adds
`lookdev`, `cameras[]` optics and DOF, `motion_blur`, CAD `solids`
(`sketches`, `bodies`, `mates`, datums, face tags), `metadata`, and
`simulation`. Starter files live in
`scripts/blinder_agent_kit/templates/`, including
`cad_bracket_lookdev.blinder.json` and `product_turntable_v1_1.blinder.json`.

`blinder_cloth_sim` uses a vectorized NumPy XPBD solver with pins, wind,
and capsule collision. `blinder_fluid_domain`, `blinder_fluid_flow`,
`blinder_fluid_effector`, and `blinder_fluid_bake` run Mantaflow liquid
and gas. Liquid exports a mesh sequence to USD and GLB. Gas exports
OpenVDB grids to USD. GLB gas returns an error because glTF has no grids. `blinder_sweep` designs are `grid`, `random`,
`lhs`, and `sobol`. `blinder_contact_sheet` accepts `turntable` and
`heatmap`. `blinder_sculpt` symmetry accepts `radial`, `tiled`, and
`combo`; ops include `mirror_copy` and `break_symmetry`.

## Verify a build

```bash
bin="$PWD/install_agent/blinder"
python3 tests/blinder/smoke_test.py "$bin"
npm ci --prefix tests/blinder/consumers --ignore-scripts
python3 tests/blinder/run_suite.py --blinder "$bin" --evidence-out /tmp/interchange.json \
  tests/blinder/gltf_core_test.py:--consumers tests/blinder/gltf_animation_test.py:--consumers \
  tests/blinder/gltf_texture_transform_test.py:--consumers tests/blinder/meshopt_test.py:--consumers
python3 tests/blinder/coverage_registry.py /tmp/interchange.json --out /tmp/coverage.json
python3 tests/blinder/coverage_registry.py /tmp/interchange.json --feature KHR_animation_pointer
python3 tests/blinder/leather_test.py --require-native "$bin"
python3 tests/blinder/usd_subset_test.py --usd-python /path/to/usd-venv/bin/python "$bin"
python3 tests/blinder/delivery_test.py --consumers "$bin"
python3 tests/blinder/drafting_lamp_test.py --consumers "$bin"
python3 tests/blinder/courier_test.py --consumers --output /tmp/sable-example "$bin"
python3 tests/blinder/world_playback_test.py --usd-python /path/to/usd-venv/bin/python --godot /path/to/godot "$bin"
python3 tests/blinder/sonde_test.py --consumers --output /tmp/sonde-example "$bin"
python3 tests/blinder/providers_test.py "$bin"
python3 tests/blinder/surfaces_test.py "$bin"
```

Add `--include-all` to `run_suite.py` to run every other adjacent
`*_test.py` and `benchmark_suite.py` with default settings. Explicit
entries keep their flags. `--tier smoke|fast|all` selects a catalog.
`--list` prints the selected paths. `--json-report PATH` writes per-suite
timings and pass/fail results. For the independent reader and validation
options used in CI, see the [Linux workflow](.github/workflows/blinder-agent.yml).

### Read the interchange report

The Linux job saves both JSON files in `blinder-interchange`. Run
`python3 tests/blinder/coverage_registry.py --feature usd.ClipsAPI` without
an evidence file to see just the declared tests, readers and required flags.
This works offline, without Blinder, Node, or USD installed. To collect results
from two OpenUSD installations in one run:

```bash
python3 tests/blinder/run_suite.py --blinder "$bin" --evidence-out /tmp/clips.json \
  "tests/blinder/usd_clips_test.py:--usd-python $USD_A --usd-python $USD_B"
python3 tests/blinder/coverage_registry.py /tmp/clips.json --feature usd.ClipsAPI
```

Set `USD_A` and `USD_B` to independent Python executables with `usd-core`.
Read the `sources` for each operation. `recorded` means every declared
fixture and reader for **that operation** passed. Check the actual reader
versions, the fixture scope and the top-level `suites_passed` separately.
For example, successful validation does not establish playback or pixel fidelity.

- `missing`: no passing result and at least one required check absent.
  `skipped` means all results were explicitly skipped.
- `partial`: some passed, others are absent or skipped.
  `failed` means failures without passes; `mixed` includes both.
- `unclaimed`: no fixture is mapped here. The operation may not apply.
  `declared` appears only in the offline catalog, never as a test result.

Regenerate evidence after a catalog change. The report checks the digest
of the inventory and declarations, not the authenticity of the run. The
binary digest excludes scripts and libraries. Keep the CI revision and
build artifact with the reports for reproducibility.

### Verify playback

Add `--godot /path/to/godot` to either lamp test for headless Godot 4
playback. To measure draws and compare rendered frames using OpenGL:

```bash
xvfb-run -a python3 tests/blinder/delivery_test.py --consumers \
  --godot /path/to/godot --render "$bin"
xvfb-run -a python3 tests/blinder/drafting_lamp_test.py --consumers \
  --godot /path/to/godot --render "$bin"
xvfb-run -a python3 tests/blinder/sonde_test.py --consumers \
  --godot /path/to/godot --usd-python /path/to/usd-venv/bin/python "$bin"
xvfb-run -a python3 tests/blinder/style_playback.py --renderer forward_plus --godot /path/to/godot "$bin"
xvfb-run -a python3 tests/blinder/style_bake_test.py --consumers --godot /path/to/godot "$bin"
xvfb-run -a python3 tests/blinder/courier_style_test.py --consumers --godot /path/to/godot "$bin"
xvfb-run -a python3 tests/blinder/bookshop_test.py --output /work/bookshop --godot /path/to/godot "$bin"
xvfb-run -a python3 tests/blinder/courier_test.py --consumers --godot /path/to/godot "$bin"
xvfb-run -a python3 tests/blinder/gait_test.py --consumers --godot /path/to/godot \
  --usd-python /path/to/usd-venv/bin/python "$bin"
xvfb-run -a python3 tests/blinder/world_playback_test.py --godot /path/to/godot --render "$bin"
xvfb-run -a python3 tests/blinder/reference_lamp_test.py --consumers --godot /path/to/godot "$bin"
```

Sonde's optional `--usd-python` uses a separate interpreter with
`usd-core==26.11` to validate a relocated USDZ. Its `--output` directory
must be new and retains the recipes, maps, calibration data and deliveries.
Omit `xvfb-run -a` if a display is available. A software renderer can
verify draw counts and pixels, but cannot predict mobile GPU performance.
These are fixture checks, not blanket format certification or
device performance claims. The [release gates](tests/blinder/RELEASE_GATES.md)
track what still needs evidence before 1.0.
