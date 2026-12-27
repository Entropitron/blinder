# SPDX-FileCopyrightText: 2016 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(INC
  PUBLIC .
  intern
  ../makesrna
)

set(INC_SYS
)

set(SRC
  intern/draw_gpu_context.cc
  intern/draw_headless_stubs.cc

  DRW_engine.hh
  DRW_pbvh.hh
  DRW_select_buffer.hh
  intern/DRW_render.hh
  intern/draw_debug.hh
)

set(LIB
  PRIVATE bf::blenkernel
  PRIVATE bf::blenlib
  PRIVATE bf::dna
  PRIVATE bf::gpu
  PRIVATE bf::intern::guardedalloc
  PRIVATE bf::render
  PRIVATE bf::windowmanager
)

# Emit empty draw/image shader list headers so gpu_shader_dependency.cc and
# gpu_shader_create_info.cc continue to compile without draw shaders.
foreach(NAME draw image)
  set(glsl_source_list_file "${CMAKE_CURRENT_BINARY_DIR}/glsl_${NAME}_source_list.h")
  set(glsl_metadata_list_file "${CMAKE_CURRENT_BINARY_DIR}/glsl_${NAME}_metadata_list.hh")
  set(glsl_infos_list_file "${CMAKE_CURRENT_BINARY_DIR}/glsl_${NAME}_infos_list.hh")

  file(GENERATE OUTPUT ${glsl_source_list_file} CONTENT "")
  file(GENERATE OUTPUT ${glsl_metadata_list_file} CONTENT "")
  file(GENERATE OUTPUT ${glsl_infos_list_file} CONTENT "")

  list(APPEND SRC ${glsl_source_list_file})
  list(APPEND SRC ${glsl_metadata_list_file})
  list(APPEND SRC ${glsl_infos_list_file})
endforeach()

add_library(bf_draw_shaders INTERFACE)
target_include_directories(bf_draw_shaders INTERFACE ${CMAKE_CURRENT_BINARY_DIR})

list(APPEND INC ${CMAKE_CURRENT_BINARY_DIR})
list(APPEND LIB bf_draw_shaders)

blender_add_lib(bf_draw "${SRC}" "${INC}" "${INC_SYS}" "${LIB}")
add_library(bf::draw ALIAS bf_draw)
