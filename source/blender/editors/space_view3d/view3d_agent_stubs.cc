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

}  // namespace blinder
