# Blinder tools plan: ordered units (r2)

Spec: doc/blinder/tools/spec.md (r2). Sculpt side: blinder_sculpt_spec.md and blinder_sculpt_plan.md (v2.2, 19 units, called **S1..S19** here). Tools units are **T1..T16** plus **T9b** [r2].

Written 2026-12-15 by Blinder Contributors. Checked against main 0f31bea0, read-only. Timings and sizes quoted in the spec (4M triangles, torch) are **unmeasured targets**.

**Status in this tree:** sculpt unit S1 (`blinder_sculpt_measure`) shipped in #246. T1 (this change) is the render-mode registry. Mike authorized the interleaved set: S2–S19 and T1–T16 including T9b. Each unit is one PR branched from current main and merged when the Linux x64 `blinder_agent_full` job is green. Do not tag v1.5.0 until a later go.

## Changelog [r2] (Mike's decisions, 2026-12-15)

Previous version: `blinder_tools_plan.r1-pre-mike.md`. Changes tagged **[r2]**.

1. No scipy; numpy-only (Rules).
2. Map inputs on `blinder_groom` approved: T14 is required, no longer optional.
3. Names `blinder_autorig` and `blinder_uv_pipeline` confirmed.
4. `blinder_turntable` stays dropped; webm and gif stay out of v1. SteamBox has `/usr/bin/ffmpeg` n9.1 (checked: libx264, h264/hevc/av1_nvenc, libvpx/vp9, gif); Blinder will not use it in v1.
5. QuadriFlow C++ changes for per-region density approved for v1: new unit **T9b**, placed before T10.
6. Sculpt plan edits approved and applied to blinder_sculpt_plan.md as [v2.3]: S2 ships without `remove_floaters`, S17 uses T1, S9/S10 wait on T2.
7. Mike: "Go, start with T1." T1 is rewritten to be self-contained and is also at doc/blinder/tools/plan.md (T1 section). The "do not open a PR" line is removed for T1.
- SteamBox has `nvidia-smi` (driver 620.85.02, 12,227 MiB), recorded in T9.


## Rules for every unit

- One PR per unit, branched off current main (not stacked). New code GPL-3.0-or-later with the SPDX header. **[r2]** Mike authorized the interleaved set ("Go, start with T1", and the standing order to work through the set). Each unit is committed, pushed, and opened as a PR, then squash-merged when Linux x64 `blinder_agent_full` is green. Do not tag v1.5.0 until a later go.
- New tools go in the `production.TOOLS` table (spec §10.11). The same PR updates the tool-list assertion tests. Tests are MCP-driven under tests/blinder/, added to run_suite.py, proven in the Linux x64 blinder_agent_full job.
- Envelope, error codes, `request_id`, `dry_run` come from S2 (`sculpt/run.py`). Units that need them list S2 as a dependency.
- **[r2]** New dependencies: none in any unit. Mike decided no scipy: numpy-only.
- Deletions: only T1 removes code (the duplicated mode lists). Its callers are listed in T1. No unit deletes a tool, a parameter or a file. All signature changes are additive.

## Units

### T1. Render mode registry, plus matcap, normal and attribute modes **[r2]** (Mike authorized; this section is the brief)

**Status:** implemented in this change. The text below is the specification that was implemented. Line numbers are from main 0f31bea0 and have moved.


Repo: https://github.com/Entropitron/blinder, branch off main. Grounded on main 0f31bea0; line numbers below are from that tree, re-check them before editing.
Mike authorized T1 ("Go, start with T1", 2026-12-15). The brief below was written before the code; the implementation is this change.

## Rules
- One PR, one outcome: this unit only. Do not add other tools or modes.
- New code is GPL-3.0-or-later. New files get the SPDX header: `# SPDX-FileCopyrightText: 2026 Blinder Contributors` and `# SPDX-License-Identifier: GPL-3.0-or-later`. Keep upstream headers on files that stay.
- No new dependencies. numpy is bundled; there is no scipy, PIL or torch.
- Do not change the behaviour of any existing mode. Existing enum values keep their names and order; new values are appended.
- Proof runs in the Linux x64 `blinder_agent_full` CI job through tests/blinder/run_suite.py.

## Goal
1. One registry of render modes, owned by render.py. Every other list, enum and check reads from it.
2. Three new modes: `matcap`, `normal`, `attribute`.

## Registry design
In `scripts/modules/blinder/render.py`, next to the current `RENDER_MODES` (render.py:34-41):

