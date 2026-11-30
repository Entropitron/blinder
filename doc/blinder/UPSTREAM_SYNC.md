<!--
SPDX-FileCopyrightText: 2026 Entropitron
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Upstream Sync, Git LFS, and Branding Notes

Maintenance reference for syncing Blinder with upstream [Blender](https://www.blender.org).

## Baseline (`main`)

`main` starts from a single unmodified snapshot commit whose tree is identical
to Blender **5.3.0** (upstream tag `v5.3.0`, commit
`02f0899d78e374b63e7181d9061e1f7ab03419cc`, 2026-11-09).

Full upstream git history was not imported because GitHub rejects pushes that
reference Git LFS objects absent from the destination remote (`GH008`). The
GitHub mirror does not serve LFS objects, and `projects.blender.org` was
unreachable during import. All 7,057 LFS objects for Blender 5.3.0 were
recovered from the official 5.3.0 source and test-data tarballs and uploaded to
this repository's LFS remote.

## Git LFS & Prebuilt Libraries

- `.gitattributes` tracks binary fixtures, `.blend` files, images, and fonts
  with Git LFS. All pointers in `main` resolve from this repository's LFS remote.
- Upstream prebuilt library submodules (`lib/*` in `.gitmodules`) have
  `update = none` and are not mirrored here. Build against system packages
  (plus Blender 5.3's required C++ library versions — see
  `.github/workflows/blinder-agent.yml`) or Blender's precompiled library flow.

## Syncing Newer Upstream Blender Releases

Upstream of record:

```bash
git remote add upstream https://projects.blender.org/blender/blender.git
# GitHub mirror (source commits only, no LFS):
git remote add upstream https://github.com/blender/blender.git
```

Because `main` is a clean snapshot baseline rather than full upstream history,
treat each upstream upgrade as a new snapshot commit and replay Blinder commits
onto it:

1. Fetch the target upstream tag or commit (`git fetch upstream tag vX.Y.Z`).
2. Create an unmodified snapshot commit with `git commit-tree <tree>` and
   upload any new Git LFS objects to this repository's LFS remote first.
3. Replay Blinder commits with
   `git rebase --onto <new-snapshot> <previous-snapshot>`.
4. Keep Blinder changes small and isolated away from generated files, `bpy`,
   and `.blend` DNA/format internals so rebases stay clean.

## Branding Boundaries

Renamed (user- and agent-visible):

- Executable name `blinder` (`OUTPUT_NAME` on Linux and headless macOS;
  `release/bin/blender-launcher` execs `blinder`).
- `--version` / `--help` banners and `Usage:` line.
- Window titles, X11 `WM_CLASS`, desktop entry `Name`/`Exec`/`StartupWMClass`,
  AppStream name/summary, Vulkan/OpenXR application names, and `readme.html`.

Intentionally preserved for compatibility and low rebase friction:

- Python API `bpy` and `bpy.app`.
- `.blend` file format, DNA names, `BLENDER_VERSION` / `BLENDER_FILE_VERSION`.
- Directory layout (`source/blender/`, `intern/cycles/blender/`) and the CMake
  target name `blender`.
- Environment variables (`BLENDER_*`) and upstream copyright headers /
  `doc/license/`.
- Non-headless macOS bundle name `Blender.app` (headless/agent macOS builds
  emit a plain `blinder` CLI executable instead).
