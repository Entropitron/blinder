/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include "BLD_cpp_type_make.hh"

#include "BLK_cpp_types.hh"
#include "BLK_geometry_nodes_reference_set.hh"
#include "BLK_geometry_set.hh"
#include "BLK_instances.hh"
#include "BLK_node_socket_value.hh"
#include "BLK_volume_grid.hh"

#include "NOD_geometry_nodes_bundle.hh"
#include "NOD_geometry_nodes_closure.hh"
#include "NOD_geometry_nodes_list.hh"
#include "NOD_geometry_nodes_values.hh"
#include "NOD_menu_value.hh"

#include "BLD_meshdata_types.h"

namespace blinder {

struct Tex;
struct Image;
struct Material;

void BLK_cpp_types_init()
{
  static bool initialized = false;
  if (initialized) {
    return;
  }
  initialized = true;

  register_cpp_types();

  BLD_CPP_TYPE_REGISTER(bke::GeometrySet,
                        CPPTypeFlags::Printable | CPPTypeFlags::EqualityComparable);
  BLD_CPP_TYPE_REGISTER(bke::InstanceReference, CPPTypeFlags::None);

  BLD_CPP_TYPE_REGISTER(Object *, CPPTypeFlags::BasicType);
  BLD_CPP_TYPE_REGISTER(Collection *, CPPTypeFlags::BasicType);
  BLD_CPP_TYPE_REGISTER(Tex *, CPPTypeFlags::BasicType);
  BLD_CPP_TYPE_REGISTER(Image *, CPPTypeFlags::BasicType);
  BLD_CPP_TYPE_REGISTER(Material *, CPPTypeFlags::BasicType);
  BLD_CPP_TYPE_REGISTER(VFont *, CPPTypeFlags::BasicType);
  BLD_CPP_TYPE_REGISTER(Scene *, CPPTypeFlags::BasicType);
  BLD_CPP_TYPE_REGISTER(Text *, CPPTypeFlags::BasicType);
  BLD_CPP_TYPE_REGISTER(Mask *, CPPTypeFlags::BasicType);
  BLD_CPP_TYPE_REGISTER(bSound *, CPPTypeFlags::BasicType);

  BLD_CPP_TYPE_REGISTER(MStringProperty, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::MenuValue,
                        CPPTypeFlags::Hashable | CPPTypeFlags::EqualityComparable);
  BLD_CPP_TYPE_REGISTER(nodes::BundlePtr, CPPTypeFlags::EqualityComparable);
  BLD_CPP_TYPE_REGISTER(nodes::ClosurePtr, CPPTypeFlags::EqualityComparable);

  BLD_CPP_TYPE_REGISTER(bke::GeometryNodesReferenceSet, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(bke::SocketValueVariant, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::GeoNodesMultiInput<bke::SocketValueVariant>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::BundleItemValue, CPPTypeFlags::None);

  BLD_CPP_TYPE_REGISTER(fn::GField, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<float>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<float2>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<float3>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<float4>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<int>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<int2>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<bool>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<int8_t>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<short2>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<ColorGeometry4f>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<ColorGeometry4b>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<math::Quaternion>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<float4x4>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<nodes::MenuValue>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(fn::Field<std::string>, CPPTypeFlags::None);

  BLD_CPP_TYPE_REGISTER(nodes::GListPtr, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<float>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<float2>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<float3>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<float4>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<int>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<int2>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<bool>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<int8_t>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<short2>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<ColorGeometry4f>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<ColorGeometry4b>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<math::Quaternion>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<float4x4>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<nodes::MenuValue>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(nodes::ListPtr<std::string>, CPPTypeFlags::None);

#ifdef WITH_OPENVDB
  BLD_CPP_TYPE_REGISTER(bke::volume_grid::GVolumeGrid, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(bke::volume_grid::VolumeGrid<float>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(bke::volume_grid::VolumeGrid<float3>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(bke::volume_grid::VolumeGrid<bool>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(bke::volume_grid::VolumeGrid<double>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(bke::volume_grid::VolumeGrid<int>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(bke::volume_grid::VolumeGrid<int64_t>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(bke::volume_grid::VolumeGrid<int3>, CPPTypeFlags::None);
  BLD_CPP_TYPE_REGISTER(bke::volume_grid::VolumeGrid<double3>, CPPTypeFlags::None);
#endif
}

}  // namespace blinder