```python
@dataclass(frozen=True)
class RenderMode:
    name: str
    denoise: bool        # False => denoising is forced off (today's _NO_DENOISE_MODES, render.py:46)
    neutralize_cm: bool  # True => colour management forced to Standard/None (today render.py:755)
    report: bool         # True => included in the QA report's diagnostic set (today report.py:26)
    description: str     # one clause, used in tool descriptions and errors

RENDER_MODE_TABLE: tuple[RenderMode, ...] = (
    RenderMode("beauty", True, False, False, "normal shaded render"),
    RenderMode("clay", True, False, True, "matte + AO"),
    RenderMode("face_orientation", False, True, True, "blue=outward, red=flipped"),
    RenderMode("uv_checker", False, True, True, "UV checker"),
    RenderMode("wireframe", True, False, False, "mesh edges over clay"),
    RenderMode("object_id", False, True, True, "flat segmentation mask + colour legend"),
    RenderMode("matcap", False, True, False, "matcap shading from the camera-space normal"),
    RenderMode("normal", False, True, False, "camera-space normal as RGB"),
    RenderMode("attribute", False, True, False, "a named colour or float attribute, unlit"),
)
RENDER_MODES: tuple[str, ...] = tuple(m.name for m in RENDER_MODE_TABLE)   # same name and type as today, so existing readers keep working
```

- Keep the public name `RENDER_MODES` (a tuple of strings, same order for the six old modes). It is read by animation.py:613-614, introspect.py:142 and exported by `blinder/__init__.py`:213, 267.
- Helpers: `render.mode_names()`, `render.no_denoise_modes()`, `render.report_modes()`. `_NO_DENOISE_MODES` (render.py:46) becomes a value derived from the table, or is removed once its one use (render.py:960) reads the table.
- Cross-module imports: cli.py, mcp.py, production.py and report.py import from render. If importing render at module load pulls in `blinder` (bpy) where the CLI parser is built, define the table in a new tiny module `scripts/modules/blinder/render_modes.py` with no bpy import and have render.py re-export it. Check this before choosing.
- The check "mode in RENDER_MODES" already exists at render.py:885, render.py:1989, animation.py:613. Keep the error text format `Unknown render mode {mode!r}; supported modes: [...]`, which will list the new modes automatically.
- `mode` is case-insensitive today (`str(mode).strip().lower()`, render.py:883, 1988). Keep that.

## New modes (all are temporary material overrides, built in `_build_diagnostic_material`, render.py:640-730, applied and restored by `_diagnostic_render_override`, render.py:733-832)
All three use an Emission shader, denoise off, colour management neutralized, and are restored on exit like the existing modes.

- **`matcap`**: camera-space normal (Geometry node `Normal` transformed to camera space with a Vector Transform node, world to camera) mapped to 0..1 in x and y, used as the lookup vector of a procedural matcap. No image file: the matcap is a node group built in code (a soft lit sphere look: base grey, a highlight from the dot with a fixed light direction in camera space, a darker rim). Document the look in the description. Deterministic: no random, no lighting dependency.
- **`normal`**: camera-space normal, `n * 0.5 + 0.5`, as emission colour. Flat surfaces facing the camera are about (0.5, 0.5, 1.0) in linear terms; because of the Standard view transform the expected 8-bit value is the sRGB encoding of that. Compute expected values in the test from the same formula, do not hard-code guesses.
- **`attribute`**: shows one named attribute, unlit.
  - New optional parameters on every tool that takes `mode`: `attribute` (string, required when `mode="attribute"`, error names the mesh's available attribute names), `attribute_range` (two numbers `[min, max]`, default the attribute's own min and max over the rendered targets), `attribute_palette` (`"gray"` default, `"turbo"`-like ramp built from a ColorRamp node with fixed stops, `"diverging"` blue-white-red).
  - Colour attributes (`FLOAT_COLOR`, `BYTE_COLOR`) are shown as they are. Float attributes are mapped through the range and palette. Integer attributes are treated as float.
  - Domain: point and corner attributes both work through the Attribute node. Face-domain attributes: read through the Attribute node too; check it works, and if not, say so in the error.
  - Missing attribute on a target: error listing the names that exist. An object with no mesh data is skipped as today.
  - Because the override material is one material for the whole view layer, the attribute name is looked up per object; objects lacking it render in a fixed "missing" colour (magenta) and the result lists them in `attribute_missing`.
  - These parameters are rejected with an error naming them when `mode` is not `attribute`.
  - Sculpt unit S17 (heatmap_disp, mask renders) will call this mode; keep the parameter names as above.

