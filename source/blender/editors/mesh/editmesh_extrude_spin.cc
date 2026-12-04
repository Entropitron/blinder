/* SPDX-FileCopyrightText: 2004 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edmesh
 */

#include "BLD_mesh_types.h"
#include "BLD_object_types.h"

#include "BLD_math_rotation_c.hh"
#include "BLD_math_vector_c.hh"
#include "BLD_string.hh"

#include "BLK_context.hh"
#include "BLK_editmesh.hh"
#include "BLK_layer.hh"
#include "BLK_report.hh"

#include "BLR_access.hh"
#include "BLR_define.hh"

#include "WM_types.hh"

#include "ED_mesh.hh"
#include "ED_screen.hh"
#include "ED_view3d.hh"

#include "mesh_intern.hh" /* own include */

namespace blinder {

#define USE_GIZMO

/* -------------------------------------------------------------------- */
/** \name Spin Operator
 * \{ */

static wmOperatorStatus edbm_spin_exec(bContext *C, wmOperator *op)
{
  const Main *bmain = CTX_data_main(C);
  const Scene *scene = CTX_data_scene(C);
  ViewLayer *view_layer = CTX_data_view_layer(C);
  float cent[3], axis[3];
  const float d[3] = {0.0f, 0.0f, 0.0f};

  BLR_float_get_array(op->ptr, "center", cent);
  BLR_float_get_array(op->ptr, "axis", axis);
  const int steps = BLR_int_get(op->ptr, "steps");
  const float angle = BLR_float_get(op->ptr, "angle");
  const bool use_normal_flip = BLR_boolean_get(op->ptr, "use_normal_flip");
  const bool dupli = BLR_boolean_get(op->ptr, "dupli");
  const bool use_auto_merge = (BLR_boolean_get(op->ptr, "use_auto_merge") && (dupli == false) &&
                               (steps >= 3) && fabsf(fabsf(angle) - float(M_PI * 2)) <= 1e-6f);

  if (is_zero_v3(axis)) {
    BLK_report(op->reports, RPT_ERROR, "Invalid/unset axis");
    return OPERATOR_CANCELLED;
  }

  const Vector<Object *> objects = BLK_view_layer_array_from_objects_in_edit_mode_unique_data(
      *bmain, scene, view_layer, CTX_wm_view3d(C));

  for (Object *obedit : objects) {
    BMesh *bm = BLK_editmesh_bmesh_get_for_write(obedit);
    BMOperator spinop;

    /* Keep the values in world-space since we're passing the `obmat`. */
    if (!EDBM_op_init(bm,
                      &spinop,
                      op,
                      "spin geom=%hvef cent=%v axis=%v dvec=%v steps=%i angle=%f space=%m4 "
                      "use_normal_flip=%b use_duplicate=%b use_merge=%b",
                      BM_ELEM_SELECT,
                      cent,
                      axis,
                      d,
                      steps,
                      -angle,
                      obedit->object_to_world().ptr(),
                      use_normal_flip,
                      dupli,
                      use_auto_merge))
    {
      continue;
    }
    BMO_op_exec(bm, &spinop);
    if (use_auto_merge == false) {
      EDBM_flag_disable_all(bm, BM_ELEM_SELECT);
      BMO_slot_buffer_hflag_enable(
          bm, spinop.slots_out, "geom_last.out", BM_ALL_NOLOOP, BM_ELEM_SELECT, true);
    }
    if (!EDBM_op_finish(bm, &spinop, op, true)) {
      continue;
    }

    EDBMUpdate_Params params{};
    params.calc_looptris = true;
    params.calc_normals = false;
    params.is_destructive = true;
    EDBM_update(id_cast<Mesh *>(obedit->data), &params);
  }

  return OPERATOR_FINISHED;
}

/* get center and axis, in global coords */
static wmOperatorStatus edbm_spin_invoke(bContext *C, wmOperator *op, const wmEvent * /*event*/)
{
  Scene *scene = CTX_data_scene(C);
  View3D *v3d = CTX_wm_view3d(C);
  RegionView3D *rv3d = ED_view3d_context_rv3d(C);

  PropertyRNA *prop;
  prop = BLR_struct_find_property(op->ptr, "center");
  if (!BLR_property_is_set(op->ptr, prop)) {
    BLR_property_float_set_array(op->ptr, prop, scene->cursor.location);
  }
  if (rv3d) {
    prop = BLR_struct_find_property(op->ptr, "axis");
    if (!BLR_property_is_set(op->ptr, prop)) {
      BLR_property_float_set_array(op->ptr, prop, rv3d->viewinv[2]);
    }
  }

#ifdef USE_GIZMO
  /* Start with zero angle, drag out the value. */
  prop = BLR_struct_find_property(op->ptr, "angle");
  if (!BLR_property_is_set(op->ptr, prop)) {
    BLR_property_float_set(op->ptr, prop, 0.0f);
  }
#endif

  wmOperatorStatus ret = edbm_spin_exec(C, op);

#ifdef USE_GIZMO
  if (ret & OPERATOR_FINISHED) {
    /* Setup gizmos */
    if (v3d && ((v3d->gizmo_flag & V3D_GIZMO_HIDE) == 0)) {
      wmGizmoGroupType *gzgt = WM_gizmogrouptype_find("MESH_GGT_spin_redo", false);
      if (!WM_gizmo_group_type_ensure_ptr(gzgt)) {
        Main *bmain = CTX_data_main(C);
        WM_gizmo_group_type_reinit_ptr(bmain, gzgt);
      }
    }
  }
#endif

  return ret;
}

static bool edbm_spin_poll_property(const bContext * /*C*/,
                                    wmOperator *op,
                                    const PropertyRNA *prop)
{
  const char *prop_id = BLR_property_identifier(prop);
  const bool dupli = BLR_boolean_get(op->ptr, "dupli");

  if (dupli) {
    if (STR_ELEM(prop_id, "use_auto_merge", "use_normal_flip")) {
      return false;
    }
  }
  return true;
}

void MESH_OT_spin(wmOperatorType *ot)
{
  PropertyRNA *prop;

  /* identifiers */
  ot->name = "Spin";
  ot->description =
      "Extrude selected vertices in a circle around the cursor in indicated viewport";
  ot->idname = "MESH_OT_spin";

  /* API callbacks. */
  ot->invoke = edbm_spin_invoke;
  ot->exec = edbm_spin_exec;
  ot->poll = ED_operator_editmesh;
  ot->poll_property = edbm_spin_poll_property;

  /* flags */
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;

  /* props */
  BLR_def_int(ot->srna, "steps", 12, 0, 1000000, "Steps", "Steps", 0, 1000);

  prop = BLR_def_boolean(ot->srna, "dupli", false, "Use Duplicates", "");
  BLR_def_property_flag(prop, PROP_SKIP_SAVE);

  prop = BLR_def_float(ot->srna,
                       "angle",
                       DEG2RADF(90.0f),
                       -1e12f,
                       1e12f,
                       "Angle",
                       "Rotation for each step",
                       DEG2RADF(-360.0f),
                       DEG2RADF(360.0f));
  BLR_def_property_subtype(prop, PROP_ANGLE);
  BLR_def_boolean(ot->srna,
                  "use_auto_merge",
                  true,
                  "Auto Merge",
                  "Merge first/last when the angle is a full revolution");
  BLR_def_boolean(ot->srna, "use_normal_flip", false, "Flip Normals", "");

  BLR_def_float_vector_xyz(ot->srna,
                           "center",
                           3,
                           nullptr,
                           -1e12f,
                           1e12f,
                           "Center",
                           "Center in global view space",
                           -1e4f,
                           1e4f);
  BLR_def_float_vector(
      ot->srna, "axis", 3, nullptr, -1.0f, 1.0f, "Axis", "Axis in global view space", -1.0f, 1.0f);

  WM_gizmogrouptype_append(MESH_GGT_spin);
#ifdef USE_GIZMO
  WM_gizmogrouptype_append(MESH_GGT_spin_redo);
#endif
}

/** \} */

}  // namespace blinder
