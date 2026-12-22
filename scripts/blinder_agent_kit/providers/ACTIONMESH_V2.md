<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# ActionMeshV2 external provider

[`actionmesh_v2.py`](actionmesh_v2.py) animates a mesh from a video by calling
an ActionMeshV2 install that stays outside Blinder. Blinder is
GPL-3.0-or-later. [ActionMeshV2](https://github.com/facebookresearch/ActionMeshV2)
and its weights are under Meta's Noncommercial Research License, which is not
compatible with that license. This repository does not contain ActionMeshV2
source, weights, or its noncommercial Python packages. The adapter never
downloads them.

The host runs the adapter. The adapter then calls either an HTTP endpoint or
a CLI the user installed. A missing backend fails the job with the variable
names below and a pointer to this file.

## External install

Do this on the machine that will run the model, not inside the Blinder tree.

ActionMeshV2 needs an NVIDIA GPU and PyTorch `>= 2.4` with torchvision for
that CUDA version. An RTX 5070 is Blackwell `sm_120` and needs CUDA 12.8 or
newer and PyTorch `>= 2.7`. The public install is:

```bash
git clone https://github.com/facebookresearch/ActionMeshV2.git
cd ActionMeshV2
git submodule update --init --recursive
pip install -r requirements.txt
pip install -e .
pip install diso --no-build-isolation
```

`diso` is required for mesh output. `gsplat` is optional and only needed when
the external install generates 3D Gaussians:

```bash
pip install gsplat --no-binary gsplat --no-build-isolation
```

A 12 GB GPU, including an RTX 5070, should run with `--low_vram`. The public
docs say that flag keeps the same result and runs slower.

Weights are downloaded by that external install on its first run, from
Hugging Face, into the user's cache. Blinder does not start that download.
The public weight set includes ActionMeshV2, DINOv2, TripoSG, and RMBG-1.4.
TripoSplat is only for the Gaussian path.

## Configuration

Environment variables override the same fields in `--config path.json`.
If `--config` is omitted, the adapter reads `BLINDER_ACTIONMESH_V2_CONFIG`,
then `/etc/blinder/actionmesh_v2.json` when that file exists.

| Variable | Config key | Meaning |
| --- | --- | --- |
| `BLINDER_ACTIONMESH_V2_URL` | `url` | HTTP base URL. The adapter posts to `/v1/animate`. |
| `BLINDER_ACTIONMESH_V2_CMD` | `command` | User-installed command. A `.py` path is run with the configured Python. |
| `ACTIONMESH_V2_DIR` | `directory` | Clone that contains `inference/video_to_4d.py`. `BLINDER_ACTIONMESH_V2_DIR` is accepted as an alias. |
| `BLINDER_ACTIONMESH_V2_PYTHON` | `python` | Python from the external venv. |

When `BLINDER_ACTIONMESH_V2_URL` is set, the adapter uses HTTP and does not
start the CLI. Otherwise it uses `BLINDER_ACTIONMESH_V2_CMD`, or
`ACTIONMESH_V2_DIR` with `inference/video_to_4d.py`.

```json
{
  "directory": "/opt/ActionMeshV2",
  "python": "/opt/actionmesh-v2/bin/python"
}
```

```text
python3 actionmesh_v2.py --print-registry
python3 actionmesh_v2.py --config /etc/blinder/actionmesh_v2.json --print-registry
```

Register the printed document in `BLINDER_PROVIDERS`. `hardware` is `cuda`,
so the job takes the single GPU lease.

## Job

`blinder_submit_job` uses provider `actionmesh_v2` and task `animate` or
`video_to_4d`.

Inputs are files:

- one video (`.mp4`, `.mov`, `.webm`, `.mkv`, or `.avi`), or
- at least 16 frame images, which the adapter stages as a folder for `--input`
- optionally one reference mesh (`.glb`, `.usd`, `.obj`, and the other USD suffixes Blinder imports)

The public ActionMeshV2 CLI documents a Y-up GLB or OBJ posed as the first
frame. The adapter also accepts a USD reference and forwards that path.

Parameters:

| Parameter | Meaning |
| --- | --- |
| `low_vram` | Pass `--low_vram` on the CLI, and `low_vram` in the HTTP JSON. Set true on a 12 GB GPU. |
| `fps` | Forwarded to HTTP, to a custom command as `--fps`, and to the stock CLI in `BLINDER_ACTIONMESH_V2_FPS`. |
| `seed` | Forwarded the same way, as `--seed` and `BLINDER_ACTIONMESH_V2_SEED`. |
| `output_format` | `glb` (default) or `usd`. |
| `import_mesh` | Default true. The first completed `blinder_job_status` imports the mesh. |

The stock CLI is called as:

```text
python inference/video_to_4d.py --input <video-or-frame-folder> --output <dir> [--asset mesh] [--low_vram]
```

That CLI writes `animated.glb`, and `frames/mesh_###.glb` when the external
run was asked to save frames. The adapter returns those mesh files. If the
backend returns USD, that file is returned too. `output_format: usd` prefers
a USD artifact when one exists. Blinder imports GLB and USD with the existing
asset importer. No new MCP tool is added. Use `blinder_providers`,
`blinder_submit_job`, and `blinder_job_status`.

## HTTP contract

`POST {BLINDER_ACTIONMESH_V2_URL}/v1/animate` is multipart form data:

- `parameters`: JSON with `low_vram`, `output_format`, and optional `fps` and `seed`
- `input`: the video file, when the job has a video
- `frames`: each frame image, when the job has a frame sequence
- `asset`: the optional reference mesh

The response is a mesh body (`animated.glb` or USD) or JSON:

```json
{"artifacts": [{"filename": "animated.glb", "data_base64": "..."}]}
```

An unreachable URL fails with the URL and `BLINDER_ACTIONMESH_V2_URL`.
