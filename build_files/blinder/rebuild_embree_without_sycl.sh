#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build Embree 4.4.1 the way build_files/build_environment/cmake/embree.cmake
# does, without SYCL and without the DPC++ compilers, and replace the
# precompiled Embree in LIBDIR.
#
# The precompiled libembree4.so is linked with a DPC++ compiler and DT_NEEDs
# libsycl.so.9. The agent build leaves the oneAPI device off, so that
# dependency is only there to carry the SYCL runtime.
#
# Usage:
#   rebuild_embree_without_sycl.sh /path/to/lib/linux_x64 [staging_dir]
#
# When staging_dir already contains lib/libembree4.so (a CI cache hit), the
# compile is skipped and that tree is copied over LIBDIR. The proof still runs.

set -euo pipefail

LIBDIR=${1:?LIBDIR (lib/linux_x64) is required}
STAGING=${2:-${LIBDIR}/../embree-cpu}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
# versions.cmake: EMBREE_VERSION 4.4.1, EMBREE_URI .../archive/v${EMBREE_VERSION}.zip
EMBREE_VERSION=4.4.1
TARBALL_URL="https://github.com/RenderKit/embree/archive/v${EMBREE_VERSION}.zip"
WORK=${EMBREE_WORK_DIR:-/tmp/embree-cpu-src}

prove() {
  local embree_so config oidn
  embree_so="${LIBDIR}/embree/lib/libembree4.so"
  if [[ ! -e ${embree_so} ]]; then
    embree_so=$(find "${LIBDIR}/embree/lib" -name 'libembree4.so*' -print -quit)
  fi
  if [[ -z ${embree_so} || ! -e ${embree_so} ]]; then
    echo "missing libembree4.so under ${LIBDIR}/embree/lib" >&2
    exit 1
  fi
  config=$(find "${LIBDIR}/embree/include" -name rtcore_config.h -print -quit)
  if [[ -z ${config} ]]; then
    echo "missing rtcore_config.h under ${LIBDIR}/embree/include" >&2
    exit 1
  fi
  oidn=$(find "${LIBDIR}/openimagedenoise/lib" -name 'libOpenImageDenoise_core.so' -print -quit)
  if [[ -z ${oidn} ]]; then
    oidn=$(find "${LIBDIR}/openimagedenoise/lib" -name 'libOpenImageDenoise_core.so*' -print -quit)
  fi
  if [[ -z ${oidn} || ! -e ${oidn} ]]; then
    echo "missing libOpenImageDenoise_core under ${LIBDIR}/openimagedenoise/lib" >&2
    exit 1
  fi

  echo "NEEDED entries for ${embree_so}:"
  readelf -d "${embree_so}" | grep NEEDED || true
  if readelf -d "${embree_so}" | grep -q libsycl; then
    echo "libembree4.so NEEDED lists libsycl" >&2
    exit 1
  fi
  if ! readelf -d "${embree_so}" | grep -q 'libtbb.so.12'; then
    echo "libembree4.so NEEDED does not list libtbb.so.12" >&2
    exit 1
  fi
  if grep -E '^[[:space:]]*#define[[:space:]]+EMBREE_SYCL_SUPPORT([[:space:]]|$)' "${config}"; then
    echo "${config} defines EMBREE_SYCL_SUPPORT" >&2
    exit 1
  fi
  echo "NEEDED entries for ${oidn}:"
  readelf -d "${oidn}" | grep NEEDED || true
  if readelf -d "${oidn}" | grep -q libsycl; then
    echo "libOpenImageDenoise_core NEEDED lists libsycl" >&2
    exit 1
  fi
  echo "Embree CPU proof passed (${embree_so}, ${config}, ${oidn})"
}

