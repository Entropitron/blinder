# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

# Full-featured Blinder headless AI-agent configuration for Linux (x64/arm64)
# and macOS (arm64) using Blender's precompiled 5.3 dependency libraries.
#
# Extends `blinder_agent.cmake` with the USD / glTF-first interchange and
# high-performance headless Cycles tier:
#   - OpenUSD (.usda / .usdc / .usdz) + native `pxr` Python bindings
#   - MaterialX shader network interchange
#   - Draco + meshoptimizer glTF 2.0 mesh compression
#   - Intel Embree 4 fast CPU raytracing
#   - Intel OpenImageDenoise (OIDN) low-sample render denoising
#   - OpenSubdiv Catmull-Clark subdivision surfaces
#   - OpenVDB (required by the precompiled monolithic libusd_ms)
#
# Example usage:
#   cmake -G Ninja -C build_files/cmake/config/blinder_agent_full.cmake -S . -B build_agent

include("${CMAKE_CURRENT_LIST_DIR}/blinder_agent.cmake")

# Headless asset builds do not use the video sequence editor. Repeated here so
# the full preset keeps it off even if the base preset changes.
set(WITH_SEQUENCER            OFF CACHE BOOL "" FORCE)
# Repeated so the full preset keeps the editors off even if the base preset changes.
set(WITH_SCULPT_PAINT         OFF CACHE BOOL "" FORCE)
set(WITH_GREASE_PENCIL_EDITOR OFF CACHE BOOL "" FORCE)
set(WITH_UI_EDITORS           OFF CACHE BOOL "" FORCE)
set(WITH_COMPOSITOR           OFF CACHE BOOL "" FORCE)
set(WITH_DRAW_ENGINES         OFF CACHE BOOL "" FORCE)

set(WITH_LIBS_PRECOMPILED     ON  CACHE BOOL "" FORCE)
set(WITH_USD                  ON  CACHE BOOL "" FORCE)
set(WITH_MATERIALX            ON  CACHE BOOL "" FORCE)
set(WITH_DRACO                ON  CACHE BOOL "" FORCE)
set(WITH_MESHOPTIMIZER        ON  CACHE BOOL "" FORCE)
set(WITH_EMBREE               ON  CACHE BOOL "" FORCE)
set(WITH_OPENIMAGEDENOISE     ON  CACHE BOOL "" FORCE)
set(WITH_OPENSUBDIV           ON  CACHE BOOL "" FORCE)

# Precompiled USD (build_files/build_environment/cmake/usd.cmake) sets
# PXR_ENABLE_OPENVDB_SUPPORT=ON, so libusd_ms.so DT_NEEDs libopenvdb.so.
# Linux links that library via OPENVDB_LIBRARIES (FindOpenVDB); macOS also
# appends libblosc from openvdb/lib onto OPENVDB_LIBRARIES. Blosc itself is
# compiled into the precompiled OpenVDB (BLOSC_USE_STATIC_LIBS=ON) and the
# WITH_OPENVDB_BLOSC definition must match. TBB is required: CMakeLists.txt
# turns USD and OpenVDB back off when WITH_TBB is off.
#
# Left at their existing defaults on purpose:
# - WITH_OPENVDB_3_ABI_COMPATIBLE stays OFF (blender_release.cmake does not
#   enable it). The precompiled library is the native v13 ABI, not the v3
#   compatibility ABI.
# - WITH_NANOVDB stays OFF (set by blinder_agent.cmake). NanoVDB is header-only
#   and is not a DT_NEEDED of libusd_ms or MaterialX.
# - WITH_ALEMBIC stays OFF. Alembic is not a USD or MaterialX link dependency.
set(WITH_TBB                  ON  CACHE BOOL "" FORCE)
set(WITH_OPENVDB              ON  CACHE BOOL "" FORCE)
set(WITH_OPENVDB_BLOSC        ON  CACHE BOOL "" FORCE)
