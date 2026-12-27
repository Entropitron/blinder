# SPDX-FileCopyrightText: 2023 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(INC
  .
  ../asset
  ../include
  ../../animrig
  ../../makesrna
  ../../python
  ../../../../intern/ghost
  # BLR_prototypes.hh
  ${CMAKE_BINARY_DIR}/source/blender/makesrna
)

set(INC_SYS
)

set(SRC
  interface_headless_stubs.cc
  interface_icons.cc
  interface_style.cc
  resources.cc
  view2d/view2d.cc
  views/abstract_view.cc
  views/abstract_view_item.cc
  views/tree_view.cc

  interface_intern.hh
  view2d/view2d_intern.hh
)

set(LIB
  PRIVATE bf::asset_system
  PRIVATE bf::blenfont
  PRIVATE bf::blenkernel
  PRIVATE bf::blenlib
  PRIVATE bf::blenloader
  PRIVATE bf::blentranslation
  PRIVATE bf::bmesh
  PRIVATE bf::depsgraph
  PRIVATE bf::dna
  PRIVATE bf::draw
  bf_editor_datafiles
  bf_editor_id_management
  PRIVATE bf::functions
  PRIVATE bf::gpu
  PRIVATE bf::imbuf
  PRIVATE bf::imbuf::movie
  PRIVATE bf::imbuf::opencolorio
  PRIVATE bf::intern::clog
  PRIVATE bf::intern::guardedalloc
  PRIVATE bf::animrig
  PRIVATE bf::nodes
  PRIVATE bf::render
  PRIVATE bf::windowmanager
)

if(WITH_INTERNATIONAL)
  add_definitions(-DWITH_INTERNATIONAL)
endif()

if(WITH_HEADLESS)
  add_definitions(-DWITH_HEADLESS)
endif()

if(WITH_BLINDER_AGENT)
  add_definitions(-DWITH_BLINDER_AGENT)
  list(APPEND SRC
    interface_agent_stubs.cc
  )
endif()

if(WITH_PYTHON)
  add_definitions(-DWITH_PYTHON)
endif()

if(WITH_INPUT_IME)
  add_definitions(-DWITH_INPUT_IME)
endif()

if(WITH_SEQUENCER)
  list(APPEND LIB PRIVATE bf::sequencer)
endif()

blender_add_lib(bf_editor_interface "${SRC}" "${INC}" "${INC_SYS}" "${LIB}")

# BLR_prototypes.hh
add_dependencies(bf_editor_interface bf_rna)
