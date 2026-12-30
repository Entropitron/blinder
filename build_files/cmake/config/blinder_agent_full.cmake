# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

# Full-featured Blinder headless AI-agent configuration for Linux (x64/arm64)
# and macOS (arm64) using Blinder's precompiled 5.3 dependency libraries.
#
# Extends `blinder_agent.cmake` with the USD / glTF-first interchange and
# high-performance headless Cycles tier:
#   - OpenUSD (.usda / .usdc / .usdz) + native `pxr` Python bindings
#   - MaterialX shader network interchange
#   - Draco + meshoptimizer glTF 2.0 mesh compression
#   - QuadriFlow quad remesh (BSD-3-Clause; vendored LEMON stays in extern/quadriflow)
#   - CoACD convex decomposition (MIT; CDT headers are MPL-2.0). OpenVDB preprocess stays off.
#   - Intel Embree 4 fast CPU raytracing
#   - Intel OpenImageDenoise (OIDN) low-sample render denoising
#   - OpenSubdiv Catmull-Clark subdivision surfaces
#   - USD rebuilt without OpenVDB volume support (libusd_ms does not need OpenVDB)
#   - Cycles CUDA cubins and OptiX PTX (toolkit and headers come from CI;
#     they are not vendored and are not installed into the tarball)
#   - KTX2 / BasisU for glTF (KHR_texture_basisu). USD does not write KTX2.
#   - Still-image compositor (FFTW3 glare and convolve). Video, tracking,
#     and sequencer nodes stay out.
#   - Movie output through Blender's precompiled static FFmpeg (GPL-3.0-or-later,
#     libx264, no nonfree). MP4/MOV defaults are +faststart and BT.709.
#     Audaspace and the video sequence editor stay off.
#   - Bullet rigid bodies. The base preset leaves WITH_BULLET off.
#   - Manifold booleans (Apache-2.0). The base preset leaves WITH_MANIFOLD off.
#     Exact GMP and Float stay available. The result is still a mesh.
#
# Example usage:
#   cmake -G Ninja -C build_files/cmake/config/blinder_agent_full.cmake -S . -B build_agent

include("${CMAKE_CURRENT_LIST_DIR}/blinder_agent.cmake")

# Headless asset builds do not use the video sequence editor. Repeated here so
# the full preset keeps it off even if the base preset changes.
set(WITH_SEQUENCER            OFF CACHE BOOL "" FORCE)
# Movie output without Audaspace. The slim preset leaves WITH_CODEC_FFMPEG off.
# This links Blender's precompiled static FFmpeg (GPL-3.0-or-later, libx264,
# no libfdk_aac, no nonfree) from lib/<platform>/ffmpeg.
set(WITH_CODEC_FFMPEG         ON  CACHE BOOL "" FORCE)
set(WITH_AUDASPACE            OFF CACHE BOOL "" FORCE)
set(BLINDER_REQUIRE_FFMPEG    ON  CACHE BOOL "" FORCE)
# Repeated so the full preset keeps the editors off even if the base preset changes.
set(WITH_SCULPT_PAINT         OFF CACHE BOOL "" FORCE)
set(WITH_GREASE_PENCIL_EDITOR OFF CACHE BOOL "" FORCE)
set(WITH_UI_EDITORS           OFF CACHE BOOL "" FORCE)
# Still-image compositor. The base preset leaves this off. Video nodes are
# not registered.
set(WITH_COMPOSITOR           ON  CACHE BOOL "" FORCE)
set(WITH_FFTW3                ON  CACHE BOOL "" FORCE)
# Bullet rigid-body simulation. The base preset leaves this off.
set(WITH_BULLET               ON  CACHE BOOL "" FORCE)
# Manifold boolean solver. The base preset leaves this off.
set(WITH_MANIFOLD             ON  CACHE BOOL "" FORCE)
set(WITH_DRAW_ENGINES         OFF CACHE BOOL "" FORCE)

set(WITH_LIBS_PRECOMPILED     ON  CACHE BOOL "" FORCE)
set(WITH_USD                  ON  CACHE BOOL "" FORCE)
set(WITH_MATERIALX            ON  CACHE BOOL "" FORCE)
set(WITH_DRACO                ON  CACHE BOOL "" FORCE)
set(WITH_MESHOPTIMIZER        ON  CACHE BOOL "" FORCE)
set(WITH_QUADRIFLOW           ON  CACHE BOOL "" FORCE)
set(WITH_WEFT                 ON  CACHE BOOL "" FORCE)
# OpenCASCADE 8.0.2 via nanocct==8.0.2.2. Manifold above stays the mesh boolean.
set(WITH_SOLID                ON  CACHE BOOL "" FORCE)
set(WITH_COACD                ON  CACHE BOOL "" FORCE)
set(WITH_EMBREE               ON  CACHE BOOL "" FORCE)
set(WITH_OPENIMAGEDENOISE     ON  CACHE BOOL "" FORCE)
set(WITH_OPENSUBDIV           ON  CACHE BOOL "" FORCE)
# KTX-Software 4.4.2 (Apache-2.0). The base preset leaves WITH_KTX off.
# glTF can write KHR_texture_basisu; USD textures stay PNG.
set(WITH_KTX                  ON  CACHE BOOL "" FORCE)

# USD stays built with PXR_ENABLE_OPENVDB_SUPPORT=OFF (see usd.cmake and
# build_files/blinder/rebuild_usd_without_volumes.sh). The precompiled
# lib-linux_x64 tree still contains an OpenVDB-enabled libusd_ms; CI replaces
# it before configure. OpenVDB itself is on for voxel remesh only.
#
# TBB stays on: CMakeLists.txt turns USD off when WITH_TBB is off.
# WITH_ALEMBIC stays off (set by blinder_agent.cmake).
# NanoVDB is required for Cycles to sample OpenVDB volume grids.
set(WITH_TBB                  ON  CACHE BOOL "" FORCE)
set(WITH_OPENVDB              ON  CACHE BOOL "" FORCE)
set(WITH_OPENVDB_BLOSC        ON  CACHE BOOL "" FORCE)
set(WITH_NANOVDB              ON  CACHE BOOL "" FORCE)
# Mantaflow liquid and gas. The lean blinder_agent preset leaves WITH_MOD_FLUID off.
# TBB and Python are already on. NumPy is required by the Mantaflow option gate.
set(WITH_MOD_FLUID            ON  CACHE BOOL "" FORCE)
set(WITH_PYTHON_NUMPY         ON  CACHE BOOL "" FORCE)

# NVIDIA GPU Cycles. The base preset turns these off. CUDA binaries and OptiX
# are one switch: OptiX PTX is built only when CUDA binaries are on.
# HIP, HIP RT, and oneAPI stay off. Cubins are built one architecture at a
# time so a GitHub runner does not run out of memory. macOS uses Metal instead.
if(NOT CMAKE_HOST_APPLE)
  set(WITH_CYCLES_DEVICE_CUDA      ON  CACHE BOOL "" FORCE)
  set(WITH_CYCLES_CUDA_BINARIES    ON  CACHE BOOL "" FORCE)
  set(WITH_CYCLES_DEVICE_OPTIX     ON  CACHE BOOL "" FORCE)
  set(WITH_CYCLES_CUDA_BUILD_SERIAL ON CACHE BOOL "" FORCE)
endif()
