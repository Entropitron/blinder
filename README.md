<!--
SPDX-FileCopyrightText: 2026 Entropitron
SPDX-License-Identifier: GPL-3.0-or-later
-->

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

Run a procedural Python script against an empty headless scene:

```bash
./install_agent/blinder --python-expr "
import bmesh, bpy

mesh = bpy.data.meshes.new('BoxMesh')
bm = bmesh.new()
bmesh.ops.create_cube(bm, size=2.0)
bm.to_mesh(mesh)
bm.free()

obj = bpy.data.objects.new('Box', mesh)
bpy.context.scene.collection.objects.link(obj)
bpy.ops.export_scene.gltf(filepath='box.glb', export_format='GLB')
"
```

No `-b`, `--factory-startup`, `--offline-mode`, or `--python-exit-code 1` flags
are needed on agent builds — those are already the defaults.

### Persistent Worker Mode (`blinder -c serve`)

Start a long-lived headless JSON-RPC 2.0 worker over fd-isolated `stdio` (or a
`0600` Unix domain socket via `--socket /path/to/blinder.sock`) to avoid
per-step process startup and keep scenes hot in memory across agent turns:

```bash
./install_agent/blinder -c serve --default-timeout 30 --max-objects 5000
```

Supported JSON-RPC methods: `ping`, `info`, `exec` (with optional persistent
`namespace`, `return_expr`, `timeout_s`, and transactional `rollback_on_error`),
`op.call`, `scene.summary`, `scene.reset`, `checkpoint.create`,
`checkpoint.list`, `checkpoint.restore`, and `shutdown`. Every `exec` and
`op.call` response includes captured Python stdout/stderr and structured C++
`ReportList` entries (`type`, `message`, `source`, `session_uid`).

## Building from Source

Use the `blinder_agent.cmake` preset (or `make agent ninja ccache`):

```bash
cmake -G Ninja \
  -C build_files/cmake/config/blinder_agent.cmake \
  -S . -B build_agent \
  -DWITH_INSTALL_PORTABLE=ON \
  -DCMAKE_INSTALL_PREFIX="$PWD/install_agent" \
  -DCMAKE_BUILD_TYPE=Release

ninja -C build_agent
ninja -C build_agent install
```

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

Run the end-to-end headless smoke and persistent worker test suites against an
installed binary:

```bash
python3 tests/blinder/smoke_test.py ./install_agent/blinder
python3 tests/blinder/worker_test.py ./install_agent/blinder
```

`smoke_test.py` verifies branding, agent startup defaults, empty scene state,
UI/add-on skipping, non-zero Python exit codes and overrides, `bmesh` +
Principled BSDF export round-trips (glTF/GLB, OBJ, STL, PLY, FBX), and Cycles
headless CPU rendering. `worker_test.py` verifies `blinder -c serve` over both
fd-isolated `stdio` and Unix sockets, JSON-RPC error semantics, structured C++
`ReportList` capture, `memfile_undo` checkpoints and transactional rollback,
wall-clock timeouts, object budgets, and clean signal shutdown.

## Roadmap

- **Phase 1 (done)**: Headless agent build preset, fast deterministic empty
  startup, plain macOS CLI + headless Metal, CI, and smoke tests.
- **Phase 2 (done)**: Persistent JSON-RPC worker (`blinder -c serve`),
  fd-isolated stdio/socket protocol, structured `ReportList` capture,
  transactional checkpoints (`memfile_undo`), and budgets/timeouts.
- **Phase 3**: Fix headless view-layer update overhead (`bpy_op_view_layer_update`),
  stateless ID-addressed `blinder` Python API, and decouple remaining key
  operators from 3D viewport context.
- **Phase 4**: Headless GPU/CPU probe with graceful fallback, synchronous PBR
  texture baking, geometric/semantic inspection, and auto-framed multi-view
  diagnostic renders.
- **Phase 5**: Standardized export profiles (glTF, USD, FBX, OBJ, STL, PLY) and
  pre-export asset QA validation.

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
