# SPDX-FileCopyrightText: 2020 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later


add_subdirectory(common)
add_subdirectory(csv)

if(WITH_IO_WAVEFRONT_OBJ)
  message(FATAL_ERROR "Wavefront OBJ import/export was removed from Blinder. Configure with -DWITH_IO_WAVEFRONT_OBJ=OFF.")
endif()

if(WITH_IO_PLY)
  message(FATAL_ERROR "PLY import/export was removed from Blinder. Configure with -DWITH_IO_PLY=OFF.")
endif()

if(WITH_IO_SPZ)
  message(FATAL_ERROR "SPZ import was removed from Blinder. Configure with -DWITH_IO_SPZ=OFF.")
endif()

if(WITH_IO_STL)
  message(FATAL_ERROR "STL import/export was removed from Blinder. Configure with -DWITH_IO_STL=OFF.")
endif()

if(WITH_IO_GREASE_PENCIL)
  message(FATAL_ERROR "Grease Pencil IO was removed from Blinder. Configure with -DWITH_IO_GREASE_PENCIL=OFF.")
endif()

if(WITH_IO_FBX)
  message(FATAL_ERROR "FBX import/export was removed from Blinder. Configure with -DWITH_IO_FBX=OFF.")
endif()

if(WITH_ALEMBIC)
  message(FATAL_ERROR "Alembic was removed from Blinder. Configure with -DWITH_ALEMBIC=OFF.")
endif()

if(WITH_USD)
  add_subdirectory(usd)
endif()

if(WITH_OPENTIMELINEIO)
  message(FATAL_ERROR "OpenTimelineIO was removed from Blinder. Configure with -DWITH_OPENTIMELINEIO=OFF.")
endif()
