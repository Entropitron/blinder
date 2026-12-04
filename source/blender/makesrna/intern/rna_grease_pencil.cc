/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include "BLK_attribute.h"

#include "BLDT_translation.hh"

#include "BLD_grease_pencil_types.h"
#include "BLD_scene_types.h"

#include "BLR_access.hh"
#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "BLR_types.hh"
#include "rna_internal.hh"

#include "WM_api.hh"

namespace blinder {

const EnumPropertyItem rna_enum_stroke_depth_order_items[] = {
    {0,
     "2D",
     0,
     "2D Layers",
     "Display strokes using Grease Pencil layer order and stroke order to define depth"},
    {GREASE_PENCIL_STROKE_ORDER_3D,
     "3D",
     0,
     "3D Location",
     "Display strokes using real 3D position in 3D space"},
    {0, nullptr, 0, nullptr, nullptr},
};

}

#ifdef BLR_RUNTIME

#  include <fmt/format.h>

#  include "BLK_attribute.hh"
#  include "BLK_curves.hh"
#  include "BLK_global.hh"
#  include "BLK_grease_pencil.hh"

#  include "BLD_listbase.hh"
#  include "BLD_math_matrix.hh"
#  include "BLD_span.hh"
#  include "BLD_string.hh"

#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"

#  ifdef WITH_GREASE_PENCIL_EDITOR
#    include "ED_grease_pencil.hh"
#  endif

namespace blinder {

static GreasePencil *rna_grease_pencil(const PointerRNA *ptr)
{
  return reinterpret_cast<GreasePencil *>(ptr->owner_id);
}

static void rna_grease_pencil_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  DEG_id_tag_update(&rna_grease_pencil(ptr)->id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_GPENCIL | NA_EDITED, rna_grease_pencil(ptr));
}

static void rna_grease_pencil_autolock(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  using namespace bke::greasepencil;
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);
  if (grease_pencil->flag & GREASE_PENCIL_AUTOLOCK_LAYERS) {
    grease_pencil->autolock_inactive_layers();
  }
  else {
    for (Layer *layer : grease_pencil->layers_for_write()) {
      layer->set_locked(false);
    }
  }

  rna_grease_pencil_update(nullptr, nullptr, ptr);
}

static void rna_grease_pencil_dependency_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  DEG_id_tag_update(&rna_grease_pencil(ptr)->id, ID_RECALC_GEOMETRY);
  DEG_relations_tag_update(bmain);
  WM_main_add_notifier(NC_GPENCIL | NA_EDITED, rna_grease_pencil(ptr));
}

static int rna_Drawing_user_count_get(PointerRNA *ptr)
{
  using namespace bke::greasepencil;
  const GreasePencilDrawing *drawing = static_cast<const GreasePencilDrawing *>(ptr->data);
  return drawing->wrap().user_count();
}

static int rna_GreasePencilDrawing_curve_offset_data_length(PointerRNA *ptr)
{
  const GreasePencilDrawing *drawing = static_cast<GreasePencilDrawing *>(ptr->data);
  return drawing->geometry.curve_num + 1;
}

static void rna_GreasePencilDrawing_curve_offset_data_begin(CollectionPropertyIterator *iter,
                                                            PointerRNA *ptr)
{
  GreasePencilDrawing *drawing = static_cast<GreasePencilDrawing *>(ptr->data);
  rna_iterator_array_begin(iter,
                           ptr,
                           drawing->geometry.wrap().offsets_for_write().data(),
                           sizeof(int),
                           drawing->geometry.curve_num + 1,
                           false,
                           nullptr);
}

static bool rna_GreasePencilDrawing_curve_offset_data_lookup_int(PointerRNA *ptr,
                                                                 int index,
                                                                 PointerRNA *r_ptr)
{
  GreasePencilDrawing *drawing = static_cast<GreasePencilDrawing *>(ptr->data);
  if (index < 0 || index >= drawing->geometry.curve_num + 1) {
    return false;
  }
  rna_pointer_create_with_ancestors(
      *ptr, BLR_IntAttributeValue, &drawing->geometry.wrap().offsets_for_write()[index], *r_ptr);
  return true;
}

static void rna_GreasePencilLayer_frames_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  using namespace bke::greasepencil;
  Layer &layer = static_cast<GreasePencilLayer *>(ptr->data)->wrap();
  Span<FramesMapKeyT> sorted_keys = layer.sorted_keys();

  rna_iterator_array_begin(iter,
                           ptr,
                           (void *)sorted_keys.data(),
                           sizeof(FramesMapKeyT),
                           sorted_keys.size(),
                           false,
                           nullptr);
}

static PointerRNA rna_GreasePencilLayer_frames_get(CollectionPropertyIterator *iter)
{
  using namespace bke::greasepencil;
  const FramesMapKeyT frame_key = *static_cast<FramesMapKeyT *>(rna_iterator_array_get(iter));
  const Layer &layer = static_cast<GreasePencilLayer *>(iter->parent.data)->wrap();
  const GreasePencilFrame *frame = layer.frames().lookup_ptr(frame_key);
  return BLR_pointer_create_with_parent(
      iter->parent,
      BLR_GreasePencilFrame,
      static_cast<void *>(const_cast<GreasePencilFrame *>(frame)));
}

static int rna_GreasePencilLayer_frames_length(PointerRNA *ptr)
{
  using namespace bke::greasepencil;
  Layer &layer = static_cast<GreasePencilLayer *>(ptr->data)->wrap();
  return layer.frames().size();
}

static bool rna_GreasePencilLayer_frames_lookup_int(PointerRNA *ptr, int index, PointerRNA *r_ptr)
{
  using namespace bke::greasepencil;
  Layer &layer = static_cast<GreasePencilLayer *>(ptr->data)->wrap();
  if (index < 0 || index >= layer.sorted_keys().size()) {
    return false;
  }
  const FramesMapKeyT frame_key = layer.sorted_keys()[index];
  const GreasePencilFrame *frame = layer.frames().lookup_ptr(frame_key);
  rna_pointer_create_with_ancestors(*ptr,
                                    BLR_GreasePencilFrame,
                                    static_cast<void *>(const_cast<GreasePencilFrame *>(frame)),
                                    *r_ptr);
  return true;
}

static std::pair<int, const bke::greasepencil::Layer *> find_layer_of_frame(
    const GreasePencil &grease_pencil, const GreasePencilFrame &find_frame)
{
  using namespace bke::greasepencil;
  for (const Layer *layer : grease_pencil.layers()) {
    for (const auto &[key, frame] : layer->frames().items()) {
      if (&frame == &find_frame) {
        return {int(key), layer};
      }
    }
  }
  return {0, nullptr};
}

static std::pair<int, bke::greasepencil::Layer *> find_layer_of_frame(
    GreasePencil &grease_pencil, const GreasePencilFrame &find_frame)
{
  using namespace bke::greasepencil;
  for (Layer *layer : grease_pencil.layers_for_write()) {
    for (const auto &[key, frame] : layer->frames().items()) {
      if (&frame == &find_frame) {
        return {int(key), layer};
      }
    }
  }
  return {0, nullptr};
}

static PointerRNA rna_Frame_drawing_get(PointerRNA *ptr)
{
  using namespace bke::greasepencil;
  const GreasePencil &grease_pencil = *rna_grease_pencil(ptr);
  GreasePencilFrame &frame_to_find = *static_cast<GreasePencilFrame *>(ptr->data);
  if (frame_to_find.is_end()) {
    return {};
  }

  /* RNA doesn't give access to the parented layer object, so we have to iterate over all layers
   * and search for the matching GreasePencilFrame pointer in the frames collection. */
  auto [frame_number, this_layer] = find_layer_of_frame(grease_pencil, frame_to_find);
  if (this_layer == nullptr) {
    return {};
  }

  const Drawing *drawing = grease_pencil.get_drawing_at(*this_layer, frame_number);
  return BLR_pointer_create_with_parent(
      *ptr, BLR_GreasePencilDrawing, static_cast<void *>(const_cast<Drawing *>(drawing)));
}

