/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLR_define.hh"

#include "rna_internal.hh"

#include "WM_types.hh"

#ifdef BLR_RUNTIME

#  include "BLD_object_types.h"
#  include "BLD_vfont_types.h"

#  include "BLK_library.hh"
#  include "BLK_vfont.hh"

#  include "DEG_depsgraph.hh"

#  include "WM_api.hh"

namespace blinder {

/* Matching function in rna_ID.cc */
static int rna_VectorFont_filepath_editable(const PointerRNA *ptr, const char ** /*r_info*/)
{
  VFont *vfont = id_cast<VFont *>(ptr->owner_id);
  if (BLK_vfont_is_builtin(vfont)) {
    return 0;
  }
  return PROP_EDITABLE;
}

static void rna_VectorFont_reload_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  VFont *vf = id_cast<VFont *>(ptr->owner_id);
  BLK_vfont_data_free(vf);

  /* update */
  WM_main_add_notifier(NC_GEOM | ND_DATA, nullptr);
  DEG_id_tag_update(&vf->id, ID_RECALC_TRANSFORM | ID_RECALC_GEOMETRY);
}

}  // namespace blinder

#else

namespace blinder {

void BLR_def_vfont(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "VectorFont", "ID");
  BLR_def_struct_ui_text(srna, "Vector Font", "Vector font for Text objects");
  BLR_def_struct_sdna(srna, "VFont");
  BLR_def_struct_ui_icon(srna, ICON_FILE_FONT);

  prop = BLR_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_string_sdna(prop, nullptr, "filepath");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_editable_func(prop, "rna_VectorFont_filepath_editable");
  BLR_def_property_ui_text(prop, "File Path", "");
  BLR_def_property_update(prop, NC_GEOM | ND_DATA, "rna_VectorFont_reload_update");

  prop = BLR_def_property(srna, "packed_file", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "packedfile");
  BLR_def_property_ui_text(prop, "Packed File", "");

  BLR_api_vfont(srna);
}

}  // namespace blinder

#endif
