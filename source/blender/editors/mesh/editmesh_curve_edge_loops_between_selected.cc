/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edmesh
 */

#include "BLD_mesh_types.h"
#include "BLD_object_types.h"

#include "BLK_context.hh"
#include "BLK_editmesh.hh"
#include "BLK_layer.hh"

#include "BLD_math_matrix.hh"
#include "BLD_math_vector.hh"

#include "BLDT_translation.hh"

#include "ED_mesh.hh"
#include "ED_screen.hh"

#include "BLR_access.hh"
#include "BLR_define.hh"

#include "UI_interface.hh"
#include "UI_interface_layout.hh"

#include "mesh_intern.hh" /* own include */

namespace blinder {

static const EnumPropertyItem prop_interpolation_items[] = {
    {CURVE_INTERP_CUBIC, "CUBIC", 0, "Cubic", "Natural cubic spline, smooth results"},
    {CURVE_INTERP_LINEAR, "LINEAR", 0, "Linear", "Simple and fast linear algorithm"},
    {0, nullptr},
};

static const EnumPropertyItem prop_clamp_elevation_items[] = {
    {CURVE_CLAMP_ELEVATION_NONE, "NONE", 0, "None", "No restrictions on vertex movement"},
    {CURVE_CLAMP_ELEVATION_RAISE, "RAISE", 0, "Only Raise", "Only allow extrusions"},
    {CURVE_CLAMP_ELEVATION_LOWER, "LOWER", 0, "Only Lower", "Only allow indentation"},
    {0, nullptr},
};

static wmOperatorStatus edbm_curve_edge_loops_between_selected_exec(bContext *C, wmOperator *op)
{
  const Main *bmain = CTX_data_main(C);
  const Scene *scene = CTX_data_scene(C);
  ViewLayer *view_layer = CTX_data_view_layer(C);
  const Vector<Object *> objects = BLK_view_layer_array_from_objects_in_edit_mode_unique_data(
      *bmain, scene, view_layer, CTX_wm_view3d(C));

  const float factor = BLR_float_get(op->ptr, "factor");
  const int clamp_elevation = BLR_enum_get(op->ptr, "clamp_elevation");
  const bool extend = BLR_boolean_get(op->ptr, "extend_loop");
  const bool regular = BLR_boolean_get(op->ptr, "regular");
  const int interpolation = BLR_enum_get(op->ptr, "interpolation");
  bool lock[3];
  BLR_boolean_get_array(op->ptr, "lock", lock);
  bool has_verts_selected = false;
  bool changed_multi = false;

  for (Object *obedit : objects) {
    BMEditMesh *em = BLK_editmesh_from_object(obedit);

    if (em->bm->totvertsel == 0) {
      continue;
    }

    has_verts_selected = true;

    if (!EDBM_op_callf(em->bm,
                       op,
                       "curve_edge_loops_between_selected geom=%hv factor=%f clamp_elevation=%i "
                       "extend_loop=%b regular=%b "
                       "lock_x=%b lock_y=%b lock_z=%b interpolation=%i",
                       BM_ELEM_SELECT,
                       factor,
                       clamp_elevation,
                       extend,
                       regular,
                       lock[0],
                       lock[1],
                       lock[2],
                       interpolation))
    {
      continue;
    }

    changed_multi = true;
    EDBMUpdate_Params params{};
    params.calc_looptris = true;
    params.calc_normals = true;
    EDBM_update(id_cast<Mesh *>(obedit->data), &params);
  }

  if (!has_verts_selected) {
    BLK_report(op->reports, RPT_WARNING, "No vertices selected");
    return OPERATOR_CANCELLED;
  }

  return changed_multi ? OPERATOR_FINISHED : OPERATOR_CANCELLED;
}

static void edbm_curve_edge_loops_between_selected_ui(bContext * /*C*/, wmOperator *op)
{
  /* A custom UI function is needed to draw the axis locks (X/Y/Z) as a row of toggle buttons. */
  ui::Layout &layout = *op->layout;
  layout.use_property_split_set(true);

  layout.prop(op->ptr, "factor", UI_ITEM_NONE, std::nullopt, ICON_NONE);
  layout.prop(op->ptr, "clamp_elevation", UI_ITEM_NONE, std::nullopt, ICON_NONE);
  layout.prop(op->ptr, "extend_loop", UI_ITEM_NONE, std::nullopt, ICON_NONE);
  layout.prop(op->ptr, "regular", UI_ITEM_NONE, std::nullopt, ICON_NONE);

  ui::Layout &lock_row = layout.row(true, IFACE_("Lock"));
  PropertyRNA *lock_prop = BLR_struct_find_property(op->ptr, "lock");
  lock_row.prop(op->ptr, lock_prop, 0, 0, ui::ITEM_R_TOGGLE, "X", ICON_NONE);
  lock_row.prop(op->ptr, lock_prop, 1, 0, ui::ITEM_R_TOGGLE, "Y", ICON_NONE);
  lock_row.prop(op->ptr, lock_prop, 2, 0, ui::ITEM_R_TOGGLE, "Z", ICON_NONE);

  layout.prop(op->ptr, "interpolation", UI_ITEM_NONE, std::nullopt, ICON_NONE);
}

void MESH_OT_curve_edge_loops_between_selected(wmOperatorType *ot)
{
  ot->name = "Curve Edge Loops Between Selected";
  ot->description = "Fits the unselected edge loops to a curve defined by the selected vertices";
  ot->idname = "MESH_OT_curve_edge_loops_between_selected";

  ot->exec = edbm_curve_edge_loops_between_selected_exec;
  ot->poll = ED_operator_editmesh;
  ot->ui = edbm_curve_edge_loops_between_selected_ui;

  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;

  BLR_def_float_factor(
      ot->srna, "factor", 1.0f, 0.0f, 1.0f, "Factor", "Curving factor", 0.0f, 1.0f);
  BLR_def_enum(ot->srna,
               "clamp_elevation",
               prop_clamp_elevation_items,
               CURVE_CLAMP_ELEVATION_NONE,
               "Clamp Elevation",
               "Restrictions on how the vertices can be moved "
               "(wire edges are not supported)");
  BLR_def_boolean(ot->srna,
                  "extend_loop",
                  false,
                  "Extend Loop",
                  "Extends the tool to work beyond the boundaries of the selected vertices");
  BLR_def_boolean(ot->srna,
                  "regular",
                  true,
                  "Space Evenly",
                  "Distribute vertices at constant distances along the curve");
  BLR_def_boolean_array(ot->srna, "lock", 3, nullptr, "Lock", "Lock editing of the axis");
  BLR_def_enum(ot->srna,
               "interpolation",
               prop_interpolation_items,
               CURVE_INTERP_CUBIC,
               "Interpolation",
               "Algorithm used for interpolation");
}

}  // namespace blinder