static void rna_Frame_drawing_set(PointerRNA *frame_ptr,
                                  const PointerRNA drawing_ptr,
                                  ReportList * /*reports*/)
{
  using namespace bke::greasepencil;
  GreasePencil &grease_pencil = *rna_grease_pencil(frame_ptr);
  GreasePencilFrame &frame_to_find = *static_cast<GreasePencilFrame *>(frame_ptr->data);
  /* It shouldn't be possible for the user to get an PointerRNA to a frame that just marks the end
   * of another frame. */
  BLD_assert(!frame_to_find.is_end());

  /* RNA doesn't give access to the parented layer object, so we have to iterate over all layers
   * and search for the matching GreasePencilFrame pointer in the frames collection. */
  auto [frame_number, this_layer] = find_layer_of_frame(grease_pencil, frame_to_find);
  /* Layer should exist. */
  BLD_assert(this_layer != nullptr);

  Drawing *dst_drawing = grease_pencil.get_drawing_at(*this_layer, frame_number);
  if (dst_drawing == nullptr) {
    return;
  }
  const Drawing *src_drawing = static_cast<const Drawing *>(drawing_ptr.data);
  if (src_drawing == nullptr) {
    /* Clear the drawing. */
    *dst_drawing = {};
  }
  else {
    *dst_drawing = *src_drawing;
  }
}

static int rna_Frame_frame_number_get(PointerRNA *ptr)
{
  using namespace bke::greasepencil;
  const GreasePencil &grease_pencil = *rna_grease_pencil(ptr);
  GreasePencilFrame &frame_to_find = *static_cast<GreasePencilFrame *>(ptr->data);

  /* RNA doesn't give access to the parented layer object, so we have to iterate over all layers
   * and search for the matching GreasePencilFrame pointer in the frames collection. */
  auto [frame_number, this_layer] = find_layer_of_frame(grease_pencil, frame_to_find);
  /* Layer should exist. */
  BLD_assert(this_layer != nullptr);
  return frame_number;
}

static void rna_grease_pencil_layer_mask_name_get(PointerRNA *ptr, char *dst)
{
  GreasePencilLayerMask *mask = static_cast<GreasePencilLayerMask *>(ptr->data);
  if (mask->layer_name != nullptr) {
    strcpy(dst, mask->layer_name);
  }
  else {
    dst[0] = '\0';
  }
}

static int rna_grease_pencil_layer_mask_name_length(PointerRNA *ptr)
{
  GreasePencilLayerMask *mask = static_cast<GreasePencilLayerMask *>(ptr->data);
  if (mask->layer_name != nullptr) {
    return strlen(mask->layer_name);
  }
  return 0;
}

static void rna_grease_pencil_layer_mask_name_set(PointerRNA *ptr, const char *value)
{
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);
  GreasePencilLayerMask *mask = static_cast<GreasePencilLayerMask *>(ptr->data);

  const std::string oldname(mask->layer_name);
  if (bke::greasepencil::TreeNode *node = grease_pencil->find_node_by_name(oldname)) {
    grease_pencil->rename_node(*G_MAIN, *node, value);
  }
}

static int rna_grease_pencil_active_mask_index_get(PointerRNA *ptr)
{
  GreasePencilLayer *layer = static_cast<GreasePencilLayer *>(ptr->data);
  return layer->active_mask_index;
}

static void rna_grease_pencil_active_mask_index_set(PointerRNA *ptr, int value)
{
  GreasePencilLayer *layer = static_cast<GreasePencilLayer *>(ptr->data);
  layer->active_mask_index = value;
}

static void rna_grease_pencil_active_mask_index_range(
    PointerRNA *ptr, int *min, int *max, int * /*softmin*/, int * /*softmax*/)
{
  GreasePencilLayer *layer = static_cast<GreasePencilLayer *>(ptr->data);
  *min = 0;
  *max = max_ii(0, layer->masks.count() - 1);
}

static void tree_node_name_get(bke::greasepencil::TreeNode &node, char *dst)
{
  if (!node.name().is_empty()) {
    strcpy(dst, node.name().c_str());
  }
  else {
    dst[0] = '\0';
  }
}

static int tree_node_name_length(bke::greasepencil::TreeNode &node)
{
  if (!node.name().is_empty()) {
    return node.name().size();
  }
  return 0;
}

static std::optional<std::string> tree_node_name_path(bke::greasepencil::TreeNode &node,
                                                      const char *prefix)
{
  using namespace bke::greasepencil;
  BLD_assert(!node.name().is_empty());
  std::string name_esc = BLD_str_escape(node.name());
  return fmt::format("{}[\"{}\"]", prefix, name_esc);
}

static StructRNA *rna_GreasePencilTreeNode_refine(PointerRNA *ptr)
{
  GreasePencilLayerTreeNode *node = static_cast<GreasePencilLayerTreeNode *>(ptr->data);
  switch (node->type) {
    case GP_LAYER_TREE_LEAF:
      return BLR_GreasePencilLayer;
    case GP_LAYER_TREE_GROUP:
      return BLR_GreasePencilLayerGroup;
    default:
      BLD_assert_unreachable();
  }
  return nullptr;
}

static void rna_GreasePencilTreeNode_name_get(PointerRNA *ptr, char *value)
{
  GreasePencilLayerTreeNode *node = static_cast<GreasePencilLayerTreeNode *>(ptr->data);
  tree_node_name_get(node->wrap(), value);
}

static int rna_GreasePencilTreeNode_name_length(PointerRNA *ptr)
{
  GreasePencilLayerTreeNode *node = static_cast<GreasePencilLayerTreeNode *>(ptr->data);
  return tree_node_name_length(node->wrap());
}

static void rna_GreasePencilTreeNode_name_set(PointerRNA *ptr, const char *value)
{
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);
  GreasePencilLayerTreeNode *node = static_cast<GreasePencilLayerTreeNode *>(ptr->data);

  grease_pencil->rename_node(*G_MAIN, node->wrap(), value);
}

static PointerRNA rna_GreasePencilTreeNode_parent_layer_group_get(PointerRNA *ptr)
{
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);
  GreasePencilLayerTreeNode *node = static_cast<GreasePencilLayerTreeNode *>(ptr->data);
  /* Return 'None' when node is in the root group. This group is not meant to be seen. */
  if (node->parent == nullptr || node->parent == grease_pencil->root_group_ptr) {
    return {};
  }
  return BLR_pointer_create_with_parent(
      *ptr, BLR_GreasePencilLayerGroup, static_cast<void *>(node->parent));
}

static int rna_GreasePencilTreeNode_channel_color_editable(const PointerRNA * /*ptr*/,
                                                           const char **r_info)
{
  if (U.animation_flag & USER_ANIM_SHOW_CHANNEL_GROUP_COLORS) {
    return PROP_EDITABLE;
  }

  *r_info = TIP_("Channel colors are disabled in Animation Preferences");
  return 0;
}

static void rna_iterator_grease_pencil_layers_begin(CollectionPropertyIterator *iter,
                                                    PointerRNA *ptr)
{
  using namespace bke::greasepencil;
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);
  const Span<const Layer *> layers = grease_pencil->layers();

  iter->internal.count.item = 0;
  iter->valid = !layers.is_empty();
}

static void rna_iterator_grease_pencil_layers_next(CollectionPropertyIterator *iter)
{
  using namespace bke::greasepencil;
  GreasePencil *grease_pencil = static_cast<GreasePencil *>(iter->parent.data);
  const Span<const Layer *> layers = grease_pencil->layers();

  iter->internal.count.item++;
  iter->valid = layers.index_range().contains(iter->internal.count.item);
}

static PointerRNA rna_iterator_grease_pencil_layers_get(CollectionPropertyIterator *iter)
{
  using namespace bke::greasepencil;
  GreasePencil *grease_pencil = static_cast<GreasePencil *>(iter->parent.data);
  Span<Layer *> layers = grease_pencil->layers_for_write();

  return BLR_pointer_create_discrete(iter->parent.owner_id,
                                     BLR_GreasePencilLayer,
                                     static_cast<void *>(layers[iter->internal.count.item]));
}

