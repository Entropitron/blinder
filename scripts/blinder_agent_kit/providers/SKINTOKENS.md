<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# SkinTokens / UniRig external provider

[`skintokens.py`](skintokens.py) predicts a skeleton and skin weights for one
mesh by calling a SkinTokens or UniRig install that stays outside Blinder.
Blinder is GPL-3.0-or-later. This repository does not contain SkinTokens or
UniRig source, weights, PyTorch, or their Python packages. The adapter never
downloads `VAST-AI/SkinTokens` or UniRig.

UniRig is MIT. SkinTokens code and weights follow their upstream license.
Keep both trees, checkpoints, and CUDA environments on the host that runs
the model.

The host runs the adapter. The adapter then calls either an HTTP endpoint, a
user command, or a clone the user installed. A missing backend fails the job
with the variable names below and a pointer to this file. CI sets
`BLINDER_SKINTOKENS_STUB` and does not need a GPU or weights.

## External install

Do this on the machine that will run the model, not inside the Blinder tree.

SkinTokens needs an NVIDIA GPU with at least 14 GB, Python 3.11 or newer, and
CUDA 12.1 or newer. The public clone is
[VAST-AI-Research/SkinTokens](https://github.com/VAST-AI-Research/SkinTokens).
After that install, the user runs `python download.py --model` in that clone.
Blinder does not start that download. A stock SkinTokens tree is invoked as:

```text
python demo.py --input <mesh> --output <dir>/rigged.glb --use_transfer
```

UniRig is the earlier two-stage rigger. A stock UniRig tree is invoked as:

```text
bash launch/inference/generate_skeleton.sh --input <mesh> --output <dir>/skeleton.fbx
bash launch/inference/generate_skin.sh --input <dir>/skeleton.fbx --output <dir>/skin.fbx
bash launch/inference/merge.sh --source <dir>/skin.fbx --target <mesh> --output <dir>/rigged.glb
```

A custom command is easier when the host already wraps those CLIs. The
adapter passes `--input`, `--output`, `--backend`, `--template-hint`, and
`--max-influences`. The command writes `rig.json` and optionally `rigged.glb`
into the output directory.

## Configuration

Environment variables override the same fields in `--config path.json`.
If `--config` is omitted, the adapter reads `BLINDER_SKINTOKENS_CONFIG`,
then `/etc/blinder/skintokens.json` when that file exists.

| Variable | Config key | Meaning |
| --- | --- | --- |
| `BLINDER_SKINTOKENS_URL` | `url` | HTTP base URL. The adapter posts to `/v1/rig`. |
| `BLINDER_SKINTOKENS_CMD` | `command` | User-installed command. A `.py` path is run with the configured Python. |
| `BLINDER_SKINTOKENS_DIR` | `directory` | SkinTokens clone with `demo.py`, or a UniRig clone when `backend` is `unirig`. |
| `BLINDER_SKINTOKENS_PYTHON` | `python` | Python from the external venv. |
| `BLINDER_SKINTOKENS_STUB` | `stub` | Truthy value writes a template skeleton and skips the model. |
| `BLINDER_UNIRIG_DIR` | | UniRig clone. Used when `backend` is `unirig` and the SkinTokens directory is unset. |
| `BLINDER_UNIRIG_PYTHON` | | UniRig venv Python. Used when `backend` is `unirig` and the SkinTokens Python is unset. |

When `BLINDER_SKINTOKENS_URL` is set, the adapter uses HTTP and does not
start the CLI. Otherwise it uses `BLINDER_SKINTOKENS_CMD`, or the configured
directory.

```json
{
  "directory": "/opt/SkinTokens",
  "python": "/opt/skintokens/bin/python"
}
```

```text
python3 skintokens.py --print-registry
python3 skintokens.py --config /etc/blinder/skintokens.json --print-registry
```

`--print-registry` works with no install. Register the printed document in
`BLINDER_PROVIDERS`. `hardware` is `cuda`, so the job takes the single GPU
lease.

## Job

`blinder_submit_job` uses provider `skintokens` and task `autorig` or `rig`.

Inputs are files:

- one mesh (`.glb`, `.gltf`, `.obj`, `.ply`, or `.usd*`)

Parameters:

| Parameter | Meaning |
| --- | --- |
| `backend` | `skintokens` (default) or `unirig`. |
| `name` | Optional armature or object name recorded for import. |
| `template_hint` | `auto` (default), `biped`, `quadruped`, `bird`, or `custom`. |
| `max_influences` | Integer 1 through 8. Default 4. |
| `import_rig` | Default true. A later coordinator step imports on job status. |
| `mesh` | Optional. The mesh file usually comes from inputs. |

The job directory receives `rig.json`:

```json
{
  "version": 1,
  "up": "z",
  "template_hint": "biped",
  "joints": [{"name": "root", "parent": null, "head": [0, 0, 0], "tail": [0, 0, 0.1]}],
  "weights": {"vertex_count": 8, "influences": [[{"bone": "root", "weight": 1.0}]]}
}
```

Joints are Z-up metres. `weights` is optional. When a backend returns a
skinned glTF, the adapter also writes `rigged.glb`. Result artifacts are
`[{type: rig, path: rig.json}]`, plus `rigged.glb` when that file exists.
`metadata.adapter` is `skintokens`. Metadata also records `stub`,
`import_rig`, `backend`, and `template_hint`.

## Stub

Stub mode reads the input mesh only enough to confirm it exists and, when
the file can be parsed without Blinder, to take a bounding box. Otherwise
the stub uses a unit box. `template_hint` `quadruped`, or a filename or name
that contains `dog`, `cat`, `horse`, `wolf`, or `quad`, emits the Blinder
quadruped joints from `autorig/data/quadruped.json`. Any other hint emits
the biped joints, or the bird or custom joints when that hint is set.
Weights may be omitted. The importer then binds with proximity.

## HTTP contract

`POST {BLINDER_SKINTOKENS_URL}/v1/rig` is multipart form data:

- `parameters`: JSON with `backend`, `template_hint`, and `max_influences`
- `input`: the mesh file

The response is a `rig.json` document, a skinned GLB body, or JSON:

```json
{"artifacts": [{"filename": "rig.json", "data_base64": "..."}]}
```

An unreachable URL fails with the URL and `BLINDER_SKINTOKENS_URL`.

## Import

`scripts/modules/blinder/neural_rig.py` loads `rig.json` and, inside
Blinder, builds the armature and binds the mesh. Predicted weights are
written when `vertex_count` matches. Otherwise the bind uses proximity.
This adapter does not register MCP tools. A later coordinator step can
import on `blinder_job_status`.
