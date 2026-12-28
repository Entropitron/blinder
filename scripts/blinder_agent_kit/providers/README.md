<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Provider protocol v1

Use any language or runtime. Blinder starts an executable selected by the host,
with a new working directory per job. It does not give providers a live scene.
The process inherits the host environment and filesystem access; it is not
sandboxed. Keep the registry and cache private. Configure any remote endpoint,
credentials and permission to transmit input files outside the recipe.

Blinder discovers kit adapters when `BLINDER_PROVIDERS` is unset. Set `BLINDER_PROVIDERS=/work/providers.json` on the MCP server to override or add providers. Replace the
paths with absolute paths on the host. This example needs only Python 3:

```json
{
  "version": 1,
  "cache_dir": "/work/provider-cache",
  "providers": {
    "local": {
      "command": ["/usr/bin/python3", "/repo/scripts/blinder_agent_kit/providers/finish.py"],
      "version": "1.0",
      "tasks": ["finish"],
      "outputs": ["scene_ir"],
      "deterministic": true,
      "timeout_s": 60,
      "parameters": {
        "type": "object",
        "required": ["material", "color"],
        "additionalProperties": false,
        "properties": {
          "material": {"type": "string"},
          "color": {
            "type": "array", "minItems": 3, "maxItems": 3,
            "items": {"type": "number", "minimum": 0, "maximum": 1}
          }
        }
      }
    }
  }
}
```

Call `blinder_providers`, then `blinder_submit_job`:

```json
{
  "provider": "local", "task": "finish",
  "parameters": {"material": "Enamel", "color": [0.01, 0.08, 0.5]},
  "inputs": ["/repo/tests/blinder/fixtures/task_lamp.blinder.json"]
}
```

Pass the returned `job_id` to `blinder_job_status` or `blinder_cancel_job`.
States are `queued`, `running`, `completed`, `cancelled` and `failed`.
On completion, join `directory` and each `result.artifacts[].path`. To use
this example, pass the resulting recipe path to `blinder_load_scene`. Use
absolute resource paths in generated recipes or copy dependencies alongside.

## Implementing a provider

1. Read `request.json`. It contains `version: 1`, `provider`,
   `provider_version`, `task`, `parameters` and `inputs`, an array of
   `{path, sha256}` objects. Inputs are absolute paths, not copies. Do not
   modify them. Parameter validation uses the [Scene IR validator's
   subset](../../modules/blinder/scene_ir_schema.py) of JSON Schema; enforce
   task-specific constraints inside the provider as well.
2. Optionally write `progress.json` with `{"fraction":0.5}`. Write outputs
   under the working directory. Return relative, unique paths to regular
   files, including every companion file needed by an asset. Do not use the
   names `request.json`, `result.json`, `provenance.json` or `.digest`; the
   host owns those files.
3. Write `result.json` and exit zero. A minimal response is
   `{"version":1,"artifacts":[{"type":"scene_ir","path":"variant.blinder.json"}]}`.
   Types must appear in `outputs`; adapters can supply additional JSON such
   as confidence or units. Avoid personal identifiers. Exit nonzero to fail.
   On failure the host keeps the `error` string from `error.json`
   (`{"error":"..."}`) when that file is present, otherwise the last 4 KiB of
   stderr, and puts that text on the job. Stdout is discarded. A successful
   job does not surface stderr.
4. The host records file sizes and hashes. It checks inputs again before
   committing the results, and writes `provenance.json` with the SHA-256 of
   the executable and of each absolute file path in the command. Completed
   jobs can be opened by ID after restart. Point `cache_dir` at a moved or
   copied cache and the same IDs resolve; the ID does not include the cache
   path. A changed executable or script makes that ID stale instead of
   reusing the accepted artifact. In-flight work does not resume. The cache
   is host-managed; evict unused job directories when idle.

Only set `deterministic` when the provider is repeatable. The cache key
includes registry settings, parameters, absolute paths, input hashes and the
local executable and script hashes. Bump the provider version when weights
or a remote backend change and that code is not a file in the command.
Declare indirect inputs explicitly. `hardware` and `cost` are optional.
`hardware` of `gpu`, `cuda`, or `mps` takes the pool's single GPU lease, so
only one of those jobs runs at a time. A missing value, `cpu`, or any other
string runs on the pool's workers without that lease. `cost` is descriptive
and is not a limit.

## Offline fixtures

