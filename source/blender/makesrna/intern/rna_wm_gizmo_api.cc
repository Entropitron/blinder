/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "WM_api.hh"

#include "rna_internal.hh" /* own include */

#ifdef BLR_RUNTIME

#  include "BLDT_translation.hh"

#  include "BLK_context.hh"
#  include "BLK_idprop.hh"
#  include "BLK_report.hh"

#  include "UI_interface.hh"

#  include "ED_gizmo_library.hh"

namespace blinder {

static void rna_gizmo_draw_preset_box(wmGizmo *gz, const float matrix[16], int select_id)
{
  ED_gizmo_draw_preset_box(gz, reinterpret_cast<const float (*)[4]>(matrix), select_id);
}

static void rna_gizmo_draw_preset_arrow(wmGizmo *gz,
                                        const float matrix[16],
                                        int axis,
                                        int select_id)
{
  ED_gizmo_draw_preset_arrow(gz, reinterpret_cast<const float (*)[4]>(matrix), axis, select_id);
}

static void rna_gizmo_draw_preset_circle(wmGizmo *gz,
                                         const float matrix[16],
                                         int axis,
                                         int select_id)
{
  ED_gizmo_draw_preset_circle(gz, reinterpret_cast<const float (*)[4]>(matrix), axis, select_id);
}

/* -------------------------------------------------------------------- */
/** \name Gizmo Property Define
 * \{ */

static void rna_gizmo_target_set_prop(wmGizmo *gz,
                                      ReportList *reports,
                                      const char *target_propname,
                                      PointerRNA *ptr,
                                      const char *propname,
                                      int index)
{
  const wmGizmoPropertyType *gz_prop_type = WM_gizmotype_target_property_find(gz->type,
                                                                              target_propname);
  if (gz_prop_type == nullptr) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Gizmo target property '%s.%s' not found",
                gz->type->idname,
                target_propname);
    return;
  }

  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);
  if (prop == nullptr) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Property '%s.%s' not found",
                BLR_struct_identifier(ptr->type),
                propname);
    return;
  }

  if (gz_prop_type->data_type != BLR_property_type(prop)) {
    const int gizmo_type_index = BLR_enum_from_value(rna_enum_property_type_items,
                                                     gz_prop_type->data_type);
    const int prop_type_index = BLR_enum_from_value(rna_enum_property_type_items,
                                                    BLR_property_type(prop));
    BLD_assert((gizmo_type_index != -1) && (prop_type_index == -1));

    BLK_reportf(reports,
                RPT_ERROR,
                "Gizmo target '%s.%s' expects '%s', '%s.%s' is '%s'",
                gz->type->idname,
                target_propname,
                rna_enum_property_type_items[gizmo_type_index].identifier,
                BLR_struct_identifier(ptr->type),
                propname,
                rna_enum_property_type_items[prop_type_index].identifier);
    return;
  }

  if (BLR_property_array_check(prop)) {
    if (index == -1) {
      const int prop_array_length = BLR_property_array_length(ptr, prop);
      if (gz_prop_type->array_length != prop_array_length) {
        BLK_reportf(reports,
                    RPT_ERROR,
                    "Gizmo target property '%s.%s' expects an array of length %d, found %d",
                    gz->type->idname,
                    target_propname,
                    gz_prop_type->array_length,
                    prop_array_length);
        return;
      }
    }
  }
  else {
    if (gz_prop_type->array_length != 1) {
      BLK_reportf(reports,
                  RPT_ERROR,
                  "Gizmo target property '%s.%s' expects an array of length %d",
                  gz->type->idname,
                  target_propname,
                  gz_prop_type->array_length);
      return;
    }
  }

  if (index >= gz_prop_type->array_length) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Gizmo target property '%s.%s', index %d must be below %d",
                gz->type->idname,
                target_propname,
                index,
                gz_prop_type->array_length);
    return;
  }

  WM_gizmo_target_property_def_rna_ptr(gz, gz_prop_type, ptr, prop, index);
}

static PointerRNA rna_gizmo_target_set_operator(wmGizmo *gz,
                                                ReportList *reports,
                                                const char *opname,
                                                int part_index)
{
  wmOperatorType *ot;

  ot = WM_operatortype_find(opname, false); /* print error next */
  if (!ot || !ot->srna) {
    BLK_reportf(reports,
                RPT_ERROR,
                "%s '%s'",
                ot ? RPT_("Operator missing srna") : RPT_("Unknown operator"),
                opname);
    return {};
  }

  /* For the return value to be usable, we need 'PointerRNA.data' to be set. */
  IDProperty *properties = bke::idprop::create_group("wmGizmoProperties").release();

  return *WM_gizmo_operator_set(gz, part_index, ot, properties);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Gizmo Property Access
 * \{ */

static bool rna_gizmo_target_is_valid(wmGizmo *gz,
                                      ReportList *reports,
                                      const char *target_propname)
{
  wmGizmoProperty *gz_prop = WM_gizmo_target_property_find(gz, target_propname);
  if (gz_prop == nullptr) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Gizmo target property '%s.%s' not found",
                gz->type->idname,
                target_propname);
    return false;
  }
  return WM_gizmo_target_property_is_valid(gz_prop);
}

