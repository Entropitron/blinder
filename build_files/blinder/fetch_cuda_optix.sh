#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Download the CUDA 13.4.1 compiler (nvcc V13.4.59, the compiler shipped with
# the cuda-compiler-13-4 13.4.1 meta-package) and the OptiX 9.0.0 headers.
# Both stay in the destination directory for the build. They are not copied
# into the Blinder install tree or the release tarball.
#
# The CUDA pieces are the Ubuntu 24.04 debs that nvcc needs, not the 4 GB
# runfile. OptiX is the official headers-only tag NVIDIA/optix-dev v9.0.0.
# The OptiX SDK installer itself is login-gated and is not downloaded.
#
# Usage:
#   fetch_cuda_optix.sh [destination_dir]

set -euo pipefail

DEST="${1:-$PWD/gpu-toolkits}"
CUDA_URL="https://developer.download.nvidia.com/compute/cuda/repos/ubuntu2404/x86_64"
OPTIX_TAG="v9.0.0"
OPTIX_REPO="https://github.com/NVIDIA/optix-dev.git"

CUDA_ROOT="$DEST/usr/local/cuda-13.4"
OPTIX_ROOT="$DEST/optix-9.0.0"

# name, sha256. Versions are the 13.4.1 compiler set: nvcc 13.4.59, not 13.4.92
# (that build belongs to CUDA 13.4.2).
CUDA_DEBS=(
  "cccl-13-4_13.3.4.2.1-1_amd64.deb f3ec17df1a1bbcc22beaeaaca3a5b9f482b4125fdddf14f6149c62161a9d2dd1"
  "cuda-cudart-13-4_13.4.49-1_amd64.deb 50861b97797e5633bae5d732dd0637860574ce13b7e68e173dcfd68a974a1ecf"
  "cuda-cudart-dev-13-4_13.4.49-1_amd64.deb f5c66124d557e60e81bf594c82d2d5deeade5d581b9e8b8cde9a726cb92c8e5a"
  "cuda-culibos-dev-13-4_13.4.49-1_amd64.deb 77a787bbf0e150c093115613328f9f9a8f0fdfe64eb009c0e03fc148372eca81"
  "cuda-driver-dev-13-4_13.4.49-1_amd64.deb 708c42b8a4296f0a5004681995a7614efbb54e36827e833dfba8fb822ebd3bea"
  "cuda-crt-13-4_13.4.59-1_amd64.deb 7278904f5afddd833cda32aae75c3e25d18bab0eb5e9b99f6177aae1836f9a9a"
  "cuda-nvcc-13-4_13.4.59-1_amd64.deb 3a4edcceadc04fb59f1ec04f6a01dc4b23df6cc2b69591dc7d3a1abfd692eb7e"
  "libnvptxcompiler-13-4_13.4.59-1_amd64.deb 051b3053fecb344a8f3d1a2f1ee3af62b7512de5c541674d624653c3991c9b44"
  "libnvvm-13-4_13.4.59-1_amd64.deb c15ccc1d980231e7a36abcea8a04df93ac32b9793fdb94efbcff8c9173626f9e"
)

if [[ ! -x "$CUDA_ROOT/bin/nvcc" ]]; then
  mkdir -p "$DEST/debs"
  for entry in "${CUDA_DEBS[@]}"; do
    deb="${entry%% *}"
    want="${entry##* }"
    echo "Fetching $deb"
    curl -fsSL -o "$DEST/debs/$deb" "$CUDA_URL/$deb"
    echo "$want  $DEST/debs/$deb" | sha256sum -c -
    dpkg-deb -x "$DEST/debs/$deb" "$DEST"
  done
  rm -rf "$DEST/debs"
fi

if [[ ! -f "$OPTIX_ROOT/include/optix.h" ]]; then
  rm -rf "$OPTIX_ROOT"
  git clone --depth 1 --branch "$OPTIX_TAG" "$OPTIX_REPO" "$OPTIX_ROOT"
  rm -rf "$OPTIX_ROOT/.git"
fi

nvcc_version="$("$CUDA_ROOT/bin/nvcc" --version)"
echo "$nvcc_version"
echo "$nvcc_version" | grep -q "release 13.4, V13.4.59"
grep -q "^#define OPTIX_VERSION 90000$" "$OPTIX_ROOT/include/optix.h"
test ! -e "$OPTIX_ROOT/lib"
test ! -e "$OPTIX_ROOT/SDK"

if [[ -n "${GITHUB_ENV:-}" ]]; then
  echo "BLINDER_CUDA_ROOT=$CUDA_ROOT" >> "$GITHUB_ENV"
  echo "BLINDER_OPTIX_ROOT=$OPTIX_ROOT" >> "$GITHUB_ENV"
fi
echo "BLINDER_CUDA_ROOT=$CUDA_ROOT"
echo "BLINDER_OPTIX_ROOT=$OPTIX_ROOT"
