/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 *
 * Helper functions for BLD_assert.hh header.
 */

#include "BLD_assert.hh" /* Own include. */

#ifndef NDEBUG
#  include "BLD_system.hh"
#endif

#include <cstdio>
#include <cstdlib>

void _BLD_assert_print_pos(const char *file, const int line, const char *function, const char *id)
{
  fprintf(stderr, "BLD_assert failed: %s:%d, %s(), at \'%s\'\n", file, line, function, id);
}

void _BLD_assert_print_extra(const char *str)
{
  fprintf(stderr, "  %s\n", str);
}

void _BLD_assert_unreachable_print(const char *file, const int line, const char *function)
{
  fprintf(stderr, "Code marked as unreachable has been executed. Please report this as a bug.\n");
  fprintf(stderr, "Error found at %s:%d in %s.\n", file, line, function);
}

void _BLD_assert_print_backtrace()
{
#ifndef NDEBUG
  blinder::BLD_system_backtrace(stderr);
#endif
}

void _BLD_assert_abort()
{
  /* Wrap to remove `noreturn` attribute since this suppresses missing return statements,
   * allowing changes to debug builds to accidentally to break release builds.
   *
   * For example `BLD_assert_unreachable();` at the end of a function that returns a value,
   * will hide that it's missing a return. */

  abort();
}
