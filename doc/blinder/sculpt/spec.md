<!--
SPDX-FileCopyrightText: 2026 Blinder Contributors
SPDX-License-Identifier: GPL-3.0-or-later
-->

# Changelog (v2.2, decisions, 2026-12-15)

Decisions that were open are now fixed. Changes tagged **[v2.2]**. Earlier drafts are not in this repository. The implementation plan is doc/blinder/sculpt/plan.md.

- GPU: a torch helper outside Blinder, in its own process through the provider protocol, the way Direct3D-V3 runs. Not bundled. It has its own venv under /opt (for example /opt/blinder-sculpt-accel), configured the way /etc/blinder/direct3d.json is, and must not use the Direct3D venv. Reference only: that venv has torch 2.14.1+cu130 with CUDA 13.0 working on the RTX 5070; warp is not installed. Whether CI may download a torch-CPU wheel for the parity test is still open (§16.1, §19.1, §24).
- Tools: v1 ships all 9 tools in §2. Removed the v2.1 cut to 3 tools and the deferred-recipe wording (§2, §14.6, §19.5, §21).
- Layer export: exports bake the enabled layers into the mesh by default; shape keys are optional (§19.2, §22).
- Part regions: `part` resolves to a vertex group of that name, for now. No parts tool. Scene IR `blinder_group_*` is no longer a fallback (§4.5, §15, §20).
- GPU proof: manual runs on SteamBox. No self-hosted GPU runner (§24, §25).
- Unit 1 (`blinder_sculpt_measure`) is written self-contained in the plan. Mike authorized that PR on 2026-12-15.

# Changelog (v2.1 review, 2026-12-15)

Grounded against main at 0f31bea0. Edits in the body are tagged **[v2.1]**. Implementation plan: doc/blinder/sculpt/plan.md.

- Fixed: there is no .blend in Blinder. Layer metadata, fields and recipes now live on the mesh (attributes + object custom property) and in Scene IR (.blinder.json), not in a .blend file (§11.1, §14.6, §19.5).
- Fixed: `blinder_parts` is not an MCP tool (only Godot cell metadata uses that name). Part regions resolve from vertex groups and Scene IR group attributes (`blinder_group_*`) until a parts tool exists (§4.5, §15). **[v2.2]** Decision: vertex groups only, no parts tool.
- Fixed: checkpoints are memfile undo steps (worker.py `_create_checkpoint`: `undo_push`, names at most 63 UTF-8 bytes, old steps evicted by the undo step limit). They store the scene, not "layer deltas only" (§11.3).
- Fixed: no GPU compute stack exists today. The only GPU code is Cycles CUDA/OptiX/Metal kernels (tests/blinder/gpu_kernels_test.py). numpy is the only bundled numeric library (build_files/blinder/package_release.py). CI runners have no GPU, so GPU parity cannot be a CI gate (§16, §24).
- Fixed: the device enum lacked Apple GPU; macos_arm64 is a supported platform. Added "mps" (§2.1, §16.1).
- Fixed: "or Blender cloth" in drape: the mass-spring solver is not in this build (blinder_cloth_drape description). Curve-object paths deferred.
- Changed: async and request_id idempotency deferred. Scene edits run on the scene thread; long GPU work goes through the existing provider job tools (providers.submit/status/cancel) instead of a ninth tool (§2, §14.4).
- Changed: v1 ships 3 tools (blinder_sculpt, blinder_sculpt_measure, blinder_sculpt_layers). The other six stay as design targets (§2, §21). **[v2.2]** Reversed: v1 ships all 9 tools.
- Added: §20 what exists in the code today, §21 v1 MCP shape, §22 USD/glTF round-trip rules, §23 memory budget on 12 GB, §24 CPU/GPU parity and determinism, §25 test plan, §26 lean-mesh QA metrics, and a recommended answer for every §19 question.
- Added: a CPU-only fit_silhouette v1 (distance-field silhouette push) so the lean Direct3D case does not wait on a differentiable rasteriser or torch (§10, §19.1).

# blinder_sculpt — general-purpose sculpt tool spec (v2)

Status: proposal. Author: Blinder Contributors. Supersedes v1 (single-job draft, not in this repository).
Audience: whoever builds it in Blinder, and the agents that will call it.

## 0. Goals, non-goals, principles

**Goal.** Give an agent everything a pro sculptor does in a sculpt application, without a viewport, a mouse or pressure: add/remove/reshape mass, carve and stamp detail, pose, fit to goals (images, meshes, measurements), manage resolution, and move detail between meshes, with numbers and renders to verify each step. It must work from 100k to 20M+ triangles, on organic and hard-surface work, on meshes the agent made itself or got from outside AI generators.

**Non-goals (v1).** Interactive/realtime brushing, tablet input, texture painting (texture bake stays in the existing bake tools), cloth simulation as a product (we only expose a short settle step), rigging (we consume rigs).

