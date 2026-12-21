# SPDX-FileCopyrightText: 2026 Blinder Contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

# Patched LCQRemesh drivers used by Weft: ring_parameterizer and qex_extract.
# Sources are vendored (see VENDOR.txt); the build does not fetch submodules.

set(LCQ_ROOT ${CMAKE_CURRENT_SOURCE_DIR})
set(LCQ_CPP ${LCQ_ROOT}/cpp)
set(AR ${LCQ_CPP}/third_party/autoremesher)
set(OM ${LCQ_CPP}/third_party/OpenMesh/src)
set(QEX ${LCQ_CPP}/third_party/libQEx)

file(GLOB_RECURSE OPENMESH_CORE_SOURCES CONFIGURE_DEPENDS ${OM}/OpenMesh/Core/*.cc)
add_library(weft_openmesh_core STATIC ${OPENMESH_CORE_SOURCES})
set_target_properties(weft_openmesh_core PROPERTIES
  POSITION_INDEPENDENT_CODE ON
  CXX_STANDARD 17
  CXX_STANDARD_REQUIRED ON
)
target_include_directories(weft_openmesh_core PUBLIC ${OM})
target_compile_definitions(weft_openmesh_core PRIVATE _USE_MATH_DEFINES)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  target_compile_options(weft_openmesh_core PRIVATE -w)
endif()

add_library(weft_qex STATIC
  ${QEX}/interfaces/c/qex.cc
  ${QEX}/src/predicates.c
  ${QEX}/src/MeshExtractor.cc
)
set_target_properties(weft_qex PROPERTIES
  POSITION_INDEPENDENT_CODE ON
  CXX_STANDARD 17
  CXX_STANDARD_REQUIRED ON
)
target_include_directories(weft_qex PUBLIC
  ${QEX}/interfaces/c
  ${QEX}/src
  ${OM}
)
target_link_libraries(weft_qex PUBLIC weft_openmesh_core)
# Exact predicates need IEEE SSE arithmetic on x86. arm64 already uses IEEE floats.
if(CMAKE_SYSTEM_PROCESSOR MATCHES "x86_64|AMD64|amd64|i686")
  if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
    target_compile_options(weft_qex PRIVATE -msse2 -mfpmath=sse)
  endif()
endif()
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  target_compile_options(weft_qex PRIVATE -w)
endif()

if(NOT TARGET TBB::tbb)
  message(FATAL_ERROR "Weft ring_parameterizer needs TBB (WITH_TBB).")
endif()

find_package(ZLIB REQUIRED)
find_package(Threads REQUIRED)

add_executable(ring_parameterizer
  ${LCQ_CPP}/ring_parameterizer/main.cpp
  ${LCQ_CPP}/ring_parameterizer/ring_parameterizer.cpp
  ${AR}/src/AutoRemesher/surfacemesh.cpp
  ${AR}/src/AutoRemesher/constrainedleastsquares.cpp
  ${AR}/src/AutoRemesher/mixedintegerleastsquares.cpp
  ${AR}/src/AutoRemesher/quadextractor.cpp
  ${AR}/src/AutoRemesher/positionkey.cpp
  ${AR}/src/AutoRemesher/meshseparator.cpp
  ${AR}/thirdparty/isotropicremesher/axisalignedboundingboxtree.cpp
)
set_target_properties(ring_parameterizer PROPERTIES
  CXX_STANDARD 17
  CXX_STANDARD_REQUIRED ON
)
target_include_directories(ring_parameterizer PRIVATE
  ${LCQ_CPP}/common
  ${LCQ_CPP}/ring_parameterizer
  ${AR}/include
  ${AR}/thirdparty/eigen
  ${AR}/thirdparty/isotropicremesher
)
target_compile_definitions(ring_parameterizer PRIVATE NDEBUG _USE_MATH_DEFINES)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  target_compile_options(ring_parameterizer PRIVATE -O3 -funroll-loops -w)
endif()
target_link_libraries(ring_parameterizer PRIVATE
  TBB::tbb
  Threads::Threads
  ZLIB::ZLIB
  ${CMAKE_DL_LIBS}
)

add_executable(qex_extract ${LCQ_CPP}/qex_extract/main.cpp)
set_target_properties(qex_extract PROPERTIES
  CXX_STANDARD 17
  CXX_STANDARD_REQUIRED ON
)
target_include_directories(qex_extract PRIVATE
  ${LCQ_CPP}/common
  ${QEX}/interfaces/c
  ${OM}
)
if(CMAKE_CXX_COMPILER_ID MATCHES "GNU|Clang")
  target_compile_options(qex_extract PRIVATE -O3 -w)
endif()
target_link_libraries(qex_extract PRIVATE weft_qex)

if(APPLE)
  set(_weft_rpath "@loader_path")
else()
  set(_weft_rpath "$ORIGIN")
endif()
foreach(_weft_bin ring_parameterizer qex_extract)
  set_target_properties(${_weft_bin} PROPERTIES
    BUILD_RPATH "${_weft_rpath}"
    INSTALL_RPATH "${_weft_rpath}"
    BUILD_WITH_INSTALL_RPATH OFF
    INSTALL_RPATH_USE_LINK_PATH FALSE
  )
endforeach()
