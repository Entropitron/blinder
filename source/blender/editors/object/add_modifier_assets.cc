/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edobj
 *
 * Modifier node-group assets. The asset editor that supplied them was removed.
 */

#include "BLI_string_ref.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "ED_object.hh"

#include "object_intern.hh"

namespace blender::ed::object {

static wmOperatorStatus modifier_add_node_group_exec(bContext * /*C*/, wmOperator * /*op*/)
{
  return OPERATOR_CANCELLED;
}

static void OBJECT_OT_modifier_add_node_group(wmOperatorType *ot)
{
  ot->name = "Add Modifier Node Group Asset";
  ot->idname = "OBJECT_OT_modifier_add_node_group";
  ot->description = "Add a modifier from a node group asset";
  ot->exec = modifier_add_node_group_exec;
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;
}

void object_modifier_add_asset_register()
{
  WM_operatortype_append(OBJECT_OT_modifier_add_node_group);
}

void ui_template_modifier_asset_menu_items(const bContext & /*C*/,
                                           ui::Layout & /*layout*/,
                                           const StringRef /*catalog_path*/,
                                           const bool /*skip_essentials*/)
{
}

}  // namespace blender::ed::object