`finish.py` recolors one material on a Scene IR input. `mesh.py` and
`motion.py` do not read that input and do not call each other. `mesh.py`
writes a cylinder from `sides`, `radius` and `height` (`mesh` task).
`motion.py` writes linear keyframes on a pivot from `samples`, `degrees`
and `axis` (`X`, `Y` or `Z`, `motion` task). Register each with its own
command and parameter schema. The same parameters and script bytes produce
the same job ID on an empty cache directory.

To replay a recording without the original backend, register another provider
with the same task and output types. Set its command to
`["/usr/bin/python3","/repo/scripts/blinder_agent_kit/providers/replay.py","/work/provider-cache/JOB_ID"]`
(Python 3.11+). The [replay adapter](replay.py) checks the task, parameters,
ordered input hashes and recorded output hashes before returning the files.
The [MCP test](../../../tests/blinder/providers_test.py) exercises this swap,
failure, cancellation, restart from a moved cache, repeatable mesh and motion
generation, rejection of a damaged cached artifact, and stale results after
the executable or script bytes change.

## Image generator

[`image_gen.py`](image_gen.py) calls a host HTTP endpoint or a local CLI. It does not vendor a model or download weights. `--print-registry` works when no generator is configured. A job with no backend writes `error.json` and names `BLINDER_IMAGE_GEN_URL` and `BLINDER_IMAGE_GEN_CMD`.

| Variable | Required | Meaning |
| --- | --- | --- |
| `BLINDER_IMAGE_GEN_URL` | one of URL or CMD | HTTP endpoint. A bare host posts to `/v1/images/generations`. Any other path receives the local JSON body. |
| `BLINDER_IMAGE_GEN_CMD` | one of URL or CMD | Local CLI. The adapter passes `--prompt`, `--output`, `--width`, and `--height`, plus optional `--negative-prompt`, `--seed`, `--tileable`, and `--reference-image`. |
| `BLINDER_IMAGE_GEN_TIMEOUT` | no | Seconds to wait. Default 120. |
| `BLINDER_IMAGE_GEN_API_KEY` | no | Bearer token for the HTTP endpoint. |
| `BLINDER_IMAGE_GEN_MODEL` | no | `model` field for an OpenAI-compatible request. |
| `BLINDER_IMAGE_GEN_CONFIG` | no | JSON file with `url`, `command`, `timeout_s`, `api_key`, and `model`. Environment variables override the file. |

The HTTP endpoint may return OpenAI `data[].b64_json`, a local JSON object with `image_base64` or `b64_json`, or raw PNG or JPEG bytes. `blinder_generate_image` uses the same settings and can attach the image to the current scene. The provider job only writes the image file.

## PBR maps

[`pbr_maps.py`](pbr_maps.py) turns one reference or albedo image into PBR maps by calling a host HTTP endpoint or a ComfyUI-compatible server. It does not vendor a model or download weights. `--print-registry` works when no generator is configured. A job with no backend writes `error.json` and names `BLINDER_PBR_MAPS_URL`. CI sets `BLINDER_PBR_MAPS_STUB=1`.

| Variable | Required | Meaning |
| --- | --- | --- |
| `BLINDER_PBR_MAPS_URL` | yes, unless stub | HTTP endpoint. A bare host posts to `/v1/pbr`. A path ending in `/prompt` uses the ComfyUI upload, queue, history, and view routes. |
| `BLINDER_PBR_MAPS_TIMEOUT` | no | Seconds to wait. Default 120. |
| `BLINDER_PBR_MAPS_API_KEY` | no | Bearer token for the HTTP endpoint. |
| `BLINDER_PBR_MAPS_PROTOCOL` | no | `auto` (default), `http`, or `comfyui`. |
| `BLINDER_PBR_MAPS_WORKFLOW` | no | ComfyUI workflow JSON. `{{image}}` is replaced with the uploaded filename. |
| `BLINDER_PBR_MAPS_STUB` | no | Write offline PNG maps and skip the backend. |
| `BLINDER_PBR_MAPS_CONFIG` | no | JSON file with `url`, `timeout_s`, `api_key`, `protocol`, `workflow`, and `stub`. Environment variables override the file. |

