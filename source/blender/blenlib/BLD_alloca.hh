/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bli
 *
 * Defines alloca and utility macro BLD_array_alloca
 */

/* BLD_array_alloca / alloca */

#include <cstdlib>
#include <type_traits> /* IWYU pragma: keep */

#define BLD_array_alloca(arr, realsize) \
  (std::remove_reference_t<decltype(arr)>)alloca(sizeof(*arr) * (realsize))
