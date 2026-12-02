# SPDX-FileCopyrightText: 2023 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

set(INC
  ../include
  ../../io/common
  ../../io/usd
  ../../makesrna
  ${CMAKE_BINARY_DIR}/source/blender/makesrna
)

set(INC_SYS
)

set(SRC
  io_alembic.cc
  io_cache.cc
  io_drop_import_file.cc
  io_grease_pencil.cc
  io_ops.cc
  io_otio_ops.cc
  io_spz_ops.cc
  io_usd.cc
  io_utils.cc

  io_alembic.hh
  io_cache.hh
  io_drop_import_file.hh
  io_grease_pencil.hh
  io_ops.hh
  io_otio_ops.hh
  io_spz_ops.hh
  io_usd.hh
  io_utils.hh
)

set(LIB
  PRIVATE bf::blenkernel
  PRIVATE bf::blenlib
  PRIVATE bf::blentranslation
  PRIVATE bf::bmesh
  PRIVATE bf::depsgraph
  PRIVATE bf::dna
  PRIVATE bf::intern::guardedalloc
  PRIVATE bf::intern::clog
  PRIVATE bf::windowmanager
)

if(WITH_IO_WAVEFRONT_OBJ)
  message(FATAL_ERROR "Wavefront OBJ import/export was removed from Blinder. Configure with -DWITH_IO_WAVEFRONT_OBJ=OFF.")
endif()

if(WITH_IO_PLY)
  message(FATAL_ERROR "PLY import/export was removed from Blinder. Configure with -DWITH_IO_PLY=OFF.")
endif()

if(WITH_IO_SPZ)
  list(APPEND LIB
    bf_io_spz
  )
  add_definitions(-DWITH_IO_SPZ)
endif()

if(WITH_IO_STL)
  message(FATAL_ERROR "STL import/export was removed from Blinder. Configure with -DWITH_IO_STL=OFF.")
endif()

if(WITH_IO_FBX)
  message(FATAL_ERROR "FBX import/export was removed from Blinder. Configure with -DWITH_IO_FBX=OFF.")
endif()

if(WITH_IO_GREASE_PENCIL)
  list(APPEND LIB
    bf_io_grease_pencil
  )
  add_definitions(-DWITH_IO_GREASE_PENCIL)
endif()

if(WITH_ALEMBIC)
  list(APPEND LIB
    bf_io_alembic
  )
  add_definitions(-DWITH_ALEMBIC)
endif()

if(WITH_USD)
  list(APPEND LIB
    bf_io_usd
    PRIVATE bf::dependencies::optional::usd
  )
  add_definitions(-DWITH_USD)
endif()

if(WITH_OPENTIMELINEIO)
  list(APPEND LIB
    bf_io_otio
  )
  add_definitions(-DWITH_OPENTIMELINEIO)
endif()

if(WITH_PUGIXML)
  add_definitions(-DWITH_PUGIXML)
endif()

if(WITH_HARU)
  add_definitions(-DWITH_HARU)
endif()

if(WITH_SEQUENCER)
  list(APPEND LIB PRIVATE bf::sequencer)
endif()

blender_add_lib(bf_editor_io "${SRC}" "${INC}" "${INC_SYS}" "${LIB}")
