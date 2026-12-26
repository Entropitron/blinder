# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

# Blinder headless AI-agent configuration for Linux (x86_64/arm64) and macOS (arm64).
#
# Builds a plain headless `blinder` CLI binary tuned for autonomous 3D asset
# generation: deterministic empty-scene startup, offline factory mode, fast
# script loading (no UI panels/keymaps), non-zero exit code on Python errors,
# core 3D geometry/UV/rigging/export pipelines, and Cycles rendering/baking.
#
# Example usage:
#   cmake -G Ninja -C build_files/cmake/config/blinder_agent.cmake -S . -B build_agent
#
# Any option below may be overridden on the CMake command line (for example,
# `-DWITH_CYCLES=OFF` for a fast dev build, or `-DWITH_USD=ON -DWITH_EMBREE=ON`
# when precompiled dependency libraries are available).

set(WITH_HEADLESS             ON  CACHE BOOL "")
set(WITH_BLINDER_AGENT        ON  CACHE BOOL "")
set(WITH_PYTHON               ON  CACHE BOOL "")

# Core 3D geometry, UV, rigging, physics, and image pipelines.
# FBX, OBJ, STL, and PLY import/export were removed. USD and glTF stay.
set(WITH_IO_WAVEFRONT_OBJ     OFF CACHE BOOL "")
set(WITH_IO_STL               OFF CACHE BOOL "")
set(WITH_IO_PLY               OFF CACHE BOOL "")
set(WITH_IO_FBX               OFF CACHE BOOL "")
set(WITH_GMP                  ON  CACHE BOOL "")
set(WITH_UV_SLIM              ON  CACHE BOOL "")
set(WITH_MOD_REMESH           ON  CACHE BOOL "")
set(WITH_IK_SOLVER            ON  CACHE BOOL "")
set(WITH_IK_ITASC             ON  CACHE BOOL "")
# Headless asset generation does not drive the rigid-body simulator.
set(WITH_BULLET               OFF CACHE BOOL "")
set(WITH_IMAGE_WEBP           ON  CACHE BOOL "")
set(WITH_IMAGE_OPENJPEG       OFF CACHE BOOL "")
set(WITH_PUGIXML              OFF CACHE BOOL "")

# Headless rendering and PBR texture baking.
set(WITH_CYCLES               ON  CACHE BOOL "")
# CPU Cycles only. Skip the CUDA host stub and the offline GLSL-as-C++
# shader compile (hundreds of translation units, not used at runtime).
set(WITH_CYCLES_DEVICE_CUDA   OFF CACHE BOOL "")
set(WITH_GPU_SHADER_CPP_COMPILATION OFF CACHE BOOL "")
# Linux uses headless EGL (`WITH_OPENGL_BACKEND`). The Vulkan and Metal
# viewport backends were removed. Do not turn WITH_METAL_BACKEND on.
# Cycles Metal *compute* is WITH_CYCLES_DEVICE_METAL (Apple default ON in
# CMakeLists.txt) and is independent of this flag. GPU smoke lives in
# tests/blinder/gpu_smoke_test.py and skips when no device is present.
set(WITH_VULKAN_BACKEND       OFF CACHE BOOL "")
set(WITH_METAL_BACKEND        OFF CACHE BOOL "")

# Disable audio, video codecs, windowing, XR, localization, and GUI-only subsystems.
set(WITH_AUDASPACE            OFF CACHE BOOL "")
set(WITH_RUBBERBAND           OFF CACHE BOOL "")
set(WITH_CODEC_FFMPEG         OFF CACHE BOOL "")
set(WITH_CODEC_SNDFILE        OFF CACHE BOOL "")
set(WITH_COREAUDIO            OFF CACHE BOOL "")
set(WITH_JACK                 OFF CACHE BOOL "")
set(WITH_OPENAL               OFF CACHE BOOL "")
set(WITH_PULSEAUDIO           OFF CACHE BOOL "")
set(WITH_PIPEWIRE             OFF CACHE BOOL "")
set(WITH_SDL_AUDIO            OFF CACHE BOOL "")
set(WITH_WASAPI               OFF CACHE BOOL "")