The HTTP endpoint returns JSON maps named `base_color` or `albedo`, `normal`, `roughness`, `metallic`, and optional `ao` or `height`. Each value may be base64, a same-origin URL, or an object with those fields. Required maps are `base_color`, `normal`, `roughness`, and `metallic`. Submit with `blinder_submit_job`, provider `pbr_maps`, task `generate_pbr`, and one image input. The provider writes the map files only. Unless `import_material` is false, the first completed `blinder_job_status` builds a Principled BSDF material: sRGB for base color, Non-Color for normal, roughness, metallic, ao, and height. `assign_to` assigns that material to a scene mesh. A later status returns the same `material`.

## Direct3D-V3

[`direct3d_v3.py`](direct3d_v3.py) runs `infer.py` from a host clone of
`DreamTechAI/Direct3D-V3`. It does not vendor weights. Paths come from the
environment or from `--config`, never from the MCP request.

| Variable | Required | Meaning |
| --- | --- | --- |
| `BLINDER_DIRECT3D_DIR` | yes | Clone containing `infer.py` |
| `BLINDER_DIRECT3D_PYTHON` | yes | Python executable for that environment |
| `BLINDER_DIRECT3D_MODEL` | no | `--model` (default in `infer.py`: `wushuang98/Direct3D-V3-1.1`) |
| `BLINDER_DIRECT3D_VECSHAPE_MODEL` | no | `--vecshape-model` (default in `infer.py`: `wushuang98/VecShape`) |
| `BLINDER_DIRECT3D_DEVICE` | no | `--device` (default `cuda`) |

Environment variables override the same fields in `--config path.json`
(`direct3d_dir`, `python`, `model`, `vecshape_model`, `device`). A missing
install writes `error.json` and exits nonzero; the job error names
`BLINDER_DIRECT3D_DIR` and `BLINDER_DIRECT3D_PYTHON`.

```text
python3 direct3d_v3.py --print-registry
python3 direct3d_v3.py --config /opt/direct3d/blinder.json --print-registry
```

`--print-registry` prints a `BLINDER_PROVIDERS` document and does not run
inference. Point `cache_dir` at a private directory. Set `BLINDER_PROVIDER_CACHE`
to choose that path in the snippet. CUDA runs are not bit-stable, so the
snippet sets `deterministic` to false. Put an absolute `--config` path in
`command` when you want the config file's bytes in the provenance hash:

```json
{
  "version": 1,
  "cache_dir": "/var/tmp/blinder-provider-cache",
  "providers": {
    "direct3d_v3": {
      "command": ["/usr/bin/python3", "/opt/blinder/agent-kit/providers/direct3d_v3.py", "--config", "/opt/direct3d/blinder.json"],
      "version": "1.0.0",
      "tasks": ["generate_mesh", "direct3d"],
      "outputs": ["mesh"],
      "deterministic": false,
      "timeout_s": 3600
    }
  }
}
```

`infer.py` accepts `--resolution` / `--voxel_size` of `512`, `1024`, or
`1536` (default `1024`). `1536` runs the 512, then 1024, then 1536 cascade.
The triangle group is mutually exclusive: `--target-faces` from `10000` to
`4000000` (default `4000000`, the same budget as `--clean`) or `--no-simplify`
(`simplify: false` here). `steps` and `cfg` are one number for every active
stage, or one value per stage in ascending resolution.

One reference image produces one mesh. A directory passed to `--image` is
independent batch mode (`{stem}.glb` per image), not multi-view fusion.
Passing more than one image without `batch: true` fails with that explanation.
An optional second input may be one aligned coarse mesh (`.obj`, `.glb`, or
`.ply`), which skips VecShape and Qwen. In batch mode each coarse mesh is an
`.obj` whose stem matches an image. `no_enhance: true` passes `--no-enhance`
and skips Qwen-Image-2.1-Turbo. Leaving it false runs that enhancement under
the non-commercial Qwen Research License.

Import the mesh with the existing Direct3D cleanup and an optional triangle cap:

