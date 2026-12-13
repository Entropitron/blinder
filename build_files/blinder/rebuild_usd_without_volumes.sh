#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build OpenUSD 26.08 the way build_files/build_environment/cmake/usd.cmake does,
# with OpenVDB and Vulkan off, and replace the precompiled USD in LIBDIR.
# Blinder does not use Hydra or Vulkan, and the CI lib snapshot has no
# VulkanHeaders, ShaderC, or SPIRV-Reflect packages.
# The precompiled libusd_ms needs OpenVDB, so this rebuilds USD without it.
#
# Usage:
#   rebuild_usd_without_volumes.sh /path/to/lib/<platform> [staging_dir]
#
# When staging_dir already contains the monolithic library (a CI cache hit),
# the compile is skipped and that tree is copied over LIBDIR.
# Linux uses gcc-14, patchelf, and readelf. macOS arm64 uses clang,
# install_name_tool, and fails if otool -L still shows openvdb.

set -euo pipefail

LIBDIR=${1:?LIBDIR (lib/<platform>) is required}
STAGING=${2:-${LIBDIR}/../usd-no-volume}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
USD_VERSION=26.08
USD_NAMESPACE=pxrBlender_v26_08
TARBALL_URL="https://github.com/PixarAnimationStudios/OpenUSD/archive/v${USD_VERSION}.tar.gz"
WORK=${USD_WORK_DIR:-/tmp/usd-no-volume-src}
HOST_OS=$(uname -s)

rewrite_macho() {
  local bin=$1
  local extra_rpath=${2:-}
  python3 - "$bin" "$extra_rpath" <<'PY'
import os
import subprocess
import sys

bin_path, extra_rpath = sys.argv[1], sys.argv[2]
real = os.path.realpath(bin_path)
os.chmod(real, os.stat(real).st_mode | 0o200)
ident = "@rpath/" + os.path.basename(real)
subprocess.check_call(["install_name_tool", "-id", ident, real])
out = subprocess.check_output(["otool", "-L", real], text=True)
for line in out.splitlines()[1:]:
    dep = line.strip().split(" (compatibility ", 1)[0]
    if not dep or dep.startswith(("/usr/", "/System/")):
        continue
    new = "@rpath/" + os.path.basename(dep)
    if dep != new:
        subprocess.check_call(["install_name_tool", "-change", dep, new, real])
if extra_rpath:
    added = subprocess.run(
        ["install_name_tool", "-add_rpath", extra_rpath, real],
        check=False,
        capture_output=True,
        text=True,
    )
    if added.returncode != 0 and "already" not in (added.stderr or ""):
        sys.stderr.write(added.stderr)
        sys.exit(added.returncode)
subprocess.check_call(["codesign", "--force", "--sign", "-", real])
PY
}