## Files touched
- `scripts/modules/blinder/render.py`: table, helpers, three new material builders, attribute parameters on `render_view`, `render_multiview`, `render_video`/turntable paths if they take `mode`, result fields `attribute_missing`.
- `scripts/modules/blinder/cli.py`: `_RENDER_MODES` (cli.py:32) and `--mode` choices (cli.py:485). Add `--attribute`, `--attribute-range`, `--attribute-palette` only if the CLI exposes render modes for all these tools; otherwise leave CLI without the new params and say so in the PR.
- `scripts/modules/blinder/mcp.py`: the four enum literals and the prose lists (below), plus the new parameters in each schema.
- `scripts/modules/blinder/production.py`: `_RENDER_MODE` (production.py:164-166), used by `blinder_render_preview_arc` (production.py:1651).
- `scripts/modules/blinder/report.py`: `_DIAGNOSTIC_MODES` (report.py:26).
- `tests/blinder/render_modes_test.py` (new), added to run_suite.py.

## Callers of the lists this replaces (every one must keep working)
Searched main 0f31bea0 for the mode names and the list names. Copies of the list:

| # | Where | What it is | How it keeps working |
|---|---|---|---|
| 1 | render.py:34-41 `RENDER_MODES` | the canonical tuple | becomes derived from the table, same name, type and order for old modes |
| 2 | render.py:46 `_NO_DENOISE_MODES` | denoise exceptions, used at render.py:960 | derived from `denoise=False` in the table |
| 3 | cli.py:32 `_RENDER_MODES`, used at cli.py:485 | argparse choices for `--mode` | `choices=render.mode_names()` (or the small module); old values still accepted |
| 4 | mcp.py:276 (`blinder_render_view`), 336 (`blinder_render_multiview`), 944 (`blinder_render_turntable`), 1009 (`blinder_render_video`) | JSON schema enums | built from the registry at module load: `"enum": list(render.RENDER_MODES)` |
| 5 | production.py:164-166 `_RENDER_MODE`, used at 1651 (`blinder_render_preview_arc`) | schema enum | same, from the registry |
| 6 | report.py:26 `_DIAGNOSTIC_MODES`, loop at 579 | the QA report's diagnostic renders: clay, face_orientation, uv_checker, object_id | `report_modes()` returns exactly those four, in that order; the report output is unchanged |
| 7 | prose lists: mcp.py:83, 1946, 2254, 2270, 2295; report.py:499 | human text naming the modes | build the sentence from the registry where the string is assembled at import; where it is a literal, update the text and add the new names. Descriptions must list every enum value |

Other readers and branches (not copies, but they depend on the names):
- render.py:646-728 material branches (`clay`, `face_orientation`, `uv_checker`, `wireframe`, `object_id`) and the final `raise ValueError("Unsupported diagnostic render mode")` at 730: add three branches before it.
- render.py:755 `neutralize_cm = mode in (...)` and render.py:741 `mode == "beauty"`: read `neutralize_cm` from the table.
- render.py:768-798 `object_id` legend and world: untouched.
- animation.py:613-614 turntable mode check; render.py:885 and 1989 checks: unchanged code, they read `RENDER_MODES`.
- introspect.py:142 `RENDER_MODES` constant listing: unchanged code, now includes the new modes.
- `blinder/__init__.py`:213, 267 export `RENDER_MODES`: unchanged.
- Tests that name modes: agent_eyes_test.py, agent_e2e_test.py:18, 239, report_test.py:98, 232. They must pass unchanged.

**USD and glTF importers and exporters:** searched scripts/modules/blinder (including gltf_*.py, usd paths, export.py, import paths), scripts/addons_core, scripts/blinder_client, scripts/blinder_agent_kit and source/blender/io for the mode names and list names. No importer or exporter references render modes. The `object_identifier` hits in source/blender/io/common are unrelated. So no importer or exporter path is affected. Re-run the search before the PR and state the result.

Nothing is deleted except the literal lists above, each replaced by a read of the registry. No tool, parameter or file is removed.

