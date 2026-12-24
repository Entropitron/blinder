<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# UniMate external provider

[`unimate.py`](unimate.py) turns a text prompt, an optional skeleton, and an
optional constraint clip into a BVH motion clip by calling a UniMate install
that stays outside Blinder. Blinder is GPL-3.0-or-later. The
[UniMate code](https://github.com/Friedrich-M/UniMate) is MIT. The released
[checkpoints](https://huggingface.co/Linzhan/UniMate) are CC BY-NC 4.0. The
UniML3D training mix includes Truebones ZOO motions, whose provenance the
model card treats as unclear until third-party claims are resolved. This
repository does not contain UniMate source, weights, PyTorch, or the
Truebones pack. The adapter never downloads them, including
`Linzhan/UniMate`.

The host runs the adapter. The adapter then calls either an HTTP endpoint, a
CLI the user installed, or an infer script inside a clone the user already
has. A missing backend fails the job with the variable names below and a
pointer to this file. CI sets stub mode and does not need a GPU or weights.

## External install

Do this on the machine that will run the model, not inside the Blinder tree.
Follow the UniMate README for the conda environment, the checkpoint the user
chooses, and any dataset features that sampler needs. The public sampler is:

```text
python -m unimate.inference.sample --exp_dir outputs/unimate_uniml3d_f60_v3 \
  --asset assets/examples/unitree_go2 --prompt "An object trots forward." \
  --output_dir outputs/samples/custom
```

That sampler writes UniMate motion features, not BVH. Point
`BLINDER_UNIMATE_CMD` at a wrapper that writes `generated.bvh`, or run an
HTTP service that returns BVH. The adapter looks for `infer.py`,
`generate.py`, `sample.py`, or `unimate/inference/sample.py` inside
`BLINDER_UNIMATE_DIR` when that directory is set. It does not clone the
repository and it does not start a Hugging Face download.

## Configuration

Environment variables override the same fields in `--config path.json`.
If `--config` is omitted, the adapter reads `BLINDER_UNIMATE_CONFIG`,
then `/etc/blinder/unimate.json` when that file exists.

| Variable | Config key | Meaning |
| --- | --- | --- |
| `BLINDER_UNIMATE_URL` | `url` | HTTP endpoint. The adapter POSTs JSON. |
| `BLINDER_UNIMATE_CMD` | `command` | User-installed command. A `.py` path is run with the configured Python. |
| `BLINDER_UNIMATE_DIR` | `directory` | Clone that already contains an infer script. |
| `BLINDER_UNIMATE_PYTHON` | `python` | Python from the external venv. |
| `BLINDER_UNIMATE_STUB` | `stub` | Truthy value writes a synthetic BVH clip. |
| `BLINDER_UNIMATE_CONFIG` | | Config path when `--config` is omitted. |

When `BLINDER_UNIMATE_STUB` is set, the adapter does not call a backend.
When `BLINDER_UNIMATE_URL` is set, the adapter uses HTTP and does not start
the CLI. Otherwise it uses `BLINDER_UNIMATE_CMD`, or `BLINDER_UNIMATE_DIR`.

```json
{
  "directory": "/opt/UniMate",
  "python": "/opt/unimate/bin/python"
}
```

```text
python3 unimate.py --print-registry
python3 unimate.py --config /etc/blinder/unimate.json --print-registry
```

`--print-registry` prints a `BLINDER_PROVIDERS` document and does not run
inference. Register the printed document in `BLINDER_PROVIDERS`. `hardware`
is `cuda`, so the job takes the single GPU lease. CUDA runs are not
bit-stable, so the snippet sets `deterministic` to false. `timeout_s` is
1800.

## Stub mode

Set `BLINDER_UNIMATE_STUB=1` or `"stub": true` in the config. The adapter
writes `generated.bvh` with a real `HIERARCHY` / `MOTION` clip. Frame count
and fps come from the job parameters. A prompt that mentions dog, cat,
horse, wolf, quadruped, trot, or gallop uses a quadruped skeleton with four
paws and a tail, and a gentle trot. Any other prompt uses a Mixamo-like
biped walk. The adapter also writes `motion.json` with `fps`, `frames`,
`format` `bvh`, and `provider` `unimate`.

## Job

`blinder_submit_job` uses provider `unimate` and task `generate`,
`inbetween`, or `edit`.

Inputs are optional files:

- one skeleton: `.bvh`, `.json` (joints with `name`, `parent`, and
  `offset`), or `.glb` / `.gltf`
- for `inbetween` or `edit`, one constraint clip: `.bvh` or `.json`

`generate` may run with no input.

Parameters:

| Parameter | Meaning |
| --- | --- |
| `prompt` | Motion caption forwarded to the backend. |
| `frames` | Integer `>= 2`. Default 60. |
| `fps` | Positive number. Default 30. |
| `seed` | Optional integer forwarded to the backend. |
| `mode` | `generate` (default), `inbetween`, or `edit`. The task wins when it is `inbetween` or `edit`. |
| `import_motion` | Default true. Recorded for a later scene import. |
| `target` | Optional armature name for that later import. |
| `foot_lock` | Default true. Recorded in metadata. |
| `skeleton_format` | Optional format hint forwarded to the backend. |

The adapter writes `generated.bvh` and `motion.json`. Both artifacts use
type `motion`. `result.json` metadata includes `adapter` `unimate`, `stub`,
`import_motion`, `target`, `fps`, `frames`, and `prompt`. Progress stages
are `starting`, `stub` or `infer`, and `done`.

A custom CLI receives `--prompt`, `--frames`, `--fps`, `--mode`, `--output`,
and optional `--seed`, `--skeleton`, `--constraints`, and
`--skeleton_format`. The stock UniMate sampler receives `--prompt`,
`--output_dir`, and optional `--asset` and `--seed`. The backend must leave
a BVH file the adapter can collect.

## HTTP contract

`POST {BLINDER_UNIMATE_URL}` is JSON:

```json
{
  "prompt": "An object walks forward.",
  "frames": 60,
  "fps": 30,
  "seed": 7,
  "mode": "generate",
  "skeleton": null,
  "constraints": null
}
```

`skeleton` and `constraints` are objects with `filename`, `format`, and
either `text` (`.bvh` / `.json`) or `base64` (`.glb` / `.gltf`). The
response is raw BVH text, or JSON `{"bvh": "..."}` or
`{"bvh_base64": "..."}`. An unreachable URL fails with the URL and
`BLINDER_UNIMATE_URL`.
