/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 */

#include "BLD_virtual_array.hh"

#include <iostream>

namespace blinder {

void internal::print_mutable_varray_span_warning()
{
  std::cout << "Warning: Call `save()` to make sure that changes persist in all cases.\n";
}

}  // namespace blinder
