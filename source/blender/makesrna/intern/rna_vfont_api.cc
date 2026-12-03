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

namespace blinder {

#  include "BLD_vfont_types.h"

#  include "BLK_lib_id.hh"
#  include "BLK_library.hh"
#  include "BLK_main.hh"
#  include "BLK_report.hh"
#  include "BLK_vfont.hh"

static void rna_VectorFont_pack(VFont *vfont, Main *bmain, ReportList *reports)
{
  BLK_vfont_packfile_ensure(bmain, vfont, reports);
}

static void rna_VectorFont_unpack(VFont *vfont, Main *bmain, ReportList *reports, int method)
{
  if (!vfont->packedfile) {
    BLK_report(reports, RPT_ERROR, "Font not packed");
    return;
  }

  if (!ID_IS_EDITABLE(&vfont->id)) {
    BLK_report(reports, RPT_ERROR, "Font is not editable");
    return;
  }

  /* reports its own error on failure */
  BLK_packedfile_unpack_vfont(bmain, reports, vfont, ePF_FileStatus(method));
}

}  // namespace blinder

#else

namespace blinder {

void BLR_api_vfont(StructRNA *srna)
{
  FunctionRNA *func;

  func = BLR_def_function(srna, "pack", "rna_VectorFont_pack");
  BLR_def_function_ui_description(func, "Pack the font into the current blend file");
  BLR_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_REPORTS);

  func = BLR_def_function(srna, "unpack", "rna_VectorFont_unpack");
  BLR_def_function_ui_description(func, "Unpack the font to the samples filename");
  BLR_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_REPORTS);
  BLR_def_enum(
      func, "method", rna_enum_unpack_method_items, PF_USE_LOCAL, "method", "How to unpack");
}

}  // namespace blinder

#endif
