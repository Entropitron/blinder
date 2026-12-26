/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edinterface
 *
 * Headless agent stubs for eyedropper operators. The real pickers need a
 * window and a viewport. RNA and interface templates still resolve the
 * operator idnames, so registration stays and invocation cancels.
 */

#include "WM_api.hh"
#include "WM_types.hh"

#include "interface_intern.hh"

namespace blinder::ui {

static wmOperatorStatus eyedropper_agent_unused_exec(bContext * /*C*/, wmOperator * /*op*/)
{
  return OPERATOR_CANCELLED;
}

static void eyedropper_agent_unused_op(wmOperatorType *ot, const char *name, const char *idname)
{
  ot->name = name;
  ot->idname = idname;
  ot->exec = eyedropper_agent_unused_exec;
}

void UI_OT_eyedropper_color(wmOperatorType *ot)
{
  eyedropper_agent_unused_op(ot, "Eyedropper", "UI_OT_eyedropper_color");
}

void UI_OT_eyedropper_colorramp(wmOperatorType *ot)
{
  eyedropper_agent_unused_op(ot, "Eyedropper Colorband", "UI_OT_eyedropper_colorramp");
}

void UI_OT_eyedropper_colorramp_point(wmOperatorType *ot)
{
  eyedropper_agent_unused_op(ot, "Eyedropper Colorband (Points)", "UI_OT_eyedropper_colorramp_point");
}

void UI_OT_eyedropper_id(wmOperatorType *ot)
{
  eyedropper_agent_unused_op(ot, "Eyedropper Data-Block", "UI_OT_eyedropper_id");
}

void UI_OT_eyedropper_depth(wmOperatorType *ot)
{
  eyedropper_agent_unused_op(ot, "Eyedropper Depth", "UI_OT_eyedropper_depth");
}

void UI_OT_eyedropper_driver(wmOperatorType *ot)
{
  eyedropper_agent_unused_op(ot, "Eyedropper Driver", "UI_OT_eyedropper_driver");
}

void UI_OT_eyedropper_bone(wmOperatorType *ot)
{
  eyedropper_agent_unused_op(ot, "Eyedropper Bone", "UI_OT_eyedropper_bone");
}

wmKeyMap *eyedropper_modal_keymap(wmKeyConfig * /*keyconf*/)
{
  return nullptr;
}

wmKeyMap *eyedropper_colorband_modal_keymap(wmKeyConfig * /*keyconf*/)
{
  return nullptr;
}

}  // namespace blinder::ui