**Principles.**
1. **Fields, not strokes.** A mouse sculptor gives a brush a position, a radius and a pressure. An agent gives *what* (a scalar field over the surface: region x falloff x filters) and *how* (an op with amounts in physical units). Strokes still exist (§6) for paths, but they are one way to define a field, not the core.
2. **Declarative and batchable.** One call = ordered op list = one layer = one undo step.
3. **Physical units.** Meters by default; relative units allowed (§3.1). No unitless strength without a unit-bearing alternative.
4. **Every call verifies itself.** Stats, guards, and optional renders come back in the same response (§12).
5. **Non-destructive by default.** Edits go to named layers (§11). Destructive steps (remesh, boolean, bake-down) are explicit and checkpointed.
6. **Deterministic.** Same input + same seed + same params = bit-identical output on the CPU path on one platform; across devices and platforms, equal within the §24 tolerance. **[v2.1]** (§14.3, §24)
7. **CPU-correct, GPU-fast.** **[v2.1]** Every kernel has a numpy CPU reference that ships in the bundle and is what CI proves; the GPU path is an optional accelerator that must match it within tolerance (§16, §24). GPU-first still holds for the SteamBox speed targets, but correctness and the CI gate are CPU.
8. **Compose with Blinder.** Reuse parts, anchors, masks, cameras, checkpoints, renders (§15). Don't reimplement them.

## 1. Mental model

- **Target**: a mesh object (or a set of objects) plus a *topology epoch* (increments whenever vertex count/connectivity changes).
- **Field**: a named float per vertex in [0,1] (mask/region weight) or an int per face (face set). Fields are first-class, storable, renderable (§4).
- **Op**: a pure function (mesh, fields, params, seed) -> per-vertex displacement or new mesh. Ops never read the viewport.
- **Layer**: a stored result of a batch: a per-vertex delta (float3, object space) + strength + blend mode + the epoch it belongs to (§11).
- **Evaluation**: final positions = base + sum over enabled layers of (strength x delta x layer_mask). Ops inside one batch are applied sequentially on the evolving mesh, then collapsed into one delta.

## 2. Tool surface

Nine tools. **[v2.2]** v1 ships all nine: `blinder_sculpt`, `blinder_sculpt_mask`, `blinder_sculpt_layers`, `blinder_sculpt_measure`, `blinder_sculpt_topology`, `blinder_sculpt_transfer`, `blinder_sculpt_brush`, `blinder_sculpt_recipe`, `blinder_sculpt_job`. They arrive over several PRs (see doc/blinder/sculpt/plan.md); units 1-5 are still the first slice. Topology wraps the existing `blinder_remesh` and voxel remesh. `blinder_sculpt_job` fronts provider-protocol runs of the torch helper (§14.4). All take `object` (name) unless noted. All return the envelope in §12.1. Request-id idempotency is deferred (it needs a result store).

| Tool | Purpose |
|---|---|
| `blinder_sculpt` | apply an ordered op list (the main tool) |
| `blinder_sculpt_mask` | create/edit/inspect/render named fields: masks and face sets |
| `blinder_sculpt_layers` | list, reorder, set strength/mask/blend, mute, merge, bake, convert to/from shape keys |
| `blinder_sculpt_measure` | read-only analysis: measurements, region stats, resolution advice, symmetry, A-vs-B diff |
| `blinder_sculpt_topology` | multires levels, dynamic topology, remesh, decimate, with layer transfer |
| `blinder_sculpt_transfer` | bake high->low maps, project detail between meshes, transfer layers/masks across topologies |
| `blinder_sculpt_brush` | define/list/preview reusable stamps, alphas, noise recipes, profile curves |
| `blinder_sculpt_recipe` | save/list/run parametrised op lists (macros) |
| `blinder_sculpt_job` | status/cancel/result for async runs (§14.4) |

Python escape hatch: the same kernels are importable in `blinder_run_python` as `blinder.sculpt` (ops, fields, solvers). Anything the declarative API can't express gets prototyped there first. Unit 1 exports `blinder.sculpt.measure`.

### 2.1 blinder_sculpt

```ts
blinder_sculpt({
  object: string,                      // or objects: string[] for multi-object ops (booleans, fit_mesh)
  ops: Op[],                           // ordered; see §5-§10
  layer?: string | {name: string, mode?: "new"|"append"|"replace", strength?: number, blend?: "add"|"max"|"override"},
                                       // default: new layer named "sculpt_<n>"; "append" adds to an existing one
  symmetry?: Symmetry,                 // default for all ops; per-op override allowed (§7)
  topology?: "keep" | "auto",          // "auto" lets the tool refine locally if resolution is insufficient (§8.4). default "keep"
  guards?: Guards,                     // §13
  verify?: Verify,                     // §12.2
  dry_run?: boolean,                   // compute everything incl. stats and optional previews, commit nothing. default false
  seed?: number,                       // default 0; per-op seed derives from (seed, op index)
  device?: "auto"|"cuda"|"mps"|"cpu",  // default auto. [v2.1] "mps" for macos_arm64; auto = cpu when no accelerator is configured
  vram_budget_mb?: number,             // default 6000; hard cap for this call
  threads?: number,                    // CPU threads, default 4 (SteamBox rule: never above 4 unless told)
  on_error?: "abort"|"skip_op",        // default "abort" (all-or-nothing, mesh untouched)
  timeout_s?: number,                  // [v2.1] same meaning as other Blinder tools; replaces async in v1 (§14.4)
  request_id?: string,                 // [v2.1] echoed and used in the checkpoint name only; not an idempotency key in v1
  checkpoint?: boolean | string        // default true when not dry_run: auto-checkpoint before apply (§11.3)
})
```

Common fields on every Op:

```ts
type OpBase = {
  op: string,                          // op name
  id?: string,                         // referenced by later ops ("use_mask_from": "id")
  region?: Region,                     // §4; default: whole object, minus guards.keep_out
  strength?: number,                   // 0..1 blend of the op's effect (1 = full); default 1
  falloff?: Falloff,                   // §4.7, default {curve:"smooth"}
  symmetry?: Symmetry | "inherit",
  space?: "object"|"world"|"local",    // for vectors/planes; default "object"
  seed?: number,
  label?: string                       // shown in stats and reports
}
```

