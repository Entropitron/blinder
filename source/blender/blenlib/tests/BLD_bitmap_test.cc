/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "BLD_bitmap.hh"
#include "testing/testing.h"

namespace blinder::tests {

TEST(bitmap, empty_is_all_unset)
{
  BLD_BITMAP_DECLARE(bitmap, 10);
  for (int i = 0; i < 10; ++i) {
    EXPECT_FALSE(BLD_BITMAP_TEST_BOOL(bitmap, i));
  }
}

TEST(bitmap, find_first_unset_empty)
{
  BLD_BITMAP_DECLARE(bitmap, 10);
  EXPECT_EQ(0, BLD_bitmap_find_first_unset(bitmap, 10));
}

TEST(bitmap, find_first_unset_full)
{
  BLD_BITMAP_DECLARE(bitmap, 10);
  BLD_bitmap_flip_all(bitmap, 10);
  EXPECT_EQ(-1, BLD_bitmap_find_first_unset(bitmap, 10));
}

TEST(bitmap, find_first_unset_middle)
{
  BLD_BITMAP_DECLARE(bitmap, 100);
  BLD_bitmap_flip_all(bitmap, 100);
  /* Turn some bits off */
  BLD_BITMAP_DISABLE(bitmap, 53);
  BLD_BITMAP_DISABLE(bitmap, 81);
  BLD_BITMAP_DISABLE(bitmap, 85);
  BLD_BITMAP_DISABLE(bitmap, 86);

  /* Find lowest unset bit, and set it. */
  EXPECT_EQ(53, BLD_bitmap_find_first_unset(bitmap, 100));
  BLD_BITMAP_ENABLE(bitmap, 53);
  /* Now should find the next lowest bit. */
  EXPECT_EQ(81, BLD_bitmap_find_first_unset(bitmap, 100));
}

}  // namespace blinder::tests
