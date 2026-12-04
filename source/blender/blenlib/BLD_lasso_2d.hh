/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bli
 */

#include "BLD_math_vector_types.hh"
#include "BLD_span.hh"

namespace blinder {

struct rcti;

void BLD_lasso_boundbox(rcti *rect, Span<int2> mcoords);
bool BLD_lasso_is_point_inside(Span<int2> mcoords, int sx, int sy, int error_value);
/**
 * Edge version for lasso select. We assume bound-box check was done.
 */
bool BLD_lasso_is_edge_inside(Span<int2> mcoords, int x0, int y0, int x1, int y1, int error_value);

}  // namespace blinder
