<!--
SPDX-FileCopyrightText: 2026 Entropitron
SPDX-License-Identifier: GPL-3.0-or-later
-->

<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="doc/blinder/assets/logo/blinder-logo-dark.png" />
    <source media="(prefers-color-scheme: light)" srcset="doc/blinder/assets/logo/blinder-logo-light.png" />
    <img alt="Blinder" src="doc/blinder/assets/logo/blinder-logo-light.png" width="460" />
  </picture>
</p>

# Blinder

**Blinder** is a headless-first fork of [Blender](https://www.blender.org) 5.3.0
built for AI agents to generate, inspect, bake, and export production 3D assets.

Humans are not expected to drive a Blinder GUI — Blinder outputs standard 3D
formats (glTF 2.0 / GLB, OBJ, STL, PLY, FBX, USD, `.blend`) and renders for
humans, game engines, and downstream pipelines.

## Why Blinder

Upstream Blender is designed around an interactive desktop UI. Driving it from
AI agents hits recurring friction: slow GUI/keymap startup, default starter
objects polluting exports, silent exit code `0` on uncaught Python exceptions,
user-config leakage, and UI-context-dependent operators.

Blinder addresses this directly while preserving full `bpy`, `bmesh`, Geometry
Nodes, Cycles, and `.blend` compatibility:

- **Headless-first & deterministic by default** (`WITH_BLINDER_AGENT=ON`):
  starts in background, factory-startup, offline mode with no user-config reads
  or writes (explicit CLI flags like `--online-mode` still override).
- **Clean empty scene on startup**: no default Cube, Camera, or Light.
- **Fail-fast scripting**: uncaught Python exceptions exit with code `1` by
  default (overridable via `--python-exit-code 0`).
- **Fast startup**: skips loading `bl_ui` panel modules, default GUI keymaps,
  recent-files history, `cycles.ui`, and UI-only add-ons (`bl_pkg`,
  `pose_library`) while keeping core geometry, UV, rigging, Cycles, and I/O
  pipelines ready.
- **Plain CLI everywhere**: builds a standalone `blinder` executable on both
  Linux and macOS (no `Blender.app` bundle), with headless Metal offscreen
  context support on Apple Silicon.

## Supported Platforms

- **Linux**: `linux_x64`, `linux_arm64` (headless EGL + Cycles CPU/GPU)
- **macOS**: `macos_arm64` (headless Metal + Cycles CPU/Metal, plain CLI binary)
- **Windows**: not supported

## Quickstart

### Download Prebuilt Release (Linux `x64` & macOS `arm64`)

Prebuilt releases are self-contained, relocatable tarballs with embedded Python
3.13 + NumPy and all non-system shared libraries bundled (no system Python,
Homebrew runtime, or `LD_LIBRARY_PATH` required):

```bash
# 1. Download a release tarball from GitHub Releases and unpack anywhere
tar -xzf blinder-<version>-linux-x64.tar.gz   # or macos-arm64
cd blinder-<version>-linux-x64

# 2. Verify it runs standalone
./blinder --version

# 3. Print ready-to-paste MCP configs for Cursor, Claude Code, Claude Desktop, and Codex CLI
./print-mcp-config.sh
```

### Connect to an AI Agent via MCP (`blinder -c mcp`)

Run Blinder directly as a zero-dependency **Model Context Protocol (MCP)** stdio
server for Cursor, Claude Code, Claude Desktop, Codex CLI, or any MCP-compatible
agent harness:

- **Cursor (`.cursor/mcp.json`) / Claude Desktop (`claude_desktop_config.json`)**:

```json
{
  "mcpServers": {
    "blinder": {
      "command": "/ABS/PATH/TO/blinder",
      "args": ["-c", "mcp", "--default-timeout", "60", "--max-objects", "5000"]
    }
  }
}
```

- **Claude Code**:

```bash
claude mcp add blinder -- /ABS/PATH/TO/blinder -c mcp --default-timeout 60 --max-objects 5000
```

- **Codex CLI (`~/.codex/config.toml`)**:

```toml
[mcp_servers.blinder]
command = "/ABS/PATH/TO/blinder"
args = ["-c", "mcp", "--default-timeout", "60", "--max-objects", "5000"]
```

`blinder -c mcp` isolates fd 1 so C/C++ logs never corrupt MCP stdio framing,
exposes 40 schema-validated tools (with read-only/destructive annotations),
returns **vision-native base64 PNG `image` blocks** directly from
`blinder_render_view`, `blinder_render_multiview`, and `blinder_render_turntable`
(supporting `beauty`, `clay`, `face_orientation`, `uv_checker`, `wireframe`, and
`object_id` segmentation masks), compiles, saves, loads, and patches plain-text
git-diffable **Scene IR (`.blinder.json`)** (`blinder_compile_scene`,
`blinder_save_scene`, `blinder_load_scene`, `blinder_patch_scene`, including
`animation` clips), authors headless keyframes and object/camera turntables
(`blinder_animate`), builds articulated armatures and poses mechanical joints
(`blinder_rig`: rigid vertex-group or bone-parent binds, distance skinning,
keyframes, and rig inspection), sets up auto-scaled studio, Nishita-sky, and HDRI lighting
rigs (`blinder_setup_lighting`, including an optional cyclorama backdrop),
inspects and composes non-destructive **OpenUSD** sublayer
stages and authors VariantSets plus UsdPreviewSurface material-override layers
(`blinder_usd_stage` actions `inspect`, `compose`, `variant_set`,
`material_override`),
builds declarative Shader & Geometry Node graphs plus 8 curated procedural PBR
presets (`blinder_build_shader`, `blinder_build_geometry_nodes`,
`blinder_inspect_nodes`, `blinder_patch_nodes`), provides exact BVH spatial
queries & placement (`blinder_spatial_check`, `blinder_spatial_raycast`,
`blinder_spatial_place`), builds watertight parametric assemblies and scatters
them with seeded BVH raycasts (`blinder_generate_asset`, `blinder_scatter`),
cleans, decimates, remeshes, and writes USD LOD VariantSets
(`blinder_optimize_mesh`),
cuts, joins, and intersects meshes with the Exact or Float solver
(`blinder_boolean`; Scene IR `booleans` bake the same result),
writes a self-contained HTML lookdev and QA review (`blinder_generate_report`, also `blinder -c report`),
imports external 3D assets (`blinder_import_asset`),
serves 7 live `blinder://` resources (including `blinder://scene/ir` and
`blinder://lighting/presets`) and 3
workflow prompts, and includes `blinder_introspect` for live Blender 5.3
operator, RNA, node-socket, and `blinder.*` API discovery. Legacy binary
`.blend` files are intentionally retired from Blinder's public API and MCP
contract in favor of plain-text `.blinder.json` Scene IR, OpenUSD, and glTF 2.0.

### One-Shot Headless Scripts

Run a procedural Python script using Blinder's stateless, ID-addressed Python
API against an empty headless scene (no global selection state, no `bpy.ops`
boilerplate):

```bash
./install_agent/blinder --python-expr "
import blinder

with blinder.batch():
    box = blinder.create_cube('Box', size=2.0)
    blinder.add_modifier(box, 'BEVEL', width=0.1, segments=2)
    mat = blinder.create_pbr_material('Paint', base_color=(0.2, 0.5, 0.9), roughness=0.3)
    blinder.assign_material(box, mat)

blinder.export_gltf('box.glb', targets=[box])
"
```

No `-b`, `--factory-startup`, `--offline-mode`, or `--python-exit-code 1` flags
are needed on agent builds — those are already the defaults. Raw `bpy` and
`bmesh` continue to work unchanged alongside `blinder`.

### Persistent Worker Mode (`blinder -c serve`)

Start a long-lived headless JSON-RPC 2.0 worker over fd-isolated `stdio` (or a
`0600` Unix domain socket via `--socket /path/to/blinder.sock`) to avoid
per-step process startup and keep scenes hot in memory across agent turns:

```bash
./install_agent/blinder -c serve --default-timeout 30 --max-objects 5000
```

Supported JSON-RPC methods: `ping`, `info`, `exec` (with pre-injected
`blinder`, `bpy`, `bmesh`, `mathutils`, optional persistent `namespace`,
`return_expr`, `timeout_s`, and transactional `rollback_on_error`), `op.call`,
`scene.summary`, `scene.inspect`, `scene.reset`, `scene.import_asset`,
`scene_ir.compile`, `scene_ir.extract`, `scene_ir.save`, `scene_ir.load`,
`scene_ir.patch`, `usd.inspect`, `usd.compose`, `usd.variant_set`,
`usd.material_override`, `anim.set_keyframes`, `anim.turntable`,
`anim.render_turntable`, `anim.clear`, `rig.create`, `rig.bind_rigid`,
`rig.bind_skinned`, `rig.set_pose`, `rig.reset_pose`, `rig.inspect`,
`lighting.presets`, `lighting.setup`,
`lighting.clear`, `inspect.mesh`, `inspect.scene`,
`spatial.intersections`, `spatial.grounding`, `spatial.snap_to_ground`,
`spatial.place_on_top`, `spatial.align`, `spatial.raycast`, `generators.catalog`,
`generators.generate`, `generators.scatter`, `optimize.cleanup`, `optimize.decimate`,
`optimize.remesh`, `optimize.lod_chain`, `optimize.usd_lod`, `boolean.apply`, `report.generate`, `nodes.presets`,
`nodes.build_shader`, `nodes.create_material_preset`, `nodes.build_geometry`,
`nodes.set_inputs`, `nodes.inspect`, `nodes.patch`, `introspect.api`, `introspect.operator`, `introspect.rna`,
`introspect.nodes`, `qa.validate`, `export.profiles`, `export.asset`,
`render.probe`, `render.view`, `render.multiview`, `bake.pbr`,
`textures.bake_material`, `textures.bake_scene`, `textures.inspect`,
`checkpoint.create`, `checkpoint.list`, `checkpoint.restore`, and `shutdown`.
Every `exec` and `op.call` response includes captured Python stdout/stderr and
structured C++ `ReportList` entries (`type`, `message`, `source`,
`session_uid`).

### One-shot CLI (`build`, `validate`, `render`, `inspect`, `report`)

Alongside `serve` and `mcp`, agent builds register five one-shot commands.
`--help` exits 0. `--json` prints one JSON object on stdout and isolates fd 1
so C/C++ logs cannot corrupt it.

```bash
./install_agent/blinder -c build scene.blinder.json -o out.glb --profile gltf_glb --json
./install_agent/blinder -c validate out.glb --preset web_gltf --strict --json
./install_agent/blinder -c render out.glb -o preview.png --view iso --resolution 256x256 --json
./install_agent/blinder -c render out.glb -o views/ --views front,iso --json
./install_agent/blinder -c render out.glb --turntable --frames 8 -o turntable/ --json
./install_agent/blinder -c inspect out.glb --spatial --json
./install_agent/blinder -c report out.glb -o review.html --resolution 256x256 --samples 8 --json
```

`build` compiles a `.blinder.json` scene, optionally runs IR exports and
`--output`/`--profile`, then runs spatial and QA checks (exit 1 on a strict QA
failure, exit 2 on an error). `validate` accepts a scene or an external asset
(`.glb`, `.gltf`, `.obj`, `.stl`, `.ply`, `.fbx`, `.usd`, `.usda`, `.usdc`,
`.usdz`). `render` writes a still, a multiview sheet, or a turntable.
`inspect` reports scene, mesh, USD-stage, and optional spatial data.
`report` loads a `.blinder.json` scene or an external asset and writes one
self-contained HTML file (inline CSS, base64 PNGs, escaped names) with a
PASS/FAIL header, beauty contact sheet, optional diagnostics and turntable,
QA findings, spatial checks, and Scene IR. `--strict` exits 1 when QA or
spatial checks fail.

### External Python client (`blinder_client`)

`scripts/blinder_client/` is a zero-dependency SDK (no `bpy` import) for driving
`blinder -c serve` from another Python process. Release bundles copy it to
`sdk/blinder_client/`.

```python
import sys
sys.path.insert(0, "scripts")  # or "sdk" in a release bundle
from blinder_client import BlinderClient

with BlinderClient("./install_agent/blinder", transport="stdio", timeout=120) as client:
    client.compile_scene(spec)
    client.qa_validate(preset="web_gltf")
    client.export_asset("out.glb", profile="gltf_glb", qa_strict=True)
```

`transport="unix"` launches a socket worker. `BlinderClient.connect_socket(path)`
attaches to one that is already listening. RPC failures raise `BlinderClientError`
with `code`, `message`, `data`, and `reports`.

## Building from Source

For the full production stack (**OpenUSD + MaterialX + Draco + meshoptimizer +
Embree 4 + OpenImageDenoise + OpenSubdiv**) using Blender's precompiled 5.3
libraries (`lib/linux_x64` or `lib/macos_arm64`), use `blinder_agent_full.cmake`:

```bash
cmake -G Ninja \
  -C build_files/cmake/config/blinder_agent_full.cmake \
  -S . -B build_agent \
  -DWITH_INSTALL_PORTABLE=ON \
  -DWITH_PYTHON_INSTALL=ON \
  -DCMAKE_INSTALL_PREFIX="$PWD/install_agent" \
  -DCMAKE_BUILD_TYPE=Release

ninja -C build_agent
ninja -C build_agent install
```

For minimal Linux builds using system packages without precompiled libraries,
use `build_files/cmake/config/blinder_agent.cmake` with `-DWITH_LIBS_PRECOMPILED=OFF`.

To package an installed build into a self-contained relocatable `.tar.gz` (with
bundled Python 3.13 + NumPy, rewritten `$ORIGIN`/`@rpath` shared libraries,
`INSTALL.md`, `print-mcp-config.sh`, the `agent-kit/` skill (`SKILL.md` plus
starter `.blinder.json` templates when `scripts/blinder_agent_kit/` is present),
the zero-dependency `sdk/blinder_client/` Python client (when
`scripts/blinder_client/` is present), and a clean-env self-check):

```bash
python3 build_files/blinder/package_release.py \
  --install-dir ./install_agent \
  --output-dir ./dist \
  --python-bin python3.13 \
  --extra-lib-dir /opt/blinder-deps/lib \
  --strip-binaries \
  --report-json ./dist/size-report.json
```

Packaging slims the tarball by default:

- `--prune-gui-scripts` (default on, opt out with `--no-prune-gui-scripts`) removes
  GUI-only payload headless Blinder does not load: `datafiles/icons`,
  `datafiles/locale`, `datafiles/studiolights/matcap`, `datafiles/assets/brushes`,
  interface-theme / keyconfig / tracking presets, and the `ui_translate`,
  `pose_library`, `viewport_vr_preview`, and `copy_global_transform` add-ons.
  `addons_core/bl_pkg` is removed only when `scripts/startup` does not import it
  (agent builds skip that add-on).
- `--strip-binaries` is opt-in. On Linux it runs `strip --strip-unneeded` on ELF
  shared libraries and the `blinder` executable (`--strip-debug` if the stronger
  pass is refused). On macOS it runs `strip -x` before ad-hoc `codesign`. Missing
  `strip`, or a binary that cannot be stripped, is skipped.
- `--report-json PATH` writes `total_uncompressed_bytes`, `tarball_bytes`,
  `compression_ratio` (uncompressed / tarball), prune and strip savings, and the
  largest directories and files. The same breakdown is printed as a table.

Useful CMake overrides:

- `-DWITH_CYCLES=OFF` — faster development builds when Cycles isn't needed.
- `-DWITH_USD=ON -DWITH_EMBREE=ON -DWITH_OPENSUBDIV=ON -DWITH_OPENIMAGEDENOISE=ON`
  — enable optional libraries when precompiled dependencies are available.
- `-DWITH_VULKAN_BACKEND=ON` — opt into Vulkan when recent Vulkan/shaderc
  headers are installed.

For exact Ubuntu 24.04 dependency versions (Python 3.13, GCC 14, Eigen 5,
fmt 12.1.0, OpenColorIO 2.5.0, OpenImageIO 3.1.16.0), see
[`.github/workflows/blinder-agent.yml`](.github/workflows/blinder-agent.yml).
General upstream build documentation is in Blender's
[Build Handbook](https://developer.blender.org/docs/handbook/building_blender/).

> The internal CMake target remains named `blender` so in-tree references keep
> working; the built executable is `blinder`.

## Testing

Run the end-to-end headless smoke, persistent worker, Phase 3 API, Phase 4
render/bake/inspection, and Phase 5 export/QA test suites against an installed
binary:

```bash
python3 tests/blinder/smoke_test.py ./install_agent/blinder
python3 tests/blinder/worker_test.py ./install_agent/blinder
python3 tests/blinder/phase3_test.py ./install_agent/blinder
python3 tests/blinder/phase4_test.py ./install_agent/blinder
python3 tests/blinder/textures_test.py ./install_agent/blinder
python3 tests/blinder/phase5_test.py ./install_agent/blinder
python3 tests/blinder/mcp_test.py ./install_agent/blinder
python3 tests/blinder/cli_client_test.py ./install_agent/blinder
python3 tests/blinder/agent_eyes_test.py ./install_agent/blinder
python3 tests/blinder/nodes_test.py ./install_agent/blinder
python3 tests/blinder/scene_ir_test.py ./install_agent/blinder
python3 tests/blinder/usd_anim_test.py ./install_agent/blinder
python3 tests/blinder/lighting_test.py ./install_agent/blinder
python3 tests/blinder/rigging_test.py ./install_agent/blinder
python3 tests/blinder/agent_e2e_test.py ./install_agent/blinder
python3 tests/blinder/benchmark_suite.py ./install_agent/blinder
python3 tests/blinder/perf_profile.py ./install_agent/blinder --json-out ./dist/perf-profile.json
```

- `smoke_test.py`: branding, agent startup defaults, empty scene state,
  UI/add-on skipping, non-zero Python exit codes and overrides, `bmesh` +
  Principled BSDF export round-trips (glTF/GLB, OBJ, STL, PLY, FBX), and Cycles
  headless CPU rendering.
- `worker_test.py`: `blinder -c serve` over fd-isolated `stdio` and Unix
  sockets, JSON-RPC error semantics, structured C++ `ReportList` capture,
  `memfile_undo` checkpoints and transactional rollback, wall-clock timeouts,
  object budgets, and clean signal shutdown.
- `phase3_test.py`: `bpy_op_view_layer_update` multi-scene scoping and
  `blinder.batch()` speedup, decoupled headless operators (`view3d.snap_*`,
  `transform.*_orientation`, `mesh.bevel`), stateless `blinder.*` primitives,
  modifiers, UV/mesh ops, materials, targeted exports, selection-preservation
  invariants, and `scene.inspect` worker integration.
- `textures_test.py`: bakes procedural presets (`wood`, `brushed_metal`) and custom
  shader graphs into portable image-backed Principled materials (`bake_material_to_pbr`,
  `bake_scene_materials`, `inspect_material_textures`), checks ORM/normal colorspaces and
  pixel variance, and verifies a strict `gltf_glb` export embeds PNG textures.
- `phase4_test.py`: headless Cycles GPU/CPU device probe & fallback,
  geometric/topological mesh & scene inspection (`inspect_mesh_geometry`,
  `inspect_scene`), synchronous self-bake & high-to-low PBR baking (`bake_pbr`
  with metallic Base Color bypass, 16-bit normals, and glTF ORM packing),
  auto-framed multi-view diagnostic renders + contact sheets, and Phase 4
  worker RPC methods.
- `phase5_test.py`: pre-export asset QA presets (`game_realtime`, `web_gltf`,
  `print_3d`, `film_vfx`, `raw_mesh`) and defect detection (topology, UVs,
  Principled shader graph, missing textures, NaN geometry, scale, budgets),
  standardized export profiles across glTF, USD, FBX, OBJ, STL, and PLY with
  strict/advisory QA gating, SHA-256 verification, manifests, and Phase 5
  worker RPC methods (`qa.validate`, `export.profiles`, `export.asset`).
- `cli_client_test.py`: `blinder -c build|validate|render|inspect|report` (`--help`,
  starter-scene GLB build, strict QA pass/fail, still / multiview / turntable
  PNGs, JSON inspect) and the zero-dependency `blinder_client` SDK over stdio,
  a launched Unix socket, and `connect_socket`.
- `report_test.py`: self-contained `generate_qa_report` HTML (embedded PNGs,
  escaped object names, beauty/diagnostics/turntable/QA/Scene IR, temp-dir
  cleanup), `blinder -c report` help and strict JSON output, MCP
  `blinder_generate_report`, and the client `generate_qa_report` method.
- `mcp_test.py`: native `blinder -c mcp` stdio server handshake, fd-1
  isolation, 39 typed tools, `blinder://` resources, prompts, vision-native
  base64 PNG outputs for `blinder_render_view` / `blinder_render_multiview` /
  `blinder_render_turntable`, strict QA error handling, checkpoint rollback,
  temp-dir cleanup, and live API/operator/RNA/node-socket introspection
  (`blinder_introspect` and `introspect.*` worker RPCs).
- `agent_eyes_test.py`: BVH mesh intersection & flush-touching detection,
  rotated-mesh tight grounding & deterministic placement (`snap_to_ground`,
  `place_on_top`, `align_objects`, `raycast`), pixel-verified diagnostic Cycles
  render modes (`face_orientation`, `uv_checker`, `wireframe`, `clay`,
  `object_id` with linked duplicates), state restoration, and MCP integration.
- `scene_ir_test.py`: declarative `.blinder.json` compile, save/load round-trip,
  patch/diff, transactional rollback, arbitrary-mesh extract, and OpenUSD
  sublayer compose/inspect through MCP.
- `usd_anim_test.py`: USDA VariantSets and non-destructive UsdPreviewSurface
  material-override layers, headless keyframes (Blender 5.3 channelbag
  interpolation, selection preserved), object and camera turntables,
  `clear_animation` action cleanup, turntable contact sheets with no leaked
  cameras/lights/worlds, Scene IR `animation` round-trip, and the
  `blinder_animate` / `blinder_render_turntable` / extended `blinder_usd_stage`
  MCP tools.
- `lighting_test.py`: auto-scaled studio, product, Nishita sky, rim, and gallery
  rigs render distinct non-black Cycles frames, HDRI load and missing-path
  errors, cyclorama framing, `clear_lighting`, Scene IR `lighting` round-trip,
  and `blinder_setup_lighting` / `blinder://lighting/presets`.
- `rigging_test.py`: articulated 3-bone robot arm, rigid binds, 90° evaluated
  deformation, linear joint interpolation at the midpoint frame, animated glTF
  skins, smooth skinned-cylinder bend, Scene IR `rigs` round-trip, and
  `blinder_rig` / `rig.*` client calls. Mode and selection are restored.
- `nodes_test.py`: declarative Cycles shader graph compilation (`ShaderNodeMix`
  RGBA socket resolution, `Math` duplicate socket indexing, `ColorRamp`,
  Principled BSDF legacy alias mapping, atomic error cleanup), 8 Cycles-verified
  procedural PBR material presets, declarative Geometry Nodes with Blender 5.3
  `mod.properties.inputs` binding, lossless inspect round-trip & incremental
  patching, and `serve` / `mcp` integration.
- `agent_e2e_test.py`: full autonomous agent MCP loop building a 6-part hero
  assembly (batch geometry + baked Geometry Nodes + curated PBR presets +
  spatial placement & zero-clipping/floating checks + beauty & `object_id`
  renders + `.blend` save/open round-trip with post-open checkpoints + strict
  QA-gated GLB export & re-import).
- `benchmark_suite.py`: loads every bundled Agent Kit starter scene
  (`scripts/blinder_agent_kit/templates/*.blinder.json`) through one persistent
  worker, checks spatial integrity and QA, renders a 2-view beauty contact
  sheet, exports `gltf_glb` with `qa_strict=True`, and composes a `#usda 1.0`
  wrapper stage.
- `perf_profile.py`: cold CLI startup (`--version`, `import blinder`), warm
  `blinder -c serve` time-to-ping and per-RPC latency (`scene_ir.compile` of
  `studio_prop.blinder.json`, spatial checks, QA, `gltf_glb` export, `64x64`
  render), MCP handshake plus `blinder_generate_asset` / `blinder_spatial_check` /
  `blinder_render_view`, and RSS from the `info` RPC. It also checks the
  packaging size-report and GUI-prune helpers. `--max-cold-ms` (default 5000)
  and `--max-warm-call-ms` (default 2000) are sanity ceilings.

## Roadmap

- **Phase 1 (done)**: Headless agent build preset, fast deterministic empty
  startup, plain macOS CLI + headless Metal, CI, and smoke tests.
- **Phase 2 (done)**: Persistent JSON-RPC worker (`blinder -c serve`),
  fd-isolated stdio/socket protocol, structured `ReportList` capture,
  transactional checkpoints (`memfile_undo`), and budgets/timeouts.
- **Phase 3 (done)**: Optimized headless `bpy_op_view_layer_update` +
  `blinder.batch()` deferred depsgraph updates, decoupled headless snap /
  orientation / bevel operators, and stateless ID-addressed `blinder` Python
  API (`scripts/modules/blinder/api.py` + `scene.inspect` RPC).
- **Phase 4 (done)**: Headless Cycles GPU/CPU probe with graceful CPU fallback,
  synchronous PBR texture baking (self-bake, high-to-low, metallic Base Color
  bypass, 16-bit normals, ORM packing), geometric/semantic mesh & scene
  inspection, and auto-framed multi-view diagnostic renders with contact sheets.
- **Phase 5 (done)**: Standardized export profiles (`gltf_glb`,
  `gltf_separate`, `gltf_game`, `usd_standard`, `usd_arkit`, `fbx_standard`,
  `fbx_unreal`, `fbx_unity`, `obj_standard`, `stl_standard`, `stl_print_mm`,
  `ply_standard`) and pre-export asset QA validation (`validate_asset`,
  `export_asset`, `qa.validate`, `export.profiles`, `export.asset`).
- **Native MCP Server & Live Introspection (done)**: Zero-dependency
  `blinder -c mcp` stdio server with vision-native base64 PNG render outputs,
  `blinder://` resources, workflow prompts, and live Blender 5.3 API/operator/
  RNA/node-socket introspection (`blinder.introspect`).
- **"Agent Eyes" — Spatial Reasoning & Diagnostic Render Passes (done)**:
  Exact BVH collision/grounding checks, raycasting, and deterministic placement
  (`blinder.spatial`), plus non-destructive Cycles diagnostic modes (`clay`,
  `face_orientation`, `uv_checker`, `wireframe`, `object_id` segmentation with
  color legend) across Python, `serve`, and MCP.
- **Declarative Shader & Geometry Nodes Builder (done)**: Declarative JSON/Python
  graph compiler, 8 curated procedural PBR material presets, Blender 5.3
  enabled-socket & `GeometryNodesModifierInterface` binding, lossless tree
  inspection, and incremental patching (`blinder.nodes`, `nodes.*` RPCs, and
  `blinder_build_shader` / `blinder_build_geometry_nodes` / `blinder_inspect_nodes`
  / `blinder_patch_nodes` MCP tools + `blinder://materials/presets`).
- **USD VariantSets, animation, and Agent Kit (done)**: non-destructive USDA
  VariantSets and UsdPreviewSurface lookdev layers (`usd.variant_set`,
  `usd.material_override`, `blinder_usd_stage`), headless keyframes and
  object/camera turntables (`anim.set_keyframes`, `anim.turntable`,
  `anim.render_turntable`, `anim.clear`, `blinder_animate`,
  `blinder_render_turntable`), Scene IR `animation` clips, and the bundled
  `agent-kit/` skill (`SKILL.md` + starter `.blinder.json` templates) exercised
  by `tests/blinder/benchmark_suite.py`.
- **CLI subcommands & Python client SDK (done)**: one-shot `blinder -c build`,
  `validate`, `render`, `inspect`, and `report` (JSON stdout with fd-1 isolation) plus
  the stdlib-only `blinder_client` package for `stdio` and Unix-socket workers.
- **Studio lighting & lookdev backdrops (done)**: auto-scaled headless rigs
  (`studio_three_point`, `softbox_product`, Blender 5.3 Nishita
  `outdoor_sun_sky`, `dramatic_rim`, `gallery_top`, `hdri_environment`),
  optional cyclorama backdrops, Scene IR `lighting`, and
  `blinder_setup_lighting` plus `blinder://lighting/presets`.
- **Parametric generators & BVH scatter (done)**: `blinder.generators` builds
  watertight room shells, tables, chairs, cabinets, staircases, and beveled
  enclosures, plus deterministic scatter onto upward surfaces. Scene IR accepts
  `"kind": "generator"` and `scatter_on_surface` constraints.
- **Mesh optimization, auto-LOD, and USD LOD VariantSets (done)**: `blinder.optimize`
  welds and repairs meshes, decimates to a triangle budget while keeping UVs,
  voxel-remeshes to a watertight surface, builds LOD0..N chains with optional
  high-to-low normal bakes, and writes a master `#usda 1.0` file whose `LOD`
  VariantSet references each LOD layer. Scene IR objects accept an `optimize`
  block.
- **Articulated rigging (done)**: `blinder.rigging` builds headless armatures,
  binds rigid links (`weights` for glTF/USD skins, or `bone_parent`) and
  distance-based skins, poses and keyframes joints, and round-trips through
  Scene IR `rigs` plus `rig.*` / `blinder_rig`.
- **Baked PBR texture maps (done)**: `blinder.textures` turns procedural Cycles
  materials into portable image-backed Principled materials (base color, glTF ORM,
  tangent normal) via `bake_material_to_pbr`, `bake_scene_materials`, and
  `inspect_material_textures`, exposed as `textures.*` RPCs and `blinder_bake_material`.
- **Self-contained visual QA report (done)**: `blinder.generate_qa_report`,
  `blinder -c report`, worker RPC `report.generate`, the client
  `generate_qa_report` method, and MCP `blinder_generate_report` write one
  HTML file with embedded PNGs, escaped text, and Scene IR.
- **Mesh booleans (done)**: `blinder.mesh_boolean` applies DIFFERENCE, UNION, or
  INTERSECT with the Exact (GMP) or Float solver and bakes the result into the
  target mesh. Scene IR `booleans` run after placement constraints. Extract
  stores the baked mesh and does not replay the cut. Exposed as `boolean.apply`,
  the client `mesh_boolean` method, and MCP `blinder_boolean`. 40 MCP tools and
  7 resources total.

## Security

Running untrusted `.blend` files or Python scripts executes arbitrary code by
design. Sandbox untrusted agent workloads at the OS/container level. See
[`SECURITY.md`](SECURITY.md) for disclosure and security guidance.

## License & Attribution

Blinder is distributed under **GPL-3.0-or-later**. Upstream Blender files
retain their original licenses (primarily GPL-2.0-or-later; see `doc/license/`)
and copyright headers; new Blinder files are licensed under GPL-3.0-or-later.

Blender is a free and open-source 3D creation suite. **Blender** is a trademark
of the Blender Foundation. Blinder is an independent fork and is not
affiliated with, endorsed by, or associated with the Blender Foundation.

- Upstream README: [`README.blender.md`](README.blender.md)
- Upstream sync, Git LFS, and branding details: [`doc/blinder/UPSTREAM_SYNC.md`](doc/blinder/UPSTREAM_SYNC.md)
