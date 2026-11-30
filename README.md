<!--
SPDX-FileCopyrightText: 2026 Entropitron
SPDX-License-Identifier: GPL-3.0-or-later
-->

Blinder
=======

Blinder is a fork of [Blender](https://www.blender.org) for AI agents to drive.
It is headless-first. A human interface is not the point of the project, and a
later version may ship with none.

Blender is the free and open source 3D creation suite. Blinder is not
affiliated with, endorsed by, or associated with the Blender Foundation.
**Blender** is a trademark of the Blender Foundation. The name is used here
only to identify the upstream project.

Upstream README text is preserved in [README.blender.md](README.blender.md).

License
-------

Upstream files keep the licenses and copyright headers they already have.
Most of Blender is GPL-2.0-or-later. The texts are in `doc/license/`
(`doc/license/SPDX-license-identifiers.txt` is the index). Do not remove
those files or rewrite upstream copyright headers.

New Blinder files are GPL-3.0-or-later. The combination can be distributed
under GPL-3.0-or-later, because the upstream license is "or later"
(GPL-2.0-or-later code may be used under GPL-3.0). This README is one of
those new files.

What `main` contains
--------------------

`main` is one commit whose tree is identical to Blender **5.3.0**, upstream
tag `v5.3.0`, commit `02f0899d78e374b63e7181d9061e1f7ab03419cc` (2026-11-09).
No source file in that commit was edited.

Full upstream history is not in this repository. GitHub rejects a push that
references Git LFS objects the destination does not store (error GH008).
The GitHub mirror of Blender does not host those objects, and
`projects.blender.org` was not reachable during the import (HTTPS is behind
a Cloudflare challenge; SSH port 22 was unreachable). LFS bytes for the
5.3.0 tree were recovered from the official source and test-data tarballs
and uploaded here, so a checkout of `main` can smudge every pointer in that
tree.

The tip of upstream `main` at import time was 5.4.0-alpha
(`138e6d5bdc754c44a993d6b46ee80a29158853f9`, 2026-11-30). That tree was not
imported: 176 LFS objects (mostly new tests, plus `release/datafiles/splash.png`)
are not in the 5.3.0 tarballs, and a push that still pointed at them was
rejected.

Git LFS
-------

`.gitattributes` tracks images, `.blend` files, fonts of some types, and test
fixtures with Git LFS. Pointers are in git. For `main`, the objects are on
this repository's LFS remote.

Objects from any other Blender revision are not mirrored. When
`projects.blender.org` is reachable:

```
git lfs fetch https://projects.blender.org/blender/blender.git <commit>
git lfs checkout
```

Prebuilt library checkouts (`lib/linux_x64` and the other `lib/*` entries in
`.gitmodules`) are separate repositories and are not part of this import.
Their `update` mode is `none`. On Linux, use system packages or Blender's
own `make update` / `build_files` flow.

Syncing with upstream
---------------------

Upstream of record:

```
git remote add upstream https://projects.blender.org/blender/blender.git
```

The GitHub mirror is a usable stand-in for source commits (not for LFS):

```
git remote add upstream https://github.com/blender/blender.git
```

`main` does not contain upstream commits, so `git merge upstream/main` has
nothing to fast-forward. Treat a newer Blender as a new baseline, then
replay Blinder-only commits onto it:

1. Fetch the tag or commit you want (`git fetch upstream tag vX.Y.Z` or
   `git fetch upstream main`).
2. Build a new snapshot commit whose tree is exactly that upstream tree
   (`git commit-tree <tree>`), with no edits in that commit. Upload any new
   Git LFS objects first, or GitHub will reject the push.
3. Replay Blinder commits with
   `git rebase --onto <new-snapshot> <previous-snapshot>`.
   Prefer that over rebasing the snapshot itself. A merge commit is the
   wrong tool until both sides share real upstream history.
4. Keep Blinder changes small and away from generated files, `bpy`, and
   `.blend` format code, so the rebase stays readable.

If a later import does bring in real upstream history (parents and all),
switch to `git merge --no-ff upstream/main` and stop replacing snapshots.

Build
-----

Follow Blender's instructions:
<https://developer.blender.org/docs/handbook/building_blender/>

The CMake target is still named `blender`. The executable you run is
`blinder` (on macOS the app bundle stays `Blender.app`; see below).

```
mkdir build && cd build
cmake -DWITH_HEADLESS=ON ..
cmake --build . --target blender
./bin/blinder --background --python-expr "import bpy; print(bpy.app.version_string)"
```

`GNUmakefile` looks for `bin/blinder` on Linux.

Branding
--------

Renamed, because a person or an agent sees them:

- Executable name `blinder` (CMake `OUTPUT_NAME`). Windows launcher looks
  for `blinder.exe`. The portable shell launcher (`release/bin/blender-launcher`)
  execs `blinder`.
- `--version` / `--help` banner and the `Usage:` line.
- Window title (`— Blinder`), X11 `WM_CLASS`, the Windows ghost window title,
  the about-splash label, OpenXR and Vulkan application name strings.
- Desktop entry `Name`, `Exec`, and `StartupWMClass`.
- AppStream `<name>` and the opening description paragraph.
- The installed readme title (`release/text/readme.html`).

Left alone on purpose:

- Python module `bpy`, and `bpy.app`.
- File format `.blend`, `BLENDER_VERSION` / `BLENDER_FILE_VERSION`, and DNA
  names. Old files must keep opening.
- Directory layout (`source/blender/`, `intern/cycles/blender/`) and the
  CMake target name `blender`.
- Environment variables and config paths (`~/.config/blender` and the
  `BLENDER_*` variables). Pointing those at a new directory would split
  user data and break every script that sets them.
- Copyright headers and `doc/license/`.
- Wayland app id `blender`, the desktop file name `blender.desktop`, and
  the AppStream id `org.blender.Blender`. The Wayland id has to match the
  desktop file's base name, and the AppStream id is a stable identifier.
- macOS bundle name `Blender.app` and `OUTPUT_NAME` `Blender` on Apple.
  Install rules and `release/darwin/Blender.app` are wired to that path.
- Splash artwork (`splash.png` and the logo icon). Those images are
  Blender Foundation artwork. The text next to the logo says Blinder; the
  picture is still upstream's.
- Most `--help` paragraphs, translations, and release-note bullets inside
  the AppStream file. They describe Blender behavior and still say Blender.
- Submodule URLs and `make update` library repos.

Toward an agent API
-------------------

The executable already runs without a display (`blinder --background`,
`--python`, `--python-expr`). A useful next step is a headless server mode
with a structured command interface, instead of driving the process only
through one-shot Python:

- A long-lived `--background` process that accepts a line-delimited or
  length-prefixed protocol (JSON or MessagePack) on stdin/stdout or a local
  socket.
- Commands that map onto operators and data-block edits (`bpy.ops`, RNA)
  and return structured results and errors, not text logs.
- An explicit scene snapshot / diff so an agent can see what changed.
- No new GUI. Keep `bpy` as the implementation layer; do not rename it.