set(WITH_GHOST_WAYLAND        OFF CACHE BOOL "")
set(WITH_GHOST_X11            OFF CACHE BOOL "")
set(WITH_GHOST_DBUS           OFF CACHE BOOL "")
set(WITH_GHOST_XDND           OFF CACHE BOOL "")
set(WITH_X11_XINPUT           OFF CACHE BOOL "")
set(WITH_INPUT_IME            OFF CACHE BOOL "")
set(WITH_INPUT_NDOF           OFF CACHE BOOL "")
set(WITH_XR_OPENXR            OFF CACHE BOOL "")
set(WITH_BLENDER_THUMBNAILER  OFF CACHE BOOL "")
set(WITH_INTERNATIONAL        OFF CACHE BOOL "")

# Disable VFX/video-editing/NPR features unneeded for headless 3D asset generation.
set(WITH_FREESTYLE            OFF CACHE BOOL "")
# Video sequence editor is unused by headless asset generation.
set(WITH_SEQUENCER            OFF CACHE BOOL "")
# Interactive sculpt, paint, and grease pencil editors are unused headless.
set(WITH_SCULPT_PAINT         OFF CACHE BOOL "")
set(WITH_GREASE_PENCIL_EDITOR OFF CACHE BOOL "")
# Graph, NLA, action, text, info, spreadsheet, and utility spaces are unused headless.
set(WITH_UI_EDITORS           OFF CACHE BOOL "")
set(WITH_COMPOSITOR           OFF CACHE BOOL "")
set(WITH_DRAW_ENGINES         OFF CACHE BOOL "")
set(WITH_LIBMV                OFF CACHE BOOL "")
set(WITH_OPENTIMELINEIO       OFF CACHE BOOL "")
set(WITH_POTRACE              OFF CACHE BOOL "")
set(WITH_HARU                 OFF CACHE BOOL "")
set(WITH_IO_GREASE_PENCIL     OFF CACHE BOOL "")
set(WITH_IO_SPZ               OFF CACHE BOOL "")
set(WITH_MOD_FLUID            OFF CACHE BOOL "")
set(WITH_MOD_OCEANSIM         OFF CACHE BOOL "")
# Ocean simulation, the compositor, and Rubber Band are already off.
# Those are the FFTW callers, so the library itself stays off too.
set(WITH_FFTW3                OFF CACHE BOOL "")
set(WITH_HYDRA                OFF CACHE BOOL "")
set(WITH_QUADRIFLOW           OFF CACHE BOOL "")
set(WITH_JOLT                 OFF CACHE BOOL "")
set(WITH_IMAGE_CINEON         OFF CACHE BOOL "")
set(WITH_CYCLES_OSL           OFF CACHE BOOL "")
set(WITH_CYCLES_PATH_GUIDING  OFF CACHE BOOL "")
set(WITH_CYCLES_DEVICE_OPTIX  OFF CACHE BOOL "")
set(WITH_CYCLES_DEVICE_ONEAPI OFF CACHE BOOL "")
set(WITH_CYCLES_DEVICE_HIP    OFF CACHE BOOL "")
set(WITH_CYCLES_DEVICE_HIPRT  OFF CACHE BOOL "")

# Optional heavy/precompiled-library dependencies default OFF so the preset
# configures cleanly with system packages; enable via -D when libraries are present.
set(WITH_ALEMBIC              OFF CACHE BOOL "")
set(WITH_USD                  OFF CACHE BOOL "")
set(WITH_MATERIALX            OFF CACHE BOOL "")
set(WITH_OPENSUBDIV           OFF CACHE BOOL "")
set(WITH_OPENVDB              OFF CACHE BOOL "")
set(WITH_NANOVDB              OFF CACHE BOOL "")
set(WITH_OPENIMAGEDENOISE     OFF CACHE BOOL "")
set(WITH_EMBREE               OFF CACHE BOOL "")
set(WITH_MANIFOLD             OFF CACHE BOOL "")
# Solid B-Rep (nanocct) is a full-agent feature. blinder_agent_full.cmake
# forces WITH_SOLID on. Manifold, above, stays the mesh boolean.
set(WITH_SOLID                OFF CACHE BOOL "")
set(WITH_DRACO                OFF CACHE BOOL "")
set(WITH_MESHOPTIMIZER        OFF CACHE BOOL "")
set(WITH_KTX                  OFF CACHE BOOL "")
set(WITH_LLVM                 OFF CACHE BOOL "")
set(WITH_TBB_MALLOC_PROXY     OFF CACHE BOOL "")
