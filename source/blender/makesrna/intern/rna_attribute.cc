/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "rna_internal.hh"

#include "BLD_customdata_types.h"

#include "BLK_attribute.h"
#include "BLK_attribute.hh"
#include "BLK_grease_pencil.hh"

#include "BLDT_translation.hh"

#include "WM_types.hh"

#include "UI_resources.hh"

namespace blinder {

using bke::AttrDomain;

const EnumPropertyItem rna_enum_attribute_type_items[] = {
    {CD_PROP_FLOAT, "FLOAT", 0, "Float", "Floating-point value"},
    {CD_PROP_INT32, "INT", 0, "Integer", "32-bit integer"},
    {CD_PROP_BOOL, "BOOLEAN", 0, "Boolean", "True or false"},
    {CD_PROP_FLOAT3, "FLOAT_VECTOR", 0, "Vector", "3D vector with floating-point values"},
    {CD_PROP_COLOR, "FLOAT_COLOR", 0, "Color", "RGBA color with 32-bit floating-point values"},
    {CD_PROP_QUATERNION, "QUATERNION", 0, "Quaternion", "Floating point quaternion rotation"},
    {CD_PROP_FLOAT4X4, "FLOAT4X4", 0, "4x4 Matrix", "Floating point matrix"},
    {CD_PROP_STRING, "STRING", 0, "String", "Text string"},
    {CD_PROP_INT8, "INT8", 0, "8-Bit Integer", "Smaller integer with a range from -128 to 127"},
    {CD_PROP_INT16_2D, "INT16_2D", 0, "2D 16-Bit Integer Vector", "16-bit signed integer vector"},
    {CD_PROP_INT32_2D, "INT32_2D", 0, "2D Integer Vector", "32-bit signed integer vector"},
    {CD_PROP_FLOAT2, "FLOAT2", 0, "2D Vector", "2D vector with floating-point values"},
    {CD_PROP_FLOAT4, "FLOAT4", 0, "4D Vector", "4D vector with floating-point values"},
    {CD_PROP_BYTE_COLOR,
     "BYTE_COLOR",
     0,
     "Byte Color",
     "RGBA color with 8-bit positive integer values"},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_attrtype_items[] = {
    {int(bke::AttrType::Float), "FLOAT", 0, "Float", "Floating-point value"},
    {int(bke::AttrType::Int32), "INT", 0, "Integer", "32-bit integer"},
    {int(bke::AttrType::Bool), "BOOLEAN", 0, "Boolean", "True or false"},
    {int(bke::AttrType::Float3),
     "FLOAT_VECTOR",
     0,
     "Vector",
     "3D vector with floating-point values"},
    {int(bke::AttrType::ColorFloat),
     "FLOAT_COLOR",
     0,
     "Color",
     "RGBA color with 32-bit floating-point values"},
    {int(bke::AttrType::Quaternion),
     "QUATERNION",
     0,
     "Quaternion",
     "Floating point quaternion rotation"},
    {int(bke::AttrType::Float4x4), "FLOAT4X4", 0, "4x4 Matrix", "Floating point matrix"},
    {int(bke::AttrType::String), "STRING", 0, "String", "Text string"},
    {int(bke::AttrType::Int8),
     "INT8",
     0,
     "8-Bit Integer",
     "Smaller integer with a range from -128 to 127"},
    {int(bke::AttrType::Int16_2D),
     "INT16_2D",
     0,
     "2D 16-Bit Integer Vector",
     "16-bit signed integer vector"},
    {int(bke::AttrType::Int32_2D),
     "INT32_2D",
     0,
     "2D Integer Vector",
     "32-bit signed integer vector"},
    {int(bke::AttrType::Float2), "FLOAT2", 0, "2D Vector", "2D vector with floating-point values"},
    {int(bke::AttrType::Float4), "FLOAT4", 0, "4D Vector", "4D vector with floating-point values"},
    {int(bke::AttrType::ColorByte),
     "BYTE_COLOR",
     0,
     "Byte Color",
     "RGBA color with 8-bit positive integer values"},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_color_attribute_type_items[] = {
    {CD_PROP_COLOR, "FLOAT_COLOR", 0, "Color", "RGBA color 32-bit floating-point values"},
    {CD_PROP_BYTE_COLOR,
     "BYTE_COLOR",
     0,
     "Byte Color",
     "RGBA color with 8-bit positive integer values"},
    {0, nullptr, 0, nullptr, nullptr}};

const EnumPropertyItem rna_enum_attribute_type_with_auto_items[] = {
    {CD_AUTO_FROM_NAME, "AUTO", 0, "Auto", ""},
    {CD_PROP_FLOAT, "FLOAT", 0, "Float", "Floating-point value"},
    {CD_PROP_INT32, "INT", 0, "Integer", "32-bit integer"},
    {CD_PROP_BOOL, "BOOLEAN", 0, "Boolean", "True or false"},
    {CD_PROP_FLOAT3, "FLOAT_VECTOR", 0, "Vector", "3D vector with floating-point values"},
    {CD_PROP_COLOR, "FLOAT_COLOR", 0, "Color", "RGBA color with 32-bit floating-point values"},
    {CD_PROP_QUATERNION, "QUATERNION", 0, "Quaternion", "Floating point quaternion rotation"},
    {CD_PROP_FLOAT4X4, "FLOAT4X4", 0, "4x4 Matrix", "Floating point matrix"},
    {CD_PROP_STRING, "STRING", 0, "String", "Text string"},
    {CD_PROP_INT8, "INT8", 0, "8-Bit Integer", "Smaller integer with a range from -128 to 127"},
    {CD_PROP_INT16_2D, "INT16_2D", 0, "2D 16-Bit Integer Vector", "16-bit signed integer vector"},
    {CD_PROP_INT32_2D, "INT32_2D", 0, "2D Integer Vector", "32-bit signed integer vector"},
    {CD_PROP_FLOAT2, "FLOAT2", 0, "2D Vector", "2D vector with floating-point values"},
    {CD_PROP_FLOAT4, "FLOAT4", 0, "4D Vector", "4D vector with floating-point values"},
    {CD_PROP_BYTE_COLOR,
     "BYTE_COLOR",
     0,
     "Byte Color",
     "RGBA color with 8-bit positive integer values"},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_attr_storage_type_items[] = {
    {int(bke::AttrStorageType::Array), "ARRAY", 0, "Array", "Store a value for every element"},
    {int(bke::AttrStorageType::Single),
     "SINGLE",
     0,
     "Single",
     "Store a single value for the entire domain"},
    {0, nullptr, 0, nullptr, nullptr},
};

static EnumPropertyItem domain_item_auto{
    int(bke::AttrDomainSelection::Auto), "AUTO", 0, "Auto", ""};
static EnumPropertyItem domain_item_point{
    int(AttrDomain::Point), "POINT", ICON_VERTEXSEL, "Point", "Vertex or point"};
static EnumPropertyItem domain_item_edge{
    int(AttrDomain::Edge), "EDGE", ICON_EDGESEL, "Edge", "Mesh edge"};
static EnumPropertyItem domain_item_face{
    int(AttrDomain::Face), "FACE", ICON_FACESEL, "Face", "Mesh face"};
static EnumPropertyItem domain_item_corner{
    int(AttrDomain::Corner), "CORNER", ICON_FACE_CORNER, "Face Corner", "Mesh face corner"};
static EnumPropertyItem domain_item_curve{
    int(AttrDomain::Curve), "CURVE", ICON_CURVE_DATA, "Spline", ""};
static EnumPropertyItem domain_item_instance{
    int(AttrDomain::Instance), "INSTANCE", ICON_EMPTY_AXIS, "Instance", ""};
static EnumPropertyItem domain_item_layer{
    int(AttrDomain::Layer), "LAYER", ICON_OUTLINER_DATA_GP_LAYER, "Layer", "Grease Pencil layer"};

const EnumPropertyItem rna_enum_attribute_domain_items[] = {
    domain_item_point,
    domain_item_edge,
    domain_item_face,
    domain_item_corner,
    domain_item_curve,
    domain_item_instance,
    domain_item_layer,
    {},
};

const EnumPropertyItem rna_enum_attribute_domain_only_mesh_items[] = {
    domain_item_point,
    domain_item_edge,
    domain_item_face,
    domain_item_corner,
    {},
};

const EnumPropertyItem rna_enum_attribute_domain_only_mesh_no_edge_items[] = {
    domain_item_point,
    domain_item_face,
    domain_item_corner,
    {},
};

const EnumPropertyItem rna_enum_attribute_domain_only_mesh_no_corner_items[] = {
    domain_item_point,
    domain_item_edge,
    domain_item_face,
    {},
};

const EnumPropertyItem rna_enum_attribute_domain_point_face_curve_items[] = {
    domain_item_point,
    domain_item_face,
    domain_item_curve,
    {},
};

const EnumPropertyItem rna_enum_attribute_domain_point_edge_face_curve_items[] = {
    domain_item_point,
    domain_item_edge,
    domain_item_face,
    domain_item_curve,
    {},
};

const EnumPropertyItem rna_enum_attribute_domain_edge_face_items[] = {
    domain_item_edge,
    domain_item_face,
    {},
};

const EnumPropertyItem rna_enum_attribute_domain_without_corner_items[] = {
    domain_item_point,
    domain_item_edge,
    domain_item_face,
    domain_item_curve,
    domain_item_instance,
    domain_item_layer,
    {},
};

const EnumPropertyItem rna_enum_attribute_domain_with_auto_items[] = {
    domain_item_auto,
    domain_item_point,
    domain_item_edge,
    domain_item_face,
    domain_item_corner,
    domain_item_curve,
    domain_item_instance,
    domain_item_layer,
    {},
};

const EnumPropertyItem rna_enum_color_attribute_domain_items[] = {
    domain_item_point,
    domain_item_corner,
    {},
};

const EnumPropertyItem rna_enum_attribute_curves_domain_items[] = {
    domain_item_point,
    domain_item_curve,
    {},
};

}  // namespace blinder

#ifdef BLR_RUNTIME

#  include <fmt/format.h>

#  include "BLD_customdata_types.h"
#  include "BLD_grease_pencil_types.h"
#  include "BLD_mesh_types.h"
#  include "BLD_meshdata_types.h"
#  include "BLD_pointcloud_types.h"

#  include "BLD_math_color_c.hh"
#  include "BLD_string.hh"

#  include "BLK_anonymous_attribute_id.hh"
#  include "BLK_attribute_legacy_convert.hh"
#  include "BLK_curves.hh"
#  include "BLK_customdata.hh"
#  include "BLK_editmesh.hh"
#  include "BLK_mesh_types.hh"
#  include "BLK_report.hh"

#  include "DEG_depsgraph.hh"

#  include "BLDT_translation.hh"

#  include "IMB_colormanagement.hh"

#  include "WM_api.hh"

namespace blinder {

/* Attribute */

static bool find_attr_with_pointer(const bke::AttributeStorage &storage,
                                   const bke::Attribute &attr)
{
  return std::any_of(storage.begin(), storage.end(), [&](const bke::Attribute &attr_iter) {
    return &attr_iter == &attr;
  });
}

static AttributeOwner owner_from_attribute_pointer_rna(PointerRNA *ptr)
{
  ID *owner_id = ptr->owner_id;
  /* TODO: Because we don't know the path to the `ptr`, we need to look though all possible
   * candidates and search for the `layer` currently. This should be just a simple lookup. */
  if (GS(owner_id->name) == ID_GP) {
    bke::Attribute *attr = static_cast<bke::Attribute *>(ptr->data);
    GreasePencil *grease_pencil = reinterpret_cast<GreasePencil *>(owner_id);

    /* First check the layer attributes. */
    if (find_attr_with_pointer(grease_pencil->attribute_storage.wrap(), *attr)) {
      return AttributeOwner(AttributeOwnerType::GreasePencil, grease_pencil);
    }

    /* Now check all the drawings. */
    for (GreasePencilDrawingBase *base : grease_pencil->drawings()) {
      if (base->type == GP_DRAWING) {
        GreasePencilDrawing *drawing = reinterpret_cast<GreasePencilDrawing *>(base);
        const bke::CurvesGeometry &curves = drawing->geometry.wrap();
        if (find_attr_with_pointer(curves.attribute_storage.wrap(), *attr)) {
          return AttributeOwner(AttributeOwnerType::GreasePencilDrawing, drawing);
        }
      }
    }
  }
  return AttributeOwner::from_id(owner_id);
}

static AttributeOwner owner_from_pointer_rna(const PointerRNA *ptr)
{
  /* For non-ID attribute owners, check the `ptr->type` to derive the `AttributeOwnerType`
   * and construct an `AttributeOwner` from that type and `ptr->data`. */
  if (ptr->type == BLR_GreasePencilDrawing) {
    return AttributeOwner(AttributeOwnerType::GreasePencilDrawing, ptr->data);
  }
  return AttributeOwner::from_id(ptr->owner_id);
}

static std::optional<std::string> rna_Attribute_path(const PointerRNA *ptr)
{
  return fmt::format("attributes[\"{}\"]", BLD_str_escape(rna_Attribute_name_get(*ptr)));
}

static StructRNA *srna_by_custom_data_layer_type(const eCustomDataType type)
{
  switch (type) {
    case CD_PROP_FLOAT:
      return BLR_FloatAttribute;
    case CD_PROP_INT32:
      return BLR_IntAttribute;
    case CD_PROP_FLOAT3:
      return BLR_FloatVectorAttribute;
    case CD_PROP_FLOAT4:
      return BLR_Float4Attribute;
    case CD_PROP_COLOR:
      return BLR_FloatColorAttribute;
    case CD_PROP_BYTE_COLOR:
      return BLR_ByteColorAttribute;
    case CD_PROP_STRING:
      return BLR_StringAttribute;
    case CD_PROP_BOOL:
      return BLR_BoolAttribute;
    case CD_PROP_FLOAT2:
      return BLR_Float2Attribute;
    case CD_PROP_INT8:
      return BLR_ByteIntAttribute;
    case CD_PROP_INT16_2D:
      return BLR_Short2Attribute;
    case CD_PROP_INT32_2D:
      return BLR_Int2Attribute;
    case CD_PROP_QUATERNION:
      return BLR_QuaternionAttribute;
    case CD_PROP_FLOAT4X4:
      return BLR_Float4x4Attribute;
    default:
      return nullptr;
  }
}

static StructRNA *srna_value_by_custom_data_layer_type(const eCustomDataType type)
{
  switch (type) {
    case CD_PROP_FLOAT:
      return BLR_FloatAttributeValue;
    case CD_PROP_INT32:
      return BLR_IntAttributeValue;
    case CD_PROP_FLOAT3:
      return BLR_FloatVectorAttributeValue;
    case CD_PROP_COLOR:
      return BLR_FloatColorAttributeValue;
    case CD_PROP_BYTE_COLOR:
      return BLR_ByteColorAttributeValue;
    case CD_PROP_STRING:
      return BLR_StringAttributeValue;
    case CD_PROP_BOOL:
      return BLR_BoolAttributeValue;
    case CD_PROP_FLOAT2:
      return BLR_Float2AttributeValue;
    case CD_PROP_INT8:
      return BLR_ByteIntAttributeValue;
    case CD_PROP_INT16_2D:
      return BLR_Short2AttributeValue;
    case CD_PROP_INT32_2D:
      return BLR_Int2AttributeValue;
    case CD_PROP_QUATERNION:
      return BLR_QuaternionAttributeValue;
    case CD_PROP_FLOAT4X4:
      return BLR_Float4x4AttributeValue;
    case CD_PROP_FLOAT4:
      return BLR_Float4AttributeValue;
    default:
      return nullptr;
  }
}

static StructRNA *rna_Attribute_refine(PointerRNA *ptr)
{
  if (GS(ptr->owner_id->name) == ID_ME) {
    const Mesh *mesh = blinder::id_cast<const Mesh *>(ptr->owner_id);
    if (mesh->runtime->edit_mesh) {
      CustomDataLayer *layer = static_cast<CustomDataLayer *>(ptr->data);
      return srna_by_custom_data_layer_type(eCustomDataType(layer->type));
    }
  }
  bke::Attribute *attr = ptr->data_as<bke::Attribute>();
  const eCustomDataType data_type = *bke::attr_type_to_custom_data_type(attr->data_type());
  return srna_by_custom_data_layer_type(data_type);
}

StringRefNull rna_Attribute_name_get(const PointerRNA &ptr)
{
  if (!ptr) {
    return "";
  }
  ID *owner_id = ptr.owner_id;
  const AttributeOwner owner = AttributeOwner::from_id(owner_id);
  if (owner.type() == AttributeOwnerType::Mesh) {
    const Mesh *mesh = owner.get_mesh();
    if (mesh->runtime->edit_mesh) {
      const CustomDataLayer *layer = ptr.data_as<CustomDataLayer>();
      return layer->name;
    }
  }
  const bke::Attribute *attr = ptr.data_as<bke::Attribute>();
  return attr->name();
}

void rna_Attribute_name_get(PointerRNA *ptr, char *value)
{
  rna_Attribute_name_get(*ptr).copy_unsafe(value);
}

int rna_Attribute_name_length(PointerRNA *ptr)
{
  return rna_Attribute_name_get(*ptr).size();
}

void rna_Attribute_name_set(PointerRNA *ptr, const char *value)
{
  AttributeOwner owner = owner_from_attribute_pointer_rna(ptr);
  if (owner.type() == AttributeOwnerType::Mesh) {
    const Mesh *mesh = owner.get_mesh();
    if (mesh->runtime->edit_mesh) {
      const CustomDataLayer *layer = static_cast<const CustomDataLayer *>(ptr->data);
      BLK_attribute_rename(owner, layer->name, value, nullptr);
      return;
    }
  }

  const bke::Attribute *attr = ptr->data_as<bke::Attribute>();
  BLK_attribute_rename(owner, attr->name(), value, nullptr);
}

static int rna_Attribute_name_editable(const PointerRNA *ptr, const char **r_info)
{
  AttributeOwner owner = owner_from_attribute_pointer_rna(const_cast<PointerRNA *>(ptr));
  if (owner.type() == AttributeOwnerType::Mesh) {
    const Mesh *mesh = owner.get_mesh();
    if (mesh->runtime->edit_mesh) {
      CustomDataLayer *layer = static_cast<CustomDataLayer *>(ptr->data);
      if (BLK_attribute_required(owner, layer->name)) {
        *r_info = N_("Cannot modify name of required geometry attribute");
        return false;
      }
      return true;
    }
  }

  bke::Attribute *attr = ptr->data_as<bke::Attribute>();
  if (BLK_attribute_required(owner, attr->name())) {
    *r_info = N_("Cannot modify name of required geometry attribute");
    return false;
  }
  return true;
}

static int rna_Attribute_type_get(PointerRNA *ptr)
{
  AttributeOwner owner = owner_from_attribute_pointer_rna(ptr);
  if (owner.type() == AttributeOwnerType::Mesh) {
    const Mesh *mesh = owner.get_mesh();
    if (mesh->runtime->edit_mesh) {
      CustomDataLayer *layer = static_cast<CustomDataLayer *>(ptr->data);
      return layer->type;
    }
  }
  const bke::Attribute *attr = static_cast<const bke::Attribute *>(ptr->data);
  return *bke::attr_type_to_custom_data_type(attr->data_type());
}

static int rna_Attribute_storage_type_get(PointerRNA *ptr)
{
  AttributeOwner owner = owner_from_attribute_pointer_rna(ptr);
  if (owner.type() == AttributeOwnerType::Mesh) {
    const Mesh *mesh = owner.get_mesh();
    if (mesh->runtime->edit_mesh) {
      return int(bke::AttrStorageType::Array);
    }
  }
  const bke::Attribute *attr = static_cast<const bke::Attribute *>(ptr->data);
  return int(attr->storage_type());
}

const EnumPropertyItem *rna_enum_attribute_domain_itemf(const AttributeOwner &owner,
                                                        bool include_instances,
                                                        bool *r_free)
{
  EnumPropertyItem *item = nullptr;
  const EnumPropertyItem *domain_item = nullptr;
  int totitem = 0, a;

  static EnumPropertyItem mesh_vertex_domain_item = {int(AttrDomain::Point),
                                                     "POINT",
                                                     ICON_VERTEXSEL,
                                                     N_("Vertex"),
                                                     N_("Attribute per point/vertex")};

  for (a = 0; rna_enum_attribute_domain_items[a].identifier; a++) {
    domain_item = &rna_enum_attribute_domain_items[a];

    if (owner.type() == AttributeOwnerType::PointCloud &&
        !ELEM(domain_item->value, int(AttrDomain::Point)))
    {
      continue;
    }
    if (owner.type() == AttributeOwnerType::Curves &&
        !ELEM(domain_item->value, int(AttrDomain::Point), int(AttrDomain::Curve)))
    {
      continue;
    }
    if (owner.type() == AttributeOwnerType::Mesh && !ELEM(domain_item->value,
                                                          int(AttrDomain::Point),
                                                          int(AttrDomain::Edge),
                                                          int(AttrDomain::Face),
                                                          int(AttrDomain::Corner)))
    {
      continue;
    }
    if (owner.type() == AttributeOwnerType::GreasePencil &&
        !ELEM(domain_item->value, int(AttrDomain::Layer)))
    {
      continue;
    }
    if (!include_instances && domain_item->value == int(AttrDomain::Instance)) {
      continue;
    }

    if (domain_item->value == int(AttrDomain::Point) && owner.type() == AttributeOwnerType::Mesh) {
      BLR_enum_item_add(&item, &totitem, &mesh_vertex_domain_item);
    }
    else {
      BLR_enum_item_add(&item, &totitem, domain_item);
    }
  }
  BLR_enum_item_end(&item, &totitem);

  *r_free = true;
  return item;
}

static const EnumPropertyItem *rna_Attribute_domain_itemf(bContext * /*C*/,
                                                          PointerRNA *ptr,
                                                          PropertyRNA * /*prop*/,
                                                          bool *r_free)
{
  AttributeOwner owner = owner_from_attribute_pointer_rna(ptr);
  return rna_enum_attribute_domain_itemf(owner, true, r_free);
}

static int rna_Attribute_domain_get(PointerRNA *ptr)
{
  AttributeOwner owner = owner_from_attribute_pointer_rna(ptr);
  if (owner.type() == AttributeOwnerType::Mesh) {
    const Mesh *mesh = owner.get_mesh();
    if (const BMesh *bm = BLK_editmesh_bmesh_get(mesh)) {
      return int(
          BLK_attribute_domain(*mesh, *bm, static_cast<const CustomDataLayer *>(ptr->data)));
    }
  }
  const bke::Attribute *attr = static_cast<const bke::Attribute *>(ptr->data);
  return int(attr->domain());
}

static bool rna_Attribute_is_internal_get(PointerRNA *ptr)
{
  return !bke::allow_procedural_attribute_access(rna_Attribute_name_get(*ptr));
}

static bool rna_Attribute_is_required_get(PointerRNA *ptr)
{
  AttributeOwner owner = owner_from_attribute_pointer_rna(ptr);
  return BLK_attribute_required(owner, rna_Attribute_name_get(*ptr));
}

void rna_Attribute_data_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  AttributeOwner owner = owner_from_attribute_pointer_rna(ptr);
  if (owner.type() == AttributeOwnerType::Mesh) {
    const Mesh *mesh = owner.get_mesh();
    if (mesh->runtime->edit_mesh) {
      iter->valid = false;
      return;
    }
  }

  bke::MutableAttributeAccessor accessor = *owner.get_accessor();

  bke::Attribute *attr = ptr->data_as<bke::Attribute>();
  const int domain_size = accessor.domain_size(attr->domain());
  const CPPType &type = bke::attribute_type_to_cpp_type(attr->data_type());

  auto begin_array = [&]() {
    const auto &data = std::get<bke::Attribute::ArrayData>(attr->data_for_write());
    rna_iterator_array_begin(iter, ptr, data.data, type.size, domain_size, false, nullptr);
  };
  switch (attr->storage_type()) {
    case bke::AttrStorageType::Array: {
      begin_array();
      break;
    }
    case bke::AttrStorageType::Single: {
      /* Convert storage to array data until single-value access API is developed. */
      const auto &data = std::get<bke::Attribute::SingleData>(attr->data());
      const GPointer value(type, data.value);
      attr->assign_data(bke::Attribute::ArrayData::from_value(value, domain_size));
      begin_array();
      break;
    }
  }
}

int rna_Attribute_data_length(PointerRNA *ptr)
{
  if (!*ptr) {
    return 0;
  }
  AttributeOwner owner = owner_from_attribute_pointer_rna(ptr);
  if (owner.type() == AttributeOwnerType::Mesh) {
    const Mesh *mesh = owner.get_mesh();
    if (mesh->runtime->edit_mesh) {
      return 0;
    }
  }

  const bke::Attribute *attr = ptr->data_as<bke::Attribute>();
  const bke::AttributeAccessor accessor = *owner.get_accessor();
  return accessor.domain_size(attr->domain());
}

bool rna_Attribute_data_lookup_int(PointerRNA *ptr, int index, PointerRNA *r_ptr)
{
  CollectionPropertyIterator iter;
  rna_Attribute_data_begin(&iter, ptr);
  if (!iter.valid) {
    *r_ptr = {};
    return false;
  }

  ArrayIterator *internal = &iter.internal.array;
  if (index < 0 || index >= internal->length) {
    *r_ptr = {};
    return false;
  }

  internal->ptr += internal->itemsize * index;

  const bke::Attribute &attr = *ptr->data_as<bke::Attribute>();
  const eCustomDataType data_type = *bke::attr_type_to_custom_data_type(attr.data_type());
  StructRNA *type = srna_value_by_custom_data_layer_type(data_type);
  *r_ptr = BLR_pointer_create_with_parent(iter.parent, type, rna_iterator_array_get(&iter));
  rna_iterator_array_end(&iter);
  return true;
}

/**
 * We don't know which attribute is changed exactly at this point, so we tag the geometry assuming
 * any attribute may have changed.
 */
static void tag_any_attribute_changed(ID *id)
{
  switch (GS(id->name)) {
    case ID_CV: {
      Curves *curves = id_cast<Curves *>(id);
      curves->geometry.wrap().tag_topology_changed();
      break;
    }
    case ID_ME: {
      Mesh *mesh = id_cast<Mesh *>(id);
      mesh->tag_topology_changed();
      break;
    }
    case ID_PT: {
      PointCloud *pointcloud = id_cast<PointCloud *>(id);
      pointcloud->tag_positions_changed();
      pointcloud->tag_radii_changed();
      break;
    }
    case ID_GP: {
      GreasePencil *grease_pencil = id_cast<GreasePencil *>(id);
      for (GreasePencilDrawingBase *drawing_base : grease_pencil->drawings()) {
        if (drawing_base->type == GP_DRAWING) {
          bke::greasepencil::Drawing &drawing =
              reinterpret_cast<GreasePencilDrawing *>(drawing_base)->wrap();
          drawing.tag_topology_changed();
        }
      }
      break;
    }
    default: {
      break;
    }
  }
}

static void rna_Attribute_update_data(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  ID *id = ptr->owner_id;

  /* cheating way for importers to avoid slow updates */
  if (id->us > 0) {
    tag_any_attribute_changed(id);
    DEG_id_tag_update(id, 0);
    WM_main_add_notifier(NC_GEOM | ND_DATA, id);
  }
}

/* Color Attribute */

static void rna_ByteColorAttributeValue_color_get(PointerRNA *ptr, float *values)
{
  MLoopCol *mlcol = static_cast<MLoopCol *>(ptr->data);
  srgb_to_linearrgb_uchar4(values, &mlcol->r);
  IMB_colormanagement_rec709_to_scene_linear(values, values);
}

static void rna_ByteColorAttributeValue_color_set(PointerRNA *ptr, const float *values)
{
  MLoopCol *mlcol = static_cast<MLoopCol *>(ptr->data);
  float rec709[4];
  IMB_colormanagement_scene_linear_to_rec709(rec709, values);
  rec709[3] = values[3];
  linearrgb_to_srgb_uchar4(&mlcol->r, values);
}

static void rna_ByteColorAttributeValue_color_srgb_get(PointerRNA *ptr, float *values)
{
  MLoopCol *col = static_cast<MLoopCol *>(ptr->data);
  values[0] = col->r / 255.0f;
  values[1] = col->g / 255.0f;
  values[2] = col->b / 255.0f;
  values[3] = col->a / 255.0f;
}

static void rna_ByteColorAttributeValue_color_srgb_set(PointerRNA *ptr, const float *values)
{
  MLoopCol *col = static_cast<MLoopCol *>(ptr->data);
  col->r = round_fl_to_uchar_clamp(values[0] * 255.0f);
  col->g = round_fl_to_uchar_clamp(values[1] * 255.0f);
  col->b = round_fl_to_uchar_clamp(values[2] * 255.0f);
  col->a = round_fl_to_uchar_clamp(values[3] * 255.0f);
}

static void rna_FloatColorAttributeValue_color_srgb_get(PointerRNA *ptr, float *values)
{
  MPropCol *col = static_cast<MPropCol *>(ptr->data);
  IMB_colormanagement_scene_linear_to_srgb_v3(values, col->color);
  values[3] = col->color[3];
}

static void rna_FloatColorAttributeValue_color_srgb_set(PointerRNA *ptr, const float *values)
{
  MPropCol *col = static_cast<MPropCol *>(ptr->data);
  IMB_colormanagement_srgb_to_scene_linear_v3(col->color, values);
  col->color[3] = values[3];
}

/* String Attribute */

static void rna_StringAttributeValue_s_get(PointerRNA *ptr, char *value)
{
  const MStringProperty *mstring = static_cast<const MStringProperty *>(ptr->data);
  const int len = std::min<int>(mstring->s_len, sizeof(mstring->s) - 1);
  memcpy(value, mstring->s, len);
  /* RNA accessors require this. */
  value[len] = '\0';
}

static int rna_StringAttributeValue_s_length(PointerRNA *ptr)
{
  const MStringProperty *mstring = static_cast<const MStringProperty *>(ptr->data);
  const int len = std::min<int>(mstring->s_len, sizeof(mstring->s) - 1);
  return len;
}

static void rna_StringAttributeValue_s_set(PointerRNA *ptr, const char *value)
{
  /* NOTE: RNA does not support byte-strings which contain null bytes.
   * If `PROP_BYTESTRING` supported this then a value & length could be passed in
   * and `MStringProperty` could be set with values to include null bytes. */
  MStringProperty *mstring = static_cast<MStringProperty *>(ptr->data);
  mstring->s_len = BLD_strnlen(value, sizeof(MStringProperty::s));
  memcpy(mstring->s, value, mstring->s_len);
}

/* Attribute Group */

static PointerRNA rna_AttributeGroupID_new(
    ID *id, ReportList *reports, const char *name, const int type, const int domain)
{
  AttributeOwner owner = AttributeOwner::from_id(id);
  if (owner.type() == AttributeOwnerType::Mesh) {
    Mesh *mesh = owner.get_mesh();
    if (BMesh *bm = BLK_editmesh_bmesh_get_for_write(mesh)) {
      CustomDataLayer *layer = BLK_attribute_new(
          *mesh, *bm, name, eCustomDataType(type), AttrDomain(domain), reports);
      if (!layer) {
        return {};
      }

      if ((GS(id->name) == ID_ME)) {
        Mesh *mesh = id_cast<Mesh *>(id);
        if (ELEM(layer->type, CD_PROP_COLOR, CD_PROP_BYTE_COLOR)) {
          if (!mesh->active_color_attribute) {
            mesh->active_color_attribute = BLD_strdup(layer->name);
          }
          if (!mesh->default_color_attribute) {
            mesh->default_color_attribute = BLD_strdup(layer->name);
          }
        }
        if (ELEM(layer->type, CD_PROP_FLOAT2)) {
          if (mesh->active_uv_map_name().is_empty()) {
            mesh->uv_maps_active_set(layer->name);
          }
          if (mesh->default_uv_map_name().is_empty()) {
            mesh->uv_maps_default_set(layer->name);
          }
        }
      }

      DEG_id_tag_update(id, ID_RECALC_GEOMETRY);
      WM_main_add_notifier(NC_GEOM | ND_DATA, id);

      PointerRNA ptr = BLR_pointer_create_discrete(id, BLR_Attribute, layer);
      return ptr;
    }
  }

  const bke::AttributeAccessor accessor = *owner.get_accessor();
  if (!accessor.domain_supported(AttrDomain(domain))) {
    BLK_report(reports, RPT_ERROR, "Attribute domain not supported by this geometry type");
    return {};
  }
  const int domain_size = accessor.domain_size(AttrDomain(domain));

  bke::AttributeStorage &attributes = *owner.get_storage();
  const CPPType &cpp_type = *bke::custom_data_type_to_cpp_type(eCustomDataType(type));
  bke::Attribute &attr = attributes.add(
      BLK_attribute_calc_unique_name(owner, name),
      AttrDomain(domain),
      *bke::custom_data_type_to_attr_type(eCustomDataType(type)),
      bke::Attribute::ArrayData::from_default_value(cpp_type, domain_size));

  if (owner.type() == AttributeOwnerType::Mesh) {
    Mesh *mesh = owner.get_mesh();
    if (ELEM(attr.data_type(), bke::AttrType::ColorFloat, bke::AttrType::ColorByte)) {
      if (!mesh->active_color_attribute) {
        BLK_id_attributes_active_color_set(id, attr.name());
      }
      if (!mesh->default_color_attribute) {
        BLK_id_attributes_default_color_set(id, attr.name());
      }
    }
    if (ELEM(attr.data_type(), bke::AttrType::Float2)) {
      if (mesh->active_uv_map_name().is_empty()) {
        mesh->uv_maps_active_set(attr.name());
      }
      if (mesh->default_uv_map_name().is_empty()) {
        mesh->uv_maps_default_set(attr.name());
      }
    }
  }

  DEG_id_tag_update(id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_GEOM | ND_DATA, id);

  return BLR_pointer_create_discrete(id, BLR_Attribute, &attr);
}

static void rna_AttributeGroupID_remove(ID *id, ReportList *reports, PointerRNA *attribute_ptr)
{
  AttributeOwner owner = AttributeOwner::from_id(id);
  if (owner.type() == AttributeOwnerType::Mesh) {
    const Mesh *mesh = owner.get_mesh();
    if (mesh->runtime->edit_mesh) {
      const CustomDataLayer *layer = static_cast<const CustomDataLayer *>(attribute_ptr->data);
      BLK_attribute_remove(owner, layer->name, reports);
      attribute_ptr->invalidate();

      DEG_id_tag_update(id, ID_RECALC_GEOMETRY);
      WM_main_add_notifier(NC_GEOM | ND_DATA, id);
      return;
    }
  }

  const bke::Attribute *attr = static_cast<const bke::Attribute *>(attribute_ptr->data);
  if (BLK_attribute_required(owner, attr->name())) {
    BLK_report(reports, RPT_ERROR, "Attribute is required and cannot be removed");
    return;
  }

  bke::MutableAttributeAccessor accessor = *owner.get_accessor();
  accessor.remove(attr->name());
  attribute_ptr->invalidate();

  DEG_id_tag_update(id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_GEOM | ND_DATA, id);
}

void rna_AttributeGroup_iterator_begin(CollectionPropertyIterator *iter,
                                       PointerRNA *ptr,
                                       const AttrDomainMask domain_mask,
                                       const eCustomDataMask cd_type_mask,
                                       const bool include_anonymous)
{
  memset(&iter->internal.array, 0, sizeof(iter->internal.array));
  AttributeOwner owner = owner_from_pointer_rna(ptr);
  if (owner.type() == AttributeOwnerType::Mesh) {
    Mesh *mesh = owner.get_mesh();
    if (BMesh *bm = const_cast<BMesh *>(BLK_editmesh_bmesh_get(mesh))) {
      Vector<CustomDataLayer *, 16> layers;
      const auto add_layers = [&](CustomData &data) {
        for (CustomDataLayer &layer : MutableSpan(data.layers, data.totlayer)) {
          if (!(CD_TYPE_AS_MASK(eCustomDataType(layer.type)) & cd_type_mask)) {
            continue;
          }
          if (!include_anonymous && bke::attribute_name_is_anonymous(layer.name)) {
            continue;
          }
          layers.append(&layer);
        }
      };
      if (domain_mask & ATTR_DOMAIN_MASK_POINT) {
        add_layers(bm->vdata);
      }
      if (domain_mask & ATTR_DOMAIN_MASK_EDGE) {
        add_layers(bm->edata);
      }
      if (domain_mask & ATTR_DOMAIN_MASK_FACE) {
        add_layers(bm->pdata);
      }
      if (domain_mask & ATTR_DOMAIN_MASK_CORNER) {
        add_layers(bm->ldata);
      }
      VectorData data = layers.release();
      rna_iterator_array_begin(
          iter, ptr, data.data, sizeof(CustomDataLayer *), data.size, true, nullptr);
      return;
    }
  }

  bke::AttributeStorage &storage = *owner.get_storage();
  Vector<bke::Attribute *, 16> attributes;
  for (bke::Attribute &attr : storage) {
    if (!(ATTR_DOMAIN_AS_MASK(attr.domain()) & domain_mask)) {
      continue;
    }
    if (!(CD_TYPE_AS_MASK(*bke::attr_type_to_custom_data_type(attr.data_type())) & cd_type_mask)) {
      continue;
    }
    if (!include_anonymous && bke::attribute_name_is_anonymous(attr.name())) {
      continue;
    }
    attributes.append(&attr);
  }
  VectorData data = attributes.release();
  rna_iterator_array_begin(
      iter, ptr, data.data, sizeof(bke::Attribute *), data.size, true, nullptr);
}

void rna_AttributeGroup_iterator_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  rna_AttributeGroup_iterator_begin(iter, ptr, ATTR_DOMAIN_MASK_ALL, CD_MASK_PROP_ALL, true);
}

PointerRNA rna_AttributeGroup_iterator_get(CollectionPropertyIterator *iter)
{
  AttributeOwner owner = owner_from_pointer_rna(&iter->parent);
  if (owner.type() == AttributeOwnerType::Mesh) {
    Mesh *mesh = owner.get_mesh();
    if (mesh->runtime->edit_mesh) {
      CustomDataLayer *layer = *static_cast<CustomDataLayer **>(rna_iterator_array_get(iter));
      StructRNA *type = srna_by_custom_data_layer_type(eCustomDataType(layer->type));
      if (type == nullptr) {
        return {};
      }
      return BLR_pointer_create_with_parent(iter->parent, type, layer);
    }
  }

  bke::Attribute *attr = *static_cast<bke::Attribute **>(rna_iterator_array_get(iter));
  const eCustomDataType data_type = *bke::attr_type_to_custom_data_type(attr->data_type());
  StructRNA *type = srna_by_custom_data_layer_type(data_type);
  return BLR_pointer_create_with_parent(iter->parent, type, attr);
}

void rna_AttributeGroup_color_iterator_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  rna_AttributeGroup_iterator_begin(iter, ptr, ATTR_DOMAIN_MASK_COLOR, CD_MASK_COLOR_ALL, true);
}

int rna_AttributeGroup_color_length(PointerRNA *ptr)
{
  AttributeOwner owner = owner_from_pointer_rna(ptr);
  return BLK_attributes_length(owner, ATTR_DOMAIN_MASK_COLOR, CD_MASK_COLOR_ALL);
}

int rna_AttributeGroup_length(PointerRNA *ptr)
{
  AttributeOwner owner = owner_from_pointer_rna(ptr);
  return BLK_attributes_length(owner, ATTR_DOMAIN_MASK_ALL, CD_MASK_PROP_ALL);
}

PointerRNA rna_AttributeGroup_lookup_string(const PointerRNA &ptr,
                                            const StringRef key,
                                            AttrDomainMask domain_mask,
                                            eCustomDataMask cd_type_mask)
{
  AttributeOwner owner = owner_from_pointer_rna(&ptr);
  if (owner.type() == AttributeOwnerType::Mesh) {
    const Mesh *mesh = owner.get_mesh();
    if (const BMesh *bm = BLK_editmesh_bmesh_get(mesh)) {
      const BMDataLayerLookup attr = BM_data_layer_lookup(*bm, key);
      if (!attr) {
        return {};
      }
      if (!(CD_TYPE_AS_MASK(*bke::attr_type_to_custom_data_type(attr.type)) & cd_type_mask)) {
        return {};
      }
      if (!(ATTR_DOMAIN_AS_MASK(attr.domain) & domain_mask)) {
        return {};
      }
      PointerRNA result;
      rna_pointer_create_with_ancestors(
          ptr, BLR_Attribute, const_cast<CustomDataLayer *>(attr.layer), result);
      return result;
    }
  }

  bke::AttributeStorage &storage = *owner.get_storage();
  bke::Attribute *attr = storage.lookup(key);
  if (!attr) {
    return {};
  }
  if (!(ATTR_DOMAIN_AS_MASK(attr->domain()) & domain_mask)) {
    return {};
  }
  if (!(CD_TYPE_AS_MASK(*bke::attr_type_to_custom_data_type(attr->data_type())) & cd_type_mask)) {
    return {};
  }
  PointerRNA result;
  rna_pointer_create_with_ancestors(ptr, BLR_Attribute, attr, result);
  return result;
}

bool rna_AttributeGroup_lookup_string(PointerRNA *ptr, const char *key, PointerRNA *r_ptr)
{
  *r_ptr = rna_AttributeGroup_lookup_string(*ptr, key, ATTR_DOMAIN_MASK_ALL, CD_MASK_PROP_ALL);
  return *r_ptr;
}

static int rna_AttributeGroupID_active_index_get(PointerRNA *ptr)
{
  AttributeOwner owner = AttributeOwner::from_id(ptr->owner_id);
  return *BLK_attributes_active_index_p(owner);
}

static PointerRNA rna_AttributeGroupID_active_get(PointerRNA *ptr)
{
  AttributeOwner owner = AttributeOwner::from_id(ptr->owner_id);
  const std::optional<StringRef> name = BLK_attributes_active_name_get(owner);
  if (!name) {
    return {};
  }
  return rna_AttributeGroup_lookup_string(*ptr, *name, ATTR_DOMAIN_MASK_ALL, CD_MASK_PROP_ALL);
}

static void rna_AttributeGroupID_active_set(PointerRNA *ptr,
                                            PointerRNA attribute_ptr,
                                            ReportList * /*reports*/)
{
  AttributeOwner owner = AttributeOwner::from_id(ptr->owner_id);
  if (owner.type() == AttributeOwnerType::Mesh) {
    const Mesh *mesh = owner.get_mesh();
    if (mesh->runtime->edit_mesh) {
      CustomDataLayer *layer = static_cast<CustomDataLayer *>(attribute_ptr.data);
      if (layer) {
        BLK_attributes_active_set(owner, layer->name);
      }
      else {
        BLK_attributes_active_clear(owner);
      }
      return;
    }
  }

  bke::Attribute *attr = attribute_ptr.data_as<bke::Attribute>();
  if (!attr) {
    BLK_attributes_active_clear(owner);
    return;
  }

  BLK_attributes_active_set(owner, attr->name());
}

static void rna_AttributeGroupID_active_index_set(PointerRNA *ptr, int value)
{
  AttributeOwner owner = AttributeOwner::from_id(ptr->owner_id);
  *BLK_attributes_active_index_p(owner) = std::max(-1, value);
}

static void rna_AttributeGroupID_active_index_range(
    PointerRNA *ptr, int *min, int *max, int *softmin, int *softmax)
{
  *min = -1;
  *max = rna_AttributeGroup_length(ptr);

  *softmin = *min;
  *softmax = *max;
}

static void rna_AttributeGroup_update_active(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  rna_Attribute_update_data(bmain, scene, ptr);
}

static void rna_AttributeGroup_update_active_color(Main * /*bmain*/,
                                                   Scene * /*scene*/,
                                                   PointerRNA *ptr)
{
  ID *id = ptr->owner_id;

  /* Cheating way for importers to avoid slow updates. */
  if (id->us > 0) {
    DEG_id_tag_update(id, 0);
    WM_main_add_notifier(NC_GEOM | ND_DATA, id);
  }
}

static int rna_AttributeGroupID_domain_size(ID *id, const int domain)
{
  AttributeOwner owner = AttributeOwner::from_id(id);
  if (owner.type() == AttributeOwnerType::Mesh) {
    const Mesh *mesh = owner.get_mesh();
    if (mesh->runtime->edit_mesh) {
      return BLK_attribute_domain_size(owner, domain);
    }
  }

  bke::AttributeAccessor attributes = *owner.get_accessor();
  return attributes.domain_size(bke::AttrDomain(domain));
}

static PointerRNA rna_AttributeGroupMesh_active_color_get(PointerRNA *ptr)
{
  return rna_AttributeGroup_lookup_string(
      *ptr,
      BLK_id_attributes_active_color_name(ptr->owner_id).value_or(""),
      ATTR_DOMAIN_MASK_COLOR,
      CD_MASK_COLOR_ALL);
}

static void rna_AttributeGroupMesh_active_color_set(PointerRNA *ptr,
                                                    PointerRNA attribute_ptr,
                                                    ReportList * /*reports*/)
{
  if (!attribute_ptr) {
    BLK_id_attributes_active_color_clear(ptr->owner_id);
    return;
  }
  BLK_id_attributes_active_color_set(ptr->owner_id, rna_Attribute_name_get(attribute_ptr));
}

static int rna_AttributeGroupMesh_active_color_index_get(PointerRNA *ptr)
{
  AttributeOwner owner = AttributeOwner::from_id(ptr->owner_id);
  return BLK_attribute_to_index(owner,
                                BLK_id_attributes_active_color_name(ptr->owner_id).value_or(""),
                                ATTR_DOMAIN_MASK_COLOR,
                                CD_MASK_COLOR_ALL);
}

static void rna_AttributeGroupMesh_active_color_index_set(PointerRNA *ptr, int value)
{
  AttributeOwner owner = AttributeOwner::from_id(ptr->owner_id);
  const std::optional<StringRef> name = BLK_attribute_from_index(
      owner, value, ATTR_DOMAIN_MASK_COLOR, CD_MASK_COLOR_ALL);
  if (!name) {
    fprintf(stderr, "%s: error setting active color index to %d\n", __func__, value);
    return;
  }
  BLK_id_attributes_active_color_set(ptr->owner_id, name);
}

static void rna_AttributeGroupMesh_active_color_index_range(
    PointerRNA *ptr, int *min, int *max, int *softmin, int *softmax)
{
  AttributeOwner owner = AttributeOwner::from_id(ptr->owner_id);
  *min = 0;
  *max = BLK_attributes_length(owner, ATTR_DOMAIN_MASK_COLOR, CD_MASK_COLOR_ALL);

  *softmin = *min;
  *softmax = *max;
}

static int rna_AttributeGroupMesh_render_color_index_get(PointerRNA *ptr)
{
  AttributeOwner owner = AttributeOwner::from_id(ptr->owner_id);
  return BLK_attribute_to_index(owner,
                                BLK_id_attributes_default_color_name(ptr->owner_id).value_or(""),
                                ATTR_DOMAIN_MASK_COLOR,
                                CD_MASK_COLOR_ALL);
}

static void rna_AttributeGroupMesh_render_color_index_set(PointerRNA *ptr, int value)
{
  AttributeOwner owner = AttributeOwner::from_id(ptr->owner_id);
  const std::optional<StringRef> name = BLK_attribute_from_index(
      owner, value, ATTR_DOMAIN_MASK_COLOR, CD_MASK_COLOR_ALL);
  if (!name) {
    fprintf(stderr, "%s: error setting render color index to %d\n", __func__, value);
    return;
  }
  BLK_id_attributes_default_color_set(ptr->owner_id, name);
}

static void rna_AttributeGroupMesh_render_color_index_range(
    PointerRNA *ptr, int *min, int *max, int *softmin, int *softmax)
{
  AttributeOwner owner = AttributeOwner::from_id(ptr->owner_id);
  *min = 0;
  *max = BLK_attributes_length(owner, ATTR_DOMAIN_MASK_COLOR, CD_MASK_COLOR_ALL);

  *softmin = *min;
  *softmax = *max;
}

static void rna_AttributeGroupMesh_default_color_name_get(PointerRNA *ptr, char *value)
{
  const ID *id = ptr->owner_id;
  const StringRef name = BLK_id_attributes_default_color_name(id).value_or("");
  name.copy_unsafe(value);
}

static int rna_AttributeGroupMesh_default_color_name_length(PointerRNA *ptr)
{
  const ID *id = ptr->owner_id;
  const StringRef name = BLK_id_attributes_default_color_name(id).value_or("");
  return name.size();
}

static void rna_AttributeGroupMesh_default_color_name_set(PointerRNA *ptr, const char *value)
{
  ID *id = ptr->owner_id;
  if (GS(id->name) == ID_ME) {
    Mesh *mesh = id_cast<Mesh *>(id);
    MEM_SAFE_DELETE(mesh->default_color_attribute);
    if (value[0]) {
      mesh->default_color_attribute = BLD_strdup(value);
    }
  }
}

static void rna_AttributeGroupMesh_active_color_name_get(PointerRNA *ptr, char *value)
{
  const ID *id = ptr->owner_id;
  const StringRef name = BLK_id_attributes_active_color_name(id).value_or("");
  name.copy_unsafe(value);
}

static int rna_AttributeGroupMesh_active_color_name_length(PointerRNA *ptr)
{
  const ID *id = ptr->owner_id;
  const StringRef name = BLK_id_attributes_active_color_name(id).value_or("");
  return name.size();
}

static void rna_AttributeGroupMesh_active_color_name_set(PointerRNA *ptr, const char *value)
{
  ID *id = ptr->owner_id;
  if (GS(id->name) == ID_ME) {
    Mesh *mesh = id_cast<Mesh *>(id);
    MEM_SAFE_DELETE(mesh->active_color_attribute);
    if (value[0]) {
      mesh->active_color_attribute = BLD_strdup(value);
    }
  }
}

static PointerRNA rna_AttributeGroupGreasePencilDrawing_new(ID *grease_pencil_id,
                                                            GreasePencilDrawing *drawing,
                                                            ReportList *reports,
                                                            const char *name,
                                                            const int type,
                                                            const int domain)
{
  AttributeOwner owner = AttributeOwner(AttributeOwnerType::GreasePencilDrawing, drawing);
  const bke::AttributeAccessor accessor = *owner.get_accessor();
  if (!accessor.domain_supported(AttrDomain(domain))) {
    BLK_report(reports, RPT_ERROR, "Attribute domain not supported by this geometry type");
    return {};
  }
  const int domain_size = accessor.domain_size(AttrDomain(domain));

  bke::AttributeStorage &attributes = *owner.get_storage();
  const CPPType &cpp_type = *bke::custom_data_type_to_cpp_type(eCustomDataType(type));
  bke::Attribute &attr = attributes.add(
      attributes.unique_name_calc(name),
      AttrDomain(domain),
      *bke::custom_data_type_to_attr_type(eCustomDataType(type)),
      bke::Attribute::ArrayData::from_default_value(cpp_type, domain_size));

  DEG_id_tag_update(grease_pencil_id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_GEOM | ND_DATA, grease_pencil_id);

  return BLR_pointer_create_discrete(grease_pencil_id, BLR_Attribute, &attr);
}

static void rna_AttributeGroupGreasePencilDrawing_remove(ID *grease_pencil_id,
                                                         GreasePencilDrawing *drawing,
                                                         ReportList *reports,
                                                         PointerRNA *attribute_ptr)
{
  AttributeOwner owner = AttributeOwner(AttributeOwnerType::GreasePencilDrawing, drawing);
  const bke::Attribute *attr = static_cast<const bke::Attribute *>(attribute_ptr->data);
  if (BLK_attribute_required(owner, attr->name())) {
    BLK_report(reports, RPT_ERROR, "Attribute is required and cannot be removed");
    return;
  }

  bke::MutableAttributeAccessor accessor = *owner.get_accessor();
  accessor.remove(attr->name());
  attribute_ptr->invalidate();

  DEG_id_tag_update(grease_pencil_id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_GEOM | ND_DATA, grease_pencil_id);
}

static PointerRNA rna_AttributeGroupGreasePencilDrawing_active_get(PointerRNA *ptr)
{
  GreasePencilDrawing *drawing = static_cast<GreasePencilDrawing *>(ptr->data);
  AttributeOwner owner = AttributeOwner(AttributeOwnerType::GreasePencilDrawing, drawing);
  const std::optional<StringRef> name = BLK_attributes_active_name_get(owner);
  if (!name) {
    return {};
  }
  bke::AttributeStorage &storage = *owner.get_storage();
  bke::Attribute *attr = storage.lookup(*name);
  return BLR_pointer_create_discrete(ptr->owner_id, BLR_Attribute, attr);
}

static void rna_AttributeGroupGreasePencilDrawing_active_set(PointerRNA *ptr,
                                                             PointerRNA attribute_ptr,
                                                             ReportList * /*reports*/)
{
  GreasePencilDrawing *drawing = static_cast<GreasePencilDrawing *>(ptr->data);
  AttributeOwner owner = AttributeOwner(AttributeOwnerType::GreasePencilDrawing, drawing);
  if (!attribute_ptr) {
    BLK_attributes_active_clear(owner);
    return;
  }
  BLK_attributes_active_set(owner, rna_Attribute_name_get(attribute_ptr));
}

static bool rna_AttributeGroupGreasePencilDrawing_active_poll(PointerRNA *ptr,
                                                              const PointerRNA value)
{
  AttributeOwner owner = owner_from_attribute_pointer_rna(const_cast<PointerRNA *>(&value));
  return owner.is_valid() && owner.type() == AttributeOwnerType::GreasePencilDrawing &&
         owner.get_grease_pencil_drawing() == static_cast<GreasePencilDrawing *>(ptr->data);
}

static int rna_AttributeGroupGreasePencilDrawing_active_index_get(PointerRNA *ptr)
{
  GreasePencilDrawing *drawing = static_cast<GreasePencilDrawing *>(ptr->data);
  AttributeOwner owner = AttributeOwner(AttributeOwnerType::GreasePencilDrawing, drawing);
  return *BLK_attributes_active_index_p(owner);
}

static void rna_AttributeGroupGreasePencilDrawing_active_index_set(PointerRNA *ptr, int value)
{
  GreasePencilDrawing *drawing = static_cast<GreasePencilDrawing *>(ptr->data);
  AttributeOwner owner = AttributeOwner(AttributeOwnerType::GreasePencilDrawing, drawing);
  *BLK_attributes_active_index_p(owner) = std::max(-1, value);
}

static void rna_AttributeGroupGreasePencilDrawing_active_index_range(
    PointerRNA *ptr, int *min, int *max, int *softmin, int *softmax)
{
  GreasePencilDrawing *drawing = static_cast<GreasePencilDrawing *>(ptr->data);
  AttributeOwner owner = AttributeOwner(AttributeOwnerType::GreasePencilDrawing, drawing);
  *min = -1;
  *max = owner.get_storage()->count();

  *softmin = *min;
  *softmax = *max;
}

static int rna_AttributeGroupGreasePencilDrawing_domain_size(GreasePencilDrawing *drawing,
                                                             const int domain)
{
  AttributeOwner owner = AttributeOwner(AttributeOwnerType::GreasePencilDrawing, drawing);
  return owner.get_accessor()->domain_size(bke::AttrDomain(domain));
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_attribute_float(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "FloatAttribute", "Attribute");
  BLR_def_struct_ui_text(
      srna, "Float Attribute", "Geometry attribute that stores floating-point values");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "FloatAttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  srna = BLR_def_struct(brna, "FloatAttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "MFloatProperty");
  BLR_def_struct_ui_text(
      srna, "Float Attribute Value", "Floating-point value in geometry attribute");
  prop = BLR_def_property(srna, "value", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "f");
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute_float_vector(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* Float Vector Attribute */
  srna = BLR_def_struct(brna, "FloatVectorAttribute", "Attribute");
  BLR_def_struct_ui_text(
      srna, "Float Vector Attribute", "Geometry attribute that stores floating-point 3D vectors");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "FloatVectorAttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  /* Float Vector Attribute Value */
  srna = BLR_def_struct(brna, "FloatVectorAttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "vec3f");
  BLR_def_struct_ui_text(
      srna, "Float Vector Attribute Value", "Vector value in geometry attribute");

  prop = BLR_def_property(srna, "vector", PROP_FLOAT, PROP_DIRECTION);
  BLR_def_property_ui_text(prop, "Vector", "3D vector");
  BLR_def_property_float_sdna(prop, nullptr, "x");
  BLR_def_property_array(prop, 3);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute_float_color(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* Float Color Attribute */
  srna = BLR_def_struct(brna, "FloatColorAttribute", "Attribute");
  BLR_def_struct_ui_text(srna,
                         "Float Color Attribute",
                         "Geometry attribute that stores RGBA colors as floating-point values "
                         "using 32-bits per channel");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "FloatColorAttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  /* Float Color Attribute Value */
  srna = BLR_def_struct(brna, "FloatColorAttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "MPropCol");
  BLR_def_struct_ui_text(srna, "Float Color Attribute Value", "Color value in geometry attribute");

  prop = BLR_def_property(srna, "color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_ui_text(prop, "Color", "RGBA color in scene linear color space");
  BLR_def_property_float_sdna(prop, nullptr, "color");
  BLR_def_property_array(prop, 4);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  prop = BLR_def_property(srna, "color_srgb", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_ui_text(prop, "Color", "RGBA color in sRGB color space");
  BLR_def_property_float_sdna(prop, nullptr, "color");
  BLR_def_property_array(prop, 4);
  BLR_def_property_float_funcs(prop,
                               "rna_FloatColorAttributeValue_color_srgb_get",
                               "rna_FloatColorAttributeValue_color_srgb_set",
                               nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute_byte_color(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* Byte Color Attribute */
  srna = BLR_def_struct(brna, "ByteColorAttribute", "Attribute");
  BLR_def_struct_ui_text(srna,
                         "Byte Color Attribute",
                         "Geometry attribute that stores RGBA colors as positive integer values "
                         "using 8-bits per channel");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "ByteColorAttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  /* Byte Color Attribute Value */
  srna = BLR_def_struct(brna, "ByteColorAttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "MLoopCol");
  BLR_def_struct_ui_text(srna, "Byte Color Attribute Value", "Color value in geometry attribute");

  prop = BLR_def_property(srna, "color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_array(prop, 4);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_float_funcs(prop,
                               "rna_ByteColorAttributeValue_color_get",
                               "rna_ByteColorAttributeValue_color_set",
                               nullptr);
  BLR_def_property_ui_text(prop, "Color", "RGBA color in scene linear color space");
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  prop = BLR_def_property(srna, "color_srgb", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_array(prop, 4);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_float_funcs(prop,
                               "rna_ByteColorAttributeValue_color_srgb_get",
                               "rna_ByteColorAttributeValue_color_srgb_set",
                               nullptr);
  BLR_def_property_ui_text(prop, "Color", "RGBA color in sRGB color space");
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute_int(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "IntAttribute", "Attribute");
  BLR_def_struct_ui_text(
      srna, "Integer Attribute", "Geometry attribute that stores integer values");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "IntAttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  srna = BLR_def_struct(brna, "IntAttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "MIntProperty");
  BLR_def_struct_ui_text(srna, "Integer Attribute Value", "Integer value in geometry attribute");
  prop = BLR_def_property(srna, "value", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "i");
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute_string(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "StringAttribute", "Attribute");
  BLR_def_struct_ui_text(srna, "String Attribute", "Geometry attribute that stores strings");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "StringAttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  srna = BLR_def_struct(brna, "StringAttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "MStringProperty");
  BLR_def_struct_ui_text(srna, "String Attribute Value", "String value in geometry attribute");
  prop = BLR_def_property(srna, "value", PROP_STRING, PROP_BYTESTRING);
  BLR_def_property_string_sdna(prop, nullptr, "s");
  BLR_def_property_string_funcs(prop,
                                "rna_StringAttributeValue_s_get",
                                "rna_StringAttributeValue_s_length",
                                "rna_StringAttributeValue_s_set");
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute_bool(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "BoolAttribute", "Attribute");
  BLR_def_struct_ui_text(srna, "Bool Attribute", "Geometry attribute that stores booleans");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "BoolAttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  srna = BLR_def_struct(brna, "BoolAttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "MBoolProperty");
  BLR_def_struct_ui_text(srna, "Bool Attribute Value", "Bool value in geometry attribute");
  prop = BLR_def_property(srna, "value", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "b", 0);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute_int8(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ByteIntAttribute", "Attribute");
  BLR_def_struct_ui_text(
      srna, "8-bit Integer Attribute", "Geometry attribute that stores 8-bit integers");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "ByteIntAttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  srna = BLR_def_struct(brna, "ByteIntAttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "MInt8Property");
  BLR_def_struct_ui_text(
      srna, "8-bit Integer Attribute Value", "8-bit value in geometry attribute");
  prop = BLR_def_property(srna, "value", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "i");
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute_short2(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "Short2Attribute", "Attribute");
  BLR_def_struct_ui_text(srna,
                         "2D 16-Bit Integer Vector Attribute",
                         "Geometry attribute that stores 2D integer vectors");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "Short2AttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  srna = BLR_def_struct(brna, "Short2AttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "vec2s");
  BLR_def_struct_ui_text(
      srna, "2D 16-Bit Integer Vector Attribute Value", "2D value in geometry attribute");

  prop = BLR_def_property(srna, "value", PROP_INT, PROP_NONE);
  BLR_def_property_ui_text(prop, "Vector", "2D vector");
  BLR_def_property_int_sdna(prop, nullptr, "x");
  BLR_def_property_array(prop, 2);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute_int2(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "Int2Attribute", "Attribute");
  BLR_def_struct_ui_text(
      srna, "2D Integer Vector Attribute", "Geometry attribute that stores 2D integer vectors");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "Int2AttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  srna = BLR_def_struct(brna, "Int2AttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "vec2i");
  BLR_def_struct_ui_text(
      srna, "2D Integer Vector Attribute Value", "2D value in geometry attribute");

  prop = BLR_def_property(srna, "value", PROP_INT, PROP_NONE);
  BLR_def_property_ui_text(prop, "Vector", "2D vector");
  BLR_def_property_int_sdna(prop, nullptr, "x");
  BLR_def_property_array(prop, 2);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute_quaternion(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "QuaternionAttribute", "Attribute");
  BLR_def_struct_ui_text(srna, "Quaternion Attribute", "Geometry attribute that stores rotation");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "QuaternionAttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  srna = BLR_def_struct(brna, "QuaternionAttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "vec4f");
  BLR_def_struct_ui_text(
      srna, "Quaternion Attribute Value", "Rotation value in geometry attribute");

  prop = BLR_def_property(srna, "value", PROP_FLOAT, PROP_NONE);
  BLR_def_property_ui_text(prop, "Value", "Quaternion");
  BLR_def_property_float_sdna(prop, nullptr, "x");
  BLR_def_property_array(prop, 4);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute_float4x4(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "Float4x4Attribute", "Attribute");
  BLR_def_struct_ui_text(
      srna, "4x4 Matrix Attribute", "Geometry attribute that stores a 4 by 4 float matrix");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "Float4x4AttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  srna = BLR_def_struct(brna, "Float4x4AttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "mat4x4f");
  BLR_def_struct_ui_text(srna, "Matrix Attribute Value", "Matrix value in geometry attribute");

  prop = BLR_def_property(srna, "value", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_ui_text(prop, "Value", "Matrix");
  BLR_def_property_float_sdna(prop, nullptr, "value");
  BLR_def_property_multi_array(prop, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute_float2(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* Float2 Attribute */
  srna = BLR_def_struct(brna, "Float2Attribute", "Attribute");
  BLR_def_struct_ui_text(
      srna, "Float2 Attribute", "Geometry attribute that stores floating-point 2D vectors");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "Float2AttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  /* Float2 Attribute Value */
  srna = BLR_def_struct(brna, "Float2AttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "vec2f");
  BLR_def_struct_ui_text(srna, "Float2 Attribute Value", "2D Vector value in geometry attribute");

  prop = BLR_def_property(srna, "vector", PROP_FLOAT, PROP_DIRECTION);
  BLR_def_property_ui_text(prop, "Vector", "2D vector");
  BLR_def_property_float_sdna(prop, nullptr, "x");
  BLR_def_property_array(prop, 2);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute_float4(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* Float4 Attribute */
  srna = BLR_def_struct(brna, "Float4Attribute", "Attribute");
  BLR_def_struct_ui_text(
      srna, "Float4 Attribute", "Geometry attribute that stores floating-point 4D vectors");

  prop = BLR_def_property(srna, "data", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "Float4AttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Attribute_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Attribute_data_length",
                                    "rna_Attribute_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");

  /* Float4 Attribute Value */
  srna = BLR_def_struct(brna, "Float4AttributeValue", nullptr);
  BLR_def_struct_sdna(srna, "vec4f");
  BLR_def_struct_ui_text(srna, "Float4 Attribute Value", "4D Vector value in geometry attribute");

  prop = BLR_def_property(srna, "vector", PROP_FLOAT, PROP_DIRECTION);
  BLR_def_property_ui_text(prop, "Vector", "4D vector");
  BLR_def_property_float_sdna(prop, nullptr, "x");
  BLR_def_property_array(prop, 4);
  BLR_def_property_update(prop, 0, "rna_Attribute_update_data");
}

static void rna_def_attribute(BlenderRNA *brna)
{
  PropertyRNA *prop;
  StructRNA *srna;

  srna = BLR_def_struct(brna, "Attribute", nullptr);
  BLR_def_struct_ui_text(srna, "Attribute", "Geometry attribute");
  BLR_def_struct_path_func(srna, "rna_Attribute_path");
  BLR_def_struct_refine_func(srna, "rna_Attribute_refine");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_funcs(
      prop, "rna_Attribute_name_get", "rna_Attribute_name_length", "rna_Attribute_name_set");
  BLR_def_property_editable_func(prop, "rna_Attribute_name_editable");
  BLR_def_property_ui_text(prop, "Name", "Name of the Attribute");
  BLR_def_struct_name_property(srna, prop);

  prop = BLR_def_property(srna, "data_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_attribute_type_items);
  BLR_def_property_enum_funcs(prop, "rna_Attribute_type_get", nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Data Type", "Type of data stored in attribute");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "storage_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_attr_storage_type_items);
  BLR_def_property_enum_funcs(prop, "rna_Attribute_storage_type_get", nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Storage Type", "Method used to store the data");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_AMOUNT);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "domain", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_attribute_domain_items);
  BLR_def_property_enum_funcs(
      prop, "rna_Attribute_domain_get", nullptr, "rna_Attribute_domain_itemf");
  BLR_def_property_ui_text(prop, "Domain", "Domain of the Attribute");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "is_internal", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(prop, "rna_Attribute_is_internal_get", nullptr);
  BLR_def_property_ui_text(
      prop, "Is Internal", "The attribute is meant for internal use by Blender");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "is_required", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(prop, "rna_Attribute_is_required_get", nullptr);
  BLR_def_property_ui_text(prop, "Is Required", "Whether the attribute can be removed or renamed");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  /* types */
  rna_def_attribute_float(brna);
  rna_def_attribute_float_vector(brna);
  rna_def_attribute_float_color(brna);
  rna_def_attribute_byte_color(brna);
  rna_def_attribute_int(brna);
  rna_def_attribute_short2(brna);
  rna_def_attribute_int2(brna);
  rna_def_attribute_quaternion(brna);
  rna_def_attribute_float4x4(brna);
  rna_def_attribute_string(brna);
  rna_def_attribute_bool(brna);
  rna_def_attribute_float2(brna);
  rna_def_attribute_float4(brna);
  rna_def_attribute_int8(brna);
}

static void rna_def_attribute_group_id_common(StructRNA *srna)
{
  PropertyRNA *prop;
  FunctionRNA *func;
  PropertyRNA *parm;

  /* API */
  func = BLR_def_function(srna, "new", "rna_AttributeGroupID_new");
  BLR_def_function_ui_description(func, "Add attribute to geometry");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_string(func, "name", "Attribute", 0, "Name", "Name of geometry attribute");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  parm = BLR_def_enum(
      func, "type", rna_enum_attribute_type_items, CD_PROP_FLOAT, "Type", "Attribute type");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  parm = BLR_def_enum(func,
                      "domain",
                      rna_enum_attribute_domain_items,
                      int(AttrDomain::Point),
                      "Domain",
                      "Type of element that attribute is stored on");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  parm = BLR_def_pointer(func, "attribute", "Attribute", "", "New geometry attribute");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_RNAPTR);
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_AttributeGroupID_remove");
  BLR_def_function_ui_description(func, "Remove attribute from geometry");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "attribute", "Attribute", "", "Geometry Attribute");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));

  /* Active */
  prop = BLR_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "Attribute");
  BLR_def_property_ui_text(prop, "Active Attribute", "Active attribute");
  BLR_def_property_pointer_funcs(prop,
                                 "rna_AttributeGroupID_active_get",
                                 "rna_AttributeGroupID_active_set",
                                 nullptr,
                                 nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_NEVER_UNLINK);
  BLR_def_property_update(prop, 0, "rna_AttributeGroup_update_active");

  prop = BLR_def_property(srna, "active_index", PROP_INT, PROP_NONE);
  BLR_def_property_ui_text(
      prop, "Active Attribute Index", "Active attribute index or -1 when none are active");
  BLR_def_property_range(prop, -1, INT_MAX);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_int_funcs(prop,
                             "rna_AttributeGroupID_active_index_get",
                             "rna_AttributeGroupID_active_index_set",
                             "rna_AttributeGroupID_active_index_range");
  BLR_def_property_update(prop, 0, "rna_AttributeGroup_update_active");

  /* Domain Size */
  func = BLR_def_function(srna, "domain_size", "rna_AttributeGroupID_domain_size");
  BLR_def_function_ui_description(func, "Get the size of a given domain");
  parm = BLR_def_enum(func,
                      "domain",
                      rna_enum_attribute_domain_items,
                      int(AttrDomain::Point),
                      "Domain",
                      "Type of element that attribute is stored on");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_int(func, "size", 0, 0, INT_MAX, "Size", "Size of the domain", 0, INT_MAX);
  BLR_def_function_return(func, parm);
}

static void rna_def_attribute_group_mesh(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "AttributeGroupMesh", nullptr);
  BLR_def_struct_ui_text(srna, "Attribute Group", "Group of geometry attributes");
  /* Define `AttributeGroupMesh` to be of type `ID` so we can reuse the generic ID `AttributeGroup`
   * functions. */
  BLR_def_struct_sdna(srna, "ID");

  rna_def_attribute_group_id_common(srna);

  prop = BLR_def_property(srna, "active_color", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "Attribute");
  BLR_def_property_ui_text(prop, "Active Color", "Active color attribute for display and editing");
  BLR_def_property_pointer_funcs(prop,
                                 "rna_AttributeGroupMesh_active_color_get",
                                 "rna_AttributeGroupMesh_active_color_set",
                                 nullptr,
                                 nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_NEVER_UNLINK);
  BLR_def_property_update(prop, 0, "rna_AttributeGroup_update_active_color");

  prop = BLR_def_property(srna, "active_color_index", PROP_INT, PROP_NONE);
  BLR_def_property_ui_text(prop, "Active Color Index", "Active color attribute index");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_int_funcs(prop,
                             "rna_AttributeGroupMesh_active_color_index_get",
                             "rna_AttributeGroupMesh_active_color_index_set",
                             "rna_AttributeGroupMesh_active_color_index_range");
  BLR_def_property_update(prop, 0, "rna_AttributeGroup_update_active_color");

  prop = BLR_def_property(srna, "render_color_index", PROP_INT, PROP_NONE);
  BLR_def_property_ui_text(prop,
                           "Active Render Color Index",
                           "The index of the color attribute used as a fallback for rendering");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_int_funcs(prop,
                             "rna_AttributeGroupMesh_render_color_index_get",
                             "rna_AttributeGroupMesh_render_color_index_set",
                             "rna_AttributeGroupMesh_render_color_index_range");
  BLR_def_property_update(prop, 0, "rna_AttributeGroup_update_active_color");

  prop = BLR_def_property(srna, "default_color_name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_maxlength(prop, MAX_CUSTOMDATA_LAYER_NAME_NO_PREFIX);
  BLR_def_property_string_funcs(prop,
                                "rna_AttributeGroupMesh_default_color_name_get",
                                "rna_AttributeGroupMesh_default_color_name_length",
                                "rna_AttributeGroupMesh_default_color_name_set");
  BLR_def_property_ui_text(
      prop,
      "Default Color Attribute",
      "The name of the default color attribute used as a fallback for rendering");

  prop = BLR_def_property(srna, "active_color_name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_maxlength(prop, MAX_CUSTOMDATA_LAYER_NAME_NO_PREFIX);
  BLR_def_property_string_funcs(prop,
                                "rna_AttributeGroupMesh_active_color_name_get",
                                "rna_AttributeGroupMesh_active_color_name_length",
                                "rna_AttributeGroupMesh_active_color_name_set");
  BLR_def_property_ui_text(prop,
                           "Active Color Attribute",
                           "The name of the active color attribute for display and editing");
}

static void rna_def_attribute_group_pointcloud(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "AttributeGroupPointCloud", nullptr);
  BLR_def_struct_ui_text(srna, "Attribute Group", "Group of geometry attributes");
  BLR_def_struct_sdna(srna, "ID");

  rna_def_attribute_group_id_common(srna);
}

static void rna_def_attribute_group_curves(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "AttributeGroupCurves", nullptr);
  BLR_def_struct_ui_text(srna, "Attribute Group", "Group of geometry attributes");
  BLR_def_struct_sdna(srna, "ID");

  rna_def_attribute_group_id_common(srna);
}

static void rna_def_attribute_group_grease_pencil(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "AttributeGroupGreasePencil", nullptr);
  BLR_def_struct_ui_text(srna, "Attribute Group", "Group of geometry attributes");
  BLR_def_struct_sdna(srna, "ID");

  rna_def_attribute_group_id_common(srna);
}

static void rna_def_attribute_group_grease_pencil_drawing(BlenderRNA *brna)
{
  PropertyRNA *prop;
  FunctionRNA *func;
  PropertyRNA *parm;
  StructRNA *srna;

  srna = BLR_def_struct(brna, "AttributeGroupGreasePencilDrawing", nullptr);
  BLR_def_struct_ui_text(srna, "Attribute Group", "Group of geometry attributes");
  BLR_def_struct_sdna(srna, "GreasePencilDrawing");

  /* API */
  func = BLR_def_function(srna, "new", "rna_AttributeGroupGreasePencilDrawing_new");
  BLR_def_function_ui_description(func, "Add attribute to geometry");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_REPORTS);
  parm = BLR_def_string(func, "name", "Attribute", 0, "Name", "Name of geometry attribute");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  parm = BLR_def_enum(
      func, "type", rna_enum_attribute_type_items, CD_PROP_FLOAT, "Type", "Attribute type");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  parm = BLR_def_enum(func,
                      "domain",
                      rna_enum_attribute_domain_items,
                      int(AttrDomain::Point),
                      "Domain",
                      "Type of element that attribute is stored on");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  parm = BLR_def_pointer(func, "attribute", "Attribute", "", "New geometry attribute");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_RNAPTR);
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_AttributeGroupGreasePencilDrawing_remove");
  BLR_def_function_ui_description(func, "Remove attribute from geometry");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "attribute", "Attribute", "", "Geometry Attribute");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));

  /* Active */
  prop = BLR_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "Attribute");
  BLR_def_property_ui_text(prop, "Active Attribute", "Active attribute");
  BLR_def_property_pointer_funcs(prop,
                                 "rna_AttributeGroupGreasePencilDrawing_active_get",
                                 "rna_AttributeGroupGreasePencilDrawing_active_set",
                                 nullptr,
                                 "rna_AttributeGroupGreasePencilDrawing_active_poll");
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_NEVER_UNLINK);
  BLR_def_property_update(prop, 0, "rna_AttributeGroup_update_active");

  prop = BLR_def_property(srna, "active_index", PROP_INT, PROP_NONE);
  BLR_def_property_ui_text(
      prop, "Active Attribute Index", "Active attribute index or -1 when none are active");
  BLR_def_property_range(prop, -1, INT_MAX);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_int_funcs(prop,
                             "rna_AttributeGroupGreasePencilDrawing_active_index_get",
                             "rna_AttributeGroupGreasePencilDrawing_active_index_set",
                             "rna_AttributeGroupGreasePencilDrawing_active_index_range");
  BLR_def_property_update(prop, 0, "rna_AttributeGroup_update_active");

  /* Domain Size */
  func = BLR_def_function(
      srna, "domain_size", "rna_AttributeGroupGreasePencilDrawing_domain_size");
  BLR_def_function_ui_description(func, "Get the size of a given domain");
  parm = BLR_def_enum(func,
                      "domain",
                      rna_enum_attribute_domain_items,
                      int(AttrDomain::Point),
                      "Domain",
                      "Type of element that attribute is stored on");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_int(func, "size", 0, 0, INT_MAX, "Size", "Size of the domain", 0, INT_MAX);
  BLR_def_function_return(func, parm);
}