## 3. Common types

### 3.1 Units

```ts
type Length = number                       // meters, in the target's object space
            | {rel: number}                // fraction of object bbox diagonal
            | {edges: number}              // multiples of local mean edge length (resolution-aware brush size)
            | {px: number, camera: string} // size as seen from a calibrated camera at the region centre
type Vec3 = [number, number, number]
type Point = Vec3 | {anchor: string} | {raycast: {origin: Vec3, dir: Vec3}} | {vertex: number}
           | {uv: [number, number]} | {part_centroid: string} | {landmark: string}
           | {offset: Vec3, from?: Point}   // relative: "from" (default: the op's source point) plus a vector
```

Unit 1 implements `number` and `{rel: number}` only, in mesh local coordinates. Object scale is not applied. Amount-bearing params always have a unit-explicit form (`amount_m`, `amount_rel`, `angle_deg`, `volume_pct`) so an agent never guesses a scale.

### 3.2 Symmetry

```ts
type Symmetry =
  | "none"
  | "auto_x" | "auto_y" | "auto_z"
  | {mirror: {plane: {point: Vec3, normal: Vec3} | "x"|"y"|"z", tolerance?: Length,
              mode?: "copy_left_to_right"|"copy_right_to_left"|"both"}}
  | {radial: {axis: Vec3, origin?: Vec3, count: number, offset_deg?: number}}
  | {tiled: {step: Vec3, count: [number, number, number]}}
  | {combo: Symmetry[]}
```

Symmetry applies to the *field* (region mask is mirrored, then op runs), so asymmetric topology still works. Vertex correspondence is by closest-point across the plane with a tolerance; unmatched verts are reported in `stats.symmetry.unmatched`. Plane auto-detect returns the plane it chose.

Unit 1 measure accepts `"x" | "y" | "z"` or `{plane: {point, normal} | "x"|"y"|"z", tolerance_m?: number}`. Axis planes pass through the bounding-box centre. Default tolerance is 0.001 m. Unmatched means the nearest mirrored vertex is farther than the tolerance.

## 4. Region targeting (fields)

A **Region** is a boolean-algebra expression producing a per-vertex weight in [0,1]. Stored fields (`{field: "name"}`) are reusable across calls. Unit 1 implements the subset in §21.

```ts
type Region =
  | {all: true}
  | {volume: Volume}
  | {geodesic: {seeds: Point[], radius: Length, metric?: "surface"|"edge_graph"}}
  | {anchor: string, radius: Length, geodesic?: boolean}
  | {part: string | string[]}
  | {vertex_group: string}
  | {face_set: number | number[]}
  | {projected: ProjectedMask}
  | {attribute: AttributeMask}
  | {noise: NoiseSpec}
  | {gradient: {from: Point, to: Point, curve?: Falloff}}
  | {path_band: {path: Path, width: Length}}
  | {field: string}
  | {not: Region} | {and: Region[]} | {or: Region[]} | {sub: [Region, Region]}
  | {blur: {region: Region, radius: Length}} | {grow: {region: Region, by: Length}} | {shrink: {region: Region, by: Length}}
  | {sharpen: {region: Region, contrast: number}}
  | {exclude: string[]}
```

Unit 1 anchor is the barycentric object returned by `blinder_spatial_raycast` (face, triangle, vertices, loops, barycentric), plus a sibling `radius`, not a string name. `part` is one vertex-group name.

### 4.1 Volumes

```ts
type Volume =
  | {sphere: {center: Point, radius: Length}}
  | {ellipsoid: {center: Point, radii: [Length, Length, Length], rotation_deg?: Vec3}}
  | {capsule: {a: Point, b: Point, radius: Length}}
  | {box: {center: Point, size: [Length, Length, Length], rotation_deg?: Vec3}}
  | {cylinder: {a: Point, b: Point, radius: Length}}
  | {half_space: {point: Point, normal: Vec3}}
  | {object: string, mode?: "inside"|"within", distance?: Length}
  | {sdf_union: Volume[]}
```

Unit 1 volumes use numeric or `{rel}` centres and sizes, axis-aligned, no rotation. Hard inequalities (weight 1 inside, 0 outside, unless falloff is set):

- sphere: distance to centre <= radius
- ellipsoid: sum of ((p - centre) / radii)^2 <= 1
- capsule: distance to segment ab <= radius
- box: abs(p - centre) <= size/2 on each axis (size is the full edge lengths)
- half_space: dot(p - point, unit normal) <= 0 (the normal points out of the kept side)

### 4.2 Geodesic

Distance over the surface, so an edit near a thin gap can't leak across it. Bounded: only computed out to `radius`, so cost scales with region size, not mesh size. Method: bounded fast-marching / heat-method on a local patch; `edge_graph` (Dijkstra) is the cheap mode. Euclidean regions are the default when `geodesic` is omitted. Not in unit 1. Unit 1 grow/shrink/blur use edge-graph distance.

### 4.3 Image/camera-projected masks

```ts
type ProjectedMask = {
  camera: string,
  mask: string,
  mode?: "front_facing"|"through"|"visible_only",
  feather_px?: number,
  invert?: boolean
}
```

Not in unit 1.

