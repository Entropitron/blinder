/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 */

#include "DNA_listBase.h"

namespace blinder {

struct bUserMenu;
struct bUserMenuItem;

enum eUserMenu_Type : char;

bUserMenu *BLK_blender_user_menu_find(ListBaseT<bUserMenu> *lb,
                                      char space_type,
                                      const char *context);
bUserMenu *BLK_blender_user_menu_ensure(ListBaseT<bUserMenu> *lb,
                                        char space_type,
                                        const char *context);

bUserMenuItem *BLK_blender_user_menu_item_add(ListBaseT<bUserMenuItem> *lb, eUserMenu_Type type);
void BLK_blender_user_menu_item_free(bUserMenuItem *umi);
void BLK_blender_user_menu_item_free_list(ListBaseT<bUserMenuItem> *lb);

}  // namespace blinder
