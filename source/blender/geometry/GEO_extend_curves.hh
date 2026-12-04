/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 */

#pragma once

#include "BLD_node_types.h"

#include "BLK_curves.hh"

namespace blinder::geometry {

/*
 * Extend curves from their end-points, selectively allow curvature from the original curve to
 * influence extended segments.
 */
bke::CurvesGeometry extend_curves(bke::CurvesGeometry &src_curves,
                                  const IndexMask &selection,
                                  const VArray<float> &start_lengths,
                                  const VArray<float> &end_lengths,
                                  float overshoot_fac,
                                  bool follow_curvature,
                                  float point_density,
                                  float segment_influence,
                                  float max_angle,
                                  bool invert_curvature,
                                  GeometryNodeCurveSampleMode sample_mode,
                                  const bke::AttributeFilter &attribute_filter);

}  // namespace blinder::geometry
