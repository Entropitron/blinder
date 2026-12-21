# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

# Weft multi-view rasterizer. OpenMP is optional: AppleClang on macOS arm64
# builds cleanly when libomp is absent, and uses OpenMP when it is present.
add_library(fast_raster SHARED fast_raster.cpp)
set_target_properties(fast_raster PROPERTIES
  OUTPUT_NAME fast_raster
  PREFIX "lib"
  POSITION_INDEPENDENT_CODE ON
  CXX_STANDARD 17
  CXX_STANDARD_REQUIRED ON
)
target_compile_options(fast_raster PRIVATE
  $<$<CXX_COMPILER_ID:GNU,Clang,AppleClang>:-O3>
  $<$<CXX_COMPILER_ID:GNU,Clang,AppleClang>:-fPIC>
)

find_package(OpenMP)
if(OpenMP_CXX_FOUND)
  target_link_libraries(fast_raster PRIVATE OpenMP::OpenMP_CXX)
  message(STATUS "Weft fast_raster: OpenMP enabled")
else()
  message(STATUS "Weft fast_raster: OpenMP not found; building the serial rasterizer")
endif()
