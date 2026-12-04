/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

#include "testing/testing.h"

#include "BLD_build_config.hh"
#include "BLD_endian_defines.hh"

namespace blinder::tests {

/* Some basic tests to ensure simple code compiles, and that there are no obvious mistakes in the
 * build_config implementation. */
TEST(BLD_build_config, Basic)
{
  static_assert(ARCH_CPU_31_BITS || ARCH_CPU_32_BITS || ARCH_CPU_64_BITS || ARCH_CPU_128_BITS);
}

TEST(BLD_build_config, Endian)
{
  /* TODO: This could become more comprehensive test when C++20 is available: we can check that
   * std::endian::native is aligned with the compile-time defines. */
  static_assert(ARCH_CPU_LITTLE_ENDIAN || ARCH_CPU_BIG_ENDIAN);

  /* Verify the build_config is aligned with the CMake configuration. */
#if defined(__BIG_ENDIAN__)
  static_assert(ARCH_CPU_BIG_ENDIAN);
  static_assert(!ARCH_CPU_LITTLE_ENDIAN);
  /* Blender does not build on big endian systems. */
  static_assert(0);
#endif
#if defined(__LITTLE_ENDIAN__)
  static_assert(!ARCH_CPU_BIG_ENDIAN);
  static_assert(ARCH_CPU_LITTLE_ENDIAN);
#endif
}

}  // namespace blinder::tests
