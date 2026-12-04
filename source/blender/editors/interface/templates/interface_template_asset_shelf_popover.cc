/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edinterface
 *
 * Asset shelf popovers. The asset editor that drew them was removed.
 */

#include "BLD_string_ref.hh"

#include "UI_interface.hh"
#include "UI_interface_c.hh"
#include "UI_interface_layout.hh"

#include "interface_intern.hh"

namespace blinder::ui {

void template_asset_shelf_popover(Layout & /*layout*/,
                                  const bContext & /*C*/,
                                  const StringRefNull /*asset_shelf_id*/,
                                  const StringRef /*name*/,
                                  const int /*icon*/)
{
}

bool asset_shelf_popover_invoke(bContext & /*C*/,
                                StringRef /*asset_shelf_idname*/,
                                ReportList & /*reports*/)
{
  return false;
}

std::optional<StringRefNull> asset_shelf_idname_from_button_context(const Button *but)
{
  return button_context_string_get(but, "asset_shelf_idname");
}

}  // namespace blinder::ui