void rna_def_attributes_common(StructRNA *srna, const AttributeOwnerType type)
{
  PropertyRNA *prop;

  /* Attributes */
  prop = BLR_def_property(srna, "attributes", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_AttributeGroup_iterator_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_AttributeGroup_iterator_get",
                                    "rna_AttributeGroup_length",
                                    nullptr,
                                    "rna_AttributeGroup_lookup_string",
                                    nullptr);
  BLR_def_property_struct_type(prop, "Attribute");
  BLR_def_property_ui_text(prop, "Attributes", "Geometry attributes");
  switch (type) {
    case AttributeOwnerType::Mesh:
      BLR_def_property_srna(prop, "AttributeGroupMesh");
      break;
    case AttributeOwnerType::PointCloud:
      BLR_def_property_srna(prop, "AttributeGroupPointCloud");
      break;
    case AttributeOwnerType::Curves:
      BLR_def_property_srna(prop, "AttributeGroupCurves");
      break;
    case AttributeOwnerType::GreasePencil:
      BLR_def_property_srna(prop, "AttributeGroupGreasePencil");
      break;
    case AttributeOwnerType::GreasePencilDrawing:
      BLR_def_property_srna(prop, "AttributeGroupGreasePencilDrawing");
      break;
  }

  prop = BLR_def_property(srna, "color_attributes", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_AttributeGroup_color_iterator_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_AttributeGroup_iterator_get",
                                    "rna_AttributeGroup_color_length",
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_def_property_struct_type(prop, "Attribute");
  BLR_def_property_ui_text(prop, "Color Attributes", "Geometry color attributes");
  switch (type) {
    case AttributeOwnerType::Mesh:
      BLR_def_property_srna(prop, "AttributeGroupMesh");
      break;
    case AttributeOwnerType::PointCloud:
      BLR_def_property_srna(prop, "AttributeGroupPointCloud");
      break;
    case AttributeOwnerType::Curves:
      BLR_def_property_srna(prop, "AttributeGroupCurves");
      break;
    case AttributeOwnerType::GreasePencil:
      BLR_def_property_srna(prop, "AttributeGroupGreasePencil");
      break;
    case AttributeOwnerType::GreasePencilDrawing:
      BLR_def_property_srna(prop, "AttributeGroupGreasePencilDrawing");
      break;
  }
}

void BLR_def_attribute(BlenderRNA *brna)
{
  rna_def_attribute(brna);
  rna_def_attribute_group_mesh(brna);
  rna_def_attribute_group_pointcloud(brna);
  rna_def_attribute_group_curves(brna);
  rna_def_attribute_group_grease_pencil(brna);
  rna_def_attribute_group_grease_pencil_drawing(brna);
}
}  // namespace blinder

#endif
