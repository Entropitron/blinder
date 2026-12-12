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

Blinder is a fast 3D content tool for MCP-capable AI agents. It is built from
Blender source. It is not headless Blender, and it is not Blender-compatible.
There is no `.blend` file, and no human-facing native format.

Agents use Blinder's own tools. They do not drive a GUI. They can run Python
in the worker with `blinder_run_python`. The `blinder` module is the data API
and the agent helpers. `--no-python`, or `BLINDER_NO_PYTHON` set to `1`,
turns that tool off. Mesh authoring that would have been a separate
`blinder_build_mesh` tool is done in that Python instead.

## Inputs

- Text prompts
- Reference images
- USD, USDA, USDC, USDZ, GLB, and glTF

You give the agent text and images. The agent uses them to build the model in Blinder.
A PBR material can take image paths for base color (sRGB), metallic, roughness,
and normal (non-color). Textured materials stay opaque.

## Outputs

- USD, USDA, USDC, USDZ, GLB, and glTF
- Textures, materials, and animation
- Preview images

MP4 preview movies are planned. They are not built yet.

USD and glTF are the interchange files other tools consume. The text form
agents compile, patch, and diff inside Blinder is `.blinder.json`.

## Platforms

- **Linux x64** is the working platform. There is no Linux arm64 build.
- **macOS arm64** is paused.
- **Windows** is not supported.

## Install (Linux x64)

