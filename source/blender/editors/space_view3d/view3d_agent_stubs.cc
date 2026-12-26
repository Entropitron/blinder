/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup spview3d
 *
 * Headless agent stubs for View3D UI that `WITH_BLINDER_AGENT` leaves out of
 * the compile: sidebar panels, gizmos, dropboxes, header templates, and XR
 * location scouting. Snap, select, navigate, and offscreen draw stay in the
 * real translation units because smoke and phase tests still call them.
 */

#include "WM_api.hh"
#include "WM_types.hh"

#include "ED_gizmo_library.hh"
#include "ED_view3d.hh"
#include "UI_interface_c.hh"
#include "UI_interface_layout.hh"

#include "view3d_intern.hh"

namespace blinder {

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

void VIEW3D_OT_vr_location_scouting_capture_review(wmOperatorType *ot)
{
  view3d_agent_unused_op(
      ot, "VR Location Scouting", "VIEW3D_OT_vr_location_scouting_capture_review");
}

void vr_location_scouting_capture_review_modal_keymap(wmKeyConfig * /*keyconf*/) {}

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
