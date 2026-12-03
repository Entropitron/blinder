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

#  include "BLK_geometry_compare.hh"
#  include "BLK_lattice.hh"

#  include "DEG_depsgraph.hh"

namespace blinder {

static const char *rna_Lattice_unit_test_compare(Lattice *lt, Lattice *lt2, float threshold)
{
  using namespace bke::compare_geometry;
  const std::optional<GeoMismatch> mismatch = compare_lattices(*lt, *lt2, threshold);

  if (!mismatch) {
    return "Same";
  }

  return mismatch_to_string(mismatch.value());
}

static void rna_Lattice_transform(Lattice *lt, const float mat[16], bool shape_keys)
{
  BLK_lattice_transform(lt, reinterpret_cast<const float (*)[4]>(mat), shape_keys);

  DEG_id_tag_update(&lt->id, 0);
}

static void rna_Lattice_update_gpu_tag(Lattice *lt)
{
  BLK_lattice_batch_cache_dirty_tag(lt, BLK_LATTICE_BATCH_DIRTY_ALL);
}

}  // namespace blinder

#else

namespace blinder {

void BLR_api_lattice(StructRNA *srna)
{
  FunctionRNA *func;
  PropertyRNA *parm;

  func = BLR_def_function(srna, "transform", "rna_Lattice_transform");
  BLR_def_function_ui_description(func, "Transform lattice by a matrix");
  parm = BLR_def_float_matrix(func, "matrix", 4, 4, nullptr, 0.0f, 0.0f, "", "Matrix", 0.0f, 0.0f);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_boolean(func, "shape_keys", false, "", "Transform Shape Keys");

  BLR_def_function(srna, "update_gpu_tag", "rna_Lattice_update_gpu_tag");

  func = BLR_def_function(srna, "unit_test_compare", "rna_Lattice_unit_test_compare");
  BLR_def_pointer(func, "lattice", "Lattice", "", "Lattice to compare to");
  BLR_def_float_factor(func,
                       "threshold",
                       FLT_EPSILON * 60,
                       0.0f,
                       FLT_MAX,
                       "Threshold",
                       "Comparison tolerance threshold",
                       0.0f,
                       FLT_MAX);
  /* return value */
  parm = BLR_def_string(
      func, "result", "nothing", 64, "Return value", "String description of result of comparison");
  BLR_def_function_return(func, parm);
}

}  // namespace blinder

#endif
