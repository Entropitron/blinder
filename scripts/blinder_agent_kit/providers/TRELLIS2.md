<!-- SPDX-License-Identifier: GPL-3.0-or-later -->

# TRELLIS.2 mesh provider

[`trellis2.py`](trellis2.py) turns one reference image into a PBR GLB by
calling a TRELLIS.2 checkout that stays outside Blinder. Blinder is
GPL-3.0-or-later. This repository does not contain TRELLIS.2 source, CUDA
extensions, PyTorch, or model weights. The adapter never downloads
`microsoft/TRELLIS.2-4B`.

TRELLIS.2 code and weights follow their upstream license. Keep the clone,
checkpoints, and CUDA environment on the host that runs the model.

The host runs the adapter. The adapter then shells out to
`BLINDER_TRELLIS2_PYTHON` so Blinder's Python does not need torch. A missing
install without stub mode fails the job with the variable names below and a
pointer to this file. CI sets `BLINDER_TRELLIS2_STUB` and does not need a GPU
or weights.

## External install

Do this on the machine that will run the model, not inside the Blinder tree.

TRELLIS.2 needs Linux, an NVIDIA GPU with about 24 GB, and a CUDA 12.4
environment. The public clone is
[microsoft/TRELLIS.2](https://github.com/microsoft/TRELLIS.2). Follow that
repository's `setup.sh`. Download weights yourself. Blinder does not start
that download.

A typical image-to-GLB call loads `Trellis2ImageTo3DPipeline` from
`trellis2.pipelines`, runs one image, and exports a GLB with `mesh.export`
when that method exists, otherwise `o_voxel.postprocess.to_glb`.

## Configuration

Environment variables override the same fields in `--config path.json`.

| Variable | Config key | Meaning |
| --- | --- | --- |
| `BLINDER_TRELLIS2_DIR` | `trellis2_dir` | TRELLIS.2 checkout that contains the `trellis2` package. |
| `BLINDER_TRELLIS2_PYTHON` | `python` | Python from the TRELLIS.2 environment. |
| `BLINDER_TRELLIS2_MODEL` | `model` | Local model folder with `pipeline.json`, or a hub id already cached on the host. Default `microsoft/TRELLIS.2-4B`. |
| `BLINDER_TRELLIS2_DEVICE` | `device` | `cuda` (default) or another device string the pipeline accepts. |
| `BLINDER_TRELLIS2_STUB` | `stub` | Truthy value (`1`, `true`, `yes`) writes a stub GLB and skips the model. |

```json
{
  "trellis2_dir": "/opt/TRELLIS.2",
  "python": "/opt/trellis2/bin/python"
}
```

```text
python3 trellis2.py --print-registry
python3 trellis2.py --config /etc/blinder/trellis2.json --print-registry
```

`--print-registry` works with no install, including stub mode. Register the
printed document in `BLINDER_PROVIDERS`, or leave discovery to find
`trellis2.py` in the agent-kit providers directory.

## Job

`generate_mesh` accepts one reference image (`.png`, `.jpg`, `.jpeg`, or
`.webp`). Parameters may include `seed` and `import_mesh` (default true).
The adapter writes `output.glb` and `result.json` with a relative artifact
path. `metadata.output_paths` is set only when `output_path` copies the GLB
outside the job directory. The host attaches the cache path on status.

Stub mode writes a small GLB with a Principled material, a base-color
texture, and opacity below 1. It does not import torch.

## Import

`import_asset(path, generator="trellis2")` loads the GLB through the existing
glTF importer. PBR textures and glTF opacity stay on the imported material.
The importer does not run Direct3D clay cleanup and does not replace
materials that the file already has. Each mesh is marked
`blinder_generator` = `trellis2`.

When `import_mesh` is true, the first completed `blinder_job_status` imports
the mesh once and records the object names in `scene_import.json`.
