/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <ranges>

#include "testing/testing.h"

#include "BLD_array.hh"
#include "BLD_listbase.hh"
#include "BLD_path_utils.hh"
#include "BLD_string.hh"

#include "BLK_collection.hh"
#include "BLK_gtest_base.hh"
#include "BLK_idtype.hh"
#include "BLK_lib_id.hh"
#include "BLK_library.hh"
#include "BLK_main.hh"
#include "BLK_main_namemap.hh"

#include "BLD_ID.h"
#include "BLD_collection_types.h"
#include "BLD_object_types.h"

namespace blinder::bke::tests {

/* TODO: Move here most tests from python `bl_id_management.py`, as some lower-level advanced
 * features are not exposed to RNA/blinder. */

class BMainNameMapTest : public bke::BlenderGTestBase {
 public:
  void SetUp() override
  {
    bmain = BLK_main_new();
  }

  void TearDown() override
  {
    if (bmain) {
      BLK_main_free(bmain);
    }
  }

  Main *bmain;
};

TEST_F(BMainNameMapTest, global_map_uniqueness)
{
  EXPECT_TRUE(bmain->libraries.is_empty());
  EXPECT_TRUE(bmain->collections.is_empty());
  EXPECT_TRUE(bmain->objects.is_empty());

  Library *lib_1 = BLK_id_new<Library>(bmain, "Library");
  EXPECT_STREQ(BLK_id_name(lib_1->id), "Library");

  Library *lib_2 = BLK_id_new<Library>(bmain, "Library");
  EXPECT_STREQ(BLK_id_name(lib_2->id), "Library.001");

  Collection *coll_1 = BLK_id_new<Collection>(bmain, "IDName");
  EXPECT_STREQ(BLK_id_name(coll_1->id), "IDName");

  Collection *coll_2 = BLK_id_new<Collection>(bmain, "IDName");
  EXPECT_STREQ(BLK_id_name(coll_2->id), "IDName.001");

  Object *ob_1 = BLK_id_new<Object>(bmain, "IDName");
  EXPECT_STREQ(BLK_id_name(ob_1->id), "IDName");

  Object *ob_2 = BLK_id_new<Object>(bmain, "IDName");
  EXPECT_STREQ(BLK_id_name(ob_2->id), "IDName.001");

  Object *ob_1_lib_1 = BLK_id_new_in_lib<Object>(bmain, lib_1, "IDName");
  EXPECT_STREQ(BLK_id_name(ob_1_lib_1->id), "IDName");

  Object *ob_2_lib_1 = BLK_id_new_in_lib<Object>(bmain, lib_1, "IDName");
  EXPECT_STREQ(BLK_id_name(ob_2_lib_1->id), "IDName.001");

  Object *ob_1_lib_2 = BLK_id_new_in_lib<Object>(bmain, lib_2, "IDName");
  EXPECT_STREQ(BLK_id_name(ob_1_lib_2->id), "IDName");

  Object *ob_2_lib_2 = BLK_id_new_in_lib<Object>(bmain, lib_2, "IDName");
  EXPECT_STREQ(BLK_id_name(ob_2_lib_2->id), "IDName.001");

  Object *ob_3_lib_2 = BLK_id_new_in_lib<Object>(bmain, lib_2, "IDName.003");
  EXPECT_STREQ(BLK_id_name(ob_3_lib_2->id), "IDName.003");

  /* Generate a globally unique name for `ob_1_lib_1`. */
  BLK_main_namemap_remove_id(*bmain, ob_1_lib_1->id);
  // BLD_strncpy(ob_1_lib_1->id.name + 2, "IDName", MAX_ID_NAME - 2);
  BLK_main_global_namemap_get_unique_name(*bmain, ob_1_lib_1->id, BLK_id_name(ob_1_lib_1->id));
  id_sort_by_name(which_libbase(bmain, GS(ob_1_lib_1->id.name)), &ob_1_lib_1->id, nullptr);
  EXPECT_STREQ(BLK_id_name(ob_1_lib_1->id), "IDName.002");

  /* Generate a globally unique name for `ob_2_lib_1`. */
  BLK_main_namemap_remove_id(*bmain, ob_2_lib_1->id);
  // BLD_strncpy(ob_2_lib_1->id.name + 2, "IDName", MAX_ID_NAME - 2);
  BLK_main_global_namemap_get_unique_name(*bmain, ob_2_lib_1->id, BLK_id_name(ob_2_lib_1->id));
  id_sort_by_name(which_libbase(bmain, GS(ob_2_lib_1->id.name)), &ob_2_lib_1->id, nullptr);
  EXPECT_STREQ(BLK_id_name(ob_2_lib_1->id), "IDName.004");
}

}  // namespace blinder::bke::tests