/** \} */

}  // namespace blinder

#else

namespace blinder {

void BLR_api_gizmo(StructRNA *srna)
{
  /* Utility draw functions, since we don't expose new OpenGL drawing wrappers via Python yet.
   * exactly how these should be exposed isn't totally clear.
   * However it's probably good to have some high level API's for this anyway.
   * Just note that this could be re-worked once tests are done.
   */

  FunctionRNA *func;
  PropertyRNA *parm;

  /* -------------------------------------------------------------------- */
  /* Primitive Shapes */

  /* draw_preset_box */
  func = BLR_def_function(srna, "draw_preset_box", "rna_gizmo_draw_preset_box");
  BLR_def_function_ui_description(func, "Draw a box");
  parm = BLR_def_property(func, "matrix", PROP_FLOAT, PROP_MATRIX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_property_multi_array(parm, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_ui_text(parm, "", "The matrix to transform");
  BLR_def_int(func,
              "select_id",
              -1,
              -1,
              INT_MAX,
              "ID to use when gizmo is selectable. Use -1 when not selecting.",
              "",
              -1,
              INT_MAX);

  /* draw_preset_box */
  func = BLR_def_function(srna, "draw_preset_arrow", "rna_gizmo_draw_preset_arrow");
  BLR_def_function_ui_description(func, "Draw a box");
  parm = BLR_def_property(func, "matrix", PROP_FLOAT, PROP_MATRIX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_property_multi_array(parm, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_ui_text(parm, "", "The matrix to transform");
  BLR_def_enum(func, "axis", rna_enum_object_axis_items, 2, "", "Arrow Orientation");
  BLR_def_int(func,
              "select_id",
              -1,
              -1,
              INT_MAX,
              "ID to use when gizmo is selectable. Use -1 when not selecting.",
              "",
              -1,
              INT_MAX);

  func = BLR_def_function(srna, "draw_preset_circle", "rna_gizmo_draw_preset_circle");
  BLR_def_function_ui_description(func, "Draw a box");
  parm = BLR_def_property(func, "matrix", PROP_FLOAT, PROP_MATRIX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_property_multi_array(parm, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_ui_text(parm, "", "The matrix to transform");
  BLR_def_enum(func, "axis", rna_enum_object_axis_items, 2, "", "Arrow Orientation");
  BLR_def_int(func,
              "select_id",
              -1,
              -1,
              INT_MAX,
              "ID to use when gizmo is selectable. Use -1 when not selecting.",
              "",
              -1,
              INT_MAX);

  /* -------------------------------------------------------------------- */
  /* Other Shapes */

  /* -------------------------------------------------------------------- */
  /* Property API */

  /* Define Properties */
  /* NOTE: 'target_set_handler' is defined in `bpy_rna_gizmo.cc`. */
  func = BLR_def_function(srna, "target_set_prop", "rna_gizmo_target_set_prop");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "");
  parm = BLR_def_string(func, "target", nullptr, 0, "", "Target property");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* similar to UILayout.prop */
  parm = BLR_def_pointer(func, "data", "AnyType", "", "Data from which to take property");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(func, "property", nullptr, 0, "", "Identifier of property in data");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_int(func, "index", -1, -1, INT_MAX, "", "", -1, INT_MAX); /* BLR_NO_INDEX == -1 */

  func = BLR_def_function(srna, "target_set_operator", "rna_gizmo_target_set_operator");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func,
                                  "Operator to run when activating the gizmo "
                                  "(overrides property targets)");
  parm = BLR_def_string(func, "operator", nullptr, 0, "", "Target operator");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_int(func, "index", 0, 0, 255, "Part index", "", 0, 255);

  /* similar to UILayout.operator */
  parm = BLR_def_pointer(
      func, "properties", "OperatorProperties", "", "Operator properties to fill in");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_function_return(func, parm);

  /* Access Properties */
  /* NOTE: 'target_get', 'target_set' is defined in `bpy_rna_gizmo.cc`. */
  func = BLR_def_function(srna, "target_is_valid", "rna_gizmo_target_is_valid");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_string(func, "property", nullptr, 0, "", "Property identifier");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_function_ui_description(func, "");
  parm = BLR_def_boolean(func, "result", false, "", "");
  BLR_def_function_return(func, parm);
}

void BLR_api_gizmogroup(StructRNA * /*srna*/)
{
  /* nothing yet */
}

}  // namespace blinder

#endif
