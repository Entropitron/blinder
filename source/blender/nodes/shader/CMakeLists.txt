# SPDX-FileCopyrightText: 2021 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(INC
  .
  ..
  PUBLIC include
  PRIVATE ../intern
  PRIVATE ../../editors/include
  PRIVATE ../../makesrna
  PRIVATE ../../../../intern/sky/include
  # BLR_prototypes.hh
  PRIVATE ${CMAKE_BINARY_DIR}/source/blender/makesrna
)

set(INC_SYS
)

set(SRC
  nodes/node_shader_ambient_occlusion.cc
  nodes/node_shader_background.cc
  nodes/node_shader_bsdf_diffuse.cc
  nodes/node_shader_bsdf_principled.cc
  nodes/node_shader_bump.cc
  nodes/node_shader_color_ramp.cc
  nodes/node_shader_common.cc
  nodes/node_shader_emission.cc
  nodes/node_shader_geometry.cc
  nodes/node_shader_hueSatVal.cc
  nodes/node_shader_mapping.cc
  nodes/node_shader_math.cc
  nodes/node_shader_mix.cc
  nodes/node_shader_normal_map.cc
  nodes/node_shader_object_info.cc
  nodes/node_shader_output_light.cc
  nodes/node_shader_output_material.cc
  nodes/node_shader_output_world.cc
  nodes/node_shader_raycast.cc
  nodes/node_shader_sepcomb_color.cc
  nodes/node_shader_tex_brick.cc
  nodes/node_shader_tex_checker.cc
  nodes/node_shader_tex_coord.cc
  nodes/node_shader_tex_environment.cc
  nodes/node_shader_tex_image.cc
  nodes/node_shader_tex_noise.cc
  nodes/node_shader_tex_sky.cc
  nodes/node_shader_tex_wave.cc
  nodes/node_shader_vector_math.cc
  nodes/node_shader_wireframe.cc

  node_shader_register.cc
  node_shader_tree.cc
  node_shader_util.cc

  node_shader_register.hh
  node_shader_util.hh

  include/NOD_shader_raycast.hh
)

set(LIB
  PRIVATE bf::blenkernel
  PRIVATE bf::blenlib
  PRIVATE bf::blenloader
  PRIVATE bf::blentranslation
  PRIVATE bf::depsgraph
  PRIVATE bf::dna
  PRIVATE bf::functions
  PRIVATE bf::gpu
  PRIVATE bf::imbuf
  PRIVATE bf::intern::clog
  PRIVATE bf::intern::guardedalloc
  PRIVATE bf::extern::xxhash
  bf_intern_sky
  bf_nodes
  PRIVATE bf::render
  PRIVATE bf::windowmanager
)

if(WITH_MATERIALX)
  add_definitions(-DWITH_MATERIALX)
  list(APPEND SRC
    materialx/group_nodes.cc
    materialx/material.cc
    materialx/node_graph.cc
    materialx/node_item.cc
    materialx/node_parser.cc

    materialx/group_nodes.h
    materialx/material.h
    materialx/node_graph.h
    materialx/node_item.h
    materialx/node_parser.h
  )
  list(APPEND LIB
    MaterialXCore
    MaterialXFormat
  )

  if(WITH_USD)
    add_definitions(-DWITH_USD)
    list(APPEND LIB
      PRIVATE bf::dependencies::optional::usd
    )
  endif()
endif()

if(WITH_FREESTYLE)
  add_definitions(-DWITH_FREESTYLE)
endif()

blender_add_lib(bf_nodes_shader "${SRC}" "${INC}" "${INC_SYS}" "${LIB}")
add_library(bf::nodes::shader ALIAS bf_nodes_shader)

blender_set_target_unity_build(bf_nodes_shader 10)

# BLR_prototypes.hh
add_dependencies(bf_nodes_shader bf_rna)
