<!--
SPDX-FileCopyrightText: 2026 Blinder Contributors
SPDX-License-Identifier: GPL-3.0-or-later
-->

# blinder_sculpt implementation plan

Status: unit 1 (`blinder_sculpt_measure`) is the PR this document ships with. Later units are still a plan. **[v2.2]** Mike: "Go, start PR 1." Author: Blinder Contributors, 2026-12-15. Spec: doc/blinder/sculpt/spec.md (v2.2). Grounded on main 0f31bea0; paths below are from that tree.

## Changelog [v2.2]

- Scope: v1 ships all 9 tools (Mike). Previous plan covered 3 tools early and left others as breadth. Every tool now has at least one unit (see "Tool coverage").
- Units 1-5 kept as the first slice (lean Direct3D mesh fix on CPU); the 9-tool scope did not force a change there. Unit 1 is rewritten to be self-contained for the coding agent.
- GPU (Mike): torch helper outside Blinder, separate process via the provider protocol like Direct3D, not bundled, own venv under /opt (e.g. /opt/blinder-sculpt-accel), configured like /etc/blinder/direct3d.json, independent of the Direct3D venv. The old "reuse Direct3D's venv" idea is removed.
- Layer export baked by default, shape keys optional; part regions are vertex groups, no parts tool; GPU proof by manual runs on SteamBox.
- Removed the "v1 = 3 tools" recommendation and the decisions list; replaced with decisions made and open questions.

Rules for every unit: one PR, one outcome, a headless MCP test in tests/blinder/ that runs in Linux x64 (blinder_agent_full) via tests/blinder/run_suite.py, tool-list assertions (tests/blinder/mcp_test.py, tests/blinder/optimize_test.py) updated in the PR that adds a tool, new files GPL-3.0-or-later with the SPDX header. New tools register through the production.py `Operation` table (schema-validated, additionalProperties false), which is how `blinder_project_silhouette` and friends are registered, so no new dispatch path is added.

**Deletions:** no unit below deletes code. A unit that replaces an existing path (for example wrapping `optimize.remesh_voxel` or `blinder_remesh` in unit 13) lists every caller first, including the USD and glTF importers and exporters, before the PR.

**New dependencies:** none in the Blinder package. The torch helper (unit 9) is an optional external install in its own venv under /opt; torch is BSD-3-Clause. Whether CI may download a torch-CPU wheel is open (see Open questions).

## Part A: first slice, lean Direct3D mesh fix end to end on CPU (units 1-5)

### 1. blinder_sculpt_measure (read-only sculpt core) — Mike approved starting this

This unit is self-contained. Implement exactly this; do not add other sculpt tools in this PR.

**Repo and rules**
- Repo https://github.com/Entropitron/blinder, branch off main. New code GPL-3.0-or-later; put the SPDX header on new files (`# SPDX-FileCopyrightText: 2026 Blinder Contributors` / `# SPDX-License-Identifier: GPL-3.0-or-later`).
- Mike authorized PR 1 on 2026-12-15 ("Go, start PR 1"). This document is committed with that PR.
- No new dependencies: only numpy, which the package already bundles. No torch, scipy or warp.
- Do not change any existing tool's behaviour.

**Goal**
Add one new read-only MCP tool, `blinder_sculpt_measure`, plus the shared sculpt core it needs (mesh arrays, regions, falloff). It measures a mesh object and never edits it. Later units build the editing tools on this core.

**Tool name:** `blinder_sculpt_measure`

**Input JSON** (top level rejects unknown keys):

```json
{
  "object": "Torso",
  "region_stats": [],
  "measure": [],
  "band_energy": [
    {"region": {"all": true}, "cutoff_m": 0.10, "bands_m": [[0.01, 0.04], [0.04, 0.10]]}
  ],
  "symmetry": "x",
  "compare": {"with": "OtherObject"},
  "list_fields": true
}
```

`symmetry` may also be `{"plane": {"point": [x,y,z], "normal": [x,y,z]}, "tolerance_m": 0.001}`.

At least one of region_stats, measure, band_energy, symmetry, compare, list_fields must be present; otherwise INVALID_PARAM.

Region (exactly one key per object):

