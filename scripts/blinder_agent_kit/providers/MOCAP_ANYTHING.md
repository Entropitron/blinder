<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# MoCapAnything external provider

[`mocap_anything.py`](mocap_anything.py) turns a video into a motion clip, or
a still image into a pose, by calling a host install of MoCapAnythingV2,
GVHMR, or SAM-3D-Body. Blinder is GPL-3.0-or-later.
[MoCapAnythingV2](https://github.com/phongdaot/MocapAnything) is MIT. GVHMR is
noncommercial. SAM-3D-Body stays under Meta's SAM License on the host.
This repository does not contain those sources, weights, or PyTorch. The
adapter never downloads them. A GVHMR or SAM-3D-Body run is a host install
only; the adapter forwards `backend` and does not vendor either project.

The host runs the adapter. The adapter then calls either an HTTP endpoint or
a CLI the user installed. Stub mode (`BLINDER_MOCAP_ANYTHING_STUB=1`) writes
a biped or quadruped BVH for video, or `pose.json` for a still image. A
missing backend without stub fails the job with the variable names below and
a pointer to this file.

## External install

Do this on the machine that will run the model, not inside the Blinder tree.
Install MoCapAnythingV2, or a GVHMR / SAM-3D-Body environment you are
licensed to use. Keep CUDA, PyTorch, and the checkpoints in that install.
Blinder does not start a weight download.

## Configuration

Environment variables override the same fields in `--config path.json`.
If `--config` is omitted, the adapter reads `BLINDER_MOCAP_ANYTHING_CONFIG`,
then `/etc/blinder/mocap_anything.json` when that file exists.

| Variable | Config key | Meaning |
| --- | --- | --- |
| `BLINDER_MOCAP_ANYTHING_URL` | `url` | HTTP base URL. Video posts to `/v1/video_to_motion`. A still posts to `/v1/image_pose`. |
| `BLINDER_MOCAP_ANYTHING_CMD` | `command` | User-installed command. A `.py` path is run with the configured Python. |
| `BLINDER_MOCAP_ANYTHING_DIR` | `directory` | Clone that contains `infer.py`, `demo.py`, `mocap_anything.py`, or `run.py`. |
| `BLINDER_MOCAP_ANYTHING_PYTHON` | `python` | Python from the external venv. |
| `BLINDER_MOCAP_ANYTHING_STUB` | `stub` | When true, write stub motion and skip the external backend. |

When `BLINDER_MOCAP_ANYTHING_URL` is set, the adapter uses HTTP and does not
start the CLI. Otherwise it uses `BLINDER_MOCAP_ANYTHING_CMD`, or
`BLINDER_MOCAP_ANYTHING_DIR`.

```json
{
  "directory": "/opt/mocap-anything",
  "python": "/opt/mocap-anything/bin/python"
}
```

```text
python3 mocap_anything.py --print-registry
BLINDER_MOCAP_ANYTHING_STUB=1 python3 mocap_anything.py --print-registry
```

Register the printed document in `BLINDER_PROVIDERS`. Real runs set
`hardware` to `cuda`. Stub registry output uses `cpu`.

## Job

`blinder_submit_job` uses provider `mocap_anything` and task
`video_to_motion` or `image_pose`.

Inputs:

- `video_to_motion`: one video (`.mp4`, `.mov`, `.webm`, `.mkv`, or `.avi`),
  optionally one skeleton (`.bvh` or `.json`)
- `image_pose`: one image (`.png`, `.jpg`, `.jpeg`, or `.webp`)

Parameters:

| Parameter | Meaning |
| --- | --- |
| `fps` | Motion sample rate. Default 30. Image stub writes `fps` 1. |
| `seed` | Optional integer seed. |
| `backend` | `mocap_anything` (default), `gvhmr`, or `sam3d`. Forwarded to the host install. |
| `import_motion` | Default true. Recorded for a later job-status import. |
| `target` | Optional armature name for a later import. |
| `foot_lock` | Default true. Recorded for a later `video_motion` ingest. |

Stub `video_to_motion` writes `generated.bvh`. The skeleton is quadruped when
the video or skeleton filename contains `dog`, `horse`, or `quad`, or when
skeleton joint names look like paws, hooves, or a tail. Otherwise it is a
Mixamo-like biped.

Stub `image_pose` writes `pose.json`:

```json
{
  "fps": 1,
  "up": "z",
  "joints": {"Hips": [[0, 0, 0.95], [0, 0, 0.95]]},
  "parents": {"Spine": "Hips"},
  "keypoints": {"Hips": [0, 0, 0.95]}
}
```

Joints are repeated for two frames so `video_motion` can load the track.
`keypoints` can also feed `blinder_pose` `from_image` when
`BLINDER_POSE_ESTIMATOR` points at that JSON file. The pose tool does not
run a model in-process.

In-process `video_motion.ingest` accepts the BVH or the pose JSON.
Backends `mocap_anything` and `sam3d` are allowed on ingest alongside the
existing names.

## HTTP contract

`POST {BLINDER_MOCAP_ANYTHING_URL}/v1/video_to_motion` or `/v1/image_pose`
is multipart form data:

- `parameters`: JSON with `fps`, `backend`, and the optional fields above
- `input`: the video or image
- `skeleton`: the optional skeleton file

The response is BVH text, pose JSON (`joints` or `keypoints`), or
`{"artifacts": [{"filename": "...", "data_base64": "..."}]}`.
