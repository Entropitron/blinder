/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "node_geometry_util.hh"

#include "BLD_array.hh"
#include "BLD_kdtree_new.hh"
#include "BLD_math_base.hh"
#include "BLD_math_vector.hh"
#include "BLD_task.hh"
#include "BLD_vector.hh"

#include "BLK_curves.hh"

#include "node_geo_blinder_hair_common.hh"

#include <algorithm>
#include <cmath>

namespace blinder::nodes::node_geo_blinder_hair_clump_cc {

using blinder_hair::SegmentLengths;
using blinder_hair::capture_segment_lengths;
using blinder_hair::curve_point_factor;
using blinder_hair::mix_seed;
using blinder_hair::rand01;
using blinder_hair::restore_stored_lengths;
using blinder_hair::sample_polyline;

static void node_declare(NodeDeclarationBuilder &b)
{
  b.add_input<decl::Geometry>("Curves"_ustr)
      .supported_type(GeometryComponent::Type::Curve)
      .description("Hair curves to clump");
  b.add_output<decl::Geometry>("Curves"_ustr).propagate_all_geometry().align_with_previous();
  b.add_input<decl::Geometry>("Guide Curves"_ustr)
      .supported_type(GeometryComponent::Type::Curve)
      .description("Optional clump centers. Without guides, centers are picked from the hair");
  b.add_input<decl::Int>("Clump Count"_ustr)
      .default_value(64)
      .min(1)
      .description("Centers picked from the hair when no guides are connected");
  b.add_input<decl::Float>("Clump Strength"_ustr)
      .default_value(0.6f)
      .min(0.0f)
      .max(1.0f)
      .description("How far points move toward their clump center");
  b.add_input<decl::Float>("Clump Shape"_ustr)
      .default_value(0.0f)
      .min(-1.0f)
      .max(1.0f)
      .description("Negative clumps near the root, zero is linear, positive clumps at the tip");
  b.add_input<decl::Float>("Clump Noise"_ustr)
      .default_value(0.1f)
      .min(0.0f)
      .max(1.0f)
      .description("Per-strand random reduction of clump strength");
  b.add_input<decl::Bool>("Preserve Length"_ustr)
      .default_value(true)
      .description("Restore incoming segment lengths after clumping");
  b.add_input<decl::Int>("Seed"_ustr).default_value(0).description("Deterministic clump-noise seed");
}

struct ClumpCenter {
  int clump_id;
  int part_id;
  float3 root;
  Span<float3> points;
};

static void unique_sorted(const Span<int> values, Vector<int> &r_unique)
{
  r_unique.clear();
  if (values.is_empty()) {
    return;
  }
  Array<int> sorted(values);
  std::sort(sorted.data(), sorted.data() + sorted.size());
  r_unique.append(sorted[0]);
  for (const int index : sorted.index_range().drop_front(1)) {
    if (sorted[index] != r_unique.last()) {
      r_unique.append(sorted[index]);
    }
  }
}

static int part_slot(const Span<int> unique_parts, const int part_id)
{
  const int *found = std::lower_bound(unique_parts.begin(), unique_parts.end(), part_id);
  if (found == unique_parts.end() || *found != part_id) {
    return -1;
  }
  return int(found - unique_parts.begin());
}

static void add_hair_center(ClumpCenter &r_center,
                            const int clump_id,
                            const int part_id,
                            const int curve_index,
                            const Span<float3> original,
                            const OffsetIndices<int> points_by_curve)
{
  const IndexRange points = points_by_curve[curve_index];
  r_center.clump_id = clump_id;
  r_center.part_id = part_id;
  r_center.root = original[points.first()];
  r_center.points = original.slice(points);
}

static void node_geo_exec(GeoNodeExecParams params)
{
  GeometrySet curves_geometry = params.extract_input<GeometrySet>("Curves"_ustr);
  GeometrySet guide_geometry = params.extract_input<GeometrySet>("Guide Curves"_ustr);
  const int clump_count = math::max(params.extract_input<int>("Clump Count"_ustr), 1);
  const float clump_strength = math::clamp(
      params.extract_input<float>("Clump Strength"_ustr), 0.0f, 1.0f);
  const float clump_shape = math::clamp(params.extract_input<float>("Clump Shape"_ustr), -1.0f, 1.0f);
  const float clump_noise = math::clamp(params.extract_input<float>("Clump Noise"_ustr), 0.0f, 1.0f);
  const bool preserve_length = params.extract_input<bool>("Preserve Length"_ustr);
  const int seed = params.extract_input<int>("Seed"_ustr);

  Curves *curves_id = curves_geometry.get_curves_for_write();
  if (curves_id == nullptr || curves_id->geometry.curve_num == 0) {
    params.set_output("Curves"_ustr, std::move(curves_geometry));
    return;
  }
  bke::CurvesGeometry &curves = curves_id->geometry.wrap();
  const int curves_num = curves.curves_num();
  const OffsetIndices<int> points_by_curve = curves.points_by_curve();
  const Array<float3> original(curves.positions());

  Array<int> part_ids(curves_num, 0);
  if (const bke::AttributeReader<int> part_reader = curves.attributes().lookup<int>(
          "part_id", bke::AttrDomain::Curve))
  {
    VArraySpan<int> part_span(part_reader.varray);
    if (part_span.size() == curves_num) {
      part_ids.as_mutable_span().copy_from(part_span);
    }
  }

  Vector<int> unique_parts;
  unique_sorted(part_ids, unique_parts);
  if (unique_parts.is_empty()) {
    unique_parts.append(0);
  }
  Array<Vector<int>> curves_by_part(unique_parts.size());
  for (const int curve_i : IndexRange(curves_num)) {
    const IndexRange points = points_by_curve[curve_i];
    if (points.is_empty()) {
      continue;
    }
    const int slot = part_slot(unique_parts, part_ids[curve_i]);
    if (slot >= 0) {
      curves_by_part[slot].append(curve_i);
    }
  }

  const Curves *guide_curves_id = guide_geometry.get_curves();
  const bool use_guides = guide_curves_id != nullptr && guide_curves_id->geometry.curve_num > 0;
  Vector<ClumpCenter> centers;

  if (use_guides) {
    const bke::CurvesGeometry &guide_curves = guide_curves_id->geometry.wrap();
    const OffsetIndices<int> guide_points = guide_curves.points_by_curve();
    const Span<float3> guide_positions = guide_curves.positions();
    Array<int> guide_parts(guide_curves.curves_num(), 0);
    if (const bke::AttributeReader<int> guide_part = guide_curves.attributes().lookup<int>(
            "part_id", bke::AttrDomain::Curve))
    {
      VArraySpan<int> guide_part_span(guide_part.varray);
      if (guide_part_span.size() == guide_curves.curves_num()) {
        guide_parts.as_mutable_span().copy_from(guide_part_span);
      }
    }
    Array<Vector<int>> guides_by_part(unique_parts.size());
    for (const int guide_i : guide_curves.curves_range()) {
      if (guide_points[guide_i].is_empty()) {
        continue;
      }
      const int slot = part_slot(unique_parts, guide_parts[guide_i]);
      if (slot >= 0) {
        guides_by_part[slot].append(guide_i);
      }
    }
    for (const int slot : unique_parts.index_range()) {
      if (!guides_by_part[slot].is_empty()) {
        for (const int guide_i : guides_by_part[slot]) {
          const IndexRange points = guide_points[guide_i];
          ClumpCenter center;
          center.clump_id = centers.size();
          center.part_id = unique_parts[slot];
          center.root = guide_positions[points.first()];
          center.points = guide_positions.slice(points);
          centers.append(center);
        }
      }
      else if (!curves_by_part[slot].is_empty()) {
        ClumpCenter center;
        add_hair_center(center,
                        centers.size(),
                        unique_parts[slot],
                        curves_by_part[slot][0],
                        original,
                        points_by_curve);
        centers.append(center);
      }
    }
  }
  else {
    const int part_count = unique_parts.size();
    Array<int> counts(part_count, 0);
    int active_parts = 0;
    for (const int slot : unique_parts.index_range()) {
      if (!curves_by_part[slot].is_empty()) {
        counts[slot] = 1;
        active_parts++;
      }
    }
    const int target = math::max(clump_count, math::max(active_parts, 1));
    int remaining = target - active_parts;
    if (remaining > 0 && curves_num > 0) {
      Array<double> remainder(part_count, 0.0);
      int assigned = 0;
      for (const int slot : unique_parts.index_range()) {
        if (curves_by_part[slot].is_empty()) {
          continue;
        }
        const double exact = double(remaining) * double(curves_by_part[slot].size()) /
                             double(curves_num);
        const int extra = int(exact);
        counts[slot] += extra;
        assigned += extra;
        remainder[slot] = exact - double(extra);
      }
      int leftover = remaining - assigned;
      Vector<int> order;
      order.reserve(part_count);
      for (const int slot : unique_parts.index_range()) {
        if (!curves_by_part[slot].is_empty()) {
          order.append(slot);
        }
      }
      std::sort(order.begin(), order.end(), [&](const int a, const int b) {
        if (remainder[a] != remainder[b]) {
          return remainder[a] > remainder[b];
        }
        return unique_parts[a] < unique_parts[b];
      });
      for (const int slot : order) {
        if (leftover <= 0) {
          break;
        }
        counts[slot]++;
        leftover--;
      }
    }
    for (const int slot : unique_parts.index_range()) {
      const int available = curves_by_part[slot].size();
      const int picked = math::min(counts[slot], available);
      if (picked <= 0) {
        continue;
      }
      for (int center_i = 0; center_i < picked; center_i++) {
        const int curve_i = curves_by_part[slot][(center_i * available) / picked];
        ClumpCenter center;
        add_hair_center(
            center, centers.size(), unique_parts[slot], curve_i, original, points_by_curve);
        centers.append(center);
      }
    }
  }

  bke::MutableAttributeAccessor attributes = curves.attributes_for_write();
  bke::SpanAttributeWriter<int> clump_ids = attributes.lookup_or_add_for_write_only_span<int>(
      "clump_id", bke::AttrDomain::Curve);
  if (centers.is_empty()) {
    clump_ids.span.fill(-1);
    clump_ids.finish();
    params.set_output("Curves"_ustr, std::move(curves_geometry));
    return;
  }

  Array<float3> center_roots(centers.size());
  for (const int i : centers.index_range()) {
    center_roots[i] = centers[i].root;
  }
  const KDTreeNew<float3> center_tree(center_roots.as_span());

  VArraySpan<float> spline_factor_values;
  if (const bke::AttributeReader<float> factor_reader = curves.attributes().lookup<float>(
          "spline_factor"))
  {
    spline_factor_values = VArraySpan<float>(factor_reader.varray);
  }
  const Span<float> spline_factor = spline_factor_values;

  const float falloff_exponent = math::exp(clump_shape * 1.5f);
  MutableSpan<float3> positions = curves.positions_for_write();

  threading::parallel_for(IndexRange(curves_num), 128, [&](const IndexRange range) {
    for (const int curve_i : range) {
      const IndexRange points = points_by_curve[curve_i];
      if (points.is_empty()) {
        clump_ids.span[curve_i] = -1;
        continue;
      }
      const int part = part_ids[curve_i];
      const float3 root = original[points.first()];
      const int found = center_tree.find_nearest_filtered(
          root, [&](const int index) { return centers[index].part_id == part; });
      const int center_index = found >= 0 ? found : 0;
      const ClumpCenter &center = centers[center_index];
      clump_ids.span[curve_i] = center.clump_id;

      uint64_t state = mix_seed(seed, curve_i);
      const float noise = rand01(state);
      const float effective = math::clamp(clump_strength * (1.0f - clump_noise * noise),
                                          0.0f,
                                          1.0f);
      MutableSpan<float3> curve_positions = positions.slice(points);
      SegmentLengths stored(math::max(int(points.size()) - 1, 0));
      if (preserve_length) {
        capture_segment_lengths(curve_positions, stored.lengths, 1.0f);
      }
      for (const int local_i : points.index_range().drop_front(1)) {
        const int global_i = points[local_i];
        const float t = curve_point_factor(local_i, points.size(), spline_factor, global_i);
        const float falloff = math::clamp(math::pow(t, falloff_exponent) * effective, 0.0f, 1.0f);
        const float3 target = sample_polyline(center.points, t);
        curve_positions[local_i] = math::interpolate(curve_positions[local_i], target, falloff);
      }
      if (preserve_length) {
        restore_stored_lengths(curve_positions, stored.lengths);
      }
    }
  });

  clump_ids.finish();
  curves.tag_positions_changed();
  params.set_output("Curves"_ustr, std::move(curves_geometry));
}

static void node_register()
{
  static bke::bNodeType ntype;

  geo_node_type_base(&ntype, "GeometryNodeBlinderHairClump"_ustr, GEO_NODE_BLINDER_HAIR_CLUMP);
  ntype.ui_name = "Blinder Hair Clump";
  ntype.ui_description = "Pull strands toward part-aware clump centers";
  ntype.enum_name_legacy = "BLINDER_HAIR_CLUMP";
  ntype.nclass = NODE_CLASS_GEOMETRY;
  ntype.geometry_node_execute = node_geo_exec;
  ntype.declare = node_declare;
  bke::node_register_type(ntype);
}
NOD_REGISTER_NODE(node_register)

}  // namespace blinder::nodes::node_geo_blinder_hair_clump_cc
