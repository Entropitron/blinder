/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "node_geometry_util.hh"

#include "BLD_math_base.hh"
#include "BLD_math_vector.hh"
#include "BLD_task.hh"
#include "BLD_vector.hh"

#include "BLK_curves.hh"
#include "BLK_geometry_fields.hh"
#include "BLK_mesh.hh"

#include "node_geo_blinder_hair_common.hh"

#include <algorithm>
#include <cmath>

namespace blinder::nodes::node_geo_blinder_hair_generate_cc {

/* Above this, generating strands and shading them with a material crashes Cycles.
 * The socket can store a larger request so the node can report it instead of
 * quietly emitting this many strands. */
constexpr int HAIR_STRAND_LIMIT = 500000;

using blinder_hair::mix_seed;
using blinder_hair::rand01;
using blinder_hair::rand01_double;
using blinder_hair::safe_direction;

static void node_declare(NodeDeclarationBuilder &b)
{
  b.add_input<decl::Geometry>("Mesh"_ustr)
      .supported_type(GeometryComponent::Type::Mesh)
      .description("Surface to scatter hair roots on");
  b.add_input<decl::Int>("Count"_ustr)
      .default_value(1000)
      .min(0)
      .max(1000000000)
      .description("Number of strands. More than 500000 is an error and produces no curves");
  b.add_input<decl::Int>("Points Per Strand"_ustr)
      .default_value(8)
      .min(2)
      .max(64)
      .description("Control points on each strand, including the root");
  b.add_input<decl::Float>("Length"_ustr)
      .default_value(0.1f)
      .min(0.0f)
      .subtype(PROP_DISTANCE)
      .description("Base strand length before jitter and the length-scale field");
  b.add_input<decl::Float>("Length Jitter"_ustr)
      .default_value(0.15f)
      .min(0.0f)
      .max(1.0f)
      .description("Random length variation, as a fraction of the base length");
  b.add_input<decl::Float>("Root Radius"_ustr)
      .default_value(0.002f)
      .min(0.0f)
      .subtype(PROP_DISTANCE)
      .description("Radius at the root");
  b.add_input<decl::Float>("Tip Radius"_ustr)
      .default_value(0.0003f)
      .min(0.0f)
      .subtype(PROP_DISTANCE)
      .description("Radius at the tip");
  b.add_input<decl::Float>("Taper Power"_ustr)
      .default_value(1.0f)
      .min(0.05f)
      .description("Exponent of the radius taper along the strand");
  b.add_input<decl::Float>("Density"_ustr)
      .default_value(1.0f)
      .evaluated_geometry_field({0})
      .description("Area weight evaluated on mesh corners, faces, or points");
  b.add_input<decl::Float>("Length Scale"_ustr)
      .default_value(1.0f)
      .evaluated_geometry_field({0})
      .description("Per-root length multiplier evaluated on the mesh");
  b.add_input<decl::Vector>("Direction"_ustr)
      .default_value(float3(0.0f))
      .evaluated_geometry_field({0})
      .description("Surface tangent that replaces the face normal where the vector is non-zero");
  b.add_input<decl::String>("UV Map"_ustr)
      .default_value("")
      .description("UV map sampled at the root. Empty uses the active UV map");
  b.add_input<decl::Int>("Curve Type"_ustr)
      .default_value(0)
      .min(0)
      .max(1)
      .description("0 is Catmull Rom, 1 is poly");
  b.add_input<decl::Int>("Seed"_ustr).default_value(0).description("Deterministic scatter seed");
  b.add_output<decl::Geometry>("Curves"_ustr);
}

struct ScatterTriangle {
  float3 p0, p1, p2;
  float3 n0, n1, n2;
  float3 face_n;
  float2 uv0, uv1, uv2;
  float length0, length1, length2;
  float3 dir0, dir1, dir2;
};

static float sanitize_non_negative(const float value, const float fallback)
{
  if (!std::isfinite(value)) {
    return fallback;
  }
  return math::max(value, 0.0f);
}

static float3 finite_direction(const float3 &value)
{
  if (!std::isfinite(value.x) || !std::isfinite(value.y) || !std::isfinite(value.z)) {
    return float3(0.0f);
  }
  return value;
}

static Curves *generate_hair(const Mesh &mesh,
                             const int count,
                             const int points_per_strand,
                             const float length,
                             const float length_jitter,
                             const float root_radius,
                             const float tip_radius,
                             const float taper_power,
                             const Field<float> &density_field,
                             const Field<float> &length_scale_field,
                             const Field<float3> &direction_field,
                             const StringRef uv_name,
                             const CurveType curve_type,
                             const int seed)
{
  const Span<float3> positions = mesh.vert_positions();
  const Span<int> corner_verts = mesh.corner_verts();
  const Span<int3> corner_tris = mesh.corner_tris();
  const Span<int> corner_tri_faces = mesh.corner_tri_faces();
  const Span<float3> vert_normals = mesh.vert_normals();
  const Span<float3> face_normals = mesh.face_normals();

  const bke::MeshFieldContext field_context{mesh, bke::AttrDomain::Corner};
  fn::FieldEvaluator evaluator{field_context, mesh.corners_num};
  evaluator.add(density_field);
  evaluator.add(length_scale_field);
  evaluator.add(direction_field);
  evaluator.evaluate();
  const VArraySpan<float> density_values(evaluator.get_evaluated<float>(0));
  const VArraySpan<float> length_scale_values(evaluator.get_evaluated<float>(1));
  const VArraySpan<float3> direction_values(evaluator.get_evaluated<float3>(2));

  VArraySpan<float2> uv_values;
  bke::AttributeReader<float2> uv_reader;
  if (!uv_name.is_empty()) {
    uv_reader = mesh.attributes().lookup<float2>(uv_name, bke::AttrDomain::Corner);
    if (uv_reader) {
      uv_values = VArraySpan<float2>(uv_reader.varray);
    }
  }
  const bool has_uv = !uv_values.is_empty();

  Vector<ScatterTriangle> triangles;
  Vector<double> prefix;
  triangles.reserve(corner_tris.size());
  prefix.reserve(corner_tris.size());
  double total_weight = 0.0;

  for (const int tri_i : corner_tris.index_range()) {
    const int3 &tri = corner_tris[tri_i];
    const int c0 = tri[0];
    const int c1 = tri[1];
    const int c2 = tri[2];
    const int v0 = corner_verts[c0];
    const int v1 = corner_verts[c1];
    const int v2 = corner_verts[c2];
    const float3 p0 = positions[v0];
    const float3 p1 = positions[v1];
    const float3 p2 = positions[v2];
    const float area = math::length(math::cross(p1 - p0, p2 - p0)) * 0.5f;
    if (!(area > 0.0f) || !std::isfinite(area)) {
      continue;
    }
    const float d0 = sanitize_non_negative(density_values[c0], 0.0f);
    const float d1 = sanitize_non_negative(density_values[c1], 0.0f);
    const float d2 = sanitize_non_negative(density_values[c2], 0.0f);
    const float density = (d0 + d1 + d2) / 3.0f;
    const double weight = double(area) * double(density);
    if (!(weight > 0.0)) {
      continue;
    }

    const int face = corner_tri_faces[tri_i];
    ScatterTriangle triangle;
    triangle.p0 = p0;
    triangle.p1 = p1;
    triangle.p2 = p2;
    triangle.n0 = vert_normals[v0];
    triangle.n1 = vert_normals[v1];
    triangle.n2 = vert_normals[v2];
    triangle.face_n = face_normals[face];
    triangle.uv0 = has_uv ? uv_values[c0] : float2(0.0f);
    triangle.uv1 = has_uv ? uv_values[c1] : float2(0.0f);
    triangle.uv2 = has_uv ? uv_values[c2] : float2(0.0f);
    triangle.length0 = sanitize_non_negative(length_scale_values[c0], 1.0f);
    triangle.length1 = sanitize_non_negative(length_scale_values[c1], 1.0f);
    triangle.length2 = sanitize_non_negative(length_scale_values[c2], 1.0f);
    triangle.dir0 = finite_direction(direction_values[c0]);
    triangle.dir1 = finite_direction(direction_values[c1]);
    triangle.dir2 = finite_direction(direction_values[c2]);
    total_weight += weight;
    triangles.append(triangle);
    prefix.append(total_weight);
  }

  if (triangles.is_empty() || !(total_weight > 0.0) || count <= 0) {
    return bke::curves_new_nomain(0, 0);
  }

  const int points_num = count * points_per_strand;
  Curves *curves_id = bke::curves_new_nomain(points_num, count);
  bke::CurvesGeometry &curves = curves_id->geometry.wrap();

  MutableSpan<int> offsets = curves.offsets_for_write();
  for (const int i : IndexRange(count + 1)) {
    offsets[i] = i * points_per_strand;
  }
  curves.fill_curve_types(curve_type);

  MutableSpan<float3> point_positions = curves.positions_for_write();
  MutableSpan<float> radii = curves.radius_for_write();
  bke::MutableAttributeAccessor attributes = curves.attributes_for_write();
  bke::SpanAttributeWriter<float2> surface_uv =
      attributes.lookup_or_add_for_write_only_span<float2>("surface_uv_coordinate",
                                                           bke::AttrDomain::Curve);
  bke::SpanAttributeWriter<int> curve_id = attributes.lookup_or_add_for_write_only_span<int>(
      "curve_id", bke::AttrDomain::Curve);
  bke::SpanAttributeWriter<float> spline_factor =
      attributes.lookup_or_add_for_write_only_span<float>("spline_factor", bke::AttrDomain::Point);
  bke::SpanAttributeWriter<float3> root_normal =
      attributes.lookup_or_add_for_write_only_span<float3>("root_normal", bke::AttrDomain::Curve);
  bke::SpanAttributeWriter<float> rest_length = attributes.lookup_or_add_for_write_only_span<float>(
      "rest_length", bke::AttrDomain::Curve);

  const int tri_count = triangles.size();
  threading::parallel_for(IndexRange(count), 256, [&](const IndexRange range) {
    for (const int curve_i : range) {
      uint64_t state = mix_seed(seed, curve_i);
      const double pick = rand01_double(state) * total_weight;
      const double *found = std::upper_bound(prefix.begin(), prefix.end(), pick);
      int tri_index = int(found - prefix.begin());
      if (tri_index >= tri_count) {
        tri_index = tri_count - 1;
      }
      const ScatterTriangle &tri = triangles[tri_index];

      const float r1 = rand01(state);
      const float r2 = rand01(state);
      const float su = math::sqrt(r1);
      const float b0 = 1.0f - su;
      const float b1 = su * (1.0f - r2);
      const float b2 = su * r2;

      const float3 root = tri.p0 * b0 + tri.p1 * b1 + tri.p2 * b2;
      float3 normal = safe_direction(tri.n0 * b0 + tri.n1 * b1 + tri.n2 * b2, tri.face_n);
      if (math::length_squared(normal) <= 1.0e-12f || !std::isfinite(normal.x)) {
        normal = float3(0.0f, 0.0f, 1.0f);
      }
      const float3 tangent = tri.dir0 * b0 + tri.dir1 * b1 + tri.dir2 * b2;
      if (math::length_squared(tangent) > 1.0e-12f && std::isfinite(tangent.x) &&
          std::isfinite(tangent.y) && std::isfinite(tangent.z)) {
        normal = safe_direction(tangent, normal);
      }
      const float2 uv = tri.uv0 * b0 + tri.uv1 * b1 + tri.uv2 * b2;
      const float length_scale = tri.length0 * b0 + tri.length1 * b1 + tri.length2 * b2;
      const float jitter = (rand01(state) * 2.0f - 1.0f) * length_jitter;
      const float strand_length = math::max(0.0f, length * length_scale * (1.0f + jitter));

      const int first_point = curve_i * points_per_strand;
      const float denom = float(points_per_strand - 1);
      for (int point_i = 0; point_i < points_per_strand; point_i++) {
        const float t = float(point_i) / denom;
        const int index = first_point + point_i;
        point_positions[index] = root + normal * (strand_length * t);
        const float taper = math::pow(t, taper_power);
        radii[index] = root_radius + (tip_radius - root_radius) * taper;
        spline_factor.span[index] = t;
      }
      surface_uv.span[curve_i] = uv;
      curve_id.span[curve_i] = curve_i;
      root_normal.span[curve_i] = normal;
      rest_length.span[curve_i] = strand_length;
    }
  });

  surface_uv.finish();
  curve_id.finish();
  spline_factor.finish();
  root_normal.finish();
  rest_length.finish();
  curves.tag_positions_changed();
  curves.tag_radii_changed();
  return curves_id;
}

static void node_geo_exec(GeoNodeExecParams params)
{
  GeometrySet mesh_geometry = params.extract_input<GeometrySet>("Mesh"_ustr);
  const int requested = params.extract_input<int>("Count"_ustr);
  if (requested > HAIR_STRAND_LIMIT) {
    params.error_message_add(NodeWarningType::Error,
                             TIP_("Hair Generate supports at most 500000 strands"));
    params.set_output("Curves"_ustr, GeometrySet::from_curves(bke::curves_new_nomain(0, 0)));
    return;
  }
  const int count = std::max(requested, 0);
  const int points_per_strand = math::clamp(
      params.extract_input<int>("Points Per Strand"_ustr), 2, 64);
  const float length_input = params.extract_input<float>("Length"_ustr);
  const float length = std::isfinite(length_input) ? math::max(length_input, 0.0f) : 0.0f;
  const float length_jitter = math::clamp(
      params.extract_input<float>("Length Jitter"_ustr), 0.0f, 1.0f);
  const float root_radius = math::max(params.extract_input<float>("Root Radius"_ustr), 0.0f);
  const float tip_radius = math::max(params.extract_input<float>("Tip Radius"_ustr), 0.0f);
  const float taper_power = math::max(params.extract_input<float>("Taper Power"_ustr), 0.05f);
  const Field<float> density_field = params.extract_input<Field<float>>("Density"_ustr);
  const Field<float> length_scale_field = params.extract_input<Field<float>>("Length Scale"_ustr);
  const Field<float3> direction_field = params.extract_input<Field<float3>>("Direction"_ustr);
  const std::string uv_map = params.extract_input<std::string>("UV Map"_ustr);
  const int curve_type_value = params.extract_input<int>("Curve Type"_ustr);
  const int seed = params.extract_input<int>("Seed"_ustr);

  const Mesh *mesh = mesh_geometry.get_mesh();
  if (mesh == nullptr || mesh->faces_num == 0 || mesh->corners_num == 0 || count == 0) {
    params.set_output("Curves"_ustr, GeometrySet::from_curves(bke::curves_new_nomain(0, 0)));
    return;
  }

  StringRef uv_name = uv_map;
  if (uv_name.is_empty()) {
    uv_name = mesh->active_uv_map_name();
  }
  const CurveType curve_type = (curve_type_value == 1) ? CURVE_TYPE_POLY : CURVE_TYPE_CATMULL_ROM;
  Curves *curves = generate_hair(*mesh,
                                 count,
                                 points_per_strand,
                                 length,
                                 length_jitter,
                                 root_radius,
                                 tip_radius,
                                 taper_power,
                                 density_field,
                                 length_scale_field,
                                 direction_field,
                                 uv_name,
                                 curve_type,
                                 seed);
  params.set_output("Curves"_ustr, GeometrySet::from_curves(curves));
}

static void node_register()
{
  static bke::bNodeType ntype;

  geo_node_type_base(&ntype, "GeometryNodeBlinderHairGenerate"_ustr, GEO_NODE_BLINDER_HAIR_GENERATE);
  ntype.ui_name = "Blinder Hair Generate";
  ntype.ui_description = "Scatter straight, normal-aligned hair strands on a mesh";
  ntype.enum_name_legacy = "BLINDER_HAIR_GENERATE";
  ntype.nclass = NODE_CLASS_GEOMETRY;
  ntype.geometry_node_execute = node_geo_exec;
  ntype.declare = node_declare;
  bke::node_register_type(ntype);
}
NOD_REGISTER_NODE(node_register)

}  // namespace blinder::nodes::node_geo_blinder_hair_generate_cc
