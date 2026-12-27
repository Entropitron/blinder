/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup spview3d
 *
 * Headless agent stubs for interactive View3D UI, gizmos, dropboxes,
 * smooth-view/fly/walk/NDOF/orbit navigation, cursor-snap, and placement.
 * Core headless View3D files (snap, select, project, context, utils, view,
 * edit, ops, space_view3d) remain compiled.
 */

#include "WM_api.hh"
#include "WM_types.hh"

#include "ED_gizmo_library.hh"
#include "ED_view3d.hh"
#include "UI_interface_c.hh"
#include "UI_interface_layout.hh"

#include "view3d_intern.hh"
#include "view3d_navigate.hh"

namespace blinder {

const ViewOpsType ViewOpsType_move = {};
const ViewOpsType ViewOpsType_rotate = {};
const ViewOpsType ViewOpsType_zoom = {};

static wmOperatorStatus view3d_agent_unused_exec(bContext * /*C*/, wmOperator * /*op*/)
{
  return OPERATOR_CANCELLED;
}

static void view3d_agent_unused_op(wmOperatorType *ot, const char *name, const char *idname)
{
  ot->name = name;
  ot->idname = idname;
  ot->exec = view3d_agent_unused_exec;
}

void VIEW3D_OT_toggle_matcap_flip(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Flip MatCap", "VIEW3D_OT_toggle_matcap_flip");
}

void VIEW3D_OT_object_mode_pie_or_toggle(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Object Mode Menu", "VIEW3D_OT_object_mode_pie_or_toggle");
}

void VIEW3D_OT_ruler_add(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Ruler Add", "VIEW3D_OT_ruler_add");
}

void VIEW3D_OT_ruler_remove(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Ruler Remove", "VIEW3D_OT_ruler_remove");
}

void VIEW3D_OT_rotate(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Rotate View", "VIEW3D_OT_rotate");
}

void VIEW3D_OT_move(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Pan View", "VIEW3D_OT_move");
}

void VIEW3D_OT_zoom(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Zoom View", "VIEW3D_OT_zoom");
}

void VIEW3D_OT_dolly(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Dolly View", "VIEW3D_OT_dolly");
}

void VIEW3D_OT_ndof_orbit(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "NDOF Orbit View", "VIEW3D_OT_ndof_orbit");
}

void VIEW3D_OT_ndof_orbit_zoom(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "NDOF Orbit View with Zoom", "VIEW3D_OT_ndof_orbit_zoom");
}

void VIEW3D_OT_ndof_pan(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "NDOF Pan View", "VIEW3D_OT_ndof_pan");
}

void VIEW3D_OT_ndof_all(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "NDOF Move View", "VIEW3D_OT_ndof_all");
}

void VIEW3D_OT_view_all(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Frame All", "VIEW3D_OT_view_all");
}

void VIEW3D_OT_view_selected(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Frame Selected", "VIEW3D_OT_view_selected");
}

void VIEW3D_OT_view_axis(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "View Axis", "VIEW3D_OT_view_axis");
}

void VIEW3D_OT_view_camera(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "View Camera", "VIEW3D_OT_view_camera");
}

void VIEW3D_OT_view_orbit(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Orbit View", "VIEW3D_OT_view_orbit");
}

void VIEW3D_OT_view_roll(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Roll View", "VIEW3D_OT_view_roll");
}

void VIEW3D_OT_view_pan(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Pan View", "VIEW3D_OT_view_pan");
}

void VIEW3D_OT_view_center_cursor(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Center View to Cursor", "VIEW3D_OT_view_center_cursor");
}

void VIEW3D_OT_view_center_pick(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Center View to Mouse", "VIEW3D_OT_view_center_pick");
}

void VIEW3D_OT_smoothview(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Smooth View", "VIEW3D_OT_smoothview");
}

void VIEW3D_OT_zoom_border(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Zoom to Border", "VIEW3D_OT_zoom_border");
}

void VIEW3D_OT_fly(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Fly Navigation", "VIEW3D_OT_fly");
}

void VIEW3D_OT_walk(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Walk Navigation", "VIEW3D_OT_walk");
}

void VIEW3D_OT_interactive_add(wmOperatorType *ot)
{
  view3d_agent_unused_op(ot, "Add Primitive", "VIEW3D_OT_interactive_add");
}

