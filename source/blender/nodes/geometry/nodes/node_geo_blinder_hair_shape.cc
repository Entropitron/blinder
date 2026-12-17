/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "node_geometry_util.hh"

#include "BLD_kdopbvh.hh"
#include "BLD_math_base.hh"
#include "BLD_math_vector.hh"
#include "BLD_task.hh"

#include "BLK_bvhutils.hh"
#include "BLK_curves.hh"
#include "BLK_geometry_fields.hh"

#include "node_geo_blinder_hair_common.hh"

#include <cmath>
#include <limits>

namespace blinder::nodes::node_geo_blinder_hair_shape_cc {

using blinder_hair::SegmentLengths;
using blinder_hair::capture_segment_lengths;
using blinder_hair::curve_point_factor;
using blinder_hair::restore_stored_lengths;
using blinder_hair::safe_direction;

static void node_declare(NodeDeclarationBuilder &b)
{
  b.add_input<decl::Geometry>("Curves"_ustr)
      .supported_type(GeometryComponent::Type::Curve)
      .description("Hair curves to drape");
  b.add_output<decl::Geometry>("Curves"_ustr).propagate_all_geometry().align_with_previous();
  b.add_input<decl::Geometry>("Surface"_ustr)
      .supported_type(GeometryComponent::Type::Mesh)
      .description("Optional mesh that strands collide with");
  b.add_input<decl::Vector>("Gravity"_ustr)
      .default_value(float3(0.0f, 0.0f, -1.0f))
      .description("Gravity direction. Length is ignored");
  b.add_input<decl::Float>("Gravity Strength"_ustr)
      .default_value(0.5f)
      .description("How far the tip blends from the rest direction toward gravity");
  b.add_input<decl::Float>("Stiffness"_ustr)
      .default_value(0.35f)
      .min(0.0f)
      .max(1.0f)
      .description("Higher stiffness keeps the root lifted before the strand drapes");
  b.add_input<decl::Bool>("Surface Collision"_ustr)
      .default_value(true)
      .description("Push control points out of the surface");
  b.add_input<decl::Float>("Collision Offset"_ustr)
      .default_value(0.002f)
      .min(0.0f)
      .subtype(PROP_DISTANCE)
      .description("Distance to keep between a control point and the surface");
  b.add_input<decl::Float>("Root Radius"_ustr)
      .default_value(-1.0f)
      .description("Root radius. Negative keeps the existing radius");
  b.add_input<decl::Float>("Tip Radius"_ustr)
      .default_value(-1.0f)
      .description("Tip radius. Negative keeps the existing radius");
  b.add_input<decl::Float>("Taper Power"_ustr)
      .default_value(1.0f)
      .min(0.05f)
      .description("Exponent of the radius taper when both radii are non-negative");
  b.add_input<decl::Float>("Length Scale"_ustr)
      .default_value(1.0f)
      .evaluated_geometry_field({0})
      .description("Per-curve scale applied to segment lengths");
  b.add_input<decl::Int>("Seed"_ustr)
      .default_value(0)
      .description("Accepted so a grooming chain can share one seed. Drape does not use it");
}

static bool finite_v3(const float3 &value)
{
  return std::isfinite(value.x) && std::isfinite(value.y) && std::isfinite(value.z);
}

static float3 push_outside(const float3 &position,
                           bke::BVHTreeFromMesh &bvh,
                           const float collision_offset)
{
  if (bvh.tree == nullptr || !finite_v3(position)) {
    return finite_v3(position) ? position : float3(0.0f);
  }
  BVHTreeNearest nearest{};
  nearest.index = -1;
  nearest.dist_sq = std::numeric_limits<float>::max();
  BLD_bvhtree_find_nearest(
      bvh.tree, position, &nearest, bvh.nearest_callback, &bvh);
  if (nearest.index < 0) {
    return position;
  }
  const float3 nearest_pos{nearest.co[0], nearest.co[1], nearest.co[2]};
  if (!finite_v3(nearest_pos)) {
    return position;
  }
  float3 nearest_normal{nearest.no[0], nearest.no[1], nearest.no[2]};
  nearest_normal = safe_direction(nearest_normal, float3(0.0f, 0.0f, 1.0f));
  if (math::length_squared(nearest_normal) <= 1.0e-12f || !finite_v3(nearest_normal)) {
    return position;
  }
  const float signed_dist = math::dot(position - nearest_pos, nearest_normal);
  if (!(signed_dist < collision_offset)) {
    return position;
  }
  const float3 pushed = nearest_pos + nearest_normal * collision_offset;
  return finite_v3(pushed) ? pushed : position;
}

static void node_geo_exec(GeoNodeExecParams params)
{
  GeometrySet curves_geometry = params.extract_input<GeometrySet>("Curves"_ustr);
  GeometrySet surface_geometry = params.extract_input<GeometrySet>("Surface"_ustr);
  const float3 gravity = params.extract_input<float3>("Gravity"_ustr);
  const float gravity_strength = params.extract_input<float>("Gravity Strength"_ustr);
  const float stiffness = math::clamp(params.extract_input<float>("Stiffness"_ustr), 0.0f, 1.0f);
  const bool surface_collision = params.extract_input<bool>("Surface Collision"_ustr);
  const float collision_offset = math::max(params.extract_input<float>("Collision Offset"_ustr),
                                            0.0f);
  const float root_radius = params.extract_input<float>("Root Radius"_ustr);
  const float tip_radius = params.extract_input<float>("Tip Radius"_ustr);
  const float taper_power = math::max(params.extract_input<float>("Taper Power"_ustr), 0.05f);
  const Field<float> length_scale_field = params.extract_input<Field<float>>("Length Scale"_ustr);
  /* Drape is fully determined by the incoming curves. The seed is part of the shared chain. */
  (void)params.extract_input<int>("Seed"_ustr);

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
  evaluator.add(length_scale_field);
  evaluator.evaluate();
  const VArraySpan<float> length_scales(evaluator.get_evaluated<float>(0));

  VArraySpan<float> spline_factor_values;
  const bke::AttributeReader<float> factor_reader = curves.attributes().lookup<float>(
      "spline_factor");
  if (factor_reader) {
    spline_factor_values = VArraySpan<float>(factor_reader.varray);
  }
  const Span<float> spline_factor = spline_factor_values;

  const Mesh *surface_mesh = surface_geometry.get_mesh();
  const bool use_collision = surface_collision && surface_mesh != nullptr &&
                             surface_mesh->faces_num > 0;
  bke::BVHTreeFromMesh bvh{};
  if (use_collision) {
    bvh = surface_mesh->bvh_corner_tris();
  }
  const bool collide = use_collision && bvh.tree != nullptr;

  const float3 gravity_dir = safe_direction(gravity, float3(0.0f, 0.0f, -1.0f));
  const bool has_gravity = math::length_squared(gravity) > 1.0e-12f && gravity_strength != 0.0f;
  const float gravity_exponent = 1.0f + 3.0f * stiffness;
  const bool update_radius = root_radius >= 0.0f && tip_radius >= 0.0f;

  MutableSpan<float3> positions = curves.positions_for_write();
  MutableSpan<float> radii;
  if (update_radius) {
    radii = curves.radius_for_write();
  }

  threading::parallel_for(curves.curves_range(), 64, [&](const IndexRange range) {
    for (const int curve_i : range) {
      const IndexRange points = points_by_curve[curve_i];
      if (points.size() < 2) {
        continue;
      }
      const float length_scale = std::isfinite(length_scales[curve_i]) ?
                                     math::max(length_scales[curve_i], 0.0f) :
                                     0.0f;
      MutableSpan<float3> curve_positions = positions.slice(points);
      SegmentLengths stored(points.size() - 1);
      capture_segment_lengths(curve_positions, stored.lengths, length_scale);

      float3 previous_original = curve_positions[0];
      for (const int local_i : points.index_range().drop_front(1)) {
        const int global_i = points[local_i];
        const float3 current_original = curve_positions[local_i];
        const float t = curve_point_factor(local_i, points.size(), spline_factor, global_i);
        const float influence = has_gravity ?
                                    math::clamp(math::pow(t, gravity_exponent) * gravity_strength,
                                                0.0f,
                                                1.0f) :
                                    0.0f;
        const float3 rest_dir = safe_direction(current_original - previous_original,
                                               gravity_dir);
        const float3 direction = safe_direction(
            math::interpolate(rest_dir, gravity_dir, influence), rest_dir);
        const float segment_length = stored.lengths[local_i - 1];
        curve_positions[local_i] = curve_positions[local_i - 1] + direction * segment_length;
        previous_original = current_original;
      }

      if (collide) {
        for (const int local_i : points.index_range().drop_front(1)) {
          curve_positions[local_i] = push_outside(
              curve_positions[local_i], bvh, collision_offset);
        }
        restore_stored_lengths(curve_positions, stored.lengths);
      }

      if (update_radius) {
        for (const int local_i : points.index_range()) {
          const int global_i = points[local_i];
          const float t = curve_point_factor(local_i, points.size(), spline_factor, global_i);
          const float taper = math::pow(t, taper_power);
          radii[global_i] = root_radius + (tip_radius - root_radius) * taper;
        }
      }
    }
  });

  curves.tag_positions_changed();
  if (update_radius) {
    curves.tag_radii_changed();
  }
  params.set_output("Curves"_ustr, std::move(curves_geometry));
}

static void node_register()
{
  static bke::bNodeType ntype;

  geo_node_type_base(&ntype, "GeometryNodeBlinderHairShape"_ustr, GEO_NODE_BLINDER_HAIR_SHAPE);
  ntype.ui_name = "Blinder Hair Shape";
  ntype.ui_description = "Drape hair under gravity and keep it outside a surface";
  ntype.enum_name_legacy = "BLINDER_HAIR_SHAPE";
  ntype.nclass = NODE_CLASS_GEOMETRY;
  ntype.geometry_node_execute = node_geo_exec;
  ntype.declare = node_declare;
  bke::node_register_type(ntype);
}
NOD_REGISTER_NODE(node_register)

}  // namespace blinder::nodes::node_geo_blinder_hair_shape_cc
