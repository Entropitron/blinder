/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "BLK_action.hh"
#include "BLK_gtest_base.hh"
#include "BLK_idtype.hh"
#include "BLK_lib_id.hh"
#include "BLK_main.hh"
#include "BLK_object.hh"

#include "ANIM_action.hh"

#include "BLD_action_types.h"
#include "BLD_anim_types.h"

#include "BLI_vector.hh"

#include "CLG_log.h"

#include "testing/testing.h"

namespace blinder::bke::tests {

class AnimDataTest : public bke::BlenderGTestBase {};

TEST_F(AnimDataTest, BLK_fcurves_id_cb_test)
{
  Main *bmain = BLK_main_new();
  bAction *action = BLK_id_new<bAction>(bmain, "ACÄnimåtië");
  Object *cube = BLK_object_add_only_object(bmain, OB_EMPTY, "Küüübus");
  Object *suzanne = BLK_object_add_only_object(bmain, OB_EMPTY, "OBSuzanne");

  /* Create F-Curves for Cube. */
  ASSERT_TRUE(animrig::assign_action(action, cube->id));
  FCurve &fcurve_cube_loc1 = animrig::action_fcurve_ensure(
      bmain, *action, cube->id, {"location", 1});
  FCurve &fcurve_cube_scale2 = animrig::action_fcurve_ensure(
      bmain, *action, cube->id, {"scale", 2});

  /* Create F-Curves for Suzanne. */
  ASSERT_TRUE(animrig::assign_action(action, suzanne->id));
  FCurve &fcurve_suzanne_loc0 = animrig::action_fcurve_ensure(
      bmain, *action, suzanne->id, {"location", 0});
  FCurve &fcurve_suzanne_scale1 = animrig::action_fcurve_ensure(
      bmain, *action, suzanne->id, {"scale", 1});

  /* Test that BLK_fcurves_id_cb only reports F-Curves that are meant for that ID. */
  Set<ID *> reported_ids;
  Vector<FCurve *> reported_fcurves;
  const auto callback = [&](ID *id, FCurve *fcurve) {
    reported_ids.add(id);
    reported_fcurves.append(fcurve);
  };

  BLK_fcurves_id_cb(&cube->id, callback);
  EXPECT_EQ(1, reported_ids.size());
  EXPECT_EQ(2, reported_fcurves.size());
  EXPECT_EQ(&cube->id, *reported_ids.begin());
  EXPECT_EQ(&fcurve_cube_loc1, reported_fcurves[0]);
  EXPECT_EQ(&fcurve_cube_scale2, reported_fcurves[1]);

  /* Also test for Suzanne, as that's a different slot. The first slot could
   * have been covered by legacy-compatible code. */
  reported_ids.clear();
  reported_fcurves.clear();

  BLK_fcurves_id_cb(&suzanne->id, callback);
  EXPECT_EQ(1, reported_ids.size());
  EXPECT_EQ(2, reported_fcurves.size());
  EXPECT_EQ(&suzanne->id, *reported_ids.begin());
  EXPECT_EQ(&fcurve_suzanne_loc0, reported_fcurves[0]);
  EXPECT_EQ(&fcurve_suzanne_scale1, reported_fcurves[1]);

  BLK_main_free(bmain);
}

}  // namespace blinder::bke::tests
