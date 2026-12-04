/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later
 * The Original Code is written by Rob Haarsma (phase). All rights reserved. */

/** \file
 * \ingroup bke
 *
 * This code parses the FreeType font outline data to chains of Blender's bezier-triples.
 * Additional information can be found at the bottom of this file.
 *
 * Code that uses exotic character maps is present but commented out.
 */

#include "MEM_guardedalloc.h"

#include "BLDF_api.hh"

#include "BLD_listbase.hh"
#include "BLD_string.hh"
#include "BLD_string_utf8.hh"

#include "BLK_curve.hh"
#include "BLK_vfont.hh"
#include "BLK_vfontdata.hh"

#include "BLD_packedFile_types.h"
#include "BLD_vfont_types.h"

namespace blinder {

extern const void *builtin_font_data;
extern int builtin_font_size;

void BLK_vfontdata_metrics_get_defaults(VFontData_Metrics *metrics)
{
  metrics->scale = BLDF_VFONT_METRICS_SCALE_DEFAULT;
  metrics->em_ratio = BLDF_VFONT_METRICS_EM_RATIO_DEFAULT;
  metrics->ascend_ratio = BLDF_VFONT_METRICS_ASCEND_RATIO_DEFAULT;
}

VFontData *BLK_vfontdata_from_freetypefont(PackedFile *pf)
{
  int fontid = BLDF_load_mem("FTVFont", static_cast<const uchar *>(pf->data), pf->size);
  if (fontid == -1) {
    return nullptr;
  }

  /* allocate blender font */
  VFontData *vfd = MEM_new_zeroed<VFontData>("FTVFontData");

  /* Get the font name. */
  char *name = BLDF_display_name_from_id(fontid);
  const size_t name_len = STRNCPY_RLEN(vfd->name, name);
  /* BLDF_display_name result must be freed. */
  MEM_delete(name);

  BLD_str_utf8_invalid_strip(vfd->name, name_len);

  if (!BLDF_get_vfont_metrics(
          fontid, &vfd->metrics.ascend_ratio, &vfd->metrics.em_ratio, &vfd->metrics.scale))
  {
    BLK_vfontdata_metrics_get_defaults(&vfd->metrics);
  }

  vfd->characters = MEM_new<Map<uint, VChar *>>(__func__);
  vfd->characters->reserve(255);

  BLDF_unload_id(fontid);

  return vfd;
}

VFontData *BLK_vfontdata_copy(const VFontData *vfont_src, const int /*flag*/)
{
  VFontData *vfont_dst = MEM_dupalloc(vfont_src);

  if (vfont_src->characters != nullptr) {
    vfont_dst->characters = MEM_new<Map<uint, VChar *>>(__func__);
    vfont_dst->characters->reserve(vfont_src->characters->size());
    for (const auto &item : vfont_src->characters->items()) {
      VChar *vchar_src = item.value;
      VChar *vchar_dst = vchar_src ? BLK_vfontdata_char_copy(vchar_src) : nullptr;
      vfont_dst->characters->add(item.key, vchar_dst);
    }
  }

  return vfont_dst;
}

VChar *BLK_vfontdata_char_from_freetypefont(VFont *vfont, uint character)
{
  if (!vfont) {
    return nullptr;
  }

  int font_id = -1;
  const bool is_builtin = BLK_vfont_is_builtin(vfont);

  /* If the default font is selected (usually because nothing has been selected)
   * then allow use of the fallback font stack when characters are not found in it.
   * This allows a nice first experience, for testing, and allows the translation of the initial
   * "Text" string. However, when a different specific font then do not use fallback,
   * only allow characters that are included in that font.
   * Do this for predictable control of what is shown when selecting specific fonts,
   * also for consistent output when the UI fonts are changed or updated. */
  const bool use_fallback = is_builtin;

  if (is_builtin) {
    font_id = BLDF_load_mem(
        vfont->data->name, static_cast<const uchar *>(builtin_font_data), builtin_font_size);
  }
  else if (vfont->temp_pf) {
    font_id = BLDF_load_mem(
        vfont->data->name, static_cast<const uchar *>(vfont->temp_pf->data), vfont->temp_pf->size);
  }

  if (font_id == -1) {
    return nullptr;
  }

  VChar *che = MEM_new_zeroed<VChar>("objfnt_char");

  /* need to set a size for embolden, etc. */
  BLDF_size(font_id, 16);

  if (!BLDF_character_to_curves(font_id,
                               character,
                               &che->nurbsbase,
                               vfont->data->metrics.scale,
                               use_fallback,
                               &che->width,
                               &che->bounds))
  {
    /* Free but add to the character cache to prevent future lookups
     * from attempting to load the font again. */
    MEM_delete(che);
    che = nullptr;
  }

  vfont->data->characters->add(character, che);
  BLDF_unload_id(font_id);
  return che;
}

VChar *BLK_vfontdata_char_copy(const VChar *vchar_src)
{
  VChar *vchar_dst = MEM_dupalloc(vchar_src);

  vchar_dst->nurbsbase.clear_no_delete();
  BLK_nurbList_duplicate(&vchar_dst->nurbsbase, &vchar_src->nurbsbase);

  return vchar_dst;
}

}  // namespace blinder
