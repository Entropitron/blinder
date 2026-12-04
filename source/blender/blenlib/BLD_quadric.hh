/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bli
 */

#include <stdbool.h>

namespace blinder {

struct Quadric {
  double a2, ab, ac, ad, b2, bc, bd, c2, cd, d2;
};

/* Conversion. */

void BLD_quadric_from_plane(Quadric *q, const double v[4]);
void BLD_quadric_to_vector_v3(const Quadric *q, double v[3]);

void BLD_quadric_clear(Quadric *q);

/* Math operations. */

void BLD_quadric_add_qu_qu(Quadric *a, const Quadric *b);
void BLD_quadric_add_qu_ququ(Quadric *r, const Quadric *a, const Quadric *b);
void BLD_quadric_mul(Quadric *a, double scalar);

/* Solve. */

double BLD_quadric_evaluate(const Quadric *q, const double v[3]);
bool BLD_quadric_optimize(const Quadric *q, double v[3], double epsilon);

}  // namespace blinder
