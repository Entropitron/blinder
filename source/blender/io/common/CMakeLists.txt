# SPDX-FileCopyrightText: 2020 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(INC
  .
  ../../makesrna
)

set(INC_SYS
)

set(SRC
  intern/abstract_hierarchy_iterator.cc
  intern/dupli_parent_finder.cc
  intern/dupli_persistent_id.cc
  intern/gsplat.cc
  intern/mesh_utils.cc
  intern/object_identifier.cc
  intern/orientation.cc
  intern/path_util.cc
  intern/string_utils.cc
  intern/subdiv_disabler.cc

  IO_abstract_hierarchy_iterator.h
  IO_dupli_persistent_id.hh
  IO_gsplat.hh
  IO_mesh_utils.hh
  IO_orientation.hh
  IO_path_util.hh
  IO_path_util_types.hh
  IO_string_utils.hh
  IO_subdiv_disabler.hh
  IO_types.hh
  IO_validate.hh
  intern/dupli_parent_finder.hh

  # Without these files listed, they aren't known to CMake.
  ../../../../extern/fast_float/fast_float.h
)

set(LIB
  PRIVATE bf::blenkernel
  PRIVATE bf::blenlib
  PRIVATE bf::depsgraph
  PRIVATE bf::dna
  PRIVATE bf::intern::clog
  PRIVATE bf::intern::guardedalloc
  PRIVATE bf::extern::fast_float
)

blender_add_lib(bf_io_common "${SRC}" "${INC}" "${INC_SYS}" "${LIB}")
