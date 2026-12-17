# Blinder tools spec: analysis, render, sweep, repair, retopo/UV, reference maps, rigging (v1 draft, r1 reviewed, r2 Mike decisions)

Status: draft. Written 2026-12-15 against the sculpt spec (doc/blinder/sculpt/spec.md v2.2) and plan (doc/blinder/sculpt/plan.md). Statements about existing code came from those two files. **[r1]** They are now checked against the read-only main checkout at 0f31bea0 (paths cited in §10.9); anything still unconfirmed is marked **(not checked)**. T1 (the render-mode registry, plus matcap, normal, and attribute) is implemented in the change that adds this file. Heatmap remains sculpt unit 17. The rest of this spec is not implemented.

## Changelog [r2] (Mike's decisions, 2026-12-15)

Previous version: `blinder_tools_spec.r1-pre-mike.md`. Changes tagged **[r2]**.

- **scipy:** none. Blinder stays numpy-only (§10.14).
- **Groom:** Mike approved adding map inputs to `blinder_groom`. Route (b) is in v1 and plan unit T14 is no longer optional; guide curves (route a) stay available (§7.4).
- **Names:** `blinder_autorig` and `blinder_uv_pipeline` confirmed.
- **Turntable:** `blinder_turntable` stays dropped. webm and gif stay out of v1. SteamBox has `/usr/bin/ffmpeg` n9.1 (libx264, h264/hevc/av1_nvenc, libvpx/vp9, gif); Blinder will not use it in v1 (§2.3, §10.9 item 7).
- **QuadriFlow density:** Mike approved C++ changes so `density.regions` works in v1. `flow.align_to` stays out of v1 (not part of the decision). New plan unit T9b sits before T10 (§6.3).
- **nvidia-smi:** SteamBox has it (driver 620.85.02, 12,227 MiB), recorded where VRAM checks are mentioned (§4.6, §10.9 item 8).
- **T1:** Mike said "Go, start with T1". The brief is the T1 section of doc/blinder/tools/plan.md. That unit is implemented in the change that adds this file: one registry, and matcap, normal, and attribute. §10.9 item 2 recorded those three as missing on main 0f31bea0; that row is the pre-T1 check. Heatmap is still sculpt unit 17.


## Changelog [r1] (review 2026-12-15, Blinder Contributors)

Original: `blinder_tools_spec.v1-pre-review.md`. Checked against main 0f31bea0 (read-only; nothing run, nothing built). Every edit below is tagged **[r1]** in the text. Spec only: no code, no git, no PR.

- **Fixed, names already taken:** `blinder_rig` (mcp.py:1312) and `blinder_uv` (mcp.py:1200) exist. The new tools are `blinder_autorig` and `blinder_uv_pipeline`; the existing tools stay as the primitives.
- **Fixed, wrong claim:** "there is no rig tool today". Blinder has rig create/bind/pose, IK/aim/copy controls, USD skin binding, pose baking, gait retargeting and pose LODs (§8.1, §10.10).
- **Fixed, duplicate tool:** `blinder_turntable` is dropped. `blinder_render_turntable` and `blinder_render_video` already exist (§2.3).
- **Fixed, wrong claim:** "mp4/webm need ffmpeg on PATH". Blinder links its own FFmpeg movie writer (mp4, mov, apng). webm and gif are not offered today (§2.3, §10.9 item 7).
- **Fixed, duplicate tool:** tool 3 reimplemented `blinder_compare_images`, `render_view compare_to`, `blinder_project_silhouette`; it is now a thin orchestrator (§3).
- **Fixed, wrong claim:** "one heavy GPU job at a time" is not enforced; ProviderPool runs 2 jobs at once and nothing locks the GPU. The lease is real work (§10.6, plan T2).
- **Fixed, impossible as written:** QuadriFlow takes no size or orientation field, so `density.regions` and `flow.align_to` are not v1 (§6.3). Groom tools take no density/length/direction maps, so `to_groom` goes through guide curves first (§7.4).
- **Fixed, reuse table:** one owner per capability across both specs. Removed duplicates: render modes (T1 owns the registry, sculpt unit 17 is a caller), floaters (tool 5 kernel, sculpt `remove_floaters` calls it), analysis kernels (sculpt unit 1 owns them, not tool 1), envelope/errors (sculpt unit 2). See §10.5.
- **Added:** §10.10 overlap with existing tools, §10.11 MCP registration shape, §10.12 USD/glTF round trip (skins, UVs, shape keys, attributes), §10.13 determinism and CI test plan, §10.14 new dependencies and licenses.
- **Verified:** all nine "(not checked)" items, with file paths, in §10.9. Two stay "not checked (SteamBox)": ffmpeg and nvidia-smi on SteamBox.
- **Changed:** tool count 140 to 151 (11 new MCP tools, was 12). The hole-fill method named for smooth filling is renamed `harmonic` (`harmonic_order`).
- **Unchanged:** the 4M-triangle and torch timings are still **unmeasured targets**. Nothing was measured.
- **Plan:** doc/blinder/tools/plan.md (ordered units, interleaved with the 19-unit sculpt plan).


Eight general-purpose tools (twelve MCP tool names) for any asset: characters, creatures, props, hard surface, environments, game assets. They came out of building a realistic lion (Aslan) from a Direct3D mesh; Aslan appears only as one example in §0.2 and in a few test fixtures. Nothing in the API is specific to animals, fur, or one generator.

## 0. Overview

### 0.1 Tool map

| # | Tools | One line | Depends on |
|---|---|---|---|
| 1 | `blinder_mesh_stats`, `blinder_mesh_compare` | measure mesh health and geometry; diff A vs B across topologies | kernels owned by `blinder_sculpt_measure` (sculpt unit 1); base report from `inspect_mesh` |
| 2 | `blinder_contact_sheet` | identical-setup renders of N meshes in a labeled grid. **[r1]** Turntables are not a new tool: use `blinder_render_turntable` / `blinder_render_video` | `blinder_render_view` modes (plan T1) |
| 3 | `blinder_ref_compare` | **[r1]** thin orchestrator: align a render to a reference image; IoU, proportions, landmarks, per-region error, overlays | 2, `blinder_compare_images`, `blinder_calibrate_camera`, `blinder_fit_cameras`, `blinder_extract_mask` |
| 4 | `blinder_sweep` | queued grid/random sweep over any generator provider; resumable; ranked | 1, 2, provider protocol, GPU lease (plan T2) |
| 5 | `blinder_mesh_repair` | clean scanned / AI-generated meshes: floaters, non-manifold, holes, intersections, decimation, normals | 1, `blinder_optimize_mesh` |
| 6 | `blinder_retopo`, `blinder_uv_pipeline` | **[r1]** quad retopo; declarative UV pipeline over the existing `blinder_uv` actions; bake from source | 1, 5, `blinder_remesh`, `blinder_uv`, `blinder_sculpt_transfer` |
| 7 | `blinder_ref_maps` | sample color, length, direction, density from reference images onto a mesh | 3, 6 (UVs), cameras |
| 8 | `blinder_autorig`, `blinder_pose` | **[r1]** template auto-rig on top of the existing `blinder_rig` bind; pose library, pose-from-image, deformation checks | 1, 3; feeds sculpt and groom |

**[r1]** Tool count goes from 140 to 151 (11 new MCP tools). All register through the production.py `Operation` table (§10.11), as in sculpt §20. No new dispatch path.

### 0.2 Where each tool earns its keep (one example each, not a scope)

1. Prop: confirm a CAD import is watertight with 0 non-manifold edges before a boolean. Creature: prove a mesh got leaner or fuller by volume and band energy.
2. Environment: compare five rock variants under the same light. Character: a 36-frame turntable for review.
3. Vehicle: overlay a blueprint photo and report wheelbase error as a percent. Creature: ribcage width vs. a reference photo.
4. Any image-to-3D provider: 3 prompts x 8 seeds x 2 guidance values, ranked by volume and silhouette IoU, one GPU job at a time.
5. Photogrammetry scan of a statue: remove 40 floaters, fill 12 holes, decimate 8M to 300k within 0.5 mm.
6. Game prop: LOD0-LOD3 with shared UVs and a baked normal map. Character: deformation topology with joint loops.
7. Fur, hair, feathers, grass, or scatter density: color and direction taken from photos.
8. Biped, quadruped, bird, or a custom template (a mech arm); posed sculpting and fur-in-motion checks.

### 0.3 Principles (same as sculpt §0, restated where they bind these tools)

1. **Every call verifies itself.** Envelope and stats in the same response (§10.1).
2. **Declarative and batched.** Ordered step lists or grids, not chatty single calls.
3. **Non-destructive by default.** Geometry-changing tools write a new object or checkpoint first (§10.4).
4. **CPU is the reference and the CI gate.** numpy plus in-process Blender queries (mathutils BVH/KD-tree, bmesh). GPU is an optional torch helper in its own process (§10.6).
5. **Dry run everywhere.** `dry_run:true` computes and returns everything (including a plan and renders) and commits nothing.
6. **Errors are data**, with a hint (§10.2).
7. **Reuse, do not duplicate.** Where a tool overlaps sculpt, one implementation serves both (§10.5).

---

## 1. Tool 1: mesh stats and compare

### 1.1 Purpose
One read-only source of truth for "what state is this mesh in, and how does it differ from that other mesh". It answers questions asked at every stage: is the generator output usable, did the repair hurt, did the sculpt change volume, does the LOD match the source.

Overlap with sculpt: `blinder_sculpt_measure` (plan unit 1, approved, in flight) already specifies measurements, region stats, band energy, symmetry and a `compare` field. **Decision: one kernel module, two front doors.** The kernels (volume, area, curvature, symmetry, band energy, distance fields) live in one module (working name `blinder/analysis`; if unit 1 lands them under `sculpt/`, tool 1 imports from there and does not copy). `blinder_sculpt_measure` keeps its sculpt-flavored surface (resolution advice, measure defs on regions, op candidates). `blinder_mesh_stats` adds what it lacks: topology health, parts, holes, degenerate faces, self-intersection, multi-object reports, field export. `blinder_mesh_compare` is the general A-vs-B tool; `blinder_sculpt_measure.compare` delegates to it. Tool 1 PRs go after unit 1 merges.

### 1.2 `blinder_mesh_stats`

```ts
blinder_mesh_stats({
  object?: string, objects?: string[],       // one report per object
  checks?: ("geometry"|"topology"|"parts"|"holes"|"degenerate"|"normals"|"self_intersection"
           |"curvature"|"symmetry"|"edge_quality"|"bands"|"uv"|"attributes")[],
                                             // default: geometry, topology, parts, holes, degenerate, normals, edge_quality
                                             // self_intersection, bands, uv are opt-in (cost)
  region?: Region,                           // sculpt §4; restricts stats to a region plus reports the whole-object verdict
  thresholds?: {
    merge_dist?: Length,                     // duplicate vertex tolerance, default 1e-6 x bbox diag
    degenerate_area_rel?: number,            // face area / mean face area, default 1e-4
    sliver_aspect?: number,                  // default 20
    floater: {max_faces_frac?: number,       // default 0.002 of total faces
              max_volume_frac?: number,      // default 0.001 of main part volume
              max_dist_rel?: number},        // gap to main part, default 0.02 x bbox diag (separated + small = floater)
    hole: {max_edges_tiny?: number}          // default 8 edges: "tiny" hole
  },
  self_intersection?: {mode?: "exact"|"sampled", scope?: "all"|Region, max_pairs?: number /* default 10000 */,
                       ignore_adjacent?: boolean /* default true: faces sharing a vertex */},
  curvature?: {scales?: Length[] /* default [{edges:3},{rel:0.01},{rel:0.05}] */},
  symmetry?: {axis?: "auto"|"x"|"y"|"z", tolerance?: Length},
  bands?: {cutoffs_m: number[] /* wavelength bands, default [0.04,0.01,0.004] */, region?: Region},
  report_ids?: {max_per_item?: number},      // default 200 offending ids per category (sorted worst first)
  write_fields?: boolean | string,           // store offenders as float vertex attributes "stat_<name>" (or prefix string)
                                             // usable as sculpt regions (§4.8) and repair targets
  renders?: {camera?: string, mode: "defects"|"parts"|"curvature"|"thickness", crop?: [number,number,number,number]}[],
  dry_run?: boolean,                         // meaningful only with write_fields/renders: computes, writes nothing
  device?: "auto"|"cuda"|"mps"|"cpu", threads?: number, timeout_s?: number, request_id?: string
})
```

Returns the common envelope (§10.1) with `stats` = one `MeshReport` per object:

```ts
type MeshReport = {
  object: string, epoch: number, base_hash: string,
  verdict: "clean"|"minor"|"needs_repair"|"broken",
  verdict_reasons: string[],                           // each names the failed rule and its number
  recommended?: {tool: "blinder_mesh_repair", pipeline: RepairStep[]},   // directly runnable, see §5
  geometry: {verts, edges, faces, tris, quads, ngons: number, bbox: Box, bbox_diag_m: number,
             volume_m3: number, volume_valid: boolean,        // signed tetra sum; false when open or non-orientable
             area_m2: number, centroid: Vec3, com: Vec3,
             principal_axes: {axes: [Vec3,Vec3,Vec3], extents_m: Vec3},
             is_closed: boolean, euler: number, genus?: number},
  topology: {non_manifold_edges: number, non_manifold_verts: number, boundary_edges: number,
             loose_verts: number, loose_edges: number, duplicate_verts: number, duplicate_faces: number,
             inconsistent_winding_edges: number},
  parts?: {count: number, main: number,
           items: {id: number, faces: number, area_m2: number, volume_m3?: number, bbox: Box,
                   closed: boolean, is_floater: boolean, gap_to_main_m: number, touching: number[]}[],
           floater_faces: number, floater_volume_m3: number},
  holes?: {count: number, items: {id: number, edges: number, perimeter_m: number, centroid: Vec3,
           planarity: number /* 0 flat .. 1 wavy */, kind: "tiny"|"cap"|"open_boundary"}[]},
  degenerate?: {zero_area: number, slivers: number, zero_length_edges: number, nonplanar_ngons: number,
                min_angle_deg_p1: number, aspect_p99: number},
  normals?: {inward_fraction: number,                  // share of area facing inward (volume-sign + ray parity sampled)
             flipped_vs_neighbors: number, smooth_shading_discontinuities: number},
  self_intersection?: {pairs: number, faces: number, scope: "all"|"region", exact: boolean, truncated: boolean},
  curvature?: {scale_m: number, mean: Dist, gaussian: Dist, ridge_area_frac: number, valley_area_frac: number}[],
  symmetry?: {plane: Plane, error_rms_m: number, error_max_m: number, unmatched: number, symmetric: boolean},
  edge_quality?: {mean_edge_m: number, edge_cv: number, min_angle_deg_p1: number, aspect_p99: number, valence: Record<string,number>},
  bands?: {cutoff_m: number, rms_m: number, region_rms_m?: number}[],       // same definition as sculpt §26 band_energy
  uv?: {has_uv: boolean, islands: number, overlap_area_frac: number, stretch_p95: number, texel_density?: Dist, coverage: number, out_of_range: number},
  attributes?: {name: string, domain: string, type: string, range?: [number, number]}[],
  fields_written?: string[]
}
type Dist = {min: number, p5: number, p50: number, p95: number, max: number, mean: number}
```

Verdict rules (fixed, documented in the tool description, so verdicts are reproducible): `broken` if non-manifold edges > 0.1% of edges or any NaN/inf coordinates or faces = 0; `needs_repair` if any of: non-manifold > 0, floaters > 0, holes of kind "tiny" or "cap" > 0, inward_fraction > 0.5, zero-area faces > 0, new self-intersections where requested; `minor` if only slivers, open boundary holes, or inconsistent smooth shading; else `clean`. Open boundaries (a deliberately open shell such as a cloth plane or a terrain tile) are `minor`, not a failure, unless the caller sets `expect_closed:true`.

### 1.3 `blinder_mesh_compare`

```ts
blinder_mesh_compare({
  a: MeshRef, b: MeshRef,                    // MeshRef = string | {object: string, space?: "world"|"object"} | {file: string}
                                             // {file}: a GLB/OBJ/PLY/USD path imported to a temporary object (cleaned up after) (**[r1]** `blinder_import_asset` imports glTF/GLB, OBJ, PLY, SVG, USD when compiled, mcp.py:717; STL not listed; the temp-object path was not run)
  align?: "none"|"bbox"|"icp_rigid"|"icp_similarity"|{matrix: number[16]},   // default "none" (same space assumed)
  metrics?: ("distance"|"hausdorff"|"chamfer"|"normals"|"volume"|"voxel_iou"|"silhouette_iou"|"per_region"|"curvature"|"bands"|"per_vertex")[],
                                             // default: distance, hausdorff, chamfer, volume
  sampling?: {mode?: "vertices"|"area_weighted"|"poisson", points?: number /* default 200000 */,
              exact?: boolean /* nearest-triangle for every vertex of both meshes; default false */},
  signed?: boolean,                          // sign by closest-face normal; positive = B outside A. closed meshes only, else warning
  tolerance_m?: number,                      // reports within-tolerance fraction; default 1e-3 x bbox diag of A
  correspondence?: "closest"|"index",        // "index" needs equal vertex counts: true per-vertex displacement (before/after of one mesh)
  views?: {cameras?: string[]|"canonical6"|"canonical14", res?: number /* default 512 */},   // silhouette_iou
  voxel?: {res?: number /* default 128 */},  // voxel_iou
  regions?: {name: string, region: Region}[],// per_region; regions evaluated on A, mapped to B by closest point
  write_fields?: {a?: string, b?: string},   // per-vertex distance as float attributes (usable as sculpt masks)
  renders?: {camera?: string, mode: "heatmap_a"|"heatmap_b"|"signed"|"overlay"|"diff", colormap?: "turbo"|"viridis"|"diverging",
             range_m?: [number, number], crop?: [number,number,number,number]}[],
  fail_if?: {expr: string}[],                // e.g. "stats.hausdorff.rel > 0.01"; sets ok:false, nothing is committed anyway (read-only except fields)
  dry_run?: boolean, device?: …, threads?: number, seed?: number, timeout_s?: number, request_id?: string
})
```

`stats` returns:
```ts
{
  transform?: {matrix: number[16], scale?: number, rms_m: number, converged: boolean, iterations: number},
  distance: {a_to_b: Dist & {rms: number, within_tol_pct: number}, b_to_a: Dist & {rms: number, within_tol_pct: number},
             hausdorff_m: number, hausdorff_rel: number /* vs bbox diag of A */, chamfer_m: number,
             worst: {point: Vec3, side: "a"|"b", dist_m: number}[] /* top 5 */, approximate: boolean, error_bound_m?: number},
  normals?: {mean_deg: number, p95_deg: number},
  volume?: {a_m3: number, b_m3: number, delta_m3: number, delta_pct: number, valid: boolean},
  area?: {a_m2: number, b_m2: number},
  voxel_iou?: number,
  silhouette_iou?: {camera: string, iou: number, a_only_px: number, b_only_px: number}[],
  per_region?: {name: string, verts_a: number, a_to_b_mean_m: number, a_to_b_p95_m: number, volume_delta_pct?: number}[],
  curvature?: {scale_m: number, mean_abs_diff: number, p95_abs_diff: number}[],
  bands?: {cutoff_m: number, a_rms_m: number, b_rms_m: number, ratio: number}[],
  per_vertex?: {max_m: number, mean_m: number, p95_m: number, signed_mean_m: number, verts_moved: number}  // correspondence:"index"
}
```

Across different topologies the metrics are defined on surface samples and closest-point queries, never on vertex indices. Samples come from a seeded PCG64 so results repeat. `hausdorff` is exact when `sampling.exact` is true and otherwise a sampled lower bound with `error_bound_m` (max sample spacing).

### 1.4 CPU and GPU
- **CPU reference:** counts and topology by numpy edge-key sorting (np.unique over packed edge ids) and union-find by pointer jumping; volume by signed tetra sum; curvature by cotangent mean curvature and angle-defect Gaussian curvature (matrix-free, bincount); nearest-point distance through `mathutils.bvhtree.find_nearest` and `mathutils.kdtree` in the Blender process; holes by boundary-loop walking; windings by BFS orientation; ICP is point-to-plane with a KD-tree, numpy solve. Self-intersection exact mode uses a BVH overlap query. The sculpt spec says the overlap method exists in source but behaves unchecked in this build, so tool 1 ships `self_intersection` **only after a fixture proves it** (test 1.7-g). Until then the mode is `sampled` (random triangle pairs from a uniform grid; reports `exact:false`).
- **GPU (torch helper, optional):** sampled nearest-triangle distance, grid-hash self-intersection, and voxel IoU for meshes above 2M triangles. Same request, same response, results within the §10.6 tolerance. Not needed below that size; `device:"auto"` picks CPU.
- **Targets (unmeasured, RTX 5070 / i9-10900, 4 threads):** 1M tris, default checks: under 2 s; 4M tris: under 10 s; compare with 200k samples on 4M-tri meshes: under 15 s CPU, under 3 s GPU. Per-check `elapsed_ms` is returned so regressions show.

