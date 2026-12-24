<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# EMAGE external provider

[`emage.py`](emage.py) turns speech audio into co-speech body motion by
calling an EMAGE install that stays outside Blinder. Blinder is
GPL-3.0-or-later. EMAGE weights are research / noncommercial as published
upstream ([PantoMatrix/EMAGE](https://github.com/PantoMatrix/EMAGE)). This
repository does not contain EMAGE source, weights, or PyTorch. The adapter
never downloads them.

The host runs the adapter. The adapter then calls either an HTTP endpoint or
a CLI the user installed. Stub mode (`BLINDER_EMAGE_STUB=1`) writes a
Mixamo-like biped `generated.bvh` and `motion.json`. A missing backend
without stub fails the job with the variable names below and a pointer to
this file.

## External install

Do this on the machine that will run the model, not inside the Blinder tree.
Follow the upstream EMAGE install for the revision you are licensed to use.
Keep CUDA, PyTorch, and the checkpoints in that install. Blinder does not
start a weight download.

## Configuration

Environment variables override the same fields in `--config path.json`.
If `--config` is omitted, the adapter reads `BLINDER_EMAGE_CONFIG`, then
`/etc/blinder/emage.json` when that file exists.

| Variable | Config key | Meaning |
| --- | --- | --- |
| `BLINDER_EMAGE_URL` | `url` | HTTP base URL. The adapter posts to `/v1/gesture`. |
| `BLINDER_EMAGE_CMD` | `command` | User-installed command. A `.py` path is run with the configured Python. |
| `BLINDER_EMAGE_DIR` | `directory` | Clone that contains `infer.py`, `demo.py`, `emage.py`, or `run.py`. |
| `BLINDER_EMAGE_PYTHON` | `python` | Python from the external venv. |
| `BLINDER_EMAGE_STUB` | `stub` | When true, write stub BVH and skip the external backend. |

When `BLINDER_EMAGE_URL` is set, the adapter uses HTTP and does not start
the CLI. Otherwise it uses `BLINDER_EMAGE_CMD`, or `BLINDER_EMAGE_DIR`.

```json
{
  "directory": "/opt/emage",
  "python": "/opt/emage/bin/python"
}
```

```text
python3 emage.py --print-registry
BLINDER_EMAGE_STUB=1 python3 emage.py --print-registry
```

Register the printed document in `BLINDER_PROVIDERS`. Real runs set
`hardware` to `cuda`. Stub registry output uses `cpu`.

## Job

`blinder_submit_job` uses provider `emage` and task `gesture`.

Inputs: one audio file (`.wav`, `.mp3`, `.flac`, or `.ogg`).

Parameters:

| Parameter | Meaning |
| --- | --- |
| `fps` | Motion sample rate. Default 30. |
| `frames` | Optional frame count. Stub mode defaults to 24. |
| `seed` | Optional integer seed. |
| `import_motion` | Default true. Recorded for a later job-status import. |
| `target` | Optional armature name for a later import. |

Stub mode hashes the audio bytes (and file size) to choose a small arm and
spine gesture. Artifacts are `generated.bvh` and `motion.json`. In-process
`video_motion.ingest` can load the BVH as a joint track.

## HTTP contract

`POST {BLINDER_EMAGE_URL}/v1/gesture` is multipart form data:

- `parameters`: JSON with `fps`, `frames`, and the optional fields above
- `input`: the audio file

The response is BVH text, JSON with a `bvh` string, or
`{"artifacts": [{"filename": "generated.bvh", "data_base64": "..."}]}`.
