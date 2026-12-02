# SPDX-FileCopyrightText: 2020 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later


add_subdirectory(common)
add_subdirectory(csv)

if(WITH_IO_WAVEFRONT_OBJ)
  add_subdirectory(wavefront_obj)
endif()

if(WITH_IO_PLY)
  add_subdirectory(ply)
endif()

if(WITH_IO_SPZ)
  message(FATAL_ERROR "SPZ import was removed from Blinder. Configure with -DWITH_IO_SPZ=OFF.")
endif()

if(WITH_IO_STL)
  add_subdirectory(stl)
endif()

if(WITH_IO_GREASE_PENCIL)
  message(FATAL_ERROR "Grease Pencil IO was removed from Blinder. Configure with -DWITH_IO_GREASE_PENCIL=OFF.")
endif()

if(WITH_IO_FBX)
  add_subdirectory(fbx)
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
