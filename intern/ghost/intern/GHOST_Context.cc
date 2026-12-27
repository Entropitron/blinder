/* SPDX-FileCopyrightText: 2013 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup GHOST
 *
 * Definition of GHOST_Context class.
 */

#include "GHOST_Context.hh"


#ifdef WITH_OPENGL_BACKEND
#  include <epoxy/gl.h>
#endif

#include <cstdio>
#include <cstring>

GHOST_IContext *GHOST_IContext::getActiveDrawingContext()
{
  return GHOST_Context::getActiveDrawingContext();
}


#ifdef WITH_OPENGL_BACKEND
void GHOST_Context::initClearGL()
{
  glClearColor(0.294, 0.294, 0.294, 0.000);
  glClear(GL_COLOR_BUFFER_BIT);
  glClearColor(0.000, 0.000, 0.000, 0.000);
}
#endif