```json
{"all": true}
{"volume": {"sphere": {"center": [0,0,0], "radius": 1}}}
{"volume": {"ellipsoid": {"center": [0,0,0], "radii": [1,1,1]}}}
{"volume": {"capsule": {"a": [0,0,0], "b": [0,0,1], "radius": 0.2}}}
{"volume": {"box": {"center": [0,0,0], "size": [1,1,1]}}}
{"volume": {"half_space": {"point": [0,0,0], "normal": [0,0,1]}}}
{"vertex_group": "name"}
{"part": "name"}
{"anchor": {}, "radius": 0.01}
{"not": {"all": true}}
{"and": [{"all": true}]}
{"or": [{"all": true}]}
{"sub": [{"all": true}, {"all": true}]}
{"grow": {"region": {"all": true}, "by": 0.01}}
{"shrink": {"region": {"all": true}, "by": 0.01}}
{"blur": {"region": {"all": true}, "radius": 0.01}}
```

`part` is a vertex group of that name, for now. `anchor` is the object returned by `blinder_spatial_raycast` (keys include face, triangle, vertices, loops, barycentric; see surface_anchor.py). Pass it unchanged. Optional `{"falloff": {"curve": "smooth"|"linear"|"constant", "hardness": 0..1}}` is allowed on volume, anchor, grow, shrink. Length is a number in metres in object space, or `{"rel": f}` = fraction of the object bounding-box diagonal.

MeasureDef (exactly one key):

```json
{"distance": [[0,0,0], {"vertex": 0}]}
{"volume": {"region": {"all": true}}}
{"area": {"region": {"all": true}}}
{"width": {"region": {"all": true}}}
{"height": {"region": {"all": true}}}
{"depth": {"region": {"all": true}}}
```

`volume` and `area` measure the whole object when `region` is omitted. `width`, `height`, and `depth` are bbox extents along object X, Y, Z.

**Output JSON** (only requested sections appear):

```json
{
  "ok": true,
  "object": "Torso",
  "mesh": {"vertices": 12345, "triangles": 24680, "bbox": {"min": [0,0,0], "max": [1,1,1], "diagonal_m": 1.23},
           "closed": true, "mean_edge_m": 0.004},
  "region_stats": [{"region_index": 0, "verts_nonzero": 900, "verts_full": 700, "area_m2": 0.5,
                    "bbox": {"min": [0,0,0], "max": [1,1,1], "diagonal_m": 1.0}, "volume_m3": 0.12, "volume_valid": true, "mean_edge_m": 0.004}],
  "measure": [{"measure_index": 0, "kind": "distance", "value": 0.42, "unit": "m"}],
  "band_energy": [{"region_index": 0, "cutoff_m": 0.10, "rms_m": 0.0021,
                   "bands": [{"range_m": [0.01, 0.04], "rms_m": 0.0018}]}],
  "symmetry": {"plane": {"point": [0,0,0], "normal": [1,0,0]}, "max_error_m": 0.0004, "mean_error_m": 0.0001, "unmatched": 0},
  "compare": {"with": "OtherObject", "max_m": 0.01, "mean_m": 0.002, "p95_m": 0.008, "verts_moved": 5000},
  "fields": {"vertex_groups": ["torso", "paws"], "sculpt_fields": []},
  "warnings": []
}
```

Errors are data, not exceptions:

```json
{"ok": false, "error": {"code": "PART_NOT_FOUND", "message": "part not found", "path": "region_stats[0].part",
  "details": {"vertex_groups_available": ["torso", "paws"]}}}
```

Codes: INVALID_PARAM (unknown key, bad type, bad enum, nothing requested; list the valid keys/values), OBJECT_NOT_FOUND, NOT_A_MESH, REGION_EMPTY (region matched 0 vertices; report the region path), PART_NOT_FOUND, VERTEX_GROUP_NOT_FOUND, ANCHOR_INVALID, COMPARE_TOPOLOGY_MISMATCH. Volume of an open mesh: return the signed value with `volume_valid: false` and a warning, never a silent number.

Top-level unknown keys are rejected by the MCP schema (`additionalProperties: false`) before the function runs, so that failure is an MCP error whose message names the unknown key. Nested unknown keys, bad enums, and an empty request return `{ok: false, error: {code: "INVALID_PARAM", ...}}` with the valid keys or values listed. `blinder_run_python` calling `blinder.sculpt.measure` with an unknown keyword also returns INVALID_PARAM with `valid_keys`.