### 4.4 Attribute masks

```ts
type AttributeMask = {
  kind: "curvature_mean"|"curvature_gaussian"|"cavity"|"convexity"|"ao"|"thickness"|"slope"|"height"|"normal_dir"|"edge_sharpness"|"dist_to_boundary"|"valence"|"face_area"|"texture",
  scale?: Length,
  range?: [number, number],
  invert?: boolean,
  direction?: Vec3, cone_deg?: number,
  height_band?: {axis?: Vec3, min: Length, max: Length},
  texture?: {image: string, uv?: string, channel?: "r"|"g"|"b"|"a"|"luma"}
}
```

Not in unit 1.

### 4.5 Semantic parts and anchors

**[v2.1]** There is no `blinder_parts` tool. **[v2.2]** `part` resolves only to a vertex group of that name; otherwise PART_NOT_FOUND with the available vertex group names. No parts tool. `anchor` in unit 1 is the barycentric hit from `blinder_spatial_raycast` / surface_anchor.py, evaluated in object space. A stale triangle, face, or loop index is ANCHOR_INVALID.

### 4.6 Face sets

Int per face (0 = none). Not in unit 1.

### 4.7 Falloff

```ts
type Falloff = {
  curve?: "smooth"|"smoother"|"sphere"|"root"|"linear"|"sharp"|"constant"|"inverse_square"|"gauss"|
          {points: [number, number][]},
  radius?: Length,
  hardness?: number,
  inner_radius?: Length
}
```

Unit 1 falloff, optional on volume, anchor, grow, and shrink: `curve` is `smooth`, `linear`, or `constant`; `hardness` is 0..1 (plateau fraction). `t = 0` at the centre and `t = 1` at the outer boundary; weight is 0 for `t > 1`. `smooth` is smoothstep. A half-space falloff softens across a band of width `(1 - hardness) * bbox_diagonal` centred on the plane.

### 4.8 Mask tool: blinder_sculpt_mask

Not in unit 1. See the plan, unit 8. Masks are stored on the mesh as float point attributes and carried across remesh via §8/§9 transfer.

## 5. Operation catalogue: shape ops

Not in unit 1. Params below are in addition to OpBase. "Dir" = direction spec: `"normal"|"avg_normal"|"view:<camera>"|Vec3|{toward: Point}|{away_from: Point}|{along_path: Path}`.

### 5.1 Add / remove mass

| Op | Params | Notes |
|---|---|---|
| `draw` | `amount: Length, dir?: Dir (default normal)` | displace along dir; `amount` negative = carve |
| `clay` | `amount, plane?: "local_avg"|{point,normal}, accumulate?: boolean` | builds toward a local plane |
| `inflate` / `deflate` | `amount: Length` or `volume_pct: number` | along smoothed normals; `volume_pct` solves the amount |
| `blob` | `amount, roundness?: number` | inflate with a spherical bias |
| `offset` | `vector: Vec3, amount: Length` | constant-direction push |
| `fill` | `level?: "surround"|Length, max_depth?: Length, scale?: Length` | raise concavities |
| `scrape` | `plane?, max_depth?` | lower convexities |
| `thicken` / `shell` | `thickness: Length, direction: "out"|"in"|"both", cap?: "keep"|"close"` | topology changing; bumps epoch |

### 5.2 Crease, flatten, plane

| Op | Params |
|---|---|
| `crease` / `pinch` | `path?: Path, depth: Length, pinch: number, profile?: "v"|"round"|"u"|{points}, sharp_edge?: boolean` |
| `flatten` | `plane?: "fit"|{point,normal}, amount?: 0..1` |
| `planarize` | `angle_tol_deg, min_area?` |
| `trim` | `plane|path|object, side: "keep_front"|"keep_back", fill?: boolean, edge_blend?: Length` |
| `level` | `axis, target: Length|"mean"` |

### 5.3 Move, deform

| Op | Params |
|---|---|
| `grab` | `delta: Vec3` or `from: Point, to: Point`, `mode?: "rigid"|"elastic"` |
| `snake_hook` | `path: Path, pull: Length, twist_deg?, taper?: 0..1` |
| `scale_region` | `pivot: Point|"centroid"|"anchor:<name>", scale: number|Vec3, frame?: "object"|"region_pca"` |
| `rotate` / `twist` / `bend` | `axis: Vec3|Path, pivot, angle_deg, profile?: Falloff` |
| `pose` | `chain, rotations, fk?, ik?, stiffness_falloff?, preserve_volume?` |
| `stretch_to` | `handles, rigidity: 0..1` |
| `lattice` | `lattice, moves` |
| `displace_along` | `field, dir: Dir, scale: Length` |

### 5.4 Smoothing and detail control

| Op | Params |
|---|---|
| `smooth` | `method: "laplacian"|"cotan"|"taubin"|"hc"|"bilateral"|"volume_preserving", iterations, lambda?, mu?, preserve?` |
| `detail_smooth` | `cutoff: Length, strength?: 0..1, preserve_sharp_deg?, method?: "bilateral"|"frequency_split"` |
| `band_gain` | `bands: {wavelength: [Length, Length], gain: number}[]` |
| `relax` / `slide` | `iterations, mode: "tangential"|"topology"|"curvature_adaptive"` |
| `denoise` | `sigma: Length, edge_preserve: number` |
| `sharpen` | `amount, scale` |
| `project_to_surface` | `target: object, max_distance?` |

### 5.5 Boolean, SDF, topology-edit ops

