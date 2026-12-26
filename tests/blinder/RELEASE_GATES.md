<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Blinder 1.0 acceptance criteria

These are **open gates**, not claims of certification. Test the installed
release candidate in clean processes, without a source path override. Keep
the recipe, external input hashes, loader and device versions, measurements
and failures with each run. A passed fixture covers only its exercised path.

## 1. Articulated asset

Start with [the lamp](fixtures/task_lamp.blinder.json) and
[delivery_test.py](delivery_test.py). Reopen all package types independently.
Check hashes, missing dependencies, runtime IDs, switch timing, collider,
material channels and color spaces. Exercise two independently selectable
clips. Require 42 cm height and socket and pivot positions within 1 mm;
joint angle within 0.5°. Introduce a broken pivot, missing motion and an
incorrect texture transfer function, and require each failure to be detected.

Development evidence: `delivery_test.py --consumers` loads the 42 cm GLBs
and separate glTF with Three.js, checks the switch payload, collider, pose,
angle and socket, and exercises missing-clip and 2 mm pivot faults.
`surfaces_test.py` checks six texture
connections in a reopened USDZ, GLB image bytes and ORM bindings, rollback
after a missing texture, and preflight refusal of a normal map marked sRGB.
`delivery_test.py --godot /path/to/godot` advances the imported GLB and
toggles a socket light from the embedded switch at step 12 of 24. It
checks that a seek, a repeated sample and a loop that misses the switch
leave the light alone. Separate clock tests exercise the half-second cue
and loop boundary at 24, 30, 60 and 120 fps.

With `--render`, Godot 4.8 Compatibility on llvmpipe measured the central
128 × 128 pixels of a fixed matte card. Mean linear luminance was zero
at step 11, 0.10456 at the step-12 switch and zero with the light forced
off at the same pose. Peak linear channel value was 0.12214. The test
hides the lamp meshes and disables shadows and inverse-distance falloff
to isolate the cue. It does not measure a physical bulb or shade.

## 2. Revisions and provider independence

Run [providers_test.py](providers_test.py) and [surfaces_test.py](surfaces_test.py).
Verify that a changed finish rebuilds only dependent outputs, that stale or
failed jobs cannot replace an accepted asset and that replay after restart
preserves identities. Repeat with independent mesh, material and motion
providers. Verify a Python-disabled agent workflow, bounded cancellation,
cache invalidation, artifact provenance and rebuilds on a clean host.

`providers_test.py` covers separate offline executables, a relocated cache,
an empty cache on the same machine and an MCP server with arbitrary Python
disabled. `drafting_lamp_test.py` interrupts a multi-track revision and checks
that the old pose, actions, mesh, material and metadata survive. Both tests
accept `--installed` to use the kit alongside the executable.

`handoff_test.py` uses three compact MCP processes with arbitrary Python
disabled. The first revises the lamp enamel and packages its editable
recipe. After removing the source directory, the second checks the moved
inputs, rebuilds the GLB and compares the binary payload and JSON (except
for image names). The third checks the moved runtime package against the
publication receipt, budget and expected components. `delivery_verify_test.py`
also checks receipts for GLB, separate glTF, game GLB, USDC, USDA and
USDZ. Checksums establish integrity relative to the saved receipt, not
authorship or safe execution of untrusted content.

The build and release workflows send each archive and checksum to a
separate runner with just the test drivers and fixtures: Ubuntu 24.04 for
Linux x64 and `macos-26` for macOS arm64. `verify_install.py` checks the
digest, unpacks to a path with spaces and runs 78 suites outside the
checkout with fresh home and stripped environment (macOS also sets
`BLINDER_DISABLE_GPU=1` so hosted paravirtual Metal is not used).
Publication depends on both jobs. Run locally with Python 3.12 or newer:
`python3 tests/blinder/verify_install.py dist/*-linux-x64.tar.gz` or
`python3 tests/blinder/verify_install.py dist/*-macos-arm64.tar.gz`.
The checksum must sit beside the archive. The installed tests require
native displacement export, glTF UV edits and USD subset binding without
installing any third-party Python packages on the host.

`usd_stack_test.py --require-full` checks the source of shader definitions.
Before the packaging fix, Python found zero standard nodes and OpenUSD
silently used a library in the build tree. The relocated Linux build
loaded 54 MaterialX files with 802 node definitions. It generated vertex
and pixel GLSL for Standard Surface using the default search path, and
OpenUSD resolved the same surface inside the package. Forcing an outside
library path failed the check. In a separate run, `glslangValidator -l`
15.1.0 accepted and linked the generated vertex and fragment sources
(728 and 76,553 bytes). This does not measure GPU rendering. Omitting
the USD shader plugins broke Sonde export even though all 28 validators
loaded.

Local Linux x64 development build: native sources at `8edf82b3`, runtime
at `6c53a7e6`, packager at `f598d48e`. The 215,971,024-byte archive
(`de0a284028241a40e884a9ded57097a6960f12e0af35d5b75dd7965f15a1c730`,
SHA-256) passed all 32 workflows with only the test drivers and fixtures
checked out. This is a local packaging result, not an independent
clean-host run or a published release.

With the same native build and the moving actor kit at `7edbc8a6`, all
143 local integration invocations and 33 isolated workflows passed.
After correcting Pipit's rear panel at `f567fa90`, the 215,985,037-byte
archive (`bc153cd17b9076fe38964068d0254fdf5c8441118229706a4805cdeecca7fc32`,
SHA-256) reported 116 MCP tools and passed all 33 isolated workflows
again. Rebuilding from the relocated kit matched the corrected van GLB
and actor manifest byte for byte. The isolated traffic workflow compiles
the layer without external readers.

