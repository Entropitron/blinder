/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/** \file
 * \ingroup bke
 */

#include "DNA_listBase.h"

namespace blinder {

struct bAddon;

#ifdef __RNA_TYPES_H__
struct bAddonPrefType {
  /** Type info, match #bAddon::module. */
  char idname[128];

  /* RNA integration */
  ExtensionRNA rna_ext;
};

#else
struct bAddonPrefType;
#endif

bAddonPrefType *BLK_addon_pref_type_find(const char *idname, bool quiet);
void BLK_addon_pref_type_add(bAddonPrefType *apt);
void BLK_addon_pref_type_remove(const bAddonPrefType *apt);

void BLK_addon_pref_type_init();
void BLK_addon_pref_type_free();

struct bAddon *BLK_addon_new();
struct bAddon *BLK_addon_find(const ListBaseT<bAddon> *addon_list, const char *module);
struct bAddon *BLK_addon_ensure(ListBaseT<bAddon> *addon_list, const char *module);
bool BLK_addon_remove_safe(ListBaseT<bAddon> *addon_list, const char *module);
void BLK_addon_free(struct bAddon *addon);

}  // namespace blinder
