/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: Apache-2.0 */

/** \file
 * \ingroup bli
 */

#include "BLD_math_base.hh"
#include "BLD_math_base_c.hh"
#include "BLD_math_vector.hh"
#include "BLD_radial_tiling.hh" /* Own include (forward declare). */

namespace blinder {

/* Define macro flags for code adaption. */
#define ADAPT_TO_GEOMETRY_NODES

/* The rounded polygon calculation functions are defined in radial_tiling_shared.hh. */
#include "radial_tiling_shared.hh"

/* Undefine macro flags used for code adaption. */
#undef ADAPT_TO_GEOMETRY_NODES

}  // namespace blinder