The frozen `e9db92dc` baseline passed the independent
[Linux x64 build](https://github.com/Entropitron/blinder/actions/runs/49044940789/job/150859934498)
and [clean-host check](https://github.com/Entropitron/blinder/actions/runs/49044940789/job/150866183546).
Those results precede the USD streaming and morph tools and do not
qualify a later candidate.

The Linux x64 development archive at `e2729441` reused that native
build and exposed 119 MCP tools, including composed USDZ packaging.
The 215,993,921-byte archive
(`5095b9f03a5cd9ca41d5cc527c6b480fdbedad603adda00b49bad0a437cf5e2c`,
SHA-256) passed 147 local integration invocations after extraction and
35 isolated install workflows. These counts include overlapping tests;
neither run substitutes for an independent clean-host build.

Repackaging the same native build at `ac86f5c7` with the USD morph
compiler gave 120 MCP tools and a 216,001,013-byte archive
(`a5d4e8d01b5df49e373340a4401c196ed2c88e0d01a2c5907eb6ac79c8fd81c5`,
SHA-256). All 149 local integration invocations and 37 isolated install
workflows passed. Both compact invocation and the production guide's
direct MCP request generated the same Gale GLB byte for byte.

With the eight-target Gale fit (`00ee022c`, same native build and 120
tools), the 216,002,070-byte Linux x64 archive
(`19792a6cf7e74691b8214baca9a134bfb6c8772f75550be2d7507aead0823407`,
SHA-256) passed all 38 isolated workflows. The first local integration
run passed 149 of 150 invocations; the additional Vulkan Mobile lamp
comparison failed as documented below. The full rerun passed all 150
with the same archive and thresholds. Both runs passed Gale in all
three players.

The surface anchor package (`2d70a759`, same native build, 122 tools,
216,010,220 bytes, SHA-256
`54075024b31781923c9c5939eab35b8b66fa7c2cdbd597ba1f08e95588593e0d`)
passed 42 isolated workflows and 152 of 153 local integrations. The
additional Vulkan Mobile comparison failed again, then passed alone.
The stricter exterior coat test also passed separately with the three
independent readers and in the isolated suite. These are local results,
not a clean-host qualification.

The cubic playback archive (runtime `3897a4b3`, same native build, 122
tools, 216,013,491 bytes, SHA-256
`46e056c440d9d56ec7efd24ad33e843f9703a5699392c3c74299e90c9755d508`)
passed 43 isolated workflows and 153 of 154 local integrations. The
extra Vulkan Mobile lamp comparison measured 0.05618 at `Reach0.png`
and passed separately at 0.000046 with identical GLB hashes. Both
glTF animation suites passed, including the independent readers. The
guide's two-key translation example sampled at 0, 1 and 2 seconds
returned X positions of 0, 0.5 and 0 metres with Python calls disabled.

The vertex probe archive (runtime `af3a2d7b`, same native build, 123
tools, 216,017,490 bytes, SHA-256
`0e79d5536626a7c6f4867afadfdc9facacbb74da6e233c2488d391eb3eec999b`)
passed all 44 isolated workflows, all 154 local integration invocations
and the additional two-joint consumer test. Both extra Vulkan checks
passed this time. This does not resolve the intermittent lighting issue.
On the mobile Kestrel GLB, vertex probes across all four primitives and
both clips matched Three.js within 0.000044 mm at six times per clip,
including off-grid times. The guide's three-point Gale example was
checked against the textured eight-target GLB with `--no-python`.

The joint-scale archive (runtime `00130444`, same native build, 123 tools,
216,018,779 bytes, SHA-256
`12ffe19f52bfdd3de69c0507769040e758c666d0c0de16ea393f13766d996503`)
passed 45 isolated workflows and the new independent scale comparison.
Of 156 existing local integration invocations, 155 passed. The extra
Godot Vulkan Mobile check on llvmpipe measured a `Reach0.png` linear RGB
error of 0.05703 (limit 0.005). Repeating it alone measured 0.000046
with identical game and mobile GLB hashes. This remains unresolved.

The rotation-export integration run (runtime `3f6509a8`) recorded 157
passing local invocations and 232 feature/operation pairs on 51 subjects.
Both extra Vulkan checks passed this time. After the final slow-turn
precision correction the repackaged archive (runtime `87e16845`, same
native build, 123 tools, 216,019,797 bytes, SHA-256
`8bdfd15c4d129e8b4235ce9b9f857302de5259bb99288fddec820faee6249e02`)
passed all 45 isolated workflows, smoke tests and seven focused suites.

The timed USD composition and compressed texture archive (runtime
`b1aa0b50`, 216,027,257 bytes, SHA-256
`e27a200be9e9f170f9c8deaaa78e66e348b3a16e333ee94432bddf83cd980231`)
passed smoke and 161 local integration invocations, including both
software Vulkan renderers. The registry recorded 249 operation pairs
on 55 of 243 subjects. The subsequent UASTC test extension passed
separately with the WASM reader and in the 48-suite isolated archive run.

The local rig-bounds development kit (runtime `c41f5b64`, archive SHA-256
`90a28862e96e89aa8be6ed995cf28a8bcc5aa1fcb8c5251e79c7b66971158634`)
passed 53 isolated workflows. The integration batch passed 153 of 159
invocations, including both extra Vulkan lamp comparisons. Six scene
tests had Git LFS pointers instead of their source assets. All six
passed separately after `git lfs checkout 'tests/scenes/**'`. The original
report retains the failures and records 270 feature/operation pairs on
58 subjects. This is not a clean-host qualification.

## 3. Reference and realtime fidelity

Begin with [reconstruct_test.py](reconstruct_test.py). Hold back a camera
view, fit the other observations, and evaluate without aligning the holdout.
Target silhouette IoU ≥ 0.95 and median landmark error ≤ 2 px at 1024 px
for calibrated synthetic inputs. Include a worn machine with curved panels,
repeated fasteners, glass and trim. Record unobserved regions and scale
uncertainty. Test material swatches, UV seams, normal direction and grazing
highlights under three lighting setups.

`sonde_test.py` fits a known instrument design to eight fastener centers
measured from four synthetic images, with a 363 mm baseline. The largest
chassis dimension error was 0.041 mm. The fifth view had 0.99957 desktop
and 0.99952 mobile silhouette IoU (unfitted control: 0.89189), with all
four visible fasteners within 0.168 px. The camera matrices and alignment
were supplied. The fitting error in this run is not a bound on accuracy
from photos. `landmarks_test.py` exercises ambiguous matches, missing
observations, scale uncertainty and near-parallel rays.

`fit_occlusion_test.py` perturbs projected fastener coordinates by fixed
subpixel offsets and removes one observation from five calibrated training
views. With a supplied 363 mm baseline the largest fitted dimension error
was 0.160 mm. In a sixth, higher view, median/max reprojection error for
all eight known centers (including hidden points) was 0.328/0.487 px.
With the unfitted control live, `blinder_project_silhouette` read the
actual files. At 1024², silhouette IoU was 0.99895 for GLB, USDA, USDC
and USDZ and 0.99891 for Draco, versus 0.88010 for the control. Median
outline-extrema error was 1 px for all five files. This tests calibrated fitting and compression,
not automatic detection or recovery of unseen geometry from photographs.

The same test checks every pixel of two USD reference instances in a
centimetre Z-up stage. A moving concave panel with one excluded face
and a stationary copy cover 40 pixels at each of three sampled times.
A separate millimetre Y-up point cache covers 24, 30 and 48 pixels at
time codes 10, 10.5 and 12. No default points are authored. A missing
reference, invalid hole-face index, unconverted subdivision surface and
unsupported visible sphere must each prevent writing a partial mask.

`draco_budget_test.py` checks two transformed panels: four visible
triangles pass a limit of four but not three. An axis-aligned projection
must cover exactly 200 pixels. The previous scan conversion left two
holes where neighboring triangles traversed the same diagonal in opposite
directions. Invalid layouts, counts and conflicting streams cannot certify
the geometry. `world_hlod_test.py` bakes a required Draco prototype to one
draw with 48 triangles and checks all 32 box corners and colors.

`reference_lamp_test.py --consumers` uses three segmented Cycles renders
and a measured flat target, withholding camera poses and focal length.
`blinder_fit_board` recovered 1394.56 px (truth 1393.78 px), with 0.194 px
RMS reprojection error. `blinder_fit_profile` recovered cylinder and frustum
dimensions within 0.45 mm. Fourth-view silhouette IoU improved from 0.735
to 0.99379 without registration, with 1 px median extrema error. Three.js
measured 0.111 mm maximum socket error in 25 GLB poses. Part classes, the
hinge and socket placement rules and motion were supplied, not inferred.
Occlusion can leave large local contour residuals even at high overall IoU.

The same reconstruction was projected again without supplying the fourth
camera's pose. `blinder_pose_board` kept the three-view lens fixed and fit
only the registration marks in a fourth capture. Mark RMS was 0.062 px.
The lamp silhouette scored 0.99395 IoU with 1 px median extrema error
against a separate render at that pose with the marks hidden. Neither
the fourth lamp silhouette nor its extrinsics were used to fit the pose.

### Surface identity and edit checks

`uv_layers_test.py` uses Python-disabled MCP sessions. It checks both UV
sets and the embedded stripe image in a GLB, with two corners of one
vertex on opposite sides of the boundary between columns 31 and 32.
OpenUSD 26.08 and 26.11 both recovered the two distinct indices in
USDA and USDC, while the identical corners at another vertex shared
one index. Previously the native writer welded the narrow seam.
Colliding `st` aliases and sanitized names must report errors. The
readers also trace the diffuse and emissive shaders to their own UV
primvars. With the editing chart rotated 90°, the original tangent was
−Z instead of +X in glTF. Check that two materials on the same mesh
use +X and −Z respectively when their normal maps use different sets.
The same suite freezes a two-object lightmap, then reloads it without
repacking, and compares two textured, two-clip Kestrel GLBs byte for
byte across a local restart.

In a separate two-host comparison of the same untextured Kestrel recipe
and Linux kit, only the UV and tangent streams differed. Across 11,940
rows, hashes of integer UV texel coordinates matched at 256 and 1024
but differed at 4096. Tangents rounded to hundredths matched; rounded
to thousandths they differed. These are vertex tests, not rendered
pixels. Local frozen-recipe replay does not establish cross-host render
equivalence or deterministic fresh UV generation.

`pixel_probe_test.py` reopens a recipe in a second MCP process. Only
the anchor with a runtime scene and node ID survives. A duplicate node
ID is ambiguous. `surface_anchor_test.py` checks a rename, a change
in connectivity with unchanged counts, an occluder moving away and a
point moving behind the camera. This requires stable corner ordering;
the topology hash does not detect reused IDs with identical connectivity.

`drafting_lamp_test.py` follows a point on Kestrel's enamel casing
against independent forward kinematics at 49 frames (1 µm threshold).
A separate 97-sample check including half frames compared its position
with the original local point transformed by the evaluated wrist matrix.
The maximum difference was below 0.000060 mm. This second check exercises
attachment, not the correctness of the wrist motion itself.

`anchor_lock_test.py` changes the task lamp's hinge at frame 13 with
both endpoints fixed. The protected point moved 49.16 mm and its normal
turned 12.43°. Each limit independently flagged the preview. Applying the violating
edit restored the original track and switch event. A different edit at
an unprotected frame passed: this check does **not** bound a whole curve.

`anchor_transfer_test.py` moved a point on the task lamp shade to a
12-sided replacement. Peak gap was 1.271 mm or less and normal deviation
under 1.853° across 49 half-frame samples. An inserted slip at frame 13
passed an endpoints-only check and failed when the middle was included.
Separate controls distinguish continuous shared edges from UV seams,
material splits, competing sheets and reversed winding.

### Reference projection

`fit_occlusion_test.py` checks the projected pixels of a hand-authored
USD panel rotating 90° while translating in joint space via a blend shape.
The mesh inherits the skeleton and uses only the second animation channel.
The opening, halfway and closing masks matched the analytic projection
exactly. The midpoint tests joint interpolation rather than interpolating
the two deformed point arrays. Missing targets and invalid joint indices
must fail without writing a mask.

`reference_project_test.py --godot <godot>` separates a UV chart's
footprint from its observed half. Compositing keeps the authored fallback
on the unseen half. On a uniform 16-texel chart in a 32 × 32 GLB texture,
Godot 4.8 Compatibility on llvmpipe measured a center-to-edge red channel
drop of 112/255 at 128 pixels wide and 95/255 at 7.25 pixels wide.
With four texels of padding, both drops were zero. The test uses unlit
shading and Godot-generated mipmaps on both imports. It checks one edge
sample at each scale, not arbitrary packing, anisotropy or a full mip chain.

`board_fit_test.py` checks noisy marks, conflicting lenses, degenerate
front-on views, and folded warps. With four synthetic cameras it recovered
1100.48 px, k1 −0.21870 and k2 0.12145 (truth 1100, −0.22 and 0.12).
Maximum withheld error was 0.537 px. A narrower sample kept k2 fixed.

Optional real-photo replay:
`python3 tests/blinder/board_photos.py <binary> <opencv-4.10.0/samples/data>`.
With four inner-corner hints per image, rounded to eight pixels from an
external detector, Blinder measured all 378 intersections in nine named
photographs. The pinhole fit rejected `left06`; the radial fit retained
all nine. Refitting **both** on the common eight views, RMS error on 64
withheld corners decreased from 1.081 to 0.228 px. Remeasuring those marks
in corrected photos gave 0.235 px against the ideal projections. The
orientation hints were not scored. The checkerboard has unknown physical
size. This measures alignment in the same views, not physical scale.

The replay also leaves each photo out of lens calibration in turn.
For each of the nine trials, it fits the lens to eight frames and locates
the ninth with `blinder_pose_board` using 34 marks. Across the other 72
marks (eight per held-out frame), estimating the optical center reduced
RMS error from 0.236 to 0.173 px; the largest error was 0.410 px. These
frames use the same lens. No arbitrary object or camera type is inferred.

### Photographed objects

Run `python3 -S tests/blinder/ring_photos.py <binary> <directory> --output <new-directory>`
on **each** extracted `dinoRing` and `templeRing` folder from the
[Middlebury multi-view benchmark](https://vision.middlebury.edu/mview/data/).
The script fetches nothing. The tested archive SHA-256 values were
`a7aab0d3ab59c774490532ed148ab00a03936d7215ba36ced7a28ca222cc5499`
and `5f871fe96d25f510eac026c66c3a4c38229326260986e9926cba8a64e88c8359`.
Only the respective ring's images, cameras, bounds and (for DinoRing)
recommended silhouette list are used. No laser scan is available.

Hold back frames 3, 9, 15, 21, 27, 33, 39 and 45 on each ring. Threshold
the other 35 or 39 photographs at 0.19 encoded luma and close gaps with
7 px dilation followed by 7 px erosion. Compare strict intersection with
at least 80% foreground support and at most one background vote. Use the
same 160-cell longest axis, surface nets, one-cell voxel remesh and
8,000-triangle reduction for both. Keep the largest connected component,
unwrap and assign a preview finish. Reopen each GLB through Python-disabled
MCP and score at 640 × 480 without alignment or closing the test masks.

- DinoRing: mean silhouette IoU 0.9283 → 0.9355, mean contour distance
  7.49 → 7.51 px. The consensus asset had 7,930 triangles. Independent
  thresholding and sliding-window filters agreed on every pixel of all 43 masks.
- TempleRing: mean IoU 0.9070 → 0.9088, mean contour distance 7.11 → 7.54 px.
  The consensus asset had 8,000 triangles. Both consensus meshes were
  watertight before export and passed asset QA. The strict controls had
  overlapping UV warnings (41 and 11 faces respectively).

The four exported meshes have split render vertices. Checking edge
incidence on the raw index buffer counts seams as holes. After matching
exact positions (no tolerance), each directed edge had exactly one reverse
on all four GLBs. DinoRing consensus had 9,833 render vertices for 3,939
positions; TempleRing had 8,550 for 3,994. A second triangle rasterizer
reproduced both DinoRing means from the original photographs and exported
buffers. Khronos glTF Validator reported no errors or warnings on all
four GLBs; the UV set is unused by the preview material.

Add `--paint` to transfer appearance from 16 evenly selected training views
per consensus mesh. The projection uses the original threshold masks, not
the closed carving masks. A 512² atlas with a `2/512` Smart UV margin
instead of 0.02 reduced surface area on triangles with no texel centers
from 24.30% to 0.32% on DinoRing and from 8.53% to 0.16% on TempleRing.
This measures UV sampling, not visibility. Photos covered 71.02% and 80.08%
of mapped texels respectively. Unobserved regions use 18% linear gray;
two pixels of padding extend the final color into gutters. Both GLBs
embedded the exact output PNG, validated without errors or warnings and
retained the silhouette scores. The photographs include lighting; this
does not estimate intrinsic reflectance or unseen finishes.

With NumPy and Pillow installed, run `python3 tests/blinder/consumers/ring_appearance.py
<capture-directory> <painted-output-directory>`. It reads the embedded
GLB texture, projects the mesh with a perspective-correct depth buffer
and samples level zero bilinearly in linear light. It compares unlit sRGB
against each held-out photo where the mesh covers the mask interior
(4 px erosion). The control is the best constant RGB for **each test
view**, the per-channel median on those same pixels. Averaging the eight
views equally, mean absolute error on the 0–255 scale was 11.93 versus
28.52 for DinoRing and 12.93 versus 27.69 for TempleRing. The projected
mesh covered 99.28% and 99.92% of the respective eroded interiors.
This excludes most contour errors; score the full silhouettes separately.

Both mean silhouette IoUs are below the synthetic 0.95 target; neither contour improved.
Shadows, backdrop and hidden concavities limit the comparison. With definite
foreground at 0.26 and possible foreground at 0.12, the mean conditional IoU
bounds were 0.8583–0.9602 and 0.7596–0.9578 for the two consensus assets.
These are extrema over possible pixel labels, **not** confidence intervals
or alternate passing scores. `mask_bounds_test.py` enumerates the 16 labelings
of four ambiguous pixels. `hull_consensus_test.py` checks coverage, conflicting
masks, behind-camera cells, reversed input order and rounded geometry.

### Independent pose checks

`board_withheld.py <binary> <photo_dir>` repeats the held-frame check with
OpenCV detections. OpenCV 5.1.0 and NumPy are optional host dependencies
for this comparison only. On identical inputs, the poses from Blinder and
`solvePnP` put all 144 projected points within 0.001 px of each other
using `projectPoints`. Agreement between solvers is not ground truth.
`board_pose_test.py` checks separate known off-plane points, skew, unequal
focal lengths, tangential distortion, a 180° rotation and gross outliers.
Two tilts of a distant board pass the same inlier test but predict a
point above it over four pixels apart. The ambiguity warning disappears
in the closer control. The alternate fit starts from a reflected tilt;
it must differ by at least 5° and add at most nine times the larger of
the assumed and fitted per-coordinate noise variance to the squared error.
This is a warning heuristic, not an exhaustive search or confidence bound.
It also checks warnings for systematic radial error, weak orientation
and low consensus. Pose uncertainties assume exact board and intrinsics.

`lens_test.py` exercises supplied Brown-Conrady coefficients, skew,
identity, categorical masks, alpha edges and folded warps. The color
fixture agrees with premultiplied linear filtering within one byte level.
A separate exact-rational check matched the mapped coordinates at 289
points with binary-exact input values. This is a test of a known lens
model, not recovery of lens parameters from photos.

`reference_project_test.py` projects a covered board onto a 32 × 32 atlas.
The first view leaves 64 texels unobserved; the second sees behind the
occluder. Tests check perspective angle weighting, linear-light fusion,
UV orientation, invalid charts, back faces, masks and the actual embedded
PNG bytes in GLB and USDZ. Dividing two different exposures by registered
white passes gives sRGB values 137 and 138. This does not infer lighting
or intrinsic material properties from an arbitrary reference.

The lamp test also wraps a landscape around the shade. Three unlit
captures and the fitted cameras covered 76.81% of mapped texels. Blinder
ranked 12 possible new poses before the follow-up image existed. The
120° view added the predicted 3,680 texels, raising coverage to 78.44%.
The underside and a patch hidden by the post use an explicit dark blue
fallback. Mean absolute linear RGB error on the separate held-out view
fell from 0.01757 to 0.00961, normalized by foreground area. This is an
unlit Cycles comparison. Khronos Validator checked the additional GLB;
the test also compares the shade's embedded base-color PNG byte for byte.

With `--godot <godot>`, Godot 4.8 Compatibility imported the painted
shade as a per-pixel material with roughness 0.42. All 512 × 512 decoded
RGB values matched the original texture. The test checks the shade and
socket at 0°, 30° and 60°. For the image comparison only, it isolates
the shade and disables lighting. Against the unlit Cycles reconstruction
the first pose had 0.99437 silhouette IoU and 0.00389 mean absolute linear
RGB error on overlapping pixels (mirrored control: 0.09692). This checks
UV orientation and color transfer, not PBR lighting equivalence.

Godot 4.8 OpenGL compatibility on Mesa llvmpipe rendered the native GLB's
transmissive pane opaque. The explicitly alpha-blended variant preserved
the visible trace across 15 light and camera positions. At 640 × 512, the
worst mean absolute linear RGB difference between tiers, normalized by
foreground area, was 0.002953 (rounded up). Both drew 17 times; triangles fell from
11,396 to 5,068 and estimated mipmapped textures from 3 to 0.75 MiB.
This compares tiers, not the accuracy of the glass approximation.

`surfaces_test.py` compares an inclined mesh with its equivalent tangent
normal map under three directional lights in Cycles. The mean center-patch
brightness must agree within 0.025 in the output PNG. It also checks
non-repeating relief at UV borders and a byte-identical game GLB after a
finish change and reversal.

`surface_scan_test.py` reconstructs an 80 mm synthetic matte swatch using
eight registered 32 × 32 sRGB images. One exposure is entirely wrong and
two contain shadow masks. Across all 1,024 texels, decoded 16-bit maps
gave 0.279° p95 normal error, 0.009 mm height RMS and 0.00044 linear
albedo MAE. Predicting the ninth light gave 0.00109 linear RGB MAE.
`scan_delivery_test.py` clips one channel in a four-light control and
requires the unsupported strip to be marked. Darkening half the withheld
image must raise the score without changing any of the six maps. An
inclined plane recovered 37.64 mm of a 37.8 mm height span. Its reduced
albedo and normal bytes matched both GLB slots and appeared in the USDZ.
With `--godot`, the same reduced GLB was lit from four directions in
Godot 4.8 Compatibility on llvmpipe. On a 16 × 16 center patch, the
linear RGB MAE against tilted geometry was 0.00034–0.00096 with the
measured normals, versus 0.0495–0.1514 with the normal map disabled.
This does not establish USD displacement fidelity, capture accuracy on
real materials, or estimation of metal content.

The separate gloss control in `scan_delivery_test.py` uses six light
elevations, including a near-camera exposure. A synthetic two-finish
panel with roughness 0.32 and 0.72 produced green codes 82 and 184 in
the game GLB, with no additional factor. Its reduced roughness PNG
appeared unchanged inside the USDZ. With paired inputs, clipping the
diffuse subtraction image on one eighth of the panel left 87.5% measured
roughness and 100% diffuse coverage. A fixed-elevation ring around the
flat normal was rejected rather than choosing between two plausible fits.
These checks assume calibrated, isotropic dielectric reflections and
do not verify a physical polarizer setup or the USD renderer response.

`gloss_scan_test.py` varies roughness and both surface slopes over a
32 × 32 synthetic swatch. The 896 unclipped texels had a maximum
roughness error of 0.00406. A separate scalar GGX implementation read
the 16-bit normal and ORM maps and predicted the withheld light with
linear RGB MAE 0.00193, versus 0.05502 for uniform roughness 0.72.
The clipped strip retained the fallback and was excluded from scoring.

`scan_delivery_test.py --godot <godot> --usd-python <python>` checks
both delivered formats. At light angles 5°, 35° and 70° from the normal,
the two GLB finishes differed from their intended scalar controls by at
most 0.00334 linear RGB MAE in Godot 4.8 Compatibility on llvmpipe.
Swapping the controls at 5° gave errors of 0.294 and 0.504. OpenUSD
26.08 and 26.11 resolved the relocated USDZ's bound Preview Surface,
raw red roughness channel, six face-corner UVs and exact texture bytes.

A separate Godot 4.8 Mobile run used Vulkan on a GeForce RTX 5070
(driver 620.85.02). For the same two-finish fixture from `c506e2fe`,
the larger of the two 16 × 16 patch-mean linear RGB errors was 0.003793,
0.000062 and 0 at 5°, 35° and 70° respectively. Swapping the controls
increased the error on both patches at every angle (0.2933 and 0.5046
at 5°). This was one device run, not a cross-driver guarantee.
GLB SHA-256: `910dc70ae1d58e0468ab2dad987bcbf5c015231234ef0c64639fa058bc93c4cc`.

Packaged Cycles GPU verification ran on the same GeForce RTX 5070 (SM 12.0,
driver/KMD 620.85.02, CUDA UMD 13.5) using the CI Linux x64 archive from
run `49067762020` (`a09c6bd5`, tarball SHA-256
`be570e97cfea536d0fc1a13e18bdcc9ab14503a1b37f834038acbd95b1ceec70`) under a
clean `env -i PATH=/usr/bin:/bin HOME=...` environment with no
`LD_LIBRARY_PATH` or CUDA toolkit path. `libcuda.so.1` and `libnvoptix.so.1`
resolved from `/usr/lib`. At 256 × 256 (32 samples, seed 42, Standard view),
Cycles traced on CPU (0.238 s), CUDA (0.279 s; MAE 7.18e-7 / 85.50 dB PSNR
vs CPU), OptiX (0.328 s; MAE 8.58e-7 / 83.82 dB PSNR vs CPU; 88.76 dB vs
CUDA), and OptiX with CPU OpenImageDenoise (0.471 s; MAE 0.00377 / 40.48 dB
vs CPU). Through MCP, `blinder_render_probe(prefer_gpu=true)` selected
`GPU`/`OPTIX` (`cpu_fallback: false`), and `blinder_render_view(device="GPU")`
path-traced directly on the RTX 5070 OptiX backend with hardware ray tracing.

`gltf_extensions_test.py --consumers` derives `KHR_materials_diffuse_transmission`,
`KHR_node_visibility`, `KHR_node_selectability`, `KHR_node_hoverability`, and
`KHR_xmp_json_ld` in strict mode (checking duplicate and animation-pointer
conflict rejection plus extras preservation), exports an `EXT_texture_webp`
deliverable via `profile="gltf_webp"`, validates both GLBs with Khronos
`gltf-validator` (0 errors), and verifies the five Khronos extensions' runtime
fields in Babylon.js 9.39.0 `NullEngine`.

`gltf_khronos_remaining_test.py --consumers` and
`gltf_vendor_archived_test.py --consumers` close all remaining cataloged glTF
extensions (`KHR_materials_retroreflection`, `KHR_gaussian_splatting`,
`KHR_interactivity`, all 3 archived extensions, and all 29 remaining vendor
extensions — 97/97 glTF subjects total). Independent checks verify Three.js
0.187.0 reads the Gaussian splat attributes, Babylon.js 9.39.0 reads the
`KHR_interactivity` behavior graph and `KHR_materials_pbrSpecularGlossiness`
factors, and Khronos `gltf-validator` 2.0.0-dev.3.10 validates
`KHR_materials_pbrSpecularGlossiness` with 0 errors (without claiming
validator acceptance on `KHR_gaussian_splatting:*` attributes that the
validator rejects).

`leather_light_test.py` wraps one 40 mm tile around a cylinder. Under
0°, 55° and 80° direct light in Cycles, mean linear luminance at the
crown fell from 0.196 to 0.087 to 0.023. At 80° the 95th percentile on
the sides rose from 0.234 to 0.352 with wear. Disconnecting only the
normal map changed foreground luminance by 0.00616 on average at 80°;
repeating the original frontal render changed it by zero. These values
use the Standard view and explicitly decoded sRGB. At 96 × 96, the
shaded silhouette was 26 pixels wide. Enabling true displacement for
this test gave 28 pixels with the authored 1 mm range versus 34 with
the default scale. This is a coarse scale check, not a depth measurement.

Compare mobile and desktop packages. Initial mobile lamp limits: 12,000
visible triangles, four opaque main-pass draws, 16 MiB resident textures
including mips. Record actual import, CPU/GPU frame and memory costs on named
hardware, separately from estimates. Check LOD transitions in motion.

`drafting_lamp_test.py --consumers --godot /path/to/godot --render <binary>`
compares both Kestrel packages. On Godot 4.8, Mesa llvmpipe (LLVM 20.1.2),
512 × 512, 50 poses per package, both drew 11,032 triangles. Batching cut
main-pass draws from 18 to four but increased reported buffer allocation
from 298,884 to 925,872 bytes. In one run median frame wall time rose from
5.70 to 6.29 ms. Six rendered pairs differed by at most 0.001345 mean
absolute linear RGB error normalized to foreground area. This fixture uses
constant materials, not a stress test of texture residency. Software frame
times do not measure GPU speed on target hardware.

To collect a device report on a named target, run from the repository
with a display and the installed candidate:

```sh
python3 tests/blinder/drafting_lamp_test.py /path/to/blinder --installed \
  --godot /path/to/godot --render --renderer mobile \
  --device-report kestrel-mobile.json --require-hardware
```

Use a new file for each run. `mobile` and `forward_plus` select Godot
renderers, not device classes; `gl_compatibility` is the default. The
report includes hashes, adapter and engine versions, import time, buffer
and texture allocation deltas, wall time and viewport render CPU/GPU
median and p95 over 50 poses per GLB. These counters cover the viewport,
not a whole game, and allocation deltas include engine resources. The
hardware check rejects unrecognized adapters, known software renderers
and missing samples even when wall time is available. Keep the device
model and driver configuration with the report.

Check the exit status as well as `hardware_timings`: valid timing samples
do not guarantee correct lighting. Once image measurements are complete,
the report retains `images.variants` (ambient luminance, directional lift
and loop error), all six `images.cross_tier_mae` values and `images.failures`,
even on a threshold failure. Compare `recipe_sha256` first, then each
variant's `glb_chunks` hashes for the padded JSON and BIN chunks and the
individual buffer views in file order. Compare view indices only when
the JSON layouts match.

#### RTX 5070 development measurement

The unmodified Linux x64 archive from [run 49053405524](https://github.com/Entropitron/blinder/actions/runs/49053405524)
(SHA-256 `662e9630aa07e5206ac4c2bf4f8ef4ba5c0911201746ef203d53ec1877d5e830`)
passed `--installed --require-hardware` with the test at `9aeca9c4`,
Godot 4.8 stable `6b1d9928d`, Vulkan 1.4.357 and driver 620.85.02.
Each row covers 50 poses at 512 × 512. Times are milliseconds; CPU
and GPU show the viewport median / p95. Allocations are deltas in bytes.

| Renderer | GLB | Draws | Import | CPU | GPU | Buffers | Textures |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Mobile | game | 6 | 6.227 | 0.047 / 0.081 | 0.020 / 0.024 | 2,884,192 | 7,290,368 |
| Mobile | batched | 1 | 8.393 | 0.043 / 0.077 | 0.022 / 0.026 | 3,415,948 | 7,290,368 |
| Forward+ | game | 18 | 6.580 | 0.066 / 0.116 | 0.045 / 0.047 | 6,848,480 | 9,453,056 |
| Forward+ | batched | 4 | 8.002 | 0.057 / 0.077 | 0.047 / 0.053 | 7,380,236 | 9,453,056 |

Peak cross-tier error was 0.00149. Median directional lift was 0.05043
over 0.12712 ambient on Mobile and 0.04909 over 0.12913 on Forward+.
Batching saved draws but used 531,756 more buffer bytes and did not
reduce median GPU time in this run. This is one desktop GPU, not a phone
benchmark or evidence that the intermittent software issue below is fixed.

The GLBs repeated on the GPU host, but their SHA-256 values differed on
a second Linux host using the same archive and recipe. Only `TEXCOORD_0`
and `TANGENT` differed: zeroing just those buffer views in memory gave
matching whole-file SHA-256 values for both packages. The lamp has no
texture maps; this does not establish fidelity for textured assets.

#### Software renderer repeatability

On llvmpipe, Vulkan Mobile drew 6 → 1 and Forward+ drew 18 → 4.
An initial six-frame warm-up sometimes left the first Mobile frame
darker. Warming up for a full Reach cycle gave matching pixels in 36
repeat captures. The test compares the closing pose with the opening
pose as well as comparing the two packages. These software results
do not satisfy the hardware gate.

A later parallel run of the Mobile check failed on `Reach0.png` with
0.05618 cross-tier error (limit 0.005) despite both loop checks passing.
An isolated run of the same archive, with identical game and mobile GLB
hashes, measured 0.000046 on that pose and at most 0.001496 across all
six pairs. The warm-up is not proof of repeatability under load.
Four more sequential pairs with fresh, separate Godot cache directories
and four with one fresh cache per pair all matched within 0.001496.
On the 122-tool archive, `Reach0.png` again exceeded the threshold
(0.05703), then passed alone with the same two GLB hashes. In a preserved
dark capture, approximating the frame as ambient plus specular (subtracting
a zero-specular render from the lit frame and adding a light-off render
in linear RGB) reduced foreground error from 0.05610 to 0.00121. This
points to a missing direct diffuse contribution, not a proven root cause.
Neither a passing rerun nor agreement between two dark frames is enough.

`drafting_lamp_test.py --render` now records the opening pose with the
directional light off before warm-up, outside the 50 timed poses. For
each package the median per-pixel increase in linear foreground luminance
at `Reach0` must exceed 10% of the median ambient luminance. This checks
for a broad response rather than a few specular highlights. The original
0.005 loop and cross-tier limits still apply.

Replaying the same saved dark sequence for both packages passed the old
checks with zero cross-tier error. The new check rejected it with zero
median increase. On Godot 4.8 llvmpipe, the increase was 0.04978 over
0.12647 ambient for Mobile, 0.04755 over 0.12632 for Compatibility and
0.04909 over 0.12913 for Forward+. Six additional Mobile pairs with
shared or fresh caches passed all six image comparisons per pair (peak
0.001496 or less). This detects the captured failure; it does not prove
the underlying renderer problem is fixed or qualify a physical GPU.

## 4. Character and style

Use an original courier with face, hair, clothing and a bag, then a quadruped
and a mechanical rig. Check retargeted foot contacts, influence counts and
bind matrices, socket attachments, facial morphs, deformation across LODs,
two imported clips and loop continuity. Compare dynamic shaders and portable
fallbacks with moving lights and cameras. Track palette drift and flicker;
keep visual reviews separate from numeric validity.

`rigging_test.py` pins only the end rings on a subdivided hose and
checks harmonic weights along the full bend against a linear ramp.
`usd_clips_test.py` gives two coincident but disconnected quad strips
opposing constraints on the ends. Their edge lengths are 1, 2, 3
and 4, so the expected right-joint weights are 0, 0.1, 0.3, 0.6 and
1 on one sheet and their complements on the other. OpenUSD 26.08 and
26.11 checked all 20 rows within 1e-5 on the relocated USDZ. Posed
points at 0.5 and 1 second matched the GLB from the reloaded recipe
to five decimal places. Omitting every lock on one strip prevented
publication. This measures interpolation from explicit constraints,
not discovery of joints from geometry.

`courier_coat_test.py` also loads an experimental 44-triangle reduction
of the 72-triangle tail alongside the original, each with its own rig.
Four lining pins stayed within 2 mm through 49 walk samples, including
a tip that moved over 40 mm. A point on the changed outer panel reached
1.34 mm separation and failed the 1 mm gate. In a separate two-sided
grid check, the worst of 110 interior hits reached 3.965 mm and the
largest normal error was 6.183°. These measurements are not a bound on
the entire coat. The first mobile tier keeps the full coat.

`morph_clips_test.py --consumers --usd-python <python>` verifies two shapes
on a moving head, including a save/restart through Python-disabled MCP.
Three.js loads unequal-length clips in reverse order. Standalone OpenUSD
26.08 and 26.11 evaluated the blend bindings with `UsdSkel.BakeSkinning`.
The checks include deformed world-space vertices at whole and half frames.
In a separate calibrated view of the moving head at 30000/1001 fps,
the USDZ and GLB silhouette IoU was at least 0.99969 at stage times
1, 4.25, 6.5 and 12.5. The opening GLB pose against time 6.5 scored
0.90429. Neither delivery changed during projection.
The fractional-rate control publishes at 30 / 1.001 fps with rigid batching
and key reduction, checks each sampler duration in seconds, then reimports
both clips and checks the final transform and expression key frames.
With arbitrary Python disabled, a second recipe retained 30000/1001
through save and restart. OpenUSD 26.08 and 26.11 matched all 25
whole- and half-frame poses both at this rate and after restoring 24 fps.
When baking to a session layer, set its `timeCodesPerSecond` to the
stage's rate. The default 24 fps layer moved sample 1 to 1.24875 in
the composed fractional-rate stage.

`courier_test.py --consumers --usd-python <python> --godot <godot> <binary>`
publishes Sable, a 32-joint courier with two eye shapes, 38 runtime IDs,
Walk and Wave. In Three.js, applying the 0.44 m stride to Walk kept the
maximum planted shoe vertex drift below 0.082 mm at 48 Hz. Without that
travel the in-place asset slides 0.22 m per stance. Standalone OpenUSD
checked 49 poses. Godot 4.8 Compatibility on llvmpipe drew 4,844 triangles
in eight draws at all 50 samples without shadow maps. At 704 × 896, three
color channels differed at Walk's loop boundary, none at Wave's. The body
uses one influence per vertex.

Adding `--roll` applies heel strike and toe-off to the rigid shoes.
Khronos Validator reported no errors or warnings. Three.js measured all
shoe vertices at 96 Hz and tracked the same pivot through contact changes.
Peak horizontal drift was 0.043 mm for Walk and 0.052 mm for Wave (rounded
up). Linear interpolation dipped below the floor by up to 0.325 mm and
0.132 mm respectively. Extending the Wave settle from four to six frame
intervals reduced its drift from 0.1042 mm. OpenUSD 26.08 and 26.11 checked
sole probes, sockets and face shapes at 49 integer frames. The Godot 4.8
side view on llvmpipe showed edge contact on strike and both full soles
during the middle of Wave. Both loops changed 19 channels at the seam;
joint origin drift was under 0.0001 mm. The close-up culls the eyes,
leaving seven draws. This is level ground, not flexing footwear or cloth.

`courier_coat_test.py --consumers --usd-python <python>` adds a four-joint
coat tail to the rolling courier. The GLB keeps a separate skin, rigid
body batch and eye shapes: 4,916 triangles, 52 → 10 estimated draws.
Three.js found 57 of 74 coat vertices with multiple influences and 30
with three. The three inner yoke pins stayed within 0.0001 mm of the
animated wool. Across 49 frames, all 74 render vertices matched 38
OpenUSD points within 0.00021 mm in 26.08 and 26.11, using fixed
first-frame correspondence. The largest vertex displacement was 80.49 mm;
the distance between tip and yoke centers changed by 2.43 mm.

Direct USDZ and GLB probes at 48 Hz (97 distinct poses, including half
frames) agreed within 0.00063 mm on the same coat. The correspondence
was fixed at the start of Walk and kept through Wave. Cropped side views
at stage codes 1, 6.5, 19, 30.5 and 43.5 matched pixel for pixel at
448 × 640. Comparing code 1 to the GLB pose at code 19 gave IoU 0.692.

Add `--godot <godot>` to bake the imported skeleton at all 50 clip
samples, counting the shared endpoint twice. Godot 4.8 drew 4,916
triangles in ten draws and retained both eye shapes. The maximum
difference from OpenUSD was 1.282 mm with the default 30 fps import,
versus 0.00154 mm using the 24 fps rate from `extras.blinder_timing`.
An independent triangle overlap check at the 49 authored poses found
only the intended waist seam. This is keyed motion, not cloth simulation
or a guarantee of clearance between samples.

The first mobile tier pulled the waist away from the garment by 5.086 mm.
The belt extends past the wool, so preserving the outline alone did not
preserve the attachment. Protecting the four corners under the yoke
reduced the maximum gap to 0.000014 mm in Three.js without increasing
the 2,972-triangle total. Both tiers produced identical coat positions
over 49 poses and passed the heel and toe checks at 96 Hz.

The compact tier keeps that body but reduces the coat from 72 triangles
to 52 (34 wool, 18 lining), for 2,952 overall. On an 8 mm grid, each
side retained 359 attachments through 49 Walk poses within 0.0001 mm
and the 5° normal limit. On the delivered GLBs, `blinder_compare_gltf_lod`
and Three.js sampled each panel in both directions at 49 times per clip.
Both measured gaps below 0.00005 mm for Walk and Wave and caught a
76.262 mm wool mismatch when playing different clips that agree at rest.
The compact tier also passed the Three.js yoke and 96 Hz shoe checks.
The OpenUSD and Godot comparisons above cover the full-detail coat.

`rigid_lod_test.py` checks named face groups, material islands, authored
UVs, sharp edges, protected vertices and sparse morphs. A 1 mm sampled
surface tolerance keeps more of an animated hatch than loose collapse
costs alone. A locked panel shrinks but misses its target.

`sable_mobile_test.py --consumers` derives a second recipe and publishes
both tiers through MCP with arbitrary Python disabled. Sable dropped
from 4,844 to 2,900 triangles against a 2,907-triangle overall budget,
and from 365,112 to 279,392 GLB bytes. The tool reported `target_met: false`:
18 parts missed their individual ratios. Both had eight primitives. Khronos Validator
reported no errors or warnings. Three.js sampled Walk and Wave at 48 Hz
(98 poses). All 17 joint and attachment positions matched across tiers.
Planted shoe vertex drift with travel remained below 0.082 mm. The
reduced eyes followed the expected Blink and Glance displacements.
With `--usd-python <python>`, standalone OpenUSD 26.08 and 26.11 replayed
the isolated mobile USDZ over 49 frames, including all three sockets
and both eye shapes. The 33 meshes matched the reduced recipe's triangle
counts per material, with every face assigned once.

Adding `--godot <godot>` compares both tiers at 704 × 896 with 4× MSAA.
Across 50 frame pairs Godot 4.8 Compatibility on llvmpipe measured
minimum silhouette IoU 0.9852 and worst mean absolute linear RGB error
0.02503 (rounded up, normalized by the original foreground area).
The first 2,602-triangle pass scored 0.9829 and 0.03299, respectively.
Protecting the outlines of the cap, coat, satchel and cuffs improved
both metrics. Some rounding and highlights still differ.
Both tiers drew eight times. At the loop boundary, one color channel changed by
one byte level in Walk and none changed in Wave on the mobile tier.

For eight poses including Blink and Glance, Three.js evaluates both
GLBs in world space. The check samples vertices and triangle centers
against the other tier's nearest surface in both directions. Over
131,136 samples, p95 was 2.742 mm and the maximum 11.701 mm (rounded).
An earlier version passed the image tests but missed a thigh vertex
by 16.983 mm. Pinning both thigh ends and the boot rims corrected it.
The distances do not bound unsampled poses or require a matching part
at the nearest point.

`gait_test.py --consumers --usd-python <python> --godot <godot> <binary>`
transfers Walk and Wave from a GLB with renamed joints to a neutral
hierarchy. Thigh/shin lengths change from 360/340 to 295/315 mm. A 1.06
stride multiplier gives 0.40643 m of travel. Before IK, copied rotations
missed desired planted ankle positions by up to 17.04 mm. With travel,
the retargeted GLB's actual planted shoe vertices drifted less than
0.077 mm at 48 Hz in Three.js. The test checks both leg bind lengths,
the bag socket, blinks and gaze. OpenUSD 26.08 and 26.11 checked 49 poses
within 0.0005 mm of expected pivots and floor contact. Godot 4.8 on
llvmpipe drew 4,844 triangles in eight draws. Numerical loop welding
reduced differing channels at Walk's seam from 31 to five; Wave's
matched exactly. The test rejects a wrong stride and unreachable poses.
An external-buffer glTF exercises missing morph channels and distinct
clip boundaries. This does not cover differing bone axes, arbitrary
footwear, multi-step contact schedules or uneven terrain.

With scene frames 13 and 37 protected, the same test reduced 1,200 keys
to 733. Sharing identical streams and packing a single motion view reduced
the annotated GLB from 365,072 to 358,096 bytes. Three.js compared 486,570
world-space vertex positions at 48 Hz. Maximum deviation was 0.0581 mm,
and planted shoe drift stayed below 0.080 mm. Across 50 pairs of Godot
frames the minimum silhouette IoU was 0.99997 and the worst normalized
linear RGB MAE was below 0.00004. Draws and loop seam counts were unchanged.
The reduction limits apply to local channels at key times. World-space
differences are measurements for this rig, not guarantees on other rigs.

`key_reduce_test.py` separately checks 270° rotation with alternating
quaternion signs, STEP holds, a protected sample, two skins with normalized
weights and up to eight influences, and the size fallback. These are
binary and local channel checks, not rendered deformation comparisons.

`quadruped_test.py --consumers --usd-python <python> --godot <godot> <binary>`
publishes Pebble's Walk and Idle. Three.js evaluated the 25-joint skin at
48 Hz. With 0.136 m of travel, planted pad vertices drifted at most 0.111 mm
and penetrated the floor by at most 0.110 mm. The test checks both pads
and sockets: a preliminary automatic bind passed the socket check but
slipped 12.86 mm at the pad. The final mesh uses explicit weight locks at
the face, ankles and pads. OpenUSD 26.08 and 26.11 evaluated all 2,024 body
points over 49 frames of the USDZ. The largest world-space difference from
the GLB was 0.00018 mm, under 0.0005 mm even after a recipe save/restart.
Godot 4.8 Compatibility on llvmpipe drew 4,032 triangles in 12 draws.
At 896 × 640, 49 channels changed at the Walk seam, 29 at Idle's.

`pose_lod_test.py --consumers --usd-python <python>` targets half of
Pebble's skinned triangles. Six sampled poses, a 5 mm local deviation
limit and protected pads yielded 3,058 of 3,912 body triangles (3,178
of 4,032 including the rigid contacts). The tool reported `target_met:
false`. All 1,597 retained vertices matched their original Three.js
positions over 49 frames. Of 518,959 bidirectional vertex and centroid
distances, p95 was 1.65 mm and the maximum 5.001 mm, rounded up. The
first per-material prototype lost 36.5 mm despite passing contact tests.
OpenUSD 26.08 and 26.11 independently matched the reduced skin within
0.00018 mm. With `--godot <godot>` on the same 4.8 software renderer,
both models took 12 draws. Across 50 frame pairs the minimum silhouette
IoU was 0.9961 and worst mean absolute linear RGB error normalized by
full-detail foreground area was 0.00572 (rounded up).
These samples do not bound distances everywhere or measure transition cost.

`style_playback.py` checks four profiles with camera and light motion in
Godot 4.8 on llvmpipe. All repeat poses matched. Interior cel, toon and
ink colors matched exactly in dynamic Compatibility and Forward+ shaders;
Mobile differed by up to 3/255. Painterly intentionally varied by up to
8/255. Unlit GLBs were unchanged by relighting. Their largest channel
differences were 5/255 (Compatibility), 3/255 (Mobile) and zero (Forward+),
below 0.004 in linear RGB. `style_bake_test.py` also checks exact PNG
palette bytes and optional material rebinding on animated Kestrel.

`courier_style_test.py --consumers --godot <godot>` applies seven evening
palettes to Sable. Khronos Validator reported no errors or warnings.
Three.js found no change in skinned positions over 98 poses and checked
Blink and Glance. Under a moving camera and sun, Godot 4.8 Compatibility
on llvmpipe drew 4,844 triangles in eight draws for portable shading;
outlining four materials brought the live version to 7,436 in 12.
All 100 unantialiased frames at 384 × 512 matched reverse replay exactly.
Both loops closed; relighting the opening frame alone left the portable
pixels unchanged and shifted the live foreground by a mean 25.1/255.
Nearest portable band error was at most 4/255 per channel. The back-face
pass added 1,400–1,921 outer pixels per view. Missing ramps, edited
shader bytes, duplicate indices, absent materials and existing overrides
blocked binding without partially changing the character.

The largest single-frame reversal rate was 6.63% (rounded up): a channel
changed by over 32/255 where the bracketing live samples agreed within
12/255, portable color was steady and the surrounding 7 × 7 pixels stayed
opaque. A one-frame magenta fault exceeded 50%. This screen-space check
can count intentional band changes and internal occlusion. It does not
establish flicker-free motion, continuous ink strokes or device performance.

## 5. World and interchange

Expand the shared-prototype and payload test in `delivery_test.py` to a
modular street with interiors, moving actors and vegetation. Verify bounds,
collision, HLODs, impostors, cell loading across boundaries, edits affecting
only dependent cells and camera-path budgets.

`blinder_check_world_clearance` sweeps an axis-aligned box against authored
static proxies. `world_playback_test.py` checks exact grazing at the floor,
lintel and posts, a stationary overlap, reversed travel, a 10 mm diagonal
partition and a damaged cell. Godot 4.8 passed the unobstructed doorway.
With 2 cm of floor clearance, its safe travel fractions were 0.41016
for the over-height actor and 0.47266 for the scaled, rotated entrance,
versus analytical contact at 0.41250 and 0.47273. This does not establish
support, navigation or collision with visible geometry lacking proxies.
An independent convex-hull check agreed with the interval solver on 4,526
random and constructed sweeps and stationary poses, including 830 overlaps.

`bookshop_test.py --godot <godot> --usd-python <python>` adds a furnished
interior to one of three open storefronts. Two cell layers remained byte
identical. OpenUSD 26.08 and 26.11 loaded and unloaded the edited payload
and matched the runtime box extents. In Godot 4.8 Compatibility on llvmpipe,
the unchanged neighbor remained in the scene. The 896 × 560 view changed
from 51 to 61 visible draws and 7,197 to 11,889 triangles. A 60 × 180 × 40 cm
box passed the opening. Floor probes hit at 26 cm. The rear shelf shortened
travel by 51 cm in the MCP query and 50.6 cm in Godot; unloading cleared
the obstruction. The test uses a level sweep 2 cm above the floor, not
stair climbing, animated doors or an upper-floor interior.

In the same test `blinder_plan_world_route` reserved an extra 2 cm on
each horizontal side. The 2.886 m direct route in the empty shop hit
the new counter after furnishing. Godot's safe fraction for the original
box was 0.17969. Both legs of the 3.160 m detour cleared the independent
physics casts. Restricting the 5 cm grid to a strip through the counter
returned no path even though both endpoints were free. This tests
static boxes only, not a general navigation mesh.

`street_test.py --godot <godot> --usd-python <python>` builds Lumen Lane
through MCP with arbitrary Python disabled. OpenUSD 26.08 and 26.11 read
three point cells with 16 point IDs and 33 collision boxes in the three
shop cells. Godot 4.8 checked physics rays, retained the pavement node
while swapping the three shops, and kept the collision count. On llvmpipe,
12,259 samples changed from red to teal in the same 1280 × 720 view at a
two-pixel stride. The four-step route peaked at an estimated 72 draws and
8,594 triangles with point batching. These are resident costs, not measured
draws. The upper floor is a facade.

`impostor_godot_test.py --godot <godot>` bakes the street tree at eight
azimuths, keeping the 22.5° Cycles view out of the atlas. Godot 4.8
Compatibility on llvmpipe selected the expected tile on either side of
and exactly at all eight boundaries without replacing the mesh or material.
At 48 × 48 the front silhouette matched its source tile (IoU 1.000);
mean absolute encoded RGB error on opaque interiors was 0.004. At 22.5°
the rendered card had 0.944 silhouette IoU and 0.977 recall against the
held-out view. The opposite tile scored 0.898 against the card. This
tests one prelit card, not wind, relighting or a complete streaming route.
`impostor_test.py` independently checks box projections, UVs, lighting,
padding, interrupted staging and scene reuse.

The same Godot suite publishes the `gltf_game` tree and measures a
switch in a separate viewport under a fixed directional light without
shadows. At 48 × 48, visible draws and triangles fell from 4 and 462
to 1 and 2. The original Cycles atlas was darker than the live GLB.
`capture_views` rendered eight orthographic views in Godot. A second
Python-disabled MCP process repacked the PNGs, with silhouette IoU of
at least 0.998 against the original tiles. Mean absolute sRGB error on
the shared foreground fell from 0.164 to 0.004 at 0°. At three angles
excluded from both atlases (22.5°, 67.5°, 157.5°), it fell from 0.176,
0.137 and 0.084 to 0.117, 0.109 and 0.079 respectively. Revised
silhouette IoU ranged from 0.912 to 0.944 at those angles. This is a
static light match, not an invisible transition or a hardware timing.
At 128 × 128 the same three held-out angles averaged 0.137 before and
0.106 after repacking. At 67.5°, color improved but silhouette IoU
decreased slightly from 0.919 to 0.916.

After the shop edit the same test switches the three street cells to
their original baked GLBs at a fixed 1280 × 720 view. Godot 4.8
Compatibility on llvmpipe reported 264 → 225 visible draws at 12,879
triangles with 33 bodies retained. The initial bake darkened curbs and
soil: Compatibility used linear vertex colors directly in its sRGB
shading path. Converting only the baked runtime vertex colors raised
PSNR from 31.20 to 62.47 dB (mean absolute difference 0.0104 byte levels).
The GLB retains linear colors. This compares ordinary placements with
consolidated geometry, not MultiMesh or hardware frame times.
The same pair on Vulkan llvmpipe measured 25 → 12 draws and 69.21 dB
on Mobile, 96 → 90 and 68.07 dB on Forward+. Compare counts within
each backend only: their batching and passes differ.

The optional `lod` input to `blinder_analyze_world_path` predicts which
of the three point cells should use the bake. Godot matched all six sets
on the revised street (0, 3, 3, 1, 0, 0 far cells). At the same viewer
position between the two thresholds, all three stayed far on the way
in and near on the way out. Neither step required new payloads. The
first switch cost 131,784 bytes of HLOD JSON and GLBs in this run.
The planner counted 128 → 102 resident glTF primitives before any engine
passes, not the measured draw counts above.

`street_actor_test.py --godot <godot>` keeps Sable outside the static
cell subtree. Godot 4.8 retained the actor, Walk phase and parcel socket
through four steps with 4, 4, 4 and 3 resident cells. The test advances
the root by the authored 0.44 m stride per cycle. Waiting a process frame
after each seek was necessary to see the current pose. Over two resident
sets both shoe markers held within 0.03 mm horizontally during stance
(rounded) and reached at least 67.8 mm of swing lift (rounded). Replaying
the numbers with a frozen pose or doubled stride produced more than 50 mm
of slip. These are contact nodes, not shoe vertices or collision probes.

`traffic_test.py --consumers --godot <godot>` loads twelve couriers and two
Pipit parcel vans from two hash-named GLBs. Godot 4.8 Compatibility checked
97 samples over four seconds, then sought back to zero and two seconds.
Across 4, 4, 4 and 3 resident cells, instances of each model shared mesh
and animation resources but kept separate skeletons and players. Maximum
wheel angle error was 0.040° (rounded). A stale manifest pin and a damaged
second GLB both left the live carriers intact. A separate Godot 4.8
`--headless` run matched the pose checks without capturing pixels.

Three.js at 96 Hz checked skinned tire vertices on all four wheels.
The 30 cm wheels turned once per 1.885 m (rounded) with up to 0.645 mm
of sampled clearance over the road plane and less than 0.005 mm/s
of speed error. Reversing rotation, reversing travel and scaling a wheel
by 1.1 all failed independent fault runs. Khronos Validator reported
no errors or warnings. A separate vertex check caught a 5 mm intrusion
by each rear body panel. After shortening the panels, clipping the coach
faces to each tire's axial span and measuring the nearest projected edge
gave 5 mm of clearance for all four tires. These are geometric and
in-place animation checks, not tire physics.

The layer added 116 estimated draws and 65,248 triangles, including when
all static cells unloaded. With the full block and point batching the
estimate reached 224 draws and 78,127 triangles. These are not frame
timings. The four-second check covers level, straight motion against
upright proxy boxes, not the 22 placements without boxes. A separate
convex-hull comparison found 309 intersections in 1,400 pairs with no
misses by the swept bounds filter and no disagreements after the precise
test. The 512-instance control checks an oblique collision that would be
missed by testing endpoints alone.

`world_playback_test.py` checks the projected pixels of moving USD
point instances with time-varying invisible IDs, mesh and hierarchy
prototypes, and centimetre units. The overhead mask of 1,024 arches in
four relocated cells covered 168,656 pixels. Enlarging the last arch
added 1,004 pixels. Each mask is compared against independently rotated
rectangles at pixel centers (up to four differing pixels at 512 × 512).

`world_lod_test.py --godot <godot>` tests both threshold equalities,
retention inside the band, missing tiers, invalid distances, unrelated
receipts and swapped bakes. Corrupting the second incoming GLB preserved
both original nodes. Restoring it permitted retry and unloading both
far cells via the original residency keys.

`world_hlod_test.py --consumers` consolidates two two-color arches from
four primitives to one, retaining all 48 triangles. Three.js checked
the 32 authored box corners and colors. A second fixture checks mirrored
winding, inverse-transpose normals and different roughness values that
must stay in separate draws. Khronos Validator reported no errors on
either GLB. This tests a static representation, not distance switching.

Adding `--godot <godot>` to the arch test compares both tiers at
384 × 384. Godot 4.8 Compatibility on llvmpipe reported four draws
versus one. The silhouette changed at one pixel (6,775 foreground
pixels originally); mean RGB code difference over the common foreground
was 0.001136 on a 0–1 scale. The baked GLB was larger than the shared
prototype (5,288 versus 4,772 bytes), excluding placement metadata.

`world_tier_path_test.py` checks load bytes against payload file sizes
with shared and per-cell caches. Admission directly into a distant view
costs both sets of files. A limit one byte below that cost failed.
Unloading a far cell and re-entering between thresholds reset it to near.
Unreached bakes were not read; a stale GLB, wrong receipt or wrong cell
rejected the route as soon as that tier was needed.

`world_streaming_test.py` exercises static bounds spanning cell boundaries,
different GLB and USD extents, transforms, unknown geometry, cache reuse
and stale payloads. `world_playback_test.py --usd-python <python>` uses
MCP residency deltas for seven load boxes on a relocated three-arch street.
OpenUSD 26.11 loaded and unloaded the exact expected payloads, with matching
instance IDs and world bounds. The test does not measure frame cost or
automatic HLOD transitions.

`world_playback_test.py --godot <godot> --usd-python <python>` also
tests two entrances, one rotated 90° and scaled by 1.5. Godot 4.8
loaded six meshes and eight static bodies. Physics rays crossed both
openings, hit posts, a lintel and two landings, and missed the unloaded
floor. A changed GLB was rejected. Landing edits changed streaming bounds
outside visible surfaces and rebuilt only the affected cell. Standalone
OpenUSD 26.08 and 26.11 checked enabled `PhysicsCollisionAPI` bindings,
placement transforms and all registered validators. This tests static
boxes, not collision generation, dynamics or USD physics simulation.

The same test packs 1,024 placements into four USD PointInstancers.
Reversing the input order and rescaling one copy reused three cells.
OpenUSD 26.08 and 26.11 checked transforms, numeric and string IDs, collection
membership, prototype selection and conservative bounds before and after
the edit. Both revisions passed all 28 and 30 respective registry checks.
For this fixture the four USDA payload layers totaled 103,588 bytes versus
610,495 bytes for individual references (excludes the master, JSON and assets).

Adding `--godot <godot> --render` compared all 3,072 part transforms
with unbatched placements in Godot 4.8. For one 256-arch cell at 768 × 768,
Compatibility on llvmpipe reported 768 draws versus three MultiMesh draws,
both at 9,216 triangles. Godot's image comparison reported 66.69 dB PSNR,
mean difference 0.00323 byte levels and peak 47. The dense synthetic
placements overlap. This does not measure device throughput, shadows,
camera-path costs or the effect of coarser culling.

The same Godot run replays `blinder_analyze_world_path` over seven
successive load boxes. Resident cells numbered 0, 1, 2, 4, 2, 1, 0.
Measured draws matched 0, 3, 6, 12, 6, 3, 0, with 9,216 triangles per
loaded cell. Only the fourth step exceeded a six-draw budget. An invalid
second incoming cell and an out-of-order delta both left the prior
residency intact. The camera kept all resident cells in view; these are
submission checks, not measurements of bandwidth, latency or GPU memory.

A Godot 4.8 Mobile submission run on a GeForce RTX 5070 (Vulkan
1.4.357, driver 620.85.02) at `c506e2fe` checked all 3,072 transforms
and the same seven draw and triangle counts. The single-cell image
comparison measured 68.11 dB PSNR for 768 versus three draws at 9,216
triangles. Separately, on Vulkan llvmpipe two warm-up frames gave
15.21 dB. Allowing 24 frames for each pipeline gave 68.35 dB on retry.
The 60 dB threshold is unchanged. This does not prove cold-start parity.

To measure the route separately from the ordinary/instanced comparison:

```sh
python3 -S tests/blinder/world_playback_test.py /path/to/blinder \
  --godot /path/to/godot --render --renderer mobile \
  --device-report plaza.json --require-hardware
```

The report records adapter, script digest, engine, input hashes, the seven camera stops
and synchronous `apply_delta_us` separately from the warm viewport CPU
and GPU counters at 768 × 768. Each stop holds for 50 measured frames
after 18 settling frames. Median deltas and engine buffer/texture byte
deltas use the initial empty stop as baseline; the final empty stop is
also measured. A missing counter is not zero work. `--require-hardware`
rejects software devices and incomplete counters after writing the
diagnostic report. These are fixed views with warmed filesystem caches,
not end-to-end frame times, peak VRAM or an I/O throughput measurement.

After the viewport pass, the same driver repeats the full route 20
times. Each lap starts and ends with zero cells, advancing one rendered
frame per stop. `warm_apply_us` contains the synchronous transition
times in lap order, with the median and nearest-rank p95 alongside.
This includes cell reads, digest checks, parsing, GLB generation, instance
placement and tree changes but excludes the subsequent render wait.
Compare adapters on the same renderer, machine and asset hashes.
Use `--compare-adapter /path/to/previous/blinder_cell.gd` with the above
command to run the older trusted adapter second on the **same** files.
The report includes its full results under `baseline`. Separately
generated packages can contain different USDZ digests and cell keys.

Reusing each placement across the three mesh parts preserved all 3,072
transforms and identical comparison metrics (68.35 dB) in one paired
Godot Mobile run on llvmpipe. Median synchronous times for the three
loading stops changed from 8.090, 3.173 and 5.278 ms to 8.659, 2.983
and 4.843 ms, respectively. The first load regressed in this run;
these software measurements do not establish a general speedup.

At `57f9e9be` Godot 4.8 Mobile on the same RTX 5070 returned all 350
CPU and GPU samples. For 0, 1, 2, 4, 2, 1, 0 resident cells, median
viewport GPU times were 0.012, 0.029, 0.037, 0.059, 0.037, 0.029 and
0.012 ms. At four cells (36,864 triangles, 12 draws), GPU p95 was
0.067 ms, CPU median/p95 0.061/0.093 ms and the buffer delta 153,440
bytes. Texture delta stayed zero on this untextured fixture. Both
allocation deltas returned to zero after unloading. The first cell
transition took 7.177 ms synchronously; the two-cell addition took
5.270 ms. These are single transition samples, not timing thresholds.
GLB SHA-256: `518b39fe9f7dc76adcb2897314c615d2cedd147807f8362a417b0c81b15f95c8`.

In a paired run on the same RTX 5070 (Vulkan 1.4.357), placement reuse
at `cfc0090a` versus `57f9e9be` changed the three load medians from
7.211, 2.885 and 5.403 ms to 6.924, 2.800 and 5.128 ms. Load p95 changed
from 8.290, 3.624 and 5.983 ms to 7.944, 3.349 and 5.507 ms. The image
comparison was unchanged at 68.11 dB. Four-cell viewport GPU median was
0.062 vs 0.061 ms, but p95 increased from 0.066 to 0.205 ms. Both
hardware reports passed the counter checks. This run did not use
cross-cell mesh sharing.

With `--share-points --compare-adapter scripts/blinder_agent_kit/blinder_cell.gd`
the primary run shares resident point meshes and the baseline uses the
same script with independent imports. The route planner estimates three
fewer prototype reads (19,080 bytes). In a paired Mobile run on llvmpipe
the four-cell stop used 3 mesh resources instead of 12, with 12 separate
instance buffers and the same 36,864 triangles. The two transitions
able to reuse a resident prototype went from 3.035 to 2.216 ms and
4.886 to 3.781 ms median. No first-load saving is assumed. These are
software measurements, not the hardware timings above.

The matching RTX 5070 test at `1d49b353` used the same adapter and
asset hashes for both modes. With sharing off then on, median load
times at the two stops reusing the prototype were 2.596 → 2.326 ms
and 4.806 → 4.213 ms. The corresponding p95 values were 2.768 → 2.825
and 5.026 → 4.674 ms. The four-cell engine buffer delta fell from
153,440 to 148,952 bytes with 12 → 3 mesh resources and 12 instance
buffers. Viewport GPU median/p95 moved from 0.061/0.064 to 0.064/0.068
ms. This is a loading and resource-sharing result, not faster drawing.

`world_path_test.py` checks the GLB and cell JSON byte counts against
the published file sizes for both cache scopes and after eviction.
`world_playback_test.py` moves between two disjoint cells containing the
same textured arch. Independent cell imports need twice the steady-state
texture budget during the swap; the shared cache model needs one copy.
The Godot test confirms the mesh and albedo texture are shared across
that replacement, but not between different parents. `world_lod_test.py`
restores detail using a neighboring mesh while its GLB is offline, then
rejects the missing file after the last near cell has unloaded.
These estimates exclude temporary decoder buffers and engine overhead.

For each supported glTF core feature, extension revision, USD schema and
composition feature, record separate evidence for read, inspect, edit,
create, write, unchanged preservation and playback. Use independently
authored fixtures, glTF Validator, OpenUSD validation, actual target loaders
and isolated package resolution. Distinguish generic USDZ from device-specific
Quick Look support. A preserved extension or a valid file does not prove
rendering support. Do not tag 1.0 while required coverage is missing.

`run_suite.py --evidence-out <file>` records selected fixture results by
operation, including failures. Linux CI retains that report and the
[feature index](../../PRODUCTION.md#read-the-interchange-report) as
`blinder-interchange`. The index joins only explicit `Check.feature`
declarations with the matching suite, scope, operation and reader. Tests
without a feature ID remain in the raw report. Failures are suite-level:
an unsuccessful invocation gives no credit for earlier assertions.

The offline inventory pins the KhronosGroup/glTF tree at
`5fee79829eb718a9a62c5913de82ef0b02f81f05` (33 core schema files;
27 Khronos, 32 vendor and 3 archived extension directories). These
groups do not establish ratification or conformance to a particular
revision. `KHR_materials_diffuse_roughness` is tested separately; it
is absent from that tree. Export already writes draft
`KHR_implicit_shapes` and `KHR_physics_rigid_bodies`; those two names
sit in an inventory `Draft` group because they are absent from the
pinned Khronos tree. The inventory stays a catalog. Implementation
status lives in fixture evidence, not in an inventory field. Standalone `usd-core` 26.08 and 26.11 report
133 and 135 registered schema identifiers respectively, including API
and abstract types. `AuthorshipAPI` and `HydraPrimAPI` appear only in
the newer snapshot. These are reference plugins, not the set built
into Blinder. The index also lists selected non-schema behaviors such
as payloads, layer offsets, and USDZ packaging.

To refresh the inventory, save the untruncated GitHub response for
`KhronosGroup/glTF` at `git/trees/<revision>?recursive=1` and supply
two isolated Python environments with the corresponding `usd-core`
wheels. Review additions, removals and moved identifiers before updating
the snapshot and rerunning the tests:

```bash
python3 -S tests/blinder/interchange_inventory.py --gltf-tree /tmp/gltf-tree.json \
  --usd-python "$USD_A" --usd-python "$USD_B" --out /tmp/inventory.json
diff -u tests/blinder/interchange_inventory.json /tmp/inventory.json
```

The initial local run (156 passing invocations on the relocated Linux
build, including both OpenUSD readers) recorded 229 feature/operation
pairs across 51 of 243 subjects. In a separate tests-only checkout with
no Node modules, the cubic importer passed but sampler playback remained
`partial` without Three.js, and validation remained `missing`. The
installed courier clip test recorded both OpenUSD versions in one run.

An absent mapping identifies a testing gap, not
necessarily an implementation gap. Counts include inapplicable operations;
they are not a percentage of format support. The catalog now maps all
243/243 subjects (1,393 declared operations across 97/97 glTF and 146/146
USD subjects, zero unclaimed subjects); individual operations remain
unclaimed where inapplicable (such as playback on non-animated schemas) and
schema authoring/preservation does not claim renderer support.

- `usd_reference_test.py` creates a 24-time-code/second shot referencing
  a 48-code/second reel, then a 60-code/second USDC payload of the shot.
  Source knots 0 and 48 map to 6 and 18 in the shot and 33 and 93 in the
  outer layer. Python-disabled MCP checked eight seeks in each stage before
  and after relocation, including stronger local attributes. OpenUSD 26.08
  and 26.11 checked authored offsets, deferred payload loading and playback.
- `gltf_quantization_test.py --consumers` checks signed normalized BYTE
  and SHORT positions and normals, unsigned UVs and a weighted BYTE morph.
  Khronos Validator reported no errors or warnings. The MCP vertex probe
  and Three.js matched the analytic world positions exactly; evaluated
  scene vertices differed by at most 0.00021 mm. This is a static read
  check, not a quantizing writer or an animation benchmark.
- `gltf_basisu_test.py --consumers` compares an asymmetric 8 × 8 ETC1S
  color texture through GLB, external and data URI paths, including
  mandatory Basis and PNG fallback selection. All 256 RGBA8 bytes matched
  the Basis WASM transcoder shipped with Three.js; the normalized error
  versus the uncompressed ramp averaged 0.0626 (flipped: 0.4162).
  UASTC data with varying alpha, with and without Zstandard, matched
  the transcoder byte for byte and imported as Non-Color. Average error
  versus the original data was 0.0196. These pixel comparisons use
  single-mip fixtures. A corrupt mandatory image failed import.
  The same test compares MCP estimates with actual Basis WASM transcodes
  for BC7 RGBA, ETC2 RGBA, ASTC 4×4 RGBA and RGBA8. A hand-packed UASTC
  chain (12×8, 6×4, 3×2, 1×1) took 96+32+16+16 bytes in each block format
  and 384+96+24+4 bytes in RGBA8. Nine damaged layouts failed the budget.
  Two actors shared 160 bytes; moving between two cells using the same
  64-byte static texture peaked at 224 bytes with world caching and 288
  bytes with per-cell staging. No target left the peak unknown.
  For newly generated 12×8 chains the WASM reader decoded every level.
  The 1×1 ETC1S color was `[187,187,187,170]` versus `[188,188,188,170]`
  expected for equal areas of white, black and transparent red. The
  Zstandard UASTC normal was `[180,128,244,255]` versus `[179,128,244,255]`.
  A 20×4 RGB control checks the 5→2 area filter and tight single-row
  levels. `surfaces_test.py` publishes the animated lamp with eight levels
  each of color, normal and shared ORM, totaling 65,616 bytes for BC7.
  These checks do not measure driver allocations or GPU filtering.
- `gltf_core_test.py --consumers` hand-packs sparse interleaved positions
  and normalized colors and UVs. Khronos Validator accepted GLB, data URI
  and separate-buffer sources. Three.js 0.187.0 reported 16 positions
  instead of six on the original GLB. On the dense derivatives it loaded
  all seven primitive modes and two scenes, with the expected values at 17
  poses. Padded matrices are checked against hand-packed values only.
  A separate Three.js fixture checks the 4,097th GPU instance's ID and
  the field's transformed bounds. One draw is an estimate for that primitive.
- `gltf_optics_test.py --consumers` checks perspective and orthographic
  projections plus directional, point and spot parameters in Three.js.
  The GLB includes an intentional unknown chunk; the validator reports
  that warning and no errors. The test checks preservation of unrelated
  fields and binary bytes, not rendered light falloff or lens appearance.
- `gltf_animation_test.py --consumers` checks 17 states in Babylon.js
  9.39.0 NullEngine, including a nonzero tangent over two seconds, shortest
  quaternion arc, stepped scale, two morph weights and roughness animated
  through `KHR_animation_pointer`. A second clip checks perspective field
  of view, light color and stepped intensity at five times in Babylon.js.
  A third checks 97 cubic states in Babylon.js, including base RGBA,
  metallic, roughness, emission, point color and intensity, and a vertical
  angle peaking at 3.075 radians between keys. Without explicit holds
  Babylon.js extended an endpoint tangent, taking red from 0.25 to −19.72.
  The writer rejects out-of-range spline extrema, including peaks missed
  by a midpoint test, and accepts emission touching 1 at 1/3 second.
  After scene import at 30/1.001 fps, 97 samples of each of the last two
  clips matched the source within 0.000005 in each property's units.
  A separate local check sampled five lens curves 1,001 times each,
  including a sweep from 0.01 to 3.1 radians. Peak angular error was
  below 0.000001 radian. These are playback values, not pixels.
- `gltf_cubic_import_test.py --consumers` hand-packs a GLB with two
  neutral-key morphs reaching ±32/27, nonuniform scale, translation and
  a skinned triangle. Both successive pairs of joint quaternions have
  negative dot products. On the earlier importer the joint's keys matched
  but one vertex missed by 0.946 m at 0.125 s. Across 121 poses, the
  corrected importer and Three.js matched analytic world positions within
  0.00079 mm and 0.000032 mm respectively. Khronos Validator reported no
  errors or warnings. A separate control checks for two MCP warnings when
  larger slopes put the morphs outside the scene's ±10 playback range.
  A second clip drives a rigid mesh and a joint through a `LINEAR`
  half-turn, a sign-inverted hold and a slower 120° reversal. The file
  probe and Three.js each matched the expected path within 0.000017 mm
  at 121 poses. An additional 481-sample comparison at 30/1.001 fps
  found key poses within 0.0001 mm on both importers, but peak errors
  between keys of 141.88 mm (rigid) and 70.94 mm (skinned) on the
  old importer. Fitting 16 rotation keys from the four input keys
  reduced those peaks to 0.00105 mm and 0.00034 mm respectively.
  The same test now re-exports both clips through Python-disabled MCP
  with `ACTIONS`, forced sampling off and the single-root armature
  wrapper removed. Before the exporter fix the signed joint missed by
  945.01 mm, and the half-turn missed by 303.55 mm on the skinned mesh
  and 117.19 mm on the rigid one. The ordinary GLBs still passed
  Khronos Validator. With signed keys and unnormalized derivatives,
  both Three.js and the native probe measured less than 0.00052 mm
  error across all three meshes at the 121 poses in each exported GLB.
  The `gltf_meshopt` exports kept the same float32 rotation triples
  and times. With position and translation quantization, peak skin
  error was 0.263 mm. The validator skips `EXT_meshopt_compression`;
  the independent playback used meshoptimizer WASM and Three.js.
  Another MCP case checks a two-minute rotation and two translation
  keys at 8 and 8.002 seconds. Previously the compressed times both
  decoded to 8, invalidating the sampler. With distinct times, eight
  probes including the midpoint of that move agreed within 0.000051 mm.
- `gltf_vertex_skin_test.py --consumers` checks a node morph weight
  overriding the mesh default, two nonidentity inverse binds, byte
  weights and a moving parent against the skin equation and Three.js.
  The fixture deliberately triggers exactly two validator warnings:
  a non-root skinned mesh and its ignored local transform. Applying
  that transform or counting the shared parent twice fails the test.
- `gltf_bone_scale_test.py --consumers` checks six vertices over 97
  samples per case. On the previous `FORTUNE` importer, an off-axis
  parent stretch missed by 1.039 m. With identical scale keys and
  unequal cubic slopes, the peak was 355.34 mm on the parent and
  115.45 mm on a leaf. Correcting just the joint whose axes mix
  differently scaled components kept all nine cases below 0.00045 mm
  in the scene, including static scale and a node-scale pointer.
  The source probe and Three.js each stayed below 0.000081 mm on
  the six core animated comparison files. Khronos Validator reported
  no warnings or errors on those files. The pointer is checked in
  Blinder only. Separate `--no-python` imports checked that only
  `FORTUNE` reported the axis adjustment, naming the affected joint.
- `gltf_materials_test.py --consumers` checks 11 physical extension groups
  in Three.js 0.187.0. It tests loaded factors, not rendered pixels or
  texture interpretation. Khronos Validator 2.0.0-dev.3.10 reported zero
  errors but skipped `KHR_materials_diffuse_roughness`. A separate document
  edit checks preservation of clearcoat texture info, extras and requirement.
- `gltf_texture_transform_test.py --consumers` checks five material slots
  in a GLB and a separate-buffer glTF. Three.js matched 18 UV projections
  per file within 0.000001, including a mirrored, rotated base color on
  the second UV set. Khronos Validator returned zero errors. The Node
  loader reads image dimensions only; this checks texture matrices, not
  pixel decoding or tangent-space normal orientation.
- `gltf_variants_test.py --consumers` appends Day and Dusk to Worn on
  GLB and separate glTF. The binary payload, external buffer, previous
  bindings, extras and default materials stay intact. Khronos Validator
  reported no issues on the GLB. Babylon.js 9.39.0 NullEngine selected
  and reset all three names and checked color, metallic and roughness
  on four primitive slots. This checks bindings, not rendered appearance.
- `meshopt_test.py --consumers` compares native sphere positions and indices
  to Three.js and the decoded values of 13 EXT/KHR attribute and index streams
  to meshoptimizer 1.3.0 WASM. The native 1.1 bridge now uses the COLOR decoder
  rather than the exponential filter. Standalone analysis without the bridge
  leaves nondegenerate counts unknown for compressed geometry.

`sonde_test.py --usd-python <python>` verifies that the six authored maps
resolve inside a relocated USDZ and match their originals byte for byte.
The archive passed the 28 registered checks in OpenUSD 26.08 and 30 in
26.11. `stage_validation_test.py` checks missing references, absent metadata,
required validator names and bounded diagnostics. The previous 0.3.0
distribution lacks the validation bindings. The rebuilt Linux package
loaded the 28 OpenUSD 26.08 validators, including `StageMetadataChecker`,
with no `LD_LIBRARY_PATH` override.

`usd_author_test.py --usd-python <python>` writes USDA and USDC via MCP
with Python execution disabled. Both passed all registered checks in
standalone OpenUSD 26.08 and 26.11. The USDA fixture checks indexed UVs,
vertex colors, polygon topology, point IDs, widths, open and periodic
linear curves, pinned B-spline and Catmull-Rom segment counts, camera
and light values, relationships, typed attributes
and interpolated transforms. The USDC fixture covers a static triangle
with different units, axis and frame rate. Both files check rectangular
and disk lights, including local extents and exposure. USDA also checks
temperature, transforms and an animated disk rotation. For two hand-written
sublayers at 24 and 48 time codes per second, reversing strength changed
the root range from [−24, 48] to [−48, 96]. Both readers kept samples at
the same times in seconds, including negative pre-roll, even with a separate
30 fps display rate. These are not render checks.

`usd_deform_test.py --usd-python <python>` checks fixed-count mesh, particle
and Catmull-Rom point keys and bounds in USDC and two value clips.
`usd_clips_test.py --usd-python <python>` moves a sparse cache away from
its original file. OpenUSD 26.08 and 26.11 compared eight attributes,
relationships and transforms under both held and linear interpolation,
including negative and fractional times. The moved stage passed 28 and
30 registered checks respectively. A seek to 1.625 for positions, IDs
and the seed opened the manifest and one of four segments. Removing a
different segment failed full validation. A late blocked key, stale
runtime sidecar and existing destination prevented publication.

The same test splits Sable's USDZ take into seven USDC segments. Both
readers verified the skeleton translations, rotations and morph weights
resolve from clips, then evaluated both meshes and five joints at 97
times. Maximum world-space vertex difference was below 0.00001 mm.
The moved root retained 39 runtime node identities. Packing this stage
as a ten-member USDZ and repeating the comparison gave the same result.
Using that archive as a nested payload retained its bytes and animated
the pelvis after the external payload was hidden. Direct MCP probes
checked all 38 coat points at the same 97 times in the loose stage,
standalone package and nested payload against the original (0.001 mm limit).

`usd_clips_test.py` also edits the waist and blink at code 7 above
the value clips. MCP measured a 20 mm lift at the key and 10 mm at the
adjacent half-frames, with the rest of the coat trajectory unchanged.
The rotations still resolved through clips. A missing segment, unknown
token, duplicate key or invalid quaternion prevented publication.
`fit_occlusion_test.py` switches a second rig to a new action initialized
at rest, checking a reverse turn, nonuniform scale, translation and facial
weight together against analytic points at five times.

OpenUSD 26.08 and 26.11 compared the edited USDZ against its original
animation defaults and every key. Both reproduced the expected coat
and eyelid positions at all 97 times within 0.001 mm. In a separate
relocated fixture, `blinder_bind_usd_skin` attached a weighted strip
and rigid badge to a newly authored two-joint skeleton. The largest
point error against the analytic turn and lift across all seven points
and five times was below 0.0004 mm. Both readers also baked a shared
shape at half weight and checked all seven points after a 90° turn.

With `bounds` enabled on the edit, both readers checked the relocated
USDZ's static `SkelRoot.extent` and `BBoxCache` world range against the
analytic union plus 0.125 units of padding. The badge swung beyond both
endpoint boxes at code 0.5. The stronger extent masked deliberately
undersized time samples. Another control caught an unbound mesh's brief
excursion at code 0.13. Both readers also found the edited coat and
eyes inside their respective world boxes at all 97 poses. This does
not bound unsampled motion, displaced surfaces or renderer-specific culling.

The deformation fixture also binds a six-map finish above the clips.
Reading `st` opened the manifest and originally triggered a false
source-change error. The binder now snapshots its inputs after UV
lookup. After moving the 12-member USDZ and removing access to the
original paths, both readers resolved the six expected map digests,
channels and color spaces inside the archive, and clip-backed positions
at 1.625. Missing map and missing clip controls both prevented delivery.
These tests do not certify Quick Look, arbitrary composition graphs
or rendered material appearance.

`usd_morph_test.py --consumers --godot <godot>` converts a clipped,
textured USDZ grid in Z-up centimetres after hiding the original files.
Three.js, Babylon.js and Godot checked the resulting GLB at 13 keys and
12 midpoints. The test also checks texture bytes, packed channels,
UVs, node extras, and rollback on insufficient targets, triangle budget
failure or unapproved displacement loss. `usd_morph_topology_test.py`
covers reflection, indexed face-varying seams and midpoint failures.
Its hinged sheet fits three keys with one target but exceeds 3° halfway
between keys. Retrying with two targets reduces that error to 2.47°.
Each key uses at most one target; the last interval needs both.

In a separate two-second twill flag example (Gale), both OpenUSD readers
matched the 1,225 points at 49 keys and 48 midpoints. An initial fit
using principal directions gave a 16.09° normal error in Godot because
the importer normalized individual targets. Choosing actual poses
without refitting required nine targets for a 3° budget. Three.js
0.187.0 and Godot 4.8 both stayed below 0.0032 mm and 2.57° at the 97
sample times. These comparisons use imported arrays and player weights,
not rendered normals. Weights ranged from −0.7534 to 1.2450. Godot's
Compatibility renderer on llvmpipe produced identical first and last
frames. The player held the final pose after two seconds; enabling
linear looping repeated the first midpoint after the seam.
The GLB used 398,860 bytes for morph deltas, times and weights and
4,162,810 bytes for embedded PNGs, out of 4,641,684 bytes total.
Khronos validation reported no errors or warnings. The static `game:`
fields survived; the GLB omits height displacement by explicit request.

That nine-target GLB failed Babylon.js 9.39.0's vertex attribute path.
The animation group set the right weights, but `getActiveTarget` left
out a nonzero weight at 95 of 97 samples. Reconstruction from the
selected targets reached 0.260 m and 81.38° error. Fitting normal
deltas across the take and projecting the absolute targets to unit
length brought Gale within the default eight-target limit.

`gale_test.py --consumers --godot <godot>` reproduces the untextured
motion through compact MCP. It checks the pinned edge, loop, node
extras, unit target normals, signed weight range, 97 poses and actual
Babylon.js target selection. With Python calls disabled, the file probe
matched all 118,825 source positions within 0.00454 mm. For the separate
textured USDZ derivative,
Three.js, Godot and Babylon.js all stayed below 0.0046 mm and 2.74°.
No nonzero weights were dropped. Khronos reported no warnings or errors.
The eight-target GLB used 354,564 bytes for animation and 4,596,808
bytes overall. Babylon.js NullEngine exercises the manager and material
weights, not the vertex shader or the device's attribute capacity.

Before import, `gale_test.py` projects the USDC cache and the eight-target
GLB from the same oblique camera at time codes 0, 6.5, 17, 30.5 and 48
(24 per second). All five 672 × 480 mask pairs matched pixel for pixel.
Comparing the opening GLB pose with USD time code 30.5 gave IoU 0.88330.
Both files use the same rasterizer. Separately, `gltf_vertex_skin_test.py`
compares every pixel of a two-joint posed triangle against an analytic
half-plane test, including fractional time and a sample past the clip.

Reopening Gale in Blinder exposed a different failure: the importer
used only the neutral first key for each shape's range. With the old
importer, the moving point in `gale_test.py` drifted 16.15 mm. On the
textured GLB, comparing all 1,225 evaluated positions against the source
at 97 times, 87 samples exceeded 0.5 mm and peak error was 107.16 mm.
Using every authored key to expand the range reduced the peak to
0.00451 mm, with an exact final pose. This covers linear interpolation
within the kernel's shape key limits, not arbitrary cubic extrema.

For a pixel check, Godot 4.8 Compatibility on llvmpipe rendered the
eight-target GLB and a static mesh rebuilt at each of 49 keys from
OpenUSD positions and area-weighted smooth normals. Both used the same
GLB material, UVs, lights and camera. Godot generated tangents on the
static reference. At 912 × 624 with 4× MSAA, minimum silhouette IoU
was 0.999989. Over the union of foreground pixels, pooled RGB PSNR was
37.52 dB and mean absolute channel error was 2.17 out of 255. This
includes tangent differences and is not a cross-renderer comparison.

In a separate synthetic 128 × 128 wave cache with 192 samples, positions,
velocities and extents, the isolated seek at time 48 loaded segment 4
of 16 and the manifest. OpenUSD 26.11 matched all stored values at that
time and 11 other integer seeks. The segmented files totaled 81,422,229
bytes versus 37,757,498 for one USDC. Repeated values can share storage
within one crate; splitting this periodic take cost space. Layer counts
do not measure bytes read or memory residency.

`usd_author_test.py --usd-python <python>` authors native USDA and USDC
stages covering `Mesh`, `Points`, linear and cubic `BasisCurves`, all eight
analytic `UsdGeom` shapes (`Cube`, `Sphere`, `Plane`, `Cone`, `Cylinder`,
`Capsule`, `Cylinder_1`, `Capsule_1` with computed and sampled extents plus
sparse `refresh_shape_extent` overrides), `Camera`, seven `UsdLux` lights
(`SphereLight`, `DistantLight`, `RectLight`, `DiskLight`, `CylinderLight`,
`DomeLight`, `DomeLight_1`), and `Class` prims composed via `inherits` and
`specializes` (verifying Local > Inherits > Specializes precedence). All
three generated stages (`scene.usda`, `scene.usdc`, `shape_override.usda`)
passed all 28 and 30 registered `UsdValidation` checks with 0 issues under
standalone OpenUSD 26.08 and 26.11 respectively.

`usd_geom_lux_shade_test.py --usd-python <python>` and
`usd_domain_schemas_test.py --usd-python <python>` close the remaining 50
USD Core/Geom/Shade/Lux/Volume schemas and 55 USD domain schemas (Physics,
ParticleField/3D Gaussian Splats, Render, Media including 26.11
`AuthorshipAPI`, UI, LOD, Proc, Hydra including 26.11 `HydraPrimAPI`, Ri,
Semantics, and Profiles `ClaimsAPI`), reaching 135/135 OpenUSD schemas and
243/243 cataloged interchange subjects (zero unclaimed subjects; 1,393
declared operations, of which some remain unclaimed). All USDA, USDC, and sparse-override stages from both
suites passed all 28 and 30 registered `UsdValidation` checks with 0 issues
under standalone OpenUSD 26.08 and 26.11 respectively. Schema authoring,
preservation, and validation do not prove renderer support.

`usd_curves_test.py --usd-python <python>` authors open and periodic
Bezier, B-spline and Catmull-Rom strands in USDA and USDC. Both files
passed all 28 and 30 registered checks under OpenUSD 26.08 and 26.11
respectively. The test checks segment counts, constant, uniform, vertex
and varying widths, and containment of 33 samples per strand including
radius. Controls include a Catmull-Rom dip below all control points,
a diameter reaching 1.125 with control maximum 1, and rejection of
negative interpolated diameters. A hand-written two-layer scene checks
that indexed width overrides take precedence while animated positions
and tangents are transformed. Pinned sampling uses the schema's phantom
endpoints; renderer-specific tessellation and shading are unverified.

`usd_finish_test.py --usd-python <python>` adds a six-map Preview Surface
to two meshes via a stronger USDA layer. After relocation, OpenUSD 26.08
and 26.11 resolved the bindings, six files, UV reader, color spaces and
normal and displacement transforms for each of two finishes. A reduced
pebbled leather finish retained its 1 mm range (scale 0.1 and bias −0.05
on a centimetre stage). A copper finish kept its explicit 0.002 stage-unit
override. Both passed all 28 and 30 registered checks respectively.
Source bytes stayed unchanged. This verifies the network, not MaterialX
or a particular renderer's interpretation.

`usd_subset_test.py --usd-python <python>` checks the face indices of
an unbound USDA partition, then resolves the same textured Preview Surface
on two disjoint face groups of a USDC mesh after the stack is moved.
The third face and parent mesh stay unbound. Both stages passed the
registered checks in OpenUSD 26.08 and 26.11. The binder rejects an
external `unrestricted` family even when `ValidateFamily` accepts it.

`leather_test.py` also inspects the compiled shader through MCP with
arbitrary Python disabled, saves and reloads it, and revises the range
from 1 to 2 mm. An unscaled control retained its default object-space
scale of 0.01. Supplying a physical range selects world space without
changing the displacement method. Explicit zero overrides the USD
fallback; an invalid stage unit prevents automatic conversion.

`leather_test.py --require-native <binary>` reopens three exports in fresh
processes using the bundled OpenUSD. The previous kernel failed this test:
the first USDZ mesh lacked the displacement connection. With the rebuilt
writer, the bundled reader and standalone OpenUSD 26.08 and 26.11
(`--usd-python <python>` instead of `--require-native`) resolved the
same height texture bytes, raw red channel, 1 mm range and −0.5 mm bias
after relocation. Both the unit mesh and a mesh scaled by `[2, 0.5, 3]`
passed for USDZ and USDC in metres and USDA in centimetres.
Preview Surface has no world/object selector. A scalar network does
not guarantee identical rendered relief under nonuniform transforms.