1. `blinder_submit_job` with `provider` `direct3d_v3`, `task` `generate_mesh`, one image input, and parameters such as `{"resolution": 1536, "target_faces": 4000000, "no_enhance": true}`.
2. `blinder_job_status` until `state` is `completed` (or `failed` / `cancelled`). While `running`, `fraction` moves from 0 to 1 and `stage` names the current phase (`starting`, `vecshape`, `enhance`, `sampling-512`, `sampling-1024`, `sampling-1536`, or `export`). A sampling stage also reports `step` and `steps` from the infer.py tqdm bar. A completed result's `metadata.timing.stages` is per-stage wall time in seconds. `metadata.peak_vram_mib` is the highest nvidia-smi `memory.used` sample, in MiB, when a GPU was visible. `metadata.stage_metrics.simplified` is the written mesh. `metadata.stage_metrics.marching_cubes_triangles` is the face count before simplification. Join `directory` with each `result.artifacts[].path`, or use `result.artifacts[].absolute_path`. `output_path` also copies the mesh to an absolute file or, in batch mode, an existing directory, and records `metadata.output_paths`. `import_mesh: true` imports those meshes into the current scene on the first completed status. `coarse_seed` varies only the VecShape coarse mesh. Omitting it keeps the single `seed` for VecShape, Qwen, and Direct3D. `enhance_strength` from 0 to 1 blends the Qwen image toward the original. 1 is the current full enhance, and 0 skips Qwen the same way `no_enhance` does.
3. `blinder_import_asset(filepath=..., generator="direct3d", max_triangles=4000000)`.

`max_triangles` decimates when any imported mesh, or the imported total,
exceeds that count. The tool then still applies Direct3D normals, smooth
shading, and the `Direct3DClay` material when the file has none. The payload's
`triangles` object reports `raw_triangles`, `final_triangles`, and `decimated`.

`build_files/blinder/package_release.py` copies `scripts/blinder_agent_kit`
with `shutil.copytree` into `agent-kit/`. `providers/direct3d_v3.py` is
included with the other provider scripts. There is no separate file list.

## Sculpt accelerator

[`sculpt_accel.py`](sculpt_accel.py) runs smooth, detail_smooth, inflate,
fit_silhouette, clay, crease, pinch, offset, grab, scale_region, rotate, twist, bend, flatten, draw, fill, scrape, relax, blob, noise_displace, scatter_stamp, wear, pattern, fit_mesh, and stroke outside Blinder. On `cuda` and `mps`, fit_silhouette is the
torch soft-silhouette step in [`fit_silhouette_diff.py`](fit_silhouette_diff.py):
the coverage, the loss, backward, and the SGD steps stay on that device. The
numpy function in that file is the reference for `cpu` and for CI. Torch stays
in the helper venv. The release package does not bundle it. The venv is
independent of the Direct3D venv. Install it from
[`requirements-sculpt-accel.txt`](requirements-sculpt-accel.txt). The exact
`sculpt_accel.json` and `providers.json` entries, and the SteamBox command,
are in [`SCULPT_ACCEL.md`](SCULPT_ACCEL.md). CI proves the numpy step and does
not download torch.

The config file is `/etc/blinder/sculpt_accel.json`. Environment variables
override the same keys.

| Key / variable | Required | Meaning |
| --- | --- | --- |
| `python` / `BLINDER_SCULPT_ACCEL_PYTHON` | yes, to run | Helper venv Python, for example `/opt/blinder-sculpt-accel/bin/python` |
| `device` / `BLINDER_SCULPT_ACCEL_DEVICE` | no | `cuda` (default) or `mps`. This becomes registry `hardware` |

`hardware` of `cuda` or `mps` takes the provider pool's single GPU lease, so
this helper does not run beside Direct3D. `--print-registry` does not import
torch and does not need the config file. Point `command` at this script with
`--config /etc/blinder/sculpt_accel.json`.

`blinder_sculpt` `device` `cpu` stays in-process. `auto` uses this helper when
the `sculpt_accel` provider is registered, and otherwise uses cpu and warns.
`cuda` or `mps` without that provider returns `DEPENDENCY_MISSING` and does
not move the mesh. cpu, and auto with no helper, keep the distance-field
fit_silhouette. symmetrize, match_measurements, and match_volume stay on cpu.
fit_mesh on cuda or mps runs the closest-point search and the chamfer goal
loop in the helper. cpu, and auto with no helper, keep the numpy fit_mesh.
stroke on cuda or mps loads the brush on the host and runs the dabs in the helper.
The differentiable fit is re-scored on cpu before commit. The sculpt call
waits for the helper and commits on the scene thread only when the base hash
still matches.

## GNM prediction

[`gnm_predict.py`](gnm_predict.py) fits a GNM head to a portrait, photos, or a
video and writes `gnm_params.npz`. google-gnm, JAX, and the checkpoints stay
in a separate venv. The setup, `/etc/blinder/gnm_predict.json`, and the
`providers.json` block are in [`GNM_PREDICT.md`](GNM_PREDICT.md). CI sets stub
mode and does not download weights. A completed job with `import_to_scene`
builds the head on the first `blinder_job_status`.