overlay() {
  local stage=$1
  local usd_lib
  usd_lib=$(find "$stage/lib" -maxdepth 1 \( \
    -name 'libusd_ms.so' -o -name 'libusd_usd_ms.so' \
    -o -name 'libusd_ms.dylib' -o -name 'libusd_usd_ms.dylib' \
    \) -print -quit)
  if [[ -z ${usd_lib} ]]; then
    echo "No monolithic USD library under ${stage}/lib" >&2
    exit 1
  fi
  mkdir -p "${LIBDIR}/usd/include" "${LIBDIR}/usd/lib" "${LIBDIR}/usd/plugin"
  rm -rf "${LIBDIR}/usd/include" "${LIBDIR}/usd/lib/usd" "${LIBDIR}/usd/plugin"
  mkdir -p "${LIBDIR}/usd/include" "${LIBDIR}/usd/lib/usd" "${LIBDIR}/usd/plugin"
  cp -a "${usd_lib}" "${LIBDIR}/usd/lib/$(basename "$usd_lib")"
  cp -a "${stage}/include/." "${LIBDIR}/usd/include/"
  if [[ -d ${stage}/lib/usd ]]; then
    cp -a "${stage}/lib/usd/." "${LIBDIR}/usd/lib/usd/"
  fi
  if [[ -d ${stage}/plugin ]]; then
    cp -a "${stage}/plugin/." "${LIBDIR}/usd/plugin/"
  fi
  local pxr
  pxr=$(find "$stage" -type d -name pxr -path '*/site-packages/pxr' -print -quit)
  if [[ -z ${pxr} ]]; then
    echo "USD Python package pxr was not installed" >&2
    exit 1
  fi
  local dest="${LIBDIR}/python/lib/python3.13/site-packages/pxr"
  mkdir -p "$(dirname "$dest")"
  rm -rf "$dest"
  cp -a "$pxr" "$dest"
  local installed="${LIBDIR}/usd/lib/$(basename "$usd_lib")"
  if [[ ${HOST_OS} == Darwin ]]; then
    rewrite_macho "$installed" "@loader_path"
    local so so_dir rel
    while IFS= read -r so; do
      so_dir=$(dirname "$so")
      rel=$(python3 -c 'import os,sys; print(os.path.relpath(sys.argv[1], sys.argv[2]))' "$LIBDIR" "$so_dir")
      rewrite_macho "$so" "@loader_path/${rel}/../lib"
    done < <(find "$dest" -type f \( -name '*.so' -o -name '*.dylib' \))
  elif command -v patchelf >/dev/null 2>&1; then
    # Same rpath harvest_rpath_lib / harvest_rpath_python apply. The monolith
    # lands next to the other bundled libraries. Python modules live under
    # python/lib/.../pxr, one directory deeper than USD's own install, and
    # the installed tree adds the version directory on top of LIBDIR.
    patchelf --set-rpath '$ORIGIN' "$installed"
    local so so_dir rel
    while IFS= read -r so; do
      so_dir=$(dirname "$so")
      rel=$(realpath --relative-to="$so_dir" "$LIBDIR")
      patchelf --set-rpath "\$ORIGIN/${rel}/../lib" "$so"
    done < <(find "$dest" -type f -name '*.so')
  fi
  echo "USD overlay:"
  if [[ ${HOST_OS} == Darwin ]]; then
    otool -L "$installed"
    if otool -L "$installed" | grep -q openvdb; then
      echo "Rebuilt USD still needs OpenVDB" >&2
      exit 1
    fi
  else
    readelf -d "$installed" | grep NEEDED || true
    if readelf -d "$installed" | grep -q openvdb; then
      echo "Rebuilt USD still needs OpenVDB" >&2
      exit 1
    fi
  fi
}

if [[ -e ${STAGING}/lib/libusd_ms.so || -e ${STAGING}/lib/libusd_usd_ms.so \
   || -e ${STAGING}/lib/libusd_ms.dylib || -e ${STAGING}/lib/libusd_usd_ms.dylib ]]; then
  echo "Using staged USD at ${STAGING}"
  overlay "$STAGING"
  exit 0
fi

for need in \
  "${LIBDIR}/python/bin/python3.13" \
  "${LIBDIR}/tbb/lib/cmake/TBB" \
  "${LIBDIR}/opensubdiv" \
  "${LIBDIR}/openimageio" \
  "${LIBDIR}/materialx" \
  "${LIBDIR}/imath"
do
  if [[ ! -e $need ]]; then
    echo "Missing precompiled dependency: $need" >&2
    exit 1
  fi
done

mkdir -p "$WORK"
if [[ ! -f ${WORK}/usd.tar.gz ]]; then
  curl -fsSL -o "${WORK}/usd.tar.gz" "$TARBALL_URL"
fi
rm -rf "${WORK}/src" "${WORK}/build"
mkdir -p "${WORK}/src"
tar -xzf "${WORK}/usd.tar.gz" -C "${WORK}/src" --strip-components=1

patch_dir="${ROOT}/build_files/build_environment/patches"
for patch in \
  usd.diff \
  usd_core_profile.diff \
  usd_ctor.diff \
  usd_noboost.diff \
  usd_no_vulkan_sdk.diff
do
  patch -p1 -d "${WORK}/src" < "${patch_dir}/${patch}"
done
rm -f "${WORK}/src/pxr/imaging/hgiVulkan/vk_mem_alloc.h"
patch -p1 -d "${WORK}/src" < "${patch_dir}/usd_storm_vulkan.diff"
patch -p1 -d "${WORK}/src" < "${patch_dir}/usd_vulkan_headless_3931.diff"

if [[ ${HOST_OS} == Darwin ]]; then
  imath_lib=$(find "${LIBDIR}/imath/lib" -maxdepth 1 -name 'libImath*.dylib' ! -name '*_debug*' -print -quit)
  tbb_lib=$(find "${LIBDIR}/tbb/lib" -maxdepth 1 -name 'libtbb.dylib' -print -quit)
  if [[ -z ${tbb_lib} ]]; then
    tbb_lib=$(find "${LIBDIR}/tbb/lib" -maxdepth 1 -name 'libtbb.*.dylib' ! -name '*malloc*' ! -name '*_debug*' -print -quit)
  fi
  c_compiler=${CC:-clang}
  cxx_compiler=${CXX:-clang++}