static int rna_iterator_grease_pencil_layers_length(PointerRNA *ptr)
{
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);
  return grease_pencil->layers().size();
}

static std::optional<std::string> rna_GreasePencilLayer_path(const PointerRNA *ptr)
{
  GreasePencilLayer *layer = static_cast<GreasePencilLayer *>(ptr->data);
  return tree_node_name_path(layer->wrap().as_node(), "layers");
}

static int rna_GreasePencilLayer_pass_index_get(PointerRNA *ptr)
{
  const GreasePencil &grease_pencil = *rna_grease_pencil(ptr);
  const bke::greasepencil::Layer &layer =
      static_cast<const GreasePencilLayer *>(ptr->data)->wrap();
  const int layer_idx = *grease_pencil.get_layer_index(layer);

  const VArray layer_passes = *grease_pencil.attributes().lookup_or_default<int>(
      "pass_index", bke::AttrDomain::Layer, 0);
  return layer_passes[layer_idx];
}

static void rna_GreasePencilLayer_pass_index_set(PointerRNA *ptr, int value)
{
  GreasePencil &grease_pencil = *rna_grease_pencil(ptr);
  const bke::greasepencil::Layer &layer =
      static_cast<const GreasePencilLayer *>(ptr->data)->wrap();
  const int layer_idx = *grease_pencil.get_layer_index(layer);

  if (bke::SpanAttributeWriter<int> layer_passes =
          grease_pencil.attributes_for_write().lookup_or_add_for_write_span<int>(
              "pass_index", bke::AttrDomain::Layer))
  {
    layer_passes.span[layer_idx] = std::max(0, value);
    layer_passes.finish();
  }
}

static void rna_GreasePencilLayer_parent_set(PointerRNA *ptr,
                                             PointerRNA value,
                                             ReportList * /*reports*/)
{
#ifdef WITH_GREASE_PENCIL_EDITOR
  bke::greasepencil::Layer &layer = static_cast<GreasePencilLayer *>(ptr->data)->wrap();
  Object *parent = static_cast<Object *>(value.data);

  ed::greasepencil::grease_pencil_layer_parent_set(layer, parent, layer.parent_bone_name(), false);
#else
  UNUSED_VARS(ptr, value);
#endif
}

static void rna_GreasePencilLayer_bone_set(PointerRNA *ptr, const char *value)
{
#ifdef WITH_GREASE_PENCIL_EDITOR
  bke::greasepencil::Layer &layer = static_cast<GreasePencilLayer *>(ptr->data)->wrap();

  ed::greasepencil::grease_pencil_layer_parent_set(layer, layer.parent, value, false);
#else
  UNUSED_VARS(ptr, value);
#endif
}

static void rna_GreasePencilLayer_tint_color_get(PointerRNA *ptr, float *values)
{
  const GreasePencil &grease_pencil = *rna_grease_pencil(ptr);
  const bke::greasepencil::Layer &layer =
      static_cast<const GreasePencilLayer *>(ptr->data)->wrap();
  const int layer_idx = *grease_pencil.get_layer_index(layer);

  const VArray tint_colors = *grease_pencil.attributes().lookup_or_default<ColorGeometry4f>(
      "tint_color", bke::AttrDomain::Layer, ColorGeometry4f(0.0f, 0.0f, 0.0f, 0.0f));
  copy_v3_v3(values, tint_colors[layer_idx]);
}

static void rna_GreasePencilLayer_tint_color_set(PointerRNA *ptr, const float *values)
{
  GreasePencil &grease_pencil = *rna_grease_pencil(ptr);
  const bke::greasepencil::Layer &layer =
      static_cast<const GreasePencilLayer *>(ptr->data)->wrap();
  const int layer_idx = *grease_pencil.get_layer_index(layer);

  if (bke::SpanAttributeWriter<ColorGeometry4f> tint_colors =
          grease_pencil.attributes_for_write().lookup_or_add_for_write_span<ColorGeometry4f>(
              "tint_color",
              bke::AttrDomain::Layer,
              bke::AttributeInitValue(ColorGeometry4f(0.0f, 0.0f, 0.0f, 0.0f))))
  {
    copy_v3_v3(tint_colors.span[layer_idx], values);
    tint_colors.finish();
  }
}

static float rna_GreasePencilLayer_tint_factor_get(PointerRNA *ptr)
{
  const GreasePencil &grease_pencil = *rna_grease_pencil(ptr);
  const bke::greasepencil::Layer &layer =
      static_cast<const GreasePencilLayer *>(ptr->data)->wrap();
  const int layer_idx = *grease_pencil.get_layer_index(layer);

  const VArray tint_colors = *grease_pencil.attributes().lookup_or_default<ColorGeometry4f>(
      "tint_color", bke::AttrDomain::Layer, ColorGeometry4f(0.0f, 0.0f, 0.0f, 0.0f));
  return tint_colors[layer_idx][3];
}

static void rna_GreasePencilLayer_tint_factor_set(PointerRNA *ptr, const float value)
{
  GreasePencil &grease_pencil = *rna_grease_pencil(ptr);
  const bke::greasepencil::Layer &layer =
      static_cast<const GreasePencilLayer *>(ptr->data)->wrap();
  const int layer_idx = *grease_pencil.get_layer_index(layer);

  if (bke::SpanAttributeWriter<ColorGeometry4f> tint_colors =
          grease_pencil.attributes_for_write().lookup_or_add_for_write_span<ColorGeometry4f>(
              "tint_color",
              bke::AttrDomain::Layer,
              bke::AttributeInitValue(ColorGeometry4f(0.0f, 0.0f, 0.0f, 0.0f))))
  {
    tint_colors.span[layer_idx][3] = value;
    tint_colors.finish();
  }
}

static float rna_GreasePencilLayer_radius_offset_get(PointerRNA *ptr)
{
  const GreasePencil &grease_pencil = *rna_grease_pencil(ptr);
  const bke::greasepencil::Layer &layer =
      static_cast<const GreasePencilLayer *>(ptr->data)->wrap();
  const int layer_idx = *grease_pencil.get_layer_index(layer);

  const VArray radius_offsets = *grease_pencil.attributes().lookup_or_default<float>(
      "radius_offset", bke::AttrDomain::Layer, 0.0f);
  return radius_offsets[layer_idx];
}

static void rna_GreasePencilLayer_radius_offset_set(PointerRNA *ptr, const float value)
{
  GreasePencil &grease_pencil = *rna_grease_pencil(ptr);
  const bke::greasepencil::Layer &layer =
      static_cast<const GreasePencilLayer *>(ptr->data)->wrap();
  const int layer_idx = *grease_pencil.get_layer_index(layer);

  if (bke::SpanAttributeWriter<float> radius_offsets =
          grease_pencil.attributes_for_write().lookup_or_add_for_write_span<float>(
              "radius_offset", bke::AttrDomain::Layer, bke::AttributeInitValue(0.0f)))
  {
    radius_offsets.span[layer_idx] = value;
    radius_offsets.finish();
  }
}

static void rna_GreasePencilLayer_matrix_local_get(PointerRNA *ptr, float *values)
{
  const bke::greasepencil::Layer &layer =
      static_cast<const GreasePencilLayer *>(ptr->data)->wrap();
  std::copy_n(layer.local_transform().base_ptr(), 16, values);
}

static void rna_GreasePencilLayer_matrix_parent_inverse_get(PointerRNA *ptr, float *values)
{
  const bke::greasepencil::Layer &layer =
      static_cast<const GreasePencilLayer *>(ptr->data)->wrap();
  std::copy_n(layer.parent_inverse().base_ptr(), 16, values);
}

static PointerRNA rna_GreasePencil_active_layer_get(PointerRNA *ptr)
{
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);
  if (grease_pencil->has_active_layer()) {
    return BLR_pointer_create_with_parent(
        *ptr, BLR_GreasePencilLayer, static_cast<void *>(grease_pencil->get_active_layer()));
  }
  return {};
}

