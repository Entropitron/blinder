/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "BLD_utildefines.hh"

#include "testing/testing.h"

namespace blinder::tests {

TEST(BLD_utildefines, ARRAY_SIZE)
{
  {
    int bounded_char[5];
    static_assert(ARRAY_SIZE(bounded_char) == 5);
  }

  {
    int *bounded_char[5];
    static_assert(ARRAY_SIZE(bounded_char) == 5);
  }
}

TEST(BLD_utildefines, BOUNDED_ARRAY_TYPE_SIZE)
{
  {
    int bounded_char[5];
    static_assert(BOUNDED_ARRAY_TYPE_SIZE<decltype(bounded_char)>() == 5);
  }

  {
    int *bounded_char[5];
    static_assert(BOUNDED_ARRAY_TYPE_SIZE<decltype(bounded_char)>() == 5);
  }

  {
    struct MyType {
      int array[12];
    };

    static_assert(BOUNDED_ARRAY_TYPE_SIZE<decltype(MyType::array)>() == 12);
  }
}

}  // namespace blinder::tests
