/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup spnode
 *
 * Node group asset menus. The asset editor that filled them was removed.
 */

#include "BLI_string_ref.hh"
#include "BLI_string_utf8.hh"

#include "DNA_space_types.h"

#include "BLK_screen.hh"

#include "ED_node.hh"
#include "UI_interface_layout.hh"

#include "node_intern.hh"

namespace blinder::ed::space_node {

static MenuType empty_asset_menu(const char *idname)
{
  MenuType type{};
  STRNCPY_UTF8(type.idname, idname);
  return type;
}

MenuType catalog_assets_menu_type()
{
  return empty_asset_menu("NODE_MT_node_catalog_assets");
}

MenuType unassigned_assets_menu_type()
{
  return empty_asset_menu("NODE_MT_node_unassigned_assets");
}

MenuType add_root_catalogs_menu_type()
{
  return empty_asset_menu("NODE_MT_node_add_root_catalogs");
}

MenuType swap_root_catalogs_menu_type()
{
  return empty_asset_menu("NODE_MT_node_swap_root_catalogs");
}

void ui_template_node_asset_menu_items(ui::Layout & /*layout*/,
                                       const bContext & /*C*/,
                                       const StringRef /*catalog_path*/,
                                       const ui::NodeAssetMenuOperatorType /*operator_type*/)
{
}

}  // namespace blinder::ed::space_node
