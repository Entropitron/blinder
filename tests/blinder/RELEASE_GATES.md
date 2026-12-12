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
Switch metadata is checked, not a game engine event handler.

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
accept `--installed` to use the kit alongside the executable. The packaging
workflow runs these and the surface tests outside the checkout with a fresh
home and stripped environment. Repeat on an independent release host.

## 3. Reference and realtime fidelity

Begin with [reconstruct_test.py](reconstruct_test.py). Hold back a camera
view, fit the other observations, and evaluate without aligning the holdout.
Target silhouette IoU ≥ 0.95 and median landmark error ≤ 2 px at 1024 px
for calibrated synthetic inputs. Include a worn machine with curved panels,
repeated fasteners, glass and trim. Record unobserved regions and scale
uncertainty. Test material swatches, UV seams, normal direction and grazing
highlights under three lighting setups.

`surfaces_test.py` compares an inclined mesh with its equivalent tangent
normal map under three directional lights in Cycles. The mean center-patch
brightness must agree within 0.025 in the output PNG. It also checks
non-repeating relief at UV borders and a byte-identical game GLB after a
finish change and reversal. Test curved geometry and grazing highlights
separately; the inclined plane does not exercise those cases.

Compare mobile and desktop packages. Initial mobile lamp limits: 12,000
visible triangles, four opaque main-pass draws, 16 MiB resident textures
including mips. Record actual import, CPU/GPU frame and memory costs on named
hardware, separately from estimates. Check LOD transitions in motion.

`drafting_lamp_test.py --consumers --godot /path/to/godot --render <binary>`
compares both Kestrel packages. On Godot 4.8, Mesa llvmpipe (LLVM 20.1.2),
512 × 512, 50 poses per package, both drew 11,032 triangles. Batching cut
main-pass draws from 18 to four but increased reported buffer allocation
from 298,884 to 925,872 bytes. In one run median frame wall time rose from
5.70 to 6.29 ms. Six rendered pairs differed by at most 0.00122 mean
absolute linear RGB error normalized to foreground area. This fixture uses
constant materials, not a stress test of texture residency. Software frame
times do not measure GPU speed on target hardware.

## 4. Character and style

Use an original courier with face, hair, clothing and a bag, then a quadruped
and a mechanical rig. Check retargeted foot contacts, influence counts and
bind matrices, socket attachments, facial morphs, deformation across LODs,
two imported clips and loop continuity. Compare dynamic shaders and portable
fallbacks with moving lights and cameras. Track palette drift and flicker;
keep visual reviews separate from numeric validity.

## 5. World and interchange

Expand the shared-prototype and payload test in `delivery_test.py` to a
modular street with interiors, moving actors and vegetation. Verify bounds,
collision, HLODs, impostors, cell loading across boundaries, edits affecting
only dependent cells and camera-path budgets.

For each supported glTF core feature, extension revision, USD schema and
composition feature, record separate evidence for read, inspect, edit,
create, write, unchanged preservation and playback. Use independently
authored fixtures, glTF Validator, OpenUSD validation, actual target loaders
and isolated package resolution. Distinguish generic USDZ from device-specific
Quick Look support. A preserved extension or a valid file does not prove
rendering support. Do not tag 1.0 while required coverage is missing.
