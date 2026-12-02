# SPDX-FileCopyrightText: 2011 Blender Authors
#
# SPDX-License-Identifier: GPL-2.0-or-later

# The Libmv solver is gone. Motion tracking still calls this C API, so the
# build keeps the stub that reports tracking as unavailable.

if(WITH_LIBMV)
  message(FATAL_ERROR "Libmv was removed from Blinder. Configure with -DWITH_LIBMV=OFF.")
endif()

set(INC
  .
)

set(INC_SYS
)

set(SRC
  libmv-capi.h
  intern/stub.cc
)

set(LIB
)

blender_add_lib(bf_intern_libmv "${SRC}" "${INC}" "${INC_SYS}" "${LIB}")
