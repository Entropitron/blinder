# SPDX-FileCopyrightText: 2023 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(INC
  ../include
  ../../blenkernel
  ../../blentranslation
  ../../makesrna
  ../../windowmanager
  ../../../../intern/rigidbody

  # BLR_prototypes.hh
  ${CMAKE_BINARY_DIR}/source/blender/makesrna
)

set(INC_SYS
)

set(SRC
  physics_ops.cc
  rigidbody_constraint.cc
  rigidbody_object.cc
  rigidbody_world.cc

  physics_intern.hh
)

set(LIB
  PRIVATE bf::blenkernel
  PRIVATE bf::blenlib
  PRIVATE bf::blentranslation
  PRIVATE bf::depsgraph
  PRIVATE bf::dna
  PRIVATE bf::intern::guardedalloc
  PRIVATE bf::windowmanager
  bf_intern_rigidbody
)

add_definitions(-DWITH_BULLET)

blender_add_lib(bf_editor_physics "${SRC}" "${INC}" "${INC_SYS}" "${LIB}")

# BLR_prototypes.hh
add_dependencies(bf_editor_physics bf_rna)