| Op | Params |
|---|---|
| `boolean` | `other, mode, k?, engine?: "exact"|"sdf", result?` |
| `sdf_round` | `radius: Length, mode: "open"|"close"|"both"` |
| `fill_holes` | `max_boundary: Length, method: "flat"|"smooth"|"curvature"` |
| `remove_floaters` | `min_tris?, min_volume?, keep: "largest"|"n_largest"` |
| `extrude_set` | `face_set, amount, taper?, inset?` |
| `extract` | `region -> new object` |

### 5.6 Cloth / boundary-style ops

| Op | Params |
|---|---|
| `cloth_fold` | `pins, tension_dir?, fold_count?, amplitude, wavelength, sharpness, seed` |
| `drape` | `colliders, pins?, gravity?, steps, stiffness, thickness` (**[v2.1]** no cloth solver exists in this build) |
| `wrinkle` | `direction_field, spacing, depth, region` |
| `boundary_smooth` / `boundary_offset` | `iterations, amount` |
| `border_thicken` | `thickness, rounded?` |

## 6. Strokes, stamps and procedural detail

Not in unit 1. Paths, stroke/stamp ops, brush definitions, and procedural noise ops are plan units 11 and 18. See those units for the v1 file list. The full catalogue (paths, BrushDef, NoiseSpec, noise_displace, scatter_stamp, pattern, erode, strata, fracture, wear, displace_image) stays the design target.

## 7. Symmetry details

See §3.2. Extra ops, not in unit 1: `symmetrize` `{plane, direction}` (make geometry exactly symmetric; reports max/mean asymmetry before and after), `mirror_copy`, `break_symmetry`.

## 8. Resolution, multires, dynamic topology

Not in unit 1. `blinder_sculpt_topology` is plan unit 15. Epochs bump on connectivity change. Resolution advice: `min_feature = 2.5 x local mean edge length`. `blinder_sculpt_measure` will expose `resolution_advice` when that unit lands. Unit 1 reports `mean_edge_m` so a caller can compute the advice itself.

## 9. Detail transfer, baking, projection

Not in unit 1. `blinder_sculpt_transfer` is plan unit 16. It reuses bake.py and bake_cage.py.

## 10. Goal-driven ops (solvers)

Not in unit 1. `fit_silhouette` v1 is plan unit 5 (CPU distance-field push using `reconstruct.project_silhouette`). Later solvers: `fit_mesh`, `fit_depth`, `match_measurements`, `retarget_proportions`, `match_volume`, `match_curve`. A goal op refuses to commit if the loss got worse unless `allow_worse: true`.

Unit 1 `MeasureDef` is the subset the measure tool implements now:

```ts
type MeasureDef =
  | {distance: [Point, Point]}                 // Point is [x,y,z] or {vertex: index}
  | {volume: {region?: Region}}                // whole object when region omitted
  | {area: {region?: Region}}
  | {width: {region?: Region}}                 // bbox extent along object X of weight > 0, or the whole mesh
  | {height: {region?: Region}}
  | {depth: {region?: Region}}
```

Units: distance, width, height, depth are `m`; area is `m2`; volume is `m3`. Volume results also include `volume_valid`.

## 11. Layers, undo, checkpoints

Not in unit 1. The measure tool does not write a checkpoint and does not change positions.

### 11.1 Layer data

**[v2.1]** Storage: the delta is an internal point attribute `.sculpt_layer_<name>` (dot prefix: the USD writer skips it and glTF only exports `_`-prefixed custom attributes, so exports stay clean); metadata is one JSON custom property `blinder_sculpt_layers` on the mesh. Names are capped by the 63-byte attribute limit. Shape keys are an export form only (§22).

### 11.2 blinder_sculpt_layers

Plan units 6 and 7. Actions: list, set, reorder, rename, delete, duplicate, merge, bake, to_shape_key, from_shape_key, diff.

### 11.3 Undo

**[v2.1]** Checkpoints are memfile undo steps (`worker.py` `_create_checkpoint` -> `undo_push`), named at most 63 UTF-8 bytes. Short names (`sculpt:<n>`). Layer-level undo is the primary undo; checkpoint restore is the fallback for epoch changes.

## 12. Verification and return schema

### 12.1 Envelope (every sculpt tool, later units)

```ts
{
  ok: boolean,
  request_id: string,
  committed: boolean,
  layer?: string, epoch: number,
  device: {used: "cuda"|"cpu", name: string, vram_peak_mb?: number, queued_ms: number, elapsed_ms: number, threads?: number},
  determinism: {seed: number, result_hash: string, base_hash: string},
  stats: Stats,
  per_op: {index: number, op: string, label?: string, elapsed_ms: number, verts_affected: number, max_disp_m: number, warnings?: Warning[]}[],
  warnings: Warning[],
  guards: {tripped: {guard: string, detail: string, action: "clamped"|"aborted"|"reported"}[]},
  renders?: {camera: string, mode: string, path: string, w: number, h: number}[],
  job_id?: string
}
```

Unit 1 returns a smaller object: `ok`, `object`, `mesh`, `warnings`, and only the sections that were requested (`region_stats`, `measure`, `band_energy`, `symmetry`, `compare`, `fields`). It does not return `committed`, `epoch`, or `device`. Errors are `{ok: false, error: {code, message, path, details}}`.

### 12.2 Stats and verify request

Later units. Unit 1 stats that exist today:

