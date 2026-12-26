# SPDX-FileCopyrightText: 2006 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

# Libs that adhere to strict flags
add_subdirectory(curve_fit_nd)
add_subdirectory(fast_float)
add_subdirectory(json)
add_subdirectory(toml11)
if(WITH_IO_FBX)
  message(FATAL_ERROR "FBX import/export was removed from Blinder. Configure with -DWITH_IO_FBX=OFF.")
endif()

# Otherwise we get warnings here that we can't fix in external projects
remove_strict_flags()

# Not a strict flag, but noisy for code we don't maintain
if(CMAKE_C_COMPILER_ID STREQUAL "GNU")
  remove_c_and_cxx_flag(
    "-Wextra"
    "-Wmisleading-indentation"
  )
elseif(CMAKE_C_COMPILER_ID MATCHES "Clang")
  remove_c_and_cxx_flag(
    "-Weverything"
    "-Wextra"
    "-Wnull-pointer-subtraction"
    "-Wcast-function-type-mismatch"
    "-Wignored-qualifiers"
  )
endif()

if(WITH_COMPILER_ASAN AND NOT WITH_COMPILER_ASAN_EXTERN)
  # Not only does MSVC not have an -fno-sanitize=all option, if you remove the /fsanitize=address
  # flag at this point, it will give a linker error as it generates an ODR violation for some
  # vector classes, for details see :
  # https://learn.microsoft.com/en-us/cpp/sanitizers/error-container-overflow?view=msvc-170
  if(NOT MSVC)
    # Disable ASAN for extern dependencies, as it can lead to linking issues due to too large binaries.
    string(APPEND CMAKE_CXX_FLAGS_RELWITHDEBINFO " -fno-sanitize=all")
    string(APPEND CMAKE_C_FLAGS_RELWITHDEBINFO " -fno-sanitize=all")
    string(APPEND CMAKE_CXX_FLAGS_DEBUG " -fno-sanitize=all")
    string(APPEND CMAKE_C_FLAGS_DEBUG " -fno-sanitize=all")
  endif()
endif()


add_subdirectory(rangetree)
add_subdirectory(nanosvg)
add_subdirectory(wcwidth)
add_subdirectory(xxhash)
add_subdirectory(md4c)

if(WITH_BULLET)
  add_subdirectory(bullet2)
endif()

if(WITH_BINRELOC)
  add_subdirectory(binreloc)
endif()

if(WITH_CYCLES OR WITH_OPENSUBDIV)
  if((WITH_CYCLES_DEVICE_CUDA OR WITH_CYCLES_DEVICE_OPTIX) AND WITH_CUDA_DYNLOAD)
    add_subdirectory(cuew)
  endif()
endif()
if(WITH_CYCLES_DEVICE_HIP)
  message(FATAL_ERROR "Cycles AMD HIP support was removed from Blinder. Configure with -DWITH_CYCLES_DEVICE_HIP=OFF.")
endif()

if(WITH_GHOST_X11 OR WITH_GHOST_XDND)
  message(FATAL_ERROR "X11 windowing was removed. Configure with -DWITH_GHOST_X11=OFF -DWITH_GHOST_XDND=OFF.")
endif()

if(WITH_LIBMV OR WITH_GTESTS)
  if(NOT WITH_SYSTEM_GFLAGS)
    add_subdirectory(gflags)
  endif()
  add_subdirectory(glog)
endif()

if(WITH_GTESTS)
  add_subdirectory(gtest)
  add_subdirectory(gmock)
endif()

if(WITH_AUDASPACE AND NOT WITH_SYSTEM_AUDASPACE)
  message(FATAL_ERROR "Audaspace was removed from Blinder. Configure with -DWITH_AUDASPACE=OFF.")
endif()

if(WITH_QUADRIFLOW)
  add_subdirectory(quadriflow)
endif()

if(WITH_COACD)
  add_subdirectory(coacd)
endif()

if(WITH_WEFT)
  add_subdirectory(weft)
  add_subdirectory(lcqremesh)
endif()

if(WITH_MOD_FLUID)
  message(FATAL_ERROR "Mantaflow was removed from Blinder. Configure with -DWITH_MOD_FLUID=OFF.")
endif()

if(WITH_VULKAN_BACKEND)
  add_subdirectory(vulkan_memory_allocator)
  add_subdirectory(volk)
endif()

if(WITH_TRACY)
  add_subdirectory(tracy_profiler)
endif()
