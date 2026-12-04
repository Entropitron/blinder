/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup geo
 */

#pragma once

#include <optional>

#include "BLD_array.hh"
#include "BLD_index_mask.hh"
#include "BLD_multi_value_map.hh"
#include "BLD_span.hh"
#include "BLD_virtual_array.hh"

#include "BLK_attribute.hh"
#include "BLK_curves.hh"
#include "BLK_geometry_set.hh"

namespace blinder::geometry {

const MultiValueMap<bke::GeometryComponent::Type, bke::AttrDomain> &
components_supported_reordering();

Mesh *reorder_mesh(const Mesh &src_mesh,
                   Span<int> old_by_new_map,
                   bke::AttrDomain domain,
                   const bke::AttributeFilter &attribute_filter);

PointCloud *reorder_points(const PointCloud &src_pointcloud,
                           Span<int> old_by_new_map,
                           const bke::AttributeFilter &attribute_filter);

bke::CurvesGeometry reorder_curves_geometry(const bke::CurvesGeometry &src_curves,
                                            Span<int> old_by_new_map,
                                            const bke::AttributeFilter &attribute_filter);

Curves *reorder_curves(const Curves &src_curves,
                       Span<int> old_by_new_map,
                       const bke::AttributeFilter &attribute_filter);

bke::Instances *reorder_instaces(const bke::Instances &src_instances,
                                 Span<int> old_by_new_map,
                                 const bke::AttributeFilter &attribute_filter);

bke::GeometryComponentPtr reordered_component(const bke::GeometryComponent &src_component,
                                              Span<int> old_by_new_map,
                                              bke::AttrDomain domain,
                                              const bke::AttributeFilter &attribute_filter);

std::optional<Array<int>> sort_indices_by_weights(int domain_size,
                                                  const IndexMask &mask,
                                                  const VArray<int> &group_id,
                                                  const VArray<float> &weight);

};  // namespace blinder::geometry
