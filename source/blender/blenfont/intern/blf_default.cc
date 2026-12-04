/* SPDX-FileCopyrightText: 2009 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup blf
 *
 * Default API, that uses Blinder's user preferences for the default size.
 */

#include "BLD_userdef_types.h"

#include "BLD_assert.hh"

#include "BLDF_api.hh"

namespace blinder {

/* call BLDF_default_set first! */
#define ASSERT_DEFAULT_SET BLD_assert(global_font_default != -1)

/* Default size and dpi, for BLDF_draw_default. */
static int global_font_default = -1;
/* Keep in sync with `UI_DEFAULT_TEXT_POINTS` */
static float global_font_size = 11.0f;

void BLDF_default_size(const float size)
{
  global_font_size = size;
}

void BLDF_default_set(const int fontid)
{
  if ((fontid == -1) || BLDF_is_loaded_id(fontid)) {
    global_font_default = fontid;
  }
}

int BLDF_default()
{
  ASSERT_DEFAULT_SET;
  return global_font_default;
}

int BLDF_set_default()
{
  ASSERT_DEFAULT_SET;

  BLDF_size(global_font_default, global_font_size * UI_SCALE_FAC);

  return global_font_default;
}

void BLDF_draw_default(
    const float x, const float y, const float z, const char *str, const size_t str_len)
{
  ASSERT_DEFAULT_SET;
  BLDF_size(global_font_default, global_font_size * UI_SCALE_FAC);
  BLDF_position(global_font_default, x, y, z);
  BLDF_draw(global_font_default, str, str_len);
}

}  // namespace blinder
