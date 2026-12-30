/* SPDX-FileCopyrightText: 2009 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cfloat>
#include <cstdlib>

#include "BLR_define.hh"

#include "rna_internal.hh" /* own include */

#ifdef BLR_RUNTIME

#  include "BLD_meta_types.h"

#  include "BLK_mball.hh"
#  include "BLK_mball_tessellate.hh"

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

static float rna_Meta_evaluate_field(MetaBall *mb, const float co[3])
{
  return BLK_mball_field_eval(mb, co);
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

  func = BLR_def_function(srna, "evaluate_field", "rna_Meta_evaluate_field");
  BLR_def_function_ui_description(func, "Summed metaball field at a local-space point");
  parm = BLR_def_float_vector(
      func, "coordinate", 3, nullptr, -FLT_MAX, FLT_MAX, "Coordinate", "", -FLT_MAX, FLT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_float(func, "field", 0.0f, -FLT_MAX, FLT_MAX, "Field", "", -FLT_MAX, FLT_MAX);
  BLR_def_function_return(func, parm);
}

}  // namespace blinder

#endif
