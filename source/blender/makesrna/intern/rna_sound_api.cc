/* SPDX-FileCopyrightText: 2015 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "BLK_packedFile.hh"

#include "rna_internal.hh"

#ifdef BLR_RUNTIME

#  include "BLD_sound_types.h"

#  include "BLK_library.hh"
#  include "BLK_main.hh"
#  include "BLK_report.hh"
#  include "BLK_sound.hh"

namespace blinder {

static void rna_Sound_pack(bSound *sound, Main *bmain, ReportList *reports)
{
  BLK_sound_packfile_ensure(bmain, sound, reports);
}

static void rna_Sound_unpack(bSound *sound, Main *bmain, ReportList *reports, int method)
{
  if (!sound->packedfile) {
    BLK_report(reports, RPT_ERROR, "Sound not packed");
    return;
  }

  if (!ID_IS_EDITABLE(&sound->id)) {
    BLK_report(reports, RPT_ERROR, "Sound is not editable");
    return;
  }

  /* reports its own error on failure */
  BLK_packedfile_unpack_sound(bmain, reports, sound, ePF_FileStatus(method));
}

}  // namespace blinder

#else

namespace blinder {

void BLR_api_sound(StructRNA *srna)
{
  FunctionRNA *func;

  func = BLR_def_function(srna, "pack", "rna_Sound_pack");
  BLR_def_function_ui_description(func, "Pack the sound into the current blend file");
  BLR_def_function_flag(func, FUNC_USE_REPORTS | FUNC_USE_MAIN);

  func = BLR_def_function(srna, "unpack", "rna_Sound_unpack");
  BLR_def_function_ui_description(func, "Unpack the sound to the samples filename");
  BLR_def_function_flag(func, FUNC_USE_REPORTS | FUNC_USE_MAIN);
  BLR_def_enum(
      func, "method", rna_enum_unpack_method_items, PF_USE_LOCAL, "method", "How to unpack");
}

}  // namespace blinder

#endif
