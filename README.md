<!--
SPDX-FileCopyrightText: 2026 Entropitron
SPDX-License-Identifier: GPL-3.0-or-later
-->

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="assets/logo/blinder-logo-dark.png" />
    <source media="(prefers-color-scheme: light)" srcset="assets/logo/blinder-logo-light.png" />
    <img alt="Blinder" src="assets/logo/blinder-logo-light.png" width="460" />
  </picture>
</p>

# Blinder

Blinder is a headless 3D production engine for AI agents building realtime
assets. An agent turns a brief, calibrated reference photos, or an existing
model into calls to a Model Context Protocol (MCP) server. Blinder builds
geometry, materials, rigs, animation, and streaming worlds, checks budgets
and runtime bindings, and delivers **glTF, GLB, USD, USDA, USDC, USDZ,
STEP, texture maps, movies, and runtime JSON**.

Current production coverage includes CAD/B-Rep solid modeling on `nanocct`
with STEP import and export, Weft v6.2 ONNX retopology, GNM Body v4
characters, ActionMeshV2, UniMate, Kimodo, SkinTokens, Audio2Face, EMAGE,
and MoCapAnything providers, native FFmpeg video editing and
audio muxing, Cycles lookdev with color management, bloom, and AOVs,
MCP tool profiles and schema compaction, Streamable HTTP MCP transport,
Scene IR v1.1 lookdev and CAD persistence, `blinder_diff_scene` and
`blinder_visual_qa`, five opt-in delivery verification profiles, XPBD
cloth, sampled sweeps, turntable and heatmap contact sheets, sculpt
symmetry ops, and host image generation through `blinder_generate_image`.
The live catalog is **274 MCP tools** (**212** production tools plus
**62** core tools).

Blinder is built from Blender 5.3.0 source, with its own API and build. There
is no GUI, no `.blend` workflow, and no Blender compatibility contract. Keep
editable work in plain [Scene IR](scripts/modules/blinder/scene_ir.schema.json)
(`.blinder.json`). Run locally without external models or plug in your own
[mesh, material, or motion provider](scripts/blinder_agent_kit/providers/README.md).