static void rna_GreasePencil_active_layer_set(PointerRNA *ptr,
                                              PointerRNA value,
                                              ReportList * /*reports*/)
{
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);
  grease_pencil->set_active_layer(static_cast<bke::greasepencil::Layer *>(value.data));
  WM_main_add_notifier(NC_GPENCIL | NA_EDITED | NA_SELECTED, grease_pencil);
}

static PointerRNA rna_GreasePencil_active_group_get(PointerRNA *ptr)
{
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);
  if (grease_pencil->has_active_group()) {
    return BLR_pointer_create_with_parent(
        *ptr, BLR_GreasePencilLayerGroup, static_cast<void *>(grease_pencil->get_active_group()));
  }
  return {};
}

static void rna_GreasePencil_active_group_set(PointerRNA *ptr,
                                              PointerRNA value,
                                              ReportList * /*reports*/)
{
  using namespace bke::greasepencil;
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);
  TreeNode *node = static_cast<TreeNode *>(value.data);
  if (node->is_group()) {
    grease_pencil->set_active_node(node);
    WM_main_add_notifier(NC_GPENCIL | NA_EDITED | NA_SELECTED, grease_pencil);
  }
}

static std::optional<std::string> rna_GreasePencilLayerGroup_path(const PointerRNA *ptr)
{
  GreasePencilLayerTreeGroup *group = static_cast<GreasePencilLayerTreeGroup *>(ptr->data);
  return tree_node_name_path(group->wrap().as_node(), "layer_groups");
}

static void rna_GreasePencilLayerGroup_is_expanded_set(PointerRNA *ptr, const bool value)
{
  GreasePencilLayerTreeGroup *group = static_cast<GreasePencilLayerTreeGroup *>(ptr->data);
  group->wrap().set_expanded(value);
}

static void rna_GreasePencilLayerGroup_children_begin(CollectionPropertyIterator *iter,
                                                      PointerRNA *ptr)
{
  using namespace blinder::bke::greasepencil;
  LayerGroup *layer_group = static_cast<LayerGroup *>(ptr->data);
  ListBaseT<GreasePencilLayerTreeNode> *children = &layer_group->children;

  rna_iterator_listbase_begin(iter, ptr, children, nullptr);
}

static void rna_GreasePencilLayerGroup_children_next(CollectionPropertyIterator *iter)
{
  rna_iterator_listbase_next(iter);
}

static PointerRNA rna_GreasePencilLayerGroup_children_get(CollectionPropertyIterator *iter)
{
  return BLR_pointer_create_discrete(
      iter->parent.owner_id, BLR_GreasePencilTreeNode, rna_iterator_listbase_get(iter));
}

static int rna_GreasePencilLayerGroup_children_length(PointerRNA *ptr)
{
  using namespace blinder::bke::greasepencil;
  TreeNode *node = static_cast<TreeNode *>(ptr->data);

  BLD_assert(node->is_group());

  return node->as_group().num_direct_nodes();
}

static bool rna_GreasePencilLayerGroup_children_lookup_int(PointerRNA *ptr,
                                                           int index,
                                                           PointerRNA *r_ptr)
{
  using namespace blinder::bke::greasepencil;
  LayerGroup *layer_group = static_cast<LayerGroup *>(ptr->data);
  ListBaseT<GreasePencilLayerTreeNode> *lb = &layer_group->children;

  *r_ptr = rna_listbase_lookup_int(ptr, BLR_GreasePencilTreeNode, lb, index);
  return true;
}

static void rna_iterator_grease_pencil_layer_groups_begin(CollectionPropertyIterator *iter,
                                                          PointerRNA *ptr)
{
  using namespace bke::greasepencil;
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);
  const Span<const LayerGroup *> groups = grease_pencil->layer_groups();

  iter->internal.count.item = 0;
  iter->valid = !groups.is_empty();
}

static void rna_iterator_grease_pencil_layer_groups_next(CollectionPropertyIterator *iter)
{
  using namespace bke::greasepencil;
  GreasePencil *grease_pencil = static_cast<GreasePencil *>(iter->parent.data);
  const Span<const LayerGroup *> groups = grease_pencil->layer_groups();

  iter->internal.count.item++;
  iter->valid = groups.index_range().contains(iter->internal.count.item);
}

static PointerRNA rna_iterator_grease_pencil_layer_groups_get(CollectionPropertyIterator *iter)
{
  using namespace bke::greasepencil;
  GreasePencil *grease_pencil = static_cast<GreasePencil *>(iter->parent.data);
  Span<LayerGroup *> groups = grease_pencil->layer_groups_for_write();

  return BLR_pointer_create_discrete(iter->parent.owner_id,
                                     BLR_GreasePencilLayerGroup,
                                     static_cast<void *>(groups[iter->internal.count.item]));
}

static int rna_iterator_grease_pencil_layer_groups_length(PointerRNA *ptr)
{
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);
  return grease_pencil->layer_groups().size();
}

static void rna_iterator_grease_pencil_root_nodes_begin(CollectionPropertyIterator *iter,
                                                        PointerRNA *ptr)
{
  using namespace blinder::bke::greasepencil;
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);

  LayerGroup &root_group = grease_pencil->root_group();
  ListBaseT<GreasePencilLayerTreeNode> *children = &root_group.children;

  rna_iterator_listbase_begin(iter, ptr, children, nullptr);
}

static void rna_iterator_grease_pencil_root_nodes_next(CollectionPropertyIterator *iter)
{
  rna_iterator_listbase_next(iter);
}

static PointerRNA rna_iterator_grease_pencil_root_nodes_get(CollectionPropertyIterator *iter)
{
  return BLR_pointer_create_discrete(
      iter->parent.owner_id, BLR_GreasePencilTreeNode, rna_iterator_listbase_get(iter));
}

static int rna_iterator_grease_pencil_root_nodes_length(PointerRNA *ptr)
{
  using namespace blinder::bke::greasepencil;
  GreasePencil *grease_pencil = rna_grease_pencil(ptr);
  return grease_pencil->root_group().num_direct_nodes();
}

static int rna_group_color_tag_get(PointerRNA *ptr)
{
  using namespace bke::greasepencil;
  GreasePencilLayerTreeGroup *group = static_cast<GreasePencilLayerTreeGroup *>(ptr->data);
  return group->color_tag;
}

static void rna_group_color_tag_set(PointerRNA *ptr, int value)
{
  GreasePencilLayerTreeGroup *group = static_cast<GreasePencilLayerTreeGroup *>(ptr->data);
  group->color_tag = GroupColorTag(value);
  WM_main_add_notifier(NC_GPENCIL | ND_DATA | NA_SELECTED, nullptr);
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_grease_pencil_drawing(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem rna_enum_drawing_type_items[] = {
      {GP_DRAWING, "DRAWING", 0, "Drawing", ""},
      {GP_DRAWING_REFERENCE, "REFERENCE", 0, "Reference", ""},
      {0, nullptr, 0, nullptr, nullptr}};

  srna = BLR_def_struct(brna, "GreasePencilDrawing", nullptr);
  BLR_def_struct_sdna(srna, "GreasePencilDrawing");
  BLR_def_struct_ui_text(srna, "Grease Pencil Drawing", "A Grease Pencil drawing");

  /* Type. */
  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "base.type");
  BLR_def_property_enum_items(prop, rna_enum_drawing_type_items);
  BLR_def_parameter_clear_flags(prop, PROP_EDITABLE, ParameterFlag(0));
  BLR_def_property_ui_text(prop, "Type", "Drawing type");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* User Count. */
  prop = BLR_def_property(srna, "user_count", PROP_INT, PROP_NONE);
  BLR_def_property_int_funcs(prop, "rna_Drawing_user_count_get", nullptr, nullptr);
  BLR_def_parameter_clear_flags(prop, PROP_EDITABLE, ParameterFlag(0));
  BLR_def_property_ui_text(prop, "User Count", "The number of keyframes this drawing is used by");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Curve offsets. */
  prop = BLR_def_property(srna, "curve_offsets", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "IntAttributeValue");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_IGNORE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_GreasePencilDrawing_curve_offset_data_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_GreasePencilDrawing_curve_offset_data_length",
                                    "rna_GreasePencilDrawing_curve_offset_data_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_parameter_clear_flags(prop, PROP_EDITABLE, ParameterFlag(0));
  BLR_def_property_ui_text(
      prop, "Curve Offsets", "Offset indices of the first point of each curve");
  BLR_def_property_update(prop, 0, "rna_grease_pencil_update");

  BLR_api_grease_pencil_drawing(srna);

  /* Attributes. */
  rna_def_attributes_common(srna, AttributeOwnerType::GreasePencilDrawing);
}

