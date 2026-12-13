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

Blinder is a headless 3D tool for agents building realtime assets. Your agent
turns a brief, reference photos or an existing model into calls to a Model
Context Protocol (MCP) server. Blinder builds the geometry, materials and
animation, checks the result against a budget, and writes **glTF, GLB, USD,
USDA, USDC, USDZ, texture maps and runtime JSON**.

This Blender fork has its own API and build. There's no GUI, `.blend`
workflow or Blender compatibility contract. Keep editable work in plain
[Scene IR](scripts/modules/blinder/scene_ir.schema.json) (`.blinder.json`).
Run locally without a model or connect your own
[mesh, material or motion provider](scripts/blinder_agent_kit/providers/README.md).

**Development branch · Linux x64.** These examples use a build from this
checkout. The [v0.3.0 binary](https://github.com/Entropitron/blinder/releases/tag/v0.3.0)
predates the production tools below. For that build, verify the downloaded
archive with `sha256sum -c SHA256SUMS.txt`, unpack it and run
`./print-mcp-config.sh`. On minimal Ubuntu installations, install `libgl1`,
`libegl1` and `libx11-6` first. No display server is needed. On Ubuntu
24.04, the optional MaterialX `PyMaterialXRenderGlsl` binding also needs
`libopengl0` and `libxt6t64`. Linux arm64, Windows and macOS are not
current targets.

[Agent instructions](scripts/blinder_agent_kit/SKILL.md) · [Production guide](PRODUCTION.md) · [1.0 acceptance criteria](tests/blinder/RELEASE_GATES.md)

## Connect an agent

Build [from source](#building-on-linux-x64), then give the client an absolute
path. One stdio process holds one live scene across calls.

```json
{
  "mcpServers": {
    "blinder": {
      "command": "/ABS/PATH/TO/blinder",
      "args": ["-c", "mcp", "--compact", "--no-python"]
    }
  }
}
```

In compact mode call `blinder_discover` with `{}` for operation names, a
`query` such as `"calibrate camera"` for matches, or an exact tool name for
its schema. Pass `operation` and `arguments` to `blinder_invoke`. Omit
`--compact` to advertise the full catalog directly.

## Publish your first GLB

Use the [42 cm task lamp](tests/blinder/fixtures/task_lamp.blinder.json).
Its recipe includes a moving hinge, bulb socket, switch event and collision
proxy. In one session, send each line below as the arguments of a separate
`blinder_invoke` call. Replace `/repo` and `/work` with absolute paths on
the server. Use a new output directory.

```jsonl
{"operation":"blinder_load_scene","arguments":{"filepath":"/repo/tests/blinder/fixtures/task_lamp.blinder.json"}}
{"operation":"blinder_plan_delivery","arguments":{"profile":"gltf_game","required":["animation"],"budgets":{"max_draws":4,"max_visible_triangles":12000}}}
```

Read `blocked`. If it's empty, publish and save the returned `manifest_sha256`
separately from the package. Substitute it for `RECEIPT` in the last call.

```jsonl
{"operation":"blinder_publish_asset","arguments":{"profile":"gltf_game","required":["animation"],"budgets":{"max_draws":4,"max_visible_triangles":12000},"output_dir":"/work/lamp"}}
{"operation":"blinder_verify_delivery","arguments":{"output_dir":"/work/lamp","expected_manifest_sha256":"RECEIPT"}}
```

Expect `ok: true`. Open `/work/lamp/asset.glb` in the target engine.
The development build reports 372 visible triangles and three estimated
draws. Check `delivery.json` for the inventory and runtime bindings.
Verification checks the package against your receipt, not how it renders.

For a complete example that revises the finish, moves the inputs and
rebuilds in a fresh process, run `python3 tests/blinder/handoff_test.py
./install_agent/blinder` from the repository root.

## Choose a workflow

- [Reconstruct from calibrated views](PRODUCTION.md#reconstruct-a-lamp-from-segmented-views)
  and [check a real object](tests/blinder/RELEASE_GATES.md#photographed-objects).
  Silhouettes alone can't tell you physical scale or reveal hidden concavities.
- [Pick a surface point in an image](PRODUCTION.md#follow-a-surface-point-through-motion),
  follow it through animation, guard its path during motion edits or
  check how far it moves on a lower-detail mesh.
- [Scan a matte finish](PRODUCTION.md#scan-a-matte-material-under-moving-lights),
  [measure dielectric roughness](PRODUCTION.md#measure-roughness-from-highlights),
  [compose PBR maps](PRODUCTION.md#make-a-custom-surface) or
  [publish toon shading](PRODUCTION.md#publish-a-stylized-mesh).
- [Rig a linkage](PRODUCTION.md#test-a-moving-linkage) or
  [animate a character](PRODUCTION.md#animate-a-character). Check contacts,
  clips and reduced geometry in a second player.
- [Check glTF motion between keys](PRODUCTION.md#check-gltf-motion-between-keys).
  Sample a channel or [track a vertex in world space](PRODUCTION.md#probe-a-moving-vertex-without-importing-the-scene)
  after morphs, skinning and parent motion, directly from the delivery.
- [Stream a world](PRODUCTION.md#stream-a-world) with stable instance IDs,
  collision boxes, incremental cells and distance-based detail. Add
  [crowds and traffic](PRODUCTION.md#add-moving-actors) with independent
  animation clocks and check their paths before publishing.
- [Rig an existing USD asset](PRODUCTION.md#rig-an-existing-usd-asset).
  Set joint weights directly or pin selected vertices and interpolate over
  mesh edges. Edit joint and facial motion in a stronger layer, then check
  posed points and rebuild sampled culling bounds.
- Edit [glTF documents](PRODUCTION.md#edit-gltf-without-a-scene-conversion)
  or [USD stages](PRODUCTION.md#author-native-usd-without-a-scene-conversion)
  directly. [Stream a USD animation](PRODUCTION.md#stream-a-usd-animation),
  seek individual attributes or [pack the layered stage and textures
  into a USDZ](PRODUCTION.md#package-a-composed-usd-stage).
- For realtime playback, [convert a moving USD mesh to GLB morphs](PRODUCTION.md#convert-a-usd-point-cache-to-an-animated-glb)
  with position and normal error limits. Set the target count to fit
  the player and check the reported weight range before shipping.
  Support varies by operation. Preserving an extension doesn't
  mean Blinder can author it or that a particular engine can render it.

## Trusted automation

Remove `--no-python` to allow arbitrary Python in the scene process.
In compact mode call `blinder_run_python` directly, not through
`blinder_invoke`. For example, after loading the lamp:

```json
{"code":"result = sorted(obj.name for obj in blinder.context.scene.objects)"}
```

Read `ok` and `result` in the response. Use `blinder.data` and `blinder.ops`
for custom modeling and `numpy` for map generation. Python can modify files
and scene state; exceptions don't undo edits. Neither mode is a sandbox:
use a dedicated workspace, appropriate filesystem permissions and trusted providers.
`blinder -c mcp --help` lists time, memory and object limits. For non-MCP
clients, `blinder -c serve` speaks JSON-RPC over stdio or `--socket PATH`.

## Building on Linux x64

Start with Git LFS, GCC 14, Ninja, EGL/GL development libraries and the
precompiled `lib/linux_x64` tree. Follow the [Linux workflow](.github/workflows/blinder-agent.yml)
to prune unused libraries, rebuild OpenUSD without volumes and Embree
without SYCL, and set `BLINDER_CUDA_ROOT` and `BLINDER_OPTIX_ROOT` to the
toolkits used for the full build. Then run:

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

See [verification commands](PRODUCTION.md#verify-a-build) for regression
suites, independent readers and Godot playback. The [interchange report](PRODUCTION.md#read-the-interchange-report)
shows which glTF and USD features have been exercised, by which readers,
and where tests are missing. The [release gates](tests/blinder/RELEASE_GATES.md)
distinguish fixture results from clean-install and device checks.

## License and trademark

Blinder is distributed under **GPL-3.0-or-later**. Files that came from
upstream keep their original licenses and copyright notices (primarily
GPL-2.0-or-later; see `release/license/texts/`). New Blinder files are GPL-3.0-or-later.

**Blender** is a trademark of the Blender Foundation. Blinder is not
affiliated with, endorsed by, or associated with the Blender Foundation.

Upstream's own readme is kept at [`README.blender.md`](README.blender.md) so
those notices stay with the tree.