### 1.5 Failure modes
| Code | When | Hint |
|---|---|---|
| `EMPTY_MESH` | 0 faces | lists objects with geometry |
| `NOT_A_MESH` | curve, armature, empty | names the type |
| `VOLUME_INVALID` (warning) | open or non-orientable | volume reported `valid:false`; suggests `blinder_mesh_repair` `fill_holes` |
| `SIGNED_UNDEFINED` (warning) | `signed` on open meshes | falls back to unsigned |
| `ICP_DIVERGED` | rms grows or does not converge | returns best attempt; suggests `align:"bbox"` first |
| `SCALE_MISMATCH` (warning) | bbox diag ratio of A and B > 1.5 with `align:"none"` | suggests `icp_similarity` |
| `MESH_TOO_LARGE` | would exceed the §10.7 memory budget | automatic sampled mode with `approximate:true` unless `sampling.exact` |
| `VIEWS_UNAVAILABLE` | silhouette_iou without cameras | lists calibrated cameras or `canonical6` |

### 1.6 Integration
- `blinder_sculpt` `verify` reuses the same kernels: `stats` blocks are the same types (sculpt §12.2 `Stats` is a subset).
- `write_fields` output is a float vertex attribute that sculpt §4.8 reads as a region (`{mask: "stat_nonmanifold"}`), so "smooth only where the stats found trouble" works with no glue.
- `recommended.pipeline` is valid input for `blinder_mesh_repair.pipeline` (§5).
- Tool 2 uses compare heatmaps as a render mode; tool 4 calls stats on every sweep result; tool 3 uses silhouette helpers shared with `verify.iou`.

### 1.7 Acceptance tests (`mesh_stats_test.py`, `mesh_compare_test.py`, MCP-driven like the other tests/blinder files)
- a. UV sphere r=0.5, 64x32: volume within 1% of 4/3 pi r^3 (0.5236 m3), area within 1% of 4 pi r^2, genus 0, closed, verdict clean.
- b. Cube with one face deleted: boundary_edges 4, holes 1, volume_valid false, verdict minor (or needs_repair with `expect_closed:true`).
- c. Three faces on one edge: non_manifold_edges 1. Two disjoint spheres: parts 2. Main sphere plus a sphere of 0.05% volume 1 cm away: exactly one floater.
- d. Cube with 3 faces flipped: inconsistent_winding_edges equals the analytic count; inward_fraction matches flipped area fraction within 1%.
- e. 5 zero-area triangles injected: zero_area 5.
- f. Mesh with inverted normals (all faces flipped): inward_fraction > 0.99.
- g. Two overlapping boxes: self_intersection pairs > 0 (exact mode only after this passes); two touching boxes sharing a face: 0 with `ignore_adjacent`.
- h. Mirror-symmetric mesh: symmetric true, error_rms < 1e-6 x diag; shifted vertex 1 mm: error_max within 5% of 1 mm.
- i. Compare sphere r=0.5 vs r=0.51 (same topology): a_to_b mean 0.01 m within 1e-4, hausdorff 0.01 within 1e-4. Icosphere vs UV sphere of the same radius: hausdorff below the analytic discretization bound of the coarser one.
- j. B = A translated (0.1, 0, 0) and rotated 10 degrees: `icp_rigid` recovers the transform, rms < 1e-4 x diag. A and B scaled 1.2x: `icp_similarity` scale error < 0.5%.
- k. `correspondence:"index"` after an inflate of 1 cm on a sphere: max_m 0.01 within 1e-4, signed_mean positive. `write_fields` attribute matches `per_vertex` stats.
- l. Silhouette IoU of a sphere vs an ellipsoid (a=0.5,b=0.4) from the front view equals the analytic circle/ellipse IoU 0.8 within 0.01.
- m. Determinism: two runs, same seed, same `result_hash` on one platform. CPU-torch parity in CI for sampled distance within §10.6 tolerance.
- n. A mesh with 4M triangles returns within the §1.4 target on SteamBox (manual run, recorded in the PR).

---
## 2. Tool 2: contact sheets **[r1]** (turntables are existing tools)

### 2.1 Purpose
Compare N meshes or variants under **identical** camera, light, scale, and material, in one image the agent can read, with labels. The same setup also produces turntables and wireframe/close-up crops. Today every comparison is a hand-written render script, and small differences in camera or exposure make the comparison meaningless. The tool removes that variable.

### 2.2 `blinder_contact_sheet`

```ts
blinder_contact_sheet({
  items: (string | {object: string, label?: string, group?: string,
                    material?: MaterialOverride, transform?: Matrix16, variant?: {shape_key?: string, layers?: string[], checkpoint?: string}})[],
                                             // objects in the scene; `variant.checkpoint` renders that checkpoint's state (restored in memory, scene untouched afterwards) (**[r1]** not run: `blinder_checkpoint_restore` exists (worker method map in mcp.py), but restoring and then returning to the later state is not checked; the safe design renders variants from duplicated objects, so `variant.checkpoint` stays out of v1)
  views?: View[],                            // default [{preset:"front"},{preset:"three_quarter"},{preset:"side"}]
  layout?: {mode?: "grid"|"rows_by_item"|"cols_by_item"|"rows_by_view", columns?: number, cell_px?: [number, number] /* default [768,768] */,
            gap_px?: number, margin_px?: number, background?: string|[number,number,number]},
  framing?: {scale?: "common"|"fit_each"|"fixed_m", fixed_m?: number,    // "common": one scale for all, so size differences are visible (default)
            pivot?: "bbox_center"|"origin"|"base_center"|"com", fov_deg?: number, ortho?: boolean, margin?: number /* default 0.08 */},
  shading?: {mode?: "clay"|"matcap"|"material"|"normal"|"flat"|"wire"|"clay_wire"|"curvature"|"thickness"|"heatmap"|"id",
             matcap?: string /* built-in name or image path */, clay_color?: [number,number,number],
             wire?: {width_px?: number, color?: [number,number,number], opacity?: number, hidden_line?: boolean},
             heatmap?: {field: string, colormap?: "turbo"|"viridis"|"diverging", range?: [number, number]}},
  light?: {rig?: "studio_3pt"|"flat_ambient"|"hdri_neutral"|{hdri: string, rotation_deg?: number}, exposure?: number, shadow?: boolean},
  crops?: {region: Region, camera?: string, pad?: number, res?: number, label?: string}[],   // extra hi-res crops (auto-framed on the region)
  labels?: {show?: boolean, template?: string /* "{label} | {tris} tris | {vol_cm3} cm3" */, font_px?: number, per_cell?: boolean},
  annotate?: ("scale_bar"|"axes"|"bbox_size"|"stats")[],
  engine?: "default"|"workbench"|"eevee"|"cycles",   // default: whatever blinder_render_view defaults to
  samples?: number,                          // engine samples; default fixed per engine so results are repeatable
  output?: {path?: string, format?: "png"|"jpg", per_cell_files?: boolean, dpi?: number},
  dry_run?: boolean,                         // returns the resolved camera/light plan and the cell layout with no render
  seed?: number, timeout_s?: number, request_id?: string
})
```
`View` = `{preset: "front"|"back"|"left"|"right"|"top"|"bottom"|"three_quarter"|"three_quarter_back"|"low_angle"|"hero"} | {camera: string} | {azimuth_deg: number, elevation_deg: number, distance?: Length|"auto"} | {look_at: Point, from: Point}`. A named `camera` is used as-is (so the sheet can match a reference view from tool 3).

Identical setup is enforced, not hoped for: one camera per view, built once from the **union** bbox of all items (`scale:"common"`), one light rig, one material (unless an item overrides, in which case the label shows it), one color transform, one sample count, one seed. The resolved setup is returned (`setup`) and hashed.

### 2.3 Turntables **[r1]: no new tool**


**[r1]** `blinder_turntable` is dropped. Blinder already has `blinder_render_turntable` (mcp.py:927, frames around an object) and `blinder_render_video` (mcp.py:961, mp4/mov/apng through the linked movie writer, scripts/modules/blinder/movie.py). Building a third would be the duplicate this spec exists to prevent. What is genuinely new is only (a) several objects side by side with labels and (b) lock_light and sheet strips. Those become additive params on the existing tools, proposed below, and the multi-object case is `blinder_contact_sheet` with `views: {turntable: {frames, sweep_deg}}`. **[r2]** Mike confirmed: `blinder_turntable` is dropped. The block below is kept only as the proposed parameter set for that extension; the tool name in it is not registered.

```ts
blinder_turntable({
  object?: string, items?: (string|{object: string, label?: string})[],   // items => one turntable per item, side-by-side, same framing
  frames?: number,                           // default 36
  axis?: "z"|"y"|Vec3, start_deg?: number, sweep_deg?: number /* default 360 */, elevation_deg?: number /* default 15 */,
  rotate?: "camera"|"object",                // default camera (lights follow the object by default: `lock_light:"object"`; "world" keeps light fixed)
  framing?: …, shading?: …, light?: …, layout?: {cell_px?: [number,number]},   // as in contact_sheet
  output?: {dir?: string, frames?: boolean /* default true */, sheet?: boolean /* every k-th frame as a strip */, sheet_every?: number,
            video?: {format: "mp4"|"mov"|"apng" /* [r2] webm and gif are out of v1 */, fps?: number /* default 24 */, crf?: number}},
  dry_run?: boolean, timeout_s?: number, request_id?: string
})
```
**[r1]** Frames are always written. Video goes through Blinder's own linked movie writer (`movie.py`, `blinder_render_video`): **mp4, mov, apng**. It does not need ffmpeg on PATH: tests/blinder/ffmpeg_encode_test.py checks that the package carries FFmpeg linkage rather than a host binary. **webm and gif are not offered today** (the movie enum lacks them; Blender's imbuf has an FFMPEG_WEBM container, source/blender/imbuf/movie/MOV_enums.hh:26, but whether the FFmpeg that Blinder links includes libvpx is **not checked**). **[r2]** Mike confirmed webm and gif stay out of v1. SteamBox has `/usr/bin/ffmpeg` n9.1 with libx264, h264/hevc/av1_nvenc, libvpx/vp9 and gif, but Blinder will not use a host ffmpeg in v1. So `webm` is out of v1; `gif` would be new numpy-plus-LZW code and is also out of v1. `ENCODER_MISSING` is therefore not a warning in this spec; it is a hard `INVALID_PARAM` naming the supported formats.

### 2.4 Returns
Both return the common envelope with:
```ts
{
  paths: {sheet?: string, cells?: {item: number, view: number, path: string}[], crops?: string[],
          frames_dir?: string, video?: string},
  size_px: [number, number],
  setup: {cameras: {view: number, matrix: number[16], fov_deg: number, ortho: boolean}[], scale_m_per_px: number[],
          light_hash: string, material_hash: string, engine: string, samples: number, setup_hash: string},
  items: {object: string, label: string, tris: number, volume_m3?: number, bbox: Box}[],
  stats: {render_ms: number, cells: number, peak_mem_mb: number, empty_cells: number /* item not visible */, clipped_cells: number}
}
```
Pixel contract: same inputs on one platform produce byte-identical PNGs (fixed samples, no random denoise seed drift; any denoiser is off by default). Across platforms, tests compare with tolerance, not bytes.

### 2.5 CPU and GPU
- Rendering goes through the existing `blinder_render_view` backend, so the engine choice and its GPU use are whatever Blender already does. Contact-sheet composition (grid, crops, labels, scale bar, onion strip) is numpy on CPU. Label text uses Blender's font module drawn into an image buffer; **[r1]** no Blinder code draws text today: render.py `_build_contact_sheet` (render.py:568-612) is an unlabeled numpy grid, there is no PIL, and package_release.py strips the font datafile. So the bundled numpy bitmap font is the plan, not the fallback.
- `clay`, `wire`, `matcap`, `normal`, `heatmap`, `id` modes: the sculpt spec already proposes adding heatmap/mask/diff modes to `render_view` "or implementing via vertex-color attributes + the existing renderer". Same rule here: modes are implemented once, in the render backend (override material per item through attributes), and used by sculpt verify, tool 1, tool 3, and tool 4. **[r1]** Checked: `render.py:37-40` already has `beauty, clay, face_orientation, uv_checker, wireframe, object_id` as material overrides (render.py:659-790, restored on exit). **Missing:** `matcap`, `normal`, heatmap and attribute-colour modes. The mode list is copied in seven places (cli.py:32, mcp.py:276/336/944/1009, production.py:166, render.py:37, plus report.py:26), so plan unit T1 centralizes it before any mode is added. Sculpt unit 17 (heatmap, mask renders) must call T1's attribute-colour mode, not add its own.
- No torch helper involvement. Heavy sheets queue behind other GPU jobs via the §10.6 lease when the engine is Cycles on GPU.
- Variant rendering (`variant.checkpoint`): restore the checkpoint, render, restore back. Checkpoints are memfile undo steps (sculpt §20); if round-tripping them in one call proves unsafe, the tool rejects `variant.checkpoint` with `UNSUPPORTED` and variants must be separate objects. Decide in the first PR with a test, not by assumption.
- Targets (unmeasured): 12 cells at 768 px, workbench, 1M-tri meshes: under 20 s. 36-frame turntable (through the existing render tools) at 768 px workbench: under 30 s. Cycles sheets scale with samples; the tool reports `render_ms` per cell.

### 2.6 Failure modes
| Code | When | Hint |
|---|---|---|
| `ITEM_NOT_FOUND` | object missing | closest names |
| `CAMERA_NOT_FOUND` | named camera missing | lists cameras |
| `EMPTY_CELL` (warning) | item hidden or outside frustum | cell is blank, labeled; names the cause |
| `CELL_TOO_LARGE` | cells x px exceed the image budget (default 64 Mpx total) | suggests fewer cells or per_cell_files |
| `HEATMAP_FIELD_MISSING` | field attribute not on an item | lists attributes; suggests tool 1 `write_fields` |
| `ENCODER_MISSING` (warning) | video without an encoder | frames written |
| `UNSUPPORTED` | see variant checkpoints | separate objects |
| `TIMEOUT` | over `timeout_s` | partial cells listed; reruns skip done cells when `output.dir` is the same |

### 2.7 Integration
- Tool 4 (sweep) renders one cell per result with `items` built from the imported meshes and the sweep's fixed setup, then assembles the ranking sheet.
- Tool 3 passes a calibrated reference `camera` as a `View` so a model view matches the photo.
- `shading.mode:"heatmap"` with a field from tool 1 or sculpt masks draws error or mask maps with the same setup.
- Sculpt `verify.renders` and `closeups` call the same backend; `crops` here is the general form of sculpt `closeups`. Sculpt delegates, it does not carry its own composition code.
- Rig (tool 8) uses `blinder_render_turntable` for pose reviews; groom tools are rendered with `engine` set to what they need.

### 2.8 Acceptance tests (`contact_sheet_test.py`)
- a. Sphere r=0.5 and sphere r=1.0 in `scale:"common"`: pixel width ratio of the silhouettes 2.0 within 2%. In `fit_each`: ratio 1.0 within 2%.
- b. Same object listed twice: the two cells are byte-identical (same setup).
- c. Two runs of the same request: identical PNG bytes and `setup_hash` (one platform).
- d. Layout: 7 items, `columns:4`: 2 rows, 1 empty slot, size_px equals the formula from cell_px, gap and margin exactly.
- e. Labels present: label region of each cell differs from the background (bitmap-font fallback tested explicitly by forcing it).
- f. `dry_run`: no files written, `setup` returned, scene unchanged (object count, mesh hashes).
- g. Turntable of a non-symmetric fixture, 36 frames: frame 0 and frame 36 (a 360-degree wrap) match within 1e-3 mean abs difference; frame 18 differs from frame 0.
- h. Heatmap mode with a known gradient field: pixel colors monotone in the field along a probe line.
- i. **[r2]** gif and webm are rejected with `INVALID_PARAM` naming mp4, mov, apng; mp4 and apng are written by Blinder's own movie writer.
- j. A hidden item: `EMPTY_CELL` warning with the cause `hidden`.

---

## 3. Tool 3: render-vs-reference compare

### 3.1 Purpose
Make "does it look like the reference" a set of numbers plus overlays: silhouette IoU, proportions, landmark error, per-region error, and an aligned overlay or onion-skin image. It is the check for any asset made from reference: a character against a concept sheet, a vehicle against a blueprint or photo, a creature against photographs, an environment prop against a screenshot.


**[r1] Existing pieces, do not rebuild:** `blinder_compare_images` (production.py:598), `blinder_render_view compare_to` (render.py:1208-1231, silhouette IoU), `blinder_reference` (register reference images, mcp.py:1927), `blinder_project_silhouette`, `blinder_extract_mask`, `blinder_calibrate_camera`, `blinder_fit_cameras`, `blinder_visual_hull`. `blinder_ref_compare` only adds what none of them has: proportions/landmarks/per-region error and the overlay/onion output, built by calling those tools' functions.

### 3.2 `blinder_ref_compare`

```ts
blinder_ref_compare({
  object: string | string[],                 // what to render; several objects = one scene composite
  reference: {image: string, mask?: string|{extract: object},      // mask path or blinder_extract_mask params; default: extract the foreground
              crop?: [number,number,number,number], flip_x?: boolean, name?: string},
  references?: {image: string, camera?: string, mask?: string, name?: string}[],   // additional views, each with its own camera
  align: {
    mode: "camera"|"fit"|"landmarks"|"manual",
    camera?: string,                         // "camera": use this calibrated camera as-is (blinder_calibrate_camera / blinder_fit_cameras)
    fit?: {dof?: ("position"|"rotation"|"focal"|"principal_point"|"scale")[],    // default position, rotation, focal; scale = object scale, off by default
           init?: "ortho_bbox"|"current_view"|{camera: string},
           objective?: "silhouette_dt"|"silhouette_iou"|"landmarks"|"both",       // default "silhouette_dt" (distance-transform chamfer, smooth, coarse-to-fine)
           region_weights?: {region: Region, weight: number}[],                   // downweight parts that differ on purpose (fur, accessories)
           max_iter?: number /* default 60 */, scales?: number[] /* pyramid, default [0.125,0.25,0.5,1] */, restarts?: number /* default 4 */},
    landmarks?: Landmark[], manual?: {matrix: number[16], fov_deg?: number, sensor_mm?: number}
  },
  landmarks?: {name: string, image_px: [number, number], mesh: Point /* anchor, vertex, raycast, landmark */, weight?: number}[],
  regions?: {name: string, region: Region, image_mask?: string}[],   // per-region error; image_mask gives that part in the reference, else derived (§3.4)
  proportions?: ProportionDef[],             // ratios the agent cares about
  metrics?: ("iou"|"boundary_f"|"chamfer_px"|"centroid"|"area_ratio"|"bbox_aspect"|"width_profile"|"landmarks"|"per_region"|"proportions"|"edge_corr")[],
                                             // default: iou, boundary_f, chamfer_px, area_ratio, bbox_aspect, width_profile
  boundary_tol_px?: number,                  // default 0.01 x image diagonal
  shading?: …,                               // as tool 2; default clay
  outputs?: ("overlay"|"onion"|"diff"|"edges"|"side_by_side"|"flicker"|"profile_plot"|"region_heatmap")[],
  onion?: {alpha?: number /* default 0.5 */, mode?: "blend"|"outline"|"difference"|"checker"|"swipe", swipe_pos?: number},
  output?: {dir?: string, format?: "png"|"jpg"|"gif", scale?: number},
  fail_if?: {expr: string}[],
  write_camera?: string,                     // store the fitted camera under this name (reuses tool: blinder_calibrate_camera naming)
  dry_run?: boolean, device?: …, threads?: number, seed?: number, timeout_s?: number, request_id?: string
})
```
`ProportionDef` = `{name: string, a: Measure, b: Measure, expect_ratio?: number, tolerance_pct?: number}` where `Measure` is a distance between two `Point`s, an extent of a `Region` along an image axis or object axis, or a silhouette width at a given fraction of height. The same `Measure` is evaluated on the **render** and on the **reference** (from landmarks, regions with `image_mask`, or silhouette profile), and the report gives both values and the relative error. `Landmark` is the `landmarks` element type above.

### 3.3 Returns