- `mesh`: vertex count, fan-triangle count, bbox min/max/diagonal_m, `closed` (every undirected triangle edge has incidence 2, and there is at least one triangle), `mean_edge_m`.
- `region_stats`: `verts_nonzero` (weight > 0), `verts_full` (weight >= 0.999), area of triangles whose three vertices have weight >= 0.5, bbox of weight > 0 vertices, signed volume of those triangles, `volume_valid` when that patch is closed or the region covers every triangle of a closed mesh, mean length of edges whose both ends have weight >= 0.5.
- `band_energy`: low-pass iteration count `n = min(64, round((cutoff_m / mean_edge_m)^2))`. `n = 0` when the cutoff or the mean edge is 0, and the low-pass is the original positions. Each step replaces every vertex by the average of its edge neighbours (isolated vertices stay). RMS of |position - low-pass| over vertices with weight > 0. A band `[a, b]` is low-pass(b) minus low-pass(a), same RMS. If the cap of 64 steps is hit, the response includes warning `SMOOTH_CAPPED`.
- `symmetry`: plane, max_error_m, mean_error_m, unmatched.
- `compare`: max_m, mean_m, p95_m (numpy quantile 0.95), verts_moved (distance > 1e-9 m). Same vertex count and order required.
- `fields`: vertex group names, and attribute names starting with `.sculpt_` or `sculpt.`.

Open-mesh volume returns the signed tetrahedron sum with `volume_valid: false` and warning `OPEN_VOLUME`.

## 13. Guards

Not in unit 1. The measure tool never writes, so there is nothing to clamp.

## 14. Agent ergonomics

### 14.1 dry_run and preview

Not in unit 1. The measure tool is always read-only.

### 14.2 Amounts the agent can reason about

`blinder_sculpt_measure` returns numbers before an op so the agent can pick sizes. Unit 1 parameters: `object`, `measure`, `region_stats`, `band_energy`, `symmetry`, `compare: {with: object name}`, `list_fields`.

### 14.3 Determinism and seeds

Unit 1 has no random draws. The same mesh and the same request return the same numbers on one platform.

### 14.4 Async

**[v2.2]** v1 includes `blinder_sculpt_job`. Not in unit 1. CPU measure runs synchronously on the scene thread.

### 14.5 Errors

Errors are data, not exceptions. Unit 1 codes: `INVALID_PARAM`, `OBJECT_NOT_FOUND`, `NOT_A_MESH`, `REGION_EMPTY`, `PART_NOT_FOUND`, `VERTEX_GROUP_NOT_FOUND`, `ANCHOR_INVALID`, `COMPARE_TOPOLOGY_MISMATCH`. Param errors list the valid enum values. Unknown nested fields are rejected, not ignored. A top-level unknown key is rejected by the MCP schema before the function runs.

### 14.6 Recipes

**[v2.2]** v1 includes `blinder_sculpt_recipe`. Not in unit 1. Recipes are JSON files. Built-ins ship later under scripts/.

## 15. Integration with existing Blinder tools

| Existing | Relationship |
|---|---|
| `blinder_edit_mesh` | stays for topology-level edits. Sculpt = field-driven deformation. Not used by unit 1. |
| `blinder_shape_key` | layers <-> shape keys, later. Not used by unit 1. |
| `blinder_wrap_surface` | kept for clothing-on-body shell fits. Not used by unit 1. |
| `blinder_remesh` + voxel remesh | topology tool delegates here later. Not used by unit 1. |
| `blinder_run_python` | `blinder.sculpt.measure` is importable. |
| `blinder_project_silhouette`, cameras, masks | input to `fit_silhouette` later. Not used by unit 1. |
| `blinder_spatial_raycast`, `blinder_track_anchors` | unit 1 anchor regions take the raycast hit unchanged. |
| vertex groups | the only source for `part` regions. |
| `blinder_checkpoint_*` | not used by unit 1. |
| `blinder_render_view` | later heatmap/mask modes. Not used by unit 1. |

### 15.1 Outside AI mesh generators

Typical defects the later tools must handle: floaters, non-manifold seams, thin shells, engraved detail and striations, lean mass, melted fine features, noisy surface, broken symmetry. Unit 1 only measures those (band energy, volume, symmetry, compare). It does not repair them.

## 16. Performance and scale

**[v2.1]** Thread cap: default `threads` is 4 on every platform. Unit 1 is numpy and does not take a thread count. Machine (SteamBox): i9-10900 (10C/20T, use at most 4 threads), 31 GB RAM, RTX 5070 12 GB. Rule: one heavy GPU job at a time. Unit 1 is not a GPU job.

### 16.1 Device model

- **[v2.1]** `cpu` = numpy in the Blinder process (always present). `cuda`/`mps` = torch in an external accelerator process, not bundled.
- **[v2.2]** Torch helper outside Blinder, separate process through the provider protocol like Direct3D, not bundled. Own venv under /opt (for example /opt/blinder-sculpt-accel), configured the way /etc/blinder/direct3d.json is. It must not depend on the Direct3D venv. `mps` applies to a macOS accelerator later. Unit 1 is CPU only.

### 16.2 Targets

Response times for editing ops are SteamBox targets for later units, not CI gates. Unit 1 on the test sphere (160 segments, 80 rings, about 25k triangles) is a single synchronous call.

### 16.3 Scale rules

Region-bounded work should scale with region size. Unit 1 blur walks the edge graph per vertex in Python and is intended for the region under test, not a multi-million-triangle mesh. Grow and shrink are the same graph walk.