**Definitions to implement (keep them simple and documented in the tool description)**
- Triangulate n-gons by fan for area, volume and adjacency.
- volume: signed tetrahedron sum; region volume: same sum over triangles whose vertices are all in the region (weight >= 0.5), reported with `volume_valid` only if that patch is closed or the region is the whole closed mesh.
- band_energy: per vertex, low-pass = iterated umbrella (uniform Laplacian) smoothing; choose the iteration count so the smoothing scale matches cutoff_m using mean_edge_m (document the formula); rms of |position - low-pass| inside the region. For each band [a, b]: low-pass at b minus low-pass at a, rms inside the region.
- symmetry: for each vertex, mirror across the plane, nearest vertex on the other side (mathutils.kdtree is available), distance = error; unmatched when nearest distance > tolerance.
- Regions return per-vertex weights in [0,1]; "verts_nonzero" counts weight > 0, "verts_full" counts weight >= 0.999.

**Files**
- New: scripts/modules/blinder/sculpt/__init__.py, scripts/modules/blinder/sculpt/mesh.py (numpy positions, triangles, edge adjacency CSR, bounding box, from a mesh object), scripts/modules/blinder/sculpt/regions.py, scripts/modules/blinder/sculpt/falloff.py, scripts/modules/blinder/sculpt/measure.py (the tool function and validation).
- Edit: scripts/modules/blinder/production.py: add `"blinder_sculpt_measure": Operation("sculpt.measure", ..., read_only=True)`. The method string is `sculpt.measure` (module `sculpt`, function `measure`). `Operation.invoke` splits on exactly one dot, so `sculpt.measure.measure` is not a valid method. Entries in `production.TOOLS` are exposed as MCP tools automatically (mcp.py extends MCP_TOOLS from production.TOOLS and dispatches them), so no separate mcp.py entry is needed.
- Edit: tests/blinder/mcp_test.py tool-list assertion. tests/blinder/optimize_test.py only checks that `blinder_optimize_mesh` is present, so it does not list this tool.
- New test: tests/blinder/sculpt_measure_test.py; run_suite.py --include-all picks up every *_test.py beside it; no registration needed.

**Tool description requirements**
The description and inputSchema list every parameter, every Region key, every MeasureDef key and every enum value. Unknown keys are rejected with the valid list.