## Tests (tests/blinder/render_modes_test.py, MCP-driven, procedural fixtures)
1. **Registry consistency:** call `tools/list`; for `blinder_render_view`, `blinder_render_multiview`, `blinder_render_turntable`, `blinder_render_video` and `blinder_render_preview_arc`, the `mode` enum equals `list(render.RENDER_MODES)` in order, starts with the six old names, and ends with `matcap`, `normal`, `attribute`. Every mode name appears in each tool's description.
2. **Old modes unchanged:** assert the existing tests pass unchanged: agent_eyes_test.py, report_test.py, render_errors_test.py. Also assert the QA report still renders exactly clay, face_orientation, uv_checker, object_id.
3. **Errors:** unknown mode gives the error listing all nine names. `mode="attribute"` without `attribute` is an error. `attribute="nope"` names the attributes that exist. `attribute` given with `mode="clay"` is an error naming the parameter.
4. **matcap:** sphere from the front: centre pixel brighter than a pixel near the silhouette; left/right symmetric within 2 levels; two runs give identical pixels.
5. **normal:** sphere from the front: centre pixel equals the expected colour for normal (0,0,1) within 2 levels; a flat plane facing the camera is the same colour everywhere.
6. **attribute:** plane with a per-vertex float gradient 0..1 along x: colours along a horizontal probe line are monotone; with `attribute_range` [0, 1] the ends match the palette ends within 2 levels. Colour attribute case: a mesh painted red renders red. Object missing the attribute: magenta and listed in `attribute_missing`.
7. **Restore:** after each new mode, a beauty render of the same scene is pixel-identical to one taken before, and no `__blinder_diag_*` material remains in `bpy.data.materials`.
8. **CLI:** `blinder ... --mode matcap` is accepted and `--mode bogus` is rejected listing the modes (only if the CLI is testable in the suite; otherwise say not checked).

## Proof to put in the PR
- The new test's output and the full run_suite.py result in the Linux x64 blinder_agent_full job, with the count of passing tests.
- The `tools/list` enum for one render tool, showing the nine names.
- One PNG each for matcap, normal and attribute, attached or linked, and the statement that you looked at them.
- The re-run of the caller search, including USD/glTF paths.

## What could break
- Enum order or spelling of the six old modes (keep identical).
- Denoise: the three new modes must be undenoised, like object_id.
- report.py output: the diagnostic set must stay the same four modes.
- Import cycles or bpy import at CLI start (see "Cross-module imports").
- Tool descriptions that list modes must be regenerated, or the description test in item 1 fails.
- The attribute override is one material for the view layer; per-object missing attributes need the magenta fallback.