The published build is [Blinder v0.3.0](https://github.com/Entropitron/blinder/releases/tag/v0.3.0). Download `blinder-0.3.0-linux-x64.tar.gz` and `SHA256SUMS.txt` from that page. The archive unpacks to `blinder-0.3.0-linux-x64`.

```bash
curl -fsSL -O https://github.com/Entropitron/blinder/releases/download/v0.3.0/blinder-0.3.0-linux-x64.tar.gz
curl -fsSL -O https://github.com/Entropitron/blinder/releases/download/v0.3.0/SHA256SUMS.txt
sha256sum -c SHA256SUMS.txt
tar -xzf blinder-0.3.0-linux-x64.tar.gz
cd blinder-0.3.0-linux-x64
./blinder --version
./print-mcp-config.sh
```

`./print-mcp-config.sh` prints MCP client configs whose command is this unpacked `blinder` binary.

## Running

`-c` / `--command` runs one command and consumes the remaining arguments. It
implies background mode. `blinder -c help` lists commands. `blinder -c <command>
--help` prints that command's help and exits 0.

### MCP server

`blinder -c mcp` speaks Model Context Protocol over stdio. Protocol output is
kept off the process's normal stdout so other logs do not break framing. The
server exposes 57 tools. `blinder_sample_paint` reads a reference photo and sets a material's base color and flake-paint coat. `blinder_wrap_surface` shrinkwraps text or a decal mesh onto a curved surface. `blinder_rigidbody_bake` drops a mesh with Bullet and bakes location and rotation keyframes. `blinder_cloth_drape` drops a cloth mesh onto a collider and bakes shape keys. `blinder_fracture` splits one mesh into separate Voronoi pieces. `blinder_collision` builds hull, box, sphere, capsule, and CoACD convex-part proxy meshes. `blinder_shape_key` creates morph targets. `blinder_bake_geometry` writes curvature, thickness, and position. `blinder_edit_mesh` selects faces and runs extrude, inset, bevel, bridge, dissolve, delete, split, mirror, symmetrize, bisect, or normalize. `blinder_uv` unwraps, projects, packs, and sets texel density. `blinder_set_normals` sets one mesh to smooth, flat,
or by-angle shading. `blinder_make_texture` writes a tileable noise, Voronoi, fbm, ridged, crystal, domain-warp, brick, scratch, tile, or weave PNG. Passing `normal` also writes the OpenGL height-to-normal map.
`blinder_process_texture` turns height into a normal map, remaps levels, packs ORM, makes edges seamless, or resizes.
`blinder_remesh` replaces a mesh with a QuadriFlow quad surface (`target_faces`, `preserve_sharp`, `seed`).
`blinder_groom` grows a short curve groom on a mesh. `blinder_hair_cards` turns those curves into a ribbon mesh and a strand atlas. USD writes the curves as BasisCurves. glTF exports the cards and reports that the curves were omitted.
`blinder_reference` stores a reference image for an object and view; `blinder_render_view`
`compare_to` returns the silhouette intersection-over-union against that image.

```bash
blinder -c mcp --default-timeout 60 --max-objects 5000
```

Flags read from `scripts/modules/blinder/mcp.py`:

| Flag | Default |
| --- | --- |
| `--default-timeout` | `0` (no per-request timeout) |
| `--max-rss-mb` | `0` (no resident-memory budget) |
| `--max-objects` | `0` (no object budget) |
| `--undo-steps` | `64` |
| `--work-dir` | an auto-cleaned temp directory for diagnostic renders |
| `--max-inline-image-bytes` | `8388608` |
| `--max-line-bytes` | `16777216` |
| `--ready-file` | unset; when set, writes a JSON readiness file once the server is ready |
| `--no-python` | off, so `blinder_run_python` is available. `BLINDER_NO_PYTHON=1` also disables it |

A client launches the same binary. This is the Grok Build / Claude Desktop shape:

```json
{
  "mcpServers": {
    "blinder": {
      "command": "/ABS/PATH/TO/blinder",
      "args": ["-c", "mcp"]
    }
  }
}
```

### Persistent worker

`blinder -c serve` is a JSON-RPC 2.0 worker. The default transport is stdio.
`--socket` selects a Unix domain socket and sets the transport to `unix`.

```bash
blinder -c serve --default-timeout 60 --max-objects 5000
blinder -c serve --socket /path/to/blinder.sock
```

Flags read from `scripts/modules/blinder/server.py`:

| Flag | Default |
| --- | --- |
| `--transport` | `stdio` (`unix` requires `--socket`) |
| `--socket` | unset |
| `--default-timeout` | `0` (no per-request timeout) |
| `--max-rss-mb` | `0` (no resident-memory budget) |
| `--max-objects` | `0` (no object budget) |
| `--undo-steps` | `64` |
| `--max-requests` | `0` (do not exit after a fixed number of requests) |
| `--max-line-bytes` | `16777216` |
| `--ready-file` | unset |
| `--no-python` | off, so `python.exec` is available. `BLINDER_NO_PYTHON=1` also disables it |

## Building on Linux x64

The CI preset is `build_files/cmake/config/blinder_agent_full.cmake`. The
executable and the CMake target are both named `blinder`.

```bash
cmake -G Ninja -S . -B build_agent \
  -C build_files/cmake/config/blinder_agent_full.cmake \
  -DCMAKE_C_COMPILER=gcc-14 -DCMAKE_CXX_COMPILER=g++-14 \
  -DWITH_INSTALL_PORTABLE=ON \
  -DWITH_PYTHON_INSTALL=ON \
  -DCMAKE_INSTALL_PREFIX="$PWD/install_agent" \
  -DCMAKE_BUILD_TYPE=Release
ninja -C build_agent
ninja -C build_agent install
```

That matches the Linux x64 job in
[`.github/workflows/blinder-agent.yml`](.github/workflows/blinder-agent.yml).
A machine without the precompiled library set can configure
`build_files/cmake/config/blinder_agent.cmake` with
`-DWITH_LIBS_PRECOMPILED=OFF`.

## Roadmap

These are future work. None of them is part of the current tool.

- Generators for image-to-3D
- Retopology
- Auto rigging
- Motion
- Image generation

## License and trademark

Blinder is distributed under **GPL-3.0-or-later**. Files that came from
upstream keep their original licenses and copyright notices (primarily
GPL-2.0-or-later; see `release/license/texts/`). New Blinder files are GPL-3.0-or-later.

**Blender** is a trademark of the Blender Foundation. Blinder is not
affiliated with, endorsed by, or associated with the Blender Foundation.

Upstream's own readme is kept at [`README.blender.md`](README.blender.md) so
those notices stay with the tree.
