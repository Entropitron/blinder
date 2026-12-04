/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bli
 *
 * Defines:
 * - #BLD_assert
 * - #BLD_STATIC_ASSERT
 * - #BLD_STATIC_ASSERT_ALIGN
 */

#include <stddef.h>

/* Utility functions. */

void _BLD_assert_print_pos(const char *file, int line, const char *function, const char *id);
void _BLD_assert_print_extra(const char *str);
void _BLD_assert_print_backtrace();
void _BLD_assert_abort();
void _BLD_assert_unreachable_print(const char *file, int line, const char *function);

#ifdef _MSC_VER
#  include <crtdbg.h> /* for _STATIC_ASSERT */
#endif

#ifndef NDEBUG
/* _BLD_ASSERT_PRINT_POS */
#  if defined(__GNUC__)
#    define _BLD_ASSERT_PRINT_POS(a) \
      _BLD_assert_print_pos( \
          __FILE__, __LINE__, __func__, #a)  // NOLINT(bugprone-lambda-function-name)
#  elif defined(_MSC_VER)
#    define _BLD_ASSERT_PRINT_POS(a) _BLD_assert_print_pos(__FILE__, __LINE__, __func__, #a)
#  else
#    define _BLD_ASSERT_PRINT_POS(a) _BLD_assert_print_pos(__FILE__, __LINE__, "<?>", #a)
#  endif
/* _BLD_ASSERT_ABORT */
#  ifdef WITH_ASSERT_ABORT
#    define _BLD_ASSERT_ABORT _BLD_assert_abort
#  else
#    define _BLD_ASSERT_ABORT() (void)0
#  endif
/* BLD_assert */
#  define BLD_assert(a) \
    (void)((!(a)) ? ((_BLD_assert_print_backtrace(), \
                      _BLD_ASSERT_PRINT_POS(a), \
                      _BLD_ASSERT_ABORT(), \
                      NULL)) : \
                    NULL)
/** A version of #BLD_assert() to pass an additional message to be printed on failure. */
#  define BLD_assert_msg(a, msg) \
    (void)((!(a)) ? ((_BLD_assert_print_backtrace(), \
                      _BLD_ASSERT_PRINT_POS(a), \
                      _BLD_assert_print_extra(msg), \
                      _BLD_ASSERT_ABORT(), \
                      NULL)) : \
                    NULL)
#else
#  define BLD_assert(a) ((void)0)
#  define BLD_assert_msg(a, msg) ((void)0)
#endif

/* C++11 */
#define BLD_STATIC_ASSERT(a, msg) static_assert(a, msg);

#define BLD_STATIC_ASSERT_ALIGN(st, align) \
  BLD_STATIC_ASSERT((sizeof(st) % (align) == 0), "Structure must be strictly aligned")

/**
 * Indicates that this line of code should never be executed. If it is reached, it will abort in
 * debug builds and print an error in release builds.
 */
#define BLD_assert_unreachable() \
  { \
    _BLD_assert_unreachable_print(__FILE__, __LINE__, __func__); \
    BLD_assert_msg(0, "This line of code is marked to be unreachable."); \
  } \
  ((void)0)

/**
 * Indicates that this line should never be reached, even at compile-time. Just doing
 * `static_assert(false)` doesn't work in C++20 for this use-case. BLD_assert_unreachable is
 * similar but does not catch issues at compile-time.
 */
#define BLD_assert_unreachable_static() \
  static_assert([]<bool flag = false>() { return flag; }(), \
                "Unreachable code path reached at compile-time!")

template<class T> inline constexpr bool _bli_always_false = false;

/**
 * Like #BLD_assert_unreachable_static but allows passing in a type. This results in a more useful
 * error message containing the type name.
 */
#define BLD_assert_unreachable_static_t(T) \
  static_assert(_bli_always_false<T>, "Unreachable code path reached at compile-time!")