## 17. Examples

Worked editing examples (hard-surface wear, terrain, facial proportion, lean Direct3D creature) are design targets for later units. They are not requests that `blinder_sculpt_measure` accepts. A measure call for the lean-mesh case, once a torso exists, is:

```json
{
  "object": "Torso",
  "region_stats": [{"part": "torso"}],
  "band_energy": [{"region": {"part": "torso"}, "cutoff_m": 0.10, "bands_m": [[0.01, 0.04], [0.04, 0.10]]}],
  "measure": [{"volume": {"region": {"part": "torso"}}}],
  "symmetry": "x"
}
```

## 18. Build plan and acceptance tests

Acceptance for unit 1 is tests/blinder/sculpt_measure_test.py, run by tests/blinder/run_suite.py in the Linux x64 `blinder_agent_full` job. CUDA acceptance numbers elsewhere in this spec are SteamBox evidence, not CI gates.

The original stage list (S0 core through S8 polish) is re-ordered by the plan: measure first, then smooth/detail_smooth/inflate, mirror, the lean-mesh export test, then CPU fit_silhouette. Layers follow. The GPU accelerator follows that.

## 19. Open questions, with recommended answers [v2.1]

1. **warp vs. torch.** Recommend: neither in the bundle for v1; numpy CPU first, then torch only, as an optional external accelerator. The provider protocol already runs a separate Python with its own torch for Direct3D-V3. Torch is BSD-3-Clause. Package impact: none for the release package. Whether CI may download a torch-CPU wheel is still open.
2. **Layer storage.** Recommend: internal point attribute `.sculpt_layer_<name>` is the truth; shape key is an export form. **[v2.2]** Exports bake the enabled layers into the mesh by default; shape keys are optional.
3. **Multires and layers.** Recommend: no multires in v1. Layers apply to the fixed mesh.
4. **Renderer for heatmaps.** Recommend: temporary color attribute plus the existing `blinder_render_view` path. Not checked for unit 1.
5. **Recipe storage.** Recommend: a recipe is a JSON file of the `blinder_sculpt` request. **[v2.2]** `blinder_sculpt_recipe` is in v1.

## 20. What exists in the code today [v2.1]

Checked on main 0f31bea0. "Not checked" means not verified.

