/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "BLD_tempfile.hh"

#include "BLD_fileops.hh"
#include "BLD_path_utils.hh"

#include "testing/testing.h"

namespace blinder::tests {

TEST(BLD_tempfile, BLD_temp_directory_path_get)
{
  char temp_dir[FILE_MAX];
  BLD_temp_directory_path_get(temp_dir, sizeof(temp_dir));

  ASSERT_STRNE(temp_dir, "");

  EXPECT_EQ(temp_dir[strlen(temp_dir) - 1], SEP);

  EXPECT_TRUE(BLD_exists(temp_dir));
  EXPECT_TRUE(BLD_is_dir(temp_dir));

  EXPECT_TRUE(BLD_path_is_abs_from_cwd(temp_dir));
}

}  // namespace blinder::tests