## ActionMeshV2

[`actionmesh_v2.py`](actionmesh_v2.py) calls a user-installed ActionMeshV2
CLI or HTTP endpoint. ActionMeshV2 is under Meta's Noncommercial Research
License. Blinder does not vendor that source, its weights, or its
noncommercial dependencies, and the adapter never downloads them. Setup,
CUDA and PyTorch versions, `diso`, `--low_vram` for 12 GB GPUs, and the
environment variables are in [`ACTIONMESH_V2.md`](ACTIONMESH_V2.md).
A completed job imports the animated mesh on the first `blinder_job_status`
unless `import_mesh` is false.

## UniMate

[`unimate.py`](unimate.py) calls a user-installed UniMate CLI, clone, or
HTTP endpoint and writes a BVH clip. UniMate code is MIT. The checkpoints
are CC BY-NC 4.0, and the Truebones-trained models carry the provenance
note on the model card. Blinder does not vendor that source or those
weights, and the adapter never downloads them. Setup, stub mode, and the
environment variables are in [`UNIMATE.md`](UNIMATE.md). CI sets
`BLINDER_UNIMATE_STUB` and does not need a GPU. When `import_motion` is true
and `target` names an armature, the first completed `blinder_job_status`
retargets `generated.bvh` onto that rig.

## Kimodo

[`kimodo.py`](kimodo.py) calls a user-installed Kimodo CLI, clone, or HTTP
endpoint and writes a BVH clip. Kimodo SOMA and G1 checkpoints are under
the NVIDIA Open Model License. Blinder does not vendor that source or
those weights, and the adapter never downloads them. Setup, stub mode,
path constraints, and the environment variables are in
[`KIMODO.md`](KIMODO.md). CI sets `BLINDER_KIMODO_STUB` and does not need
a GPU. A completed job with `target` retargets the BVH on the first status.

## SkinTokens

[`skintokens.py`](skintokens.py) predicts a skeleton and skin weights from
one mesh by calling a user-installed SkinTokens or UniRig tree, a custom
CLI, or an HTTP endpoint. SkinTokens and UniRig stay outside Blinder.
UniRig is MIT. SkinTokens code and weights follow their upstream license.
The adapter never downloads those models. Setup, stub mode, and job I/O
are in [`SKINTOKENS.md`](SKINTOKENS.md). CI sets `BLINDER_SKINTOKENS_STUB`.
`--print-registry` works with no install. When `import_rig` is true and
`mesh` names a scene mesh, the first completed status binds `rig.json`.

## Audio2Face

[`audio2face.py`](audio2face.py) turns one audio file into OpenXR-style
`curves.json` by calling a user-installed Audio2Face CLI or HTTP endpoint.
Audio2Face is under the NVIDIA Open Model License. Blinder does not vendor
that source, its weights, or PyTorch, and the adapter never downloads them.
Setup and the environment variables are in [`AUDIO2FACE.md`](AUDIO2FACE.md).
CI sets `BLINDER_AUDIO2FACE_STUB=1` and does not need a GPU. In-process
`lipsync(..., curves=...)` can bake the written frames. A completed job
with `target` bakes those curves on the first status.

## EMAGE

[`emage.py`](emage.py) turns one audio file into co-speech `generated.bvh`
by calling a user-installed EMAGE CLI or HTTP endpoint. EMAGE weights are
research / noncommercial as published upstream. Blinder does not vendor
that source or its weights. Setup is in [`EMAGE.md`](EMAGE.md). CI sets
`BLINDER_EMAGE_STUB=1`. `video_motion.ingest` can load the BVH. A completed
job with `target` retargets the BVH on the first status.

## MoCapAnything

[`mocap_anything.py`](mocap_anything.py) turns a video into BVH, or a still
image into `pose.json` with joints and keypoints, by calling a host install
of MoCapAnythingV2, GVHMR, or SAM-3D-Body. MoCapAnythingV2 is MIT. GVHMR is
noncommercial. Blinder does not vendor any of those projects or their
weights. Setup is in [`MOCAP_ANYTHING.md`](MOCAP_ANYTHING.md). CI sets
`BLINDER_MOCAP_ANYTHING_STUB=1`. `video_motion.ingest` loads the BVH or
JSON track. `blinder_pose` `from_image` can read keypoints from
`BLINDER_POSE_ESTIMATOR` when that variable points at the pose JSON.
A completed video job with `target` retargets the BVH on the first status.
