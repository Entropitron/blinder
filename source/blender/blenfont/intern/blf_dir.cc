/* SPDX-FileCopyrightText: 2009 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup blf
 *
 * Manage search paths for font files.
 */

#include <cstdlib>
#include <cstring>

#include <ft2build.h>

#include FT_FREETYPE_H
#include FT_GLYPH_H

#include "MEM_guardedalloc.h"

#include "BLD_fileops.hh"
#include "BLD_string.hh"

#include "blf_internal.hh"

namespace blinder {

char *blf_dir_metrics_search(const char *filepath)
{
  char *mfile;
  char *s;

  mfile = BLD_strdup(filepath);
  s = strrchr(mfile, '.');
  if (s) {
    if (BLD_strnlen(s, 4) < 4) {
      MEM_delete(mfile);
      return nullptr;
    }
    s++;
    s[0] = 'a';
    s[1] = 'f';
    s[2] = 'm';

    /* First check `.afm`. */
    if (BLD_exists(mfile)) {
      return mfile;
    }

    /* And now check `.pfm`. */
    s[0] = 'p';

    if (BLD_exists(mfile)) {
      return mfile;
    }
  }
  MEM_delete(mfile);
  return nullptr;
}

}  // namespace blinder
