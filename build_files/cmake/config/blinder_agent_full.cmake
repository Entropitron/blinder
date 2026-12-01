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
#
# Example usage:
#   cmake -G Ninja -C build_files/cmake/config/blinder_agent_full.cmake -S . -B build_agent

include("${CMAKE_CURRENT_LIST_DIR}/blinder_agent.cmake")

set(WITH_LIBS_PRECOMPILED     ON  CACHE BOOL "" FORCE)
set(WITH_USD                  ON  CACHE BOOL "" FORCE)
set(WITH_MATERIALX            ON  CACHE BOOL "" FORCE)
set(WITH_DRACO                ON  CACHE BOOL "" FORCE)
set(WITH_MESHOPTIMIZER        ON  CACHE BOOL "" FORCE)
set(WITH_EMBREE               ON  CACHE BOOL "" FORCE)
set(WITH_OPENIMAGEDENOISE     ON  CACHE BOOL "" FORCE)
set(WITH_OPENSUBDIV           ON  CACHE BOOL "" FORCE)
