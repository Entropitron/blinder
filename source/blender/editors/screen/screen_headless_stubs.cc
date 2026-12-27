/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup edscr
 *
 * Headless stubs for interactive screen drawing, screenshots, and Quick Favorites user menus.
 */

#include "ED_screen.hh"
#include "WM_api.hh"
#include "WM_types.hh"

#include "screen_intern.hh"

namespace blinder {

void ED_screen_draw_edges(wmWindow * /*win*/) {}

void screen_draw_join_highlight(const wmWindow * /*win*/,
                                ScrArea * /*sa1*/,
                                ScrArea * /*sa2*/,
                                eScreenDir /*dir*/,
                                float /*anim_factor*/)
{
}

void screen_draw_dock_preview(const wmWindow * /*win*/,
                              ScrArea * /*source*/,
                              ScrArea * /*target*/,
                              AreaDockTarget /*dock_target*/,
                              float /*factor*/,
                              int /*x*/,
                              int /*y*/,
                              float /*anim_factor*/)
{
}

void screen_draw_split_preview(ScrArea * /*area*/, eScreenAxis /*dir_axis*/, float /*factor*/) {}

void screen_draw_move_highlight(const wmWindow * /*win*/,
                                bScreen * /*screen*/,
                                eScreenAxis /*dir_axis*/,
                                float /*anim_factor*/)
{
}

void screen_draw_region_scale_highlight(ARegion * /*region*/) {}

void screen_animate_area_highlight(wmWindow * /*win*/,
                                   bScreen * /*screen*/,
                                   const rcti * /*rect*/,
                                   float /*inner*/[4],
                                   float /*outline*/[4],
                                   float /*seconds*/)
{
}

static wmOperatorStatus screen_unused_exec(bContext * /*C*/, wmOperator * /*op*/)
{
  return OPERATOR_CANCELLED;
}

void SCREEN_OT_screenshot(wmOperatorType *ot)
{
  ot->name = "Save Screenshot";
  ot->idname = "SCREEN_OT_screenshot";
  ot->exec = screen_unused_exec;
}

void SCREEN_OT_screenshot_area(wmOperatorType *ot)
{
  ot->name = "Save Screenshot (Editor)";
  ot->idname = "SCREEN_OT_screenshot_area";
  ot->exec = screen_unused_exec;
}

bUserMenu **ED_screen_user_menus_find(const bContext * /*C*/, uint *r_len)
{
  if (r_len != nullptr) {
    *r_len = 0;
  }
  return nullptr;
}

bUserMenu *ED_screen_user_menu_ensure(bContext * /*C*/)
{
  return nullptr;
}

bUserMenuItem_Op *ED_screen_user_menu_item_find_operator(ListBaseT<bUserMenuItem> * /*lb*/,
                                                         const wmOperatorType * /*ot*/,
                                                         IDProperty * /*prop*/,
                                                         const char * /*op_prop_enum*/,
                                                         wm::OpCallContext /*opcontext*/)
{
  return nullptr;
}

bUserMenuItem_Menu *ED_screen_user_menu_item_find_menu(ListBaseT<bUserMenuItem> * /*lb*/,
                                                       const MenuType * /*mt*/)
{
  return nullptr;
}

bUserMenuItem_Prop *ED_screen_user_menu_item_find_prop(ListBaseT<bUserMenuItem> * /*lb*/,
                                                       const char * /*context_data_path*/,
                                                       const char * /*prop_id*/,
                                                       int /*prop_index*/)
{
  return nullptr;
}

void ED_screen_user_menu_item_add_operator(ListBaseT<bUserMenuItem> * /*lb*/,
                                           const char * /*ui_name*/,
                                           const wmOperatorType * /*ot*/,
                                           const IDProperty * /*prop*/,
                                           const char * /*op_prop_enum*/,
                                           wm::OpCallContext /*opcontext*/)
{
}

void ED_screen_user_menu_item_add_menu(ListBaseT<bUserMenuItem> * /*lb*/,
                                       const char * /*ui_name*/,
                                       const MenuType * /*mt*/)
{
}

void ED_screen_user_menu_item_add_prop(ListBaseT<bUserMenuItem> * /*lb*/,
                                       const char * /*ui_name*/,
                                       const char * /*context_data_path*/,
                                       const char * /*prop_id*/,
                                       int /*prop_index*/)
{
}

void ED_screen_user_menu_item_remove(ListBaseT<bUserMenuItem> * /*lb*/, bUserMenuItem * /*umi*/) {}

void ED_screen_user_menu_register() {}

}  // namespace blinder
