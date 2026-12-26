# SPDX-FileCopyrightText: 2014-2023 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

# GTest
add_subdirectory(gtests)

if(WITH_COMPILER_CODE_COVERAGE)
  if(CMAKE_C_COMPILER_ID MATCHES "Clang")
    add_custom_target(coverage-reset
      COMMAND ${CMAKE_COMMAND} -E
        remove_directory ${COMPILER_CODE_COVERAGE_DATA_DIR}
      USES_TERMINAL
    )
    add_custom_target(coverage-merge
      COMMENT "Merging code-coverage data."
      BYPRODUCTS "${COMPILER_CODE_COVERAGE_DATA_DIR}/blender.profdata"
      COMMAND "${LLVM_PROFDATA}"
        merge
        -sparse
        ${COMPILER_CODE_COVERAGE_DATA_DIR}/raw/*.profraw
        -o ${COMPILER_CODE_COVERAGE_DATA_DIR}/blender.profdata
    )
    if(CMAKE_CXX_COMPILER_VERSION VERSION_GREATER_EQUAL 18.1 OR
       (CMAKE_C_COMPILER_ID MATCHES "AppleClang" AND CMAKE_CXX_COMPILER_VERSION VERSION_GREATER_EQUAL 17.0)
      )
      # Available clang on 18.1+ only, Apple's compiler doesn't map 1:1 to clang
      # versions so on apple we check for version 17+ which maps to clang
      # version 19.1.4, given this is somewhat unintuitive there is a handy table on
      # https://en.wikipedia.org/wiki/Xcode#Xcode_15.0_-_(since_visionOS_support)_2
      set(_cov_extra_args -show-directory-coverage)
    endif()
    add_custom_target(coverage-report
      BYPRODUCTS "${COMPILER_CODE_COVERAGE_DATA_DIR}/report/index.html"
      SOURCES "${COMPILER_CODE_COVERAGE_DATA_DIR}/blender.profdata"
      COMMENT "Generating code-coverage report."
      COMMAND "${LLVM_COV}" show
        -format=html
        -show-instantiations=true
        -show-line-counts-or-regions
        ${_cov_extra_args}
        -instr-profile=${COMPILER_CODE_COVERAGE_DATA_DIR}/blender.profdata
        --output-dir=${COMPILER_CODE_COVERAGE_DATA_DIR}/report
        $<TARGET_FILE:blinder>
      USES_TERMINAL
    )
    if(NOT WIN32)
      set(_open_cmd "open")
    endif()
    add_custom_target(coverage-show
      COMMENT "Starting browser for ${COMPILER_CODE_COVERAGE_DATA_DIR}/report/index.html"
      COMMAND ${_open_cmd} "${COMPILER_CODE_COVERAGE_DATA_DIR}/report/index.html"
      SOURCES "${COMPILER_CODE_COVERAGE_DATA_DIR}/report/index.html"
    )
    unset(_cov_extra_args)
    unset(_open_cmd)
  endif()
endif()
