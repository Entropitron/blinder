/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include "DNA_curve_types.h"
#include "DNA_object_types.h"

#include "BLI_utildefines.hh"

#include "BLK_curve.hh"
#include "BLK_displist.h"
#include "BLK_lib_id.hh"
#include "BLK_vfont.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"

namespace blinder {

static Curve *curve_from_font_object(Object *object, Depsgraph *depsgraph)
{
  Curve *curve = id_cast<Curve *>(object->data);
  Curve *new_curve = id_cast<Curve *>(
      BLK_id_copy_ex(nullptr, &curve->id, nullptr, LIB_ID_COPY_LOCALIZE));

  Object *evaluated_object = DEG_get_evaluated(depsgraph, object);
  BLK_vfont_to_curve_nubase(evaluated_object, FO_EDIT, &new_curve->nurb);

  new_curve->ob_type = OB_CURVES_LEGACY;

  new_curve->flag &= ~CU_3D;
  BLK_curve_dimension_update(new_curve);

  return new_curve;
}

static Curve *curve_from_curve_object(Object *object, Depsgraph *depsgraph, bool apply_modifiers)
{
  Object *evaluated_object = DEG_get_evaluated(depsgraph, object);
  Curve *curve = id_cast<Curve *>(evaluated_object->data);
  Curve *new_curve = id_cast<Curve *>(
      BLK_id_copy_ex(nullptr, &curve->id, nullptr, LIB_ID_COPY_LOCALIZE));

  if (apply_modifiers) {
    BLK_curve_calc_modifiers_pre(depsgraph,
                                 DEG_get_input_scene(depsgraph),
                                 evaluated_object,
                                 BLK_curve_nurbs_get(curve),
                                 &new_curve->nurb,
                                 DEG_get_mode(depsgraph) == DAG_EVAL_RENDER);
  }

  return new_curve;
}

Curve *BLK_curve_new_from_object(Object *object, Depsgraph *depsgraph, bool apply_modifiers)
{
  if (!ELEM(object->type, OB_FONT, OB_CURVES_LEGACY)) {
    return nullptr;
  }

  if (object->type == OB_FONT) {
    return curve_from_font_object(object, depsgraph);
  }

  return curve_from_curve_object(object, depsgraph, apply_modifiers);
}

}  // namespace blinder