void fly_modal_keymap(wmKeyConfig * /*keyconf*/) {}
void walk_modal_keymap(wmKeyConfig * /*keyconf*/) {}
void viewrotate_modal_keymap(wmKeyConfig * /*keyconf*/) {}
void viewmove_modal_keymap(wmKeyConfig * /*keyconf*/) {}
void viewzoom_modal_keymap(wmKeyConfig * /*keyconf*/) {}
void viewdolly_modal_keymap(wmKeyConfig * /*keyconf*/) {}
void viewplace_modal_keymap(wmKeyConfig * /*keyconf*/) {}

void ED_view3d_smooth_view_ex(const Depsgraph * /*depsgraph*/,
                              wmWindowManager * /*wm*/,
                              wmWindow * /*win*/,
                              ScrArea * /*area*/,
                              View3D * /*v3d*/,
                              ARegion * /*region*/,
                              int /*smooth_viewtx*/,
                              const V3D_SmoothParams * /*sview*/)
{
}

void ED_view3d_smooth_view(bContext * /*C*/,
                           View3D * /*v3d*/,
                           ARegion * /*region*/,
                           int /*smooth_viewtx*/,
                           const V3D_SmoothParams * /*sview*/)
{
}

void ED_view3d_smooth_view_undo_begin(bContext * /*C*/, const ScrArea * /*area*/) {}

void ED_view3d_smooth_view_undo_end(bContext * /*C*/,
                                    const ScrArea * /*area*/,
                                    const char * /*undo_str*/,
                                    bool /*undo_grouped*/)
{
}

void ED_view3d_smooth_view_force_finish(bContext * /*C*/, View3D * /*v3d*/, ARegion * /*region*/)
{
}

void ED_view3d_smooth_view_force_finish_no_camera_lock(const Depsgraph * /*depsgraph*/,
                                                       wmWindowManager * /*wm*/,
                                                       wmWindow * /*win*/,
                                                       const Scene * /*scene*/,
                                                       View3D * /*v3d*/,
                                                       ARegion * /*region*/)
{
}

void view3d_smooth_free(RegionView3D * /*rv3d*/) {}

void ED_view3d_cursor_snap_state_default_set(V3DSnapCursorState * /*state*/) {}
V3DSnapCursorState *ED_view3d_cursor_snap_state_active_get()
{
  return nullptr;
}
void ED_view3d_cursor_snap_state_active_set(V3DSnapCursorState * /*state*/) {}
V3DSnapCursorState *ED_view3d_cursor_snap_state_create()
{
  return nullptr;
}
void ED_view3d_cursor_snap_state_free(V3DSnapCursorState * /*state*/) {}
void ED_view3d_cursor_snap_state_prevpoint_set(V3DSnapCursorState * /*state*/,
                                               const float /*prev_point*/[3])
{
}
void ED_view3d_cursor_snap_data_update(V3DSnapCursorState * /*state*/,
                                       const bContext * /*C*/,
                                       const ARegion * /*region*/,
                                       const int2 & /*mval*/)
{
}
V3DSnapCursorData *ED_view3d_cursor_snap_data_get()
{
  return nullptr;
}
ed::transform::SnapObjectContext *ED_view3d_cursor_snap_context_ensure(Scene * /*scene*/)
{
  return nullptr;
}
void ED_view3d_cursor_snap_draw_util(RegionView3D * /*rv3d*/,
                                     const float /*source_loc*/[3],
                                     const float /*target_loc*/[3],
                                     const eSnapMode /*source_type*/,
                                     const eSnapMode /*target_type*/,
                                     const uchar /*source_color*/[4],
                                     const uchar /*target_color*/[4])
{
}

void view3d_dropboxes() {}

void view3d_buttons_register(ARegionType * /*art*/) {}

void uiTemplateEditModeSelection(ui::Layout * /*layout*/, bContext * /*C*/) {}

void template_header3D_mode(ui::Layout * /*layout*/, bContext * /*C*/) {}

/* These stay linked: editor startup registers the preselect gizmo types, and
 * mesh edit tools still resolve a hovered element through the public API. */
void ED_gizmotypes_preselect_3d() {}

void ED_view3d_gizmo_mesh_preselect_get_active(const bContext * /*C*/,
                                               const wmGizmo * /*gz*/,
                                               Base **r_base,
                                               BMElem **r_ele)
{
  if (r_base != nullptr) {
    *r_base = nullptr;
  }
  if (r_ele != nullptr) {
    *r_ele = nullptr;
  }
}

void ED_view3d_gizmo_mesh_preselect_clear(wmGizmo * /*gz*/) {}

void ED_view3d_gizmo_ruler_remove_by_gpencil_layer(bContext * /*C*/, bGPDlayer * /*gpl*/) {}

}  // namespace blinder