**Tests (drive the real binary over MCP stdio, like the other tests/blinder/*_test.py)**
1. UV sphere radius 0.5 m, about 100k triangles or the densest sphere the test can build cheaply: volume within 0.5% of 4/3*pi*r^3; area within 1% of 4*pi*r^2; closed true.
2. Each region kind selects the expected vertices: compare verts_nonzero against a numpy computation in the test for sphere, box, half_space, capsule, ellipsoid, vertex_group, part, anchor, and and/or/not/sub.
3. Regions: grow then shrink returns to about the original set; blur lowers edge weights.
4. distance between two known vertices equals the Euclidean distance within 1e-6 m; width/height/depth equal bbox extents.
5. band_energy: sphere plus known sinusoidal radial ripple of amplitude 1 mm; the band containing the ripple wavelength reports energy of the right order (within 50%), a smooth sphere reports near zero (< 0.05 mm).
6. symmetry: symmetric sphere about x gives max_error near 0; moving one vertex by 5 mm raises max_error to about 5 mm.
7. compare: identical copy gives zeros; a copy with one vertex moved 3 mm reports max_m 3 mm; different vertex counts give COMPARE_TOPOLOGY_MISMATCH.
8. Errors: unknown key, unknown region key, missing object, non-mesh object, empty region, unknown part -> the codes above, with valid names listed; mesh positions unchanged after every call (read-only), checked by compare or by re-measuring.
9. Tool appears in tools/list with its schema.

The band test uses the first resolved umbrella step. On a UV sphere one full umbrella step (lambda 1) shrinks the sphere by more than 0.05 mm at any density that is cheap to build, so a smooth sphere is measured at a cutoff below one mean edge, where the iteration count rounds to 0 and the RMS is 0. The 1 mm ripple is measured on the band from half an edge to one edge (0 iterations to 1), which stays within 50% of 1 mm on the test sphere (160 segments, 80 rings).

**Proof**
- Local run of tests/blinder/sculpt_measure_test.py, mcp_test.py and optimize_test.py against a built binary, with the command and output pasted in the PR description. If no build is available locally, say "not built" and rely on CI.
- Linux x64 (blinder_agent_full) CI green on the PR head.
- Report the PR number, head SHA, files changed, and test results. Edits stay unbuilt until a build is run; say so.

**What could break**
Tool count/list assertions in mcp_test.py and optimize_test.py; MCP tool-list size. Nothing else reads the new modules.

### 2. blinder_sculpt with smooth, detail_smooth, inflate, guards, stats, checkpoint
- Goal: one call applies an ordered op list to positions (no layers yet), with dry_run, keep_out, max_displacement, foldover clamp, stats (displacement, volume, foldovers, band_energy) and an auto checkpoint through the existing worker checkpoint path.
- Files: sculpt/ops.py (smooth laplacian/taubin, detail_smooth as frequency split, inflate amount_m and volume_pct by bisection, remove_floaters), sculpt/guards.py, sculpt/stats.py, sculpt/run.py (envelope, errors), production.py; tests/blinder/sculpt_core_test.py; tool-list assertions.
- New deps: none.
- Proof: inflate 1 cm on r=0.5 m sphere gives 10 mm ±0.1 mm max disp, volume within 1% of analytic; volume_pct within 0.5% of target; taubin volume within 0.5%; dry_run leaves positions bit-equal; vertices outside the region bit-equal; zero new foldovers.
- Could break: checkpoint naming (63-byte limit in worker.py `_create_checkpoint`); memfile undo memory on large meshes (measure and report, not checked yet).

### 3. Symmetry: mirror and auto plane, symmetrize op
- Goal: region fields mirror across x/y/z or an auto-detected plane before an op runs; `symmetrize` reports asymmetry before and after.
- Files: sculpt/symmetry.py, ops.py, tests/blinder/sculpt_symmetry_test.py.
- New deps: none.
- Proof: mirrored inflate on a sphere has symmetric error < 0.1 mm; auto_x finds the plane of a rotated near-symmetric fixture within 1 degree; unmatched verts reported.
- Could break: nothing outside sculpt/.

### 4. Lean-mesh end-to-end test with export round-trip
- Goal: prove the Direct3D lean case on a CI-sized fixture: ribbed torso in, filled and bulked torso out, delivered as GLB and USDZ with the sculpt baked in (Mike: baked by default).
- Files: tests/blinder/fixtures/ (script generating a capsule torso with sinusoidal rib grooves), tests/blinder/sculpt_lean_test.py, a worked example in the tool description.
- New deps: none.
- Proof: rib-band energy drops >= 80%, >10 cm band unchanged within 5%, torso volume +15% ±1%, no new foldovers; export GLB and USDZ, re-import, positions within 1 µm, vertex count and UVs unchanged. Manual evidence: same recipe on a real 4M-tri Direct3D-V3 mesh on SteamBox, with timings and renders.
- Could break: CI time (keep fixture under 200k tris).

### 5. fit_silhouette v1 (CPU, distance-field push)
- Goal: move a region's silhouette toward a reference mask from 1..N calibrated views, refusing to commit a worse IoU; silhouette_iou added to blinder_sculpt_measure.
- Files: sculpt/fit.py (uses reconstruct.project_silhouette and existing camera calibration; numpy distance transform), ops.py, measure.py, tests/blinder/sculpt_fit_test.py.
- New deps: none.
- Proof: sphere toward an ellipsoid reference in 3 views reaches IoU >= 0.97 within 30 iterations; GOAL_WORSE when unreachable; loss per iteration reported.
- Could break: reconstruct.project_silhouette contract (read, not changed).

## Part B: layers and masks

### 6. blinder_sculpt_layers: internal attribute storage
- Goal: each blinder_sculpt call writes a named layer (`.sculpt_layer_<name>` + `blinder_sculpt_layers` JSON metadata); list/set strength/enable/reorder/rename/delete/merge/bake; layers persist through Scene IR save/load.
- Files: sculpt/layers.py, run.py, production.py, possibly scene_ir.py if internal attributes are not kept today (not checked), tests/blinder/sculpt_layers_test.py, tool-list assertions.
- New deps: none.
- Proof: strength 0.5 gives exact midpoints; disable restores base bit-equal; bake equals the evaluated mesh; default GLB/USDZ export contains the baked positions and never `.sculpt_*`; .blinder.json save/load keeps layers.
- Could break: Scene IR schema tests (scene_ir_schema_test.py, scene_ir_test.py) if scene_ir.py changes.

### 7. Optional layer to shape key
- Goal: `to_shape_key` / `from_shape_key` as an opt-in export for animation (Mike: shape keys optional).
- Files: sculpt/layers.py (calls shape_keys.py), tests/blinder/sculpt_layers_test.py.
- New deps: none.
- Proof: GLB morph target and USD blend shape deltas match the layer within 1 µm after re-import; default export unchanged from unit 6.
- Could break: morph tests only if shape_keys.py changes; this unit only calls it.

### 8. blinder_sculpt_mask: stored fields and face sets
- Goal: create/combine/edit/inspect named masks (`.sculpt_mask_<name>`) and face sets; regions accept `{"field": name}`; attribute regions (curvature, cavity, height, normal_dir); bounded geodesic (edge-graph Dijkstra); opt-in mask export as `_sculpt_mask_<name>`.
- Files: sculpt/fields.py, sculpt/regions.py, sculpt/geodesic.py, production.py, tests/blinder/sculpt_mask_test.py, tool-list assertions.
- New deps: none.
- Proof: stored mask used as a region selects the same vertices as the inline region; geodesic region does not cross a 2 mm gap that a Euclidean one does; face sets from connected components count correctly; mask attribute exported only when requested.
- Could break: export paths only if opt-in export touches them (prefer not to).

## Part C: GPU helper (outside Blinder)

### 9. Torch helper via the provider protocol, and CPU parity
- Goal: an external torch helper in its own process, registered like the Direct3D-V3 provider, with its own venv under /opt (e.g. /opt/blinder-sculpt-accel) configured the way /etc/blinder/direct3d.json is. Independent of the Direct3D venv. `device:"cuda"` (and later "mps") on blinder_sculpt runs smooth, detail_smooth, inflate there; `auto` uses it when configured, else CPU with a warning.
- Files: scripts/blinder_agent_kit/providers/sculpt_accel.py (adapter: request.json in, arrays and result.json out), sculpt/accel.py (host side through providers.py: write mesh arrays, run, read back, commit on the scene thread if base hash matches), provider config docs, tests/blinder/sculpt_accel_test.py, provider listing tests if they enumerate providers.
- New deps: torch (BSD-3-Clause) in the helper venv only; not bundled; release package unchanged. CI: parity test needs a torch-CPU wheel download, which is still an open question; until answered, CI tests the protocol with the helper absent (DEPENDENCY_MISSING / cpu fallback) and parity runs manually.
- Proof: CUDA parity on SteamBox by manual runs, tolerances per spec §24, with timings; DEPENDENCY_MISSING when unconfigured; auto falls back to CPU with a warning; package contents unchanged (package_release_test.py).
- Could break: provider catalog listing (providers_test.py); the one-heavy-GPU-job rule if it runs beside Direct3D.

### 10. blinder_sculpt_job: status, cancel, result for helper runs
- Goal: `async:true` or helper runs return `job_id`; `blinder_sculpt_job` {job_id, action: status|cancel|result} reports progress, cancels (mesh untouched), and on result commits on the scene thread only if the base hash still matches (else EPOCH_MISMATCH / stale-base error).
- Files: sculpt/jobs.py, run.py, accel.py, production.py, tests/blinder/sculpt_job_test.py, tool-list assertions.
- New deps: none.
- Proof: cancel leaves positions bit-equal; result commits once; a second result call returns the same report without re-applying; base changed meanwhile -> not committed, error names it. Tested in CI with the CPU provider path (helper absent case) and on SteamBox with the torch helper.
- Could break: provider job state handling (providers.py, read and reuse).

## Part D: the remaining tools and breadth

### 11. blinder_sculpt_brush: stamps, alphas, noise and profile definitions
- Goal: define/list/preview reusable brushes (base op, falloff, alpha image, mapping, noise); brushes stored as JSON files in an agent-given directory; `stroke` op in blinder_sculpt uses a brush; crease/pinch and clay strips.
- Files: sculpt/brushes.py, sculpt/strokes.py, ops.py, production.py, tests/blinder/sculpt_brush_test.py, tool-list assertions.
- Proof: straight stroke with an alpha stamp: depth profile matches the alpha within 3%; brush preview writes a PNG; unknown brush name lists available names.

### 12. More shape ops
- Goal: draw, offset, grab rigid and elastic, scale_region with region_pca, rotate/twist/bend, flatten, fill/scrape, relax, blob.
- Files: sculpt/ops.py, tests/blinder/sculpt_ops_test.py.
- Proof: one analytic test per op.

### 13. blinder_sculpt_recipe: save, list, run parametrised op lists
- Goal: recipes as JSON files (op lists with `{"$param": name}` substitutions), built-ins (ai_mesh_cleanup, bulk_up, symmetrize_and_clean) shipped as JSON under scripts/.
- Files: sculpt/recipes.py, scripts recipe JSON, production.py, tests/blinder/sculpt_recipe_test.py, tool-list assertions.
- Proof: save then run reproduces the same result_hash as the explicit op list; missing param lists required params; built-in ai_mesh_cleanup runs on the ribbed fixture.

### 14. Goal solvers: match_measurements, match_volume, fit_mesh
- Files: sculpt/fit.py, measure.py, tests/blinder/sculpt_fit_test.py.
- Proof: cylinder girth within 0.1%; fit_mesh to a displaced copy drops mean chamfer > 95%; goal committed only if loss improves.

### 15. blinder_sculpt_topology: voxel remesh, quad remesh, decimate, fix, with transfer
- Goal: wrap optimize.remesh_voxel and blinder_remesh; transfer layers, masks, face sets, anchors and vertex groups by closest point (mathutils.bvhtree); epoch bump; transfer error guard; resolution advice and RESOLUTION_INSUFFICIENT.
- Before the PR: list every caller of remesh_voxel and remesh_quadriflow, including USD and glTF importers and exporters, and how each keeps working.
- Files: sculpt/topology.py, sculpt/transfer.py, production.py, tests/blinder/sculpt_topology_test.py, tool-list assertions.
- Proof: transfer error < edge/4; epoch increments; UVs/shape keys loss reported, matching blinder_remesh's documented behaviour.

### 16. blinder_sculpt_transfer: bake, project_detail, transfer layers and fields
- Goal: normal/displacement/AO/curvature maps from the evaluated sculpt onto a low-poly through the existing bake path (bake.py, bake_cage.py); band-limited project_detail; apply_displacement.
- Files: sculpt/bake.py, sculpt/transfer.py, production.py, tests/blinder/sculpt_transfer_test.py, tool-list assertions.
- Proof: 4M->low normal bake render diff mean abs < 0.02 on a CI-sized fixture; detail band transfer moves form < 0.1 mm.

### 17. Heatmap and mask renders
- Goal: verify.renders modes heatmap_disp and mask:<name> via a temporary colour attribute and blinder_render_view; used by blinder_sculpt and blinder_sculpt_mask render.
- Proof: pixel check (texture_pixels_test.py pattern) that a known displacement maps to the expected colours.

### 18. Procedural detail
- Goal: noise_displace, scatter_stamp, wear, pattern basics.
- Proof: amplitude histogram within 2%; wear touches convex vertices only.

### 19. Differentiable fit_silhouette on the torch helper (needs unit 9)
- Proof: matches or beats unit 5 IoU; CUDA run on SteamBox recorded manually.

## Tool coverage [v2.2]

| Tool | Units |
|---|---|
| blinder_sculpt_measure | 1 (adds silhouette_iou in 5) |
| blinder_sculpt | 2, 3, 5, 12, 14, 18 |
| blinder_sculpt_layers | 6, 7 |
| blinder_sculpt_mask | 8 |
| blinder_sculpt_job | 10 |
| blinder_sculpt_brush | 11 |
| blinder_sculpt_recipe | 13 |
| blinder_sculpt_topology | 15 |
| blinder_sculpt_transfer | 16 |
| torch helper (not a tool) | 9, 19 |

Later, each needs its own plan first: multires, dyntopo, SDF booleans, cloth/drape solver, erosion, tiling above 20M tris, a parts tool (not now).

## Decisions made [v2.2]

1. GPU: torch helper outside Blinder, own process via the provider protocol like Direct3D, not bundled, own venv under /opt, configured like /etc/blinder/direct3d.json, independent of the Direct3D venv.
2. v1 ships all 9 tools.
3. Layer export baked into the mesh by default; shape keys optional.
4. Part regions: vertex groups for now; no parts tool.
5. GPU proof: manual runs on SteamBox; no self-hosted GPU runner.
6. Go: start PR 1 (unit 1).

## Open questions

1. May CI download a torch-CPU wheel to run the torch-vs-numpy parity test? If no, parity is manual on SteamBox only, and CI covers the helper-absent path.
2. Helper config file name and keys (e.g. /etc/blinder/sculpt_accel.json with a "python" key): proposed to mirror direct3d.json; exact key names to confirm when unit 9 is written.