```ts
{
  camera: {name?: string, matrix: number[16], fov_deg: number, principal_point_px: [number,number],
           source: "given"|"fitted"|"landmarks"|"manual", fit?: {objective_before: number, objective_after: number, iterations: number, restarts_tried: number, converged: boolean, pose_ambiguity?: boolean}},
  silhouette: {iou: number, boundary_f: number, chamfer_px_mean: number, chamfer_px_p95: number, chamfer_rel_mean: number /* of image diag */,
               centroid_offset_px: [number, number], area_ratio: number /* render / reference */,
               bbox_aspect_render: number, bbox_aspect_ref: number, bbox_aspect_delta_pct: number,
               render_only_px: number, ref_only_px: number},
  width_profile?: {axis: "x"|"y"|"principal", samples: number, rel_error_mean: number, rel_error_max: number, at_max: number /* fraction along axis */,
                   render: number[], ref: number[]},        // widths normalized by the reference's height; lets the agent say "too lean at 40-60% of height"
  landmarks?: {name: string, error_px: number, error_rel: number, residual: [number,number]}[],
  proportions?: {name: string, render: number, reference: number, rel_error_pct: number, within_tol?: boolean}[],
  per_region?: {name: string, iou: number, area_ratio: number, boundary_chamfer_px: number, visible_frac: number, bias: {dx_px: number, dy_px: number}, signed_area_err_pct: number}[],
  edge_corr?: number,
  views?: {reference: string, camera: string, iou: number}[],         // for multi-view
  paths: {overlay?: string, onion?: string, diff?: string, edges?: string, side_by_side?: string, flicker?: string, profile_plot?: string, region_heatmap?: string}
}
```
Sign convention: `area_ratio` and `signed_area_err_pct` above 1 / positive mean the render is **larger** than the reference.

### 3.4 Method
1. **Render** the object with a flat silhouette pass (alpha) at the working resolution, plus a region ID pass (one color per `regions` entry, vertex-group driven) through the §2 backend. Z-buffered, so occluded parts do not count for their region.
2. **Reference mask:** `blinder_extract_mask` (existing, `photo_mask.extract_mask`) or a given mask; reference edges from a Sobel pass (numpy).
3. **Align:**
   - `camera`: no optimization.
   - `fit`: optimize camera dof against the objective. Silhouette objective: distance transforms of the reference mask (and of the render mask) so the loss is smooth; coarse-to-fine pyramid; derivative-free local search (a few restarts with perturbed initial poses) on the CPU reference. When two or more references with known relative geometry exist, delegate to `blinder_fit_cameras` rather than re-solving. Single-view silhouette fits are depth-ambiguous (scale vs distance); the result reports `pose_ambiguity:true` when two restarts reach similar loss with different distance, and the report states that scale-sensitive metrics are then relative.
   - `landmarks`: PnP from landmark correspondences (≥6) via DLT plus Gauss-Newton refinement; reprojection error is returned.
   - `manual`: given matrix.
4. **Per-region** metrics: a region's reference mask is the `image_mask` when given, else the reference silhouette clipped to the region's render dilated by `boundary_tol_px` (documented approximation; the report marks `ref_region:"derived"`). Region error is therefore reliable for outer boundary regions and **not** for interior regions without a given mask.
5. **Width profile:** widths of the mask along the principal axis (or image x/y), normalized by the reference height, 64 samples by default.
6. **Overlays:** `overlay` = render silhouette outline over the reference; `onion` = alpha blend, difference, checker, or swipe; `diff` = red render-only, blue reference-only; `region_heatmap` = per-region error color on the render.

### 3.5 CPU and GPU
- CPU reference: numpy for masks, distance transforms (separable two-pass exact EDT), Sobel, profiles, onion composition; Blender render for the render pass; PnP/DLT in numpy. The fit loop evaluates the render pass many times; to keep it cheap it **rasterizes the silhouette itself** at the pyramid resolution (numpy z-less coverage rasterizer on a decimated proxy of the object, at most 50k tris, capped by `proxy_tris`) and uses a real render only for the final numbers. The report states `fit_proxy:true` and the proxy-vs-render IoU gap, so a loose fit is visible.
- GPU: the same loss evaluated by a torch rasterizer in the helper (soft silhouette, differentiable) gives gradient-based fitting with more dof; it is optional, and its result is re-scored on the CPU path before it is returned. Shares the differentiable rasterizer with sculpt `fit_silhouette` (plan unit 19); one implementation.
- Targets (unmeasured): single-view fit, 4 restarts, 1M-tri object with a 50k proxy: under 20 s CPU; all metrics and overlays at 1024 px: under 3 s after alignment.

### 3.6 Failure modes
| Code | When | Hint |
|---|---|---|
| `REFERENCE_NOT_FOUND`, `MASK_EMPTY` | bad path or the extracted mask is empty | suggests a manual mask or a `blinder_extract_mask` prompt |
| `CAMERA_NOT_CALIBRATED` | `mode:"camera"` with an uncalibrated camera | calibrate first |
| `FIT_DIVERGED` | objective not decreasing | reports the best pose and `objective_after`; suggests landmarks or a better `init` |
| `POSE_AMBIGUOUS` (warning) | see §3.4 | add a second view or a landmark pair |
| `LANDMARKS_INSUFFICIENT` | fewer than 6 for PnP | suggests `fit` |
| `REGION_NOT_VISIBLE` (warning) | region has under 1% visible pixels | the per-region row is flagged, not computed |
| `ASPECT_MISMATCH` (warning) | reference and render image aspect differ | reports the crop or pad applied |
| `REFERENCE_NOT_ISOLATED` (warning) | mask touches 3+ image borders | likely a background or crop issue |

### 3.7 Integration
- Camera and mask tooling are the existing ones; this tool does not reimplement them. `blinder_fit_cameras` is called for multi-view; `write_camera` stores the result like `blinder_calibrate_camera` output.
- Sculpt: `verify.iou` and `fit_silhouette` use the same silhouette and IoU helpers. A sculpt loop is "`blinder_sculpt` then `blinder_ref_compare`" or the same IoU inside `verify`.
- Tool 1: `width_profile` and band energy together say whether a mesh is lean (profile) and where it is rough (bands).
- Tool 2: the sheet tool places a reference-camera view next to the reference with `side_by_side`.
- Tool 7 consumes the camera and the reference mask this tool produces.
- Tool 8 `pose from_image` uses `align` and `iou` as its refinement objective.

