/* SPDX-FileCopyrightText: 2023 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

#include "scene/attribute.h"

#include "util/color.h"
#include "util/param.h"
#include "util/types.h"

#include <cstring>

#include "BLK_attribute.hh"

#include "BLD_color_types.hh"
#include "BLD_math_quaternion_types.hh"
#include "BLD_math_vector_types.hh"

CCL_NAMESPACE_BEGIN

template<typename BlenderT> struct AttributeConverter {
  using CyclesT = void;
};

template<> struct AttributeConverter<float> {
  using CyclesT = float;
  static constexpr auto type_desc = TypeFloat;
  static constexpr bool layout_compatible = true;
  static CyclesT convert(const float &value)
  {
    return value;
  }
};
template<> struct AttributeConverter<int> {
  using CyclesT = float;
  static constexpr auto type_desc = TypeFloat;
  static constexpr bool layout_compatible = false;
  static CyclesT convert(const int &value)
  {
    return float(value);
  }
};
template<> struct AttributeConverter<blinder::float2> {
  using CyclesT = float2;
  static constexpr auto type_desc = TypeFloat2;
  static constexpr bool layout_compatible = true;
  static CyclesT convert(const blinder::float2 &value)
  {
    return make_float2(value[0], value[1]);
  }
};
template<> struct AttributeConverter<blinder::float3> {
  using CyclesT = packed_float3;
  static constexpr auto type_desc = TypeVector;
  static constexpr bool layout_compatible = true;
  static_assert(sizeof(blinder::float3) == 12, "Blinder float3 is packed");
  static_assert(sizeof(packed_float3) == 12, "packed_float3 is packed");
  static CyclesT convert(const blinder::float3 &value)
  {
    return packed_float3(make_float3(value[0], value[1], value[2]));
  }
};
template<> struct AttributeConverter<blinder::float4> {
  using CyclesT = float4;
  static constexpr auto type_desc = TypeFloat4;
  /* Allocation alignment is not compatible with Cycles */
  static constexpr bool layout_compatible = false;
  static CyclesT convert(const blinder::float4 &value)
  {
    return make_float4(value[0], value[1], value[2], value[3]);
  }
};
template<> struct AttributeConverter<blinder::ColorGeometry4f> {
  using CyclesT = float4;
  static constexpr auto type_desc = TypeRGBA;
  /* Allocation alignment is not compatible with Cycles */
  static constexpr bool layout_compatible = false;
  static CyclesT convert(const blinder::ColorGeometry4f &value)
  {
    return make_float4(value[0], value[1], value[2], value[3]);
  }
};
template<> struct AttributeConverter<blinder::ColorGeometry4b> {
  using CyclesT = float4;
  static constexpr auto type_desc = TypeRGBA;
  static constexpr bool layout_compatible = false;
  static CyclesT convert(const blinder::ColorGeometry4b &value)
  {
    return color_srgb_to_linear_v4(make_float4(byte_to_float(value[0]),
                                               byte_to_float(value[1]),
                                               byte_to_float(value[2]),
                                               byte_to_float(value[3])));
  }
};
template<> struct AttributeConverter<bool> {
  using CyclesT = float;
  static constexpr auto type_desc = TypeFloat;
  static constexpr bool layout_compatible = false;
  static CyclesT convert(const bool &value)
  {
    return float(value);
  }
};
template<> struct AttributeConverter<int8_t> {
  using CyclesT = float;
  static constexpr auto type_desc = TypeFloat;
  static constexpr bool layout_compatible = false;
  static CyclesT convert(const int8_t &value)
  {
    return float(value);
  }
};
template<> struct AttributeConverter<blinder::math::Quaternion> {
  using CyclesT = Quaternion;
  static constexpr auto type_desc = TypeQuaternion;
  static constexpr bool layout_compatible = true;
  static CyclesT convert(const blinder::math::Quaternion &value)
  {
    return make_quaternion(value.w, value.x, value.y, value.z);
  }
};

/* Add a standard attribute from a Blinder attribute reader.
 *
 * `allow_share` keeps the Blinder buffer when the layouts match. Hair position
 * passes false: a Blinder float3 has no ATTRIBUTE_BUFFER_PADDING, and a 16-byte
 * load of the last key reads past that allocation. The copy lands in a Cycles
 * buffer that has the padding. */
template<typename BlenderT>
bool sync_attribute_from_blender(AttributeSet &attributes,
                                 const AttributeStandard std,
                                 const blinder::bke::AttributeReader<BlenderT> &b_reader,
                                 const int size,
                                 const bool allow_share = true)
{
  if (!b_reader) {
    return false;
  }
  using Converter = AttributeConverter<BlenderT>;
  using CyclesT = typename Converter::CyclesT;

  if constexpr (Converter::layout_compatible) {
    const blinder::CommonVArrayInfo info = b_reader.varray.common_info();
    if (allow_share && info.type == blinder::CommonVArrayInfo::Type::Span && b_reader.sharing_info)
    {
      attributes.add_shared(std, ustring(), info.data, size, b_reader.sharing_info);
      return true;
    }
  }

  Attribute *attr = attributes.add(std);
  const blinder::VArraySpan<BlenderT> src = *b_reader;
  if (src.is_empty()) {
    return true;
  }
  CyclesT *data = attr->data_for_write<CyclesT>();
  if constexpr (Converter::layout_compatible) {
    /* Exact byte count. An element loop can widen the last key to 16 bytes. */
    std::memcpy(data, src.data(), sizeof(CyclesT) * static_cast<size_t>(src.size()));
  }
  else {
    for (const int64_t i : src.index_range()) {
      data[i] = Converter::convert(src[i]);
    }
  }
  return true;
}

/* Same as sync_attribute_from_blender, but for a single motion step of an
 * existing attribute. */
template<typename BlenderT>
bool sync_attribute_motion_step_from_blender(
    Attribute &attr,
    const int motion_step,
    const blinder::bke::AttributeReader<BlenderT> &b_reader,
    const bool allow_share = true)
{
  if (!b_reader) {
    return false;
  }
  using Converter = AttributeConverter<BlenderT>;
  using CyclesT = typename Converter::CyclesT;

  if constexpr (Converter::layout_compatible) {
    const blinder::CommonVArrayInfo info = b_reader.varray.common_info();
    if (allow_share && info.type == blinder::CommonVArrayInfo::Type::Span && b_reader.sharing_info)
    {
      attr.set_motion_step_shared(
          motion_step, info.data, b_reader.varray.size(), b_reader.sharing_info);
      return true;
    }
  }

  const blinder::VArraySpan<BlenderT> src = *b_reader;
  if (src.is_empty()) {
    return true;
  }
  CyclesT *data = attr.data_for_write<CyclesT>(motion_step);
  if constexpr (Converter::layout_compatible) {
    std::memcpy(data, src.data(), sizeof(CyclesT) * static_cast<size_t>(src.size()));
  }
  else {
    for (const int64_t i : src.index_range()) {
      data[i] = Converter::convert(src[i]);
    }
  }
  return true;
}

CCL_NAMESPACE_END