**Target platforms · Linux x64, Linux arm64, and macOS arm64.** Verify a
downloaded release tarball with `sha256sum -c SHA256SUMS.txt` (Linux) or
`shasum -a 256 -c SHA256SUMS.txt` (macOS). Unpack
`blinder-*-linux-x64.tar.gz`, `blinder-*-linux-arm64.tar.gz`, or
`blinder-*-macos-arm64.tar.gz`, run `./blinder --version`, then
`./print-mcp-config.sh` for client snippets. linux-arm64 uses the same
relocatable layout as linux-x64; a download succeeds only after that
artifact is published on the GitHub Release. Or
[build on Linux x64](#building-on-linux-x64) /
[build on Linux arm64](#building-on-linux-arm64) /
[build on macOS arm64](#building-on-macos-arm64). On minimal Ubuntu
installations, install `libgl1`, `libegl1`, and `libx11-6` first; no display
server is required. On Ubuntu 24.04, the optional MaterialX
`PyMaterialXRenderGlsl` binding also needs `libopengl0` and `libxt6t64`.
Windows is not a current target.

Install a published relocatable package with
`scripts/install_blinder.sh` (`BLINDER_VERSION` required). The installer
detects linux-x64, linux-arm64, and macos-arm64, downloads from
`BLINDER_RELEASE_BASE` (default
`https://github.com/Entropitron/blinder/releases/download`), and requires a
matching SHA-256 file for remote downloads. A missing artifact fails with
the URL instead of inventing a package. Headless OCI recipes live in
[`Dockerfile`](Dockerfile) (CPU) and [`docker/`](docker/README.md) (optional
CUDA). Those images consume a staged tarball or local install; they do not
compile Blinder.

[Agent instructions](scripts/blinder_agent_kit/SKILL.md) · [Production guide](PRODUCTION.md) · [Release acceptance criteria](tests/blinder/RELEASE_GATES.md)

## Connect an agent

Point your MCP client at the absolute path to `blinder`. One stdio process
holds one live scene across calls.

```json
{
  "mcpServers": {
    "blinder": {
      "command": "/ABS/PATH/TO/blinder",
      "args": [
        "-c", "mcp",
        "--compact",
        "--no-python",
        "--default-timeout", "60",
        "--max-objects", "5000"
      ]
    }
  }
}
```

In compact `--no-python` mode, Blinder advertises two tools:

- `blinder_discover` — call with `{}` for operation names, a keyword
  `query` such as `"calibrate camera"` for matches, or an exact operation
  name for its full JSON schema. Optional `profile` and `prefix` filters
  narrow the catalog. When the server is started with `--profile`, matches
  stay inside that profile.
- `blinder_invoke` — call with `{"operation": "<name>", "arguments": {...}}`.

Omit `--compact` to advertise every operation schema directly. Limit the
listed catalog with `--profile` (`full`, `core`, `cad`, `character`,
`lookdev`, `game`, `video`, or a comma-separated union). `--strict-profile`
rejects `tools/call` for tools outside that profile. `--compact-schemas`
shortens `tools/list` descriptions and schemas. Search the full catalog
with `blinder_discover_tools` by keyword, profile, or prefix. Live resources
include `blinder://scene/ir`, `blinder://scene/summary`, `blinder://info`,
`blinder://api/reference`, `blinder://export/profiles`,
`blinder://materials/presets`, and `blinder://lighting/presets`.

The default transport is stdio. For Streamable HTTP, start:

```bash
blinder -c mcp --transport http --host 127.0.0.1 --port 8765 --auth-token "$BLINDER_MCP_AUTH_TOKEN"
```

The endpoint defaults to `/mcp`. After `initialize`, send `Mcp-Session-Id`
on later requests. When a token is set, pass `Authorization: Bearer …`.
A request that includes `Accept: text/event-stream` and a `progressToken`
receives SSE progress notifications. Browser `Origin` values must be
loopback, or match a non-loopback bind host. A non-loopback `--host`
requires `--auth-token` or `BLINDER_MCP_AUTH_TOKEN` unless
`--allow-unauthenticated` is set. `--profile`, `--strict-profile`,
`--compact`, and `--compact-schemas` apply on HTTP the same way as stdio.

## Publish your first GLB

Use the [42 cm task lamp](tests/blinder/fixtures/task_lamp.blinder.json).
Its recipe includes a moving hinge, bulb socket, switch event, and collision
proxy. In one session, send each line below as the arguments of a separate
`blinder_invoke` call (replace `/repo` and `/work` with absolute paths on
the server and use a new output directory):

```jsonl
{"operation":"blinder_load_scene","arguments":{"filepath":"/repo/tests/blinder/fixtures/task_lamp.blinder.json"}}
{"operation":"blinder_plan_delivery","arguments":{"profile":"gltf_game","required":["animation"],"budgets":{"max_draws":4,"max_visible_triangles":12000}}}
```

Inspect `blocked`. When it is empty, publish and keep the returned
`manifest_sha256` separately from the package, substituting it for `RECEIPT`
in the verification call:

```jsonl
{"operation":"blinder_publish_asset","arguments":{"profile":"gltf_game","required":["animation"],"budgets":{"max_draws":4,"max_visible_triangles":12000},"output_dir":"/work/lamp"}}
{"operation":"blinder_verify_delivery","arguments":{"output_dir":"/work/lamp","expected_manifest_sha256":"RECEIPT"}}
```

Expect `ok: true`, 372 visible triangles, and 3 estimated draws. Open
`/work/lamp/asset.glb` in the target engine and inspect `delivery.json` for
the inventory and runtime bindings. Receipt verification checks package
integrity against your saved digest, not how an engine renders it.

For an end-to-end revision, relocation, and clean-process rebuild check, run
`python3 tests/blinder/handoff_test.py ./install_agent/blinder` from the
repository root.

## Verified workflows

- **Reference capture and reconstruction.**
  [Reconstruct from calibrated views](PRODUCTION.md#reconstruct-a-lamp-from-segmented-views),
  detect checkerboard targets, fit radial distortion, undistort inputs,
  triangulate landmarks, carve consensus visual hulls, project reference
  textures onto UV tiles, and [check a photographed object](tests/blinder/RELEASE_GATES.md#photographed-objects).
  Silhouettes alone cannot infer physical scale or hidden concavities.
- **Surface anchors and trajectory guards.**
  [Pick a surface point in an image](PRODUCTION.md#follow-a-surface-point-through-motion),
  follow it across fractional frames, guard its path during motion edits,
  and transfer anchors to check drift on lower-detail meshes.
- **Materials, scanning, and stylization.**
  [Scan a matte finish](PRODUCTION.md#scan-a-matte-material-under-moving-lights),
  [measure dielectric roughness from highlights](PRODUCTION.md#measure-roughness-from-highlights),
  [compose layered six-map PBR surfaces](PRODUCTION.md#make-a-custom-surface)
  with physical height scaling, or [publish stylized cel/toon/painterly/ink deliveries](PRODUCTION.md#publish-a-stylized-mesh)
  with portable Godot 4 bindings and unlit fallbacks.
- **Rigging, animation, and direct motion probing.**
  [Test an articulated linkage](PRODUCTION.md#test-a-moving-linkage) or
  [animate a character](PRODUCTION.md#animate-a-character) across LOD tiers
  and clips. [Check glTF motion between keys](PRODUCTION.md#check-gltf-motion-between-keys)
  or [probe a moving vertex in world space](PRODUCTION.md#probe-a-moving-vertex-without-importing-the-scene)
  after morphs, skinning, and parent transforms directly from a GLB.
- **Direct glTF 2.0 / GLB editing without scene conversion.**
  [Derive glTF/GLB siblings](PRODUCTION.md#edit-gltf-without-a-scene-conversion)
  with source-hash verification and strict JSON-pointer conflict checks.
  Covers all 33/33 core glTF 2.0 schema subjects, all 27/27 Khronos
  extensions (including `KHR_animation_pointer`, physical PBR material
  layers — `clearcoat`, `sheen`, `specular`, `ior`, `transmission`, `volume`,
  `dispersion`, `anisotropy`, `iridescence`, `emissive_strength`,
  `diffuse_transmission`, `retroreflection`, `unlit` —
  `KHR_materials_variants`, `KHR_node_visibility`, `KHR_node_selectability`,
  `KHR_node_hoverability`, `KHR_xmp_json_ld`, `KHR_texture_transform`,
  `KHR_texture_basisu` with stored mip pyramids and target-GPU byte budgets,
  `KHR_mesh_quantization`, `KHR_draco_mesh_compression`,
  `KHR_meshopt_compression`, `KHR_gaussian_splatting`, and
  `KHR_interactivity`), all 3/3 archived extensions
  (`KHR_materials_pbrSpecularGlossiness`, `KHR_techniques_webgl`, `KHR_xmp`),
  all 32/32 vendor extensions, and `KHR_materials_diffuse_roughness`.
- **Native OpenUSD authoring, layering, and streaming.**
  [Author USDA and USDC stages directly](PRODUCTION.md#author-native-usd-without-a-scene-conversion)
  across all 135/135 registered OpenUSD schemas (133 in 26.08 plus
  `AuthorshipAPI` and `HydraPrimAPI` in 26.11): core `Usd` APIs, `UsdGeom`
  (`Mesh`, `Points`, linear/cubic `BasisCurves`, `NurbsCurves`,
  `HermiteCurves`, `NurbsPatch`, `TetMesh`, all eight analytic shapes with
  plugin-computed/refreshed extents, `Camera`, `BackPlateAPI`, `MotionAPI`,
  `GeomModelAPI`, `PrimvarsAPI`), `UsdShade` (`Material`, `Shader`,
  `NodeGraph`, `CoordSysAPI`, `MaterialBindingAPI`), `UsdLux` (all 19 light,
  filter, and shaping/shadow schemas), `UsdVol` (`Volume`, `OpenVDBAsset`,
  `Field3DAsset`, and `ParticleField` / 3D Gaussian Splats), `UsdPhysics`
  (rigid bodies, collision, joints, drives, limits, articulations),
  `UsdRender`, `UsdMedia`, `UsdUI`, `UsdLod`, `UsdProc`, `UsdHydra`,
  `UsdRi`, `UsdSemantics`, `UsdProfiles` (`ClaimsAPI`), and `Class` prims
  with `inherits`/`specializes` LIVRPS arcs.
  [Rig an existing USD asset](PRODUCTION.md#rig-an-existing-usd-asset),
  [revise UsdSkel takes](PRODUCTION.md#revise-a-native-usdskel-take) and
  recompute sampled bounds, [stream value clips](PRODUCTION.md#stream-a-usd-animation),
  [pack layered stages into USDZ](PRODUCTION.md#package-a-composed-usd-stage),
  or [convert a USD point cache to an animated GLB](PRODUCTION.md#convert-a-usd-point-cache-to-an-animated-glb)
  with bounded position and normal error.
- **Streaming worlds and moving actor layers.**
  [Publish deterministic world cells](PRODUCTION.md#stream-a-world) with
  `PointInstancer`, stable instance IDs, static collision boxes, clearance
  sweeps, route planning, cell HLOD bakes, prelit impostor atlases, and
  [independent moving actor layers](PRODUCTION.md#add-moving-actors) with
  pre-publish streaming memory budgets.
- **CAD, characters, retopo, lookdev, and delivery profiles.**
  Millimeter B-Rep solids run on `nanocct`: sketches, features, booleans,
  edge finishes, gears, fasteners, mates, assembly clearance, and STEP
  I/O. `blinder_retopo` can run Weft v6.2 through the packaged ONNX
  runtime. Characters use GNM heads plus GNM Body v4 and groom, card, and
  fur-shell conversion. ActionMeshV2 jobs import an animated mesh on the
  first completed status. Cycles lookdev accepts `color_management`,
  `bloom`, and `aovs` on beauty renders. `blinder_render_video`,
  `blinder_edit_video`, and `blinder_mux_audio` write and cut movies with
  native FFmpeg. `blinder_generate_image` calls a host image or texture
  generator. Publish or package USDZ with profile `realitykit` for Apple
  RealityKit, Quick Look, and visionOS checks. `blinder_verify_delivery`
  also accepts opt-in profiles `webgl`, `unreal`, `unity`, and `print3d`.
  `blinder_diff_scene` compares Scene IR documents. `blinder_visual_qa`
  scores a render against a reference with SSIM, edge alignment,
  silhouette IoU, RGB color distance, and an optional diff heatmap PNG.
  Scene IR `schema_version` `"1.1"` persists `lookdev`, camera optics and
  DOF, `motion_blur`, CAD `solids` with datums, face tags, and mates, plus
  `metadata` and `simulation`. Version `"1.0"` files still compile.
  `blinder_cloth_sim` runs a vectorized XPBD cloth solver.
  `blinder_fluid_bake` bakes a Mantaflow liquid or gas domain.
  `blinder_sweep` expands `grid`, `random`, `lhs`, and `sobol` designs.
  `blinder_contact_sheet` can write `turntable` and `heatmap` sheets.
  Sculpt symmetry accepts `radial`, `tiled`, and `combo`, plus
  `mirror_copy` and `break_symmetry`.

## Verification and evidence

Blinder separates fixture assertions, clean-host install tests, and physical
GPU runs rather than extrapolating from one to another:

- **Automated test suite.** 347 `tests/blinder/*_test.py` files, plus
  `benchmark_suite.py`, run via `tests/blinder/run_suite.py --include-all`
  or `--tier all` (348 suites). `--tier smoke` runs the curated smoke catalog,
  `--tier fast` skips the heaviest multi-minute suites, `--list` prints
  the selected paths, and `--json-report` writes timings and pass/fail
  results. Pull requests run `--tier fast` in `Linux x64 (fast)` when the
  prebuilt install cache hits, and the required `Linux x64 (blinder_agent_full)`
  job still runs `--tier fast` and then `--include-all`. Pushes to `main`
  keep the full `--include-all` suite and the clean-host install check.
  78 isolated installed-archive suites run via
  `tests/blinder/verify_install.py`
  (unpacking the verified `.tar.gz` to a path with spaces under a fresh
  `HOME` and stripped `env -i` environment).
- **Pull request CI.** `.github/workflows/blinder-agent.yml` runs the Linux
  x64 job on pull requests and skips the macOS arm64 job. A prebuilt-install
  cache hit on a pull request skips packaging and the clean-host install
  check unless packaging inputs changed (`build_files/blinder`,
  `scripts/blinder_agent_kit`, `tests/blinder/verify_install.py`, or the
  matching clean-host workflow). Pushes to `main` and `workflow_dispatch`
  still build macOS.
- **Independent readers and validators.** Verified offline against Godot 4.8
  (headless pose/physics and rendered pixel/draw comparisons), Three.js
  0.187.0, Babylon.js 9.39.0, Khronos `gltf-validator` 2.0.0-dev.3.10,
  `meshoptimizer`, and standalone OpenUSD 26.08 (28/28 `UsdValidation`
  checks, 0 issues) and 26.11 (30/30 `UsdValidation` checks, 0 issues).
- **Interchange coverage registry.** Run
  `python3 tests/blinder/coverage_registry.py` to inspect exact per-operation
  evidence. The catalog maps all **243/243** interchange subjects (zero
  unclaimed subjects): 33/33 glTF 2.0 core schema subjects, 27/27 Khronos
  glTF extensions, 3/3 archived glTF extensions, 32/32 vendor glTF
  extensions, 1/1 glTF behavior, 1/1 outside-snapshot extension
  (`KHR_materials_diffuse_roughness`), 135/135 OpenUSD schemas, and 11/11
  USD composition/interchange behaviors. Those subjects declare **1,393**
  operations; **551** of those operations are still unclaimed (no fixture
  is mapped, including operations that do not apply, such as playback on
  non-animated schemas). Check each subject's per-operation `sources` and
  independent reader versions. Preserving or authoring a schema never
  implies renderer support.
- **Hardware GPU checks.** Verified on an NVIDIA GeForce RTX 5070 (Blackwell
  SM 12.0, driver 620.85.02) for both Godot 4.8 Vulkan Mobile deliveries and
  packaged Cycles CUDA/OptiX/CPU OpenImageDenoise path tracing in a stripped
  `env -i` environment (85.50 dB CUDA vs CPU, 83.82 dB OptiX vs CPU, and
  MCP `blinder_render_view(device="GPU")` hardware ray tracing on OptiX). On
  Apple Silicon, Cycles Metal compiled `kernel.metal` and
  `blinder_render_view(device="GPU")` rendered on a native Mac; hosted
  macOS CI sets `BLINDER_DISABLE_GPU=1` so the paravirtual Metal device
  does not recompile kernels in every test process.
  `tests/blinder/gpu_smoke_test.py` repeats that check only when a GPU is
  present. The agent preset keeps `WITH_METAL_BACKEND` OFF.

See [verification commands](PRODUCTION.md#verify-a-build), the
[interchange report](PRODUCTION.md#read-the-interchange-report), and the
[release gates](tests/blinder/RELEASE_GATES.md) for exact measurements,
hashes, and caveats.

## Trusted automation

Remove `--no-python` to allow arbitrary Python in the scene process. In
compact mode call `blinder_run_python` directly, not through
`blinder_invoke`. For example, after loading the lamp:

```json
{"code":"result = sorted(obj.name for obj in blinder.context.scene.objects)"}
```

Read `ok` and `result` in the response. Use `blinder.data` and `blinder.ops`
for custom modeling and `numpy` for map generation. Python can modify files
and scene state; exceptions do not undo edits. Neither mode is a sandbox:
use a dedicated workspace, appropriate filesystem permissions, and trusted
providers. `blinder -c mcp --help` lists time, memory, and object limits.
For non-MCP clients, `blinder -c serve` speaks JSON-RPC over stdio or
`--socket PATH`.

## CMake presets

`CMakePresets.json` defines three Ninja configure presets:

- `agent-full` matches `build_files/cmake/config/blinder_agent.cmake`
  (headless agent, Cycles on, optional USD/glTF libraries off unless you
  pass extra `-D` flags).
- `agent-lite` inherits `agent-full` and sets `WITH_CYCLES=OFF` for a
  faster compile. It still produces a runnable `blinder`.
- `macos-arm64` inherits `agent-full` and sets
  `CMAKE_OSX_ARCHITECTURES=arm64`.

```bash
cmake --preset agent-full
cmake --build --preset agent-full
cmake --preset agent-lite
cmake --build --preset agent-lite
```

CI and release builds still configure with
`build_files/cmake/config/blinder_agent_full.cmake`, which turns on USD,
glTF compression, CUDA/OptiX, FFmpeg, and the other full-agent libraries.

## Building on Linux x64

Start with Git LFS, GCC 14, Ninja, EGL/GL development libraries, and the
precompiled `lib/linux_x64` tree. Follow the
[Linux workflow](.github/workflows/blinder-agent.yml) to prune unused
libraries, fetch `libktx`/`manifold`/`openvdb`/`fftw3` if missing, rebuild
OpenUSD without volumes and Embree without SYCL, and set `BLINDER_CUDA_ROOT`
and `BLINDER_OPTIX_ROOT` to the toolkits used for the full build. Then run:

```bash
git lfs pull --include="release/datafiles/**"
cmake -G Ninja -S . -B build_agent \
  -C build_files/cmake/config/blinder_agent_full.cmake \
  -DCMAKE_C_COMPILER=gcc-14 -DCMAKE_CXX_COMPILER=g++-14 \
  -DCUDA_TOOLKIT_ROOT_DIR="$BLINDER_CUDA_ROOT" \
  -DCUDA_NVCC_EXECUTABLE="$BLINDER_CUDA_ROOT/bin/nvcc" \
  -DCUDA13_TOOLKIT_ROOT_DIR="$BLINDER_CUDA_ROOT" \
  -DCUDA13_NVCC_EXECUTABLE="$BLINDER_CUDA_ROOT/bin/nvcc" \
  -DCUDA_HOST_COMPILER="$(command -v g++-14)" \
  -DOPTIX_ROOT_DIR="$BLINDER_OPTIX_ROOT" \
  -DWITH_INSTALL_PORTABLE=ON -DWITH_PYTHON_INSTALL=ON \
  -DCMAKE_INSTALL_PREFIX="$PWD/install_agent" \
  -DCMAKE_BUILD_TYPE=Release
ninja -C build_agent install
python3 tests/blinder/smoke_test.py "$PWD/install_agent/blinder"
```

## Building on Linux arm64

Linux arm64 is a first-class relocatable target. Use an aarch64 host, Git
LFS, and the precompiled `lib/linux_arm64` tree (same prune/rebuild pattern
as linux-x64, with `--platform linux-arm64` and
`--extra-lib-dir "$PWD/lib/linux_arm64"`). `package_release.py` accepts
`linux-arm64` even when you override `--platform`. Cross-packaging an
aarch64 install on an x86_64 runner is not supported.

```bash
git lfs pull --include="release/datafiles/**"
cmake -G Ninja -S . -B build_agent \
  -C build_files/cmake/config/blinder_agent_full.cmake \
  -DWITH_INSTALL_PORTABLE=ON -DWITH_PYTHON_INSTALL=ON \
  -DCMAKE_INSTALL_PREFIX="$PWD/install_agent" \
  -DCMAKE_BUILD_TYPE=Release
ninja -C build_agent install
python3 build_files/blinder/package_release.py \
  --install-dir "$PWD/install_agent" \
  --output-dir "$PWD/dist" \
  --platform linux-arm64 \
  --extra-lib-dir "$PWD/lib/linux_arm64"
```

CI on ubuntu-24.04 x64 skips the linux-arm64 package stub instead of
failing. See `.github/workflows/blinder-dist.yml`.

## Building on macOS arm64

Start with Git LFS, CMake, Ninja, and the precompiled `lib/macos_arm64`
tree. Follow the
[macOS arm64 job](.github/workflows/blinder-agent.yml) to prune unused
libraries, fetch `libktx`/`manifold`/`openvdb`/`fftw3` if missing, and
rebuild OpenUSD without volumes. Then run:

```bash
git lfs pull --include="release/datafiles/**"
cmake -G Ninja -S . -B build_agent \
  -C build_files/cmake/config/blinder_agent_full.cmake \
  -DCMAKE_OSX_ARCHITECTURES=arm64 \
  -DWITH_INSTALL_PORTABLE=ON -DWITH_PYTHON_INSTALL=ON \
  -DCMAKE_INSTALL_PREFIX="$PWD/install_agent" \
  -DCMAKE_BUILD_TYPE=Release
ninja -C build_agent install
python3 tests/blinder/smoke_test.py "$PWD/install_agent/blinder"
```

The relocatable archive is ad-hoc signed so Apple Silicon can execute it.
Developer ID signing and notarization stay off unless
`BLINDER_MACOS_SIGN_IDENTITY` is set; notary credentials
(`BLINDER_MACOS_NOTARY_PROFILE`, or Apple ID / API key variables) are
optional after that. Linux packaging never requires those variables.

Leave `BLINDER_DISABLE_GPU` unset on a native Mac so Cycles can use Metal
compute when that device is compiled in; set `BLINDER_DISABLE_GPU=1` only
when you need the CPU path (as hosted CI does). `WITH_METAL_BACKEND` stays
OFF: that viewport backend was removed. Cycles GPU smoke is
`python3 tests/blinder/gpu_smoke_test.py ./install_agent/blinder` and skips
with a clear message when no device is present or GPU is disabled.

## License and trademark

Blinder is distributed under **GPL-3.0-or-later**. Files that came from
upstream keep their original licenses and copyright notices (primarily
GPL-2.0-or-later; see `release/license/texts/`). New Blinder files are
GPL-3.0-or-later.

**Blender** is a trademark of the Blender Foundation. Blinder is not
affiliated with, endorsed by, or associated with the Blender Foundation.

Upstream's own readme is kept at [`README.blender.md`](README.blender.md) so
those notices stay with the tree.