overlay() {
  local stage=$1 so
  if [[ ! -e ${stage}/lib/libembree4.so && -z $(find "${stage}/lib" -name 'libembree4.so*' -print -quit) ]]; then
    echo "No libembree4.so under ${stage}/lib" >&2
    exit 1
  fi
  if [[ ! -d ${stage}/include ]]; then
    echo "No Embree headers under ${stage}/include" >&2
    exit 1
  fi
  mkdir -p "${LIBDIR}/embree"
  rm -rf "${LIBDIR}/embree/include" "${LIBDIR}/embree/lib"
  cp -a "${stage}/include" "${LIBDIR}/embree/include"
  cp -a "${stage}/lib" "${LIBDIR}/embree/lib"
  if command -v patchelf >/dev/null 2>&1; then
    # The shared library is copied next to libtbb in the install lib dir.
    while IFS= read -r so; do
      if [[ -L ${so} ]]; then
        continue
      fi
      patchelf --set-rpath '$ORIGIN' "${so}"
    done < <(find "${LIBDIR}/embree/lib" -type f -name 'libembree4.so*')
  fi
  prove
}

if [[ -d ${STAGING}/lib ]] && [[ -n $(find "${STAGING}/lib" -name 'libembree4.so*' -print -quit) ]]; then
  echo "Using staged Embree at ${STAGING}"
  overlay "$STAGING"
  exit 0
fi

for need in \
  "${LIBDIR}/tbb/lib/cmake/TBB" \
  "${ROOT}/build_files/build_environment/patches/embree.diff"
do
  if [[ ! -e $need ]]; then
    echo "Missing dependency: $need" >&2
    exit 1
  fi
done

mkdir -p "$WORK"
if [[ ! -f ${WORK}/embree.zip ]]; then
  curl -fsSL -o "${WORK}/embree.zip" "$TARBALL_URL"
fi
rm -rf "${WORK}/src" "${WORK}/build"
mkdir -p "${WORK}/src"
python3 -c 'import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])' \
  "${WORK}/embree.zip" "${WORK}/unpack"
top=$(find "${WORK}/unpack" -mindepth 1 -maxdepth 1 -type d -print -quit)
if [[ -z ${top} ]]; then
  echo "Embree archive did not contain a source directory" >&2
  exit 1
fi
rm -rf "${WORK}/src"
mv "${top}" "${WORK}/src"
rmdir "${WORK}/unpack" 2>/dev/null || rm -rf "${WORK}/unpack"

patch -p1 -d "${WORK}/src" < "${ROOT}/build_files/build_environment/patches/embree.diff"

tbb_lib=$(echo "${LIBDIR}/tbb/lib/"libtbb.so* | awk '{print $1}')
if [[ ! -e ${tbb_lib} ]]; then
  echo "Missing bundled TBB library under ${LIBDIR}/tbb/lib" >&2
  exit 1
fi

cmake -G Ninja -S "${WORK}/src" -B "${WORK}/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="${STAGING}" \
  -DCMAKE_INSTALL_LIBDIR=lib \
  -DCMAKE_C_COMPILER="${CC:-gcc-14}" \
  -DCMAKE_CXX_COMPILER="${CXX:-g++-14}" \
  -DEMBREE_ISPC_SUPPORT=OFF \
  -DEMBREE_TUTORIALS=OFF \
  -DEMBREE_STATIC_LIB=OFF \
  -DEMBREE_RAY_MASK=ON \
  -DEMBREE_FILTER_FUNCTION=ON \
  -DEMBREE_BACKFACE_CULLING=OFF \
  -DEMBREE_BACKFACE_CULLING_CURVES=ON \
  -DEMBREE_BACKFACE_CULLING_SPHERES=ON \
  -DEMBREE_TASKING_SYSTEM=TBB \
  -DEMBREE_TBB_ROOT="${LIBDIR}/tbb" \
  -DTBB_ROOT="${LIBDIR}/tbb" \
  -DTBB_DIR="${LIBDIR}/tbb/lib/cmake/TBB" \
  -DEMBREE_MAX_ISA=AVX2 \
  -DEMBREE_SYCL_SUPPORT=OFF

ninja -C "${WORK}/build" install
overlay "$STAGING"
