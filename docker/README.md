# Blinder OCI images

These recipes wrap an **already-built relocatable package**. They do not
compile Blender or Blinder from source.

## CPU image (default)

```bash
# From a package_release.py tarball:
docker/stage_package.sh --tarball dist/blinder-<version>-linux-x64.tar.gz
# Or from a local portable install:
docker/stage_package.sh --install-dir ./install_agent

docker build -t blinder:cpu -f Dockerfile .
docker run --rm blinder:cpu              # smoke: blinder --help, then smoke_test.py if staged
docker run --rm blinder:cpu --version
```

The same files work for `linux-arm64` when the staged tree is an arm64
relocatable package and the builder is arm64.

Runtime packages match the relocatable INSTALL.md notes: `libgl1`,
`libegl1`, `libx11-6`, plus `libopengl0` and `libxt6t64` on Ubuntu 24.04.

## CUDA image (optional)

```bash
docker/stage_package.sh --tarball dist/blinder-<version>-linux-x64.tar.gz
docker build -t blinder:cuda -f docker/Dockerfile.cuda .
docker run --rm --gpus all blinder:cuda
```

The CUDA recipe uses `nvidia/cuda` runtime as the base. NVIDIA drivers stay
on the host. Building the image does not require a GPU; running Cycles on
GPU does.

## What this does not do

- No from-scratch Blinder compile inside `docker build`
- No image publish, registry push, or release upload
- macOS is not an OCI target; use the relocatable `macos-arm64` tarball