else
  imath_lib=$(echo "${LIBDIR}/imath/lib/"libImath.so* | awk '{print $1}')
  tbb_lib=$(echo "${LIBDIR}/tbb/lib/"libtbb.so* | awk '{print $1}')
  c_compiler=${CC:-gcc-14}
  cxx_compiler=${CXX:-g++-14}
fi
if [[ -z ${imath_lib} || -z ${tbb_lib} || ! -e ${imath_lib} || ! -e ${tbb_lib} ]]; then
  echo "Could not find Imath (${imath_lib:-missing}) or TBB (${tbb_lib:-missing}) in ${LIBDIR}" >&2
  exit 1
fi

cmake_args=(
  -G Ninja -S "${WORK}/src" -B "${WORK}/build"
  -DCMAKE_BUILD_TYPE=Release
  -DCMAKE_INSTALL_PREFIX="${STAGING}"
  -DCMAKE_C_COMPILER="${c_compiler}"
  -DCMAKE_CXX_COMPILER="${cxx_compiler}"
  -DPython3_ROOT_DIR="${LIBDIR}/python"
  -DPYTHON_INCLUDE_DIR="${LIBDIR}/python/include/python3.13"
  -DPYTHON_LIBRARY="${tbb_lib}"
  -DPYTHON_EXECUTABLE="${LIBDIR}/python/bin/python3.13"
  -DPython3_EXECUTABLE="${LIBDIR}/python/bin/python3.13"
  -DOPENSUBDIV_ROOT_DIR="${LIBDIR}/opensubdiv"
  -DOpenImageIO_ROOT="${LIBDIR}/openimageio"
  -DMaterialX_ROOT="${LIBDIR}/materialx"
  -DOPENEXR_LIBRARIES="${imath_lib}"
  -DOPENEXR_INCLUDE_DIR="${LIBDIR}/imath/include"
  -DImath_DIR="${LIBDIR}/imath/lib/cmake/Imath"
  -DPXR_SET_INTERNAL_NAMESPACE="${USD_NAMESPACE}"
  -DPXR_ENABLE_PYTHON_SUPPORT=ON
  -DPXR_USE_PYTHON_3=ON
  -DPXR_BUILD_IMAGING=ON
  -DPXR_BUILD_TESTS=OFF
  -DPXR_BUILD_EXAMPLES=OFF
  -DPXR_BUILD_TUTORIALS=OFF
  -DPXR_BUILD_USDVIEW=OFF
  -DPXR_ENABLE_HDF5_SUPPORT=OFF
  -DPXR_ENABLE_MATERIALX_SUPPORT=ON
  -DPXR_ENABLE_OPENVDB_SUPPORT=OFF
  -DPXR_BUILD_MONOLITHIC=ON
  -DPXR_ENABLE_OSL_SUPPORT=OFF
  -DPXR_ENABLE_GL_SUPPORT=ON
  -DPXR_ENABLE_VULKAN_SUPPORT=OFF
  -DPXR_BUILD_OPENIMAGEIO_PLUGIN=ON
  -DPXR_BUILD_OPENCOLORIO_PLUGIN=OFF
  -DPXR_ENABLE_PTEX_SUPPORT=OFF
  -DPXR_BUILD_USD_TOOLS=OFF
  -DBUILD_SHARED_LIBS=ON
  -DTBB_DIR="${LIBDIR}/tbb/lib/cmake/TBB"
  -DTBB_INCLUDE_DIRS="${LIBDIR}/tbb/include"
  -DTBB_LIBRARIES="${tbb_lib}"
  -DTBB_LIBRARIES_DEBUG="${tbb_lib}"
  -DTBB_LIBRARIES_RELEASE="${tbb_lib}"
)
if [[ ${HOST_OS} == Darwin ]]; then
  # usd.cmake: allow undefined Python symbols and let dyld resolve them.
  cmake_args+=(
    -DCMAKE_OSX_ARCHITECTURES=arm64
    "-DCMAKE_SHARED_LINKER_FLAGS=-Xlinker -undefined -Xlinker dynamic_lookup"
  )
fi

cmake "${cmake_args[@]}"
if [[ ${HOST_OS} == Darwin ]]; then
  ninja -C "${WORK}/build" -j 2 install
else
  ninja -C "${WORK}/build" install
fi
overlay "$STAGING"
