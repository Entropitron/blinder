/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup nodes
 */

#pragma once

#include "BLD_implicit_sharing_ptr.hh"

namespace blinder::nodes {

class Closure;
using ClosurePtr = ImplicitSharingPtr<Closure>;

}  // namespace blinder::nodes
