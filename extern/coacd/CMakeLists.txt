# SPDX-FileCopyrightText: 2022 Xinyue Wei, Minghua Liu
# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: MIT

# CoACD (MIT) with the header-only CDT dependency (MPL-2.0).
# Manifold preprocess stays out: it needs OpenVDB, which this build does not ship.
# A non-manifold mesh returns an error instead of being voxelized.

if(CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR)
  cmake_minimum_required(VERSION 3.24)
  project(coacd LANGUAGES CXX)
  set(CMAKE_CXX_STANDARD 20)
  set(CMAKE_CXX_STANDARD_REQUIRED ON)
endif()

file(GLOB_RECURSE COACD_SRC CONFIGURE_DEPENDS
  ${CMAKE_CURRENT_SOURCE_DIR}/src/*.cpp
  ${CMAKE_CURRENT_SOURCE_DIR}/src/*.cc
)

add_library(extern_coacd SHARED ${COACD_SRC} ${CMAKE_CURRENT_SOURCE_DIR}/public/coacd.cpp)
set_target_properties(extern_coacd PROPERTIES
  OUTPUT_NAME coacd
  POSITION_INDEPENDENT_CODE ON
  CXX_VISIBILITY_PRESET default
  VISIBILITY_INLINES_HIDDEN OFF
)
target_include_directories(extern_coacd PRIVATE
  ${CMAKE_CURRENT_SOURCE_DIR}/public
  ${CMAKE_CURRENT_SOURCE_DIR}/src
  ${CMAKE_CURRENT_SOURCE_DIR}/3rd/cdt/CDT/include
)
target_compile_definitions(extern_coacd PRIVATE
  WITH_3RD_PARTY_LIBS=0
  DISABLE_SPDLOG
  WITH_STD_THREADS=1
  COACD_QUIET
)
if(UNIX AND NOT APPLE)
  set_target_properties(extern_coacd PROPERTIES
    BUILD_WITH_INSTALL_RPATH TRUE
    INSTALL_RPATH "$ORIGIN"
  )
elseif(APPLE)
  set_target_properties(extern_coacd PROPERTIES
    BUILD_WITH_INSTALL_RPATH TRUE
    INSTALL_RPATH "@loader_path"
  )
endif()
if(CMAKE_CXX_COMPILER_ID STREQUAL "GNU" OR CMAKE_CXX_COMPILER_ID MATCHES "Clang")
  target_compile_options(extern_coacd PRIVATE
    -Wno-unused-parameter
    -Wno-sign-compare
    -Wno-unused-variable
    -Wno-unused-but-set-variable
  )
endif()
