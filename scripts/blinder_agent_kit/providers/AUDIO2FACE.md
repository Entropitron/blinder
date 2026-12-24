<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# Audio2Face external provider

[`audio2face.py`](audio2face.py) turns speech audio into OpenXR-style face
curves by calling an NVIDIA Audio2Face install that stays outside Blinder.
Blinder is GPL-3.0-or-later. The Audio2Face-3D models are under the
[NVIDIA Open Model License](https://www.nvidia.com/en-us/agreements/enterprise-software/nvidia-open-model-license/).
The public collection is [NVIDIA/Audio2Face-3D](https://github.com/NVIDIA/Audio2Face-3D).
This repository does not contain Audio2Face source, weights, or PyTorch.
The adapter never downloads them.

The host runs the adapter. The adapter then calls either an HTTP endpoint or
a CLI the user installed. Stub mode (`BLINDER_AUDIO2FACE_STUB=1`) writes
`curves.json` from a PCM WAV envelope and does not need a GPU. A missing
backend without stub fails the job with the variable names below and a
pointer to this file.

## External install

Do this on the machine that will run the model, not inside the Blinder tree.
Follow NVIDIA's Audio2Face-3D documentation for the version you licensed.
Keep CUDA, PyTorch, and the checkpoints in that install. Blinder does not
start a weight download.

## Configuration

Environment variables override the same fields in `--config path.json`.
If `--config` is omitted, the adapter reads `BLINDER_AUDIO2FACE_CONFIG`,
then `/etc/blinder/audio2face.json` when that file exists.

| Variable | Config key | Meaning |
| --- | --- | --- |
| `BLINDER_AUDIO2FACE_URL` | `url` | HTTP base URL. The adapter posts to `/v1/lipsync`. |
| `BLINDER_AUDIO2FACE_CMD` | `command` | User-installed command. A `.py` path is run with the configured Python. |
| `BLINDER_AUDIO2FACE_DIR` | `directory` | Clone that contains `infer.py`, `run.py`, or `audio2face.py`. |
| `BLINDER_AUDIO2FACE_PYTHON` | `python` | Python from the external venv. |
| `BLINDER_AUDIO2FACE_STUB` | `stub` | When true, write stub curves and skip the external backend. |

When `BLINDER_AUDIO2FACE_URL` is set, the adapter uses HTTP and does not
start the CLI. Otherwise it uses `BLINDER_AUDIO2FACE_CMD`, or
`BLINDER_AUDIO2FACE_DIR`.

```json
{
  "directory": "/opt/audio2face",
  "python": "/opt/audio2face/bin/python"
}
```

```text
python3 audio2face.py --print-registry
BLINDER_AUDIO2FACE_STUB=1 python3 audio2face.py --print-registry
```

Register the printed document in `BLINDER_PROVIDERS`. Real runs set
`hardware` to `cuda`. Stub registry output uses `cpu`.

## Job

`blinder_submit_job` uses provider `audio2face` and task `lipsync`.

Inputs: one audio file (`.wav`, `.mp3`, `.flac`, or `.ogg`). Stub mode reads
PCM WAV with the standard library. Other formats synthesize a short envelope
unless a real backend is configured.

Parameters:

| Parameter | Meaning |
| --- | --- |
| `fps` | Curve sample rate. Default 30. |
| `emotion` | Optional emotion label forwarded to the backend. |
| `import_curves` | Default true. Recorded for a later job-status import. |
| `target` | Optional face mesh name for a later import. |
| `blink` / `saccades` / `nods` | Optional bools. Stub mode writes those keys when true. |

The artifact is `curves.json`:

```json
{"fps": 30, "frames": [{"shapes": {"jaw_drop": 0.2}, "nod": 0.0}]}
```

Shape names match `scripts/modules/blinder/gnm/lipsync.py`: `jaw_drop`,
`lower_lip_depressor_l` / `lower_lip_depressor_r`, `lip_funneler_lt` /
`lip_funneler_rt`, `eyes_closed_l` / `eyes_closed_r`, and the eye-look keys.
In-process `lipsync(..., curves="curves.json")` bakes those frames.

## HTTP contract

`POST {BLINDER_AUDIO2FACE_URL}/v1/lipsync` is multipart form data:

- `parameters`: JSON with `fps` and the optional fields above
- `input`: the audio file

The response is curves JSON (`{"fps", "frames"}`) or
`{"artifacts": [{"filename": "curves.json", "data_base64": "..."}]}`.
