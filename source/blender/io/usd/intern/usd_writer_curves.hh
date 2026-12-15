/* SPDX-FileCopyrightText: 2022 Blender Authors. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

#include "usd_writer_abstract.hh"

#include <vector>

#include <pxr/usd/usdGeom/basisCurves.h>
#include <pxr/usd/usdGeom/curves.h>
#include <pxr/usd/usdGeom/nurbsCurves.h>

namespace blinder {

namespace bke {
class AttributeIter;
class CurvesGeometry;
}  // namespace bke

namespace io::usd {

/* Writer for writing Curves data as USD curves. */
class USDCurvesWriter final : public USDAbstractWriter {
 public:
  USDCurvesWriter(const USDExporterContext &ctx) : USDAbstractWriter(ctx) {}
  ~USDCurvesWriter() final = default;

 protected:
  void do_write(HierarchyContext &context) override;
  void assign_materials(const HierarchyContext &context, const pxr::UsdGeomCurves &usd_curves);

 private:
  int8_t first_frame_curve_type = -1;
  /* First authored frame. USD BasisCurves can store time-varying points, but a
   * changing curveVertexCounts array breaks most importers. */
  int first_frame_curves_num = -1;
  std::vector<int> first_frame_vertex_counts;
  bool topology_change_warned = false;
  pxr::UsdGeomBasisCurves DefineUsdGeomBasisCurves(pxr::VtValue curve_basis,
                                                   bool cyclic,
                                                   bool cubic) const;

  void set_writer_attributes(pxr::UsdGeomCurves &usd_curves,
                             pxr::VtArray<pxr::GfVec3f> &verts,
                             pxr::VtIntArray &control_point_counts,
                             pxr::VtArray<float> &widths,
                             const pxr::UsdTimeCode time,
                             const pxr::TfToken interpolation);

  void set_writer_attributes_for_nurbs(const pxr::UsdGeomNurbsCurves &usd_nurbs_curves,
                                       pxr::VtArray<double> &knots,
                                       pxr::VtArray<double> &weights,
                                       pxr::VtArray<int> &orders,
                                       const pxr::UsdTimeCode time);

  void write_generic_data(const bke::CurvesGeometry &curves,
                          const bke::AttributeIter &attr,
                          const pxr::UsdGeomCurves &usd_curves);

  void write_uv_data(const bke::AttributeIter &attr, const pxr::UsdGeomCurves &usd_curves);

  void write_velocities(const bke::CurvesGeometry &curves, const pxr::UsdGeomCurves &usd_curves);

  void write_custom_data(const bke::CurvesGeometry &curves, const pxr::UsdGeomCurves &usd_curves);

  void warn_if_topology_changed(int curves_num,
                                const pxr::VtIntArray &vertex_counts,
                                pxr::UsdTimeCode time);
};

}  // namespace io::usd
}  // namespace blinder