### T2. GPU lease in ProviderPool
- **Goal:** a per-`hardware` semaphore so only one `gpu` provider job runs at a time (CPU jobs keep the pool's 2 workers); `queued_ms` in the job record; `lease` visible in `job_status`. Today ProviderPool is a ThreadPoolExecutor with 2 workers and no lock (providers.py:226).
- **Files:** scripts/modules/blinder/providers.py; tests/blinder/gpu_lease_test.py (new); providers_test.py touched only if it assumes two concurrent GPU jobs.
- **Deps:** none. Must land before S9.
- **Proof:** two fake providers with `hardware: "gpu"` submitted together: the recorded start of the second is at or after the end of the first, and its status is `queued` meanwhile; a `cpu` job runs concurrently with a `gpu` job; cancelling a queued gpu job never starts it; the 128-handle cap still holds.
- **Could break:** `deterministic` cache hits must not take a lease; `timeout_s` must count from start, not from queueing (decide and test); the cancel path (`cancel` sets the event and cancels the future) must release a held lease. Cycles-on-GPU renders are **not covered** (not checked how they pick a device); noted as a gap, not claimed.

### T3. `meshtools` kernels and `blinder_mesh_stats`
- **Goal:** connected components, floater classification, hole loops, self-intersection pairs (BVH `overlap` with a shared-vertex filter, `sampled` mode), curvature stats; one read-only tool that adds them to the `inspect_mesh_geometry` report and to S1's region, symmetry and band kernels. No recomputation of anything inspect.py or S1 already owns.
- **Files:** scripts/modules/blinder/meshtools/{__init__,components,holes,selfx,stats}.py; production.py; tests/blinder/mesh_stats_test.py.
- **Deps:** S1 (kernels), S2 (envelope).
- **Proof:** sphere plus two small spheres: 3 components with analytic volumes; torus: Euler characteristic 0; box with two cut holes: 2 loops with exact edge counts; two interpenetrating cubes: pairs > 0, one cube: 0; volume and area equal `inspect_mesh` within 1e-6 relative; scene state hash unchanged after the call (read-only).
- **Could break:** nothing existing (new files). Python pair loop is slow on huge meshes (hence `sampled` and `max_pairs`; 4M-tri behavior is an unmeasured target).

### T4. `blinder_mesh_compare`
- **Goal:** closest-point distance, Hausdorff, Chamfer, per-region error between two live objects with different topology; same-topology input delegates to S1's `compare`.
- **Files:** meshtools/compare.py; production.py; tests/blinder/mesh_compare_test.py.
- **Deps:** T3, S1.
- **Proof:** sphere vs the same sphere subdivided: Hausdorff within the analytic chord error; translated copy: distance equals the offset; same-topology result equals S1's `compare` exactly.
- **Could break:** nothing existing.

### T5. `blinder_contact_sheet`
- **Goal:** N objects or variants under identical camera, light, scale and material, in one labeled grid; labels and scale bar from an in-repo numpy bitmap font. Turntables are not built here: the tool can call the existing turntable and video tools.
- **Files:** render.py (grid composition with labels), meshtools/font.py, production.py; tests/blinder/contact_sheet_test.py.
- **Deps:** T1.
- **Callers to protect:** `render._build_contact_sheet` is used by render.py:1064 and 2056 and animation.py:668. Its output stays byte-identical; the new labeled path is separate or opt-in.
- **Proof:** the same sphere in two cells gives equal pixels within 1 level; label cells contain non-background pixels where the label is, and the same count without labels is zero; scale bar pixel length equals the known width times the pixel scale.
- **Could break:** the unlabeled sheet used by `blinder_render_multiview` and animation (covered by the byte-identical check on existing tests).

### T6. `blinder_ref_compare` (orchestrator)
- **Goal:** align a render to a reference image and report IoU, proportions, landmark and per-region error, overlay and onion images, by calling `blinder_compare_images`, `render_view compare_to`, `blinder_project_silhouette`, `blinder_fit_cameras`. No new IoU code.
- **Files:** scripts/modules/blinder/refcompare.py, production.py; tests/blinder/ref_compare_test.py.
- **Deps:** T5; existing camera and mask tools.
- **Proof:** a rendered cube against its own render: IoU 1.0; against the render shifted by a known number of pixels: IoU equals the analytic overlap; a landmark moved by a known offset reports that offset.
- **Could break:** nothing existing.

### T7. `blinder_mesh_repair` core
- **Goal:** weld, degenerate removal, floaters (T3 kernel), non-manifold fixes, hole fill (`flat` and `harmonic`, matrix-free CG in numpy), normals, presets (`ai_generated`, `scan`), `dry_run` and guards. Sculpt's `remove_floaters` becomes a call into the T3 kernel in a follow-up (S2 ships without it).
- **Files:** meshtools/repair.py, production.py; tests/blinder/mesh_repair_test.py.
- **Deps:** T3, S2.
- **Proof:** sphere with 12 holes of 4-30 edges: all filled, Hausdorff to the analytic sphere under 0.1% of radius up to 30 edges (spec test 5.c); `keep_open` keeps its hole; floater and weld cases from T3 fixtures; result passes `blinder_inspect_mesh` manifold check.
- **Could break:** nothing existing. Interaction with `blinder_optimize_mesh repair` (same domain): this tool calls its functions, never copies them.

### T8. `blinder_mesh_repair` guarded decimate, self-intersection fix, denoise
- **Goal:** decimate through `optimize._apply_decimate_modifier` with a vertex-group weight, silhouette and Hausdorff guards, bisection retry; `fix_self_intersections` (local); `denoise` via S2's `detail_smooth` kernel.
- **Files:** meshtools/repair.py, meshtools/selfx.py; tests/blinder/mesh_repair_guards_test.py.
- **Deps:** T7, S2.
- **Proof:** decimate to a target under an error budget returns within budget, retries when the first target fails the budget; two intersecting cubes: pairs 0 after fix and volume change reported.
- **Could break:** the retry loop must not leave temporary vertex groups or modifiers behind (test checks the object's modifier stack and groups are unchanged).

### T9. `blinder_sweep`
- **Goal:** `plan`, `start`, `status` over any generator provider via `blinder_submit_job`; resume file; ranking with T3 stats and T5 sheets; its own cache key (provider version, params, input hash).
- **Files:** scripts/modules/blinder/sweep.py, production.py; tests/blinder/sweep_test.py with a fake provider via `BLINDER_PROVIDERS`.
- **Deps:** T2, T3, T5.
- **Proof:** a 3x2 grid on the fake provider yields 6 results in grid order; a restart skips finished cells; two gpu fake jobs never overlap; a VRAM-unknown host warns `VRAM_UNKNOWN` and proceeds. **[r2]** SteamBox has `nvidia-smi` (driver 620.85.02, 12,227 MiB), so the VRAM check has a real source there; the Direct3D run stays manual. The Direct3D run is a manual SteamBox run (not scheduled).
- **Could break:** the 128-handle cap on provider jobs (sweeps larger than 128 must window their submissions).


### T9b. QuadriFlow per-vertex density field **[r2]** (new; before T10)
- **Goal:** let a caller pass a per-vertex density (relative scale: 1 = default, 2 = twice the linear density, so smaller quads) into QuadriFlow, so `blinder_remesh` and later T10's `density.regions` can vary quad size by region. No orientation field.
- **How density reaches QuadriFlow:** the caller names a **float attribute** (POINT domain) or a **vertex group** on the mesh; `blinder_remesh` reads it into a numpy float32 array of length = vertex count (missing weights = 1.0), clamps to a documented range (proposed 0.25 to 4), and passes it as a new optional operator property path. A vertex group is the natural choice for regions (sculpt decision: part regions are vertex groups); the attribute covers continuous fields. Density is read before the remesh replaces the mesh, because QuadriFlow drops attributes.
- **Inside QuadriFlow:** `rho` is the per-vertex scale field. It is initialized to 1 (extern/quadriflow/src/parametrizer-mesh.cpp:50-52), carried through subdivision (subdivide.cpp:66-74), smoothed by a neighbour minimum (parametrizer-mesh.cpp:79-86), and used by `Optimizer::optimize_scale` (optimizer.cpp:147-162) and the subdivision criterion (subdivide.cpp:25). The input density is written into `rho` for the original vertices. Vertex order: the C API rebuilds its vertex list by first appearance of corner indices (intern/quadriflow/quadriflow_capi.cpp:100-127) and keys on the position index `p`, so the density of an internal vertex is the density of input vertex `vertices[i].p`. When `adaptive_scale` (operator `use_mesh_curvature`) is also on, `EstimateSlope` overwrites `rho`; rule: the user density multiplies the adaptive value, applied after `EstimateSlope`. Check this in the unit.
- **Files:**
  - extern/quadriflow/src/parametrizer.hpp (a pointer or vector for the input density), parametrizer-mesh.cpp (apply it in `Initialize`), and, if the adaptive combination needs it, the capi call site. Keep the MIT license and add the change to extern/quadriflow/patches/blender.patch and README.blender as a local modification.
  - intern/quadriflow/quadriflow_capi.hpp: add `const float *density` (null = none) and `int density_size` to `QuadriflowRemeshData`; quadriflow_capi.cpp: copy it in.
  - source/blender/blenkernel/BLK_mesh_remesh_voxel.hh and intern/mesh_remesh_voxel.cc: `BLK_mesh_remesh_quadriflow` gets the density span (default empty), fills `qrd`.
  - source/blender/editors/object/object_remesh.cc: new operator properties on `OBJECT_OT_quadriflow_remesh` (`density_attribute` string, or a hidden float-array property), read the attribute from the mesh that is remeshed, pass it down. Note the symmetry path bisects the mesh (object_remesh.cc around 664-730 and 880): if symmetry is on, the density must be carried through the bisect or the call is rejected with a clear error. Decide in the unit; `blinder_remesh` forces symmetry off today.
  - scripts/modules/blinder/remesh.py: `remesh_quadriflow(..., density=None)`, additive; mcp.py schema for `blinder_remesh` (mcp.py:1572) with the new optional parameter and description; scene_ir.schema.json `remesh` block stays unchanged unless a Scene IR key is wanted (not planned).
  - tests/blinder/quadriflow_density_test.py (new), plus the existing tests/blinder/quadriflow_test.py.
- **Deps:** none beyond the current build. Must land before T10.
- **Callers to keep working (density absent = today's behaviour, bit-for-bit where the solver is deterministic):** `remesh_quadriflow` callers organic.py:1053, scene_ir.py:1277 (Scene IR `remesh`, validated by `REMESH_KEYS`, unchanged), worker.py:2965 (`blinder_remesh`), `blinder/__init__.py`:142, 400 exports; the C++ operator `OBJECT_OT_quadriflow_remesh` (object_remesh.cc:880 calls `BLK_mesh_remesh_quadriflow`, its only C++ caller); `BLK_mesh_remesh_quadriflow` signature change is internal. USD/glTF importers and exporters: a search of scripts and source/blender/io found no caller of the remesh entry points; re-run it in the PR. The attribute is consumed, not exported: QuadriFlow drops attributes anyway, and the result reports that density was applied.
- **Build presets:** QuadriFlow is on only in the full agent preset (build_files/cmake/config/blinder_agent_full.cmake:64) and off in the lite preset (blinder_agent.cmake:97), where `remesh_quadriflow` raises (remesh.py:73-76). With density given in the lite preset the error is the same `DEPENDENCY_MISSING`-style message naming the full preset; the new code must compile with `WITH_QUADRIFLOW=OFF` (the density parameters sit behind the same `#ifdef`), and the lite preset build is part of the proof.
- **Tests:** uniform density 1.0 gives the same result as no density (compare face count and positions); a sphere with the +z half at density 2 has a smaller mean edge length there than in the -z half, ratio near 1/sqrt(2) within 20%; vertex group and float attribute give the same result; unknown name is an error listing the available groups and attributes; out-of-range values are clamped and reported; lite preset error; GLB and USDZ export of the result still works (quadriflow_test.py pattern).
- **Proof:** test output in the Linux x64 blinder_agent_full job; a lite-preset build that compiles; the edge-length ratio numbers; existing quadriflow_test.py and organic_modeling_test.py unchanged.
- **Could break:** the default result of `blinder_remesh` (must be unchanged when no density is given); the symmetry bisect changing vertex order; subdivision interpolation of `rho` smearing region borders (measure the transition width); run-to-run determinism of QuadriFlow (not checked); the C API struct change if any other caller fills `QuadriflowRemeshData` (only mesh_remesh_voxel.cc does).

### T10. `blinder_retopo` (geometry)
- **Goal:** presimplify, QuadriFlow with exposed `preserve_boundary` and `use_mesh_symmetry` (additive params on `remesh_quadriflow`, now forced off), quality gates (quad ratio, Hausdorff via T4), `UV_LOST` warning, `DEPENDENCY_MISSING` in the lite preset. **[r2]** Per-region density comes from T9b (`density.regions`); no orientation field (`flow.align_to` stays out of v1).
- **Files:** remesh.py (additive keyword params), meshtools/retopo.py, production.py; tests/blinder/retopo_test.py.
- **Callers of `remesh_quadriflow` to keep working:** organic.py:1053, scene_ir.py:1277 (Scene IR `remesh` block, validated by `REMESH_KEYS`), worker.py:2965 (`blinder_remesh`), `blinder/__init__.py` exports. Defaults stay as today. USD/glTF importers and exporters do not call it.
- **Deps:** T4 (gate), S2.
- **Proof:** a dense sphere to about 2000 faces: quad ratio above the gate, Hausdorff under 0.5% of radius, manifold; existing remesh tests unchanged.
- **Could break:** Scene IR `remesh` validation (`REMESH_KEYS` unchanged); full vs lite presets.

### T11. `blinder_uv_pipeline`
- **Goal:** declarative seams, unwrap, texel-density scaling and packing over the existing `blinder_uv` actions; presets; verify (stretch, overlap, density).
- **Files:** meshtools/uvpipe.py, production.py; tests/blinder/uv_pipeline_test.py.
- **Deps:** T3 (for its checks), S2.
- **Proof:** cube: 6 islands (box) or 1 cross, stretch about 1.0, density cv under 0.01; GLB and USDZ round trip keeps UV per face corner within 1e-5 (spec §10.12).
- **Could break:** the active UV map name (`UVMap` stays active, so USD `st` mapping is unchanged).

### T12. Retopo bake and UV chain
- **Goal:** `retopo` options `uv` and `bake`: run T11, then S16's bake from the source mesh; report maps and errors.
- **Files:** meshtools/retopo.py; tests/blinder/retopo_bake_test.py.
- **Deps:** T10, T11, S16.
- **Proof:** retopo a displaced sphere, bake normal map, render diff against the source mean abs under 0.02 on a CI-sized fixture; GLB round trip keeps the normal map and UVs.
- **Could break:** bake path shared with S16; do not fork it.

### T13. `blinder_ref_maps`
- **Goal:** color, confidence, direction, length (silhouette), density index onto vertex attributes (`ref_*`, internal), optional texture bake; `to_groom` via **guide curves** into `blinder_groom_guides` (route a) and, **[r2]** once T14 lands, via the new map inputs on `blinder_groom` (route b).
- **Files:** meshtools/refmaps.py, production.py; tests/blinder/ref_maps_test.py.
- **Deps:** T6, T11 (textures only), cameras.
- **Proof:** a sphere textured with a known gradient, rendered from 4 views: recovered colour within 3 levels; known stripe direction recovered within 5 degrees on a plane; `to_groom` dry_run shows the guide count and the call it will make.
- **Could break:** nothing existing (`ref_*` attributes are not exported by default).

### T14. Groom attribute inputs **[r2]** (required; Mike approved map inputs on `blinder_groom`)
- **Goal:** `density_attribute`, `length_attribute`, `direction_attribute` on `blinder_groom`, read by the geometry nodes.
- **Files:** groom.py, mcp.py (groom schema), tests/blinder/groom_test.py additions.
- **Deps:** T13.
- **Callers:** `blinder_groom` (mcp.py:1679, worker `groom.create`), `groom.update`, `blinder_hair_cards`, `blinder_fur_shells` and the glTF/USD exports of grooms (curves and cards). Params are optional and default off, so existing calls and exports are unchanged.
- **Proof:** a plane with a density gradient: strand counts follow the gradient within 10%.
- **Could break:** the geometry node group sockets (groom.py:285); saved groom updates.

### T15. `blinder_autorig`
- **Goal:** body templates (biped, quadruped, bird, custom), joint placement from the mesh, weights (distance, then geodesic voxel), checks; the bind step calls `blinder_rig bind_skinned`. `max_influences` defaults to 4.
- **Files:** scripts/modules/blinder/autorig/{templates,joints,weights,checks}.py, templates as data files, production.py; tests/blinder/autorig_test.py.
- **Deps:** T3, S2.
- **Proof:** a capsule-limb biped: joint count and names per template, weights sum 1 ± 1e-4, at most 4 influences, no zero-weight vertices; GLB and USDZ round trip per spec §10.12 (joints, inverse bind, LBS posed positions within 1e-4 m of the numpy evaluation).
- **Could break:** nothing existing; shares weight storage with `blinder_rig` (vertex groups). Must not leave a second armature on the mesh.

### T16. `blinder_pose`
- **Goal:** pose library (save, list, apply, mirror), FK/IK application through the existing controls, deformation checks (volume, stretch via T3/T4), `to_rest` for posed sculpting (S12-S14 consumers), pose-from-image with supplied keypoints.
- **Files:** autorig/pose.py, production.py; tests/blinder/pose_test.py.
- **Deps:** T15, T4, S1.
- **Proof:** a bent limb: volume within the tolerance, stretch within the limit; `to_rest` round-trips an edit within 1e-5; the pose survives GLB export (animation or baked pose) and USD skin read-back.
- **Could break:** `blinder_bake_pose` and `blinder_add_ik` state (the tool uses them, never edits them).

## Interleave with the sculpt plan

One cloud agent works serially, so this is a merge order, not a schedule. Both plans edit production.py, mcp.py and the tool-list assertion tests, so PRs merge one at a time.

| Step | Unit | Why here |
|---|---|---|
| 1 | T1, T2 | independent of sculpt; T2 is required before S9 |
| 2 | S1, S2 | kernels, envelope; everything below needs them |
| 3 | T3, T4 | stats and compare on S1's kernels |
| 4 | S3, S4, S5 | sculpt first slice (S4 is the end-to-end proof) |
| 5 | T5, T6 | sheets and ref compare; T5 needs only T1 |
| 6 | T7 | repair core; then sculpt `remove_floaters` as a wrapper over the T3 kernel |
| 7 | S6, S7, S8 | layers, masks |
| 8 | S9, S10 | torch helper and job tool; needs T2 |
| 9 | T8, T9 | guarded repair, sweep |
| 10 | S11, S12, S13, S14 | brushes, ops, recipes, goal solvers |
| 10b | T9b [r2] | QuadriFlow density field, before T10 |
| 11 | T10 | retopo geometry, before S15 so S15 wraps the final `remesh_quadriflow` params |
| 12 | S15 | topology (voxel, quad, decimate, fix) over T7/T8/T10 pieces |
| 13 | T11 | uv pipeline |
| 14 | S16, T12 | transfer and bake, then the retopo bake chain |
| 15 | S17 | heatmap and mask renders, as callers of T1's `attribute` mode |
| 16 | T13, T14 | ref maps; groom inputs |
| 17 | T15, T16 | rigging and poses |
| 18 | S18, S19 | procedural detail; differentiable fit on the helper |

### Edits to the sculpt plan **[r2]** (approved by Mike, applied to blinder_sculpt_plan.md as [v2.3])
- **S2:** ship without `remove_floaters`; add it after T7 as a call into the T3 kernel (one owner).
- **S17:** use T1's `attribute:<name>` mode instead of adding its own colour-attribute path; if S17 lands before T1, T1 must absorb S17's mode.
- **S9/S10:** declare a dependency on T2 (the lease).
- **S15** (note only, not part of decision 6): its caller list for `remesh_voxel` and `remesh_quadriflow` should include organic.py:1053, scene_ir.py:1277, worker.py:2965 (this plan's T10 list).

## Decisions made by Mike [r2]

1. No scipy. Stay numpy-only.
2. Yes, add map inputs to `blinder_groom`: T14 is required.
3. `blinder_autorig` and `blinder_uv_pipeline` confirmed.
4. `blinder_turntable` dropped; webm and gif out of v1. SteamBox ffmpeg n9.1 exists but is not used by Blinder in v1.
5. Yes to QuadriFlow C++ changes for per-region density in v1: T9b.
6. Sculpt plan edits approved (S2, S17, S9/S10), applied as [v2.3].
7. "Go, start with T1."

Still open: `flow.align_to` (orientation field) is not in v1; GPU timings, the Direct3D sweep and lite-preset behaviour on SteamBox are not checked.
