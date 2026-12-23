# GNM prediction provider

The adapter fits a GNM head to a portrait, several photos, or a video. It
writes `gnm_params.npz` and `fit_summary.json`. Blinder does not ship
google-gnm, JAX, LiteRT, or the prediction checkpoints. CI runs the adapter
in stub mode and does not download weights.

Shape archives used to build the head are the local files from the in-process
GNM loader (`BLINDER_GNM_DIR` or `BLINDER_GNM_MODEL`). The prediction venv is
separate from the Direct3D venv and the sculpt accelerator venv.

## Install the venv

GNM needs Python 3.12 or 3.13.

```text
python3 -m venv /opt/blinder-gnm-predict
git clone https://github.com/google/GNM.git /opt/google-gnm
/opt/blinder-gnm-predict/bin/python -m pip install -e "/opt/google-gnm[predict]"
/opt/blinder-gnm-predict/bin/python -m pip install "jax[cuda13]"
```

`[predict]` is LiteRT, JAX, Optax, mediapy, and Pillow. Do not install
`[mitsuba]` or `[predict-all]`. The requirements list is
[`requirements-gnm-predict.txt`](requirements-gnm-predict.txt).

The adapter sets `XLA_PYTHON_CLIENT_PREALLOCATE=false` and
`XLA_PYTHON_CLIENT_ALLOCATOR=cuda_async` so JAX does not reserve most of the
card before the fit starts. An explicit environment value is left unchanged.
LiteRT defaults to CPU (`tflite_accelerator`).
That keeps GLR and GMR off the GPU on cards where the LiteRT GPU delegate
does not support the device. JAX still uses CUDA when `device` is `cuda`.

Checkpoints download into `GNM_CACHE_DIR` and `GNM_PREDICTION_CACHE_DIR` on
the first real run. Point `cache_dir` at a directory the venv can write.
Blinder itself never downloads them.

## `/etc/blinder/gnm_predict.json`

```json
{
  "python": "/opt/blinder-gnm-predict/bin/python",
  "device": "cuda",
  "tflite_accelerator": "cpu",
  "cache_dir": "/var/cache/blinder/gnm-predict",
  "version": "4.0",
  "variant": "head"
}
```

`python` is the venv interpreter. The adapter re-executes that interpreter
when the provider command starts a different Python. `device` is `cuda` or
`cpu`. `stub` may be true only for a host test. Environment variables
`BLINDER_GNM_PREDICT_PYTHON`, `BLINDER_GNM_PREDICT_DEVICE`,
`BLINDER_GNM_PREDICT_STUB`, `BLINDER_GNM_PREDICT_TFLITE`,
`BLINDER_GNM_PREDICT_CACHE`, `BLINDER_GNM_PREDICT_VERSION`, and
`BLINDER_GNM_PREDICT_VARIANT` override the file.

## `providers.json`

`hardware` is `cuda` so this job shares the single GPU lease with Direct3D,
the sculpt accelerator, and other CUDA providers.

```json
{
  "version": 1,
  "cache_dir": "/var/tmp/blinder-provider-cache",
  "providers": {
    "gnm_predict": {
      "command": [
        "/usr/bin/python3",
        "/ABS/PATH/TO/blinder/scripts/blinder_agent_kit/providers/gnm_predict.py",
        "--config",
        "/etc/blinder/gnm_predict.json"
      ],
      "version": "1.0.0",
      "tasks": ["fit_image", "fit_images", "fit_video", "predict_landmarks"],
      "outputs": ["gnm_params", "fit_summary"],
      "deterministic": false,
      "timeout_s": 3600,
      "hardware": "cuda"
    }
  }
}
```

`python3 gnm_predict.py --print-registry` prints a registry snippet.

## Tasks

| Task | Input | Result |
| --- | --- | --- |
| `fit_image` | one portrait | identity, expression, pose, camera |
| `fit_images` | photos of one person | shared identity, per-photo expression and camera |
| `fit_video` | one video | per-frame expression and pose. Clips longer than `max_chunk_frames` (default 150) are fitted in windows |
| `predict_landmarks` | one or more images | 729 landmarks and sigmas |

`run_fitter` false stops after the feed-forward GMR pass. `map_openxr` true
writes OpenXR weights when the mapper loads. `import_to_scene` defaults to
true. The first completed `blinder_job_status` then builds the head from the
local shape archive.

A missing venv or a missing google-gnm install writes `error.json` and names
this document.