| Need | What exists | Path |
|---|---|---|
| Sculpt editor / brushes | Deleted. Only unused brush asset files remain. | source/blender/editors/ |
| Sculpt BVH, dyntopo, multires internals | Still in blenkernel, renamed BLK_* | source/blender/blenkernel/intern/ |
| BVH / KD-tree | mathutils.kdtree, used by unit 1 symmetry | source/blender/python/mathutils/ |
| Voxel remesh | `optimize.remesh_voxel` | scripts/modules/blinder/optimize.py |
| Quad remesh | `blinder_remesh` (QuadriFlow) | remesh.py |
| Booleans | `blinder_boolean` | scripts/modules/blinder/boolean.py |
| Mesh edits | `blinder_edit_mesh` | mcp.py |
| Shape keys | `blinder_shape_key` | shape_keys.py |
| Anchors | barycentric surface anchors, `blinder_spatial_raycast` | surface_anchor.py, production.py |
| Cameras / silhouettes / masks | `blinder_project_silhouette`, `blinder_extract_mask` | production.py |
| Parts | no tool; vertex groups only | |
| Checkpoints | memfile undo steps; names at most 63 bytes | worker.py |
| Jobs / progress | provider protocol | providers.py, production.py |
| Tool registration | `Operation` table in production.py; MCP tools extend from it | mcp.py, production.py |
| Numeric libs | numpy bundled; no scipy, torch or warp | package_release.py |
| GPU | Cycles kernels only | tests/blinder/gpu_kernels_test.py |
| Tests / CI | tests/blinder/*_test.py via run_suite.py in Linux x64 blinder_agent_full | .github/workflows/blinder-agent.yml |

New code uses the production.py `Operation` pattern. Unit 1 registers `"blinder_sculpt_measure": Operation("sculpt.measure", ..., read_only=True)`.

## 21. v1 MCP shape [v2.1]

**[v2.2]** v1 ships all 9 tools (§2). The first slice (plan units 1-5) uses the measure tool and, later, the main sculpt tool.

Unit 1, implemented:

- `blinder_sculpt_measure` {object, region_stats?, measure?, band_energy?, symmetry?, compare?, list_fields?} read-only.
- Regions: all, volume (sphere, ellipsoid, capsule, box, half_space), vertex_group, part (vertex group), anchor (raycast hit plus radius), not/and/or/sub, grow/shrink/blur.
- Measures: distance, volume, area, width, height, depth.
- Unknown region or measure keys are rejected with the valid list.

Later, still in v1 but not this PR: `blinder_sculpt`, `blinder_sculpt_layers`, `blinder_sculpt_mask`, `blinder_sculpt_topology`, `blinder_sculpt_transfer`, `blinder_sculpt_brush`, `blinder_sculpt_recipe`, `blinder_sculpt_job`.

## 22. USD / glTF round-trip [v2.1]

Not exercised by unit 1, because the tool does not edit the mesh.

- **Default export = evaluated geometry.** **[v2.2]** Base + enabled layers baked into positions by default. Internal `.sculpt_*` attributes never export (dot prefix).
- **Layers as animation targets (optional):** `to_shape_key` writes a shape key; existing exporters write glTF morph targets and USD blend shapes.
- **Masks and fields:** opt-in export as `_sculpt_mask_<name>`. Off by default.
- **Import:** a sculpted mesh re-imported from GLB/USD comes back as plain geometry.
- **Topology:** sculpt ops in v1 never change vertex count or order, so UVs, shape keys, skin weights and material indices survive untouched.

## 23. Memory budget on 12 GB [v2.1]

Estimate, per vertex V (tris about 2V), float32 on GPU, float64 on the numpy CPU path:

| Tris | V | Working set (GPU, est.) | CPU numpy (est.) |
|---|---|---|---|
| 1M | 0.5M | ~70 MB | ~140 MB |
| 4M | 2M | ~0.3 GB | ~0.6 GB |
| 10M | 5M | ~0.7 GB | ~1.4 GB |
| 20M | 10M | ~1.4 GB | ~2.8 GB |

Unit 1 holds positions, fan triangles, and a directed edge CSR. It does not allocate a GPU buffer.

## 24. CPU/GPU parity and determinism [v2.1]

- CPU path: numpy, fixed op order. Unit 1 is this path.
- `result_hash` is a later-unit field. Unit 1 tests compare numbers with tolerance.
- Parity tolerance for later GPU ops: single-pass ops max |GPU - CPU| < 1e-6 x bbox diagonal; iterative ops < 1e-5 x bbox diagonal. inflate, clay, crease, pinch, offset, grab, scale_region, rotate, twist, bend, flatten, draw, fill, scrape, blob, noise_displace, scatter_stamp, wear, pattern, and stroke are single-pass. smooth, detail_smooth, relax, and fit_mesh are iterative. noise_displace and scatter_stamp keep the SplitMix64 hash bit-matched with the CPU uint64 mix. fit_mesh on cuda or mps runs the closest-point search and the chamfer goal loop in torch. match_measurements and match_volume stay on cpu.
- `fit_silhouette` is not one of those bit-stable kernels. The opt-in GPU test compares it with the CPU distance-field fit: mean hard IoU at least the CPU IoU minus 0.05, and symmetric vertex-to-mesh Hausdorff at most 0.10 times the starting bbox diagonal.
- CI does not download a torch wheel. `tests/blinder/sculpt_gpu_test.py` without `BLINDER_SCULPT_GPU=1` runs every op branch against a stub helper that writes the CPU positions back. `BLINDER_SCULPT_GPU=1` is the SteamBox CUDA/MPS run. No self-hosted GPU runner.

## 25. Test plan [v2.1]

All tests drive the real binary over MCP (tests/blinder/*_test.py pattern) and join run_suite.py in the Linux x64 (blinder_agent_full) job.

Unit 1: tests/blinder/sculpt_measure_test.py. UV sphere r = 0.5 m, 160 segments, 80 rings: volume within 0.5% of 4/3*pi*r^3, area within 1% of 4*pi*r^2, closed true. Each region kind matches a numpy count. Grow then shrink returns to about the original set. Blur lowers full-weight vertices and raises the nonzero count. Distance within 1e-6 m. Width, height, and depth match bbox extents. Smooth-sphere band energy at a 1 mm cutoff is under 0.05 mm. A 1 mm azimuthal ripple on the first resolved umbrella band is within 50% of 1 mm. Symmetry of a sphere about x is near 0; moving one vertex 5 mm raises max_error to about 5 mm. Compare of a copy is zero; one vertex moved 3 mm reports that max; a different vertex count is COMPARE_TOPOLOGY_MISMATCH. Unknown keys, missing objects, non-meshes, empty regions, and unknown parts return the codes in §14.5. Positions are unchanged (sha256 of float32 coordinates). The tool is in tools/list with readOnlyHint and additionalProperties false.

Later tests named in the plan: sculpt_core_test.py, sculpt_symmetry_test.py, sculpt_lean_test.py, sculpt_layers_test.py, sculpt_fit_test.py, sculpt_accel_test.py. They are not part of unit 1. mcp_test.py's tool-list set includes `blinder_sculpt_measure`. optimize_test.py does not enumerate the full tool set.

## 26. Lean-mesh QA metrics [v2.1]

Reported by `verify` (later) and `blinder_sculpt_measure`:

- `band_energy`: RMS of (mesh - low-pass(mesh, cutoff)) inside a region, in metres, per wavelength band. The fix target for a later unit is a drop of >= 80% in the 1-4 cm band with the >10 cm band unchanged within 5%.
- `volume` (signed tetra sum; open meshes report `volume_valid: false`).
- `silhouette_iou` is plan unit 5, not unit 1.
- `foldovers`, `max_disp_m`, and untouched-vertex counts are later sculpt-op stats. Unit 1 compare reports max, mean, p95, and verts_moved.
- Self-intersection count is deferred.

## 27. Decisions [v2.2]

1. GPU: torch helper outside Blinder, own process via the provider protocol like Direct3D, not bundled, own venv under /opt (for example /opt/blinder-sculpt-accel), configured like /etc/blinder/direct3d.json, independent of the Direct3D venv. Open: may CI download a torch-CPU wheel for the parity test?
2. v1 ships all 9 tools.
3. Layer export: baked into the mesh by default; shape keys optional.
4. Part regions: vertex groups for now; no parts tool.
5. GPU proof: manual runs on SteamBox; no self-hosted GPU runner.
6. Go: start PR 1 (plan unit 1, `blinder_sculpt_measure`).