### 3.8 Acceptance tests (`ref_compare_test.py`)
- a. Synthetic: render a known mesh with camera C, use the render as the "reference". `mode:"camera"` with C: iou ≥ 0.999. `mode:"fit"` starting from a camera perturbed by 5 percent distance and 5 degrees: recovers to iou ≥ 0.98 and camera position error < 2% of the distance (relative to the objective's depth ambiguity).
- b. Sphere vs ellipsoid (0.5, 0.4) front view: iou equals the analytic value within 0.01; `area_ratio` equals the analytic area ratio within 1%.
- c. Narrower mesh (80% width): width_profile `rel_error_mean` ≈ 0.2 within 0.02; `signed_area_err_pct` negative (render smaller).
- d. Landmarks: 8 projected vertices with 0.5 px noise recover the camera: reprojection error mean < 1 px. With 4 landmarks: `LANDMARKS_INSUFFICIENT`.
- e. Proportion: two boxes of known dimensions, ratio 2.0: reported ratio 2.0 within 1%; `within_tol` honors `tolerance_pct`.
- f. Per-region: the left half of a symmetric mesh scaled 1.2 in x: that region's `area_ratio` > 1.1 and the other < 1.05.
- g. Overlay outputs are produced, have reference dimensions, and the `diff` image is all-black for identical inputs.
- h. `fail_if` on iou makes `ok:false`, `committed:false`.
- i. Determinism: same seed, same fit, same numbers on one platform.

---
## 4. Tool 4: generator sweep runner

### 4.1 Purpose
Run a grid (or sampled set) of seeds and parameters through **any** generator provider, one heavy GPU job at a time inside a VRAM budget, with resume, and have every result land with stats, a render, and a ranking. Today a sweep is a pile of one-off scripts. Applies to image-to-3D (Direct3D now, others later), but the runner knows nothing about 3D specifically beyond "a job produces a mesh file or an image"; the same runner can sweep a texture or image provider.

Host rule, binding on defaults: SteamBox is an i9-10900 with 31 GB RAM and an RTX 5070 with 12 GB. A full-load build froze it once. So: **one** heavy GPU job at a time (**[r1]** not enforced today: ProviderPool uses ThreadPoolExecutor(max_workers=2), providers.py:226; see §10.6), at most **4** CPU threads for everything Blinder-side, CPU work under `nice` (default 10), and a VRAM check before each launch.

### 4.2 Shape: a scheduler process plus Blinder-side collection
The provider protocol (sculpt §20) runs a subprocess per request with `request.json`, a progress file and a cancel event, and `status` imports finished Direct3D meshes once. The sweep uses exactly that, and does not add a daemon inside the Blinder worker:
- `start` writes a manifest, then launches a small **scheduler helper** (Python, standard library only, its own process, same launch pattern as the Direct3D provider; configured through a JSON like /etc/blinder/direct3d.json) that executes the job queue by calling the provider's `submit` one job at a time and polling `status`. The scheduler survives the agent's turn ending.
- **Collection** (import, stats, render, metrics) runs on the Blinder scene thread, **when the agent calls** `status` or `collect`, bounded per call (`max_collect`). A finished job that has not been collected stays on disk, no work is lost. This matches how Direct3D meshes are already imported on `status`, and avoids scene edits from a background thread.
- Whether the Blinder worker could safely collect on a timer **(not checked)**; not assumed. **[r1]** Still not checked: the worker code was not read for a timer hook. The plan does not need it: no tool here relies on timed collection (scratch objects are removed in a `finally` and sweeps hold their own state in files).

### 4.3 `blinder_sweep`

```ts
blinder_sweep({action:
  | {plan: SweepSpec}                        // validate, expand, estimate; creates nothing (always a dry run)
  | {start: SweepSpec & {resume_from?: string}}
  | {status: {sweep: string, wait_s?: number, collect?: boolean /* default true */, max_collect?: number /* default 4 */}}
  | {collect: {sweep: string, max?: number}}
  | {pause: {sweep: string}} | {resume: {sweep: string}}
  | {cancel: {sweep: string, keep_partial?: boolean}}
  | {rank: {sweep: string, score?: Score, top?: number, filter?: string, group_by?: string}}
  | {report: {sweep: string, sheet?: {top?: number, items_per_sheet?: number} & Partial<ContactSheetParams>, format?: "md"|"json"}}
  | {retry: {sweep: string, only?: "failed"|"oom"|"timeout"|string[] /* job ids */}}
  | {list: {}}
  , dry_run?: boolean, request_id?: string
})

type SweepSpec = {
  name: string,                              // becomes the directory name and sweep id (sanitized; unique, a suffix is added on clash)
  provider: string,                          // "direct3d_v3" or any provider id registered via the provider protocol
  inputs?: Record<string, string | string[]>,// provider inputs, e.g. {image: ["a.png","b.png"]}; hashed into the job id
  params: Record<string, Axis | JSONValue>,  // base provider params; an Axis varies that param
  seeds?: Axis<number> | number[],           // shorthand axis named "seed"
  design?: "grid"|"random"|"lhs"|"sobol"|"list",   // default grid
  samples?: number,                          // for random/lhs/sobol
  list?: Record<string, JSONValue>[],        // for design "list": explicit points
  constraints?: {expr: string}[],            // drop combos, e.g. "params.steps * params.resolution < 60000"
  limit?: {max_jobs?: number /* default 64, hard cap 500 */, max_wall_s?: number, max_gpu_s?: number, stop_after_failures?: number /* default 5 */},
  resources?: {gpu?: {device?: number, vram_budget_mb?: number /* default 10000 of 12 GB */, vram_estimate_mb?: number, lease?: boolean /* default true, §10.6 */},
               cpu_threads?: number /* default 4, hard max unless allow_more_threads */, nice?: number /* default 10 */,
               min_free_ram_mb?: number /* default 4000 */, cooldown_s?: number /* between GPU jobs, default 2 */},
  post?: PostStep[],                         // per result, run in order on collect (§4.4)
  render?: ContactSheetParams | false,       // per-result cell render config (shared setup for the whole sweep), default clay, 3 views, 512 px
  metrics?: MetricDef[],                     // extra metrics, see below
  score?: Score,                             // default ranking, may be overridden in rank
  retry?: {max?: number /* default 1 */, on?: ("oom"|"timeout"|"crash")[], backoff_s?: number},
  timeout_s?: number /* per job, default 1800 */,
  seed_policy?: "per_axis"|"derived",        // derived: job seed = hash(sweep seed, point) when no seeds axis
  keep?: "all"|"top_k"|"none" , keep_top?: number,    // delete failed/low-rank artifacts (meshes) after ranking; stats and JSONL are always kept
  output_dir?: string,                       // default <project>/blinder_out/sweeps/<name>
  notes?: string
}
type Axis<T=JSONValue> = {values: T[]} | {range: {from: number, to: number, step?: number, count?: number, scale?: "linear"|"log"}}
type PostStep = {tool: "mesh_stats", params?: …} | {tool: "mesh_repair", params: …} | {tool: "mesh_compare", params: {b: MeshRef, …}}
              | {tool: "ref_compare", params: {reference: …, align: …}} | {tool: "sculpt_measure", params: …}
type MetricDef = {name: string, from: string /* path into any post result: "mesh_stats.geometry.volume_m3" */, derive?: string /* expression */}
type Score = {mode: "weighted", terms: {metric: string, weight: number, norm?: "minmax"|"rank"|"target", target?: number, tolerance?: number, higher_is_better?: boolean}[]}
           | {mode: "lexicographic", keys: {metric: string, dir: "min"|"max"}[]}
           | {mode: "pareto", metrics: {metric: string, dir: "min"|"max"}[]}
           & {require?: {expr: string}[]}   // hard filters: "mesh_stats.topology.non_manifold_edges == 0"
```
Provider-specific parameters go under `params` unchanged; the runner does not interpret them except through `constraints` and templating `{"$sweep":"seed"}` in nested values. What Direct3D's real parameter names are (for example seed, guidance, steps, resolution) comes from the provider's own schema **(not checked here)**; `plan` validates the expanded points against it and reports `PARAM_UNKNOWN` with the provider's valid names.

### 4.4 Per-result pipeline
For each finished job, on collect:
1. **Import** the mesh through the provider's existing import path (the Direct3D import-on-status path, including its `stage_metrics` / `retain_metrics` hooks). Imported as `<sweep>_<job>`, hidden from the final scene unless kept.
2. **Stats:** `mesh_stats` default checks plus any `post` steps (a post `mesh_repair` runs with `output.mode:"new_object"`, so raw and repaired both exist; metrics come from the step named in `MetricDef.from`).
3. **Render:** one `contact_sheet` cell set per result with the sweep's fixed setup. All results are comparable because the camera/light setup is built once at the first collect (from the union bbox of the first N results, `setup_hash` stored and then frozen, so later results never change the framing).
4. **Record:** one JSONL line appended to `results.jsonl` (§4.5), one cell PNG, one stats JSON.
5. **Free:** delete the imported object if `keep` says so, free memory, then collect the next.

### 4.5 Files and resume
```
<output_dir>/
  sweep.json            # the SweepSpec as resolved, spec_hash, host info, created/finished times
  jobs.jsonl            # append-only job events: queued, started, finished, failed, collected (one JSON per line)
  results.jsonl         # one line per collected result: job id, point, seed, status, timings, vram_peak_mb, all metrics, score, paths
  jobs/<job_id>/        # request.json, provider output (mesh), stdout/stderr tail, stats.json, cell.png
  report.md, sheet_*.png
```
- **Job id** = first 12 hex of SHA-256(provider id, provider version or schema hash, canonical params, input file content hashes, seed). The same job in a new sweep is recognized.
- **Resume:** `resume_from` (or `resume` after `pause`) replays `jobs.jsonl`, skips jobs with a finished record whose output file still exists and hashes match, requeues the rest. A crash or reboot mid-job requeues that job; partial provider output is discarded.
- **Cross-sweep cache:** `cache:true` (default) reuses finished jobs from other sweeps with the same job id (symlinks or copies of outputs), so extending a grid costs only the new points.
- `jobs.jsonl` and `results.jsonl` are the log of record. No other state is needed to rebuild a report.

### 4.6 Scheduling
- One heavy GPU job at a time. The scheduler takes the **GPU lease** (§10.6) before each launch and releases it after the provider reports done; before launching it checks free VRAM (via the GPU's management tool. **[r2]** SteamBox has `nvidia-smi`: driver 620.85.02, 12,227 MiB, as reported to Mike's side; not run by me. Code fact: the only caller today is the Direct3D adapter, `_nvidia_vram_mib`, direct3d_v3.py:759-775, `nvidia-smi --query-gpu=memory.used`, 2 s timeout, `None` when absent. Copy that helper; `None` means skip the VRAM check and warn `VRAM_UNKNOWN`) against the job's `vram_estimate_mb` or the budget. If something else holds the GPU (another provider job, a Cycles render, the sculpt helper), the job waits (`queued_ms` in its record); it never launches into an occupied GPU. `lease:false` is allowed only when the caller says so explicitly.
- Provider OOM or crash is a recorded failed job with the provider's stderr tail. `retry.on` may retry with a lower-memory param set when the spec provides `fallback_params`; otherwise the job is marked failed and the sweep continues. `stop_after_failures` consecutive failures pauses the sweep (`state:"paused_failures"`).
- Ordering: `grid` and `list` run in spec order unless `order:"interleave_seeds"` is set (spreads seeds over points so an early cancel still covers each point). `random`, `lhs`, `sobol` are seeded and the point list is fixed at start and stored.
- CPU work (import, stats, renders, compare) uses `cpu_threads` (default 4) at `nice` and does not overlap with a GPU job's launch window by default (`overlap_cpu:false` for the first job, then allowed), so the box stays responsive. Memory guard: if free RAM drops under `min_free_ram_mb`, collection pauses and the scheduler holds new launches.

### 4.7 Returns

`status` and `start` return the envelope plus:
```ts
{
  sweep: string, state: "planned"|"running"|"paused"|"paused_failures"|"finished"|"cancelled"|"failed",
  counts: {total: number, queued: number, running: number, finished: number, collected: number, failed: number, cached: number},
  eta_s?: number, elapsed_s: number, gpu_busy_pct?: number,
  running?: {job: string, point: object, elapsed_s: number, progress?: number, vram_mb?: number},
  collected_now?: {job: string, metrics: Record<string, number>, score?: number, cell?: string}[],
  best?: {job: string, point: object, score: number, metrics: Record<string, number>}[],   // top 3
  failures?: {job: string, point: object, code: string, stderr_tail: string}[],
  paths: {dir: string, results_jsonl: string, jobs_jsonl: string, report?: string, sheets?: string[]},
  plan?: {points: number, estimated_gpu_s: number, estimated_disk_mb: number, vram_ok: boolean, warnings: Warning[]}
}
```
`rank` returns rows `{rank, job, point, score, metrics, flags: string[]}` with the normalization actually used (`norm_ranges`), so a score can be reproduced from `results.jsonl`. `report` returns the markdown path and sheets, each sheet being tool 2's output for the top results with labels "rank, seed, key params, score".

### 4.8 CPU and GPU
GPU belongs to the provider (Direct3D runs its own torch in its own venv); Blinder never loads torch for a sweep. The scheduler is CPU, standard-library Python. Blinder-side post steps use the CPU reference of tools 1, 2, 5. Optional GPU acceleration of post steps (sampled distance, nearest-point) goes through the sculpt/analysis torch helper, but never while a provider job holds the lease unless VRAM headroom allows and `resources.gpu.share_with_helper:true`.

### 4.9 Failure modes
| Code | When | Hint |
|---|---|---|
| `PROVIDER_NOT_FOUND` / `PROVIDER_UNCONFIGURED` | unknown id or missing config | lists providers; names the missing config key |
| `PARAM_UNKNOWN` / `PARAM_RANGE` | param not in the provider schema | valid names and ranges |
| `PLAN_TOO_LARGE` | more than `max_jobs` or the time estimate exceeds `max_wall_s` | shows the count and suggests `lhs` or fewer axes |
| `GPU_BUSY` | lease held and `queue:"fail_fast"` | holder and age |
| `VRAM_INSUFFICIENT` | free VRAM below the estimate | free MB, the estimate, a smaller-params suggestion |
| `JOB_FAILED` (per job) | provider error, OOM, crash | stderr tail; `retry` applied or not |
| `JOB_TIMEOUT` | over `timeout_s` | job cancelled through the provider's cancel event |
| `SPEC_MISMATCH` | `resume_from` with a different `spec_hash` | diff of the fields |
| `DISK_LOW` | estimated outputs exceed free disk minus 5 GB | lists the output dir's volume |
| `SCHEDULER_LOST` | scheduler process died | `resume` restarts it; finished jobs are kept |

### 4.10 Integration
- Provider protocol: `providers.submit/status/cancel`. A new generator is added by registering a provider, with no sweep code change. (Sculpt's torch helper uses the same protocol; same lease.)
- Tool 1 and 2: stats and renders per result. Tool 5: `post: mesh_repair` so ranking sees repaired quality, not raw. Tool 3: `post: ref_compare` ranks by silhouette IoU against the reference.
- Sculpt: `sculpt_measure` can be a post step, e.g. band energy in a region.
- `blinder_checkpoint_*`: not used (collected meshes are new objects).
- Scene IR (`.blinder.json`): stores the sweep id, directory and chosen job per kept object as an object property, so a project reload knows where an asset came from. The JSONL files are the log, not Scene IR.

### 4.11 Acceptance tests (`sweep_test.py`, driven with a **fake provider** `fake_gen` that writes a procedural mesh from the seed and params and can fail or sleep on demand; the real Direct3D sweep is a manual SteamBox run)
- a. `plan` of 3 x 4 x 2: 24 points, no files created, estimate returned; a `constraints` expression removes exactly the expected points; `PARAM_UNKNOWN` lists valid names.
- b. Run 12 jobs with GPU concurrency probe: the fake provider records start/end times; no two overlap (the lease).
- c. Resume: kill the scheduler after 5 jobs; `resume` finishes the other 7 and the 5 finished are not re-run (job event counts).
- d. Failure: a job that OOMs (fake) is recorded failed, the sweep continues, `stop_after_failures:2` with 2 consecutive failures pauses.
- e. Determinism: same spec, same fake provider output, same `results.jsonl` metrics and the same ranking; the frozen setup hash is identical across collects.
- f. Cache: a second sweep with a superset grid runs only the new jobs.
- g. Rank: weighted, lexicographic, and pareto fixtures against hand-computed expected order; `require` filters; ties break by job id.
- h. Thread/nice: during collect the process reports ≤ 4 worker threads and its nice value is ≥ the requested one (probe through `/proc` on Linux).
- i. `report` makes a sheet whose cell labels match the ranking.
- j. Manual (SteamBox, recorded in the PR): 6 Direct3D jobs, VRAM peak per job under 10 GB, no host stall, GPU never shared.

---

## 5. Tool 5: mesh cleanup and repair

### 5.1 Purpose
Take a mesh from a scan, photogrammetry, a CAD export, or an AI generator and make it usable downstream: floaters gone, manifold, watertight where it should be, no self-intersections, sane normals, a vertex count that fits the job, silhouette and features intact. Declarative pipeline with a before/after report. Works for any asset; nothing assumes an organic subject.

Overlap with sculpt: `blinder_sculpt_topology` has `fix`, `decimate`, and `voxel_remesh` actions, and sculpt has a `remove_floaters` op (sculpt §8.2, §21). **Decision: one implementation, here.** `blinder_mesh_repair` owns the algorithms. The sculpt actions call the same functions and add what only sculpt has: layer, mask, field transfer across epochs (sculpt §8.3). Sculpt's `remove_floaters` op is a thin region-aware wrapper. No second decimator or hole filler.

### 5.2 `blinder_mesh_repair`

```ts
blinder_mesh_repair({
  object: string,
  preset?: "auto"|"ai_generated"|"scan"|"cad_import"|"game_ready"|"print_ready"|"minimal",   // expands to a pipeline; explicit pipeline overrides
  pipeline?: RepairStep[],                   // ordered; each step reports its own before/after
  guards?: {max_hausdorff_m?: Length, max_hausdorff_rel?: number /* default 0.005 of bbox diag */,
            max_volume_change_pct?: number /* default 2 */, preserve?: ("uv"|"vertex_groups"|"shape_keys"|"colors"|"creases"|"materials"|"boundary"|"mask:<name>")[],
            keep_out?: Region, require_silhouette_iou?: {cameras: string[]|"canonical6", min: number} /* default 0.995 for decimate steps */},
  output?: {mode?: "in_place"|"new_object", name?: string},     // default in_place (checkpointed), see §10.4
  transfer?: {attributes?: boolean /* default true */, uv?: boolean, vertex_groups?: boolean, shape_keys?: boolean, masks?: boolean},   // when connectivity changes
  verify?: {stats?: boolean /* default true */, compare?: boolean /* default true */, renders?: ContactSheetParams, fail_if?: {expr: string}[]},
  dry_run?: boolean,                         // plan only: diagnose with tool 1, return the resolved pipeline, the predicted effect per step, and (optional) preview renders
  on_error?: "abort"|"skip_step", checkpoint?: boolean | string, seed?: number, device?: …, threads?: number, timeout_s?: number, request_id?: string
})

type RepairStep =
  | {op: "weld", merge_dist?: Length}                              // merge by distance; default 1e-6 x bbox diag
  | {op: "remove_degenerate", min_area_rel?: number, collapse_sliver_aspect?: number}
  | {op: "remove_floaters", mode?: "small"|"keep_largest"|"keep_n"|"not_touching_main", n?: number,
         max_faces_frac?: number, max_volume_frac?: number, max_gap_rel?: number, keep_regions?: Region[]}
  | {op: "remove_internal", method?: "ray_visibility"|"winding"|"voxel", samples?: number, margin?: Length}   // inner shells, internal faces, hidden cavities
  | {op: "fix_non_manifold", strategy?: "split_vertices"|"delete_faces"|"auto", max_iterations?: number}
  | {op: "fill_holes", max_edges?: number, max_perimeter?: Length, max_perimeter_rel?: number,
         method?: "flat"|"harmonic"|"curvature_aware", harmonic_order?: 1|2|3, preserve_boundary_density?: boolean,
         keep_open?: Region[]}                                      // leave deliberate openings (eye sockets, a pipe end)
  | {op: "fix_self_intersections", method?: "local_retriangulate"|"remove_and_fill"|"voxel_resolve", voxel?: Length}
  | {op: "fix_normals", method?: "orient_consistent"|"orient_outward"|"recompute"|"auto_smooth_from_angle", angle_deg?: number, flip_inward_parts?: boolean}
  | {op: "denoise", method?: "bilateral"|"taubin"|"frequency_split", strength?: number, scale?: Length, preserve_features_deg?: number, region?: Region}   // engraving/grain removal: see sculpt detail_smooth
  | {op: "decimate", target_tris?: number, ratio?: number, error_budget?: Length,
         weights?: {silhouette?: number, features?: number, curvature?: number, uv_seams?: number, boundary?: number, mask?: string},
         planar_merge_deg?: number, quality?: "fast"|"balanced"|"best"}
  | {op: "voxel_remesh", voxel: Length, adaptivity?: number, preserve_sharp_deg?: number, fix_poles?: boolean}   // optimize.remesh_voxel
  | {op: "quad_remesh", …RetopoParams}                              // delegates to tool 6; output is a new object
  | {op: "close_shell", thickness?: Length}                         // thicken an open surface into a closed solid
  | {op: "recenter", pivot?: "base_center"|"bbox_center"|"com"|"origin", apply_scale?: boolean, up?: "y"|"z"}
  | {op: "triangulate"|"quadify", …}
```

Presets expand to documented pipelines (shown in `dry_run` and in the tool description):
- `auto`: run tool 1, then `recommended.pipeline`.
- `ai_generated`: weld, remove_degenerate, remove_floaters(small), remove_internal(winding), fix_non_manifold(auto), fill_holes(≤ 16 edges, harmonic), fix_normals(orient_outward), denoise(frequency_split, only if tool 1 `bands` show surface-pattern energy: opt-in via `denoise_surface_patterns:true`), decimate to `target_tris` if given.
- `scan`: weld, floaters(small), fix_non_manifold, fill_holes(harmonic), fix_self_intersections(local), denoise(bilateral, light), decimate(error_budget).
- `cad_import`: weld, remove_degenerate, fix_normals(auto_smooth_from_angle), fill_holes(flat), optional triangulate. Sharp edges are preserved; no denoise.
- `game_ready`: cleanup steps, `decimate` with feature weights; handoff to tool 6 for retopo and UV (the preset only prepares the mesh).
- `print_ready`: manifold, closed, no self-intersections, no internal cavities, minimum thickness check (tool 1 `thickness` mode).
- `minimal`: weld, degenerate, normals.

### 5.3 Algorithms (CPU reference first)
- **floaters:** components from tool 1 (union-find). A shell is small when its face count is at most `max_faces_frac` (default 0.002) or its volume is at most `max_volume_frac` of the main volume (default 0.001). A small shell is a floater when its axis-aligned gap to main is 0 (touching or enclosed) or greater than `max_dist_rel` times the bounding-box diagonal (default 0.02). A small shell in that open gap stays. `keep_largest` drops every shell except the largest absolute volume. The main shell is never removed.
- **non-manifold:** edges with more than 2 faces: `split_vertices` duplicates the shared vertices per face fan so every edge has ≤ 2 faces (keeps all geometry); `delete_faces` removes the smallest faces on those edges; `auto` tries split then delete, and compares the result with `guards`. Non-manifold vertices (bow-ties) are split by fan.
- **holes:** boundary loops from tool 1. `flat` = ear-clipping or minimal-area triangulation; `harmonic` = fill, then solve a membrane/thin-plate (`harmonic_order` 1, 2) system on the new vertices with the boundary fixed, matrix-free CG in numpy; `curvature_aware` = harmonic with the boundary curvature as the initial guess. Boundary vertex density is matched when `preserve_boundary_density` (refines the fill to the neighbouring edge length). A hole larger than `max_perimeter` is left and reported.
- **self-intersections:** `local_retriangulate` finds intersecting triangle pairs, splits along the intersection curves, removes the inner side (by winding number), and re-stitches; `remove_and_fill` deletes faces involved and fills with harmonic; `voxel_resolve` voxel-remeshes at the given voxel size (global, loses fine detail), all measured with the guards. Exact-mode detection depends on tool 1 test 1.7-g.
- **normals:** consistent orientation by flood fill over face adjacency, global sign by signed volume, per-part sign by ray parity or winding number sampled on the part; non-closed parts use the majority of outward ray tests and report `confidence`.
- **decimate:** CPU reference is Blender's native quadric collapse (in-process decimate on a copy; **[r1]** available: Decimate modifier via `optimize._apply_decimate_modifier`, optimize.py:211-236, modes COLLAPSE/UNSUBDIVIDE/DISSOLVE (optimize.py:40), RNA fields `vertex_group`, `vertex_group_factor`, `use_symmetry`, `use_collapse_triangulate` in rna_modifier.cc:3405-3427, implementation MOD_decimate.cc, test tests/blinder/optimize_test.py. It runs in the worker with no UI context. Weights enter as one vertex group, so the step writes a temporary group), with vertex weights from the step's `weights`: silhouette edges (from N canonical views), sharp/crease edges, a curvature mask, UV seams, the boundary; `planar_merge_deg` pre-merges coplanar regions. After the step the tool measures Hausdorff and silhouette IoU through tool 1 and **retries** with a higher target by bisection (up to 4 times) if `error_budget` or `guards` fail. If the native decimator is unavailable the fallback is a numpy QEM edge collapse (slow: fixture sizes only, up to about 200k tris, marked `method:"numpy_qem"` in the report); larger meshes then return `DEPENDENCY_MISSING` with a hint to use `voxel_remesh` plus `quad_remesh`.
- **voxel remesh:** `optimize.remesh_voxel` (OpenVDB) exists; the step adds attribute transfer and guards. **Quad remesh** delegates to tool 6 (QuadriFlow via `blinder_remesh`).
- **internal geometry:** `ray_visibility` drops faces never seen from N directions on a sphere of cameras (`samples` default 64 directions; z-buffered rasterizer on CPU proxy or BVH ray casts); `winding` keeps faces on the outer boundary of the generalized winding number field.
- **denoise** is the same kernel as sculpt `detail_smooth` (frequency split) plus bilateral and Taubin; do not implement twice.

### 5.4 Returns
```ts
{
  committed: boolean, object: string, epoch_before: number, epoch_after: number, new_object?: string,
  pipeline: {resolved: RepairStep[], source: "given"|"preset"|"auto"},
  steps: {index: number, op: string, elapsed_ms: number, changed: boolean,
          before: Partial<MeshReport>, after: Partial<MeshReport>,        // only the fields the step touches
          counts: {verts_removed?: number, faces_removed?: number, faces_added?: number, floaters_removed?: number, holes_filled?: number,
                   non_manifold_fixed?: number, intersections_fixed?: number, normals_flipped?: number},
          method?: string, warnings?: Warning[]}[],
  stats: {before: MeshReport, after: MeshReport, verdict_before: string, verdict_after: string},
  compare: {hausdorff_m: number, hausdorff_rel: number, volume_delta_pct: number, silhouette_iou_min?: number, per_step_hausdorff_m: number[]},
  transfer?: {attributes: {name: string, max_err: number}[], uv: {max_err_m: number, seams_preserved: boolean}},
  guards: {tripped: {guard: string, step: number, detail: string, action: "retried"|"aborted"|"reported"}[]},
  renders?: …                                // before/after contact sheet with defect-highlighting heatmap
}
```

### 5.5 Failure modes
| Code | When | Hint |
|---|---|---|
| `NOT_REPAIRABLE` | after the pipeline the verdict is still `broken` | which defect remained; suggests `voxel_remesh` |
| `GUARD_ABORT` | Hausdorff or volume guard exceeded and no retry possible | step index; the measured numbers; relax or choose a gentler step |
| `HOLE_TOO_LARGE` (warning) | exceeds `max_perimeter` | listed with centroid and perimeter |
| `SELF_INTERSECTION_REMAINS` | local fix incomplete | suggests `voxel_resolve` |
| `SILHOUETTE_DEGRADED` | IoU below the guard after decimate | automatic retry with a higher target; final failure reports the best ratio found |
| `DEPENDENCY_MISSING` | native op not available | see §5.3 |
| `TOPOLOGY_TRANSFER_ERROR` | UV or attribute transfer exceeds tolerance | lists attributes; `output.mode:"new_object"` keeps the original |
| `EPOCH_CHANGED` | object edited between `dry_run` and apply | rerun |

Atomic: if a step aborts, the object is untouched (checkpoint restore) unless `on_error:"skip_step"`.

### 5.6 Integration
- Tool 1 is both the diagnosis and the verification; `recommended` closes the loop.
- Tool 4 uses it as a `post` step so ranking sees post-repair numbers.
- Tool 6 is the next stage: `quad_remesh` and `game_ready` hand over to it.
- Sculpt: `sculpt_topology.fix/decimate/voxel_remesh` and `remove_floaters` call these functions and add layer transfer. Sculpt `ai_mesh_cleanup` built-in recipe (sculpt §14.6) becomes `preset:"ai_generated"`.
- `blinder_edit_mesh` stays for manual vertex/edge edits; `blinder_remesh` stays the QuadriFlow front door (replaces the datablock; this tool never calls it on the user's object directly, only via tool 6 on a copy).
- Shape keys, UVs, and vertex groups: kept if connectivity is unchanged (`weld` with no merges, `fix_normals`, `denoise`); otherwise transferred by closest point (sculpt §8.3 method), with error reported. Shape keys on a mesh that gets decimated are transferred as deltas with their max error; if above tolerance the step refuses unless `transfer.shape_keys:false`.

### 5.7 Acceptance tests (`mesh_repair_test.py`; fixtures generated procedurally)
- a. Sphere plus 40 random small floaters (each under 0.05% volume): after `remove_floaters(small)` parts = 1; the main part's vertex positions are bit-identical; a large second part is kept.
- b. Cube with an edge shared by 3 faces: `fix_non_manifold auto` gives non_manifold_edges 0 and keeps all faces under `split_vertices` (face count unchanged).
- c. Sphere with 12 holes of 4–30 edges: all filled with `harmonic`; Hausdorff to the analytic sphere < 0.1% of the radius for holes up to 30 edges; `keep_open` leaves its hole.
- d. Two boxes overlapping: `local_retriangulate` gives self_intersection pairs 0 and a volume within 0.5% of the analytic union.
- e. Cube with all faces inverted plus one part flipped: `orient_outward` gives inward_fraction < 0.001.
- f. Decimate a 500k-tri sphere to 20k: Hausdorff < 0.1% of the diagonal; a cube with beveled edges keeps its 8 corner and 12 edge bevels (feature weights) at 2% of tris.
- g. `error_budget` forces a retry: a budget impossible at the first target produces a higher final tris and a `retried` guard record.
- h. UV preservation: a mesh with UVs and a vertex group, `weld` with no merges: UV and group arrays unchanged; with decimate: UV seams preserved when `weights.uv_seams` > 0, max UV transfer error reported.
- i. `dry_run` changes nothing (mesh hash) and returns a resolved pipeline and predicted counts; `preset:"auto"` equals the `recommended` from tool 1.
- j. Idempotence: running the same pipeline on its own output changes nothing (counts 0 for destructive steps).
- k. Atomic failure: a step forced to exceed `guards` leaves the object hash unchanged.
- l. A 4M-triangle AI-style mesh (procedural noisy shell with floaters and holes) runs `ai_generated` within the target below on SteamBox (manual, recorded): under 90 s for all steps except decimate, decimate to 200k under 60 s.

---
## 6. Tool 6: retopo and UVs for downstream use

### 6.1 Purpose
Turn a dense or messy surface into a mesh fit for a job, with UVs and baked detail, in one declarative call. The job is chosen by preset: groom base, deformation and rigging, game LODs, hard surface, or a generic quad mesh. Works from any source mesh (sculpt, scan, generator output after tool 5).

Existing pieces: `blinder_remesh` (QuadriFlow; replaces the mesh datablock and does not keep UVs or shape keys, sculpt §20), `optimize.remesh_voxel`, `blinder_sculpt_transfer` (bake, project_detail, layer/field transfer, sculpt §9). This tool orchestrates them: it never replaces the source, always writes a **new object**, and adds guide preparation, quality metrics, UV, and LOD chains.

### 6.2 `blinder_retopo`

```ts
blinder_retopo({
  source: string,                            // object to retopologize; never modified
  preset?: "generic_quad"|"groom_base"|"deformation"|"game_lod"|"hard_surface"|"sculpt_base",   // see §6.4
  method?: "quadriflow"|"voxel_quad"|"decimate_tri"|"learned",   // default quadriflow; "learned" is the §6.6 hook
  target?: {faces?: number, edge_length?: Length, ratio?: number, tris?: number},     // exactly one
  density?: {adaptive?: number /* 0..1 curvature adaptivity; QuadriFlow adaptive scale */,
             regions?: {region: Region, scale: number /* >1 denser */}[],              // see §6.3: not in the first slice
             min_edge?: Length, max_edge?: Length},
  flow?: {guides?: (Polyline | {edge_loop: number[]} | {feature: "ridges"|"valleys"|"creases"|"boundaries"|"all", threshold?: number})[],
          align_to?: "principal_curvature"|"axis"|"none", axis?: Vec3,
          symmetry?: Symmetry,               // sculpt §3.2
          preserve?: ("boundary"|"sharp"|"uv_seams"|"material_boundaries"|"mask:<name>")[],
          sharp_deg?: number /* default 40 */, pole_policy?: "any"|"avoid_in_regions", pole_avoid?: Region[]},
  prep?: {repair?: RepairStep[] | boolean /* default true: weld, degenerate edges under 0.0001 m, floaters, non-manifold, holes, normals on a COPY */, presmooth?: {iterations: number}, presimplify_tris?: number},
  project?: {to_source: boolean /* default true */, iterations?: number, keep_sharp?: boolean},   // snap onto the source after remesh
  uv?: UVParams | false,                     // §6.5, runs after the remesh
  bake?: {maps: ("normal_tangent"|"displacement"|"ao"|"curvature"|"cavity"|"thickness"|"position"|"id"|"color")[], resolution: number|[number,number],
          cage?: {extrusion: Length, max_ray_distance: Length}, samples?: number, margin_px?: number,
          output_dir: string, format?: "png"|"exr"|"tiff", normal_green?: "+y"|"-y"} | false,    // delegates to blinder_sculpt_transfer bake
  lods?: {count: number, tris: number[] | {ratio: number}, method?: "decimate"|"retopo"|"mixed", error_budget_m?: Length[], share_uv?: boolean,
          screen_px?: number[] /* switch distances for the game */, bake_each?: boolean},
  transfer?: {vertex_groups?: boolean, masks?: boolean, shape_keys?: boolean, vertex_colors?: boolean, materials?: boolean, anchors?: boolean},
  output?: {name?: string, collection?: string, hide_source?: boolean /* default false */},
  verify?: {metrics?: ("quad_quality"|"hausdorff"|"silhouette_iou"|"flow_alignment"|"poles"|"uv"|"bake_error")[],
            iou?: {cameras: string[]|"canonical6", min?: number}, renders?: ContactSheetParams, fail_if?: {expr: string}[]},
  dry_run?: boolean,                         // prepares the copy, reports quality on a cheap run (target/4) and the plan; creates no objects
  seed?: number, device?: …, threads?: number /* default 4 */, timeout_s?: number, request_id?: string
})
```

### 6.3 Method and honest limits
1. **Prep on a copy:** default weld, remove_degenerate (edges shorter than 0.0003 m), floaters, non-manifold, and holes. Dissolving those edges opens the surface, so remove_degenerate, fix_non_manifold, and fill_holes run again, then normals. QuadriFlow still rejects edges shorter than 0.0001 m. The source object is untouched. A cancelled remesh is `QUADRIFLOW_REJECTED`. `DEPENDENCY_MISSING` is only a build without `object.quadriflow_remesh`.
2. **Guides** are converted to what the backend can honor. QuadriFlow honors **sharp/crease edges, boundaries, symmetry, a face-count target, and adaptivity** (the Blender integration exposes these). **[r1]** Checked: it does **not** take a per-vertex size field or orientation field. The C API struct `QuadriflowRemeshData` (intern/quadriflow/quadriflow_capi.hpp) has only verts, faces, target_faces, preserve_sharp, preserve_boundary, adaptive_scale, minimum_cost_flow, aggresive_sat, rng_seed. `density.regions` and `flow.align_to` would need C++ changes in extern/quadriflow and the capi. **[r2]** Mike approved the C++ changes for per-region density in v1 (plan unit T9b, before T10). `flow.align_to` stays out of v1. Therefore in the first slice:
   - `flow.guides` polylines and `feature` ridges become temporary sharp/crease edges on the prep copy, so QuadriFlow aligns loops to them; they are removed from the result unless `preserve:["sharp"]`.
   - `density.adaptive` maps to QuadriFlow's curvature adaptivity.
   - `density.regions` (per-region density scale) and `flow.align_to` field control need a size/orientation field input. **[r2]** `density.regions` is supported in v1 through a per-vertex density passed to QuadriFlow: a float attribute or vertex group on the prep copy, read by `blinder_remesh` and handed through the operator, `BLK_mesh_remesh_quadriflow` and the C API into QuadriFlow's per-vertex `rho` (plan T9b). Values are relative density scales (1 = default, above 1 = smaller quads). `flow.align_to` still returns `UNSUPPORTED_IN_V1` with a hint. In the lite preset (QuadriFlow off) the call returns `DEPENDENCY_MISSING`.
3. **Projection:** after remesh, project vertices to the source (closest point, BVH) with a few relaxation iterations to recover detail QuadriFlow smoothed; `keep_sharp` pins feature edges.
4. **Quality:** metrics are computed on the result and returned (below). If the quad fraction or pole count misses the preset's gate, the tool retries once with adjusted target and adaptivity before failing.
5. **LODs:** each LOD derives from the **source**, not from the previous LOD, to avoid drift (`method:"decimate"` uses tool 5's weighted decimation with the UV seam weight so seams persist; "retopo" reruns QuadriFlow; "mixed" retopos LOD0 and decimates the rest). `share_uv` keeps one UV layout across LODs (decimation with seam preservation; retopo LODs use projected UV transfer instead).
6. **Bake:** delegated to `blinder_sculpt_transfer bake` with a cage from `cage`; the tool defaults the cage extrusion to 1% of the bbox diagonal and the ray distance to 2%, and it verifies the bake by a render-compare of the low-poly with its maps against the source (tool 2 sheet, tool 1 silhouette IoU).

### 6.4 Presets (starting points; each field can be overridden)
| Preset | Targets | Settings |
|---|---|---|
| `generic_quad` | face target given | adaptivity 0.3, sharp 40 degrees, symmetry auto, projection on, UV off |
| `groom_base` | even, regular quads (edge length near the groom's root spacing), few poles, no tiny faces | adaptivity 0.0 to 0.2, pole_policy avoid, symmetry auto, UV on with texel-density-uniform islands, minimal seams (a single large island per body part), no baked normal map by default. The base mesh carries groom roots; surface revision rules are in §6.7 |
| `deformation` | clean quads with supporting loops at joints | needs region density at joints, so **v1 delivers the quad mesh + joint loops by adding `flow.guides` rings from the armature's joint positions (tool 8) as creases**; **[r2]** higher density per joint region uses `density.regions` (T9b) |
| `game_lod` | tri budgets per LOD, shared UV, baked normal | `lods` required, bake normal_tangent + ao at 2k or 4k, `share_uv` true, `error_budget_m` per LOD, tris counted after triangulation |
| `hard_surface` | planar faces large, sharp edges exact | `preserve:["sharp"]`, sharp_deg 30, adaptivity 0.8, projection `keep_sharp`, result checked for max edge deviation; fallback `decimate_tri` with planar merge when QuadriFlow bends flat panels; **expect to hand-fix some cases** (reported in `warnings`) |
| `sculpt_base` | even topology for further sculpting | adaptivity 0.2, symmetry on, poles away from high-detail regions |

### 6.5 `blinder_uv_pipeline` **[r1]** (was `blinder_uv`)


**[r1]** `blinder_uv` already exists (mcp.py:1200) with actions that run headless today (api.py:1427-1681: pack_islands, smart_project, unwrap, lightmap layers, texel-density and gutter checks; tests uv_layout_test.py, uv_layers_test.py, dense_uv_repair_test.py, atlas_gutter_test.py). This section is therefore a **declarative pipeline** (seams, unwrap, scale to texel density, pack, verify) that calls those actions. It adds no second set of UV primitives. Every `blinder_uv(` in the schema below reads as `blinder_uv_pipeline(`.

```ts
blinder_uv_pipeline({
  object: string,
  seams?: {strategy?: "auto"|"from_edges"|"from_parts"|"angle"|"curvature"|"projection",
           angle_deg?: number /* default 66 */, edges?: number[], parts?: Region[],
           seam_hidden_bias?: number /* 0..1: prefer seams in low-visibility, crease or symmetry-plane places */,
           projection?: {kind: "box"|"planar"|"cylinder"|"sphere", axis?: Vec3, region?: Region}[],   // environments, hard surface, trim sheets
           keep_existing?: boolean},
  unwrap?: {method?: "angle_based"|"conformal"|"minimum_stretch", fill_holes?: boolean, iterations?: number},
  scale?: {mode?: "texel_density"|"uniform"|"relative", texel_per_m?: number, resolution?: number|[number,number],
           weights?: {region: Region, factor: number}[] /* e.g. face 2x, back 0.5x */, match_to?: string /* another object's density */},
  pack?: {margin_px?: number /* default 4 at resolution */, padding_px?: number, rotate?: boolean | 90, method?: "shape_aware"|"bounding_box",
          tiles?: number | {udim: number[]}, mirror_overlap?: boolean /* overlap mirrored islands for symmetric assets */, to_bounds?: boolean},
  layer?: string,                            // UV map name, default "UVMap"; existing maps are kept
  verify?: {max_stretch?: number, min_coverage?: number, max_density_variation?: number, renders?: ("checker"|"stretch"|"islands"|"density")[]},
  dry_run?: boolean, request_id?: string, timeout_s?: number
})
```
CPU implementation: seam finding and island construction in bmesh and numpy; unwrap and packing through Blender's UV code (angle-based or conformal solvers, island packing) **[r1]** the existing `blinder_uv` ops run inside the worker with a scoped selection and no window override (api.py `_scoped_selection`, 1427-1681) and are in the Linux CI suite. The `method` choices of `unwrap` (conformal vs angle) are **not checked** (api.py:1530 not read to the end); the bmesh conformal solver is plan B only if `unwrap` lacks it. Texel-density normalization is numpy: per-island scale factor so mean(texels/m) hits target, then pack; if the packed result cannot fit the target density, report the achieved density and the shortfall. No GPU.

### 6.6 Learned-retopology hook (future)
A `method:"learned"` slot, not implemented in v1. Contract so a later model drops in without touching callers: the helper process (same provider protocol, own venv) receives `{mesh: path, target, density_fields?, flow_fields?, guides?, seed}` and returns `{mesh: path, quality: QuadQuality, model: {name, version, hash}}`. Blinder then runs the same projection, quality gate, transfer, UV, and bake steps as for QuadriFlow, so a learned result is judged by the same metrics (§6.8). Until a model is registered, `method:"learned"` returns `DEPENDENCY_MISSING`. Where the model gets its `density_fields` and `flow_fields` (curvature and guide fields from this tool) is exactly the gap QuadriFlow leaves, so a learned backend would also unlock `density.regions`.  This spec fixes only the interface, not the model.

### 6.7 Returns

```ts
{
  committed: boolean, source: string, objects: {name: string, role: "lod0"|"lod1"|…|"base", tris: number, quads: number}[],
  method_used: string, retried: boolean,
  quad_quality: {quad_frac: number, tri_count: number, ngon_count: number, poles_3: number, poles_5plus: number, poles_per_1k_faces: number,
                 min_angle_deg_p1: number, max_angle_deg_p99: number, aspect_p95: number, edge_length_cv: number,
                 flow_align_deg_mean?: number /* edge direction vs principal curvature */, symmetry_error_m?: number},
  fidelity: {hausdorff_m: number, hausdorff_rel: number, normal_dev_deg_p95: number, volume_delta_pct: number, silhouette_iou_min?: number},
  uv?: {maps: string[], islands: number, coverage: number, overlap_area_frac: number, stretch: {mean: number, p95: number},
        texel_density: {target?: number, mean: number, p5: number, p95: number, cv: number}, seam_length_m: number, out_of_range: number},
  bake?: {maps: {name: string, path: string, w: number, h: number}[], error: {normal_deg_mean: number, depth_mean_m: number}, margin_px: number},
  lods?: {name: string, tris: number, hausdorff_m: number, screen_px?: number}[],
  transfer?: {…}, renders?: {…}
}
```
Surface revision: the result object gets `surface_revision` (a hash of positions and connectivity) as groom and sculpt already expect (sculpt §15). A new object has a new revision by construction.

### 6.8 CPU and GPU
CPU reference: QuadriFlow (C++, in process via `blinder_remesh` machinery), mathutils BVH for projection, bmesh/numpy for metrics, Blender bake path for maps. GPU: none for the remesh. The torch helper may accelerate projection and metrics at 4M+ source tris (nearest-point queries), within §10.6 tolerance. Targets (unmeasured): QuadriFlow on a 1M-tri prep copy to 20k faces: a minute or two on 4 threads is the guess to verify, not a promise; projection of 20k verts onto 4M tris: under 5 s CPU.

### 6.9 Failure modes
| Code | When | Hint |
|---|---|---|
| `SOURCE_NOT_CLEAN` | prep could not produce a closed manifold | the defect from tool 1; run tool 5 with stronger steps |
| `QUADRIFLOW_FAILED` | solver failed or timed out | retry with a lower target or `presimplify_tris` |
| `QUALITY_GATE` | quad fraction, pole count, or Hausdorff fails the preset | reports the numbers and the retry made |
| `UNSUPPORTED_IN_V1` | `flow.align_to` **[r2]** (`density.regions` is supported) | §6.3; workaround |
| `UV_UNWRAP_FAILED` | solver failure on an island | the island id and faces; suggests more seams |
| `TEXEL_DENSITY_UNREACHABLE` (warning) | does not fit the atlas | achieved density |
| `BAKE_ERROR_HIGH` (warning) | cage too small or rays miss | the worst region; suggests a bigger cage |
| `DEPENDENCY_MISSING` | `method:"learned"` with no model | §6.6 |

### 6.10 Integration
- Source from tool 5 (clean) or from sculpt output; the new object is the target for `blinder_sculpt_transfer bake` and `project_detail`, and sculpt layers can be transferred onto it (sculpt §8.3) with the same epoch rules.
- `blinder_remesh` stays the raw QuadriFlow tool; this tool wraps it without calling it on the user's object.
- Groom: groom tools root on the result and re-root on a `surface_revision` change; the `groom_base` preset prepares exactly that mesh, and `blinder_ref_maps` (tool 7) samples into its UVs.
- Rig: `deformation` uses tool 8 joint positions as guide rings; tool 8 binds to the result.
- Tool 1 verifies, tool 2 renders before/after, tool 4 can sweep retopo parameters through a CPU-only provider, so no GPU lease is taken.
- `blinder_shape_key`: shape keys transfer as deltas; same tolerance rule as tool 5.

### 6.11 Acceptance tests (`retopo_test.py`, `uv_test.py`)
- a. Sphere 200k tris, `generic_quad` 2000 faces: quad_frac ≥ 0.95, poles_per_1k < 20, Hausdorff < 0.5% of the radius, closed manifold, source object hash unchanged.
- b. Torus: genus 1 preserved; Euler characteristic 0.
- c. Cube with beveled edges, `hard_surface`: the bevel edges stay within 1% of the diagonal of their original positions, planar faces stay planar within 0.5 degrees.
- d. Guides: a mesh with one marked ridge loop; the result has an edge loop within 2% of the diagonal of that ridge along ≥ 90% of its length.
- e. **[r2]** `density.regions` with a region at scale 2 gives about twice the quad density there (mean edge length ratio about 1/sqrt(2), tolerance 20%); a uniform density of 1 matches a run without density; the lite preset returns `DEPENDENCY_MISSING`. `flow.align_to` returns `UNSUPPORTED_IN_V1`.
- f. Mirror-symmetric source with `symmetry:"auto"`: result symmetry_error < 1e-3 x diag.
- g. `blinder_uv_pipeline` on a cube: 6 islands (box) or 1 cross; stretch ≈ 1.0; texel density cv < 0.01 with `mode:"texel_density"` and a fitting atlas; coverage matches the analytic value within 2%.
- h. Sphere with one region weighted 2x: that region's mean texel density is 2.0x ±5% of the rest (after normalization).
- i. `mirror_overlap` on a symmetric mesh: overlap_area_frac ≈ 0.5 (declared intentional) and non-mirror overlap 0.
- j. `game_lod` with 3 LODs: tris within 5% of target, Hausdorff increases monotonically with LOD, shared UVs byte-identical for decimation LODs, baked normal on LOD0 reproduces the source silhouette (IoU ≥ 0.995 in 6 views) and shading difference measured in a tool 2 sheet.
- k. Dry run creates no objects. `method:"learned"` returns `DEPENDENCY_MISSING`.
- l. Manual on SteamBox: 4M-tri source to 50k quads, timed and recorded in the PR.

---

## 7. Tool 7: reference-driven groom and texture maps

### 7.1 Purpose
Read appearance from reference images and write it onto the mesh as maps the other tools can use: **color** (albedo), **length**, **direction**, and **density**, plus a **confidence** map. Targets anything with a distributed surface layer: fur, hair, feathers, grass, scatter (rocks, debris, foliage), and plain albedo for any asset. Inputs are photos or concept images with known cameras (tool 3 or `blinder_calibrate_camera` / `blinder_fit_cameras`).

What is measurable from images, and what is not (the tool does not pretend otherwise):
- **Color:** measurable. Multi-view projected sampling with visibility, grazing-angle and edge weights.
- **Direction:** measurable where strand texture is visible: structure-tensor orientation, lifted onto the surface tangent plane. Axial (no sign), so the sign comes from a root-to-tip prior.
- **Density:** only a proxy: coverage mask and local texture energy. Reliable for "is there cover here at all" (mane vs bare skin, grass vs bare dirt), unreliable for absolute strand counts. The tool reports it as `density_index` in 0..1 with `absolute:false`; the agent still sets the absolute strand count in the groom tool.
- **Length:** measurable at **silhouettes** only (the offset between the bare body mesh outline and the reference outline), then extended inward by diffusion and region priors, with confidence falling off from the silhouette. Interior length without a silhouette is a prior, not data. The report marks each vertex `length_source: "silhouette"|"diffused"|"prior"`.

### 7.2 `blinder_ref_maps`

```ts
blinder_ref_maps({action:
  | {sample: SampleParams}
  | {inspect: {object: string, maps?: string[]}}             // stats and ranges of existing maps
  | {edit: {object: string, map: string, region: Region, op: "set"|"scale"|"blend"|"smooth"|"clamp"|"symmetrize", value?: number|Vec3, amount?: number}}
  | {export: {object: string, maps: string[], resolution: number|[number,number], uv?: string, dir: string, format?: "png"|"exr", margin_px?: number}}
  | {to_groom: {object: string, groom?: string, mapping?: GroomMapping, dry_run?: boolean}}
})

type SampleParams = {
  object: string,                            // the BARE mesh (before fur) is the right input for length, see §7.1
  references: {image: string, camera: string, mask?: string|{extract: object}, weight?: number, name?: string,
               white_balance?: {patch: [number,number,number,number], target?: [number,number,number]},
               exposure?: number, role?: "all"|"color"|"direction"}[],
  kind?: "fur"|"hair"|"feathers"|"grass"|"scatter"|"albedo"|"custom",    // sets default map set and priors (below)
  maps?: ("color"|"density"|"length"|"direction"|"confidence"|"region_id")[],       // default from kind
  region?: Region,                           // where to sample; default: whole object. Regions let the agent sample a mane differently from a body
  regions?: {name: string, region: Region, kind?: string, priors?: Priors}[],        // per-region kind and priors
  priors?: {length_m?: {min?: number, max?: number, default?: number}, direction_root?: Region | Point | "up"|"down"|"+axis"|"-axis" /* root-to-tip sign */,
            direction_field?: "tangent_toward"|"gravity"|"curve_guided", guides?: Polyline[], density_default?: number},
  blend?: {weight?: "cos_pow"|"area"|"uniform", cos_pow?: number /* default 3 */, min_cos?: number /* default 0.2: grazing views rejected */,
           edge_margin_px?: number /* default 3: pixels next to silhouette are dropped */, occlusion_bias_m?: Length,
           stat?: "mean"|"median"|"trimmed_mean", seam?: "feather"|"best_view"},
  fill?: {low_confidence?: "diffuse"|"mirror"|"prior"|"none", min_conf?: number /* default 0.1 */, mirror?: Symmetry, diffusion_iters?: number},
  color?: {space?: "linear_srgb"|"srgb"|"lab", delight?: "none"|"low_freq_ratio"|"shading_from_render", lightness_match?: boolean,
           palette?: {k?: number /* default 6 */, per_region?: boolean}, target_color?: {region: Region, rgb?: number[], hex?: string, tolerance_dE?: number}[]},
  direction?: {scale_px?: number /* structure tensor integration scale, default 3 */, min_coherence?: number /* default 0.15 */, smooth_iters?: number, axial?: true},
  density?: {mode?: "coverage"|"texture_energy"|"mask_only", normalize?: "minmax"|"percentile"|"none"},
  length?: {mode?: "silhouette_offset"|"prior_only", reference_body?: string /* the bare body used as the baseline outline */, max_m?: number},
  attributes?: {prefix?: string /* default "ref_" */, color?: string, density?: string, length?: string, direction?: string, confidence?: string},
  textures?: {resolution: number|[number,number], uv?: string, margin_px?: number, dir?: string, format?: "png"|"exr"},   // albedo/maps baked to images; needs UV (tool 6)
  verify?: {reproject?: boolean /* default true */, holdout?: string /* reference name to hold out and predict */, renders?: ContactSheetParams, fail_if?: {expr: string}[]},
  write?: boolean /* default true */, dry_run?: boolean, device?: …, threads?: number, seed?: number, timeout_s?: number, request_id?: string
}
```
Default maps by kind: `fur` and `hair`: color, density, length, direction, confidence; `feathers`: color, direction, length, confidence (direction and a length gradient matter; density is near 1); `grass` and `scatter`: color, density, confidence (length optional), usually from a near-top-down reference with `projection:"planar_top"` semantics; `albedo`: color, confidence.

### 7.3 Method
1. **Visibility per reference:** render an ID/depth pass through the reference camera (tool 2 backend, z-buffered). A vertex (or texel, when `textures` is requested) is sampled from view `v` only if visible, `cos(theta) ≥ min_cos`, inside the mask, farther than `edge_margin_px` from the silhouette, and not occluded within `occlusion_bias_m`.
2. **Weights** `w_v = cos(theta)^p × sharpness (pixel footprint) × reference `weight` × mask softness`. Confidence = clamp(Σ w_v / w_ref) with `w_ref` the weight of one frontal view.
3. **Color:** sample in linear RGB with a `footprint` filter (mip-style average over the vertex's pixel footprint to avoid aliasing on dense meshes); combine by `stat`; `delight:"low_freq_ratio"` divides by a low-pass luminance of the reference inside the mask (a crude shading removal; always reports `delight:"approximate"`). `white_balance` patch fixes cast. Palette (k-means in Lab) per region and `target_color` report ΔE76 between the sampled mean and the requested color per region, so an agent can say "this region is 6 ΔE from the target" and fix exposure or the target.
4. **Direction:** per view, structure tensor of the (mask-limited) luminance at `scale_px` gives orientation and coherence per pixel; the 2D direction is lifted to the surface by intersecting the pixel's two points along the direction with the surface tangent plane (ray-plane), giving a tangent vector; per vertex, views are combined with **doubled-angle tensor averaging** weighted by coherence times `w_v` (axial data cannot be averaged as plain vectors); the sign comes from `priors.direction_root` (flow away from the root point or region, or gravity), propagated by a geodesic breadth-first sweep so neighbors agree; `coherence` is the written confidence. Output is a unit tangent attribute plus `_conf`.
5. **Density:** coverage mask (reference mask and optionally a texture-energy threshold) averaged to the vertex, normalized per `density.normalize`; always labeled `density_index`.
6. **Length:** silhouette offset: at silhouette vertices of the **bare** `reference_body` projected into the camera, the distance from the body outline to the reference outline along the outline normal, converted to meters through the camera at that depth, then divided by the sin of the grazing angle correction (reported). Propagated into the interior by geodesic diffusion with the confidence decaying with distance from the silhouette; `priors.length_m` fills the rest and sets `length_source:"prior"`.
7. **Fill and symmetry:** low-confidence vertices are filled by harmonic diffusion from confident neighbors, by mirroring through a symmetry plane, or by the prior; each filled vertex carries a lowered confidence.
8. **Textures:** when asked, the same sampling runs per **texel** through the UV map (rasterize the UV to a position map, then evaluate view weights per texel), with `margin_px` dilation, written as PNG or EXR.

### 7.4 Outputs
- **Mesh attributes** (visible, not dot-prefixed, so groom and sculpt can read them): `ref_color` (float color, linear), `ref_density`, `ref_length` (meters), `ref_direction` (float3 tangent), `ref_confidence`, and `ref_length_source` (int). The prefix is configurable. Attribute writes are undoable (checkpoint). Scene IR carries the attribute names and the reference list (image path, camera, hash) on the object so a reload knows the provenance.
- **Textures:** albedo and map images, optional.
- **`to_groom`:** produces a mapping of attributes into the groom tools' inputs. **[r1] Checked: the groom tools take no maps.** `blinder_groom` (mcp.py:1679, groom.py) takes scalars only (count, length, density as one number into the geometry-node socket, groom.py:97/285, radii, taper, clump, frizz, curl, and `part` with an attribute name for parting only). `blinder_groom_guides` takes curve objects. `blinder_hair_cards` and `blinder_fur_shells` take the groom or surface. `blinder_scatter` (mcp.py:1093) has count, min_spacing, margin, scale_range and no density map. So route (a) first: `to_groom` builds **guide curves** from direction, length and density and hands them to `blinder_groom_guides`, which works today with no groom change. Route (b), adding `density_attribute`, `length_attribute`, `direction_attribute` to `blinder_groom`, changes the groom tool. **[r2]** Mike approved route (b): it is in v1 (plan T14, required, after T13). The design requirement is that groom tools consume per-vertex or per-texel density/length/direction maps by attribute name, and `to_groom` is a small adapter whose output is shown in `dry_run` before it touches `blinder_groom`, `blinder_groom_guides`, `blinder_hair_cards`, or `blinder_fur_shells`. If a groom tool lacks an attribute input, the first PR for this tool proposes the missing input there, and does not work around it with a script. For `grass` and `scatter` the adapter emits points (density-weighted, seeded, Poisson-disk spaced) and a call to `blinder_scatter` (**[r1]** exists, but has no density-map input, so density-weighted placement stays in this adapter; whether it accepts explicit points is **not checked**).

### 7.5 Returns
```ts
{
  committed: boolean, object: string, attributes_written: {name: string, domain: "point"|"corner", type: string, range: [number, number]}[],
  coverage: {vertices_sampled_frac: number, conf_hist: number[] /* 10 bins */, low_conf_frac: number, filled_frac: number},
  per_view: {reference: string, camera: string, verts_used: number, area_frac: number, mean_cos: number}[],
  color?: {mean_rgb: number[], mean_hex: string, palette: {hex: string, frac: number}[], per_region?: {name: string, mean_hex: string, lab: number[], dE_to_target?: number}[],
           reproject: {mean_dE: number, p95_dE: number, per_reference: {reference: string, mean_dE: number}[]}, delight: "none"|"approximate"},
  direction?: {coherence_mean: number, coherence_p10: number, sign_flips_resolved: number, ambiguous_frac: number, reproject_angle_deg_mean?: number},
  density?: {mean: number, p5: number, p95: number, absolute: false},
  length?: {mean_m: number, p5_m: number, p95_m: number, sources: {silhouette: number, diffused: number, prior: number} /* vertex fractions */},
  holdout?: {reference: string, color_dE_mean: number, direction_angle_deg_mean?: number},
  textures?: {name: string, path: string, w: number, h: number}[],
  groom_hint?: {…},                          // to_groom dry-run output
  renders?: …
}
```

### 7.6 CPU and GPU
CPU reference: numpy for tensors (separable Gaussian filtering, structure tensors), per-vertex sampling by projecting vertices through the camera into the ID/depth buffer, geodesic diffusion and harmonic fill matrix-free (CG with bincount matvecs, no scipy). Renders come from the Blender backend. GPU (torch helper): per-texel multi-view sampling for 4k textures on 4M-vertex meshes and large-image tensor ops; same code path, results within §10.6 tolerance. Targets (unmeasured): 1M vertices x 6 views, all maps: under 60 s CPU; 4k albedo texture from 6 views: under 2 min CPU, under 15 s GPU.

### 7.7 Failure modes
| Code | When | Hint |
|---|---|---|
| `CAMERA_NOT_CALIBRATED` | a reference lacks a camera | tool 3 `write_camera` or `blinder_calibrate_camera` |
| `REFERENCE_MISALIGNED` (warning) | reprojected silhouette IoU under 0.9 | run tool 3 first; maps would smear |
| `COVERAGE_LOW` (warning) | under 50% of target vertices sampled | which regions; suggests more views |
| `NO_UV` | `textures` without UVs | run `blinder_uv` (tool 6) |
| `BARE_BODY_REQUIRED` | `length` with the reference_body missing or already furred | name the bare mesh |
| `DIRECTION_LOW_COHERENCE` (warning) | coherence mean below `min_coherence` | blurry or smooth-colored reference; falls back to `direction_field` prior |
| `LIGHTING_BIAS` (warning) | per-reference mean luminance differs by over 25% across views | use `delight`, `exposure` or `white_balance` |
| `TARGET_COLOR_MISS` (warning) | ΔE above `tolerance_dE` | the measured color, the cause hint (exposure/white balance) |
| `GROOM_TOOL_INPUT_MISSING` | the groom tool cannot take that map | §7.4 |

### 7.8 Integration
- Tool 3 supplies cameras and the reference mask; tool 6 supplies the UVs and the groom base; tool 1 reports attribute ranges.
- Sculpt: `ref_density` and `ref_confidence` are float fields, usable as masks (`{mask:"ref_density"}`, sculpt §4.8). Sculpt before groom; maps are re-sampled after a large surface edit (`surface_revision` changes), and the tool warns when stored maps are stale (`MAPS_STALE` comparing the stored revision).
- Groom: `blinder_groom`, `blinder_groom_guides`, `blinder_groom_update`, `blinder_fur_shells`, `blinder_hair_cards`, `blinder_hair_lod` read the maps through `to_groom`; `blinder_groom_update` re-roots on revision change.
- Rig (tool 8): `direction_root` and "fur in motion" tests use the same maps.
- Tool 4 can sweep `blinder_ref_maps` settings (e.g. `delight`, `scale_px`) and rank by `reproject.mean_dE` and `holdout`.

### 7.9 Acceptance tests (`ref_maps_test.py`)
- a. **Color round trip:** paint a sphere with a known 6-patch texture, render it from 4 calibrated cameras, sample from the renders: mean ΔE76 versus the source color < 2 per patch (unlit/flat shading for the test); reproject mean_dE < 2.
- b. **Visibility:** a sphere with an occluding box: vertices behind the box in view 1 take view 2 only; per-view `verts_used` matches the analytic visible set within 1%.
- c. **Grazing weight:** with a 60-degree-tilt single view, vertices with cos < `min_cos` are unsampled (confidence < min_conf) and filled.
- d. **Direction:** a cylinder textured with parallel stripes along a known axis, 3 views: mean angular error < 10 degrees on confident vertices; sign fixed by `direction_root`; opposite root prior flips every vector.
- e. **Axial averaging:** two views whose directions differ by 180 degrees agree (doubled-angle) with coherence ≈ 1, not canceling to 0.
- f. **Length:** a bare ellipsoid and a "furred" ellipsoid 3 cm larger rendered as silhouettes: `length.mean_m` at silhouette vertices 0.03 m within 10%; interior vertices flagged `diffused` or `prior`, never `silhouette`.
- g. **Density:** half the sphere masked: density index ≈ 1 vs ≈ 0 across the boundary within 3 px smoothing; `absolute:false` always.
- h. **Targets:** `target_color` equal to the sampled mean gives dE < 1; offset by 10 ΔE reports ≈ 10 ± 1.
- i. **Texture:** with UVs, baked albedo texel colors match per-vertex colors at texel centers within 1 ΔE; margin dilation present.
- j. **Holdout:** leave one of 4 views out: color_dE_mean on a diffuse test texture < 3.
- k. **Dry run and write:** `write:false` writes no attributes (hash); `MAPS_STALE` after an inflate.
- l. `to_groom` dry run returns a mapping and touches no groom state; the adapter test is written against the groom tools' real schemas in its PR.

---
## 8. Tool 8: auto-rig and pose

### 8.1 Purpose
Give any articulated asset a skeleton, skin weights, and poses, and prove the deformation is sound. Templates cover biped, quadruped, bird, and custom skeletons (a robot arm, a tentacle, a hinged prop). Posing serves two other tools: **posed sculpting** (sculpt a mesh in a pose, then return the edit to rest) and **fur in motion** (groom evaluated under poses).

**[r1] Wrong as first written: Blinder has rig tools.** `blinder_rig` (mcp.py:1312): create armature, bind_rigid, bind_skinned (distance or surface weights, `max_influences`, `weight_locks`), set_pose, reset_pose, inspect. Production tools: `blinder_add_ik`, `blinder_add_aim`, `blinder_add_copy`, `blinder_list_controls`, `blinder_bake_pose`, `blinder_bind_usd_skin` (UsdSkel authoring on a stage), `blinder_retarget_gait`, `blinder_derive_pose_lod`, `blinder_inspect_motion`. Tests: rigging_test.py, rig_controls_test.py, usd_deform_test.py, gltf_vertex_skin_test.py, gltf_bone_scale_test.py, gait_test.py, pose_lod_test.py. **What does not exist:** body templates (biped, quadruped, bird), automatic joint placement, medial-axis or geodesic-voxel weights, a pose library, pose-from-image (judged from the tool descriptions; the rig code was not read exhaustively). So `blinder_autorig` is exactly those, and its last step calls `blinder_rig` `bind_skinned`. It adds no second skinning path.

### 8.2 `blinder_autorig`

```ts
blinder_autorig({action:
  | {templates: {}}                                          // list built-in and saved templates
  | {create: CreateRig}
  | {adjust: {rig: string, joints?: {name: string, position?: Point, roll_deg?: number}[], mirror?: boolean}}
  | {weights: WeightParams}                                  // (re)compute skin weights
  | {edit_weights: {object: string, bone: string, region: Region, op: "set"|"add"|"scale"|"smooth"|"normalize"|"limit_influences", value?: number}}
  | {check: CheckParams}                                     // deformation checks
  | {template_save: {rig: string, name: string, description?: string}}
  | {remove: {rig: string, keep_weights?: boolean}}
  , dry_run?: boolean, verify?: …, checkpoint?: boolean | string, device?: …, threads?: number, seed?: number, timeout_s?: number, request_id?: string
})

type CreateRig = {
  mesh: string | string[],                                   // body mesh(es); accessories are weighted rigidly to the nearest bone
  template: "biped"|"quadruped"|"bird"|"snake"|"hand"|"custom"|string,   // string = saved template name
  custom?: Template,                                         // inline template when template = "custom"
  name?: string,
  placement?: {
    method?: "landmarks"|"proportions"|"hybrid" /* default hybrid */,
    landmarks?: {name: string, point: Point}[],              // template landmark names (below); anchors from blinder_track_anchors work
    snap_to_medial?: boolean,                                // default true: move each joint to the cross-section center of its limb (§8.5)
    orientation?: {up?: Vec3, forward?: Vec3},              // default from principal axes and symmetry plane
    scale?: "auto"|number,
    symmetry?: Symmetry                                      // sculpt §3.2; template mirror pairs use it
  },
  weights?: WeightParams | false,                            // default: compute with defaults
  controls?: {ik?: ("legs"|"arms"|"spine"|"tail"|"neck")[], pole_targets?: boolean, limits?: boolean /* default true: template ROM */},
  collection?: string, display?: {bone_shape?: "octahedral"|"stick", in_front?: boolean}
}

type Template = {
  name: string, version: number, description?: string, up: "z"|"y", forward: "+y"|"-y"|"+x"|"-x",
  joints: {name: string, parent: string|null, side?: "l"|"r"|"c", mirror_of?: string,
           rest: {rule: "landmark"|"between"|"proportion"|"offset"|"medial", args: object},   // placement rule
           roll_deg?: number, length_rule?: string,
           limits?: {rot_min_deg: Vec3, rot_max_deg: Vec3, twist?: boolean},
           role?: "root"|"spine"|"limb"|"digit"|"head"|"tail"|"wing"|"jaw"|"eye"|"extra",
           region_hint?: string /* name of the vertex group or region used to seed weights */}[],
  landmarks: {name: string, optional?: boolean, description: string}[],
  chains: {name: string, joints: string[], ik?: {type: "two_bone"|"fabrik"|"spline", pole?: string}}[],
  symmetry: "x"|"y"|"z"|"none",
  proportions?: Record<string, number>,                      // default ratios for placement without landmarks
  pose_rest?: string                                         // name of a library pose describing the template's rest (e.g. T-pose)
}
```
Built-in templates ship as JSON, each with the **landmark list** it needs. Examples of landmarks: biped: `head_top, chin, neck_base, shoulder_l/r, elbow_l/r, wrist_l/r, hand_tip_l/r, pelvis, knee_l/r, ankle_l/r, toe_l/r`; quadruped: `nose, head_top, withers, shoulder_l/r, elbow_l/r, carpus_l/r, paw_l/r, croup, hip_l/r, stifle_l/r, hock_l/r, hind_paw_l/r, tail_base, tail_tip`; bird: `beak_tip, head_top, neck_base, shoulder_l/r (wing root), elbow_l/r, wrist_l/r, wingtip_l/r, hip_l/r, knee_l/r, ankle_l/r, toe_l/r, tail_base, tail_tip`. Required landmarks are few (about 8-14); others come from `proportions` and `snap_to_medial`. A custom template needs only joints and rules.

```ts
type WeightParams = {
  mesh: string | string[], rig: string,
  method?: "geodesic_voxel"|"bone_heat"|"proximity"|"from_regions"|"blender_auto" /* default geodesic_voxel */,
  proxy?: {voxel?: Length, max_cells?: number /* default 1e6 */} | false,   // solve on a voxel/cage proxy then transfer; default on above 200k verts
  max_influences?: number /* default 4 */, min_weight?: number /* default 0.01 */,
  falloff?: {sharpness?: number, joint_blend_m?: Length},
  region_hints?: boolean /* default true: vertex groups named after joints or regions bias the solve */,
  rigid_parts?: (string | Region)[],        // armor, props, teeth: single-bone weights
  smooth?: {iterations?: number, preserve_features?: boolean},
  volume_preserve?: boolean,                 // weight smoothing that targets low volume loss at joints (checked by §8.4)
  symmetrize?: Symmetry | boolean            // default true when the mesh is symmetric
}
type CheckParams = {
  mesh: string, rig: string,
  poses?: (string | {pose: string} | {range_of_motion: {bone: string, axis: "x"|"y"|"z", steps?: number, to_deg?: [number, number]}}
          | "template_rom_set")[],           // default "template_rom_set": each joint at 25/50/100% of its limit, one at a time, plus 6 stock full-body poses
  metrics?: ("volume"|"stretch"|"collapse"|"twist"|"self_intersection"|"foldovers"|"weights"|"leak"|"bounds"|"smoothness")[],   // default all
  thresholds?: {volume_loss_pct?: number /* 15 */, stretch_p99?: number /* 1.6 */, collapse_area_ratio?: number /* 0.35 */, twist_candy_deg?: number /* 120 */,
                new_self_intersections?: number /* 0 */, leak_geodesic_ratio?: number /* 3 */},
  renders?: {views?: View[], per_pose?: boolean, heatmap?: "stretch"|"volume"|"collapse", sheet?: ContactSheetParams},
  write_fields?: boolean                     // worst-offender vertices as float attributes, usable as sculpt masks / weight edit regions
}
```

### 8.3 `blinder_pose`

```ts
blinder_pose({action:
  | {set: {rig: string, pose?: string, bones?: {bone: string, rot_deg?: Vec3 | {euler: Vec3, order?: string} | {quat: number[4]}, loc?: Vec3, scale?: Vec3, space?: "local"|"parent"|"world"}[],
           mode?: "absolute"|"relative_to_rest"|"additive", blend?: number /* 0..1 with the current pose */, mirror?: boolean}}
  | {ik: {rig: string, targets: {chain: string, target: Point, pole?: Point, weight?: number, keep_foot_planted?: boolean}[], iterations?: number, respect_limits?: boolean /* default true */}}
  | {library: {op: "save"|"load"|"list"|"delete"|"blend"|"mirror"|"retarget"|"export",
               rig?: string, name?: string, tags?: string[], from?: string, to?: string, weight?: number, path?: string}}
  | {from_image: FromImage}
  | {evaluate: {rig: string, mesh: string | string[], output: "none"|"new_object"|"shape_key"|"apply", name?: string, space?: "world"|"object"}}
  | {to_rest: {rig: string, mesh: string, posed_deltas: string /* attribute/layer name of edits made in the posed mesh */, into?: string}}   // §8.6 posed sculpting
  | {reset: {rig: string, bones?: string[]}}
  , dry_run?: boolean, verify?: …, checkpoint?: boolean | string, device?: …, threads?: number, seed?: number, timeout_s?: number, request_id?: string
})

type FromImage = {
  rig: string, mesh?: string,
  image: string, camera?: string | {fit: {...}} /* as tool 3 align */, mask?: string | {extract: object},
  keypoints?: {joint: string, image_px: [number, number], conf?: number}[]     // supplied by the agent or a helper
        | {estimator: string /* registered pose-estimator helper, default none */},
  views?: {image: string, camera: string, mask?: string, keypoints?: …}[],      // multi-view removes depth ambiguity
  objective?: "keypoints"|"silhouette"|"both" /* default both when a mask exists */,
  priors?: {limits?: boolean, symmetry_bias?: number, rest_bias?: number, ground_plane?: Plane, stance?: "standing"|"sitting"|"lying"|"auto"},
  init?: string /* pose name */, max_iter?: number, restarts?: number, name?: string /* save into the library */
}
```
Pose library entries are **template-relative**: joint names and local rotations against the template's rest, with the template name and version, so one pose applies to any rig of that template and retargeting adjusts for proportions (limb length ratios, root height) but not for topology. Stored as JSON (`<project>/blinder_out/poses/<template>/<name>.pose.json`) and indexed in Scene IR; **no .blend**. Stock poses ship per template (rest, T/A-pose, walk contact, run, sit, crouch, reach, per-template extras).

### 8.4 Method
- **Joint placement (CPU):** landmarks give anchor points; remaining joints by template rules (between, proportion, offset). `snap_to_medial` moves a joint to the center of the local cross-section: cast rays in a ring perpendicular to the limb axis, take the centroid of the hit points, iterate 3 times, clamp the move to a fraction of the limb radius. The mesh may be a 4M-tri generator output; placement uses a ≤ 100k-tri proxy for rays. Landmark-free (`proportions`) placement is a **starting guess** the report calls `placement:"estimated"` and the agent verifies with a render before weights.
- **Weights:** `geodesic_voxel` voxelizes the mesh (or a proxy), computes bone-to-voxel geodesic distances inside the volume (so a hind leg does not pick up the other leg across a gap), turns them into per-bone weights with a falloff, then smooths and limits to `max_influences` and transfers to the original vertices. `bone_heat` solves the heat-diffusion system on the proxy: matrix-free conjugate gradient in numpy (no scipy). `proximity` is distance-based and fast. `from_regions` uses vertex groups named after bones. `blender_auto` calls Blender's automatic weights **(not checked: available headless)**. Volume preservation after joints is addressed by smoothing weights, then checked.
- **Evaluation:** linear blend skinning in numpy: per-vertex blended 4x4 from ≤ 4 influences (CPU reference), dual quaternion skinning optional (`skinning:"dqs"`) to avoid candy-wrapper twist. 4M verts x 4 influences on CPU in a few seconds; the GPU helper does it in milliseconds for check sweeps.
- **IK:** FABRIK and two-bone analytic solutions with per-joint limits; deterministic; iteration count and residual in the response.
- **Pose from image:** (a) 2D keypoints given or estimated, camera from tool 3; solve joint rotations minimizing reprojection error + limit prior + rest/symmetry prior, coarse to fine from the root outward; (b) silhouette refinement against the reference mask using tool 3's loss on the evaluated mesh; multiple restarts because a monocular view has depth ambiguity (the report says `ambiguous:true` when top restarts differ in depth by over 10% of the bbox). An estimator that finds keypoints in a photo is a registered helper in its own process, **not bundled and not part of v1**; v1 takes keypoints from the agent (the agent can read landmarks off an image) or from `blinder_track_anchors` results.
- **Deformation checks:** for every pose, evaluate the mesh and compute:
  - `volume`: total and per-region volume change % versus rest (needs closed mesh, else region area-weighted proxy);
  - `stretch`: edge length ratio p50/p99/max, worst vertices;
  - `collapse`: cross-section area at each joint plane (slice of the mesh by the plane perpendicular to the bone at the joint) posed vs rest, minimum ratio;
  - `twist`: per-bone twist angle and a candy-wrapper index (minimum cross-section area at 90-180 degree twist on twist-limited bones);
  - `self_intersection` and `foldovers`: new ones versus rest (tool 1 kernels; self-intersection only after tool 1 test 1.7-g);
  - `leak`: vertices whose dominant bone is geodesically farther than `leak_geodesic_ratio` x the bone's local radius (weights that tug across gaps);
  - `weights`: sum to 1 within 1e-4, ≤ `max_influences`, no vertex with zero weight, no bone with disconnected influence islands;
  - `smoothness`: weight Laplacian energy; `bounds`: posed bbox vs rest.
- **Posed sculpting:** `evaluate output:"new_object"` makes a posed copy with the **same vertex order**, so layers and fields apply by index. After the sculpt edit, `to_rest` maps the edit back with the exact inverse of linear blend skinning per vertex (v_rest = M^-1 · v_posed with M the vertex's blended matrix, exact because LBS is invertible whenever M is) and writes it as a sculpt layer or a corrective shape key on the rest mesh (with `pose` metadata and the driver bone angle for a corrective, via `blinder_shape_key`). Edits that fold M near singular values (volume collapse at joints) are reported by `check` as `singular_verts` and `to_rest` refuses over a tolerance.
- **Fur in motion:** a pose evaluation updates the surface; groom tools root on the surface through barycentric coordinates and re-root on `surface_revision` (sculpt §15 and `blinder_groom_update`). `blinder_pose evaluate` plus `blinder_groom_update` plus a tool 2 turntable or pose sheet is the check; `check.metrics` for groom adds `root_drift_m` (guide roots vs the evaluated surface) and `tip_penetration` if the groom tools expose a surface test **(not checked)**. Secondary motion (spring chains for tails or ears) is a template feature (spring bones as chains) out of v1 scope; v1 is pose-driven only.

### 8.5 Returns
```ts
// rig actions
{
  committed: boolean, rig: string, template: {name: string, version: number}, bones: number,
  placement: {method: "landmarks"|"proportions"|"hybrid", estimated_joints: string[], snapped: number, medial_shift_m_max: number},
  landmarks_used: string[], landmarks_missing: string[],
  weights?: {method: string, proxy: boolean, influences_hist: number[], unweighted_verts: number, rigid_parts: string[], time_ms: number},
  warnings: Warning[], renders?: …
}
// check
{
  poses: {pose: string, volume_loss_pct: number, stretch_p99: number, collapse_min_ratio: {joint: string, ratio: number}, twist_max_deg: number,
          new_self_intersections: number, foldovers: number, leak_verts: number, pass: boolean, worst: {metric: string, vertex: number, value: number}[]}[],
  weights: {sum_error_max: number, over_influenced: number, zero_weight_verts: number, islands: number},
  verdict: "ok"|"warn"|"fail", failed: string[],        // each names pose, metric, value, threshold
  fields_written?: string[], paths?: {sheet?: string}
}
// pose actions
{committed: boolean, rig: string, pose?: string, ik?: {residual_m: number, iterations: number, limits_hit: string[]},
 from_image?: {keypoint_error_px: number, silhouette_iou?: number, ambiguous: boolean, restarts: {loss: number, depth_m: number}[]},
 evaluated?: {object: string, verts: number, max_disp_m: number}, to_rest?: {layer?: string, shape_key?: string, singular_verts: number, max_err_m: number}}
```

### 8.6 Failure modes
| Code | When | Hint |
|---|---|---|
| `TEMPLATE_NOT_FOUND` | unknown name | lists templates |
| `LANDMARK_MISSING` | a required landmark absent | the list with descriptions; `proportions` fallback offered |
| `PLACEMENT_OUTSIDE_MESH` | joint ended outside the volume | joint name; suggests a landmark |
| `MESH_NOT_VOXELIZABLE` | open or noisy mesh for `geodesic_voxel` | run tool 5; or `proximity` |
| `WEIGHT_LEAK` (warning) | see `leak` | the bones and vertex counts; `edit_weights` or more region hints |
| `LIMIT_VIOLATION` (warning) | pose exceeds ROM | clamped when `respect_limits` |
| `IK_UNREACHABLE` | target out of reach | max reach; the nearest feasible pose is returned |
| `POSE_FROM_IMAGE_AMBIGUOUS` (warning) | see §8.4 | add a view or a ground-plane prior |
| `ESTIMATOR_MISSING` | `estimator` requested | §8.4; provide `keypoints` |
| `SINGULAR_SKIN` | `to_rest` near a singular M | vertices; lower the pose angle or fix weights |
| `RIG_EXISTS` | name clash | adjust or remove |
| `TOPOLOGY_CHANGED` | mesh epoch changed since weighting | re-run `weights`; or transfer (sculpt §8.3) |

### 8.7 Integration
- **Sculpt:** the `pose` op takes an armature chain (sculpt §15); posed sculpting = `pose evaluate`, sculpt on the posed copy, `pose to_rest` into a layer or corrective shape key (sculpt `layers to_shape_key` semantics). `check` `write_fields` gives the worst-collapse vertices as a mask for `blinder_sculpt` to fix with corrective inflate and relax ops. Sculpt layers survive weights unchanged since vertex order is unchanged.
- **Groom:** see §8.4 fur in motion. Fur shells follow the evaluated surface automatically.
- **Tool 1:** `mesh_stats` and `mesh_compare` verify posed copies against the rest (volume, stretch). **Tool 2:** pose sheets and turntables. **Tool 3:** pose-from-image uses `align` and `iou`. **Tool 6:** the `deformation` retopo preset takes joint rings from the rig, and tool 8 binds to the result; weights transfer by closest point through tool 5/6 rules (vertex groups carry skin weights, sculpt §8.3).
- **Export:** skins and joints go out through the existing glTF and USD exporters (skins, joints, weights, animation clips from poses as keyframes); round-trip test: export GLB, re-import, compare posed vertex positions to the evaluator, max error < 1e-4 m. Pose library is JSON, not exported.
- `blinder_shape_key`: corrective shapes and pose-driven shape keys; `blinder_checkpoint_*`: every mutating action checkpoints first (§10.4).

### 8.8 CPU and GPU
CPU reference: numpy LBS/DQS, FABRIK/two-bone IK, matrix-free CG for heat weights, mathutils BVH rays for medial snapping, voxelization via the existing OpenVDB path or a numpy grid fill. GPU (torch helper): batched pose evaluation across the full check set (60 poses x 4M verts), voxel geodesics, and differentiable pose fitting for `from_image`; always re-scored on CPU before a result is committed. Targets (unmeasured): rig create on a 1M-tri mesh via proxy: under 30 s; `check` with 60 poses on a 200k-tri mesh: under 60 s CPU, under 10 s GPU.

### 8.9 Acceptance tests (`rig_test.py`, `pose_test.py`; fixtures: a procedural biped made of capsules and spheres, a four-legged capsule animal, a bird-like body with wings, a 3-link tube arm)
- a. Placement: with all landmarks given, joints coincide with the landmarks (< 1e-6). Without landmarks, `proportions` places each joint within 10% of the limb length of the known fixture joints and reports `estimated_joints`.
- b. Medial snap: a limb tube offset from the guessed joint by 30% of the radius is recentered to within 5% of the radius.
- c. Weights: all vertices sum to 1 within 1e-4; ≤ 4 influences; zero unweighted verts; **leak test:** two legs 3 cm apart on a fixture—no vertex of leg A has a dominant bone of leg B under `geodesic_voxel` (while `proximity` may fail this, documented).
- d. LBS: a 90-degree elbow bend of a tube arm: volume loss within the expected analytic LBS band for the fixture (recorded as a baseline) and `check` reports it; a rigid-part vertex moves exactly with its bone (error < 1e-9).
- e. IK: a two-bone chain reaches any target within reach with residual < 1e-4 m and violates no limit; an unreachable target returns `IK_UNREACHABLE` and the extended pose.
- f. Pose library: save, then load onto a second rig from the same template with different proportions: joint rotations match; the foot stays on the same height relative to the ground (retarget); `mirror` mirrors a left-reach to a right-reach exactly.
- g. `from_image` (synthetic): pose a fixture, render it with a known camera, give 2D keypoints with 1 px noise: recovered joint rotations within 5 degrees; `silhouette_iou` ≥ 0.97 after refinement; with 3 views the depth ambiguity flag is false.
- h. Posed sculpting round trip: evaluate a pose, add a bump edit of known size to the posed copy, `to_rest`, re-evaluate the same pose: the bump matches within 1e-5 m (the inverse is exact); `singular_verts` reported when M is forced singular.
- i. Export round trip: GLB and USDZ re-import, posed positions within 1e-4 m (float32 GLB).
- j. `check` catches a deliberately bad weight set (leg weights bleeding to the spine): verdict `fail` with `leak` listing the correct bones and `write_fields` marking the leaked vertices.
- k. Determinism: same inputs and seed, same weights hash on one platform. CPU-torch parity for batched evaluation within §10.6 tolerance.
- l. Groom-in-motion check (written against the real groom tools in its PR): after a pose, guide roots match the evaluated surface within 1e-4 m.

---

## 9. Out of scope
Cloth and soft-body simulation, animation authoring and retiming, a pose estimator model, facial rigs and blendshape generation, procedural creature generation, and learned retopology (the interface in §6.6 only).

---

## 10. Shared conventions

### 10.1 Envelope and verification (every tool)
Same envelope as sculpt §12.1, with tool-specific `stats`:
```ts
type Envelope<S> = {
  ok: boolean, request_id: string, committed: boolean,           // false for dry_run, read-only tools, errors, guard aborts
  object?: string, epoch?: number, epoch_before?: number,
  device: {used: "cuda"|"mps"|"cpu", name: string, vram_peak_mb?: number, queued_ms: number, elapsed_ms: number, threads?: number, nice?: number},
  determinism: {seed: number, result_hash: string, base_hash?: string},
  stats: S,
  warnings: Warning[],
  guards?: {tripped: {guard: string, detail: string, action: "clamped"|"retried"|"aborted"|"reported"}[]},
  renders?: {camera: string, mode: string, path: string, w: number, h: number}[],
  checkpoint?: string, job_id?: string,
  timings?: {step: string, ms: number}[],
  paths?: Record<string, string | string[]>                       // every file written; absolute paths
}
```
Every tool that has a pass/fail meaning accepts `fail_if: {expr: string}[]` (the sculpt expression syntax over `stats`): true means `ok:false` and, for mutating tools, nothing is committed. Read-only tools (1, 2, 3) never commit scene changes except explicit `write_fields`, `write_camera` and files under `output`.

### 10.2 Errors
Errors are data (sculpt §14.5): `{ok:false, committed:false, error:{code, message, path?, op_index?, details?, hint}}`. Param errors list the valid enum values; unknown fields are rejected (`additionalProperties:false` at every nesting level). Shared codes: `INVALID_PARAM, UNKNOWN_OP, OBJECT_NOT_FOUND, REGION_EMPTY, CAMERA_NOT_CALIBRATED, EPOCH_MISMATCH, GUARD_ABORT, OUT_OF_VRAM, DEVICE_UNAVAILABLE, DEPENDENCY_MISSING, UNSUPPORTED_IN_V1, TIMEOUT, MESH_TOO_LARGE`. Per-tool codes are in each tool's failure table. Every code has a `hint` that names the next tool call when there is one.

### 10.3 dry_run, batching, determinism
- `dry_run:true` on every tool: the full computation including predictions, plans, and optional renders, with no scene change, no checkpoint, no files outside a temp dir (preview renders go to `<output>/dry_run/` and are deleted on the next call). `plan` for the sweep is the same idea.
- Declarative batches: ordered `pipeline` / `steps` / `pass` arrays, one checkpoint per call, per-step reports.
- Seeds: PCG64 seeded by (seed, step index); GPU path draws on CPU and uploads so noise is identical (sculpt §24). Same input plus seed gives bit-identical results on one platform on the CPU path. `result_hash` is SHA-256 of the quantized output (positions at 1 µm, files by content). Cross-device and cross-platform comparisons use tolerance, never hash equality.

### 10.4 Non-destructive behavior and checkpoints
- Geometry-changing tools (5, 6, 8) record a checkpoint before applying (sculpt §11.3: memfile undo steps, names ≤ 63 UTF-8 bytes) unless `checkpoint:false`. They are atomic: on failure the object is untouched.
- `blinder_retopo` always writes a new object (the source keeps its UVs, shape keys, and history). `blinder_mesh_repair` defaults to `in_place` with a checkpoint, and offers `new_object` when the caller wants raw and repaired side by side (sweeps use it).
- Maps and fields are **mesh attributes**; layers, recipes, pose and template references, rig and sweep provenance are in **Scene IR (`.blinder.json`)** or small JSON files under the project output directory. **No tool stores data in a .blend** (there is none).
- Internal attributes start with a dot and never export (sculpt §22). User-visible maps (`ref_*`, `stat_*`, `cmp_*`) are plain names; opt-in export as glTF custom attributes or USD primvars, off by default.
- Topology change bumps the epoch; attributes, UVs, vertex groups, masks, shape keys, and sculpt layers transfer with the sculpt §8.3 rules (closest point + normal compatibility), and the transfer error is returned.

### 10.5 Reuse map (one implementation each)
**[r1]** One owner per capability, across this spec, the sculpt spec (v2.2) and the sculpt plan (19 units). Changed from the first draft: kernels belong to sculpt unit 1, not to tool 1; render modes belong to plan unit T1; floaters belong to one kernel that sculpt `remove_floaters` calls; the GPU lease belongs to ProviderPool, not a lock file helper.

| Capability | Single owner | Also called from | Notes |
|---|---|---|---|
| Volume, area, regions, symmetry, band energy, same-topology diff | sculpt unit 1 (`blinder_sculpt_measure` kernels) | tools 1, 3, 5, 6, 8 | tool 1 imports them; a parity test ties them to `inspect_mesh` signed_volume and area |
| Counts, manifold/boundary/non-manifold, degenerate faces, UV stretch and overlap, texel density | existing `inspect.py` (`blinder_inspect_mesh`) | tool 1 base report, `blinder_qa_validate` | never recomputed |
| Connected components, floaters, hole loops, self-intersection | plan T3 `meshtools` kernels | tool 5, sculpt `remove_floaters` (unit 2 follow-up), `fix` in sculpt topology | the one new kernel module; sculpt unit 2 must not ship its own |
| Cross-topology distance (closest point, Hausdorff, Chamfer, per-region) | tool 1 `mesh_compare` | sculpt transfer error guard (units 15, 16), tool 6 | same-topology case delegates to the sculpt kernel |
| Silhouette render + IoU | existing `blinder_render_view compare_to`, `blinder_compare_images`, `blinder_project_silhouette` | tool 3, sculpt fit/verify, tool 8 | tool 3 adds no new IoU code |
| Render modes (clay, wire, matcap, normal, attribute colour, heatmap) | plan T1: one registry in render.py | sheets, sculpt unit 17, `report.py`, tool 6 | six copies of the mode list collapse to one |
| Labeled grid / sheet composition | plan T5 (`blinder_contact_sheet`), over the numpy grid in render.py | all verify.renders, tool 3 overlays | `blinder_render_multiview` stays the unlabeled one-object tool |
| Turntable, video | existing `blinder_render_turntable`, `blinder_render_video` | tool 8 pose reviews | no new tool |
| Decimate, voxel remesh, cleanup | existing `optimize.py` (`blinder_optimize_mesh`) | tool 5, sculpt topology (unit 15) | tool 5 adds guards and bisection around it |
| Quad remesh | existing `blinder_remesh` (QuadriFlow) | tool 6, tool 5 `quad_remesh`, sculpt topology | tool 6 adds params and gates, not a second remesher |
| UV primitives | existing `blinder_uv` | tool 6 pipeline, `blinder_qa_validate` | |
| Bake, project_detail, field transfer | `blinder_sculpt_transfer` (sculpt unit 16) over bake.py/bake_cage.py | tool 6, tool 8 weights transfer | tool 6 bake waits for unit 16 |
| Differentiable silhouette rasterizer | torch helper (sculpt unit 19) | tool 3 fit, tool 8 pose-from-image | |
| Provider submit/status/cancel, result caching | ProviderPool (`blinder_submit_job`, `job_status`, `cancel_job`, `providers`) | sweep, sculpt helper, Direct3D | |
| GPU lease | ProviderPool, keyed by the provider `hardware` field (plan T2) | sweep, sculpt helper; GPU renders: not checked | one implementation, in-process; a cross-process file lock only if the torch helper runs outside a pool job |
| Envelope, error codes, `request_id`, `dry_run` plumbing | sculpt unit 2 (`sculpt/run.py`) | every tool here | tools here import it; they define only their own codes |
| Frequency-split denoise | sculpt `detail_smooth` kernel (unit 2) | tool 5 `denoise` | |
| Armature, skin bind, IK, pose bake, USD skin | existing `blinder_rig`, `blinder_add_ik`, `blinder_bake_pose`, `blinder_bind_usd_skin` | tool 8 | autorig adds templates, joints, weights only |
| Reference-image projection to texture/colour | existing `blinder_project_reference`, `blinder_sample_paint` | tool 7 | tool 7 adds length, direction, density, confidence |

### 10.6 CPU reference, GPU helper, tolerance, GPU lease
- **CPU is the reference and the CI gate:** numpy plus in-process Blender queries (mathutils BVH/KD-tree, bmesh, OpenVDB voxel remesh, QuadriFlow, Blender's decimate/UV/bake code). No scipy, torch, or warp in the Blinder bundle (sculpt §20). Sparse systems are solved matrix-free (conjugate gradient with bincount/np.add.at matvecs).
- **GPU is an optional accelerator in a torch helper in its own process,** launched through the provider protocol the way Direct3D runs, with its own venv under /opt (sculpt Mike decision; for example `/opt/blinder-sculpt-accel`; never SteamBox's Direct3D venv). The tools in this spec share that one helper; they add kernels to it, not new helpers. `device:"auto"` uses it only when configured and the job is large enough to benefit.
- **Parity:** same tolerances as sculpt §24 (single-pass |GPU - CPU| < 1e-6 x bbox diagonal; iterative < 1e-5; solvers compare final loss and metrics, e.g. IoU within 0.002). CI runs the torch-CPU parity test if Mike allows CI to download the torch-CPU wheel (open in sculpt §24); CUDA parity is a manual SteamBox run recorded in the PR. No self-hosted GPU runner.
- **GPU lease:** a shared advisory lock so only one heavy GPU job runs at a time (a Direct3D job, a sculpt helper call, a Cycles-on-GPU sheet, a sweep). Default implementation: a lock file in a fixed runtime directory written with the holder's tool, pid, request id, start time, and VRAM estimate; stale locks (dead pid) are reclaimed. Queueing params on every GPU-capable tool: `queue:"wait"|"fail_fast"|"cpu_fallback"` (default `wait`), `vram_budget_mb` (default 6000; sweep default 10000 because it owns the card). **[r1]** Checked: nothing honors a lock today (§10.9 item 6). Revised design: the lease lives **in ProviderPool**, a per-`hardware` semaphore (`gpu` = 1, `cpu` = N) taken in `submit` before a job thread starts, because every provider job already passes there. A lock file is added only for processes outside the pool. The pool's current worker count (2) stays for CPU jobs. `queued_ms` is reported per job. Plan unit T2.
- **Host limits (defaults, SteamBox):** `threads` default 4 and never above 4 unless the caller sets `allow_more_threads:true`; CPU work runs under `nice` (default 10); one heavy GPU job at a time; free-RAM guard (`min_free_ram_mb` default 4000); timeouts on every long call.

### 10.7 Memory, scale, and output hygiene
- Memory model as sculpt §23: SoA float32 positions, int32 indices, adjacency built once per epoch and cached (keyed by object + epoch + base_hash). Tools that would exceed the budget fall back to sampled or tiled modes with a warning, never an OOM crash (`MESH_TOO_LARGE` is the explicit refusal when no fallback exists).
- Files go under `output.dir` or `<project>/blinder_out/<tool>/<request_id>/` with absolute paths in `paths`. Nothing is written outside the project output directory and the temp directory; sweeps may place large outputs on a configured data volume (`output_dir`).
- Image outputs are PNG by default (EXR for maps with float data), sRGB for color, linear for data maps, stated in the file name and metadata.
- Tool descriptions list every enum value (house rule); the main descriptions stay short and put examples in a `docs` resource. Tool-list assertions in mcp_test.py and optimize_test.py are updated in the same PR that adds each tool.

### 10.8 Tests (all tools)
MCP-driven like tests/blinder/*_test.py and added to run_suite.py in the Linux x64 job. Procedural fixtures only (no binary assets): sphere, torus, box with bevels, capsule limbs, noisy shells, texture patches. Numeric assertions with analytic expectations wherever a closed form exists. Manual SteamBox runs (4M-triangle targets, Direct3D sweep, CUDA parity) are recorded in the PR description, not in CI.

### 10.9 The nine "not checked" items, verified **[r1]**

Source: read-only main at 0f31bea0 (git fetch showed origin/main unchanged). I read code and tests; I **ran nothing and built nothing**. Paths are relative to the repo root.

| # | Item | Verdict | Evidence |
|---|---|---|---|
| 1 | Self-intersection | **Usable, with limits.** `BVHTree.overlap` is compiled in and Blinder already uses it for cage self-overlap with a shared-vertex filter | source/blender/python/mathutils/mathutils_bvhtree.cc:576-590; scripts/modules/blinder/bake_cage.py:247-290; tests/blinder/bake_multimat_cage_test.py. Limits: a Python loop over pairs, no coplanar/touching distinction, 4M-tri memory unmeasured (keep `sampled` and `max_pairs`). Exact retriangulation repair is new code. `blinder_spatial_check` (mcp.py:581) is cross-object only |
| 2 | Render wire/matcap/ID/heatmap, fonts | **Partly.** wireframe, object_id, clay, face_orientation, uv_checker exist as material overrides; matcap, normal, heatmap, attribute colour do not; no text drawing anywhere | render.py:37-40, 659-790, 568-612; mode list copied in cli.py:32, mcp.py:276/336/944/1009, production.py:166, report.py:26. Checkpoint restore-and-re-render in one call: not run (the restore tool exists) |
| 3 | QuadriFlow size/orientation fields | **No.** Flags only: target faces, sharp, boundary, adaptive scale, seed. `density.regions`, `flow.align_to` are out of v1 as shipped. **[r2]** Mike approved C++ changes for `density.regions` in v1 (T9b) | intern/quadriflow/quadriflow_capi.hpp; extern/quadriflow/README.blender; source/blender/editors/object/object_remesh.cc; scripts/modules/blinder/remesh.py (passes only target_faces, sharp, seed; hardcodes boundary/symmetry/attributes off). The operator requires manifold input. **It exists only in the full agent preset** (`WITH_QUADRIFLOW`); the lite preset raises (remesh.py:5-12), so `blinder_retopo` returns `DEPENDENCY_MISSING` there |
| 4 | Headless UV and decimate | **Yes, both.** UV ops run in the worker with a scoped selection; the Decimate modifier runs in-process with a vertex-group weight | scripts/modules/blinder/api.py:1427-1681; optimize.py:40, 211-236; source/blender/modifiers/intern/MOD_decimate.cc; rna_modifier.cc:3405-3427; tests uv_layout_test.py, uv_layers_test.py, optimize_test.py. Not run by me |
| 5 | Groom tool inputs | **Scalars only, no maps.** Guide curves are the working route | groom.py:97, 285; mcp.py:1679 (groom), 1093 (scatter). See §7.4 |
| 6 | Shared GPU lock with Direct3D | **None exists.** ProviderPool runs 2 jobs at once; no lock file or per-hardware semaphore; the adapter's only lock is internal to its stats | scripts/modules/blinder/providers.py:226-266; scripts/blinder_agent_kit/providers/direct3d_v3.py:788. Cycles-on-GPU renders bypass the pool: how they pick a device is not checked (render.py:153 probe) |
| 7 | ffmpeg on SteamBox | **[r2]** SteamBox has `/usr/bin/ffmpeg` n9.1 (libx264, h264/hevc/av1_nvenc, libvpx/vp9, gif); Blinder will not use it in v1. Blinder does not need it: its package links an FFmpeg movie writer (mp4, mov, apng) | scripts/modules/blinder/movie.py; mcp.py:961; tests/blinder/ffmpeg_encode_test.py; .github/workflows/blinder-agent.yml (FFmpeg library fetch). webm and gif absent; libvpx in the linked build: not checked |
| 8 | nvidia-smi on SteamBox | **[r2]** SteamBox has `nvidia-smi`, driver 620.85.02, 12,227 MiB (reported, not run by me). Only the Direct3D adapter calls it today | direct3d_v3.py:759-775 |
| 9 | Armature support | **Yes, extensive** (create, skin bind, IK/aim/copy, pose bake, USD skin, gait, pose LOD). Templates, joint placement and auto weights do not exist | mcp.py:1312; production.py:292, 374, 635, 661, 687; tests/blinder/rigging_test.py and the list in §8.1 |

Still **not checked** after this review: glTF multi-UV-set export limits; whether the linked FFmpeg has libvpx; whether main bundles Manifold as a boolean solver (`boolean.py` defaults to EXACT); QuadriFlow run-to-run determinism across thread counts; how Cycles GPU rendering would take a lease; macOS CI coverage of these tests; GPU timings on SteamBox.

### 10.10 Overlap with existing tools **[r1]**

| New | Existing code it must reuse | What is genuinely new |
|---|---|---|
| `mesh_stats` | `inspect_mesh_geometry` (inspect.py): counts, manifold/boundary/non-manifold/wire edges, degenerate faces, components, area, signed volume, bounds, UV stretch/overlap/texel density; `blinder_qa_validate` (presets, budgets); `blinder_spatial_check` (cross-object) | per-part table, floaters, hole loops, self-intersection, curvature stats, bands, symmetry (via sculpt kernels) |
| `mesh_compare` | `blinder_compare_gltf_lod` (files, sampled distance); `blinder_sculpt_measure compare` (same vertex order) | live objects across different topologies, per-region error |
| `contact_sheet` | `blinder_render_multiview` (views of one target set, unlabeled sheet); `render_view` modes | N objects, identical setup, labels, scale bar, new modes |
| `ref_compare` | `blinder_compare_images`, `render_view compare_to`, `blinder_reference`, `blinder_project_silhouette`, `blinder_fit_cameras` | proportions, landmarks, per-region error, overlay/onion |
| `sweep` | `blinder_submit_job`, `job_status`, `cancel_job`, `providers` (ProviderPool); the Direct3D provider job (`direct3d_v3.py`) | grid/random expansion, resume file, ranking, report |
| `mesh_repair` | `blinder_optimize_mesh` (cleanup, repair, decimate, remesh, lod_chain), `blinder_remesh`, `blinder_boolean` | floater rules, hole fill, self-intersection fix, guards, bisection retry |
| `retopo` | `blinder_remesh`, `blinder_transfer_anchors`, bake path (`bake.py`, `bake_cage.py`, `blinder_bake_geometry`, `blinder_bake_pbr`) | gates, prep, projection, UV and bake chain |
| `uv_pipeline` | `blinder_uv` actions; UV checks in `inspect_mesh` and `qa_validate` | presets and one declarative call |
| `ref_maps` | `blinder_project_reference`, `blinder_sample_paint`, `blinder_scan_surface`, `blinder_extract_mask` | length, direction, density, confidence |
| `autorig`, `pose` | `blinder_rig`, `blinder_add_ik`, `add_aim`, `add_copy`, `blinder_bake_pose`, `blinder_bind_usd_skin`, `blinder_retarget_gait`, `blinder_derive_pose_lod` | templates, joint placement, auto weights, pose library, pose-from-image |
| groom adapters (tool 7) | `blinder_groom`, `blinder_groom_guides`, `blinder_hair_cards`, `blinder_fur_shells`, `blinder_scatter` | guide-curve generation from maps |
| generators (tool 4) | the direct3d provider jobs, `blinder_import_asset generator:"direct3d"` | none: sweep is a caller |

### 10.11 MCP registration shape **[r1]**

- Each tool is one entry in the `production.TOOLS` table: `Operation("module.function", description, properties, required, read_only=...)` (production.py). `mcp.py` lists them automatically (mcp.py:2004, 2412); there is no second registration. The call runs on the worker through `worker.dispatch` and the function receives the arguments as keyword arguments.
- Arguments pass `validate_instance` (scene_ir_schema.py:34-146): `type, enum, const, required, additionalProperties, items, minItems/maxItems, minimum/maximum, minLength, oneOf, anyOf, allOf, not, if/then, $ref`. No `pattern` or `uniqueItems` found: do not rely on them. The top level is `additionalProperties:false`; **nested objects must say so themselves**. Discriminated unions (`action`, `Region`, `Guide`) use `oneOf` with a `const` tag.
- Descriptions list every enum value and name the valid choices in errors (blinder-coding-agent-workflow rule). Unknown keys fail loudly naming the valid keys.
- Tools that only read (`mesh_stats`, `mesh_compare`) set `read_only=True`; tools that write images, attributes or files do not. Whether production tools can declare destructive/idempotent hints the way `_tool_def` does: **not checked** (mcp.py:2004 not read in full).
- Results are summaries plus file paths. Images come back inline only through the existing `render_view` inline mechanism. No result carries a raw array.
- The envelope, `request_id`, `dry_run` and error codes are sculpt unit 2's (`sculpt/run.py`). This spec adds codes only. Tool-list assertion tests (the ones that count tools) are updated in the same PR as each tool: 140 + 11 = 151 when all land.
- Long jobs: scene work is synchronous with `timeout_s`. Anything slower than a worker call goes through the provider protocol (`submit_job` and friends), never a thread inside the worker.

### 10.12 USD / glTF round trip **[r1]**

Every tool that changes a mesh, UVs or a rig ships a round-trip test through both writers. Facts first:

- **Shape keys and modifiers:** export profiles set `export_apply: True` (export.py:35, 59, 87, ...). The glTF add-on documents that applying modifiers (except armatures) prevents exporting shape keys (scripts/addons_core/io_scene_gltf2/__init__.py:762-766). **Rule:** a tool writes its result into mesh data, never leaves a Decimate, Remesh, Weld or Mirror modifier on an exported mesh; a tool that creates shape keys needs a GLB test that finds the morph targets. Whether the exporter drops them only when a non-armature modifier exists: **not checked** (io_scene_gltf2/blender/exp nodes code not read).
- **Skins, glTF:** JOINTS_0/WEIGHTS_0 carry 4 influences unless `export_all_influences` (add-on __init__.py:1016, 1396). `blinder_autorig` and `blinder_rig bind_skinned` default `max_influences = 4` and the checks report `GLTF_INFLUENCE_LIMIT` when more than 4 are present, with renormalised weights. Rest-pose bone scale must be 1 (gltf_bone_scale_test.py exists). `export_skins` is true in the profile at export.py:101; the other profiles were **not checked**.
- **Skins, USD:** UsdSkel comes from the writer's armature and shape-key options (usd_writer_mesh.cc:175-185). `blinder_bind_usd_skin` authors a skeleton directly on a stage. Tests: usd_deform_test.py, usd_morph_test.py, gltf_vertex_skin_test.py.
- **UVs, USD:** written as primvars (usd_writer_mesh.cc:158); `rename_uvmaps` maps the active map to `st` for materials (usd_writer_material.cc:1826). **Rule:** the colour UV set is named `UVMap` and is active; extra sets (`Lightmap` from `blinder_uv lightmap`) keep their name. Multi-set glTF export limits: **not checked**.
- **UVs, glTF:** vertices split at UV seams, so exported vertex counts exceed mesh counts. Tests compare positions and UV per face corner, never counts.
- **Topology change:** QuadriFlow drops UVs and attributes (remesh.py documents it; the operator's `preserve_attributes` is forced off). `blinder_retopo` must run `uv_pipeline` and bake afterwards, or return `UV_LOST` so the agent knows.
- **Custom attributes:** the glTF add-on exports custom attributes only with a leading underscore; the USD writer skips dot-prefixed attributes. `ref_*` and `stat_*` stay internal; an export copy named `_REF_COLOR` and so on is opt-in.
- **Tangents:** normal maps baked by tool 6 are MikkTSpace; gltf_tangent_audit_test.py is the pattern. Exported tangents are off in the profiles (not read in all of them).

**Proof pattern:** build a procedural skinned fixture, export GLB and USDZ, re-read with the CI readers (the usd-core venv in blinder-agent.yml and plain JSON for glTF), and assert: joint count and names, per-vertex influence count ≤ limit, weight sums 1 ± 1e-4, inverse bind matrices, UV per face corner within 1e-5, morph target count. A numpy linear-blend-skinning evaluation of a posed copy must match the exporter's skinned positions within 1e-4 m, which is the check that `blinder_pose`'s evaluator means the same thing as the exporters. New rows are added to the interchange evidence matrix (tests/blinder/interchange_evidence.py, coverage_registry.py); their exact shape was not read.

### 10.13 Determinism and CI test plan **[r1]**

- **Determinism contract:** numpy kernels use PCG64 seeded by (`seed`, step index), process in sorted index order, and never depend on thread count. Same input and same seed give the same `result_hash` (quantized output) on one platform; across linux_x64, linux_arm64 and macos_arm64 only tolerance-level equality is promised. This mirrors sculpt §11/§20.
- **Native steps are not promised bit-identical:** QuadriFlow takes `seed` but repeat-run equality across thread counts was not checked; voxel remesh and Decimate likewise. Tests assert face counts, quad ratio, Hausdorff and topology, not vertex positions. Same-platform repeat equality is tested once and recorded as an observation, not a gate, until it holds.
- **Provider results:** the pool caches only providers registered with `deterministic: true` (providers.py:262-266); otherwise each job gets a fresh key. Sweep resume and cache therefore use the sweep's own key (provider version, params, input hash) and do not rely on the pool cache.
- **CI:** tests live in tests/blinder/*_test.py, are MCP-driven, and run through run_suite.py in the Linux x64 blinder_agent_full job (the workflow runs the suite with `--include-all`, blinder-agent.yml:668). macOS runs of these tests: **not checked**. Fixtures are procedural. GPU is unavailable on the runner, so provider tests use a fake provider via `BLINDER_PROVIDERS` (the providers_test.py and direct3d_provider_test.py pattern) and the GPU lease is tested with two fake `hardware: "gpu"` jobs. Real Direct3D, 4M-triangle and torch runs are manual SteamBox runs noted in the PR (SteamBox is being reorganized: none are scheduled by this spec).
- **Per-tool proof classes:** numeric (analytic answer: sphere, torus, box volumes and areas), behavioural (guards, dry_run bit-equality, error codes naming valid choices), round trip (§10.12), pixel (texture_pixels_test.py pattern for render modes and sheets), and tool-list assertions.

### 10.14 New dependencies and licenses **[r1]**

| Need | Source | License | Decision |
|---|---|---|---|
| Arrays, FFT, LAPACK-free linear algebra | numpy 2.3.4, already built (build_files/build_environment/cmake/versions.cmake:491) | BSD-3-Clause | none |
| BVH, KD-tree, bmesh, OpenVDB voxel, QuadriFlow, Decimate, UV ops | in-tree Blender code | GPL-2.0-or-later (upstream headers kept), QuadriFlow MIT | none |
| Movie writing (mp4, mov, apng) | linked FFmpeg, fetched in CI (blinder-agent.yml) | LGPL/GPL per build flags: **not checked** which flags the fetched build uses | none new |
| Sparse linear solves (harmonic hole fill, diffusion of weights, LSCM) | not available: **no scipy in main** (grep of scripts/modules/blinder, tests, workflow: no hit; sculpt spec §22 agrees) | scipy would be BSD-3-Clause, tens of MB | **[r2] Mike decided: no scipy.** Matrix-free CG in numpy (as the spec already says); numpy-only throughout |
| Text for labels | numpy bitmap font in the repo | public-domain 8x8 font or one drawn in-repo (license to be named in the PR) | none; no PIL, no system fonts |
| Body templates for autorig | data files in the repo | written in-repo | none |
| Learned retopo or other model weights (§6.6) | external | per model | out of v1; large, separate decision |

**[r2]** No large library is required for v1. scipy is not added (Mike).


---

## 11. Staged build priority

Ordered by reuse (what later tools and the sculpt plan lean on) and by risk. Each stage is a few PRs; every PR is one tool or one shared piece, with its tests, and none deletes code.

- **Stage 0, shared pieces (1-2 PRs):** **[r1]** envelope/error helpers come from sculpt unit 2, not here; this stage is the render-mode registry (T1), the ProviderPool GPU lease (T2), common types (`MeshRef`, `View`, `ContactSheetParams`), the fixtures module. Smallest PR first; nothing user-visible.
- **Stage 1, measure and see (cheap, every asset uses them):**
  1. Tool 1 `mesh_stats` then `mesh_compare` (after sculpt unit 1 merges; they share its kernels).
  2. Tool 2 `contact_sheet` only (**[r1]** no turntable tool). The render modes come from T1.
  3. Tool 3 `ref_compare` with CPU fit and metrics; GPU fit waits for the helper (sculpt unit 19).
- **Stage 2, clean and run at scale:**
  4. Tool 5 `mesh_repair`: floaters, non-manifold, holes, normals first; then decimate with guards; then self-intersection fixes once test 1.7-g passes; then `remove_internal`.
  5. Tool 4 `sweep`: `plan`/`start`/`status` with the fake provider and the Direct3D provider; then rank/report; cross-sweep cache last.
- **Stage 3, topology and appearance:**
  6. Tool 6 `retopo` (QuadriFlow path, prep, projection, quality gate), then `uv` and bake integration, then LODs. **[r2]** the QuadriFlow density field (T9b) comes first, then `retopo`; the learned hook comes later.
  7. Tool 7 `ref_maps`: color and confidence first; then direction; then length from silhouettes; density; then textures and `to_groom` against the real groom tools. Depends on UVs from tool 6 for textures only.
- **Stage 4, motion:**
  8. Tool 8 `autorig` and `pose` (**[r1]** over the existing rig tools): templates and joint placement, weights and LBS, checks, pose library and IK, then posed-sculpting `to_rest`, then pose-from-image (keypoints supplied) and groom-in-motion tests.
- **Stage 5, GPU and learned:** torch helper kernels for the stats/compare sampler, ref-maps texel sampling, batched pose evaluation, and differentiable fit (shared with sculpt unit 9 and 19); a learned retopo backend through the §6.6 interface; per-region density.

Rationale: stage 1 is what every other tool and every sculpt PR verifies with (a verification layer first). Stage 2 makes generator output usable and turns trial and error into a ranked run. Stage 3 is the heavy domain work and depends on clean meshes. Stage 4 has the most new surface area (rig primitives exist; templates, joint placement, auto weights and a pose library do not), so it goes last and starts with the pieces sculpt and groom need.
