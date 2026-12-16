# Sculpt accelerator helper

The helper is a venv Blinder does not ship. CI does not download torch. The
default tests stub the provider and never import torch.

SteamBox, where this is verified: NVIDIA RTX 5070, compute capability 12.0,
driver 620.85, CUDA 13.5, torch 2.14.1+cu130.

## What a GPU run needs

A plain checkout of this repo. No Blender binary and no C++ build. The
opt-in test drives `sculpt_accel.py` the way the provider pool does.

1. The helper venv, for example `/opt/blinder-sculpt-accel`.
2. `/etc/blinder/sculpt_accel.json` naming that venv.
3. A providers registry, and `BLINDER_PROVIDERS` pointing at it, so the pool
   command is the real adapter.
4. A GPU the venv can see (`cuda` on SteamBox).

## Install the venv

```text
python3 -m venv /opt/blinder-sculpt-accel
/opt/blinder-sculpt-accel/bin/python -m pip install -r scripts/blinder_agent_kit/providers/requirements-sculpt-accel.txt
```

The requirements file pins `torch==2.14.1+cu130` and pulls it from the
`cu130` wheel index. Numpy is installed into the same venv. Do not point
this venv at the Direct3D environment.

Check the GPU from that venv:

```text
/opt/blinder-sculpt-accel/bin/python -c "import torch; print(torch.__version__, torch.cuda.get_device_capability())"
```

That prints `2.14.1+cu130` and `(12, 0)` on the 5070.

## `/etc/blinder/sculpt_accel.json`

```json
{
  "python": "/opt/blinder-sculpt-accel/bin/python",
  "device": "cuda"
}
```

`python` is required. `device` is `cuda` (the default) or `mps`. Those are
the only keys. `BLINDER_SCULPT_ACCEL_PYTHON` and `BLINDER_SCULPT_ACCEL_DEVICE`
override the file.

## `providers.json`

`BLINDER_PROVIDERS` points at this file. `command[0]` is an absolute Python
that can start the adapter. The adapter reads `sculpt_accel.json` and
re-executes the helper venv, so `command[0]` does not have to be the venv.
`hardware` must be `cuda` or `mps` and must match `device` in
`sculpt_accel.json`. Use the absolute path of `sculpt_accel.py` in this
checkout, or the copy under the Blinder `agent-kit` install if you have one.
The opt-in test does not need that install.

```json
{
  "version": 1,
  "cache_dir": "/var/tmp/blinder-provider-cache",
  "providers": {
    "sculpt_accel": {
      "command": [
        "/usr/bin/python3",
        "/ABS/PATH/TO/blinder/scripts/blinder_agent_kit/providers/sculpt_accel.py",
        "--config",
        "/etc/blinder/sculpt_accel.json"
      ],
      "version": "1.0.0",
      "tasks": ["sculpt"],
      "outputs": ["mesh"],
      "deterministic": false,
      "timeout_s": 600,
      "hardware": "cuda"
    }
  }
}
```

Replace `/ABS/PATH/TO/blinder` with the checkout. Add `parameters` from
`sculpt_accel.py --print-registry` before pointing a live Blinder server at
the file. That object is the op schema (`smooth`, `detail_smooth`, `inflate`,
`fit_silhouette`, `clay`, `crease`, `pinch`, `offset`, `grab`, `scale_region`,
`rotate`, `twist`, `bend`, `flatten`). The opt-in test writes `request.json` itself and does not
read `parameters`. The command, version, tasks, outputs, deterministic,
timeout, and hardware above are the fields the pool requires.

`hardware` of `cuda` or `mps` takes the pool's single GPU lease. Do not
register this helper to run beside Direct3D.

## Opt-in GPU test

From the checkout, with `BLINDER_PROVIDERS` set:

```text
BLINDER_SCULPT_GPU=1 /opt/blinder-sculpt-accel/bin/python tests/blinder/sculpt_gpu_test.py
```

`--gpu` selects the same mode. Unset, the file runs every op branch against
a stub helper that writes the CPU positions back, prints the comparison
lines, and exits 0. CI leaves the flag unset, so CI never downloads torch.

The test runs every helper op through the providers.json command and
compares it with the CPU path:

| Op | Comparison |
| --- | --- |
| `smooth` (laplacian and taubin) | spec §24 iterative: max \|GPU−CPU\| < 1e-5 × bbox diagonal |
| `detail_smooth` | spec §24 iterative: max \|GPU−CPU\| < 1e-5 × bbox diagonal |
| `inflate` (`amount_m` and `volume_pct`) | spec §24 single-pass: max \|GPU−CPU\| < 1e-6 × bbox diagonal |
| `clay`, `crease`, `pinch` | spec §24 single-pass: max \|GPU−CPU\| < 1e-6 × bbox diagonal |
| `offset`, `grab`, `scale_region`, `rotate`, `twist`, `bend`, `flatten` | spec §24 single-pass: max \|GPU−CPU\| < 1e-6 × bbox diagonal |
| `draw`, `fill`, `scrape`, `blob` | spec §24 single-pass: max \|GPU−CPU\| < 1e-6 × bbox diagonal |
| `relax` | spec §24 iterative: max \|GPU−CPU\| < 1e-5 × bbox diagonal |
| `noise_displace`, `scatter_stamp`, `wear`, `pattern` | spec §24 single-pass: max \|GPU−CPU\| < 1e-6 × bbox diagonal. `noise_displace` and `scatter_stamp` use the SplitMix64 hash |
| `fit_mesh` | spec §24 iterative: max \|GPU−CPU\| < 1e-5 × bbox diagonal. Closest-point and chamfer run in torch. `match_measurements` and `match_volume` stay on cpu |
| `stroke` | spec §24 single-pass: max \|GPU−CPU\| < 1e-6 × bbox diagonal. Stamp and tube dabs, bilinear alpha, and the brush move |
| `fit_silhouette` | mean hard IoU at least the CPU distance-field IoU minus 0.05, and symmetric vertex-to-mesh Hausdorff at most 0.10 × the starting bbox diagonal |

`fit_silhouette` on cuda/mps is the torch soft silhouette, the soft IoU
loss, backward, and SGD. Those tensors stay on the device. The CPU distance
field stays the path for `cpu` and for a missing helper. The test prints
`device_s` from the helper and `wall_s` around the process for each op.

CUDA float64 is what §24 is measured with. MPS has no float64 kernels, so
the helper runs MPS in float32 and the same numeric gates still apply.
