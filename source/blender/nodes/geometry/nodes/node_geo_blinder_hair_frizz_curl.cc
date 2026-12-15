/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "node_geometry_util.hh"

#include "BLD_math_base.hh"
#include "BLD_math_vector.hh"
#include "BLD_noise.hh"
#include "BLD_task.hh"

#include "BLK_curves.hh"

#include "node_geo_blinder_hair_common.hh"

#include <cmath>

namespace blinder::nodes::node_geo_blinder_hair_frizz_curl_cc {

using blinder_hair::SegmentLengths;
using blinder_hair::capture_segment_lengths;
using blinder_hair::curve_point_factor;
using blinder_hair::mix_seed;
using blinder_hair::rand01;
using blinder_hair::restore_stored_lengths;
using blinder_hair::safe_direction;
using blinder_hair::smoothstep01;

static constexpr float tau = 6.28318530717958647692f;

static void node_declare(NodeDeclarationBuilder &b)
{
  b.add_input<decl::Geometry>("Curves"_ustr)
      .supported_type(GeometryComponent::Type::Curve)
      .description("Hair curves to frizz and curl");
  b.add_output<decl::Geometry>("Curves"_ustr).propagate_all_geometry().align_with_previous();
  b.add_input<decl::Float>("Frizz Amplitude"_ustr)
      .default_value(0.01f)
      .min(0.0f)
      .subtype(PROP_DISTANCE)
      .description("Strength of the coherent frizz displacement");
  b.add_input<decl::Float>("Frizz Frequency"_ustr)
      .default_value(8.0f)
      .min(0.0f)
      .description("How many frizz ripples fit along a strand");
  b.add_input<decl::Float>("Frizz Root Fade"_ustr)
      .default_value(0.25f)
      .min(0.0f)
      .max(1.0f)
      .description("Distance along the strand before frizz reaches full strength");
  b.add_input<decl::Float>("Curl Amplitude"_ustr)
      .default_value(0.0f)
      .min(0.0f)
      .subtype(PROP_DISTANCE)
      .description("Radius of the helical curl. Zero disables curl");
  b.add_input<decl::Float>("Curl Turns"_ustr)
      .default_value(2.0f)
      .min(0.0f)
      .description("Number of helical turns from root to tip");
  b.add_input<decl::Float>("Curl Phase Jitter"_ustr)
      .default_value(1.0f)
      .min(0.0f)
      .max(1.0f)
      .description("Random per-strand phase, as a fraction of a full turn");
  b.add_input<decl::Bool>("Preserve Length"_ustr)
      .default_value(true)
      .description("Restore incoming segment lengths after displacement");
  b.add_input<decl::Int>("Seed"_ustr).default_value(0).description("Deterministic frizz and curl seed");
}

/** Cheap trilinear value noise in `[-1, 1]`, coherent in all three axes. */
static float value_noise(const float3 &p)
{
  const int x0 = int(math::floor(p.x));
  const int y0 = int(math::floor(p.y));
  const int z0 = int(math::floor(p.z));
  const float tx = smoothstep01(0.0f, 1.0f, p.x - float(x0));
  const float ty = smoothstep01(0.0f, 1.0f, p.y - float(y0));
  const float tz = smoothstep01(0.0f, 1.0f, p.z - float(z0));
  auto lattice = [](const int x, const int y, const int z) {
    const float hash = noise::hash_to_float(uint32_t(x), uint32_t(y), uint32_t(z));
    return hash * 2.0f - 1.0f;
  };
  const float c000 = lattice(x0, y0, z0);
  const float c100 = lattice(x0 + 1, y0, z0);
  const float c010 = lattice(x0, y0 + 1, z0);
  const float c110 = lattice(x0 + 1, y0 + 1, z0);
  const float c001 = lattice(x0, y0, z0 + 1);
  const float c101 = lattice(x0 + 1, y0, z0 + 1);
  const float c011 = lattice(x0, y0 + 1, z0 + 1);
  const float c111 = lattice(x0 + 1, y0 + 1, z0 + 1);
  const float c00 = math::interpolate(c000, c100, tx);
  const float c10 = math::interpolate(c010, c110, tx);
  const float c01 = math::interpolate(c001, c101, tx);
  const float c11 = math::interpolate(c011, c111, tx);
  const float c0 = math::interpolate(c00, c10, ty);
  const float c1 = math::interpolate(c01, c11, ty);
  return math::interpolate(c0, c1, tz);
}

static float3 frizz_vector(const float3 &p)
{
  return float3(value_noise(p),
                value_noise(p + float3(19.1f, 7.7f, 3.3f)),
                value_noise(p + float3(4.2f, 13.5f, 8.1f)));
}

static void transport_normal(const float3 &prev_tangent, const float3 &tangent, float3 &normal)
{
  const float3 axis = math::cross(prev_tangent, tangent);
  const float axis_sq = math::length_squared(axis);
  const float cos_theta = math::clamp(math::dot(prev_tangent, tangent), -1.0f, 1.0f);
  if (axis_sq > 1.0e-12f) {
    const float3 unit_axis = axis / math::sqrt(axis_sq);
    const float sin_theta = math::sqrt(math::max(0.0f, 1.0f - cos_theta * cos_theta));
    normal = normal * cos_theta + math::cross(unit_axis, normal) * sin_theta +
             unit_axis * math::dot(unit_axis, normal) * (1.0f - cos_theta);
  }
  normal -= tangent * math::dot(normal, tangent);
  normal = safe_direction(normal, safe_direction(math::cross(tangent, float3(0.0f, 0.0f, 1.0f)),
                                                 float3(1.0f, 0.0f, 0.0f)));
}

static void node_geo_exec(GeoNodeExecParams params)
{
  GeometrySet curves_geometry = params.extract_input<GeometrySet>("Curves"_ustr);
  const float frizz_amplitude = math::max(params.extract_input<float>("Frizz Amplitude"_ustr), 0.0f);
  const float frizz_frequency = math::max(params.extract_input<float>("Frizz Frequency"_ustr), 0.0f);
  const float frizz_root_fade = math::clamp(
      params.extract_input<float>("Frizz Root Fade"_ustr), 0.0f, 1.0f);
  const float curl_amplitude = math::max(params.extract_input<float>("Curl Amplitude"_ustr), 0.0f);
  const float curl_turns = math::max(params.extract_input<float>("Curl Turns"_ustr), 0.0f);
  const float curl_phase_jitter = math::clamp(
      params.extract_input<float>("Curl Phase Jitter"_ustr), 0.0f, 1.0f);
  const bool preserve_length = params.extract_input<bool>("Preserve Length"_ustr);
  const int seed = params.extract_input<int>("Seed"_ustr);

  Curves *curves_id = curves_geometry.get_curves_for_write();
  if (curves_id == nullptr || curves_id->geometry.curve_num == 0 ||
      (frizz_amplitude == 0.0f && curl_amplitude == 0.0f))
  {
    params.set_output("Curves"_ustr, std::move(curves_geometry));
    return;
  }
  bke::CurvesGeometry &curves = curves_id->geometry.wrap();
  const int curves_num = curves.curves_num();
  const OffsetIndices<int> points_by_curve = curves.points_by_curve();

  Array<int> curve_ids(curves_num);
  for (const int curve_i : IndexRange(curves_num)) {
    curve_ids[curve_i] = curve_i;
  }
  if (const bke::AttributeReader<int> curve_id_reader = curves.attributes().lookup<int>("curve_id"))
  {
    VArraySpan<int> curve_id_span(curve_id_reader.varray);
    if (curve_id_span.size() == curves_num) {
      curve_ids.as_mutable_span().copy_from(curve_id_span);
    }
  }

  VArraySpan<float> spline_factor_values;
  if (const bke::AttributeReader<float> factor_reader = curves.attributes().lookup<float>(
          "spline_factor"))
  {
    spline_factor_values = VArraySpan<float>(factor_reader.varray);
  }
  const Span<float> spline_factor = spline_factor_values;
  MutableSpan<float3> positions = curves.positions_for_write();
  const bool do_frizz = frizz_amplitude > 0.0f;
  const bool do_curl = curl_amplitude > 0.0f;

  threading::parallel_for(IndexRange(curves_num), 64, [&](const IndexRange range) {
    for (const int curve_i : range) {
      const IndexRange points = points_by_curve[curve_i];
      if (points.size() < 2) {
        continue;
      }
      MutableSpan<float3> curve_positions = positions.slice(points);
      SegmentLengths stored(points.size() - 1);
      if (preserve_length) {
        capture_segment_lengths(curve_positions, stored.lengths, 1.0f);
      }

      uint64_t state = mix_seed(seed, curve_ids[curve_i]);
      const float offset_x = rand01(state) * 64.0f;
      const float offset_y = rand01(state) * 64.0f;
      const float phase = rand01(state) * curl_phase_jitter * tau;

      float3 previous = curve_positions[0];
      float3 prev_tangent(0.0f, 0.0f, 1.0f);
      float3 normal(1.0f, 0.0f, 0.0f);
      bool has_frame = false;
      for (const int local_i : points.index_range().drop_front(1)) {
        const int global_i = points[local_i];
        const float3 current = curve_positions[local_i];
        const float3 tangent = safe_direction(current - previous, prev_tangent);
        if (!has_frame) {
          const float3 helper = math::abs(tangent.z) < 0.9f ? float3(0.0f, 0.0f, 1.0f) :
                                                              float3(1.0f, 0.0f, 0.0f);
          normal = safe_direction(math::cross(tangent, helper), float3(1.0f, 0.0f, 0.0f));
          has_frame = true;
        }
        else if (do_curl) {
          transport_normal(prev_tangent, tangent, normal);
        }
        const float t = curve_point_factor(local_i, points.size(), spline_factor, global_i);
        float3 displaced = current;
        if (do_frizz) {
          const float mask = (local_i == 0) ?
                                 0.0f :
                                 smoothstep01(0.0f, frizz_root_fade, t);
          const float3 sample(offset_x, offset_y, t * frizz_frequency);
          displaced += frizz_vector(sample) * (frizz_amplitude * mask);
        }
        if (do_curl) {
          const float3 binormal = math::cross(tangent, normal);
          const float theta = tau * curl_turns * t + phase;
          displaced += (normal * math::cos(theta) + binormal * math::sin(theta)) *
                       (curl_amplitude * t);
        }
        curve_positions[local_i] = displaced;
        previous = current;
        prev_tangent = tangent;
      }
      if (preserve_length) {
        restore_stored_lengths(curve_positions, stored.lengths);
      }
    }
  });

  curves.tag_positions_changed();
  params.set_output("Curves"_ustr, std::move(curves_geometry));
}

static void node_register()
{
  static bke::bNodeType ntype;

  geo_node_type_base(
      &ntype, "GeometryNodeBlinderHairFrizzCurl"_ustr, GEO_NODE_BLINDER_HAIR_FRIZZ_CURL);
  ntype.ui_name = "Blinder Hair Frizz Curl";
  ntype.ui_description = "Add coherent frizz and a helical curl while pinning roots";
  ntype.enum_name_legacy = "BLINDER_HAIR_FRIZZ_CURL";
  ntype.nclass = NODE_CLASS_GEOMETRY;
  ntype.geometry_node_execute = node_geo_exec;
  ntype.declare = node_declare;
  bke::node_register_type(ntype);
}
NOD_REGISTER_NODE(node_register)

}  // namespace blinder::nodes::node_geo_blinder_hair_frizz_curl_cc
