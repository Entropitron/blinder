<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Kimodo external provider

[`kimodo.py`](kimodo.py) turns a text prompt and optional path, keyframe, or
end-effector constraints into a BVH motion clip by calling a Kimodo install
that stays outside Blinder. Blinder is GPL-3.0-or-later. The
[Kimodo code](https://github.com/nv-tlabs/kimodo) is Apache-2.0. The SOMA
and G1 checkpoints that this adapter is meant to drive are under the
[NVIDIA Open Model License](https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-open-model-license/),
which NVIDIA publishes as commercial-ready. The SMPL-X checkpoint is under
the NVIDIA R&D Model License and is not a commercial grant. This repository
does not contain Kimodo source, weights, or PyTorch. The adapter never
downloads them. The public CLI downloads checkpoints on its own first run;
Blinder does not start that download.

The host runs the adapter. The adapter then calls either an HTTP endpoint, a
CLI the user installed, or an infer script inside a clone the user already
has. A missing backend fails the job with the variable names below and a
pointer to this file. CI sets stub mode and does not need a GPU or weights.

## External install

Do this on the machine that will run the model, not inside the Blinder tree.
Follow the Kimodo install guide. Local generation wants about 17 GB of VRAM
unless `TEXT_ENCODER_DEVICE=cpu` is set. The public CLI is:

```text
kimodo_gen "A person walks forward." --model Kimodo-SOMA-RP-v1 \
  --duration 5.0 --output output --bvh
```

`--bvh` is required for a BVH file; the default output is NPZ. BVH export
is for SOMA models. Point `BLINDER_KIMODO_CMD` at `kimodo_gen` or at a
wrapper. The adapter looks for `infer.py`, `generate.py`,
`kimodo/scripts/generate.py`, or `scripts/generate.py` inside
`BLINDER_KIMODO_DIR`, and for `kimodo_gen` on `PATH`. It does not clone the
repository.

## Configuration

Environment variables override the same fields in `--config path.json`.
If `--config` is omitted, the adapter reads `BLINDER_KIMODO_CONFIG`,
then `/etc/blinder/kimodo.json` when that file exists.

| Variable | Config key | Meaning |
| --- | --- | --- |
| `BLINDER_KIMODO_URL` | `url` | HTTP endpoint. The adapter POSTs JSON. |
| `BLINDER_KIMODO_CMD` | `command` | User-installed command. A `.py` path is run with the configured Python. |
| `BLINDER_KIMODO_DIR` | `directory` | Clone that already contains an infer script. |
| `BLINDER_KIMODO_PYTHON` | `python` | Python from the external venv. |
| `BLINDER_KIMODO_STUB` | `stub` | Truthy value writes a synthetic BVH clip. |
| `BLINDER_KIMODO_CONFIG` | | Config path when `--config` is omitted. |

When `BLINDER_KIMODO_STUB` is set, the adapter does not call a backend.
When `BLINDER_KIMODO_URL` is set, the adapter uses HTTP and does not start
the CLI. Otherwise it uses `BLINDER_KIMODO_CMD`, or `BLINDER_KIMODO_DIR`.

```json
{
  "command": "kimodo_gen",
  "python": "/opt/kimodo/bin/python"
}
```

```text
python3 kimodo.py --print-registry
python3 kimodo.py --config /etc/blinder/kimodo.json --print-registry
```

`--print-registry` prints a `BLINDER_PROVIDERS` document and does not run
inference. Register the printed document in `BLINDER_PROVIDERS`. `hardware`
is `cuda`, so the job takes the single GPU lease. CUDA runs are not
bit-stable, so the snippet sets `deterministic` to false. `timeout_s` is
1800.

## Stub mode

Set `BLINDER_KIMODO_STUB=1` or `"stub": true` in the config. The adapter
writes `generated.bvh` with a Mixamo-like biped walk. Frame count and fps
come from the job parameters. When `path` is set, the root follows those
waypoints across the clip. A `[x, y]` waypoint is the BVH ground plane
(`Xposition`, `Zposition`) at hip height. A `[x, y, z]` waypoint sets all
three root channels. The adapter also writes `motion.json` with `fps`,
`frames`, `format` `bvh`, and `provider` `kimodo`.

## Job

`blinder_submit_job` uses provider `kimodo` and task `generate`. The
provider requires a nonempty `prompt`.

Parameters:

| Parameter | Meaning |
| --- | --- |
| `prompt` | Required nonempty motion caption. |
| `frames` | Integer from 2 to 300. Default 60. |
| `fps` | Positive number. Default 30. |
| `seed` | Optional integer forwarded to the backend. |
| `path` | Optional waypoints, each `[x, y]` or `[x, y, z]`. |
| `keyframes` | Optional array of `{frame, pose}` objects. |
| `targets` | Optional end-effector targets. |
| `import_motion` | Default true. Recorded for a later scene import. |
| `target` | Optional armature name for that later import. |
| `foot_lock` | Default true. Recorded in metadata. |

The adapter writes `generated.bvh` and `motion.json`. Both artifacts use
type `motion`. `result.json` metadata includes `adapter` `kimodo`, `stub`,
`import_motion`, `target`, `fps`, `frames`, and `prompt`. Progress stages
are `starting`, `stub` or `infer`, and `done`.

A custom CLI receives `--prompt`, `--frames`, `--fps`, `--output`, and
optional `--seed` and `--constraints`. Stock `kimodo_gen` receives the
prompt, `--duration` (`frames / fps`), `--output`, `--bvh`, and optional
`--seed` and `--constraints`. Path, keyframes, and targets are written to
`kimodo_constraints.json` when any of them is set.

## HTTP contract

`POST {BLINDER_KIMODO_URL}` is JSON:

```json
{
  "prompt": "A person walks forward.",
  "frames": 60,
  "fps": 30,
  "seed": 7,
  "path": [[0, 0], [1, 0], [1, 1]],
  "keyframes": null,
  "targets": null
}
```

The response is raw BVH text, or JSON `{"bvh": "..."}` or
`{"bvh_base64": "..."}`. An unreachable URL fails with the URL and
`BLINDER_KIMODO_URL`.
