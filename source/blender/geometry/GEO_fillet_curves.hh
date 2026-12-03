/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 */

#pragma once

#include "BLI_index_mask.hh"

#include "BLK_curves.hh"

namespace blinder::geometry {

bke::CurvesGeometry fillet_curves_poly(const bke::CurvesGeometry &src_curves,
                                       const IndexMask &curve_selection,
                                       const VArray<float> &radius,
                                       const VArray<int> &counts,
                                       bool limit_radius,
                                       const bke::AttributeFilter &attribute_filter);

bke::CurvesGeometry fillet_curves_bezier(const bke::CurvesGeometry &src_curves,
                                         const IndexMask &curve_selection,
                                         const VArray<float> &radius,
                                         bool limit_radius,
                                         const bke::AttributeFilter &attribute_filter);

}  // namespace blinder::geometry
