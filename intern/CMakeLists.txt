# SPDX-FileCopyrightText: 2006 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

add_subdirectory(atomic)
add_subdirectory(clog)
add_subdirectory(ghost)
add_subdirectory(guardedalloc)
add_subdirectory(libmv)
add_subdirectory(memutil)
add_subdirectory(opensubdiv)
add_subdirectory(profile)
add_subdirectory(mikktspace)
add_subdirectory(eigen)
add_subdirectory(sky)

if(WITH_OPENVDB)
  message(FATAL_ERROR "OpenVDB was removed from Blinder. Configure with -DWITH_OPENVDB=OFF.")
endif()
# Empty target. Volume code still links this when the option is off.
add_library(bf_intern_openvdb INTERFACE)
add_library(bf::intern::optional::openvdb ALIAS bf_intern_openvdb)

if(WITH_MOD_REMESH)
  add_subdirectory(dualcon)
endif()

if(WITH_IK_SOLVER)
  add_subdirectory(iksolver)
endif()

if(WITH_IK_ITASC)
  add_subdirectory(itasc)
endif()

if(WITH_CYCLES)
  add_subdirectory(cycles)
endif()

if(WITH_BULLET)
  message(FATAL_ERROR "Bullet was removed from Blinder. Configure with -DWITH_BULLET=OFF.")
endif()


if(WIN32)
  # Only windows needs utf16 converter.
  add_subdirectory(utfconv)

  # Only used for Windows for now.
  add_subdirectory(uriconvert)
endif()

if(WITH_MOD_FLUID)
  message(FATAL_ERROR "Mantaflow was removed from Blinder. Configure with -DWITH_MOD_FLUID=OFF.")
endif()

if(WITH_UV_SLIM)
  add_subdirectory(slim)
endif()

if(WITH_QUADRIFLOW)
  message(FATAL_ERROR "QuadriFlow was removed from Blinder. Configure with -DWITH_QUADRIFLOW=OFF.")
endif()

if(UNIX AND NOT APPLE)
  add_subdirectory(libc_compat)
endif()

if(WITH_RENDERDOC)
  add_subdirectory(renderdoc_dynload)
endif()

if(UNIX AND NOT APPLE)
  # Important this comes after "ghost" as it uses includes defined by GHOST's CMake.
  if(WITH_GHOST_WAYLAND)
    message(FATAL_ERROR "Wayland support was removed. Configure with -DWITH_GHOST_WAYLAND=OFF.")
  endif()
  if(WITH_GHOST_DBUS)
    message(FATAL_ERROR "D-Bus support was removed. Configure with -DWITH_GHOST_DBUS=OFF.")
  endif()
endif()

if(WITH_DRACO)
  add_subdirectory(draco_bridge)
endif()

if(WITH_MESHOPTIMIZER)
  add_subdirectory(meshoptimizer_bridge)
endif()

if(WITH_KTX)
  add_subdirectory(ktx_bridge)
endif()
