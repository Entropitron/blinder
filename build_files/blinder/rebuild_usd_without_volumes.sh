#!/usr/bin/env bash
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build OpenUSD 26.08 the way build_files/build_environment/cmake/usd.cmake does,
# with PXR_ENABLE_OPENVDB_SUPPORT=OFF, and replace the precompiled USD in LIBDIR.
# The Blender lib-linux_x64 snapshot ships a monolithic libusd_ms that DT_NEEDs
# libopenvdb.so. Blinder does not ship OpenVDB, so that library has to be rebuilt.
#
# Usage:
#   rebuild_usd_without_volumes.sh /path/to/lib/linux_x64 [staging_dir]
#
# When staging_dir already contains lib/libusd_ms.so (a CI cache hit), the
# compile is skipped and that tree is copied over LIBDIR.

set -euo pipefail

LIBDIR=${1:?LIBDIR (lib/linux_x64) is required}
STAGING=${2:-${LIBDIR}/../usd-no-volume}
ROOT=$(cd "$(dirname "$0")/../.." && pwd)
USD_VERSION=26.08
USD_NAMESPACE=pxrBlender_v26_08
TARBALL_URL="https://github.com/PixarAnimationStudios/OpenUSD/archive/v${USD_VERSION}.tar.gz"
WORK=${USD_WORK_DIR:-/tmp/usd-no-volume-src}

overlay() {
  local stage=$1
  local usd_lib
  usd_lib=$(find "$stage/lib" -maxdepth 1 \( -name 'libusd_ms.so' -o -name 'libusd_usd_ms.so' \) -print -quit)
  if [[ -z ${usd_lib} ]]; then
    echo "No monolithic USD library under ${stage}/lib" >&2
    exit 1
  fi
  mkdir -p "${LIBDIR}/usd/include" "${LIBDIR}/usd/lib" "${LIBDIR}/usd/plugin"
  rm -rf "${LIBDIR}/usd/include" "${LIBDIR}/usd/lib/usd" "${LIBDIR}/usd/plugin"
  mkdir -p "${LIBDIR}/usd/include" "${LIBDIR}/usd/lib/usd" "${LIBDIR}/usd/plugin"
  cp -a "${stage}/include/." "${LIBDIR}/usd/include/"
  cp -a "${usd_lib}" "${LIBDIR}/usd/lib/$(basename "$usd_lib")"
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
  if command -v patchelf >/dev/null 2>&1; then
    # Same rpath harvest_rpath_lib / harvest_rpath_python apply. The monolith
    # lands next to the other bundled libraries. Python modules live under
    # python/lib/.../pxr, one directory deeper than USD's own install, and
    # the installed tree adds the version directory on top of LIBDIR.
    patchelf --set-rpath '$ORIGIN' "${LIBDIR}/usd/lib/$(basename "$usd_lib")"
    local so so_dir rel
    while IFS= read -r so; do
      so_dir=$(dirname "$so")
      rel=$(realpath --relative-to="$so_dir" "$LIBDIR")
      patchelf --set-rpath "\$ORIGIN/${rel}/../lib" "$so"
    done < <(find "$dest" -type f -name '*.so')
  fi
  echo "USD overlay:"
  readelf -d "${LIBDIR}/usd/lib/$(basename "$usd_lib")" | grep NEEDED || true
  if readelf -d "${LIBDIR}/usd/lib/$(basename "$usd_lib")" | grep -q openvdb; then
    echo "Rebuilt USD still needs OpenVDB" >&2
    exit 1
  fi
}

if [[ -e ${STAGING}/lib/libusd_ms.so || -e ${STAGING}/lib/libusd_usd_ms.so ]]; then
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

imath_lib=$(echo "${LIBDIR}/imath/lib/"libImath.so* | awk '{print $1}')
tbb_lib=$(echo "${LIBDIR}/tbb/lib/"libtbb.so* | awk '{print $1}')

cmake -G Ninja -S "${WORK}/src" -B "${WORK}/build" \
  -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_INSTALL_PREFIX="${STAGING}" \
  -DCMAKE_C_COMPILER="${CC:-gcc-14}" \
  -DCMAKE_CXX_COMPILER="${CXX:-g++-14}" \
  -DPython3_ROOT_DIR="${LIBDIR}/python" \
  -DPYTHON_INCLUDE_DIR="${LIBDIR}/python/include/python3.13" \
  -DPYTHON_LIBRARY="${tbb_lib}" \
  -DPYTHON_EXECUTABLE="${LIBDIR}/python/bin/python3.13" \
  -DPython3_EXECUTABLE="${LIBDIR}/python/bin/python3.13" \
  -DOPENSUBDIV_ROOT_DIR="${LIBDIR}/opensubdiv" \
  -DOpenImageIO_ROOT="${LIBDIR}/openimageio" \
  -DMaterialX_ROOT="${LIBDIR}/materialx" \
  -DOPENEXR_LIBRARIES="${imath_lib}" \
  -DOPENEXR_INCLUDE_DIR="${LIBDIR}/imath/include" \
  -DImath_DIR="${LIBDIR}/imath/lib/cmake/Imath" \
  -DPXR_SET_INTERNAL_NAMESPACE="${USD_NAMESPACE}" \
  -DPXR_ENABLE_PYTHON_SUPPORT=ON \
  -DPXR_USE_PYTHON_3=ON \
  -DPXR_BUILD_IMAGING=ON \
  -DPXR_BUILD_TESTS=OFF \
  -DPXR_BUILD_EXAMPLES=OFF \
  -DPXR_BUILD_TUTORIALS=OFF \
  -DPXR_BUILD_USDVIEW=OFF \
  -DPXR_ENABLE_HDF5_SUPPORT=OFF \
  -DPXR_ENABLE_MATERIALX_SUPPORT=ON \
  -DPXR_ENABLE_OPENVDB_SUPPORT=OFF \
  -DPXR_BUILD_MONOLITHIC=ON \
  -DPXR_ENABLE_OSL_SUPPORT=OFF \
  -DPXR_ENABLE_GL_SUPPORT=ON \
  -DPXR_ENABLE_VULKAN_SUPPORT=ON \
  -DPXR_BUILD_OPENIMAGEIO_PLUGIN=ON \
  -DPXR_BUILD_OPENCOLORIO_PLUGIN=OFF \
  -DPXR_ENABLE_PTEX_SUPPORT=OFF \
  -DPXR_BUILD_USD_TOOLS=OFF \
  -DBUILD_SHARED_LIBS=ON \
  -DTBB_DIR="${LIBDIR}/tbb/lib/cmake/TBB" \
  -DTBB_INCLUDE_DIRS="${LIBDIR}/tbb/include" \
  -DTBB_LIBRARIES="${tbb_lib}" \
  -DTBB_LIBRARIES_DEBUG="${tbb_lib}" \
  -DTBB_LIBRARIES_RELEASE="${tbb_lib}" \
  -DVulkanHeaders_ROOT="${LIBDIR}/vulkan_headers" \
  -DVulkanLoader_ROOT="${LIBDIR}/vulkan_loader" \
  -DVulkanUtilityLibraries_ROOT="${LIBDIR}/vulkan_headers" \
  -DVulkanMemoryAllocator_ROOT="${LIBDIR}/vulkan_memory_allocator" \
  -DShaderC_ROOT="${LIBDIR}/shaderc" \
  -DSpirvReflect_ROOT="${LIBDIR}/spirv_reflect"

ninja -C "${WORK}/build" install
overlay "$STAGING"
