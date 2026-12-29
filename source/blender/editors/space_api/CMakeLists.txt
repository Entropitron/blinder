# SPDX-FileCopyrightText: 2023 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(INC
  ../include
  ../io
  ../../blenloader
  ../../makesrna
)

set(INC_SYS
)

set(SRC
  spacetypes.cc
  removed_editor_spaces.cc
)

set(LIB
  PRIVATE bf::asset_system
  PRIVATE bf::blenkernel
  PRIVATE bf::blenlib
  PRIVATE bf::blenloader
  PRIVATE bf::dna
  bf_editor_geometry
  bf_editor_space_file
  bf_editor_space_image
  bf_editor_space_node
  bf_editor_space_outliner
  bf_editor_space_view3d
  PRIVATE bf::gpu
  PRIVATE bf::intern::guardedalloc
  PRIVATE bf::nodes
  PRIVATE bf::windowmanager
)

if(WITH_BULLET)
  add_definitions(-DWITH_BULLET)
endif()

if(WITH_MOD_FLUID)
  add_definitions(-DWITH_FLUID)
endif()

if(WITH_SEQUENCER)
  list(APPEND LIB bf_editor_space_sequencer)
endif()

if(WITH_UI_EDITORS)
  list(APPEND LIB
    bf_editor_space_action
    bf_editor_space_console
    bf_editor_space_graph
    bf_editor_space_info
    bf_editor_space_nla
    bf_editor_space_project
    bf_editor_space_script
    bf_editor_space_spreadsheet
    bf_editor_space_statusbar
    bf_editor_space_text
    bf_editor_space_topbar
  )
endif()

blender_add_lib(bf_editor_space_api "${SRC}" "${INC}" "${INC_SYS}" "${LIB}")
