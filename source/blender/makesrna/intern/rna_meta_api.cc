/* SPDX-FileCopyrightText: 2009 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLR_define.hh"

#include "rna_internal.hh" /* own include */

#ifdef BLR_RUNTIME

#  include "BLD_meta_types.h"

#  include "BLK_mball.hh"

#  include "DEG_depsgraph.hh"

namespace blinder {

static void rna_Meta_transform(MetaBall *mb, const float mat[16])
{
  BLK_mball_transform(mb, reinterpret_cast<const float (*)[4]>(mat), true);

  DEG_id_tag_update(&mb->id, 0);
}

static void rna_Mball_update_gpu_tag(MetaBall *mb)
{
  DEG_id_tag_update(&mb->id, ID_RECALC_SHADING);
}

}  // namespace blinder

#else

namespace blinder {

void BLR_api_meta(StructRNA *srna)
{
  FunctionRNA *func;
  PropertyRNA *parm;

  func = BLR_def_function(srna, "transform", "rna_Meta_transform");
  BLR_def_function_ui_description(func, "Transform metaball elements by a matrix");
  parm = BLR_def_float_matrix(func, "matrix", 4, 4, nullptr, 0.0f, 0.0f, "", "Matrix", 0.0f, 0.0f);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  BLR_def_function(srna, "update_gpu_tag", "rna_Mball_update_gpu_tag");
}

}  // namespace blinder

#endif
