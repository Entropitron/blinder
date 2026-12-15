/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "node_geometry_util.hh"

#include "BLD_math_base.hh"
#include "BLD_math_vector.hh"
#include "BLD_task.hh"

#include "BLK_curves.hh"
#include "BLK_geometry_fields.hh"

#include "node_geo_blinder_hair_common.hh"

#include <cmath>

namespace blinder::nodes::node_geo_blinder_hair_part_cc {

using blinder_hair::SegmentLengths;
using blinder_hair::capture_segment_lengths;
using blinder_hair::curve_point_factor;
using blinder_hair::restore_stored_lengths;
using blinder_hair::safe_direction;

static void node_declare(NodeDeclarationBuilder &b)
{
  b.add_input<decl::Geometry>("Curves"_ustr)
      .supported_type(GeometryComponent::Type::Curve)
      .description("Hair curves to split into parts");
  b.add_output<decl::Geometry>("Curves"_ustr).propagate_all_geometry().align_with_previous();
  b.add_input<decl::Vector>("Parting Plane Point"_ustr)
      .default_value(float3(0.0f))
      .subtype(PROP_TRANSLATION)
      .description("Point on the parting plane");
  b.add_input<decl::Vector>("Parting Plane Normal"_ustr)
      .default_value(float3(1.0f, 0.0f, 0.0f))
      .description("Parting plane normal. The positive side is part 1");
  b.add_input<decl::Int>("Parting ID"_ustr)
      .default_value(-1)
      .evaluated_geometry_field({0})
      .description("Explicit part id. Negative values fall back to the parting plane");
  b.add_input<decl::Float>("Push Strength"_ustr)
      .default_value(0.0f)
      .min(0.0f)
      .subtype(PROP_DISTANCE)
      .description("How far strands near the plane are pushed apart");
  b.add_input<decl::Float>("Push Width"_ustr)
      .default_value(0.05f)
      .min(0.001f)
      .subtype(PROP_DISTANCE)
      .description("Distance from the plane that still receives a push");
}

static void node_geo_exec(GeoNodeExecParams params)
{
  GeometrySet curves_geometry = params.extract_input<GeometrySet>("Curves"_ustr);
  const float3 plane_point = params.extract_input<float3>("Parting Plane Point"_ustr);
  const float3 plane_normal = params.extract_input<float3>("Parting Plane Normal"_ustr);
  const Field<int> parting_field = params.extract_input<Field<int>>("Parting ID"_ustr);
  const float push_strength = math::max(params.extract_input<float>("Push Strength"_ustr), 0.0f);
  const float push_width = math::max(params.extract_input<float>("Push Width"_ustr), 0.001f);

  Curves *curves_id = curves_geometry.get_curves_for_write();
  if (curves_id == nullptr || curves_id->geometry.curve_num == 0) {
    params.set_output("Curves"_ustr, std::move(curves_geometry));
    return;
  }
  bke::CurvesGeometry &curves = curves_id->geometry.wrap();
  const int curves_num = curves.curves_num();
  const OffsetIndices<int> points_by_curve = curves.points_by_curve();

  const bke::CurvesFieldContext field_context{*curves_id, bke::AttrDomain::Curve};
  fn::FieldEvaluator evaluator{field_context, curves_num};
  evaluator.add(parting_field);
  evaluator.evaluate();
  const VArraySpan<int> parting_ids(evaluator.get_evaluated<int>(0));

  VArraySpan<float> spline_factor_values;
  if (const bke::AttributeReader<float> factor_reader = curves.attributes().lookup<float>(
          "spline_factor"))
  {
    spline_factor_values = VArraySpan<float>(factor_reader.varray);
  }
  const Span<float> spline_factor = spline_factor_values;

  const float normal_sq = math::length_squared(plane_normal);
  const bool has_plane = normal_sq > 1.0e-12f && std::isfinite(normal_sq);
  const float3 plane_dir = has_plane ? plane_normal / math::sqrt(normal_sq) :
                                       float3(1.0f, 0.0f, 0.0f);
  const bool do_push = push_strength > 0.0f && has_plane;

  bke::SpanAttributeWriter<int> part_ids =
      curves.attributes_for_write().lookup_or_add_for_write_only_span<int>("part_id",
                                                                           bke::AttrDomain::Curve);
  MutableSpan<float3> positions = curves.positions_for_write();

  threading::parallel_for(IndexRange(curves_num), 256, [&](const IndexRange range) {
    for (const int curve_i : range) {
      const IndexRange points = points_by_curve[curve_i];
      if (points.is_empty()) {
        part_ids.span[curve_i] = 0;
        continue;
      }
      const float3 root = positions[points.first()];
      const float side = has_plane ? math::dot(root - plane_point, plane_dir) : 0.0f;
      const int explicit_id = parting_ids[curve_i];
      const int part_id = explicit_id >= 0 ? explicit_id : (side >= 0.0f ? 1 : 0);
      part_ids.span[curve_i] = part_id;

      if (!do_push) {
        continue;
      }
      const float sign = side >= 0.0f ? 1.0f : -1.0f;
      const float distance = math::abs(side);
      float proximity = 1.0f - math::clamp(distance / push_width, 0.0f, 1.0f);
      proximity = proximity * proximity * (3.0f - 2.0f * proximity);
      if (proximity <= 0.0f) {
        continue;
      }
      MutableSpan<float3> curve_positions = positions.slice(points);
      SegmentLengths stored(points.size() - 1);
      capture_segment_lengths(curve_positions, stored.lengths, 1.0f);
      const float3 push = plane_dir * (sign * push_strength * proximity);
      for (const int local_i : points.index_range().drop_front(1)) {
        const int global_i = points[local_i];
        const float t = curve_point_factor(local_i, points.size(), spline_factor, global_i);
        curve_positions[local_i] += push * t;
      }
      restore_stored_lengths(curve_positions, stored.lengths);
    }
  });

  part_ids.finish();
  if (do_push) {
    curves.tag_positions_changed();
  }
  params.set_output("Curves"_ustr, std::move(curves_geometry));
}

static void node_register()
{
  static bke::bNodeType ntype;

  geo_node_type_base(&ntype, "GeometryNodeBlinderHairPart"_ustr, GEO_NODE_BLINDER_HAIR_PART);
  ntype.ui_name = "Blinder Hair Part";
  ntype.ui_description = "Write a part id and optionally push strands off the parting plane";
  ntype.enum_name_legacy = "BLINDER_HAIR_PART";
  ntype.nclass = NODE_CLASS_GEOMETRY;
  ntype.geometry_node_execute = node_geo_exec;
  ntype.declare = node_declare;
  bke::node_register_type(ntype);
}
NOD_REGISTER_NODE(node_register)

}  // namespace blinder::nodes::node_geo_blinder_hair_part_cc
