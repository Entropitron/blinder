/* SPDX-FileCopyrightText: 2011 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup blf
 *
 * API for loading default font files.
 */

#include <cstdio>

#include "BLDF_api.hh"

#include "BLD_fileops.hh"
#include "BLD_path_utils.hh"

#include "BLK_appdir.hh"

#ifdef WIN32
#  include "BLD_winstuff.hh"
#endif

namespace blinder {

static int blf_load_font_default(const char *filename, const bool unique)
{
  const std::optional<std::string> dir = BLK_appdir_folder_id(BLENDER_DATAFILES,
                                                              BLDF_DATAFILES_FONTS_DIR);
  if (!dir.has_value()) {
    fprintf(stderr,
            "%s: 'fonts' data path not found for '%s', will not be able to display text\n",
            __func__,
            filename);
    return -1;
  }

  char filepath[FILE_MAX];
  BLD_path_join(filepath, sizeof(filepath), dir->c_str(), filename);

  return (unique) ? BLDF_load_unique(filepath) : BLDF_load(filepath);
}

int BLDF_load_default(const bool unique)
{
  int font_id = blf_load_font_default(BLDF_DEFAULT_PROPORTIONAL_FONT, unique);
  BLDF_enable(font_id, BLDF_DEFAULT);
  return font_id;
}

int BLDF_load_mono_default(const bool unique)
{
  int font_id = blf_load_font_default(BLDF_DEFAULT_MONOSPACED_FONT, unique);
  BLDF_enable(font_id, BLDF_MONOSPACED | BLDF_DEFAULT);
  return font_id;
}

static void blf_load_datafiles_dir()
{
  const char *datafiles_fonts_dir = BLDF_DATAFILES_FONTS_DIR SEP_STR;
  const std::optional<std::string> path = BLK_appdir_folder_id(BLENDER_DATAFILES,
                                                               datafiles_fonts_dir);
  if (!path.has_value()) {
    fprintf(stderr, "Font data directory \"%s\" could not be detected!\n", datafiles_fonts_dir);
    return;
  }

  direntry *file_list;
  uint file_list_num = BLD_filelist_dir_contents(path->c_str(), &file_list);
  for (int i = 0; i < file_list_num; i++) {
    if (S_ISDIR(file_list[i].s.st_mode)) {
      continue;
    }

    const char *filepath = file_list[i].path;
    if (!BLD_path_extension_check_n(filepath, ".ttf", ".otf", ".woff", ".woff2", nullptr)) {
      continue;
    }
    if (BLDF_is_loaded(filepath)) {
      continue;
    }

    /* Attempt to load the font. */
    int font_id = BLDF_load(filepath);
    if (font_id == -1) {
      fprintf(stderr, "Unable to load font: %s\n", filepath);
      continue;
    }

    BLDF_enable(font_id, BLDF_DEFAULT);
  }
  BLD_filelist_free(file_list, file_list_num);
}

void BLDF_load_font_stack()
{
  /* Load these if not already, might have been replaced by user custom. */
  BLDF_load_default(false);
  BLDF_load_mono_default(false);
  blf_load_datafiles_dir();
}

}  // namespace blinder