static void rna_def_grease_pencil_frame(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem rna_enum_keyframe_type_items[] = {
      {BEZT_KEYTYPE_KEYFRAME,
       "KEYFRAME",
       ICON_KEYTYPE_KEYFRAME_VEC,
       "Keyframe",
       "Normal keyframe, e.g. for key poses"},
      {BEZT_KEYTYPE_BREAKDOWN,
       "BREAKDOWN",
       ICON_KEYTYPE_BREAKDOWN_VEC,
       "Breakdown",
       "A breakdown pose, e.g. for transitions between key poses"},
      {BEZT_KEYTYPE_MOVEHOLD,
       "MOVING_HOLD",
       ICON_KEYTYPE_MOVING_HOLD_VEC,
       "Moving Hold",
       "A keyframe that is part of a moving hold"},
      {BEZT_KEYTYPE_EXTREME,
       "EXTREME",
       ICON_KEYTYPE_EXTREME_VEC,
       "Extreme",
       "An 'extreme' pose, or some other purpose as needed"},
      {BEZT_KEYTYPE_JITTER,
       "JITTER",
       ICON_KEYTYPE_JITTER_VEC,
       "Jitter",
       "A filler or baked keyframe for keying on ones, or some other purpose as needed"},
      {BEZT_KEYTYPE_GENERATED,
       "GENERATED",
       ICON_KEYTYPE_GENERATED_VEC,
       "Generated",
       "A key generated automatically by a tool, not manually created"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "GreasePencilFrame", nullptr);
  BLR_def_struct_sdna(srna, "GreasePencilFrame");
  BLR_def_struct_ui_text(srna, "Grease Pencil Frame", "A Grease Pencil keyframe");

  /* Drawing. */
  prop = BLR_def_property(srna, "drawing", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "GreasePencilDrawing");
  BLR_def_property_pointer_funcs(
      prop, "rna_Frame_drawing_get", "rna_Frame_drawing_set", nullptr, nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Drawing", "A Grease Pencil drawing");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Frame number. */
  prop = BLR_def_property(srna, "frame_number", PROP_INT, PROP_NONE);
  /* TODO: Make property editable, ensure frame number isn't already in use. */
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_int_funcs(prop, "rna_Frame_frame_number_get", nullptr, nullptr);
  BLR_def_property_range(prop, MINAFRAME, MAXFRAME);
  BLR_def_property_ui_text(prop, "Frame Number", "The frame number in the scene");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Selection status. */
  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", GP_FRAME_SELECTED);
  BLR_def_property_ui_text(prop, "Select", "Frame Selection in the Dope Sheet");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Keyframe type. */
  prop = BLR_def_property(srna, "keyframe_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "type");
  BLR_def_parameter_clear_flags(prop, PROP_ANIMATABLE, ParameterFlag(0));
  BLR_def_property_enum_items(prop, rna_enum_keyframe_type_items);
  BLR_def_property_ui_text(prop, "Keyframe Type", "Type of keyframe");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_GPENCIL);
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");
}

static void rna_def_grease_pencil_frames(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;

  BLR_def_property_srna(cprop, "GreasePencilFrames");
  srna = BLR_def_struct(brna, "GreasePencilFrames", nullptr);
  BLR_def_struct_sdna(srna, "GreasePencilLayer");
  BLR_def_struct_ui_text(srna, "Grease Pencil Frames", "Collection of Grease Pencil frames");

  BLR_api_grease_pencil_frames(srna);
}

static void rna_def_grease_pencil_layer_mask(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "GreasePencilLayerMask", nullptr);
  BLR_def_struct_sdna(srna, "GreasePencilLayerMask");
  BLR_def_struct_ui_text(srna, "Grease Pencil Masking Layers", "List of Mask Layers");
  // BLR_def_struct_path_func(srna, "rna_GreasePencilLayerMask_path");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop, "Layer", "Mask layer name");
  BLR_def_property_string_sdna(prop, nullptr, "layer_name");
  BLR_def_property_string_funcs(prop,
                                "rna_grease_pencil_layer_mask_name_get",
                                "rna_grease_pencil_layer_mask_name_length",
                                "rna_grease_pencil_layer_mask_name_set");
  BLR_def_struct_name_property(srna, prop);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA | NA_RENAME, nullptr);

  prop = BLR_def_property(srna, "hide", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", GP_LAYER_MASK_HIDE);
  BLR_def_property_ui_icon(prop, ICON_HIDE_OFF, -1);
  BLR_def_property_ui_text(prop, "Hide", "Set mask Visibility");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "invert", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", GP_LAYER_MASK_INVERT);
  BLR_def_property_ui_icon(prop, ICON_SELECT_INTERSECT, 1);
  BLR_def_property_ui_text(prop, "Invert", "Invert mask");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");
}

static void rna_def_grease_pencil_layer_masks(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *prop;

  BLR_def_property_srna(cprop, "GreasePencilLayerMasks");
  srna = BLR_def_struct(brna, "GreasePencilLayerMasks", nullptr);
  BLR_def_struct_sdna(srna, "GreasePencilLayer");
  BLR_def_struct_ui_text(
      srna, "Grease Pencil Mask Layers", "Collection of Grease Pencil masking layers");

  prop = BLR_def_property(srna, "active_mask_index", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_int_funcs(prop,
                             "rna_grease_pencil_active_mask_index_get",
                             "rna_grease_pencil_active_mask_index_set",
                             "rna_grease_pencil_active_mask_index_range");
  BLR_def_property_ui_text(prop, "Active Layer Mask Index", "Active index in layer mask array");
  BLR_api_grease_pencil_layer_masks(srna);
}

static void rna_def_grease_pencil_tree_node(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "GreasePencilTreeNode", nullptr);
  BLR_def_struct_ui_text(
      srna, "Tree Node", "Grease Pencil node in the layer tree. Either a layer or a group");
  BLR_def_struct_sdna(srna, "GreasePencilLayerTreeNode");
  BLR_def_struct_refine_func(srna, "rna_GreasePencilTreeNode_refine");

  /* Name. */
  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop, "Name", "The name of the tree node");
  BLR_def_property_string_funcs(prop,
                                "rna_GreasePencilTreeNode_name_get",
                                "rna_GreasePencilTreeNode_name_length",
                                "rna_GreasePencilTreeNode_name_set");
  BLR_def_struct_name_property(srna, prop);
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA | NA_RENAME, "rna_grease_pencil_update");

  /* Visibility. */
  prop = BLR_def_property(srna, "hide", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", GP_LAYER_TREE_NODE_HIDE);
  BLR_def_property_ui_icon(prop, ICON_HIDE_OFF, -1);
  BLR_def_property_ui_text(prop, "Hide", "Set tree node visibility");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Lock. */
  prop = BLR_def_property(srna, "lock", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", GP_LAYER_TREE_NODE_LOCKED);
  BLR_def_property_ui_icon(prop, ICON_UNLOCKED, 1);
  BLR_def_property_ui_text(prop, "Locked", "Protect tree node from editing");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Select. */
  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", GP_LAYER_TREE_NODE_SELECT);
  BLR_def_property_ui_text(prop, "Select", "Tree node is selected");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Onion Skinning. */
  prop = BLR_def_property(srna, "use_onion_skinning", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_ui_icon(prop, ICON_ONIONSKIN_OFF, 1);
  BLR_def_property_boolean_negative_sdna(
      prop, nullptr, "flag", GP_LAYER_TREE_NODE_HIDE_ONION_SKINNING);
  BLR_def_property_ui_text(
      prop, "Onion Skinning", "Display onion skins before and after the current frame");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Use Masks. */
  prop = BLR_def_property(srna, "use_masks", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_ui_icon(prop, ICON_CLIPUV_HLT, -1);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", GP_LAYER_TREE_NODE_HIDE_MASKS);
  BLR_def_property_ui_text(
      prop,
      "Use Masks",
      "The visibility of drawings in this tree node is affected by the layers in the masks list");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Channel color. */
  prop = BLR_def_property(srna, "channel_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_float_sdna(prop, nullptr, "color");
  BLR_def_property_array(prop, 3);
  BLR_def_property_editable_func(prop, "rna_GreasePencilTreeNode_channel_color_editable");
  BLR_def_property_ui_text(prop, "Channel Color", "Color of the channel in the dope sheet");
  BLR_def_property_update(prop, NC_GPENCIL | NA_EDITED, nullptr);

  /* Next tree node. */
  prop = BLR_def_property(srna, "next_node", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "next");
  BLR_def_property_struct_type(prop, "GreasePencilTreeNode");
  BLR_def_property_ui_text(prop, "Next Node", "The layer tree node after (i.e. above) this one");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);

  /* Previous tree node. */
  prop = BLR_def_property(srna, "prev_node", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "prev");
  BLR_def_property_struct_type(prop, "GreasePencilTreeNode");
  BLR_def_property_ui_text(
      prop, "Previous Node", "The layer tree node before (i.e. below) this one");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);

  /* Parent group. */
  prop = BLR_def_property(srna, "parent_group", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "GreasePencilLayerGroup");
  BLR_def_property_pointer_funcs(
      prop, "rna_GreasePencilTreeNode_parent_layer_group_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Parent Layer Group", "The parent group of this layer tree node");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
}

static void rna_def_grease_pencil_layer(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem rna_enum_layer_blend_modes_items[] = {
      {GP_LAYER_BLEND_NONE, "REGULAR", 0, "Regular", ""},
      {GP_LAYER_BLEND_HARDLIGHT, "HARDLIGHT", 0, "Hard Light", ""},
      {GP_LAYER_BLEND_ADD, "ADD", 0, "Add", ""},
      {GP_LAYER_BLEND_SUBTRACT, "SUBTRACT", 0, "Subtract", ""},
      {GP_LAYER_BLEND_MULTIPLY, "MULTIPLY", 0, "Multiply", ""},
      {GP_LAYER_BLEND_DIVIDE, "DIVIDE", 0, "Divide", ""},
      {0, nullptr, 0, nullptr, nullptr}};

  srna = BLR_def_struct(brna, "GreasePencilLayer", "GreasePencilTreeNode");
  BLR_def_struct_sdna(srna, "GreasePencilLayer");
  BLR_def_struct_ui_text(srna, "Grease Pencil Layer", "Collection of related drawings");
  BLR_def_struct_path_func(srna, "rna_GreasePencilLayer_path");

  /* Frames. */
  prop = BLR_def_property(srna, "frames", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "GreasePencilFrame");
  BLR_def_property_ui_text(prop, "Frames", "Grease Pencil frames");
  BLR_def_property_collection_funcs(prop,
                                    "rna_GreasePencilLayer_frames_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_GreasePencilLayer_frames_get",
                                    "rna_GreasePencilLayer_frames_length",
                                    "rna_GreasePencilLayer_frames_lookup_int",
                                    nullptr,
                                    nullptr);
  rna_def_grease_pencil_frames(brna, prop);

  /* Mask Layers */
  prop = BLR_def_property(srna, "mask_layers", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "masks", nullptr);
  BLR_def_property_struct_type(prop, "GreasePencilLayerMask");
  BLR_def_property_ui_text(prop, "Masks", "List of Masking Layers");
  rna_def_grease_pencil_layer_masks(brna, prop);

  /* Lock Frame. */
  prop = BLR_def_property(srna, "lock_frame", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, "GreasePencilLayerTreeNode", "flag", GP_LAYER_TREE_NODE_MUTE);
  BLR_def_property_ui_icon(prop, ICON_UNLOCKED, 1);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Frame Locked", "Lock current frame displayed by layer");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Opacity */
  prop = BLR_def_property(srna, "opacity", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, "GreasePencilLayer", "opacity");
  BLR_def_property_ui_text(prop, "Opacity", "Layer Opacity");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Tint Color. */
  prop = BLR_def_property(srna, "tint_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_array(prop, 3);
  BLR_def_property_float_funcs(prop,
                               "rna_GreasePencilLayer_tint_color_get",
                               "rna_GreasePencilLayer_tint_color_set",
                               nullptr);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Tint Color", "Color for tinting stroke colors");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Tint Factor. */
  prop = BLR_def_property(srna, "tint_factor", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_funcs(prop,
                               "rna_GreasePencilLayer_tint_factor_get",
                               "rna_GreasePencilLayer_tint_factor_set",
                               nullptr);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Tint Factor", "Factor of tinting color");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Radius Offset. */
  prop = BLR_def_property(srna, "radius_offset", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_float_funcs(prop,
                               "rna_GreasePencilLayer_radius_offset_get",
                               "rna_GreasePencilLayer_radius_offset_set",
                               nullptr);
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 1, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_ui_text(prop, "Radius Offset", "Radius change to apply to current strokes");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "use_lights", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, "GreasePencilLayerTreeNode", "flag", GP_LAYER_TREE_NODE_USE_LIGHTS);
  BLR_def_property_ui_text(
      prop, "Use Lights", "Enable the use of lights on stroke and fill materials");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Pass index for modifiers. */
  prop = BLR_def_property(srna, "pass_index", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_ui_text(prop,
                           "Pass Index",
                           "Identifier that can be used with some modifiers to restrict their "
                           "influence to only certain layers");
  BLR_def_property_int_funcs(prop,
                             "rna_GreasePencilLayer_pass_index_get",
                             "rna_GreasePencilLayer_pass_index_set",
                             nullptr);
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "parent", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "Object");
  BLR_def_property_pointer_funcs(
      prop, nullptr, "rna_GreasePencilLayer_parent_set", nullptr, nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_ID_SELF_CHECK);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Parent", "Parent object");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_dependency_update");

  prop = BLR_def_property(srna, "parent_bone", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "parsubstr");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_GreasePencilLayer_bone_set");
  BLR_def_property_ui_text(
      prop,
      "Parent Bone",
      "Name of parent bone. Only used when the parent object is an armature.");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_dependency_update");

  prop = BLR_def_property(srna, "translation", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_array(prop, 3);
  BLR_def_property_float_sdna(prop, nullptr, "translation");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 1, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_ui_text(prop, "Translation", "Translation of the layer");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "rotation", PROP_FLOAT, PROP_EULER);
  BLR_def_property_array(prop, 3);
  BLR_def_property_float_sdna(prop, nullptr, "rotation");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 1, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_ui_text(prop, "Rotation", "Euler rotation of the layer");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "scale", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_array(prop, 3);
  BLR_def_property_float_sdna(prop, nullptr, "scale");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 1, 3);
  BLR_def_property_ui_text(prop, "Scale", "Scale of the layer");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "viewlayer_render", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "viewlayername");
  BLR_def_property_ui_text(
      prop,
      "ViewLayer",
      "Only include Layer in this View Layer render output (leave blank to include always)");

  prop = BLR_def_property(srna, "use_viewlayer_masks", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(
      prop, "GreasePencilLayerTreeNode", "flag", GP_LAYER_TREE_NODE_DISABLE_MASKS_IN_VIEWLAYER);
  BLR_def_property_ui_text(
      prop, "Use Masks in Render", "Include the mask layers when rendering the view-layer");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "blend_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "blend_mode");
  BLR_def_property_enum_items(prop, rna_enum_layer_blend_modes_items);
  BLR_def_property_ui_text(prop, "Blend Mode", "Blend mode");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "ignore_locked_materials", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, "GreasePencilLayerTreeNode", "flag", GP_LAYER_TREE_NODE_IGNORE_LOCKED_MATERIALS);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "Ignore Material Locking", "Allow editing strokes even if they use locked materials");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, nullptr);
  /* Local transformation matrix. */
  prop = BLR_def_property(srna, "matrix_local", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_multi_array(prop, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Local Matrix", "Local transformation matrix of the layer");
  BLR_def_property_float_funcs(prop, "rna_GreasePencilLayer_matrix_local_get", nullptr, nullptr);
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Inverse transform of layer's parent. */
  prop = BLR_def_property(srna, "matrix_parent_inverse", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_multi_array(prop, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(
      prop, "Inverse Parent Matrix", "Inverse of layer's parent transformation matrix");
  BLR_def_property_float_funcs(
      prop, "rna_GreasePencilLayer_matrix_parent_inverse_get", nullptr, nullptr);

  BLR_api_grease_pencil_layer(srna);
}

static void rna_def_grease_pencil_layers(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *prop;

  BLR_def_property_srna(cprop, "GreasePencilv3Layers");
  srna = BLR_def_struct(brna, "GreasePencilv3Layers", nullptr);
  BLR_def_struct_sdna(srna, "GreasePencil");
  BLR_def_struct_ui_text(srna, "Grease Pencil Layers", "Collection of Grease Pencil layers");

  prop = BLR_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "GreasePencilLayer");
  BLR_def_property_pointer_funcs(prop,
                                 "rna_GreasePencil_active_layer_get",
                                 "rna_GreasePencil_active_layer_set",
                                 nullptr,
                                 nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Active Layer", "Active Grease Pencil layer");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA | NA_SELECTED, nullptr);

  BLR_api_grease_pencil_layers(srna);
}

const EnumPropertyItem enum_layergroup_color_items[] = {
    {LAYERGROUP_COLOR_NONE, "NONE", ICON_X, "Reset color tag", ""},
    {LAYERGROUP_COLOR_01, "COLOR1", ICON_LAYERGROUP_COLOR_01, "Color tag 1", ""},
    {LAYERGROUP_COLOR_02, "COLOR2", ICON_LAYERGROUP_COLOR_02, "Color tag 2", ""},
    {LAYERGROUP_COLOR_03, "COLOR3", ICON_LAYERGROUP_COLOR_03, "Color tag 3", ""},
    {LAYERGROUP_COLOR_04, "COLOR4", ICON_LAYERGROUP_COLOR_04, "Color tag 4", ""},
    {LAYERGROUP_COLOR_05, "COLOR5", ICON_LAYERGROUP_COLOR_05, "Color tag 5", ""},
    {LAYERGROUP_COLOR_06, "COLOR6", ICON_LAYERGROUP_COLOR_06, "Color tag 6", ""},
    {LAYERGROUP_COLOR_07, "COLOR7", ICON_LAYERGROUP_COLOR_07, "Color tag 7", ""},
    {LAYERGROUP_COLOR_08, "COLOR8", ICON_LAYERGROUP_COLOR_08, "Color tag 8", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

static void rna_def_grease_pencil_layer_group(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "GreasePencilLayerGroup", "GreasePencilTreeNode");
  BLR_def_struct_sdna(srna, "GreasePencilLayerTreeGroup");
  BLR_def_struct_ui_text(srna, "Grease Pencil Layer Group", "Group of Grease Pencil layers");
  BLR_def_struct_path_func(srna, "rna_GreasePencilLayerGroup_path");

  /* Expanded */
  prop = BLR_def_property(srna, "is_expanded", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, "GreasePencilLayerTreeNode", "flag", GP_LAYER_TREE_NODE_EXPANDED);
  BLR_def_property_ui_text(prop, "Expanded", "The layer group is expanded in the UI");
  BLR_def_property_flag(prop, PROP_LIB_EXCEPTION);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_GreasePencilLayerGroup_is_expanded_set");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Color tag. */
  prop = BLR_def_property(srna, "color_tag", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_funcs(prop, "rna_group_color_tag_get", "rna_group_color_tag_set", nullptr);
  BLR_def_property_enum_items(prop, enum_layergroup_color_items);

  /* Children */
  prop = BLR_def_property(srna, "children", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "GreasePencilTreeNode");
  BLR_def_property_collection_funcs(prop,
                                    "rna_GreasePencilLayerGroup_children_begin",
                                    "rna_GreasePencilLayerGroup_children_next",
                                    nullptr,
                                    "rna_GreasePencilLayerGroup_children_get",
                                    "rna_GreasePencilLayerGroup_children_length",
                                    "rna_GreasePencilLayerGroup_children_lookup_int",
                                    nullptr,
                                    nullptr);
  BLR_def_property_ui_text(prop,
                           "Children",
                           "The direct children of this layer group. Ordered by stack order, "
                           "meaning the first child is the bottom most child in the layer tree.");
}

static void rna_def_grease_pencil_layer_groups(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *prop;

  BLR_def_property_srna(cprop, "GreasePencilv3LayerGroup");
  srna = BLR_def_struct(brna, "GreasePencilv3LayerGroup", nullptr);
  BLR_def_struct_sdna(srna, "GreasePencil");
  BLR_def_struct_ui_text(srna, "Grease Pencil Group", "Collection of Grease Pencil layers");

  prop = BLR_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "GreasePencilLayerGroup");
  BLR_def_property_pointer_funcs(prop,
                                 "rna_GreasePencil_active_group_get",
                                 "rna_GreasePencil_active_group_set",
                                 nullptr,
                                 nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Active Layer Group", "Active Grease Pencil layer group");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA | NA_SELECTED, nullptr);

  BLR_api_grease_pencil_layer_groups(srna);
}

static void rna_def_grease_pencil_onion_skinning(StructRNA *srna)
{
  PropertyRNA *prop;

  static const EnumPropertyItem prop_enum_onion_modes_items[] = {
      {GP_ONION_SKINNING_MODE_ABSOLUTE,
       "ABSOLUTE",
       0,
       "Frames",
       "Frames in absolute range of the scene frame"},
      {GP_ONION_SKINNING_MODE_RELATIVE,
       "RELATIVE",
       0,
       "Keyframes",
       "Frames in relative range of the Grease Pencil keyframes"},
      {GP_ONION_SKINNING_MODE_SELECTED, "SELECTED", 0, "Selected", "Only selected keyframes"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem prop_enum_onion_keyframe_type_items[] = {
      {GREASE_PENCIL_ONION_SKINNING_FILTER_ALL, "ALL", 0, "All", "Include all Keyframe types"},
      {GP_ONION_SKINNING_FILTER_KEYTYPE_KEYFRAME,
       "KEYFRAME",
       ICON_KEYTYPE_KEYFRAME_VEC,
       "Keyframe",
       "Normal keyframe, e.g. for key poses"},
      {GP_ONION_SKINNING_FILTER_KEYTYPE_BREAKDOWN,
       "BREAKDOWN",
       ICON_KEYTYPE_BREAKDOWN_VEC,
       "Breakdown",
       "A breakdown pose, e.g. for transitions between key poses"},
      {GP_ONION_SKINNING_FILTER_KEYTYPE_MOVEHOLD,
       "MOVING_HOLD",
       ICON_KEYTYPE_MOVING_HOLD_VEC,
       "Moving Hold",
       "A keyframe that is part of a moving hold"},
      {GP_ONION_SKINNING_FILTER_KEYTYPE_EXTREME,
       "EXTREME",
       ICON_KEYTYPE_EXTREME_VEC,
       "Extreme",
       "An 'extreme' pose, or some other purpose as needed"},
      {GP_ONION_SKINNING_FILTER_KEYTYPE_JITTER,
       "JITTER",
       ICON_KEYTYPE_JITTER_VEC,
       "Jitter",
       "A filler or baked keyframe for keying on ones, or some other purpose as needed"},
      {BEZT_KEYTYPE_GENERATED,
       "GENERATED",
       ICON_KEYTYPE_GENERATED_VEC,
       "Generated",
       "A key generated automatically by a tool, not manually created"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "ghost_before_range", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "onion_skinning_settings.num_frames_before");
  BLR_def_property_range(prop, 0, 120);
  BLR_def_parameter_clear_flags(prop, PROP_ANIMATABLE, ParameterFlag(0));
  BLR_def_property_ui_text(prop,
                           "Frames Before",
                           "Maximum number of frames to show before current frame "
                           "(0 = don't show any frames before current)");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "ghost_after_range", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "onion_skinning_settings.num_frames_after");
  BLR_def_property_range(prop, 0, 120);
  BLR_def_parameter_clear_flags(prop, PROP_ANIMATABLE, ParameterFlag(0));
  BLR_def_property_ui_text(prop,
                           "Frames After",
                           "Maximum number of frames to show after current frame "
                           "(0 = don't show any frames after current)");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "use_ghost_custom_colors", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "onion_skinning_settings.flag", GP_ONION_SKINNING_USE_CUSTOM_COLORS);
  BLR_def_parameter_clear_flags(prop, PROP_ANIMATABLE, ParameterFlag(0));
  BLR_def_property_ui_text(prop, "Use Custom Ghost Colors", "Use custom colors for ghost frames");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "before_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_float_sdna(prop, nullptr, "onion_skinning_settings.color_before");
  BLR_def_property_array(prop, 3);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_parameter_clear_flags(prop, PROP_ANIMATABLE, ParameterFlag(0));
  BLR_def_property_ui_text(prop, "Before Color", "Base color for ghosts before the active frame");
  BLR_def_property_update(prop,
                          NC_SCREEN | NC_SCENE | ND_TOOLSETTINGS | ND_DATA | NC_GPENCIL,
                          "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "after_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_float_sdna(prop, nullptr, "onion_skinning_settings.color_after");
  BLR_def_property_array(prop, 3);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_parameter_clear_flags(prop, PROP_ANIMATABLE, ParameterFlag(0));
  BLR_def_property_ui_text(prop, "After Color", "Base color for ghosts after the active frame");
  BLR_def_property_update(prop,
                          NC_SCREEN | NC_SCENE | ND_TOOLSETTINGS | ND_DATA | NC_GPENCIL,
                          "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "onion_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "onion_skinning_settings.mode");
  BLR_def_property_enum_items(prop, prop_enum_onion_modes_items);
  BLR_def_parameter_clear_flags(prop, PROP_ANIMATABLE, ParameterFlag(0));
  BLR_def_property_ui_text(prop, "Mode", "Mode to display frames");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "onion_keyframe_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "onion_skinning_settings.filter");
  BLR_def_parameter_clear_flags(prop, PROP_ANIMATABLE, ParameterFlag(0));
  BLR_def_property_enum_items(prop, prop_enum_onion_keyframe_type_items);
  BLR_def_property_ui_text(prop, "Filter by Type", "Type of keyframe (for filtering)");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_GPENCIL);
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "use_onion_fade", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "onion_skinning_settings.flag", GP_ONION_SKINNING_USE_FADE);
  BLR_def_parameter_clear_flags(prop, PROP_ANIMATABLE, ParameterFlag(0));
  BLR_def_property_ui_text(
      prop, "Fade", "Display onion keyframes with a fade in color transparency");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "use_onion_loop", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "onion_skinning_settings.flag", GP_ONION_SKINNING_SHOW_LOOP);
  BLR_def_parameter_clear_flags(prop, PROP_ANIMATABLE, ParameterFlag(0));
  BLR_def_property_ui_text(
      prop, "Show Start Frame", "Display onion keyframes for looping animations");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  prop = BLR_def_property(srna, "onion_factor", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "onion_skinning_settings.opacity");
  BLR_def_property_range(prop, 0.0, 1.0f);
  BLR_def_parameter_clear_flags(prop, PROP_ANIMATABLE, ParameterFlag(0));
  BLR_def_property_ui_text(prop, "Onion Opacity", "Change fade opacity of displayed onion frames");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");
}

static void rna_def_grease_pencil_data(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "GreasePencil", "ID");
  BLR_def_struct_sdna(srna, "GreasePencil");
  BLR_def_struct_ui_text(srna, "Grease Pencil", "Grease Pencil data-block");
  BLR_def_struct_ui_icon(srna, ICON_OUTLINER_DATA_GREASEPENCIL);

  /* attributes */
  rna_def_attributes_common(srna, AttributeOwnerType::GreasePencil);

  /* Animation Data */
  rna_def_animdata_common(srna);

  /* Materials */
  prop = BLR_def_property(srna, "materials", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "material_array", "material_array_num");
  BLR_def_property_struct_type(prop, "Material");
  BLR_def_property_ui_text(prop, "Materials", "");
  BLR_def_property_srna(prop, "IDMaterials"); /* see rna_ID.cc */
  BLR_def_property_collection_funcs(prop,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    "rna_IDMaterials_assign_int");

  /* Layers */
  prop = BLR_def_property(srna, "layers", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "GreasePencilLayer");
  BLR_def_property_collection_funcs(prop,
                                    "rna_iterator_grease_pencil_layers_begin",
                                    "rna_iterator_grease_pencil_layers_next",
                                    nullptr,
                                    "rna_iterator_grease_pencil_layers_get",
                                    "rna_iterator_grease_pencil_layers_length",
                                    nullptr, /* TODO */
                                    nullptr, /* TODO */
                                    nullptr);
  BLR_def_property_ui_text(prop, "Layers", "Grease Pencil layers");
  rna_def_grease_pencil_layers(brna, prop);

  /* Layer Groups */
  prop = BLR_def_property(srna, "layer_groups", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "GreasePencilLayerGroup");
  BLR_def_property_collection_funcs(prop,
                                    "rna_iterator_grease_pencil_layer_groups_begin",
                                    "rna_iterator_grease_pencil_layer_groups_next",
                                    nullptr,
                                    "rna_iterator_grease_pencil_layer_groups_get",
                                    "rna_iterator_grease_pencil_layer_groups_length",
                                    nullptr, /* TODO */
                                    nullptr, /* TODO */
                                    nullptr);
  BLR_def_property_ui_text(prop, "Layer Groups", "Grease Pencil layer groups");
  rna_def_grease_pencil_layer_groups(brna, prop);

  /* Root nodes. */
  prop = BLR_def_property(srna, "root_nodes", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "GreasePencilTreeNode");
  BLR_def_property_collection_funcs(prop,
                                    "rna_iterator_grease_pencil_root_nodes_begin",
                                    "rna_iterator_grease_pencil_root_nodes_next",
                                    nullptr,
                                    "rna_iterator_grease_pencil_root_nodes_get",
                                    "rna_iterator_grease_pencil_root_nodes_length",
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_def_property_ui_text(prop,
                           "Root Nodes",
                           "The root nodes of the layer tree. Ordered by stack order, meaning the "
                           "first node is the bottom most node in the layer tree.");

  prop = BLR_def_property(srna, "use_autolock_layers", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", GREASE_PENCIL_AUTOLOCK_LAYERS);
  BLR_def_property_ui_text(
      prop,
      "Auto-Lock Layers",
      "Automatically lock all layers except the active one to avoid accidental changes");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_autolock");

  /* Uses a single flag, because the depth order can only be 2D or 3D. */
  prop = BLR_def_property(srna, "stroke_depth_order", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, rna_enum_stroke_depth_order_items);
  BLR_def_property_ui_text(
      prop,
      "Stroke Depth Order",
      "Defines how the strokes are ordered in 3D space (for objects not displayed 'In Front')");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_grease_pencil_update");

  /* Onion skinning. */
  rna_def_grease_pencil_onion_skinning(srna);

  BLR_api_grease_pencil(srna);
}

void BLR_def_grease_pencil(BlenderRNA *brna)
{
  rna_def_grease_pencil_data(brna);
  rna_def_grease_pencil_tree_node(brna);
  rna_def_grease_pencil_layer(brna);
  rna_def_grease_pencil_layer_mask(brna);
  rna_def_grease_pencil_layer_group(brna);
  rna_def_grease_pencil_frame(brna);
  rna_def_grease_pencil_drawing(brna);
}

}  // namespace blinder

#endif
