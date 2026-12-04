/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLD_scene_types.h"
#include "BLD_sequence_types.h"

#include "BLD_math_rotation_c.hh"
#include "BLD_string.hh"
#include "BLD_string_utf8_symbols.hh"

#include "BLDT_translation.hh"

#include "BLK_animsys.hh"
#include "BLK_layer.hh"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"
#include "BLR_path.hh"
#include "BLR_types.hh"
#include "rna_internal.hh"

#include "UI_resources.hh"

#include "SEQ_effects.hh"
#include "SEQ_sequencer.hh"
#include "SEQ_sound.hh"

#include "WM_types.hh"

#include "MEM_guardedalloc.h"

namespace blinder {

struct EffectInfo {
  const char *struct_name;
  const char *ui_name;
  const char *ui_desc;
  void (*func)(StructRNA *);
  int inputs;
};

/* These wrap strangely, disable formatting for fixed indentation and wrapping. */
/* clang-format off */
#define BLR_ENUM_SEQUENCER_VIDEO_MODIFIER_TYPE_ITEMS \
  {eSeqModifierType_BrightContrast, "BRIGHT_CONTRAST", ICON_MOD_BRIGHTNESS_CONTRAST, "Brightness/Contrast", ""}, \
  {eSeqModifierType_ColorBalance, "COLOR_BALANCE", ICON_MOD_COLOR_BALANCE, "Color Balance", ""}, \
  {eSeqModifierType_Compositor, "COMPOSITOR", ICON_NODE_COMPOSITING, "Compositor", ""}, \
  {eSeqModifierType_Curves, "CURVES", ICON_MOD_CURVES, "Curves", ""}, \
  {eSeqModifierType_HueCorrect, "HUE_CORRECT", ICON_MOD_HUE_CORRECT, "Hue Correct", ""}, \
  {eSeqModifierType_Mask, "MASK", ICON_MOD_MASK, "Mask", ""}, \
  {eSeqModifierType_Tonemap, "TONEMAP", ICON_MOD_TONEMAP, "Tone Map", ""}, \
  {eSeqModifierType_WhiteBalance, "WHITE_BALANCE", ICON_MOD_WHITE_BALANCE, "White Balance", ""}

#define BLR_ENUM_SEQUENCER_AUDIO_MODIFIER_TYPE_ITEMS \
  {eSeqModifierType_SoundEqualizer, "SOUND_EQUALIZER", ICON_NONE, "Sound Equalizer", ""}, \
  {eSeqModifierType_Pitch, "PITCH", ICON_NONE, "Pitch", ""}, \
  {eSeqModifierType_Echo, "ECHO", ICON_NONE, "Echo", ""}
/* clang-format on */

const EnumPropertyItem rna_enum_strip_modifier_type_items[] = {
    BLR_ENUM_SEQUENCER_VIDEO_MODIFIER_TYPE_ITEMS,
    BLR_ENUM_SEQUENCER_AUDIO_MODIFIER_TYPE_ITEMS,
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_strip_video_modifier_type_items[] = {
    BLR_ENUM_SEQUENCER_VIDEO_MODIFIER_TYPE_ITEMS,
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_strip_sound_modifier_type_items[] = {
    BLR_ENUM_SEQUENCER_AUDIO_MODIFIER_TYPE_ITEMS,
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_strip_color_items[] = {
    {STRIP_COLOR_NONE, "NONE", ICON_X, "None", "Assign no color tag to the collection"},
    {STRIP_COLOR_01, "COLOR_01", ICON_STRIP_COLOR_01, "Color 01", ""},
    {STRIP_COLOR_02, "COLOR_02", ICON_STRIP_COLOR_02, "Color 02", ""},
    {STRIP_COLOR_03, "COLOR_03", ICON_STRIP_COLOR_03, "Color 03", ""},
    {STRIP_COLOR_04, "COLOR_04", ICON_STRIP_COLOR_04, "Color 04", ""},
    {STRIP_COLOR_05, "COLOR_05", ICON_STRIP_COLOR_05, "Color 05", ""},
    {STRIP_COLOR_06, "COLOR_06", ICON_STRIP_COLOR_06, "Color 06", ""},
    {STRIP_COLOR_07, "COLOR_07", ICON_STRIP_COLOR_07, "Color 07", ""},
    {STRIP_COLOR_08, "COLOR_08", ICON_STRIP_COLOR_08, "Color 08", ""},
    {STRIP_COLOR_09, "COLOR_09", ICON_STRIP_COLOR_09, "Color 09", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_strip_scale_method_items[] = {
    {SEQ_SCALE_TO_FIT,
     "FIT",
     0,
     "Scale to Fit",
     "Fits the image bounds inside the canvas, avoiding crops while maintaining aspect ratio"},
    {SEQ_SCALE_TO_FILL,
     "FILL",
     0,
     "Scale to Fill",
     "Fills the canvas edge-to-edge, cropping if needed, while maintaining aspect ratio"},
    {SEQ_STRETCH_TO_FILL,
     "STRETCH",
     0,
     "Stretch to Fill",
     "Stretches image bounds to the canvas without preserving aspect ratio"},
    {SEQ_USE_ORIGINAL_SIZE,
     "ORIGINAL",
     0,
     "Use Original Size",
     "Display image at its original size"},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_strip_overlap_mode_items[] = {
    {SEQ_OVERLAP_RIPPLE,
     "RIPPLE",
     ICON_SEQ_OVERLAP_RIPPLE,
     "Ripple",
     "Push the strips that are in the way further along the timeline, keeping the spacing "
     "between them intact"},
    {SEQ_OVERLAP_OVERWRITE,
     "OVERWRITE",
     ICON_SEQ_OVERLAP_OVERWRITE,
     "Overwrite",
     "Replace the covered part of the strips that are in the way, trimming or splitting them"},
    {SEQ_OVERLAP_SHUFFLE,
     "SHUFFLE",
     ICON_SEQ_OVERLAP_SHUFFLE,
     "Shuffle",
     "Move the transformed strips to the nearest free space, leaving every other strip where "
     "it is"},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_pitch_mode_items[] = {
    {ePitchMode::PITCH_MODE_SEMITONES,
     "SEMITONES",
     0,
     "Semitones",
     "Shift pitch using semitones and cents"},
    {ePitchMode::PITCH_MODE_RATIO, "RATIO", 0, "Ratio", "Shift pitch using a direct ratio"},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_pitch_quality_items[] = {
    {ePitchQuality::PITCH_QUALITY_HIGH,
     "HIGH",
     0,
     "High",
     "Prioritize high-quality pitch processing"},
    {ePitchQuality::PITCH_QUALITY_FAST, "FAST", 0, "Fast", "Prioritize speed over audio quality"},
    {ePitchQuality::PITCH_QUALITY_CONSISTENT,
     "CONSISTENT",
     0,
     "Consistent",
     "Prioritize consistency for dynamic pitch changes"},
    {0, nullptr, 0, nullptr, nullptr},
};

}  // namespace blinder

#ifdef BLR_RUNTIME

#  include <algorithm>

#  include <fmt/format.h>

#  include "BLD_node_types.h"
#  include "BLD_vfont_types.h"

#  include "BLD_iterator.hh"
#  include "BLD_listbase.hh"
#  include "BLD_path_utils.hh"
#  include "BLD_string.hh"
#  include "BLD_string_utf8.hh"
#  include "BLD_string_utils.hh"

#  include "BLK_anim_data.hh"
#  include "BLK_context.hh"
#  include "BLK_global.hh"
#  include "BLK_node_runtime.hh"
#  include "BLK_report.hh"

#  include "WM_api.hh"

#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"

#  include "IMB_imbuf.hh"

#  include "MOV_read.hh"

#  include "NOD_nodes_srna.hh"

#  include "ED_sequencer.hh"

#  include "SEQ_add.hh"
#  include "SEQ_channels.hh"
#  include "SEQ_edit.hh"
#  include "SEQ_iterator.hh"
#  include "SEQ_modifier.hh"
#  include "SEQ_prefetch.hh"
#  include "SEQ_proxy.hh"
#  include "SEQ_relations.hh"
#  include "SEQ_retiming.hh"
#  include "SEQ_select.hh"
#  include "SEQ_transform.hh"
#  include "SEQ_utils.hh"

namespace blinder {

struct StripSearchData {
  Strip *strip;
  void *data;
  StripModifierData *smd;
};

static void rna_StripElement_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);

  if (ed) {
    StripElem *se = static_cast<StripElem *>(ptr->data);
    Strip *strip;

    /* slow but we can't avoid! */
    strip = seq::strip_from_strip_elem(&ed->seqbase, se);
    if (strip) {
      seq::relations_invalidate_cache_raw(scene, strip);
    }
  }
}

static void rna_Strip_invalidate_raw_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);

  if (ed) {
    Strip *strip = static_cast<Strip *>(ptr->data);

    seq::relations_invalidate_cache_raw(scene, strip);
    seq::relations_tag_temporary_animation_frame(scene);
  }
}

static void rna_Strip_invalidate_preprocessed_update(Main * /*bmain*/,
                                                     Scene * /*scene*/,
                                                     PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);

  if (ed) {
    Strip *strip = static_cast<Strip *>(ptr->data);

    seq::relations_invalidate_cache(scene, strip);
    seq::relations_tag_temporary_animation_frame(scene);
  }
}

static void rna_Strip_mute_update(bContext *C, PointerRNA *ptr)
{
  ed::vse::sync_active_scene_and_time_with_scene_strip(*C);
  rna_Strip_invalidate_raw_update(nullptr, nullptr, ptr);
}

static void UNUSED_FUNCTION(rna_Strip_invalidate_composite_update)(Main * /*bmain*/,
                                                                   Scene * /*scene*/,
                                                                   PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);

  if (ed) {
    Strip *strip = static_cast<Strip *>(ptr->data);

    seq::relations_invalidate_cache(scene, strip);
  }
}

static void rna_Strip_scene_sync_update(bContext *C, PointerRNA *ptr)
{
  Main *bmain = CTX_data_main(C);
  Scene *scene = CTX_data_sequencer_scene(C);
  ed::vse::sync_active_scene_and_time_with_scene_strip(*C);
  rna_Strip_invalidate_raw_update(bmain, scene, ptr);
  DEG_id_tag_update(&scene->id, ID_RECALC_AUDIO | ID_RECALC_SEQUENCER_STRIPS);
  DEG_relations_tag_update(bmain);
}

static void rna_SceneStrip_scene_set(PointerRNA *ptr, PointerRNA value, ReportList * /*reports*/)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *new_scene = static_cast<Scene *>(value.data);

  if (strip->scene == new_scene) {
    return;
  }

  strip->scene = new_scene;

  MEM_SAFE_DELETE(strip->scene_view_layer_name);
  if (new_scene != nullptr) {
    strip->scene_view_layer_name = BLD_strdup(BLK_view_layer_default_render(new_scene)->name);
  }
}

static PointerRNA rna_SceneStrip_view_layer_get(PointerRNA *ptr)
{
  const Strip *strip = static_cast<const Strip *>(ptr->data);
  Scene *scene = strip->scene;
  if (scene == nullptr) {
    return {};
  }
  ViewLayer *view_layer = BLK_view_layer_find(scene, strip->scene_view_layer_name);
  return BLR_pointer_create_id_subdata(scene->id, BLR_ViewLayer, view_layer);
}

/**
 * Check whether `value` is acceptable as a view layer for a scene strip whose scene is `scene`.
 */
static bool rna_SceneStrip_view_layer_is_compatible(const Scene *scene, PointerRNA value)
{
  if (scene == nullptr) {
    return false;
  }
  if (value.owner_id != nullptr && value.owner_id != &scene->id) {
    return false;
  }
  const ViewLayer *view_layer = static_cast<const ViewLayer *>(value.data);
  if (view_layer == nullptr) {
    return false;
  }
  for (const ViewLayer &vl : scene->view_layers) {
    if (&vl == view_layer) {
      return true;
    }
  }
  return false;
}

static void rna_SceneStrip_view_layer_set(PointerRNA *ptr,
                                          PointerRNA value,
                                          ReportList * /*reports*/)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  if (strip->scene == nullptr) {
    return;
  }
  if (!rna_SceneStrip_view_layer_is_compatible(strip->scene, value)) {
    return;
  }
  const ViewLayer *view_layer = static_cast<const ViewLayer *>(value.data);
  if (view_layer == nullptr) {
    MEM_delete(strip->scene_view_layer_name);
    strip->scene_view_layer_name = BLD_strdup(BLK_view_layer_default_render(strip->scene)->name);
    return;
  }

  MEM_delete(strip->scene_view_layer_name);
  strip->scene_view_layer_name = BLD_strdup(view_layer->name);
}

static bool rna_SceneStrip_view_layer_poll(PointerRNA *ptr, PointerRNA value)
{
  const Strip *strip = static_cast<const Strip *>(ptr->data);
  return rna_SceneStrip_view_layer_is_compatible(strip->scene, value);
}

static void rna_Strip_use_strip(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = reinterpret_cast<Scene *>(ptr->owner_id);

  /* General update callback. */
  rna_Strip_invalidate_raw_update(bmain, scene, ptr);
  /* Changing recursion changes set of IDs which needs to be remapped by the copy-on-evaluation.
   * the only way for this currently is to tag the ID for ID_RECALC_SYNC_TO_EVAL. */
  Editing *ed = seq::editing_get(scene);
  if (ed) {
    Strip *strip = static_cast<Strip *>(ptr->data);
    if (strip->scene != nullptr) {
      DEG_id_tag_update(&strip->scene->id, ID_RECALC_SYNC_TO_EVAL);
    }
  }
  /* The sequencer scene is to be updated as well, including new relations from the nested
   * sequencer. */
  DEG_id_tag_update(&scene->id, ID_RECALC_SEQUENCER_STRIPS);
  DEG_relations_tag_update(bmain);
}

static void add_strips_from_seqbase(const ListBaseT<Strip> *seqbase, Vector<Strip *> &strips)
{
  for (Strip &strip : *seqbase) {
    strips.append(&strip);

    if (strip.type == STRIP_TYPE_META) {
      add_strips_from_seqbase(&strip.seqbase, strips);
    }
  }
}

struct StripsAllIterator {
  Vector<Strip *> strips;
  int index;
};

static std::optional<std::string> rna_SequenceEditor_path(const PointerRNA * /*ptr*/)
{
  return "sequence_editor";
}

static void rna_SequenceEditor_strips_all_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);

  StripsAllIterator *strip_iter = MEM_new<StripsAllIterator>(__func__);
  strip_iter->index = 0;
  add_strips_from_seqbase(&ed->seqbase, strip_iter->strips);

  BLD_Iterator *bli_iter = MEM_new_zeroed<BLD_Iterator>(__func__);
  iter->internal.custom = bli_iter;
  bli_iter->data = strip_iter;

  Strip **strip_arr = strip_iter->strips.begin();
  bli_iter->current = *strip_arr;
  iter->valid = bli_iter->current != nullptr;
}

static void rna_SequenceEditor_strips_all_next(CollectionPropertyIterator *iter)
{
  BLD_Iterator *bli_iter = static_cast<BLD_Iterator *>(iter->internal.custom);
  StripsAllIterator *strip_iter = static_cast<StripsAllIterator *>(bli_iter->data);

  strip_iter->index++;
  Strip **strip_arr = strip_iter->strips.begin();
  bli_iter->current = *(strip_arr + strip_iter->index);

  iter->valid = bli_iter->current != nullptr && strip_iter->index < strip_iter->strips.size();
}

static PointerRNA rna_SequenceEditor_strips_all_get(CollectionPropertyIterator *iter)
{
  Strip *strip = static_cast<Strip *>(
      (static_cast<BLD_Iterator *>(iter->internal.custom))->current);
  return BLR_pointer_create_with_parent(iter->parent, BLR_Strip, strip);
}

static void rna_SequenceEditor_strips_all_end(CollectionPropertyIterator *iter)
{
  BLD_Iterator *bli_iter = static_cast<BLD_Iterator *>(iter->internal.custom);
  StripsAllIterator *strip_iter = static_cast<StripsAllIterator *>(bli_iter->data);

  MEM_delete(strip_iter);
  MEM_delete(bli_iter);
}

static bool rna_SequenceEditor_strips_all_lookup_string(PointerRNA *ptr,
                                                        const char *key,
                                                        PointerRNA *r_ptr)
{
  ID *id = ptr->owner_id;
  Scene *scene = id_cast<Scene *>(id);

  Strip *strip = seq::lookup_strip_by_name(scene->ed, key);
  if (strip) {
    rna_pointer_create_with_ancestors(*ptr, BLR_Strip, strip, *r_ptr);
    return true;
  }
  return false;
}

static void rna_SequenceEditor_update_cache(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = scene->ed;

  seq::relations_free_imbuf(scene, &ed->seqbase, false);
  seq::cache_cleanup(scene, seq::CacheCleanup::SourceImage | seq::CacheCleanup::FinalAndIntra);
}

static void rna_SequenceEditor_cache_settings_changed(Main * /*bmain*/,
                                                      Scene * /*scene*/,
                                                      PointerRNA *ptr)
{
  seq::cache_settings_changed(id_cast<Scene *>(ptr->owner_id));
}

/* internal use */
static int rna_Strip_elements_length(PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);

  return strip->data->stripdata_num;
}

static void rna_Strip_elements_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  rna_iterator_array_begin(iter,
                           ptr,
                           static_cast<void *>(strip->data->stripdata),
                           sizeof(StripElem),
                           rna_Strip_elements_length(ptr),
                           0,
                           nullptr);
}

static int rna_Strip_retiming_keys_length(PointerRNA *ptr)
{
  return seq::retiming_keys_count(static_cast<Strip *>(ptr->data));
}

static void rna_Strip_retiming_keys_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  rna_iterator_array_begin(iter,
                           ptr,
                           static_cast<void *>(strip->retiming_keys),
                           sizeof(SeqRetimingKey),
                           seq::retiming_keys_count(strip),
                           0,
                           nullptr);
}

static Strip *strip_by_key_find(Scene *scene, SeqRetimingKey *key)
{
  Editing *ed = seq::editing_get(scene);
  VectorSet strips = seq::query_all_strips_recursive(&ed->seqbase);
  for (Strip *strip : strips) {
    if (seq::retiming_keys_get(strip).contains_ptr(key)) {
      return strip;
    }
  }

  return nullptr;
}

static std::optional<std::string> rna_Strip_retiming_key_path(const PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  SeqRetimingKey *key = static_cast<SeqRetimingKey *>(ptr->data);
  const Strip *strip = strip_by_key_find(scene, key);

  if (strip == nullptr) {
    return "";
  }

  char name_esc[(sizeof(strip->name) - 2) * 2];
  BLD_str_escape(name_esc, strip->name + 2, sizeof(name_esc));
  return fmt::format("sequence_editor.strips_all[\"{}\"].retiming_keys[{}]",
                     name_esc,
                     seq::retiming_key_index_get(strip, key));
}

static void rna_Strip_retiming_key_remove(ID *id, SeqRetimingKey *key)
{
  Scene *scene = id_cast<Scene *>(id);
  Strip *strip = strip_by_key_find(scene, key);

  if (strip == nullptr) {
    return;
  }

  seq::retiming_remove_key(strip, key);

  seq::relations_invalidate_cache_raw(scene, strip);
  WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, nullptr);
}

static int rna_Strip_retiming_key_frame_get(PointerRNA *ptr)
{
  SeqRetimingKey *key = static_cast<SeqRetimingKey *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Strip *strip = strip_by_key_find(scene, key);

  if (strip == nullptr) {
    return 0;
  }

  return seq::retiming_key_frame_get(scene, strip, key);
}

static void rna_Strip_retiming_key_frame_set(PointerRNA *ptr, int value)
{
  SeqRetimingKey *key = static_cast<SeqRetimingKey *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Strip *strip = strip_by_key_find(scene, key);

  if (strip == nullptr) {
    return;
  }

  seq::retiming_key_frame_set(scene, strip, key, value);
  seq::relations_invalidate_cache_raw(scene, strip);
}

static bool rna_SequenceEditor_selected_retiming_key_get(PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  return seq::retiming_selection_get(seq::editing_get(scene)).size() != 0;
}

static void rna_Strip_views_format_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  Strip &strip = *static_cast<Strip *>(ptr->data);
  if (strip.type == STRIP_TYPE_MOVIE) {
    seq::movie_metadata_invalidate(strip);
  }
  rna_Strip_invalidate_raw_update(bmain, scene, ptr);
}

static void do_strip_frame_change_update(Scene *scene, Strip *strip)
{
  ListBaseT<Strip> *seqbase = seq::get_seqbase_by_strip(scene, strip);

  seq::transform_shuffle_vertical(seqbase, {strip}, scene);

  if (strip->type == STRIP_TYPE_SOUND) {
    DEG_id_tag_update(&scene->id, ID_RECALC_SEQUENCER_STRIPS);
  }
}

/* A simple wrapper around above func, directly usable as prop update func.
 * Also invalidate cache if needed.
 */
static void rna_Strip_frame_change_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  do_strip_frame_change_update(scene, static_cast<Strip *>(ptr->data));
}

static int rna_Strip_left_handle_get(PointerRNA *ptr)
{
  return (static_cast<Strip *>(ptr->data))->left_handle();
}

static int rna_Strip_right_handle_get(PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  return (static_cast<Strip *>(ptr->data))->right_handle(scene);
}

static int rna_Strip_content_end_get(PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  return (static_cast<Strip *>(ptr->data))->content_end(scene);
}

static void rna_Strip_left_handle_set(PointerRNA *ptr, int value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  strip->left_handle_set(scene, value);
  do_strip_frame_change_update(scene, strip);
  seq::relations_invalidate_cache(scene, strip);
}

static void rna_Strip_right_handle_set(PointerRNA *ptr, int value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  strip->right_handle_set(scene, value);
  do_strip_frame_change_update(scene, strip);
  seq::relations_invalidate_cache(scene, strip);
}

static void rna_Strip_content_start_set(PointerRNA *ptr, float value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  seq::transform_translate_strip(scene, strip, value - strip->start);
  do_strip_frame_change_update(scene, strip);
  seq::relations_invalidate_cache(scene, strip);
}

static void rna_Strip_left_handle_offset_set(PointerRNA *ptr, float value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  seq::relations_invalidate_cache(scene, strip);
  strip->startofs = value;
}

static void rna_Strip_right_handle_offset_set(PointerRNA *ptr, float value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  seq::relations_invalidate_cache(scene, strip);
  strip->end_offset_set(value);
}

static int strip_content_trim_max(const Strip *strip, const int anim_offset)
{
  /* Hold frames (negative `startofs`/`end_offset`) must not be counted as available content. */
  return strip->content_length() + anim_offset - std::max(0, int(strip->startofs)) -
         std::max(0, int(strip->end_offset())) - 1;
}

static void rna_Strip_content_trim_start_set(PointerRNA *ptr, int value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  value = std::clamp(value, 0, strip_content_trim_max(strip, strip->anim_startofs));

  /* As `anim_startofs` is changed, strip shrinks on the right with left handle position unchanged.
   * To give the appearance as if the strip is trimmed from the left, add move compensation. */
  seq::transform_translate_strip(scene, strip, value - strip->anim_startofs);
  strip->anim_startofs = value;

  seq::add_update_content_length(G.main, scene, strip);
  do_strip_frame_change_update(scene, strip);
}

static void rna_Strip_content_trim_end_set(PointerRNA *ptr, int value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  strip->anim_endofs = std::clamp(value, 0, strip_content_trim_max(strip, strip->anim_endofs));

  seq::add_update_content_length(G.main, scene, strip);
  do_strip_frame_change_update(scene, strip);
}

static void rna_Strip_content_trim_end_range(
    PointerRNA *ptr, int *min, int *max, int * /*softmin*/, int * /*softmax*/)
{
  Strip *strip = static_cast<Strip *>(ptr->data);

  *min = 0;
  *max = strip_content_trim_max(strip, strip->anim_endofs);
}

static void rna_Strip_content_trim_start_range(
    PointerRNA *ptr, int *min, int *max, int * /*softmin*/, int * /*softmax*/)
{
  Strip *strip = static_cast<Strip *>(ptr->data);

  *min = 0;
  *max = strip_content_trim_max(strip, strip->anim_startofs);
}

static void rna_Strip_left_handle_range(
    PointerRNA *ptr, int *min, int *max, int *softmin, int * /*softmax*/)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  *min = INT_MIN;
  *softmin = (seq::transform_single_image_check(strip)) ? *min : int(strip->content_start());
  *max = strip->right_handle(scene) - 1;
}

static void rna_Strip_right_handle_range(
    PointerRNA *ptr, int *min, int *max, int * /*softmin*/, int *softmax)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  *min = strip->left_handle() + 1;
  *max = INT_MAX;
  *softmax = (seq::transform_single_image_check(strip)) ? *max : int(strip->content_end(scene));
}

static void rna_Strip_duration_range(
    PointerRNA *ptr, int *min, int *max, int * /*softmin*/, int *softmax)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  *softmax = strip->length(scene) - strip->startofs;
  *min = 1;
  *max = INT_MAX;
}

static void rna_Strip_left_handle_offset_range(
    PointerRNA *ptr, float *min, float *max, float * /*softmin*/, float * /*softmax*/)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  *min = INT_MIN;
  *max = strip->content_length() - strip->end_offset() - 1;
}

static void rna_Strip_right_handle_offset_range(
    PointerRNA *ptr, float *min, float *max, float * /*softmin*/, float * /*softmax*/)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  *min = INT_MIN;
  *max = strip->content_length() - strip->startofs - 1;
}

static void rna_Strip_duration_set(PointerRNA *ptr, int value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  strip->right_handle_set(scene, strip->left_handle() + value);
  do_strip_frame_change_update(scene, strip);
  seq::relations_invalidate_cache(scene, strip);
}

static int rna_Strip_duration_get(PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  return strip->right_handle(scene) - strip->left_handle();
}

static int rna_Strip_content_duration_get(PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = reinterpret_cast<Scene *>(ptr->owner_id);
  return strip->length(scene);
}

static int strip_default_duration(const Strip *strip, const Scene *scene)
{
  if (seq::transform_single_image_check(strip)) {
    return seq::default_strip_length(scene->frames_per_second());
  }
  return strip->length(scene);
}

static int rna_Strip_duration_default(PointerRNA *ptr, PropertyRNA * /*prop*/)
{
  const Strip *strip = static_cast<Strip *>(ptr->data);
  const Scene *scene = id_cast<Scene *>(ptr->owner_id);
  return strip_default_duration(strip, scene);
}

static int rna_Strip_left_handle_default(PointerRNA *ptr, PropertyRNA * /*prop*/)
{
  const Strip *strip = static_cast<Strip *>(ptr->data);
  return int(strip->content_start());
}

static int rna_Strip_right_handle_default(PointerRNA *ptr, PropertyRNA * /*prop*/)
{
  const Strip *strip = static_cast<Strip *>(ptr->data);
  const Scene *scene = id_cast<Scene *>(ptr->owner_id);
  return int(strip->content_start()) + strip_default_duration(strip, scene);
}

static int rna_Strip_time_editable(const PointerRNA *ptr, const char ** /*r_info*/)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  /* Effect strips' start frame and length must be readonly! */
  return strip->is_effect_with_inputs() ? PropertyFlag(0) : PROP_EDITABLE;
}

static int rna_Strip_retimable(const PointerRNA *ptr, const char ** /*r_info*/)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  /* Effect strips' start frame and length must be readonly! */
  return seq::retiming_is_allowed(strip) ? PROP_EDITABLE : PropertyFlag(0);
}

static void rna_Strip_channel_set(PointerRNA *ptr, int value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  ListBaseT<Strip> *seqbase = seq::get_seqbase_by_strip(scene, strip);

  /* check channel increment or decrement */
  const int channel_delta = (value >= strip->channel) ? 1 : -1;
  strip->channel_set(value);

  seq::transform_shuffle_vertical(seqbase, {strip}, scene, channel_delta);
  seq::relations_invalidate_cache(scene, strip);
}

static bool rna_Strip_lock_get(PointerRNA *ptr)
{
  Scene *scene = reinterpret_cast<Scene *>(ptr->owner_id);
  Strip *strip = static_cast<Strip *>(ptr->data);
  Editing *ed = seq::editing_get(scene);
  const ListBaseT<SeqTimelineChannel> *channels = seq::get_channels_by_strip(ed, strip);
  return seq::transform_is_locked(channels, strip);
}

static void rna_Strip_use_proxy_set(PointerRNA *ptr, bool value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  seq::proxy_set(strip, value != 0);
}

static PointerRNA rna_Strip_active_modifier_get(PointerRNA *ptr)
{
  const Strip *strip = ptr->data_as<Strip>();
  StripModifierData *smd = seq::modifier_get_active(strip);
  return BLR_pointer_create_with_parent(*ptr, BLR_StripModifier, smd);
}

static void rna_Strip_active_modifier_set(PointerRNA *ptr, PointerRNA value, ReportList *reports)
{
  Strip *strip = ptr->data_as<Strip>();
  StripModifierData *smd = value.data_as<StripModifierData>();

  WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, ptr->owner_id);

  if (!value) {
    seq::modifier_set_active(strip, nullptr);
    return;
  }

  if (BLD_findindex(&strip->modifiers, smd) == -1) {
    BLK_reportf(
        reports, RPT_ERROR, "Modifier \"%s\" is not in the strip's modifier list", smd->name);
    return;
  }

  seq::modifier_set_active(strip, smd);
}

static bool transform_strip_cmp_fn(Strip *strip, void *arg_pt)
{
  StripSearchData *data = static_cast<StripSearchData *>(arg_pt);

  if (strip->data && strip->data->transform == data->data) {
    data->strip = strip;
    return false; /* done so bail out */
  }
  return true;
}

static Strip *strip_get_by_transform(Editing *ed, StripTransform *transform)
{
  StripSearchData data;

  data.strip = nullptr;
  data.data = transform;

  /* irritating we need to search for our strip! */
  seq::foreach_strip(&ed->seqbase, transform_strip_cmp_fn, &data);

  return data.strip;
}

static std::optional<std::string> rna_StripTransform_path(const PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);
  Strip *strip = strip_get_by_transform(ed, static_cast<StripTransform *>(ptr->data));

  if (strip) {
    char name_esc[(sizeof(strip->name) - 2) * 2];
    BLD_str_escape(name_esc, strip->name + 2, sizeof(name_esc));
    return fmt::format("sequence_editor.strips_all[\"{}\"].transform", name_esc);
  }
  return "";
}

static void rna_StripTransform_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);
  Strip *strip = strip_get_by_transform(ed, static_cast<StripTransform *>(ptr->data));

  seq::relations_invalidate_cache(scene, strip);
  seq::relations_tag_temporary_animation_frame(scene);
}

static bool crop_strip_cmp_fn(Strip *strip, void *arg_pt)
{
  StripSearchData *data = static_cast<StripSearchData *>(arg_pt);

  if (strip->data && strip->data->crop == data->data) {
    data->strip = strip;
    return false; /* done so bail out */
  }
  return true;
}

static Strip *strip_get_by_crop(Editing *ed, StripCrop *crop)
{
  StripSearchData data;

  data.strip = nullptr;
  data.data = crop;

  /* irritating we need to search for our strip! */
  seq::foreach_strip(&ed->seqbase, crop_strip_cmp_fn, &data);

  return data.strip;
}

static std::optional<std::string> rna_StripCrop_path(const PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);
  Strip *strip = strip_get_by_crop(ed, static_cast<StripCrop *>(ptr->data));

  if (strip) {
    char name_esc[(sizeof(strip->name) - 2) * 2];
    BLD_str_escape(name_esc, strip->name + 2, sizeof(name_esc));
    return fmt::format("sequence_editor.strips_all[\"{}\"].crop", name_esc);
  }
  return "";
}

static void rna_StripCrop_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);
  Strip *strip = strip_get_by_crop(ed, static_cast<StripCrop *>(ptr->data));

  seq::relations_invalidate_cache(scene, strip);
  seq::relations_tag_temporary_animation_frame(scene);
}

static void rna_Strip_text_font_set(PointerRNA *ptr,
                                    PointerRNA ptr_value,
                                    ReportList * /*reports*/)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  VFont *value = static_cast<VFont *>(ptr_value.data);
  seq::effect_text_font_set(strip, value);
}

/* name functions that ignore the first two characters */
static void rna_Strip_name_get(PointerRNA *ptr, char *value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  strcpy(value, strip->name + 2);
}

static int rna_Strip_name_length(PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  return strlen(strip->name + 2);
}

static void rna_Strip_name_set(PointerRNA *ptr, const char *value)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Strip *strip = static_cast<Strip *>(ptr->data);
  char oldname[sizeof(strip->name)];

  seq::prefetch_stop(scene);

  /* make a copy of the old name first */
  BLD_strncpy(oldname, strip->name + 2, sizeof(strip->name) - 2);

  /* copy the new name into the name slot */
  seq::edit_strip_name_set(scene, strip, value);

  /* make sure the name is unique */
  seq::strip_unique_name_set(scene, &scene->ed->seqbase, strip);

  /* Fix all the animation data which may link to this. */
  BLK_animdata_fix_paths(scene->id,
                         "sequence_editor.strips_all",
                         BLR_path_name_to_infix(oldname),
                         BLR_path_name_to_infix(strip->name + 2),
                         /*verify_paths=*/true,
                         *G_MAIN);
}

static int rna_Strip_text_length(PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  TextVars *text = static_cast<TextVars *>(strip->effectdata);
  return text->text_len_bytes;
}

static void rna_Strip_text_get(PointerRNA *ptr, char *value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  TextVars *text = static_cast<TextVars *>(strip->effectdata);
  memcpy(value, text->text_ptr, text->text_len_bytes + 1);
}

static void rna_Strip_text_set(PointerRNA *ptr, const char *value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  TextVars *text = static_cast<TextVars *>(strip->effectdata);

  if (text->text_ptr) {
    MEM_delete(text->text_ptr);
  }
  text->text_ptr = BLD_strdup(value);
  text->text_len_bytes = strlen(text->text_ptr);
  /* We cannot know where the user's cursor is if they edit text from the properties panel,
   * so just reset it to the end to avoid the cursor getting out of sync with text length. */
  text->cursor_offset = BLD_strlen_utf8(text->text_ptr);
  /* Also clear any selection to avoid weird behavior. */
  text->selection_start_offset = 0;
  text->selection_end_offset = 0;
}

static StructRNA *rna_Strip_refine(PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);

  switch (strip->type) {
    case STRIP_TYPE_IMAGE:
      return BLR_ImageStrip;
    case STRIP_TYPE_META:
      return BLR_MetaStrip;
    case STRIP_TYPE_SCENE:
      return BLR_SceneStrip;
    case STRIP_TYPE_MOVIE:
      return BLR_MovieStrip;
    case STRIP_TYPE_MOVIECLIP:
      return BLR_MovieClipStrip;
    case STRIP_TYPE_MASK:
      return BLR_MaskStrip;
    case STRIP_TYPE_SOUND:
      return BLR_SoundStrip;
    case STRIP_TYPE_CROSS:
      return BLR_CrossStrip;
    case STRIP_TYPE_ADD:
      return BLR_AddStrip;
    case STRIP_TYPE_SUB:
      return BLR_SubtractStrip;
    case STRIP_TYPE_ALPHAOVER:
      return BLR_AlphaOverStrip;
    case STRIP_TYPE_ALPHAUNDER:
      return BLR_AlphaUnderStrip;
    case STRIP_TYPE_GAMCROSS:
      return BLR_GammaCrossStrip;
    case STRIP_TYPE_COMPOSITOR:
      return BLR_CompositorStrip;
    case STRIP_TYPE_MUL:
      return BLR_MultiplyStrip;
    case STRIP_TYPE_MULTICAM:
      return BLR_MulticamStrip;
    case STRIP_TYPE_ADJUSTMENT:
      return BLR_AdjustmentStrip;
    case STRIP_TYPE_WIPE:
      return BLR_WipeStrip;
    case STRIP_TYPE_GLOW:
      return BLR_GlowStrip;
    case STRIP_TYPE_COLOR:
      return BLR_ColorStrip;
    case STRIP_TYPE_SPEED:
      return BLR_SpeedControlStrip;
    case STRIP_TYPE_GAUSSIAN_BLUR:
      return BLR_GaussianBlurStrip;
    case STRIP_TYPE_TEXT:
      return BLR_TextStrip;
    case STRIP_TYPE_COLORMIX:
      return BLR_ColorMixStrip;
    default:
      return BLR_Strip;
  }
}

static std::optional<std::string> rna_Strip_path(const PointerRNA *ptr)
{
  const Strip *strip = static_cast<Strip *>(ptr->data);

  /* sequencer data comes from scene...
   * TODO: would be nice to make SequenceEditor data a data-block of its own (for shorter paths)
   */
  char name_esc[(sizeof(strip->name) - 2) * 2];

  BLD_str_escape(name_esc, strip->name + 2, sizeof(name_esc));
  return fmt::format("sequence_editor.strips_all[\"{}\"]", name_esc);
}

static IDProperty **rna_Strip_idprops(PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  return &strip->prop;
}

static IDProperty **rna_Strip_system_idprops(PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  return &strip->system_properties;
}

static bool rna_MovieStrip_reload_if_needed(ID *scene_id, Strip *strip, Main *bmain)
{
  Scene *scene = id_cast<Scene *>(scene_id);

  bool has_reloaded;
  bool can_produce_frames;

  seq::add_movie_reload_if_needed(bmain, scene, strip, &has_reloaded, &can_produce_frames);

  if (has_reloaded && can_produce_frames) {
    seq::relations_invalidate_cache_raw(scene, strip);

    DEG_id_tag_update(&scene->id, ID_RECALC_SEQUENCER_STRIPS);
    WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, scene);
  }

  return can_produce_frames;
}

static PointerRNA rna_MovieStrip_metadata_get(ID *scene_id, Strip *strip)
{
  if (strip == nullptr) {
    return {};
  }

  Scene &scene = *id_cast<Scene *>(scene_id);
  IDProperty *metadata = seq::movie_metadata_ensure(scene, *strip);
  if (metadata == nullptr) {
    return {};
  }

  PointerRNA ptr = BLR_pointer_create_discrete(scene_id, BLR_IDPropertyWrapPtr, metadata);
  return ptr;
}

static PointerRNA rna_SequenceEditor_meta_stack_get(CollectionPropertyIterator *iter)
{
  ListBaseIterator *internal = &iter->internal.listbase;
  MetaStack *ms = reinterpret_cast<MetaStack *>(internal->link);

  return BLR_pointer_create_with_parent(iter->parent, BLR_Strip, ms->parent_strip);
}

/* TODO: expose strip path setting as a higher level sequencer BKE function. */
static void rna_Strip_filepath_set(PointerRNA *ptr, const char *value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  BLD_path_split_dir_file(value,
                          strip->data->dirpath,
                          sizeof(strip->data->dirpath),
                          strip->data->stripdata->filename,
                          sizeof(strip->data->stripdata->filename));
}

static void rna_Strip_filepath_get(PointerRNA *ptr, char *value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  char filepath[FILE_MAX];

  BLD_path_join(
      filepath, sizeof(filepath), strip->data->dirpath, strip->data->stripdata->filename);
  strcpy(value, filepath);
}

static int rna_Strip_filepath_length(PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  char filepath[FILE_MAX];

  return BLD_path_join(
      filepath, sizeof(filepath), strip->data->dirpath, strip->data->stripdata->filename);
}

static void rna_Strip_proxy_filepath_set(PointerRNA *ptr, const char *value)
{
  StripProxy *proxy = static_cast<StripProxy *>(ptr->data);
  BLD_path_split_dir_file(
      value, proxy->dirpath, sizeof(proxy->dirpath), proxy->filename, sizeof(proxy->filename));
  if (proxy->anim) {
    MOV_close(proxy->anim);
    proxy->anim = nullptr;
  }
}

static void rna_Strip_proxy_filepath_get(PointerRNA *ptr, char *value)
{
  StripProxy *proxy = static_cast<StripProxy *>(ptr->data);
  char filepath[FILE_MAX];

  BLD_path_join(filepath, sizeof(filepath), proxy->dirpath, proxy->filename);
  strcpy(value, filepath);
}

static int rna_Strip_proxy_filepath_length(PointerRNA *ptr)
{
  StripProxy *proxy = static_cast<StripProxy *>(ptr->data);
  char filepath[FILE_MAX];

  return BLD_path_join(filepath, sizeof(filepath), proxy->dirpath, proxy->filename);
}

static void rna_Strip_audio_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  DEG_id_tag_update(ptr->owner_id, ID_RECALC_SEQUENCER_STRIPS | ID_RECALC_AUDIO);
}

static void rna_Strip_pan_range(
    PointerRNA *ptr, float *min, float *max, float *softmin, float *softmax)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  *min = -FLT_MAX;
  *max = FLT_MAX;
  *softmax = 1 + int(scene->r.ffcodecdata.audio_channels > 2);
  *softmin = -*softmax;
}

static int rna_Strip_input_count_get(PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  return strip->effect_num_inputs_get();
}

static void rna_Strip_input_set(PointerRNA *ptr,
                                const PointerRNA &ptr_value,
                                ReportList *reports,
                                int input_num)
{

  Strip *strip = static_cast<Strip *>(ptr->data);
  Strip *input = static_cast<Strip *>(ptr_value.data);

  if (seq::relations_render_loop_check(input, strip)) {
    BLK_report(reports, RPT_ERROR, "Cannot reassign inputs: recursion detected");
    return;
  }

  switch (input_num) {
    case 1:
      strip->input1 = input;
      break;
    case 2:
      strip->input2 = input;
      break;
  }
}

static void rna_Strip_input_1_set(PointerRNA *ptr, PointerRNA ptr_value, ReportList *reports)
{
  rna_Strip_input_set(ptr, ptr_value, reports, 1);
}

static void rna_Strip_input_2_set(PointerRNA *ptr, PointerRNA ptr_value, ReportList *reports)
{
  rna_Strip_input_set(ptr, ptr_value, reports, 2);
}

static PointerRNA rna_Strip_connections_get(CollectionPropertyIterator *iter)
{
  ListBaseIterator *internal = &iter->internal.listbase;

  StripConnection *connection = reinterpret_cast<StripConnection *>(internal->link);
  return BLR_pointer_create_with_parent(iter->parent, BLR_Strip, connection->strip_ref);
}

#  if 0
static void rna_SoundStrip_filename_set(PointerRNA *ptr, const char *value)
{
  Strip *strip = (Strip *)(ptr->data);
  BLD_path_split_dir_file(value,
                          strip->data->dirpath,
                          sizeof(strip->data->dirpath),
                          strip->data->stripdata->name,
                          sizeof(strip->data->stripdata->name));
}

static void rna_StripElement_filename_set(PointerRNA *ptr, const char *value)
{
  StripElem *elem = (StripElem *)(ptr->data);
  BLD_path_split_file_part(value, elem->name, sizeof(elem->name));
}
#  endif

static void rna_Strip_reopen_files_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);

  seq::relations_free_imbuf(scene, &ed->seqbase, false);
  rna_Strip_invalidate_raw_update(bmain, scene, ptr);

  if (BLR_struct_is_a(ptr->type, BLR_SoundStrip)) {
    seq::sound_update_bounds(scene, static_cast<Strip *>(ptr->data));
  }
}

static void rna_Strip_filepath_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Strip *strip = static_cast<Strip *>(ptr->data);
  seq::add_reload_new_file(bmain, scene, strip, true);
  rna_Strip_invalidate_raw_update(bmain, scene, ptr);
}

static void rna_Strip_sound_update(Main *bmain, Scene * /*active_scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  DEG_id_tag_update(&scene->id, ID_RECALC_SEQUENCER_STRIPS | ID_RECALC_AUDIO);
  DEG_relations_tag_update(bmain);
}

static bool seqproxy_strip_cmp_fn(Strip *strip, void *arg_pt)
{
  StripSearchData *data = static_cast<StripSearchData *>(arg_pt);

  if (strip->data && strip->data->proxy == data->data) {
    data->strip = strip;
    return false; /* done so bail out */
  }
  return true;
}

static Strip *strip_get_by_proxy(Editing *ed, StripProxy *proxy)
{
  StripSearchData data;

  data.strip = nullptr;
  data.data = proxy;

  seq::foreach_strip(&ed->seqbase, seqproxy_strip_cmp_fn, &data);
  return data.strip;
}

static void rna_StripProxy_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);
  Strip *strip = strip_get_by_proxy(ed, static_cast<StripProxy *>(ptr->data));
  seq::relations_invalidate_cache(scene, strip);
}

/* do_versions? */
static float rna_Strip_opacity_get(PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  return strip->blend_opacity / 100.0f;
}
static void rna_Strip_opacity_set(PointerRNA *ptr, float value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  CLAMP(value, 0.0f, 1.0f);
  strip->blend_opacity = value * 100.0f;
}

static int rna_Strip_color_tag_get(PointerRNA *ptr)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  return strip->color_tag;
}

static void rna_Strip_color_tag_set(PointerRNA *ptr, int value)
{
  Strip *strip = static_cast<Strip *>(ptr->data);
  strip->color_tag = StripColorTag(value);
}

static bool colbalance_seq_cmp_fn(Strip *strip, void *arg_pt)
{
  StripSearchData *data = static_cast<StripSearchData *>(arg_pt);

  for (StripModifierData *smd = strip->modifiers.first(); smd; smd = smd->next) {
    if (smd->type == eSeqModifierType_ColorBalance) {
      ColorBalanceModifierData *cbmd = reinterpret_cast<ColorBalanceModifierData *>(smd);

      if (&cbmd->color_balance == data->data) {
        data->strip = strip;
        data->smd = smd;
        return false; /* done so bail out */
      }
    }
  }

  return true;
}

static Strip *strip_get_by_colorbalance(Editing *ed,
                                        StripColorBalance *cb,
                                        StripModifierData **r_smd)
{
  StripSearchData data;

  data.strip = nullptr;
  data.smd = nullptr;
  data.data = cb;

  /* irritating we need to search for our strip! */
  seq::foreach_strip(&ed->seqbase, colbalance_seq_cmp_fn, &data);

  *r_smd = data.smd;

  return data.strip;
}

static std::optional<std::string> rna_StripColorBalance_path(const PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  StripModifierData *smd;
  Editing *ed = seq::editing_get(scene);
  Strip *strip = strip_get_by_colorbalance(ed, static_cast<StripColorBalance *>(ptr->data), &smd);

  if (strip) {
    char name_esc[(sizeof(strip->name) - 2) * 2];

    BLD_str_escape(name_esc, strip->name + 2, sizeof(name_esc));

    if (!smd) {
      /* Path to old filter color balance. */
      return fmt::format("sequence_editor.strips_all[\"{}\"].color_balance", name_esc);
    }
    /* Path to modifier. */
    char name_esc_smd[sizeof(smd->name) * 2];

    BLD_str_escape(name_esc_smd, smd->name, sizeof(name_esc_smd));
    return fmt::format("sequence_editor.strips_all[\"{}\"].modifiers[\"{}\"].color_balance",
                       name_esc,
                       name_esc_smd);
  }
  return "";
}

static void rna_StripColorBalance_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);
  StripModifierData *smd;
  Strip *strip = strip_get_by_colorbalance(ed, static_cast<StripColorBalance *>(ptr->data), &smd);

  seq::relations_invalidate_cache(scene, strip);
  seq::relations_tag_temporary_animation_frame(scene);
}

static void rna_SequenceEditor_overlay_lock_set(PointerRNA *ptr, bool value)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);

  if (ed == nullptr) {
    return;
  }

  /* convert from abs to relative and back */
  if ((ed->overlay_frame_flag & SEQ_EDIT_OVERLAY_FRAME_ABS) == 0 && value) {
    ed->overlay_frame_abs = scene->r.cfra + ed->overlay_frame_ofs;
    ed->overlay_frame_flag |= SEQ_EDIT_OVERLAY_FRAME_ABS;
  }
  else if ((ed->overlay_frame_flag & SEQ_EDIT_OVERLAY_FRAME_ABS) && !value) {
    ed->overlay_frame_ofs = ed->overlay_frame_abs - scene->r.cfra;
    ed->overlay_frame_flag &= ~SEQ_EDIT_OVERLAY_FRAME_ABS;
  }
}

static int rna_SequenceEditor_overlay_frame_get(PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);

  if (ed == nullptr) {
    return scene->r.cfra;
  }

  if (ed->overlay_frame_flag & SEQ_EDIT_OVERLAY_FRAME_ABS) {
    return ed->overlay_frame_abs - scene->r.cfra;
  }
  else {
    return ed->overlay_frame_ofs;
  }
}

static void rna_SequenceEditor_overlay_frame_set(PointerRNA *ptr, int value)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);

  if (ed == nullptr) {
    return;
  }

  if (ed->overlay_frame_flag & SEQ_EDIT_OVERLAY_FRAME_ABS) {
    ed->overlay_frame_abs = (scene->r.cfra + value);
  }
  else {
    ed->overlay_frame_ofs = value;
  }
}

static int rna_SequenceEditor_get_cache_raw_size(PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  if (scene == nullptr) {
    return 0;
  }
  return int(seq::source_image_cache_calc_memory_size(scene) / 1024 / 1024);
}

static int rna_SequenceEditor_get_cache_final_size(PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  if (scene == nullptr) {
    return 0;
  }
  return int(seq::final_image_cache_calc_memory_size(scene) / 1024 / 1024);
}

static void rna_SequenceEditor_display_stack(ID *id,
                                             Editing *ed,
                                             ReportList *reports,
                                             Strip *strip_meta)
{
  /* Check for non-meta sequence */
  if (strip_meta != nullptr && strip_meta->type != STRIP_TYPE_META &&
      seq::exists_in_seqbase(strip_meta, &ed->seqbase))
  {
    BLK_report(reports, RPT_ERROR, "Strip type must be 'META'");
    return;
  }

  /* Get editing base of meta sequence */
  Scene *scene = id_cast<Scene *>(id);
  seq::meta_stack_set(scene, strip_meta);
  /* De-activate strip. This is to prevent strip from different timeline being drawn. */
  seq::select_active_set(scene, nullptr);

  WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, scene);
}

static bool modifier_strip_cmp_fn(Strip *strip, void *arg_pt)
{
  StripSearchData *data = static_cast<StripSearchData *>(arg_pt);

  if (BLD_findindex(&strip->modifiers, data->data) != -1) {
    data->strip = strip;
    return false; /* done so bail out */
  }

  return true;
}

static Strip *strip_get_by_modifier(Editing *ed, StripModifierData *smd)
{
  StripSearchData data;

  data.strip = nullptr;
  data.data = smd;

  /* irritating we need to search for our strip! */
  seq::foreach_strip(&ed->seqbase, modifier_strip_cmp_fn, &data);

  return data.strip;
}

static StructRNA *rna_StripModifier_refine(PointerRNA *ptr)
{
  StripModifierData *smd = static_cast<StripModifierData *>(ptr->data);

  switch (smd->type) {
    case eSeqModifierType_ColorBalance:
      return BLR_ColorBalanceModifier;
    case eSeqModifierType_Curves:
      return BLR_CurvesModifier;
    case eSeqModifierType_HueCorrect:
      return BLR_HueCorrectModifier;
    case eSeqModifierType_Mask:
      return BLR_MaskStripModifier;
    case eSeqModifierType_BrightContrast:
      return BLR_BrightContrastModifier;
    case eSeqModifierType_WhiteBalance:
      return BLR_WhiteBalanceModifier;
    case eSeqModifierType_Tonemap:
      return BLR_SequencerTonemapModifierData;
    case eSeqModifierType_SoundEqualizer:
      return BLR_SoundEqualizerModifier;
    case eSeqModifierType_Compositor:
      return BLR_SequencerCompositorModifierData;
    case eSeqModifierType_Pitch:
      return BLR_PitchModifier;
    case eSeqModifierType_Echo:
      return BLR_EchoModifier;
    default:
      return BLR_StripModifier;
  }
}

static std::optional<std::string> rna_StripModifier_path(const PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);
  StripModifierData *smd = static_cast<StripModifierData *>(ptr->data);
  Strip *strip = strip_get_by_modifier(ed, smd);

  if (strip) {
    char name_esc[(sizeof(strip->name) - 2) * 2];
    char name_esc_smd[sizeof(smd->name) * 2];

    BLD_str_escape(name_esc, strip->name + 2, sizeof(name_esc));
    BLD_str_escape(name_esc_smd, smd->name, sizeof(name_esc_smd));
    return fmt::format(
        "sequence_editor.strips_all[\"{}\"].modifiers[\"{}\"]", name_esc, name_esc_smd);
  }
  return "";
}

static void rna_StripModifier_name_set(PointerRNA *ptr, const char *value)
{
  StripModifierData *smd = static_cast<StripModifierData *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);
  Strip *strip = strip_get_by_modifier(ed, smd);
  char oldname[sizeof(smd->name)];

  /* make a copy of the old name first */
  STRNCPY(oldname, smd->name);

  /* copy the new name into the name slot */
  STRNCPY_UTF8(smd->name, value);

  /* make sure the name is truly unique */
  seq::modifier_unique_name(strip, smd);

  /* fix all the animation data which may link to this */
  std::string rna_path_prefix = fmt::format("sequence_editor.strips_all{}.modifiers",
                                            BLR_path_name_to_infix(strip->name + 2));
  BLK_animdata_fix_paths(scene->id,
                         rna_path_prefix,
                         BLR_path_name_to_infix(oldname),
                         BLR_path_name_to_infix(smd->name),
                         /* verify_paths= */ true,
                         *G_MAIN);
}

static void rna_StripModifier_is_active_set(PointerRNA *ptr, bool value)
{
  StripModifierData *smd = ptr->data_as<StripModifierData>();

  if (value) {
    /* Disable the active flag of all other modifiers. */
    for (StripModifierData *prev_smd = smd->prev; prev_smd != nullptr; prev_smd = prev_smd->prev) {
      prev_smd->flag &= ~STRIP_MODIFIER_FLAG_ACTIVE;
    }
    for (StripModifierData *next_smd = smd->next; next_smd != nullptr; next_smd = next_smd->next) {
      next_smd->flag &= ~STRIP_MODIFIER_FLAG_ACTIVE;
    }

    smd->flag |= STRIP_MODIFIER_FLAG_ACTIVE;
    WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, ptr->owner_id);
  }
}

static void rna_StripModifier_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  /* strip from other scenes could be modified, so using active scene is not reliable */
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);
  Strip *strip = strip_get_by_modifier(ed, static_cast<StripModifierData *>(ptr->data));

  if (ELEM(strip->type, STRIP_TYPE_SOUND, STRIP_TYPE_SOUND_HD)) {
    DEG_id_tag_update(&scene->id, ID_RECALC_SEQUENCER_STRIPS | ID_RECALC_AUDIO);
    DEG_relations_tag_update(bmain);
  }
  else {
    seq::relations_invalidate_cache(scene, strip);
    seq::relations_tag_temporary_animation_frame(scene);
  }
}

/*
 * Update of Curve in an EQ Sound Modifier
 */
static void rna_StripModifier_EQCurveMapping_update(Main *bmain,
                                                    Scene * /*scene*/,
                                                    PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);

  DEG_id_tag_update(&scene->id, ID_RECALC_SEQUENCER_STRIPS | ID_RECALC_AUDIO);
  DEG_relations_tag_update(bmain);
  WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, NULL);
}

static void rna_StripModifier_Pitch_semitones_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  /* Convert semitones and cents to pitch scale factor. */
  PitchModifierData *pmd = static_cast<PitchModifierData *>(ptr->data);
  int semitones = pmd->semitones;
  int &cents = pmd->cents;
  if (semitones >= 12 && cents > 0) {
    cents = 0;
  }
  else if (semitones <= -12 && cents < 0) {
    cents = 0;
  }

  rna_StripModifier_update(bmain, scene, ptr);
}

static void rna_StripModifier_Pitch_mode_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  PitchModifierData *pmd = static_cast<PitchModifierData *>(ptr->data);
  int mode = pmd->mode;
  if (mode == PITCH_MODE_SEMITONES) {
    /* Convert ratio into semitones */
    double pitch_scale = pmd->ratio;
    double total_semitones = 12.0 * log2(pitch_scale);
    int semitones = int(floor(total_semitones));
    double cents = (total_semitones - semitones) * 100.0;
    pmd->semitones = semitones;
    pmd->cents = cents;
  }
  else if (mode == PITCH_MODE_RATIO) {
    /* Convert semitones into ratio */
    pmd->ratio = pow(2.0, (pmd->semitones + (pmd->cents / 100.0)) / 12.0);
  }

  rna_StripModifier_update(bmain, scene, ptr);
}

static bool rna_StripModifier_otherStrip_poll(PointerRNA *ptr, PointerRNA value)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);
  Strip *strip = strip_get_by_modifier(ed, static_cast<StripModifierData *>(ptr->data));
  Strip *cur = static_cast<Strip *>(value.data);

  if ((strip == cur) || (cur->type == STRIP_TYPE_SOUND)) {
    return false;
  }

  return true;
}

static StripModifierData *rna_Strip_modifier_new(
    ID *scene_id, Strip *strip, ReportList *reports, const char *name, int type)
{
  if (!seq::strip_supports_modifiers(strip)) {
    BLK_report(reports, RPT_ERROR, "Strip type does not support modifiers");

    return nullptr;
  }
  else {
    Scene *scene = id_cast<Scene *>(scene_id);
    StripModifierData *smd;

    smd = seq::modifier_new(strip, name, eStripModifierType(type));
    seq::modifier_persistent_uid_init(*strip, *smd);

    seq::relations_invalidate_cache(scene, strip);

    WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, nullptr);

    return smd;
  }
}

static void rna_Strip_modifier_remove(ID *scene_id,
                                      Strip *strip,
                                      ReportList *reports,
                                      PointerRNA *smd_ptr)
{
  StripModifierData *smd = static_cast<StripModifierData *>(smd_ptr->data);
  Scene *scene = id_cast<Scene *>(scene_id);

  if (seq::modifier_remove(strip, smd) == false) {
    BLK_report(reports, RPT_ERROR, "Modifier was not found in the stack");
    return;
  }

  smd_ptr->invalidate();
  seq::relations_invalidate_cache(scene, strip);

  WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, nullptr);
}

static void rna_Strip_modifier_clear(ID *scene_id, Strip *strip)
{
  Scene *scene = id_cast<Scene *>(scene_id);

  seq::modifier_clear(strip);

  seq::relations_invalidate_cache(scene, strip);

  WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, nullptr);
}

static void rna_StripModifier_strip_set(PointerRNA *ptr, PointerRNA value, ReportList *reports)
{
  StripModifierData *smd = static_cast<StripModifierData *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);
  Strip *strip = strip_get_by_modifier(ed, smd);
  Strip *target = static_cast<Strip *>(value.data);

  if (target != nullptr && seq::relations_render_loop_check(target, strip)) {
    BLK_report(reports, RPT_ERROR, "Recursion detected, cannot use this strip");
    return;
  }

  smd->mask_strip = target;
}

static float rna_Strip_fps_get(PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Strip *strip = static_cast<Strip *>(ptr->data);
  return strip->media_fps(scene);
}

static void rna_Strip_separate(ID *id, Strip *strip_meta, Main *bmain)
{
  Scene *scene = id_cast<Scene *>(id);

  /* Find the appropriate seqbase */
  ListBaseT<Strip> *seqbase = seq::get_seqbase_by_strip(scene, strip_meta);

  for (Strip &strip : strip_meta->seqbase.items_mutable()) {
    seq::edit_move_strip_to_seqbase(scene, &strip_meta->seqbase, &strip, seqbase);
  }

  seq::edit_flag_for_removal(scene, strip_meta);
  seq::edit_remove_flagged_strips(scene, seqbase);

  /* Update depsgraph. */
  DEG_relations_tag_update(bmain);
  DEG_id_tag_update(&scene->id, ID_RECALC_SEQUENCER_STRIPS);

  WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, scene);
}

static void rna_SequenceTimelineChannel_name_set(PointerRNA *ptr, const char *value)
{
  SeqTimelineChannel *channel = static_cast<SeqTimelineChannel *>(ptr->data);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);

  Strip *channel_owner = seq::lookup_strip_by_channel_owner(ed, channel);
  ListBaseT<SeqTimelineChannel> *channels_base = &ed->channels;

  if (channel_owner != nullptr) {
    channels_base = &channel_owner->channels;
  }

  STRNCPY_UTF8(channel->name, value);
  BLD_uniquename(channels_base,
                 channel,
                 "Channel",
                 '.',
                 offsetof(SeqTimelineChannel, name),
                 sizeof(channel->name));
}

static void rna_SequenceTimelineChannel_mute_update(bContext *C, PointerRNA *ptr)
{
  Main *bmain = CTX_data_main(C);
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(scene);
  SeqTimelineChannel *channel = reinterpret_cast<SeqTimelineChannel *>(ptr);

  Strip *channel_owner = seq::lookup_strip_by_channel_owner(ed, channel);
  ListBaseT<Strip> *seqbase;
  if (channel_owner == nullptr) {
    seqbase = &ed->seqbase;
  }
  else {
    seqbase = &channel_owner->seqbase;
  }

  ed::vse::sync_active_scene_and_time_with_scene_strip(*C);
  for (Strip &strip : *seqbase) {
    seq::relations_invalidate_cache(scene, &strip);
  }

  rna_Strip_sound_update(bmain, scene, ptr);
}

static int rna_SequenceTimelineChannel_number_get(PointerRNA *ptr)
{
  const SeqTimelineChannel *channel = static_cast<SeqTimelineChannel *>(ptr->data);
  return channel->index;
}

static std::optional<std::string> rna_SeqTimelineChannel_path(const PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  SeqTimelineChannel *channel = static_cast<SeqTimelineChannel *>(ptr->data);

  Strip *channel_owner = seq::lookup_strip_by_channel_owner(scene->ed, channel);

  char channel_name_esc[(sizeof(channel->name)) * 2];
  BLD_str_escape(channel_name_esc, channel->name, sizeof(channel_name_esc));

  if (channel_owner == nullptr) {
    return fmt::format("sequence_editor.channels[\"{}\"]", channel_name_esc);
  }
  char owner_name_esc[(sizeof(channel_owner->name) - 2) * 2];
  BLD_str_escape(owner_name_esc, channel_owner->name + 2, sizeof(owner_name_esc));
  return fmt::format(
      "sequence_editor.strips_all[\"{}\"].channels[\"{}\"]", owner_name_esc, channel_name_esc);
}

static EQCurveMappingData *rna_Strip_SoundEqualizer_Curve_add(SoundEqualizerModifierData *semd,
                                                              bContext * /*C*/,
                                                              float min_freq,
                                                              float max_freq)
{
  EQCurveMappingData *eqcmd = seq::sound_equalizermodifier_add_graph(semd, min_freq, max_freq);
  WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, NULL);
  return eqcmd;
}

static void rna_Strip_SoundEqualizer_Curve_clear(SoundEqualizerModifierData *semd,
                                                 bContext * /*C*/)
{
  seq::sound_equalizermodifier_free(reinterpret_cast<StripModifierData *>(semd));
  WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, NULL);
}

static bool rna_Compositor_node_group_poll(PointerRNA * /*ptr*/, PointerRNA value)
{
  const bNodeTree *node_tree = value.data_as<bNodeTree>();
  if (node_tree->type != NTREE_COMPOSIT) {
    return false;
  }
  if (node_tree->compositor_node_asset_traits) {
    if ((node_tree->compositor_node_asset_traits->flag & COMPOSIT_NODE_ASSET_STRIP_MODIFIER) == 0)
    {
      return false;
    }
  }
  return true;
}

static void rna_CompositorEffect_node_group_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  rna_Strip_invalidate_raw_update(bmain, scene, ptr);

  /* Tag depsgraph relations for an update since the strip could now be referencing a different
   * node tree. */
  DEG_relations_tag_update(bmain);

  /* Strips from other scenes could be modified, so use the scene of the strip as opposed to the
   * active scene argument. */
  Scene *sequencer_scene = reinterpret_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(sequencer_scene);
  if (!ed) {
    return;
  }

  /* The sequencer stores a cached mapping between compositor node trees and strips that use them,
   * so we need to invalidate the cache since the node tree changed. */
  seq::strip_lookup_invalidate(ed);

  Strip *strip = ptr->data_as<Strip>();
  seq::compositor_effect_nodes_update_interface(*bmain, *sequencer_scene, *strip);
}

static void rna_CompositorModifier_node_group_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  rna_StripModifier_update(bmain, scene, ptr);

  /* Tag depsgraph relations for an update since the strip could now be referencing a different
   * node tree. */
  DEG_relations_tag_update(bmain);

  /* Strips from other scenes could be modified, so use the scene of the strip as opposed to the
   * active scene argument. */
  Scene *sequencer_scene = reinterpret_cast<Scene *>(ptr->owner_id);
  Editing *ed = seq::editing_get(sequencer_scene);
  if (!ed) {
    return;
  }

  /* The sequencer stores a cached mapping between compositor node trees and strips that use them,
   * so we need to invalidate the cache since the node tree changed. */
  seq::strip_lookup_invalidate(ed);

  auto *cmd = ptr->data_as<SequencerCompositorModifierData>();
  seq::compositor_modifier_nodes_update_interface(*bmain, *sequencer_scene, *cmd);
}

static StructRNA *rna_SequencerCompositorModifierProperties_refine(PointerRNA *ptr)
{
  auto *cmd = ptr->data_as<SequencerCompositorModifierData>();
  if (!cmd->node_group || ID_MISSING(cmd->node_group)) {
    return BLR_SequencerCompositorModifierPropertiesEmpty;
  }
  BLD_assert(cmd->node_group->runtime->compositor_nodes_srna_data);
  return cmd->node_group->runtime->compositor_nodes_srna_data->properties_struct;
}

static std::optional<std::string> rna_SequencerCompositorModifierProperties_path(
    const PointerRNA *ptr)
{
  const auto *cmd = ptr->data_as<SequencerCompositorModifierData>();
  return fmt::format("modifiers[\"{}\"].properties", BLD_str_escape(cmd->modifier.name));
}

static IDProperty **rna_SequencerCompositorModifier_idprops(PointerRNA *ptr)
{
  auto *md = ptr->data_as<StripModifierData>();
  return &md->system_properties;
}

static PointerRNA rna_SequencerCompositorModifierProperties_get(PointerRNA *ptr)
{
  auto *cmd = ptr->data_as<SequencerCompositorModifierData>();
  if (!cmd->node_group) {
    return {};
  }
  return BLR_pointer_create_discrete(
      ptr->owner_id, BLR_SequencerCompositorModifierProperties, cmd);
}

static StructRNA *rna_SequencerCompositorEffectProperties_refine(PointerRNA *ptr)
{
  auto *comp = ptr->data_as<CompositorEffectVars>();
  if (!comp->node_group || ID_MISSING(comp->node_group)) {
    return BLR_SequencerCompositorEffectPropertiesEmpty;
  }
  BLD_assert(comp->node_group->runtime->compositor_effect_nodes_srna_data);
  return comp->node_group->runtime->compositor_effect_nodes_srna_data->properties_struct;
}

static std::optional<std::string> rna_SequencerCompositorEffectProperties_path(
    const PointerRNA * /*ptr*/)
{
  return "properties";
}

static IDProperty **rna_SequencerCompositorEffect_idprops(PointerRNA *ptr)
{
  auto *comp = ptr->data_as<CompositorEffectVars>();
  return &comp->system_properties;
}

static PointerRNA rna_SequencerCompositorEffectProperties_get(PointerRNA *ptr)
{
  Strip *strip = ptr->data_as<Strip>();
  CompositorEffectVars *comp = static_cast<CompositorEffectVars *>(strip->effectdata);
  if (!comp || !comp->node_group) {
    return {};
  }
  return BLR_pointer_create_discrete(ptr->owner_id, BLR_SequencerCompositorEffectProperties, comp);
}

static int rna_ColorStrip_width_default(PointerRNA *ptr, PropertyRNA * /*prop*/)
{
  const Scene *scene = id_cast<Scene *>(ptr->owner_id);
  return scene->r.xsch;
}

static int rna_ColorStrip_height_default(PointerRNA *ptr, PropertyRNA * /*prop*/)
{
  const Scene *scene = id_cast<Scene *>(ptr->owner_id);
  return scene->r.ysch;
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_strip_element(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "StripElement", nullptr);
  BLR_def_struct_ui_text(srna, "Strip Element", "Sequence strip data for a single frame");
  BLR_def_struct_sdna(srna, "StripElem");

  prop = BLR_def_property(srna, "filename", PROP_STRING, PROP_FILENAME);
  BLR_def_property_string_sdna(prop, nullptr, "filename");
  BLR_def_property_ui_text(prop, "Filename", "Name of the source file");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripElement_update");

  prop = BLR_def_property(srna, "orig_width", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "orig_width");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Orig Width", "Original image width");

  prop = BLR_def_property(srna, "orig_height", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "orig_height");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Orig Height", "Original image height");

  prop = BLR_def_property(srna, "orig_fps", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "orig_fps");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Orig FPS", "Original frames per second");
}

static void rna_def_retiming_key(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "RetimingKey", nullptr);
  BLR_def_struct_ui_text(
      srna,
      "Retiming Key",
      "Key mapped to particular frame that can be moved to change playback speed");
  BLR_def_struct_sdna(srna, "SeqRetimingKey");
  BLR_def_struct_path_func(srna, "rna_Strip_retiming_key_path");

  prop = BLR_def_property(srna, "timeline_frame", PROP_INT, PROP_NONE);
  BLR_def_property_int_funcs(
      prop, "rna_Strip_retiming_key_frame_get", "rna_Strip_retiming_key_frame_set", nullptr);
  BLR_def_property_ui_text(prop, "Timeline Frame", "Position of retiming key in timeline");

  FunctionRNA *func = BLR_def_function(srna, "remove", "rna_Strip_retiming_key_remove");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID);
  BLR_def_function_ui_description(func, "Remove retiming key");
}

static void rna_def_strip_crop(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "StripCrop", nullptr);
  BLR_def_struct_ui_text(srna, "Strip Crop", "Cropping parameters for a sequence strip");
  BLR_def_struct_sdna(srna, "StripCrop");

  prop = BLR_def_property(srna, "max_y", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "top");
  BLR_def_property_ui_text(prop, "Top", "Number of pixels to crop from the top");
  BLR_def_property_ui_range(prop, 0, 4096, 1, -1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripCrop_update");

  prop = BLR_def_property(srna, "min_y", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "bottom");
  BLR_def_property_ui_text(prop, "Bottom", "Number of pixels to crop from the bottom");
  BLR_def_property_ui_range(prop, 0, 4096, 1, -1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripCrop_update");

  prop = BLR_def_property(srna, "min_x", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "left");
  BLR_def_property_ui_text(prop, "Left", "Number of pixels to crop from the left side");
  BLR_def_property_ui_range(prop, 0, 4096, 1, -1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripCrop_update");

  prop = BLR_def_property(srna, "max_x", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "right");
  BLR_def_property_ui_text(prop, "Right", "Number of pixels to crop from the right side");
  BLR_def_property_ui_range(prop, 0, 4096, 1, -1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripCrop_update");

  BLR_def_struct_path_func(srna, "rna_StripCrop_path");
}

static const EnumPropertyItem transform_filter_items[] = {
    {SEQ_TRANSFORM_FILTER_AUTO,
     "AUTO",
     0,
     "Auto",
     "Automatically choose filter based on scaling factor"},
    {SEQ_TRANSFORM_FILTER_NEAREST, "NEAREST", 0, "Nearest", "Use nearest sample"},
    {SEQ_TRANSFORM_FILTER_BILINEAR,
     "BILINEAR",
     0,
     "Bilinear",
     "Interpolate between 2" BLD_STR_UTF8_MULTIPLICATION_SIGN "2 samples"},
    {SEQ_TRANSFORM_FILTER_CUBIC_MITCHELL,
     "CUBIC_MITCHELL",
     0,
     "Cubic Mitchell",
     "Cubic Mitchell filter on 4" BLD_STR_UTF8_MULTIPLICATION_SIGN "4 samples"},
    {SEQ_TRANSFORM_FILTER_CUBIC_BSPLINE,
     "CUBIC_BSPLINE",
     0,
     "Cubic B-Spline",
     "Cubic B-Spline filter (blurry but no ringing) on 4" BLD_STR_UTF8_MULTIPLICATION_SIGN
     "4 samples"},
    {SEQ_TRANSFORM_FILTER_BOX,
     "BOX",
     0,
     "Box",
     "Averages source image samples that fall under destination pixel"},
    {0, nullptr, 0, nullptr, nullptr},
};

static void rna_def_strip_transform(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "StripTransform", nullptr);
  BLR_def_struct_ui_text(srna, "Strip Transform", "Transform parameters for a sequence strip");
  BLR_def_struct_sdna(srna, "StripTransform");

  prop = BLR_def_property(srna, "scale_x", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "scale_x");
  BLR_def_property_ui_text(prop, "Scale X", "Scale along X axis");
  BLR_def_property_ui_range(prop, 0, FLT_MAX, 3, 3);
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripTransform_update");

  prop = BLR_def_property(srna, "scale_y", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "scale_y");
  BLR_def_property_ui_text(prop, "Scale Y", "Scale along Y axis");
  BLR_def_property_ui_range(prop, 0, FLT_MAX, 3, 3);
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripTransform_update");

  prop = BLR_def_property(srna, "offset_x", PROP_FLOAT, PROP_PIXEL);
  BLR_def_property_float_sdna(prop, nullptr, "xofs");
  BLR_def_property_ui_text(prop, "Translate X", "Move along X axis");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 100, 3);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripTransform_update");

  prop = BLR_def_property(srna, "offset_y", PROP_FLOAT, PROP_PIXEL);
  BLR_def_property_float_sdna(prop, nullptr, "yofs");
  BLR_def_property_ui_text(prop, "Translate Y", "Move along Y axis");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 100, 3);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripTransform_update");

  prop = BLR_def_property(srna, "rotation", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "rotation");
  BLR_def_property_ui_text(prop, "Rotation", "Rotate around image center");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripTransform_update");

  prop = BLR_def_property(srna, "origin", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "origin");
  BLR_def_property_ui_text(prop, "Origin", "Origin of image for transformation");
  BLR_def_property_ui_range(prop, 0, 1, 1, 3);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripTransform_update");

  prop = BLR_def_property(srna, "filter", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "filter");
  BLR_def_property_enum_items(prop, transform_filter_items);
  BLR_def_property_enum_default(prop, SEQ_TRANSFORM_FILTER_AUTO);
  BLR_def_property_ui_text(prop, "Filter", "Type of filter to use for image transformation");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripTransform_update");

  BLR_def_struct_path_func(srna, "rna_StripTransform_path");
}

static void rna_def_strip_proxy(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "StripProxy", nullptr);
  BLR_def_struct_ui_text(srna, "Strip Proxy", "Proxy parameters for a sequence strip");
  BLR_def_struct_sdna(srna, "StripProxy");

  prop = BLR_def_property(srna, "directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "dirpath");
  BLR_def_property_ui_text(prop, "Directory", "Location to store the proxy files");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripProxy_update");

  prop = BLR_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_ui_text(prop, "Path", "Location of custom proxy file");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_EDITOR_FILEBROWSER);
  BLR_def_property_string_funcs(prop,
                                "rna_Strip_proxy_filepath_get",
                                "rna_Strip_proxy_filepath_length",
                                "rna_Strip_proxy_filepath_set");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripProxy_update");

  prop = BLR_def_property(srna, "use_overwrite", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "build_flags", SEQ_PROXY_SKIP_EXISTING);
  BLR_def_property_ui_text(prop, "Overwrite", "Overwrite existing proxy files when building");

  prop = BLR_def_property(srna, "build_25", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "build_size_flags", SEQ_PROXY_IMAGE_SIZE_25);
  BLR_def_property_ui_text(prop, "25%", "Build 25% proxy resolution");

  prop = BLR_def_property(srna, "build_50", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "build_size_flags", SEQ_PROXY_IMAGE_SIZE_50);
  BLR_def_property_ui_text(prop, "50%", "Build 50% proxy resolution");

  prop = BLR_def_property(srna, "build_75", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "build_size_flags", SEQ_PROXY_IMAGE_SIZE_75);
  BLR_def_property_ui_text(prop, "75%", "Build 75% proxy resolution");

  prop = BLR_def_property(srna, "build_100", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "build_size_flags", SEQ_PROXY_IMAGE_SIZE_100);
  BLR_def_property_ui_text(prop, "100%", "Build 100% proxy resolution");

  prop = BLR_def_property(srna, "quality", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "quality");
  BLR_def_property_ui_text(prop, "Quality", "Quality of proxies to build");
  BLR_def_property_ui_range(prop, 1, 100, 1, -1);

  prop = BLR_def_property(srna, "use_proxy_custom_directory", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "storage", SEQ_STORAGE_PROXY_CUSTOM_DIR);
  BLR_def_property_ui_text(prop, "Proxy Custom Directory", "Use a custom directory to store data");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "use_proxy_custom_file", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "storage", SEQ_STORAGE_PROXY_CUSTOM_FILE);
  BLR_def_property_ui_text(prop, "Proxy Custom File", "Use a custom file to read proxy data from");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");
}

static void rna_def_color_balance(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem method_items[] = {
      {SEQ_COLOR_BALANCE_METHOD_LIFTGAMMAGAIN, "LIFT_GAMMA_GAIN", 0, "Lift/Gamma/Gain", ""},
      {SEQ_COLOR_BALANCE_METHOD_SLOPEOFFSETPOWER,
       "OFFSET_POWER_SLOPE",
       0,
       "Offset/Power/Slope (ASC-CDL)",
       "ASC-CDL standard color correction"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "StripColorBalanceData", nullptr);
  BLR_def_struct_ui_text(srna,
                         "Strip Color Balance Data",
                         "Color balance parameters for a sequence strip and its modifiers");
  BLR_def_struct_sdna(srna, "StripColorBalance");

  prop = BLR_def_property(srna, "correction_method", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "method");
  BLR_def_property_enum_items(prop, method_items);
  BLR_def_property_ui_text(prop, "Correction Method", "");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripColorBalance_update");

  prop = BLR_def_property(srna, "lift", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_ui_text(prop, "Lift", "Color balance lift (shadows)");
  BLR_def_property_ui_range(prop, 0, 2, 0.1, 3);
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripColorBalance_update");

  prop = BLR_def_property(srna, "gamma", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_ui_text(prop, "Gamma", "Color balance gamma (midtones)");
  BLR_def_property_ui_range(prop, 0, 2, 0.1, 3);
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripColorBalance_update");

  prop = BLR_def_property(srna, "gain", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_ui_text(prop, "Gain", "Color balance gain (highlights)");
  BLR_def_property_ui_range(prop, 0, 2, 0.1, 3);
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripColorBalance_update");

  prop = BLR_def_property(srna, "slope", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_ui_text(prop, "Slope", "Correction for highlights");
  BLR_def_property_ui_range(prop, 0, 2, 0.1, 3);
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripColorBalance_update");

  prop = BLR_def_property(srna, "offset", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_ui_text(prop, "Offset", "Correction for entire tonal range");
  BLR_def_property_ui_range(prop, 0, 2, 0.1, 3);
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripColorBalance_update");

  prop = BLR_def_property(srna, "power", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_ui_text(prop, "Power", "Correction for midtones");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_MOVIECLIP);
  BLR_def_property_ui_range(prop, 0, 2, 0.1, 3);
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripColorBalance_update");

  prop = BLR_def_property(srna, "invert_lift", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_COLOR_BALANCE_INVERSE_LIFT);
  BLR_def_property_ui_text(prop, "Inverse Lift", "Invert the lift color");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripColorBalance_update");

  prop = BLR_def_property(srna, "invert_gamma", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_COLOR_BALANCE_INVERSE_GAMMA);
  BLR_def_property_ui_text(prop, "Inverse Gamma", "Invert the gamma color");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripColorBalance_update");

  prop = BLR_def_property(srna, "invert_gain", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_COLOR_BALANCE_INVERSE_GAIN);
  BLR_def_property_ui_text(prop, "Inverse Gain", "Invert the gain color");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripColorBalance_update");

  prop = BLR_def_property(srna, "invert_slope", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_COLOR_BALANCE_INVERSE_SLOPE);
  BLR_def_property_ui_text(prop, "Inverse Slope", "Invert the slope color");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripColorBalance_update");

  prop = BLR_def_property(srna, "invert_offset", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_COLOR_BALANCE_INVERSE_OFFSET);
  BLR_def_property_ui_text(prop, "Inverse Offset", "Invert the offset color");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripColorBalance_update");

  prop = BLR_def_property(srna, "invert_power", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_COLOR_BALANCE_INVERSE_POWER);
  BLR_def_property_ui_text(prop, "Inverse Power", "Invert the power color");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripColorBalance_update");

  /* not yet used */
#  if 0
  prop = BLR_def_property(srna, "exposure", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Exposure", "");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_ColorBabalnce_update");

  prop = BLR_def_property(srna, "saturation", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Saturation", "");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_ColorBabalnce_update");
#  endif

  BLR_def_struct_path_func(srna, "rna_StripColorBalance_path");
}

static void rna_def_strip_color_balance(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "StripColorBalance", "StripColorBalanceData");
  BLR_def_struct_ui_text(
      srna, "Strip Color Balance", "Color balance parameters for a sequence strip");
  BLR_def_struct_sdna(srna, "StripColorBalance");
}

static const EnumPropertyItem blend_mode_items[] = {
    {STRIP_BLEND_REPLACE, "REPLACE", 0, "Replace", ""},
    {STRIP_BLEND_CROSS, "CROSS", 0, "Cross", ""},
    BLR_ENUM_ITEM_SEPR,
    {STRIP_BLEND_DARKEN, "DARKEN", 0, "Darken", ""},
    {STRIP_BLEND_MUL, "MULTIPLY", 0, "Multiply", ""},
    {STRIP_BLEND_COLOR_BURN, "BURN", 0, "Color Burn", ""},
    {STRIP_BLEND_LINEAR_BURN, "LINEAR_BURN", 0, "Linear Burn", ""},
    BLR_ENUM_ITEM_SEPR,
    {STRIP_BLEND_LIGHTEN, "LIGHTEN", 0, "Lighten", ""},
    {STRIP_BLEND_SCREEN, "SCREEN", 0, "Screen", ""},
    {STRIP_BLEND_DODGE, "DODGE", 0, "Color Dodge", ""},
    {STRIP_BLEND_ADD, "ADD", 0, "Add", ""},
    BLR_ENUM_ITEM_SEPR,
    {STRIP_BLEND_OVERLAY, "OVERLAY", 0, "Overlay", ""},
    {STRIP_BLEND_SOFT_LIGHT, "SOFT_LIGHT", 0, "Soft Light", ""},
    {STRIP_BLEND_HARD_LIGHT, "HARD_LIGHT", 0, "Hard Light", ""},
    {STRIP_BLEND_VIVID_LIGHT, "VIVID_LIGHT", 0, "Vivid Light", ""},
    {STRIP_BLEND_LIN_LIGHT, "LINEAR_LIGHT", 0, "Linear Light", ""},
    {STRIP_BLEND_PIN_LIGHT, "PIN_LIGHT", 0, "Pin Light", ""},
    BLR_ENUM_ITEM_SEPR,
    {STRIP_BLEND_DIFFERENCE, "DIFFERENCE", 0, "Difference", ""},
    {STRIP_BLEND_EXCLUSION, "EXCLUSION", 0, "Exclusion", ""},
    {STRIP_BLEND_SUB, "SUBTRACT", 0, "Subtract", ""},
    BLR_ENUM_ITEM_SEPR,
    {STRIP_BLEND_HUE, "HUE", 0, "Hue", ""},
    {STRIP_BLEND_SATURATION, "SATURATION", 0, "Saturation", ""},
    {STRIP_BLEND_BLEND_COLOR, "COLOR", 0, "Color", ""},
    {STRIP_BLEND_VALUE, "VALUE", 0, "Value", ""},
    BLR_ENUM_ITEM_SEPR,
    {STRIP_BLEND_ALPHAOVER, "ALPHA_OVER", 0, "Alpha Over", ""},
    {STRIP_BLEND_ALPHAUNDER, "ALPHA_UNDER", 0, "Alpha Under", ""},
    {STRIP_BLEND_GAMCROSS, "GAMMA_CROSS", 0, "Gamma Cross", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

static void rna_def_strip_modifiers(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *prop;

  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "StripModifiers");
  srna = BLR_def_struct(brna, "StripModifiers", nullptr);
  BLR_def_struct_sdna(srna, "Strip");
  BLR_def_struct_ui_text(srna, "Strip Modifiers", "Collection of strip modifiers");

  /* add modifier */
  func = BLR_def_function(srna, "new", "rna_Strip_modifier_new");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Add a new modifier");
  parm = BLR_def_string(func, "name", "Name", 0, "", "New name for the modifier");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* modifier to add */
  parm = BLR_def_enum(func,
                      "type",
                      rna_enum_strip_modifier_type_items,
                      eSeqModifierType_ColorBalance,
                      "",
                      "Modifier type to add");
  BLR_def_property_translation_context(parm, BLDT_I18NCONTEXT_ID_SEQUENCE);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* return type */
  parm = BLR_def_pointer(func, "modifier", "StripModifier", "", "Newly created modifier");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  /* remove modifier */
  func = BLR_def_function(srna, "remove", "rna_Strip_modifier_remove");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove an existing modifier from the strip");
  /* modifier to remove */
  parm = BLR_def_pointer(func, "modifier", "StripModifier", "", "Modifier to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));

  /* clear all modifiers */
  func = BLR_def_function(srna, "clear", "rna_Strip_modifier_clear");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID);
  BLR_def_function_ui_description(func, "Remove all modifiers from the strip");

  /* Active modifier. */
  prop = BLR_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "StripModifier");
  BLR_def_property_pointer_funcs(
      prop, "rna_Strip_active_modifier_get", "rna_Strip_active_modifier_set", nullptr, nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_flag(prop, PROP_NO_DEG_UPDATE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Active Modifier", "The active strip modifier in the list");
  BLR_def_property_update(prop, NC_OBJECT | ND_MODIFIER, nullptr);
}

static void rna_def_strip(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem strip_type_items[] = {
      {STRIP_TYPE_IMAGE, "IMAGE", 0, "Image", ""},
      {STRIP_TYPE_META, "META", 0, "Meta", ""},
      {STRIP_TYPE_SCENE, "SCENE", 0, "Scene", ""},
      {STRIP_TYPE_MOVIE, "MOVIE", 0, "Movie", ""},
      {STRIP_TYPE_MOVIECLIP, "MOVIECLIP", 0, "Clip", ""},
      {STRIP_TYPE_MASK, "MASK", 0, "Mask", ""},
      {STRIP_TYPE_SOUND, "SOUND", 0, "Sound", ""},
      {STRIP_TYPE_CROSS, "CROSS", 0, "Crossfade", ""},
      {STRIP_TYPE_ADD, "ADD", 0, "Add", ""},
      {STRIP_TYPE_SUB, "SUBTRACT", 0, "Subtract", ""},
      {STRIP_TYPE_ALPHAOVER, "ALPHA_OVER", 0, "Alpha Over", ""},
      {STRIP_TYPE_ALPHAUNDER, "ALPHA_UNDER", 0, "Alpha Under", ""},
      {STRIP_TYPE_GAMCROSS, "GAMMA_CROSS", 0, "Gamma Crossfade", ""},
      {STRIP_TYPE_COMPOSITOR, "COMPOSITOR", 0, "Compositor", ""},
      {STRIP_TYPE_MUL, "MULTIPLY", 0, "Multiply", ""},
      {STRIP_TYPE_WIPE, "WIPE", 0, "Wipe", ""},
      {STRIP_TYPE_GLOW, "GLOW", 0, "Glow", ""},
      {STRIP_TYPE_COLOR, "COLOR", 0, "Color", ""},
      {STRIP_TYPE_SPEED, "SPEED", 0, "Speed", ""},
      {STRIP_TYPE_MULTICAM, "MULTICAM", 0, "Multicam Selector", ""},
      {STRIP_TYPE_ADJUSTMENT, "ADJUSTMENT", 0, "Adjustment Layer", ""},
      {STRIP_TYPE_GAUSSIAN_BLUR, "GAUSSIAN_BLUR", 0, "Gaussian Blur", ""},
      {STRIP_TYPE_TEXT, "TEXT", 0, "Text", ""},
      {STRIP_TYPE_COLORMIX, "COLORMIX", 0, "Color Mix", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "Strip", nullptr);
  BLR_def_struct_ui_text(
      srna, "Strip", "A single container for content in the Video Sequence Editor");
  BLR_def_struct_refine_func(srna, "rna_Strip_refine");
  BLR_def_struct_path_func(srna, "rna_Strip_path");
  BLR_def_struct_ui_icon(srna, ICON_SEQ_STRIP);
  BLR_def_struct_idprops_func(srna, "rna_Strip_idprops");
  BLR_def_struct_system_idprops_func(srna, "rna_Strip_system_idprops");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_funcs(
      prop, "rna_Strip_name_get", "rna_Strip_name_length", "rna_Strip_name_set");
  BLR_def_property_string_maxlength(prop, sizeof(Strip::name) - 2);
  BLR_def_property_ui_text(prop, "Name", "");
  BLR_def_struct_name_property(srna, prop);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, nullptr);

  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_enum_items(prop, strip_type_items);
  BLR_def_property_ui_text(prop, "Type", "");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_SEQUENCE);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  /* Flags. */
  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SELECT);
  BLR_def_property_ui_text(prop, "Select", "Whether the strip is selected");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER | NA_SELECTED, nullptr);

  prop = BLR_def_property(srna, "select_left_handle", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_LEFTSEL);
  BLR_def_property_ui_text(prop, "Left Handle Selected", "Whether the left handle is selected");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER | NA_SELECTED, nullptr);

  prop = BLR_def_property(srna, "select_right_handle", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_RIGHTSEL);
  BLR_def_property_ui_text(prop, "Right Handle Selected", "Whether the right handle is selected");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER | NA_SELECTED, nullptr);

  prop = BLR_def_property(srna, "mute", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_MUTE);
  BLR_def_property_ui_icon(prop, ICON_CHECKBOX_HLT, -1);
  BLR_def_property_ui_text(
      prop, "Mute", "Disable strip so that it does not contribute any output");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_mute_update");

  prop = BLR_def_property(srna, "lock", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_LOCK);
  BLR_def_property_boolean_funcs(prop, "rna_Strip_lock_get", nullptr);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_icon(prop, ICON_UNLOCKED, true);
  BLR_def_property_ui_text(prop, "Lock", "Lock strip so that it cannot be transformed");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, nullptr);

  /* Strip positioning. */
  /* Cache has to be invalidated before and after transformation. */
  prop = BLR_def_property(srna, "frame_final_duration", PROP_INT, PROP_TIME);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "Length", "The length of the contents of this strip after the handles are applied");
  BLR_def_property_int_funcs(
      prop, "rna_Strip_duration_get", "rna_Strip_duration_set", "rna_Strip_duration_range");
  BLR_def_property_int_default_func(prop, "rna_Strip_duration_default");
  BLR_def_property_editable_func(prop, "rna_Strip_time_editable");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");
  BLR_def_property_deprecated(prop, "Replaced by '.duration'.", 501, 600);

  prop = BLR_def_property(srna, "duration", PROP_INT, PROP_TIME);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "Strip Duration", "Length of the strip in frames from left handle to right handle");
  BLR_def_property_int_funcs(
      prop, "rna_Strip_duration_get", "rna_Strip_duration_set", "rna_Strip_duration_range");
  BLR_def_property_int_default_func(prop, "rna_Strip_duration_default");
  BLR_def_property_editable_func(prop, "rna_Strip_time_editable");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "frame_duration", PROP_INT, PROP_TIME);
  BLR_def_property_int_funcs(prop, "rna_Strip_content_duration_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  BLR_def_property_range(prop, 1, MAXFRAME);
  BLR_def_property_ui_text(
      prop, "Length", "The length of the contents of this strip before the handles are applied");
  BLR_def_property_deprecated(prop, "Replaced by '.content_duration'.", 501, 600);

  prop = BLR_def_property(srna, "content_duration", PROP_INT, PROP_TIME);
  BLR_def_property_int_funcs(prop, "rna_Strip_content_duration_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  BLR_def_property_range(prop, 1, MAXFRAME);
  BLR_def_property_ui_text(prop,
                           "Content Duration",
                           "Length of the underlying strip source in frames, excluding handles");

  prop = BLR_def_property(srna, "frame_start", PROP_FLOAT, PROP_TIME);
  BLR_def_property_float_sdna(prop, nullptr, "start");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Start Frame", "X position where the strip begins");
  BLR_def_property_ui_range(prop, MINAFRAME, MAXFRAME, 100.0f, 0);
  BLR_def_property_float_funcs(
      prop, nullptr, "rna_Strip_content_start_set", nullptr); /* overlap tests and calc_seq_disp */
  BLR_def_property_editable_func(prop, "rna_Strip_time_editable");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");
  BLR_def_property_deprecated(prop, "Replaced by '.content_start'.", 501, 600);

  prop = BLR_def_property(srna, "content_start", PROP_FLOAT, PROP_TIME);
  BLR_def_property_float_sdna(prop, nullptr, "start");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "Content Start", "Timeline frame where underlying strip source begins");
  BLR_def_property_ui_range(prop, MINAFRAME, MAXFRAME, 100.0f, 0);
  BLR_def_property_float_funcs(
      prop, nullptr, "rna_Strip_content_start_set", nullptr); /* overlap tests and calc_seq_disp */
  BLR_def_property_editable_func(prop, "rna_Strip_time_editable");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "content_end", PROP_INT, PROP_TIME);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "Content End", "Timeline frame where underlying strip source ends");
  BLR_def_property_ui_range(prop, MINAFRAME, MAXFRAME, 100.0f, 0);
  BLR_def_property_int_funcs(prop, "rna_Strip_content_end_get", nullptr, nullptr);
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "frame_final_start", PROP_INT, PROP_TIME);
  BLR_def_property_int_sdna(prop, nullptr, "startdisp");
  BLR_def_property_int_funcs(
      prop, "rna_Strip_left_handle_get", "rna_Strip_left_handle_set", nullptr);
  BLR_def_property_int_default_func(prop, "rna_Strip_left_handle_default");
  BLR_def_property_editable_func(prop, "rna_Strip_time_editable");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop,
      "Start Frame",
      "Start frame displayed in the sequence editor after offsets are applied, setting this is "
      "equivalent to moving the handle, not the actual start frame");
  /* overlap tests and calc_seq_disp */
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");
  BLR_def_property_deprecated(prop, "Replaced by '.left_handle'.", 501, 600);

  prop = BLR_def_property(srna, "left_handle", PROP_INT, PROP_TIME);
  BLR_def_property_int_funcs(prop,
                             "rna_Strip_left_handle_get",
                             "rna_Strip_left_handle_set",
                             "rna_Strip_left_handle_range");
  BLR_def_property_int_default_func(prop, "rna_Strip_left_handle_default");
  BLR_def_property_editable_func(prop, "rna_Strip_time_editable");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "Left Handle", "Timeline frame of the left handle and the start frame of the strip");
  /* overlap tests and calc_seq_disp */
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "frame_final_end", PROP_INT, PROP_TIME);
  BLR_def_property_int_sdna(prop, nullptr, "enddisp");
  BLR_def_property_int_funcs(prop,
                             "rna_Strip_right_handle_get",
                             "rna_Strip_right_handle_set",
                             "rna_Strip_right_handle_range");
  BLR_def_property_int_default_func(prop, "rna_Strip_right_handle_default");
  BLR_def_property_editable_func(prop, "rna_Strip_time_editable");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "End Frame", "End frame displayed in the sequence editor after offsets are applied");
  /* overlap tests and calc_seq_disp */
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");
  BLR_def_property_deprecated(prop, "Replaced by '.right_handle'.", 501, 600);

  prop = BLR_def_property(srna, "right_handle", PROP_INT, PROP_TIME);
  BLR_def_property_int_funcs(prop,
                             "rna_Strip_right_handle_get",
                             "rna_Strip_right_handle_set",
                             "rna_Strip_right_handle_range");
  BLR_def_property_int_default_func(prop, "rna_Strip_right_handle_default");
  BLR_def_property_editable_func(prop, "rna_Strip_time_editable");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop,
                           "End Frame",
                           "Timeline frame of the right handle, which is the first frame where "
                           "the strip no longer contributes to the output");
  /* overlap tests and calc_seq_disp */
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "frame_offset_start", PROP_FLOAT, PROP_TIME);
  BLR_def_property_float_sdna(prop, nullptr, "startofs");
  //  BLR_def_property_clear_flag(prop, PROP_EDITABLE); /* overlap tests */
  BLR_def_property_ui_text(prop, "Start Offset", "Offset from the start of the strip in frames");
  BLR_def_property_float_funcs(
      prop, nullptr, "rna_Strip_left_handle_offset_set", "rna_Strip_left_handle_offset_range");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_frame_change_update");
  BLR_def_property_deprecated(prop, "Replaced by '.left_handle_offset'.", 501, 600);

  prop = BLR_def_property(srna, "left_handle_offset", PROP_FLOAT, PROP_TIME);
  BLR_def_property_float_sdna(prop, nullptr, "startofs");
  BLR_def_property_ui_text(
      prop,
      "Left Handle Offset",
      "Rightward frame offset of the left handle from the start of the strip content");
  BLR_def_property_float_funcs(
      prop, nullptr, "rna_Strip_left_handle_offset_set", "rna_Strip_left_handle_offset_range");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_frame_change_update");

  prop = BLR_def_property(srna, "frame_offset_end", PROP_FLOAT, PROP_TIME);
  BLR_def_property_float_sdna(prop, nullptr, "endofs");
  //  BLR_def_property_clear_flag(prop, PROP_EDITABLE); /* overlap tests */
  BLR_def_property_ui_text(prop, "End Offset", "Offset from the end of the strip in frames");
  BLR_def_property_float_funcs(
      prop, nullptr, "rna_Strip_right_handle_offset_set", "rna_Strip_right_handle_offset_range");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_frame_change_update");
  BLR_def_property_deprecated(prop, "Replaced by '.right_handle_offset'.", 501, 600);

  prop = BLR_def_property(srna, "right_handle_offset", PROP_FLOAT, PROP_TIME);
  BLR_def_property_float_sdna(prop, nullptr, "endofs");
  BLR_def_property_ui_text(
      prop,
      "Right Handle Offset",
      "Leftward frame offset of the right handle from the end of the strip content");
  BLR_def_property_float_funcs(
      prop, nullptr, "rna_Strip_right_handle_offset_set", "rna_Strip_right_handle_offset_range");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_frame_change_update");

  prop = BLR_def_property(srna, "channel", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "channel");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_range(prop, 1, seq::MAX_CHANNELS);
  BLR_def_property_ui_text(prop, "Channel", "Vertical position of the strip");
  BLR_def_property_int_funcs(prop, nullptr, "rna_Strip_channel_set", nullptr); /* overlap test */
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  /* Blending. */
  prop = BLR_def_property(srna, "blend_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "blend_mode");
  BLR_def_property_enum_items(prop, blend_mode_items);
  BLR_def_property_enum_default(prop, STRIP_TYPE_ALPHAOVER);
  BLR_def_property_ui_text(
      prop, "Blending Mode", "Method for controlling how the strip combines with other strips");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_COLOR);
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "blend_alpha", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_ui_text(
      prop, "Blend Opacity", "Percentage of how much the strip's colors affect other strips");
  /* stupid 0-100 -> 0-1 */
  BLR_def_property_float_funcs(prop, "rna_Strip_opacity_get", "rna_Strip_opacity_set", nullptr);
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "effect_fader", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 0.1, 3);
  BLR_def_property_float_sdna(prop, nullptr, "effect_fader");
  BLR_def_property_ui_text(prop, "Effect Fader Position", "Custom fade value");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "use_default_fade", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_USE_EFFECT_DEFAULT_FADE);
  BLR_def_property_ui_text(prop,
                           "Use Default Fade",
                           "Fade effect using the built-in default (usually makes the transition "
                           "as long as the effect strip)");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "color_tag", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "color_tag");
  BLR_def_property_enum_funcs(prop, "rna_Strip_color_tag_get", "rna_Strip_color_tag_set", nullptr);
  BLR_def_property_enum_items(prop, rna_enum_strip_color_items);
  BLR_def_property_ui_text(prop, "Strip Color", "Color tag for a strip");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, nullptr);

  /* Modifiers. */
  prop = BLR_def_property(srna, "modifiers", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "StripModifier");
  BLR_def_property_ui_text(prop, "Modifiers", "Modifiers affecting this strip");
  rna_def_strip_modifiers(brna, prop);

  prop = BLR_def_property(srna, "show_retiming_keys", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_editable_func(prop, "rna_Strip_retimable");
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_SHOW_RETIMING);
  BLR_def_property_ui_text(prop, "Show Retiming Keys", "Show retiming keys, so they can be moved");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, nullptr);

  /* Other. */
  prop = BLR_def_property(srna, "connections", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "connections", nullptr);
  BLR_def_property_struct_type(prop, "Strip");
  BLR_def_property_collection_funcs(prop,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    "rna_Strip_connections_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);

  BLR_def_property_ui_text(
      prop, "Connected Strips", "Other strips currently connected to this strip");

  BLR_api_strip(srna);
}

static void rna_def_channel(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "SequenceTimelineChannel", nullptr);
  BLR_def_struct_sdna(srna, "SeqTimelineChannel");
  BLR_def_struct_path_func(srna, "rna_SeqTimelineChannel_path");
  BLR_def_struct_ui_text(srna, "Channel", "");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_maxlength(prop, sizeof(SeqTimelineChannel::name));
  BLR_def_property_ui_text(prop, "Name", "");
  BLR_def_struct_name_property(srna, prop);
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_SequenceTimelineChannel_name_set");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, nullptr);

  prop = BLR_def_property(srna, "number", PROP_INT, PROP_NONE);
  BLR_def_property_int_funcs(prop, "rna_SequenceTimelineChannel_number_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Number", "Channel number");

  prop = BLR_def_property(srna, "lock", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_CHANNEL_LOCK);
  BLR_def_property_ui_text(prop, "Lock channel", "");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, nullptr);

  prop = BLR_def_property(srna, "mute", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_CHANNEL_MUTE);
  BLR_def_property_ui_text(prop, "Mute channel", "");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_SequenceTimelineChannel_mute_update");
}

static void rna_def_strips_top_level(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "StripsTopLevel", nullptr);
  BLR_def_struct_sdna(srna, "Editing");
  BLR_def_struct_ui_text(srna, "Strips", "Collection of Strips");

  BLR_api_strips(srna, false);
}

static void rna_def_editor(BlenderRNA *brna)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;
  PropertyRNA *prop;

  static const EnumPropertyItem editing_storage_items[] = {
      {0, "PER_STRIP", 0, "Per Strip", "Store proxies using per strip settings"},
      {SEQ_EDIT_PROXY_DIR_STORAGE,
       "PROJECT",
       0,
       "Project",
       "Store proxies using project directory"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  srna = BLR_def_struct(brna, "SequenceEditor", nullptr);
  BLR_def_struct_ui_text(srna, "Sequence Editor", "Sequence editing data for a Scene data-block");
  BLR_def_struct_path_func(srna, "rna_SequenceEditor_path");
  BLR_def_struct_ui_icon(srna, ICON_SEQUENCE);
  BLR_def_struct_sdna(srna, "Editing");

  rna_def_strips_top_level(brna);

  prop = BLR_def_property(srna, "strips", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_srna(prop, "StripsTopLevel");
  BLR_def_property_collection_sdna(prop, nullptr, "seqbase", nullptr);
  BLR_def_property_struct_type(prop, "Strip");
  BLR_def_property_ui_text(prop, "Strips", "Top-level strips only");

  prop = BLR_def_property(srna, "strips_all", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "seqbase", nullptr);
  BLR_def_property_struct_type(prop, "Strip");
  BLR_def_property_ui_text(
      prop, "All Strips", "All strips, recursively including those inside metastrips");
  BLR_def_property_collection_funcs(prop,
                                    "rna_SequenceEditor_strips_all_begin",
                                    "rna_SequenceEditor_strips_all_next",
                                    "rna_SequenceEditor_strips_all_end",
                                    "rna_SequenceEditor_strips_all_get",
                                    nullptr,
                                    nullptr,
                                    "rna_SequenceEditor_strips_all_lookup_string",
                                    nullptr);

  prop = BLR_def_property(srna, "meta_stack", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "metastack", nullptr);
  BLR_def_property_struct_type(prop, "Strip");
  BLR_def_property_ui_text(
      prop, "Meta Stack", "Meta strip stack, last is currently edited meta strip");
  BLR_def_property_collection_funcs(prop,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    "rna_SequenceEditor_meta_stack_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);

  prop = BLR_def_property(srna, "channels", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "channels", nullptr);
  BLR_def_property_struct_type(prop, "SequenceTimelineChannel");
  BLR_def_property_ui_text(prop, "Channels", "");

  prop = BLR_def_property(srna, "active_strip", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "act_strip");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Active Strip", "Sequencer's active strip");

  prop = BLR_def_property(srna, "selected_retiming_keys", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_ui_text(prop, "Retiming Key Selection Status", "");
  BLR_def_property_boolean_funcs(prop, "rna_SequenceEditor_selected_retiming_key_get", nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "show_overlay_frame", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "overlay_frame_flag", SEQ_EDIT_OVERLAY_FRAME_SHOW);
  BLR_def_property_ui_text(
      prop, "Show Overlay", "Partial overlay on top of the sequencer with a frame offset");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_SEQUENCER, nullptr);

  prop = BLR_def_property(srna, "use_overlay_frame_lock", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "overlay_frame_flag", SEQ_EDIT_OVERLAY_FRAME_ABS);
  BLR_def_property_ui_text(prop, "Overlay Lock", "");
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_SequenceEditor_overlay_lock_set");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_SEQUENCER, nullptr);

  prop = BLR_def_property(srna, "show_missing_media", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "show_missing_media_flag", SEQ_EDIT_SHOW_MISSING_MEDIA);
  BLR_def_property_ui_text(
      prop, "Show Missing Media", "Render missing images/movies with a solid magenta color");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_SEQUENCER, "rna_SequenceEditor_update_cache");

  /* access to fixed and relative frame */
  prop = BLR_def_property(srna, "overlay_frame", PROP_INT, PROP_NONE);
  BLR_def_property_ui_text(prop, "Overlay Offset", "Number of frames to offset");
  BLR_def_property_int_funcs(prop,
                             "rna_SequenceEditor_overlay_frame_get",
                             "rna_SequenceEditor_overlay_frame_set",
                             nullptr);
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_SEQUENCER, nullptr);

  prop = BLR_def_property(srna, "proxy_storage", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, editing_storage_items);
  BLR_def_property_ui_text(prop, "Proxy Storage", "How to store proxies for this project");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_SEQUENCE);
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_SEQUENCER, "rna_SequenceEditor_update_cache");

  prop = BLR_def_property(srna, "proxy_dir", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "proxy_dir");
  BLR_def_property_ui_text(prop, "Proxy Directory", "");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_SEQUENCER, "rna_SequenceEditor_update_cache");

  /* cache flags */

  prop = BLR_def_property(srna, "use_cache_raw", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "cache_flag", SEQ_CACHE_STORE_RAW);
  BLR_def_property_ui_text(prop,
                           "Cache Raw",
                           "Cache raw images read from disk, for faster tweaking of strip "
                           "parameters at the cost of memory usage");
  BLR_def_property_update(
      prop, NC_SPACE | ND_SPACE_SEQUENCER, "rna_SequenceEditor_cache_settings_changed");

  prop = BLR_def_property(srna, "use_cache_final", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "cache_flag", SEQ_CACHE_STORE_FINAL_OUT);
  BLR_def_property_ui_text(prop, "Cache Final", "Cache final image for each frame");
  BLR_def_property_update(
      prop, NC_SPACE | ND_SPACE_SEQUENCER, "rna_SequenceEditor_cache_settings_changed");

  prop = BLR_def_property(srna, "use_prefetch", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "cache_flag", SEQ_CACHE_PREFETCH_ENABLE);
  BLR_def_property_ui_text(
      prop,
      "Prefetch Frames",
      "Render frames ahead of current frame in the background for faster playback");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, nullptr);

  prop = BLR_def_property(srna, "cache_raw_size", PROP_INT, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  BLR_def_property_int_funcs(prop, "rna_SequenceEditor_get_cache_raw_size", nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Raw Cache Size", "Size of raw source images cache in megabytes");

  prop = BLR_def_property(srna, "cache_final_size", PROP_INT, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  BLR_def_property_int_funcs(prop, "rna_SequenceEditor_get_cache_final_size", nullptr, nullptr);
  BLR_def_property_ui_text(
      prop, "Final Cache Size", "Size of final rendered images cache in megabytes");

  /* functions */

  func = BLR_def_function(srna, "display_stack", "rna_SequenceEditor_display_stack");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Display strips stack");
  parm = BLR_def_pointer(
      func, "meta_sequence", "Strip", "Meta Strip", "Meta to display its stack");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

static void rna_def_filter_video(StructRNA *srna)
{
  PropertyRNA *prop;

  static const EnumPropertyItem alpha_mode_items[] = {
      {SEQ_ALPHA_STRAIGHT,
       "STRAIGHT",
       0,
       "Straight",
       "RGB channels in transparent pixels are unaffected by the alpha channel"},
      {SEQ_ALPHA_PREMUL,
       "PREMUL",
       0,
       "Premultiplied",
       "RGB channels in transparent pixels are multiplied by the alpha channel"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "use_deinterlace", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_DEINTERLACE);
  BLR_def_property_ui_text(prop, "Deinterlace", "Remove fields from video movies");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_reopen_files_update");

  prop = BLR_def_property(srna, "alpha_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, alpha_mode_items);
  BLR_def_property_ui_text(
      prop, "Alpha Mode", "Representation of alpha information in the RGBA pixels");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "use_flip_x", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_FLIPX);
  BLR_def_property_ui_text(prop, "Flip X", "Flip on the X axis");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "use_flip_y", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_FLIPY);
  BLR_def_property_ui_text(prop, "Flip Y", "Flip on the Y axis");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "use_float", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_MAKE_FLOAT);
  BLR_def_property_ui_text(prop, "Convert Float", "Convert input to float data");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "use_reverse_frames", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_REVERSE_FRAMES);
  BLR_def_property_ui_text(prop, "Reverse Frames", "Reverse frame order");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "color_multiply", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "mul");
  BLR_def_property_range(prop, 0.0f, 20.0f);
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_ui_text(prop, "Multiply Colors", "");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "multiply_alpha", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_MULTIPLY_ALPHA);
  BLR_def_property_ui_text(prop, "Multiply Alpha", "Multiply alpha along with color channels");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "color_saturation", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "sat");
  BLR_def_property_range(prop, 0.0f, 20.0f);
  BLR_def_property_ui_range(prop, 0.0f, 2.0f, 3, 3);
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_ui_text(prop, "Saturation", "Adjust the intensity of the input's color");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "strobe", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 1.0f, 30.0f);
  BLR_def_property_ui_text(prop, "Strobe", "Only display every nth frame");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "transform", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "data->transform");
  BLR_def_property_ui_text(prop, "Transform", "");

  prop = BLR_def_property(srna, "crop", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "data->crop");
  BLR_def_property_ui_text(prop, "Crop", "");
}

static void rna_def_proxy(StructRNA *srna)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "use_proxy", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_USE_PROXY);
  BLR_def_property_ui_text(prop, "Use Proxy", "Use a preview proxy for this strip");
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_Strip_use_proxy_set");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "proxy", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "data->proxy");
  BLR_def_property_ui_text(prop, "Proxy", "");
}

static void rna_def_input(StructRNA *srna)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "animation_offset_start", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "anim_startofs");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_int_funcs(prop,
                             nullptr,
                             "rna_Strip_content_trim_start_set",
                             "rna_Strip_content_trim_start_range"); /* overlap tests */
  BLR_def_property_ui_text(prop, "Animation Start Offset", "Animation start offset (trim start)");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");
  BLR_def_property_deprecated(prop, "Replaced by '.content_trim_start'.", 501, 600);

  prop = BLR_def_property(srna, "content_trim_start", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "anim_startofs");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_int_funcs(prop,
                             nullptr,
                             "rna_Strip_content_trim_start_set",
                             "rna_Strip_content_trim_start_range"); /* overlap tests */
  BLR_def_property_ui_text(
      prop,
      "Content Trim Start",
      "Number of frames to ignore from the start of the underlying source. The source content is "
      "trimmed, and previous frames are turned into holds");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");

  prop = BLR_def_property(srna, "animation_offset_end", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "anim_endofs");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_int_funcs(prop,
                             nullptr,
                             "rna_Strip_content_trim_end_set",
                             "rna_Strip_content_trim_end_range"); /* overlap tests */
  BLR_def_property_ui_text(prop, "Animation End Offset", "Animation end offset (trim end)");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");
  BLR_def_property_deprecated(prop, "Replaced by '.content_trim_end'.", 501, 600);

  prop = BLR_def_property(srna, "content_trim_end", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "anim_endofs");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_int_funcs(prop,
                             nullptr,
                             "rna_Strip_content_trim_end_set",
                             "rna_Strip_content_trim_end_range"); /* overlap tests */
  BLR_def_property_ui_text(prop,
                           "Content Trim End",
                           "Number of frames to ignore from the end of the underlying source. The "
                           "source content is trimmed, and future frames are turned into holds");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_preprocessed_update");
}

static void rna_def_effect_inputs(StructRNA *srna, int count)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "input_count", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_int_funcs(prop, "rna_Strip_input_count_get", nullptr, nullptr);

  if (count >= 1) {
    prop = BLR_def_property(srna, "input_1", PROP_POINTER, PROP_NONE);
    BLR_def_property_pointer_sdna(prop, nullptr, "input1");
    BLR_def_property_flag(prop, PROP_EDITABLE | PROP_NEVER_NULL);
    BLR_def_property_pointer_funcs(prop, nullptr, "rna_Strip_input_1_set", nullptr, nullptr);
    BLR_def_property_ui_text(prop, "Input 1", "First input for the effect strip");
  }

  if (count >= 2) {
    prop = BLR_def_property(srna, "input_2", PROP_POINTER, PROP_NONE);
    BLR_def_property_pointer_sdna(prop, nullptr, "input2");
    BLR_def_property_flag(prop, PROP_EDITABLE | PROP_NEVER_NULL);
    BLR_def_property_pointer_funcs(prop, nullptr, "rna_Strip_input_2_set", nullptr, nullptr);
    BLR_def_property_ui_text(prop, "Input 2", "Second input for the effect strip");
  }
}

static void rna_def_color_management(StructRNA *srna)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "colorspace_settings", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "data->colorspace_settings");
  BLR_def_property_struct_type(prop, "ColorManagedInputColorspaceSettings");
  BLR_def_property_ui_text(prop, "Color Space Settings", "Input color space settings");
}

static void rna_def_movie_types(StructRNA *srna)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "fps", PROP_FLOAT, PROP_NONE);
  BLR_def_property_ui_text(prop, "FPS", "Frames per second");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_float_funcs(prop, "rna_Strip_fps_get", nullptr, nullptr);
}

static void rna_def_retiming_keys(StructRNA *srna)
{
  PropertyRNA *prop = BLR_def_property(srna, "retiming_keys", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "retiming_keys", nullptr);
  BLR_def_property_struct_type(prop, "RetimingKey");
  BLR_def_property_ui_text(prop, "Retiming Keys", "");
  BLR_def_property_collection_funcs(prop,
                                    "rna_Strip_retiming_keys_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Strip_retiming_keys_length",
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_def_property_srna(prop, "RetimingKeys");
}

static void rna_def_image(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ImageStrip", "Strip");
  BLR_def_struct_ui_text(srna, "Image Strip", "Sequence strip to load one or more images");
  BLR_def_struct_sdna(srna, "Strip");

  prop = BLR_def_property(srna, "directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "data->dirpath");
  BLR_def_property_ui_text(prop, "Directory", "");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "elements", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "data->stripdata", nullptr);
  BLR_def_property_struct_type(prop, "StripElement");
  BLR_def_property_ui_text(prop, "Elements", "");
  BLR_def_property_collection_funcs(prop,
                                    "rna_Strip_elements_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Strip_elements_length",
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_api_strip_elements(brna, prop);

  rna_def_retiming_keys(srna);

  /* multiview */
  prop = BLR_def_property(srna, "use_multiview", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_USE_VIEWS);
  BLR_def_property_ui_text(prop, "Use Multi-View", "Use Multiple Views (when available)");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_views_format_update");

  prop = BLR_def_property(srna, "views_format", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "views_format");
  BLR_def_property_enum_items(prop, rna_enum_views_format_items);
  BLR_def_property_ui_text(prop, "Views Format", "Mode to load image views");
  BLR_def_property_update(prop, NC_IMAGE | ND_DISPLAY, "rna_Strip_views_format_update");

  prop = BLR_def_property(srna, "stereo_3d_format", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "stereo3d_format");
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "Stereo3dFormat");
  BLR_def_property_ui_text(prop, "Stereo 3D Format", "Settings for stereo 3D");

  rna_def_filter_video(srna);
  rna_def_proxy(srna);
  rna_def_input(srna);
  rna_def_color_management(srna);
}

static void rna_def_strips_meta(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "StripsMeta", nullptr);
  BLR_def_struct_sdna(srna, "Strip");
  BLR_def_struct_ui_text(srna, "Strips", "Collection of Strips");

  BLR_api_strips(srna, true);
}

static void rna_def_audio_options(StructRNA *srna)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "volume", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "volume");
  BLR_def_property_range(prop, 0.0f, 100.0f);
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_ui_text(prop, "Volume", "Playback volume of the sound");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_SOUND);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_audio_update");
}

static void rna_def_meta(BlenderRNA *brna)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "MetaStrip", "Strip");
  BLR_def_struct_ui_text(
      srna, "Meta Strip", "Sequence strip to group other strips as a single sequence strip");
  BLR_def_struct_sdna(srna, "Strip");

  rna_def_strips_meta(brna);

  prop = BLR_def_property(srna, "strips", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_srna(prop, "StripsMeta");
  BLR_def_property_collection_sdna(prop, nullptr, "seqbase", nullptr);
  BLR_def_property_struct_type(prop, "Strip");
  BLR_def_property_ui_text(prop, "Strips", "Strips nested in meta strip");

  prop = BLR_def_property(srna, "channels", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "channels", nullptr);
  BLR_def_property_struct_type(prop, "SequenceTimelineChannel");
  BLR_def_property_ui_text(prop, "Channels", "");

  func = BLR_def_function(srna, "separate", "rna_Strip_separate");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_MAIN);
  BLR_def_function_ui_description(func, "Separate meta");

  rna_def_audio_options(srna);

  rna_def_filter_video(srna);
  rna_def_proxy(srna);
  rna_def_input(srna);
}

static void rna_def_scene(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem scene_input_items[] = {
      {0, "CAMERA", ICON_VIEW3D, "Camera", "Use the Scene's 3D camera as input"},
      {SEQ_SCENE_STRIPS,
       "SEQUENCER",
       ICON_SEQUENCE,
       "Sequencer",
       "Use the Scene's Sequencer timeline as input"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "SceneStrip", "Strip");
  BLR_def_struct_ui_text(
      srna, "Scene Strip", "Sequence strip using the rendered image of a scene");
  BLR_def_struct_sdna(srna, "Strip");

  prop = BLR_def_property(srna, "scene", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_ID_SELF_CHECK | PROP_CONTEXT_UPDATE);
  BLR_def_property_pointer_funcs(prop, nullptr, "rna_SceneStrip_scene_set", nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Scene", "Scene that this strip uses");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_scene_sync_update");

  prop = BLR_def_property(srna, "scene_camera", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_CONTEXT_UPDATE);
  BLR_def_property_pointer_funcs(prop, nullptr, nullptr, nullptr, "rna_Camera_object_poll");
  BLR_def_property_ui_text(prop, "Camera Override", "Override the scene's active camera");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_scene_sync_update");

  prop = BLR_def_property(srna, "view_layer", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "ViewLayer");
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_CONTEXT_UPDATE);
  BLR_def_property_pointer_funcs(prop,
                                 "rna_SceneStrip_view_layer_get",
                                 "rna_SceneStrip_view_layer_set",
                                 nullptr,
                                 "rna_SceneStrip_view_layer_poll");
  BLR_def_property_ui_text(
      prop, "View Layer", "View Layer of the scene to render (uses the default if unset)");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_scene_sync_update");

  prop = BLR_def_property(srna, "scene_input", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, scene_input_items);
  BLR_def_property_ui_text(prop, "Input", "Input type to use for the Scene strip");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_use_strip");

  prop = BLR_def_property(srna, "use_annotations", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", SEQ_SCENE_NO_ANNOTATION);
  BLR_def_property_ui_text(prop, "Use Annotations", "Show Annotations in OpenGL previews");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  rna_def_retiming_keys(srna);
  rna_def_audio_options(srna);
  rna_def_filter_video(srna);
  rna_def_proxy(srna);
  rna_def_input(srna);
  rna_def_movie_types(srna);
}

static void rna_def_movie(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  FunctionRNA *func;
  PropertyRNA *parm;

  srna = BLR_def_struct(brna, "MovieStrip", "Strip");
  BLR_def_struct_ui_text(srna, "Movie Strip", "Sequence strip to load a video");
  BLR_def_struct_sdna(srna, "Strip");

  prop = BLR_def_property(srna, "stream_index", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "streamindex");
  BLR_def_property_range(prop, 0, 20);
  BLR_def_property_ui_text(
      prop,
      "Stream Index",
      "For files with several movie streams, use the stream with the given index");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_reopen_files_update");

  prop = BLR_def_property(srna, "elements", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "data->stripdata", nullptr);
  BLR_def_property_struct_type(prop, "StripElement");
  BLR_def_property_ui_text(prop, "Elements", "");
  BLR_def_property_collection_funcs(prop,
                                    "rna_Strip_elements_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_Strip_elements_length",
                                    nullptr,
                                    nullptr,
                                    nullptr);

  rna_def_retiming_keys(srna);

  prop = BLR_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_ui_text(prop, "File", "");
  BLR_def_property_string_funcs(
      prop, "rna_Strip_filepath_get", "rna_Strip_filepath_length", "rna_Strip_filepath_set");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_filepath_update");

  func = BLR_def_function(srna, "reload_if_needed", "rna_MovieStrip_reload_if_needed");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_MAIN);
  /* return type */
  parm = BLR_def_boolean(func,
                         "can_produce_frames",
                         false,
                         "Can Produce Frames",
                         "True if the strip can produce frames, False otherwise");
  BLR_def_function_return(func, parm);

  /* metadata */
  func = BLR_def_function(srna, "metadata", "rna_MovieStrip_metadata_get");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID);
  BLR_def_function_ui_description(func, "Retrieve metadata of the movie file");
  /* return type */
  parm = BLR_def_pointer(
      func, "metadata", "IDPropertyWrapPtr", "", "Dict-like object containing the metadata");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_RNAPTR);
  BLR_def_function_return(func, parm);

  /* multiview */
  prop = BLR_def_property(srna, "use_multiview", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_USE_VIEWS);
  BLR_def_property_ui_text(prop, "Use Multi-View", "Use Multiple Views (when available)");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_views_format_update");

  prop = BLR_def_property(srna, "views_format", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "views_format");
  BLR_def_property_enum_items(prop, rna_enum_views_format_items);
  BLR_def_property_ui_text(prop, "Views Format", "Mode to load movie views");
  BLR_def_property_update(prop, NC_IMAGE | ND_DISPLAY, "rna_Strip_views_format_update");

  prop = BLR_def_property(srna, "stereo_3d_format", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "stereo3d_format");
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "Stereo3dFormat");
  BLR_def_property_ui_text(prop, "Stereo 3D Format", "Settings for stereo 3D");

  rna_def_filter_video(srna);
  rna_def_proxy(srna);
  rna_def_input(srna);
  rna_def_color_management(srna);
  rna_def_movie_types(srna);
}

static void rna_def_movieclip(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "MovieClipStrip", "Strip");
  BLR_def_struct_ui_text(
      srna, "MovieClip Strip", "Sequence strip to load a video from the clip editor");
  BLR_def_struct_sdna(srna, "Strip");

  prop = BLR_def_property(srna, "clip", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Movie Clip", "Movie clip that this strip uses");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "undistort", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "clip_flag", SEQ_MOVIECLIP_RENDER_UNDISTORTED);
  BLR_def_property_ui_text(prop, "Undistort Clip", "Use the undistorted version of the clip");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "stabilize2d", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "clip_flag", SEQ_MOVIECLIP_RENDER_STABILIZED);
  BLR_def_property_ui_text(prop, "Stabilize 2D Clip", "Use the 2D stabilized version of the clip");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  rna_def_filter_video(srna);
  rna_def_input(srna);
  rna_def_movie_types(srna);
}

static void rna_def_mask(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "MaskStrip", "Strip");
  BLR_def_struct_ui_text(srna, "Mask Strip", "Sequence strip to load a video from a mask");
  BLR_def_struct_sdna(srna, "Strip");

  prop = BLR_def_property(srna, "mask", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Mask", "Mask that this strip uses");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  rna_def_filter_video(srna);
  rna_def_input(srna);
}

static void rna_def_sound(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "SoundStrip", "Strip");
  BLR_def_struct_ui_text(
      srna, "Sound Strip", "Sequence strip defining a sound to be played over a period of time");
  BLR_def_struct_sdna(srna, "Strip");

  prop = BLR_def_property(srna, "sound", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_struct_type(prop, "Sound");
  BLR_def_property_ui_text(prop, "Sound", "Sound data-block used by this strip");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_sound_update");

  rna_def_audio_options(srna);

  prop = BLR_def_property(srna, "pan", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "pan");
  BLR_def_property_range(prop, -FLT_MAX, FLT_MAX);
  BLR_def_property_ui_range(prop, -2, 2, 1, 2);
  BLR_def_property_ui_text(prop, "Pan", "Playback panning of the sound (only for Mono sources)");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_SOUND);
  BLR_def_property_float_funcs(prop, nullptr, nullptr, "rna_Strip_pan_range");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_audio_update");

  prop = BLR_def_property(srna, "sound_offset", PROP_FLOAT, PROP_TIME_ABSOLUTE);
  BLR_def_property_float_sdna(prop, nullptr, "sound_offset");
  BLR_def_property_range(prop, -FLT_MAX, FLT_MAX);
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 1, 3);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE); /* not meant to be animated */
  BLR_def_property_ui_text(
      prop, "Sound Offset", "Subframe offset of the sound source start expressed in seconds");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_SOUND);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_audio_update");

  prop = BLR_def_property(srna, "show_waveform", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_AUDIO_DRAW_WAVEFORM);
  BLR_def_property_ui_text(
      prop, "Display Waveform", "Display the audio waveform inside the strip");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, nullptr);

  prop = BLR_def_property(srna, "pitch_correction", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_AUDIO_PITCH_CORRECTION);
  BLR_def_property_ui_text(
      prop,
      "Preserve Pitch",
      "Maintain the original pitch of the audio when changing playback speed");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_sound_update");
  rna_def_retiming_keys(srna);
  rna_def_input(srna);
}

static void rna_def_effect(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "EffectStrip", "Strip");
  BLR_def_struct_ui_text(
      srna,
      "Effect Strip",
      "Sequence strip applying an effect on the images created by other strips");
  BLR_def_struct_sdna(srna, "Strip");

  rna_def_filter_video(srna);
  rna_def_proxy(srna);
}

static void rna_def_multicam(StructRNA *srna)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "multicam_source", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "multicam_source");
  BLR_def_property_range(prop, 0, seq::MAX_CHANNELS - 1);
  BLR_def_property_ui_text(prop, "Multicam Source Channel", "");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  rna_def_input(srna);
}

static void rna_def_wipe(StructRNA *srna)
{
  PropertyRNA *prop;

  static const EnumPropertyItem wipe_type_items[] = {
      {SEQ_WIPE_SINGLE, "SINGLE", 0, "Single", ""},
      {SEQ_WIPE_DOUBLE, "DOUBLE", 0, "Double", ""},
      /* not used yet {SEQ_WIPE_BOX, "BOX", 0, "Box", ""}, */
      /* not used yet {SEQ_WIPE_CROSS, "CROSS", 0, "Cross", ""}, */
      {SEQ_WIPE_IRIS, "IRIS", 0, "Iris", ""},
      {SEQ_WIPE_CLOCK, "CLOCK", 0, "Clock", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem wipe_direction_items[] = {
      {0, "OUT", 0, "Out", ""},
      {1, "IN", 0, "In", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  BLR_def_struct_sdna_from(srna, "WipeVars", "effectdata");

  prop = BLR_def_property(srna, "blur_width", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "edgeWidth");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(
      prop,
      "Blur Width",
      "Width of the blur for the transition, in percentage relative to the image size");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "angle", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_range(prop, DEG2RADF(-90.0f), DEG2RADF(90.0f));
  BLR_def_property_ui_text(prop, "Angle", "Angle of the transition");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "direction", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "forward");
  BLR_def_property_enum_items(prop, wipe_direction_items);
  BLR_def_property_ui_text(prop, "Direction", "Whether to fade in or out");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_SEQUENCE);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "transition_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "wipetype");
  BLR_def_property_enum_items(prop, wipe_type_items);
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_SEQUENCE);
  BLR_def_property_ui_text(prop, "Transition Type", "");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");
}

static void rna_def_glow(StructRNA *srna)
{
  PropertyRNA *prop;

  BLR_def_struct_sdna_from(srna, "GlowVars", "effectdata");

  prop = BLR_def_property(srna, "threshold", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "fMini");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Threshold", "Minimum intensity to trigger a glow");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "clamp", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "fClamp");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Clamp", "Brightness limit of intensity");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "boost_factor", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "fBoost");
  BLR_def_property_range(prop, 0.0f, 10.0f);
  BLR_def_property_ui_text(prop, "Boost Factor", "Brightness multiplier");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "blur_radius", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "dDist");
  BLR_def_property_range(prop, 0.5f, 20.0f);
  BLR_def_property_ui_text(prop, "Blur Distance", "Radius of glow effect");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "quality", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "dQuality");
  BLR_def_property_range(prop, 1, 5);
  BLR_def_property_ui_text(prop, "Quality", "Accuracy of the blur effect");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "use_only_boost", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "bNoComp", 0);
  BLR_def_property_ui_text(prop, "Only Boost", "Show the glow buffer only");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");
}

static void rna_def_compositor_effect_nodes_properties(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "SequencerCompositorEffectProperties", nullptr);
  BLR_def_struct_ui_text(srna, "Sequencer Compositor Effect Properties", "");
  BLR_def_struct_refine_func(srna, "rna_SequencerCompositorEffectProperties_refine");
  BLR_def_struct_system_idprops_func(srna, "rna_SequencerCompositorEffect_idprops");
  BLR_def_struct_path_func(srna, "rna_SequencerCompositorEffectProperties_path");

  srna = BLR_def_struct(brna, "SequencerCompositorEffectPropertiesEmpty", nullptr);
  BLR_def_struct_ui_text(srna, "Sequencer Compositor Effect Empty Properties", "");
  BLR_def_struct_system_idprops_func(srna, "rna_SequencerCompositorEffect_idprops");
  BLR_def_struct_path_func(srna, "rna_SequencerCompositorEffectProperties_path");
}

static void rna_def_compositor_effect(StructRNA *srna)
{
  BLR_def_struct_sdna_from(srna, "CompositorEffectVars", "effectdata");
  PropertyRNA *prop = BLR_def_property(srna, "node_group", PROP_POINTER, PROP_NONE);
  BLR_def_property_ui_text(prop, "Node Group", "Node group that controls what this effect does");
  BLR_def_property_pointer_funcs(
      prop, nullptr, nullptr, nullptr, "rna_Compositor_node_group_poll");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_CompositorEffect_node_group_update");

  prop = BLR_def_property(srna, "properties", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "SequencerCompositorEffectProperties");
  BLR_def_property_ui_text(prop, "Properties", "");
  BLR_def_property_pointer_funcs(
      prop, "rna_SequencerCompositorEffectProperties_get", nullptr, nullptr, nullptr);
}

static void rna_def_solid_color(StructRNA *srna)
{
  PropertyRNA *prop;

  BLR_def_struct_sdna_from(srna, "SolidColorVars", "effectdata");

  prop = BLR_def_property(srna, "color", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "col");
  BLR_def_property_ui_text(prop, "Color", "Effect Strip color");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "width", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "width");
  BLR_def_property_range(prop, 1, INT_MAX);
  BLR_def_property_int_default_func(prop, "rna_ColorStrip_width_default");
  BLR_def_property_ui_text(prop, "Width", "Width of the color strip in pixels");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "height", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "height");
  BLR_def_property_range(prop, 1, INT_MAX);
  BLR_def_property_int_default_func(prop, "rna_ColorStrip_height_default");
  BLR_def_property_ui_text(prop, "Height", "Height of the color strip in pixels");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");
}

static void rna_def_speed_control(StructRNA *srna)
{
  PropertyRNA *prop;

  BLR_def_struct_sdna_from(srna, "SpeedControlVars", "effectdata");

  static const EnumPropertyItem speed_control_items[] = {
      {SEQ_SPEED_STRETCH,
       "STRETCH",
       0,
       "Stretch",
       "Adjust input playback speed, so its duration fits strip length"},
      {SEQ_SPEED_MULTIPLY, "MULTIPLY", 0, "Multiply", "Multiply with the speed factor"},
      {SEQ_SPEED_FRAME_NUMBER,
       "FRAME_NUMBER",
       0,
       "Frame Number",
       "Frame number of the input strip"},
      {SEQ_SPEED_LENGTH, "LENGTH", 0, "Length", "Percentage of the input strip length"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "speed_control", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "speed_control_type");
  BLR_def_property_enum_items(prop, speed_control_items);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Speed Control", "Speed control method");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "speed_factor", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "speed_fader");
  BLR_def_property_ui_text(
      prop,
      "Multiply Factor",
      "Multiply the current speed of the strip with this number or remap current frame "
      "to this frame");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "speed_frame_number", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "speed_fader_frame_number");
  BLR_def_property_ui_text(prop, "Frame Number", "Frame number of input strip");
  BLR_def_property_ui_range(prop, 0.0, MAXFRAME, 1.0, -1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "speed_length", PROP_FLOAT, PROP_PERCENTAGE);
  BLR_def_property_float_sdna(prop, nullptr, "speed_fader_length");
  BLR_def_property_ui_text(prop, "Length", "Percentage of input strip length");
  BLR_def_property_ui_range(prop, 0.0, 100.0, 1, -1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "use_frame_interpolate", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flags", SEQ_SPEED_USE_INTERPOLATION);
  BLR_def_property_ui_text(
      prop, "Frame Interpolation", "Do crossfade blending between current and next frame");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");
}

static void rna_def_gaussian_blur(StructRNA *srna)
{
  PropertyRNA *prop;

  BLR_def_struct_sdna_from(srna, "GaussianBlurVars", "effectdata");
  prop = BLR_def_property(srna, "size_x", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_ui_text(prop, "Size X", "Size of the blur along X axis");
  BLR_def_property_ui_range(prop, 0.0f, FLT_MAX, 1, -1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "size_y", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_ui_text(prop, "Size Y", "Size of the blur along Y axis");
  BLR_def_property_ui_range(prop, 0.0f, FLT_MAX, 1, -1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");
}

static void rna_def_text(StructRNA *srna)
{
  static const EnumPropertyItem text_alignment_x_items[] = {
      {SEQ_TEXT_ALIGN_X_LEFT, "LEFT", ICON_ALIGN_LEFT, "Left", ""},
      {SEQ_TEXT_ALIGN_X_CENTER, "CENTER", ICON_ALIGN_CENTER, "Center", ""},
      {SEQ_TEXT_ALIGN_X_RIGHT, "RIGHT", ICON_ALIGN_RIGHT, "Right", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem text_anchor_x_items[] = {
      {SEQ_TEXT_ANCHOR_X_LEFT, "LEFT", ICON_ANCHOR_LEFT, "Left", ""},
      {SEQ_TEXT_ANCHOR_X_CENTER, "CENTER", ICON_ANCHOR_CENTER, "Center", ""},
      {SEQ_TEXT_ANCHOR_X_RIGHT, "RIGHT", ICON_ANCHOR_RIGHT, "Right", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem text_anchor_y_items[] = {
      {SEQ_TEXT_ANCHOR_Y_TOP, "TOP", ICON_ANCHOR_TOP, "Top", ""},
      {SEQ_TEXT_ANCHOR_Y_CENTER, "CENTER", ICON_ANCHOR_CENTER, "Center", ""},
      {SEQ_TEXT_ANCHOR_Y_BOTTOM, "BOTTOM", ICON_ANCHOR_BOTTOM, "Bottom", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  PropertyRNA *prop;

  BLR_def_struct_sdna_from(srna, "TextVars", "effectdata");

  prop = BLR_def_property(srna, "font", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "text_font");
  BLR_def_property_ui_icon(prop, ICON_FILE_FONT, false);
  BLR_def_property_ui_text(
      prop, "Font", "Font of the text. Falls back to the UI font by default.");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_pointer_funcs(prop, nullptr, "rna_Strip_text_font_set", nullptr, nullptr);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "font_size", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "text_size");
  BLR_def_property_ui_text(prop, "Size", "Size of the text");
  BLR_def_property_range(prop, 0.0, 2000);
  BLR_def_property_ui_range(prop, 0.0f, 2000, 10.0f, 1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "space_line", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "space_line");
  BLR_def_property_ui_text(
      prop, "Line Spacing", "Distance between lines of text in proportion to text size");
  BLR_def_property_range(prop, 0.0, 50.0f);
  BLR_def_property_ui_range(prop, 0.0f, 10.0f, 1.0f, 1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "abs_space_line", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "abs_space_line");
  BLR_def_property_ui_text(
      prop, "Absolute Line Spacing", "Distance between lines of text in pixels");
  BLR_def_property_subtype(prop, PROP_PIXEL);
  BLR_def_property_range(prop, 0.0, 5000.0f);
  BLR_def_property_ui_range(prop, 0.0f, 500.0f, 50.0f, 1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "use_absolute_line_spacing", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_TEXT_USE_ABSOLUTE_LINE_SPACING);
  BLR_def_property_ui_text(
      prop,
      "Absolute Line Spacing",
      "Define spacing using pixel values instead of relative scaling based on font size");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "color", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "color");
  BLR_def_property_ui_text(prop, "Color", "Text color");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "shadow_color", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "shadow_color");
  BLR_def_property_ui_text(prop, "Shadow Color", "");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "shadow_angle", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "shadow_angle");
  BLR_def_property_range(prop, 0, M_PI * 2);
  BLR_def_property_ui_text(prop, "Shadow Angle", "");
  BLR_def_property_float_default(prop, DEG2RADF(65.0f));
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "shadow_offset", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "shadow_offset");
  BLR_def_property_ui_text(prop, "Shadow Offset", "");
  BLR_def_property_float_default(prop, 0.04f);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 1.0f, 2);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "shadow_blur", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "shadow_blur");
  BLR_def_property_ui_text(prop, "Shadow Blur", "");
  BLR_def_property_float_default(prop, 0.0f);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 1.0f, 2);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "outline_color", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "outline_color");
  BLR_def_property_ui_text(prop, "Outline Color", "");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "outline_width", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "outline_width");
  BLR_def_property_ui_text(prop, "Outline Width", "");
  BLR_def_property_float_default(prop, 0.05f);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 1.0f, 2);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "box_color", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "box_color");
  BLR_def_property_ui_text(prop, "Box Color", "");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "location", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "loc");
  BLR_def_property_ui_text(prop, "Location", "Location of the text");
  BLR_def_property_range(prop, -FLT_MAX, FLT_MAX);
  BLR_def_property_ui_range(prop, -10.0, 10.0, 1, -1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "wrap_width", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "wrap_width");
  BLR_def_property_ui_text(prop, "Wrap Width", "Word wrap width as factor, zero disables");
  BLR_def_property_range(prop, 0, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0, 1.0, 1, -1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "box_margin", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "box_margin");
  BLR_def_property_ui_text(prop, "Box Margin", "Box margin as factor of image width");
  BLR_def_property_range(prop, 0, 1.0);
  BLR_def_property_ui_range(prop, 0.0, 1.0, 1, -1);
  BLR_def_property_float_default(prop, 0.01f);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "box_roundness", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "box_roundness");
  BLR_def_property_ui_text(prop, "Box Roundness", "Box corner radius as a factor of box height");
  BLR_def_property_range(prop, 0, 1.0);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "alignment_x", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "align");
  BLR_def_property_enum_items(prop, text_alignment_x_items);
  BLR_def_property_ui_text(prop, "Align X", "Horizontal text alignment");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "anchor_x", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "anchor_x");
  BLR_def_property_enum_items(prop, text_anchor_x_items);
  BLR_def_property_ui_text(
      prop, "Anchor X", "Horizontal position of the text box relative to Location");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "anchor_y", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "anchor_y");
  BLR_def_property_enum_items(prop, text_anchor_y_items);
  BLR_def_property_ui_text(
      prop, "Anchor Y", "Vertical position of the text box relative to Location");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "text", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "text_ptr");
  BLR_def_property_string_funcs(
      prop, "rna_Strip_text_get", "rna_Strip_text_length", "rna_Strip_text_set");
  BLR_def_property_ui_text(prop, "Text", "Text that will be displayed");
  BLR_def_property_flag(prop, PROP_TEXTEDIT_UPDATE);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "use_shadow", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_TEXT_SHADOW);
  BLR_def_property_ui_text(prop, "Shadow", "Display shadow behind text");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "use_outline", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_TEXT_OUTLINE);
  BLR_def_property_ui_text(prop, "Outline", "Display outline around text");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "use_box", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_TEXT_BOX);
  BLR_def_property_ui_text(prop, "Box", "Display colored box behind text");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_SEQUENCE);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "use_bold", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_TEXT_BOLD);
  BLR_def_property_ui_text(prop, "Bold", "Display text as bold");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "use_italic", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SEQ_TEXT_ITALIC);
  BLR_def_property_ui_text(prop, "Italic", "Display text as italic");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "textbox_state", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "TextboxState");
  BLR_def_property_ui_text(prop, "UI Textbox State", "Textbox state in the UI");
}

static void rna_def_color_mix(StructRNA *srna)
{
  static const EnumPropertyItem blend_color_items[] = {
      {STRIP_BLEND_DARKEN, "DARKEN", 0, "Darken", ""},
      {STRIP_BLEND_MUL, "MULTIPLY", 0, "Multiply", ""},
      {STRIP_BLEND_COLOR_BURN, "BURN", 0, "Color Burn", ""},
      {STRIP_BLEND_LINEAR_BURN, "LINEAR_BURN", 0, "Linear Burn", ""},
      BLR_ENUM_ITEM_SEPR,
      {STRIP_BLEND_LIGHTEN, "LIGHTEN", 0, "Lighten", ""},
      {STRIP_BLEND_SCREEN, "SCREEN", 0, "Screen", ""},
      {STRIP_BLEND_DODGE, "DODGE", 0, "Color Dodge", ""},
      {STRIP_BLEND_ADD, "ADD", 0, "Add", ""},
      BLR_ENUM_ITEM_SEPR,
      {STRIP_BLEND_OVERLAY, "OVERLAY", 0, "Overlay", ""},
      {STRIP_BLEND_SOFT_LIGHT, "SOFT_LIGHT", 0, "Soft Light", ""},
      {STRIP_BLEND_HARD_LIGHT, "HARD_LIGHT", 0, "Hard Light", ""},
      {STRIP_BLEND_VIVID_LIGHT, "VIVID_LIGHT", 0, "Vivid Light", ""},
      {STRIP_BLEND_LIN_LIGHT, "LINEAR_LIGHT", 0, "Linear Light", ""},
      {STRIP_BLEND_PIN_LIGHT, "PIN_LIGHT", 0, "Pin Light", ""},
      BLR_ENUM_ITEM_SEPR,
      {STRIP_BLEND_DIFFERENCE, "DIFFERENCE", 0, "Difference", ""},
      {STRIP_BLEND_EXCLUSION, "EXCLUSION", 0, "Exclusion", ""},
      {STRIP_BLEND_SUB, "SUBTRACT", 0, "Subtract", ""},
      BLR_ENUM_ITEM_SEPR,
      {STRIP_BLEND_HUE, "HUE", 0, "Hue", ""},
      {STRIP_BLEND_SATURATION, "SATURATION", 0, "Saturation", ""},
      {STRIP_BLEND_BLEND_COLOR, "COLOR", 0, "Color", ""},
      {STRIP_BLEND_VALUE, "VALUE", 0, "Value", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  PropertyRNA *prop;

  BLR_def_struct_sdna_from(srna, "ColorMixVars", "effectdata");

  prop = BLR_def_property(srna, "blend_effect", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "blend_effect");
  BLR_def_property_enum_items(prop, blend_color_items);
  BLR_def_property_ui_text(
      prop, "Blending Mode", "Method for controlling how the strip combines with other strips");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_COLOR);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");

  prop = BLR_def_property(srna, "factor", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(
      prop, "Blend Factor", "Percentage of how much the strip's colors affect other strips");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_Strip_invalidate_raw_update");
}

static EffectInfo def_effects[] = {
    {"AddStrip", "Add Strip", "Add Strip", nullptr, 2},
    {"AdjustmentStrip",
     "Adjustment Layer Strip",
     "Sequence strip to perform filter adjustments to layers below",
     rna_def_input,
     0},
    {"AlphaOverStrip", "Alpha Over Strip", "Alpha Over Strip", nullptr, 2},
    {"AlphaUnderStrip", "Alpha Under Strip", "Alpha Under Strip", nullptr, 2},
    {"ColorStrip",
     "Color Strip",
     "Sequence strip creating an image filled with a single color",
     rna_def_solid_color,
     0},
    {"CrossStrip", "Crossfade Strip", "Crossfade Strip", nullptr, 2},
    {"GammaCrossStrip", "Gamma Crossfade Strip", "Gamma Crossfade Strip", nullptr, 2},
    {"CompositorStrip", "Compositor Strip", "Compositor Strip", rna_def_compositor_effect, 2},
    {"GlowStrip", "Glow Strip", "Sequence strip creating a glow effect", rna_def_glow, 1},
    {"MulticamStrip",
     "Multicam Select Strip",
     "Sequence strip to perform multicam editing",
     rna_def_multicam,
     0},
    {"MultiplyStrip", "Multiply Strip", "Multiply Strip", nullptr, 2},
    {"SpeedControlStrip",
     "SpeedControl Strip",
     "Sequence strip to control the speed of other strips",
     rna_def_speed_control,
     1},
    {"SubtractStrip", "Subtract Strip", "Subtract Strip", nullptr, 2},
    {"WipeStrip", "Wipe Strip", "Sequence strip creating a wipe transition", rna_def_wipe, 2},
    {"GaussianBlurStrip",
     "Gaussian Blur Strip",
     "Sequence strip creating a gaussian blur",
     rna_def_gaussian_blur,
     1},
    {"TextStrip", "Text Strip", "Sequence strip creating text", rna_def_text, 0},
    {"ColorMixStrip", "Color Mix Strip", "Color Mix Strip", rna_def_color_mix, 2},
    {"", "", "", nullptr, 0},
};

static void rna_def_effects(BlenderRNA *brna)
{
  StructRNA *srna;
  EffectInfo *effect;

  rna_def_compositor_effect_nodes_properties(brna);

  for (effect = def_effects; effect->struct_name[0] != '\0'; effect++) {
    srna = BLR_def_struct(brna, effect->struct_name, "EffectStrip");
    BLR_def_struct_ui_text(srna, effect->ui_name, effect->ui_desc);
    BLR_def_struct_sdna(srna, "Strip");

    rna_def_effect_inputs(srna, effect->inputs);

    if (effect->func) {
      effect->func(srna);
    }
  }
}

static void rna_def_modifier_panel_open_prop(StructRNA *srna, const char *identifier, const int id)
{
  BLD_assert(id >= 0);
  BLD_assert(id < sizeof(StripModifierData::layout_panel_open_flag) * 8);

  PropertyRNA *prop;
  prop = BLR_def_property(srna, identifier, PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NO_DEG_UPDATE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "modifier.layout_panel_open_flag", (int64_t(1) << id));
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, nullptr);
}

static void rna_def_modifier(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem mask_input_type_items[] = {
      {STRIP_MASK_INPUT_STRIP, "STRIP", 0, "Strip", "Use sequencer strip as mask input"},
      {STRIP_MASK_INPUT_ID, "ID", 0, "Mask", "Use mask ID as mask input"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem mask_time_items[] = {
      {STRIP_MASK_TIME_RELATIVE,
       "RELATIVE",
       0,
       "Relative",
       "Mask animation is offset to start of strip"},
      {STRIP_MASK_TIME_ABSOLUTE,
       "ABSOLUTE",
       0,
       "Absolute",
       "Mask animation is in sync with scene frame"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "StripModifier", nullptr);
  BLR_def_struct_sdna(srna, "StripModifierData");
  BLR_def_struct_ui_text(srna, "Strip Modifier", "Modifier for sequence strip");
  BLR_def_struct_refine_func(srna, "rna_StripModifier_refine");
  BLR_def_struct_path_func(srna, "rna_StripModifier_path");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_StripModifier_name_set");
  BLR_def_property_ui_text(prop, "Name", "");
  BLR_def_struct_name_property(srna, prop);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, nullptr);

  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_enum_items(prop, rna_enum_strip_modifier_type_items);
  BLR_def_property_ui_text(prop, "Type", "");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_SEQUENCE);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, nullptr);

  prop = BLR_def_property(srna, "mute", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", STRIP_MODIFIER_FLAG_MUTE);
  BLR_def_property_ui_text(prop, "Mute", "Mute this modifier");
  BLR_def_property_ui_icon(prop, ICON_HIDE_OFF, -1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "enable", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", STRIP_MODIFIER_FLAG_MUTE);
  BLR_def_property_ui_text(prop, "Render", "Use modifier during render");
  BLR_def_property_ui_icon(prop, ICON_RESTRICT_RENDER_ON, 1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "show_preview", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", STRIP_MODIFIER_FLAG_SHOW_PREVIEW);
  BLR_def_property_ui_text(prop, "Preview", "Display modifier in preview");
  BLR_def_property_ui_icon(prop, ICON_RESTRICT_VIEW_ON, 1);
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "show_expanded", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NO_DEG_UPDATE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "layout_panel_open_flag", UI_PANEL_DATA_EXPAND_ROOT);
  BLR_def_property_ui_text(prop, "Expanded", "Mute expanded settings for the modifier");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, nullptr);

  prop = BLR_def_property(srna, "input_mask_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "mask_input_type");
  BLR_def_property_enum_items(prop, mask_input_type_items);
  BLR_def_property_ui_text(prop, "Type", "Type of input data used for mask");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "mask_time", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "mask_time");
  BLR_def_property_enum_items(prop, mask_time_items);
  BLR_def_property_ui_text(prop, "Mask Time", "Time to use for the Mask animation");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "input_mask_strip", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "mask_strip");
  BLR_def_property_pointer_funcs(
      prop, nullptr, "rna_StripModifier_strip_set", nullptr, "rna_StripModifier_otherStrip_poll");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Mask Strip", "Strip used as mask input for the modifier");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "input_mask_id", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "mask_id");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Mask", "Mask ID used as mask input for the modifier");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "is_active", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", STRIP_MODIFIER_FLAG_ACTIVE);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_StripModifier_is_active_set");
  BLR_def_property_flag(prop, PROP_NO_DEG_UPDATE);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Is Active", "This modifier is active");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");
}

static void rna_def_colorbalance_modifier(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ColorBalanceModifier", "StripModifier");
  BLR_def_struct_ui_icon(srna, ICON_MOD_COLOR_BALANCE);
  BLR_def_struct_sdna(srna, "ColorBalanceModifierData");
  BLR_def_struct_ui_text(
      srna, "ColorBalanceModifier", "Color balance modifier for sequence strip");

  prop = BLR_def_property(srna, "color_balance", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "StripColorBalanceData");

  prop = BLR_def_property(srna, "color_multiply", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "color_multiply");
  BLR_def_property_range(prop, 0.0f, 20.0f);
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_ui_text(prop, "Multiply Colors", "Multiply the intensity of each pixel");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  rna_def_modifier_panel_open_prop(srna, "open_mask_input_panel", 1);
}

static void rna_def_whitebalance_modifier(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "WhiteBalanceModifier", "StripModifier");
  BLR_def_struct_sdna(srna, "WhiteBalanceModifierData");
  BLR_def_struct_ui_icon(srna, ICON_MOD_WHITE_BALANCE);
  BLR_def_struct_ui_text(
      srna, "WhiteBalanceModifier", "White balance modifier for sequence strip");

  prop = BLR_def_property(srna, "white_value", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_float_sdna(prop, nullptr, "white_value");
  BLR_def_property_ui_text(prop, "White Value", "This color defines white in the strip");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  rna_def_modifier_panel_open_prop(srna, "open_mask_input_panel", 1);
}

static void rna_def_curves_modifier(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "CurvesModifier", "StripModifier");
  BLR_def_struct_sdna(srna, "CurvesModifierData");
  BLR_def_struct_ui_icon(srna, ICON_MOD_CURVES);
  BLR_def_struct_ui_text(srna, "CurvesModifier", "RGB curves modifier for sequence strip");

  prop = BLR_def_property(srna, "curve_mapping", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "curve_mapping");
  BLR_def_property_struct_type(prop, "CurveMapping");
  BLR_def_property_ui_text(prop, "Curve Mapping", "");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  rna_def_modifier_panel_open_prop(srna, "open_mask_input_panel", 1);
}

static void rna_def_hue_modifier(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "HueCorrectModifier", "StripModifier");
  BLR_def_struct_sdna(srna, "HueCorrectModifierData");
  BLR_def_struct_ui_icon(srna, ICON_MOD_HUE_CORRECT);
  BLR_def_struct_ui_text(srna, "HueCorrectModifier", "Hue correction modifier for sequence strip");

  prop = BLR_def_property(srna, "curve_mapping", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "curve_mapping");
  BLR_def_property_struct_type(prop, "CurveMapping");
  BLR_def_property_ui_text(prop, "Curve Mapping", "");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  rna_def_modifier_panel_open_prop(srna, "open_mask_input_panel", 1);
}

static void rna_def_mask_modifier(BlenderRNA *brna)
{
  StructRNA *srna;
  srna = BLR_def_struct(brna, "MaskStripModifier", "StripModifier");
  BLR_def_struct_ui_icon(srna, ICON_MOD_MASK);
  BLR_def_struct_ui_text(srna, "Mask Modifier", "Mask modifier for sequence strip");

  /* Mask properties are part of #rna_def_modifier. */
}

static void rna_def_brightcontrast_modifier(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "BrightContrastModifier", "StripModifier");
  BLR_def_struct_ui_icon(srna, ICON_MOD_BRIGHTNESS_CONTRAST);
  BLR_def_struct_sdna(srna, "BrightContrastModifierData");
  BLR_def_struct_ui_text(
      srna, "BrightContrastModifier", "Bright/contrast modifier data for sequence strip");

  prop = BLR_def_property(srna, "bright", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "bright");
  BLR_def_property_range(prop, -FLT_MAX, FLT_MAX);
  BLR_def_property_ui_text(prop, "Brightness", "Adjust the luminosity of the colors");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "contrast", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "contrast");
  BLR_def_property_range(prop, -100.0f, 100.0f);
  BLR_def_property_ui_text(prop, "Contrast", "Adjust the difference in luminosity between pixels");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  rna_def_modifier_panel_open_prop(srna, "open_mask_input_panel", 1);
}

static void rna_def_tonemap_modifier(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem type_items[] = {
      {SEQ_TONEMAP_RD_PHOTORECEPTOR, "RD_PHOTORECEPTOR", 0, "R/D Photoreceptor", ""},
      {SEQ_TONEMAP_RH_SIMPLE, "RH_SIMPLE", 0, "Rh Simple", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "SequencerTonemapModifierData", "StripModifier");
  BLR_def_struct_sdna(srna, "SequencerTonemapModifierData");
  BLR_def_struct_ui_icon(srna, ICON_MOD_TONEMAP);
  BLR_def_struct_ui_text(srna, "SequencerTonemapModifierData", "Tone mapping modifier");

  prop = BLR_def_property(srna, "tonemap_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "type");
  BLR_def_property_enum_items(prop, type_items);
  BLR_def_property_ui_text(prop, "Tonemap Type", "Tone mapping algorithm");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "key", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Key", "The value the average luminance is mapped to");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "offset", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.001f, 10.0f);
  BLR_def_property_ui_text(
      prop,
      "Offset",
      "Normally always 1, but can be used as an extra control to alter the brightness curve");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "gamma", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.001f, 3.0f);
  BLR_def_property_ui_text(prop, "Gamma", "If not used, set to 1");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "intensity", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, -8.0f, 8.0f);
  BLR_def_property_ui_text(
      prop, "Intensity", "If less than zero, darkens image; otherwise, makes it brighter");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "contrast", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Contrast", "Set to 0 to use estimate from input image");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "adaptation", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Adaptation", "If 0, global; if 1, based on pixel intensity");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  prop = BLR_def_property(srna, "correction", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(
      prop, "Color Correction", "If 0, same for all channels; if 1, each independent");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");

  rna_def_modifier_panel_open_prop(srna, "open_mask_input_panel", 1);
}

static void rna_def_compositor_modifier_nodes_properties(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "SequencerCompositorModifierProperties", nullptr);
  BLR_def_struct_ui_text(srna, "Sequencer Compositor Modifier Properties", "");
  BLR_def_struct_refine_func(srna, "rna_SequencerCompositorModifierProperties_refine");
  BLR_def_struct_system_idprops_func(srna, "rna_SequencerCompositorModifier_idprops");
  BLR_def_struct_path_func(srna, "rna_SequencerCompositorModifierProperties_path");

  srna = BLR_def_struct(brna, "SequencerCompositorModifierPropertiesEmpty", nullptr);
  BLR_def_struct_ui_text(srna, "Sequencer Compositor Modifier Empty Properties", "");
  BLR_def_struct_system_idprops_func(srna, "rna_SequencerCompositorModifier_idprops");
  BLR_def_struct_path_func(srna, "rna_SequencerCompositorModifierProperties_path");
}

static void rna_def_compositor_modifier(BlenderRNA *brna)
{
  PropertyRNA *prop;

  rna_def_compositor_modifier_nodes_properties(brna);

  StructRNA *srna = BLR_def_struct(brna, "SequencerCompositorModifierData", "StripModifier");
  BLR_def_struct_sdna(srna, "SequencerCompositorModifierData");
  BLR_def_struct_ui_icon(srna, ICON_NODE_COMPOSITING);
  BLR_def_struct_ui_text(srna, "SequencerCompositorModifierData", "Compositor Modifier");

  prop = BLR_def_property(srna, "node_group", PROP_POINTER, PROP_NONE);
  BLR_def_property_ui_text(prop, "Node Group", "Node group that controls what this modifier does");
  BLR_def_property_pointer_funcs(
      prop, nullptr, nullptr, nullptr, "rna_Compositor_node_group_poll");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_CompositorModifier_node_group_update");

  prop = BLR_def_property(srna, "show_group_selector", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(
      prop, nullptr, "flag", SEQ_COMP_MOD_HIDE_DATABLOCK_SELECTOR);
  BLR_def_property_ui_text(prop, "Show Node Group", "");
  BLR_def_property_flag(prop, PROP_NO_DEG_UPDATE);
  BLR_def_property_update(prop, NC_OBJECT | ND_MODIFIER, nullptr);

  rna_def_modifier_panel_open_prop(srna, "open_mask_input_panel", 1);

  prop = BLR_def_property(srna, "properties", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "SequencerCompositorModifierProperties");
  BLR_def_property_ui_text(prop, "Properties", "");
  BLR_def_property_pointer_funcs(
      prop, "rna_SequencerCompositorModifierProperties_get", nullptr, nullptr, nullptr);
}

static void rna_def_modifiers(BlenderRNA *brna)
{
  rna_def_modifier(brna);

  rna_def_colorbalance_modifier(brna);
  rna_def_curves_modifier(brna);
  rna_def_hue_modifier(brna);
  rna_def_mask_modifier(brna);
  rna_def_brightcontrast_modifier(brna);
  rna_def_whitebalance_modifier(brna);
  rna_def_tonemap_modifier(brna);
  rna_def_compositor_modifier(brna);
}

static void rna_def_graphical_sound_equalizer(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* Define Sound EQ */
  srna = BLR_def_struct(brna, "EQCurveMappingData", nullptr);
  BLR_def_struct_sdna(srna, "EQCurveMappingData");
  BLR_def_struct_ui_text(srna, "EQCurveMappingData", "EQCurveMappingData");

  prop = BLR_def_property(srna, "curve_mapping", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "curve_mapping");
  BLR_def_property_struct_type(prop, "CurveMapping");
  BLR_def_property_ui_text(prop, "Curve Mapping", "");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_EQCurveMapping_update");
}

static void rna_def_sound_equalizer_modifier(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  FunctionRNA *func;
  PropertyRNA *parm;

  srna = BLR_def_struct(brna, "SoundEqualizerModifier", "StripModifier");
  BLR_def_struct_sdna(srna, "SoundEqualizerModifierData");
  BLR_def_struct_ui_text(srna, "SoundEqualizerModifier", "Equalize audio");
  /* Sound Equalizers. */
  prop = BLR_def_property(srna, "graphics", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "EQCurveMappingData");
  BLR_def_property_ui_text(
      prop, "Graphical definition equalization", "Graphical definition equalization");

  /* Add band. */
  func = BLR_def_function(srna, "new_graphic", "rna_Strip_SoundEqualizer_Curve_add");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func, "Add a new EQ band");

  parm = BLR_def_float(func,
                       "min_freq",
                       SOUND_EQUALIZER_DEFAULT_MIN_FREQ,
                       0.0,
                       SOUND_EQUALIZER_DEFAULT_MAX_FREQ, /* Hard min and max */
                       "Minimum Frequency",
                       "Minimum Frequency",
                       0.0,
                       SOUND_EQUALIZER_DEFAULT_MAX_FREQ); /* Soft min and max */
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_float(func,
                       "max_freq",
                       SOUND_EQUALIZER_DEFAULT_MAX_FREQ,
                       0.0,
                       SOUND_EQUALIZER_DEFAULT_MAX_FREQ, /* Hard min and max */
                       "Maximum Frequency",
                       "Maximum Frequency",
                       0.0,
                       SOUND_EQUALIZER_DEFAULT_MAX_FREQ); /* Soft min and max */
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  /* return type */
  parm = BLR_def_pointer(func,
                         "graphic_eqs",
                         "EQCurveMappingData",
                         "",
                         "Newly created graphical Equalizer definition");
  BLR_def_function_return(func, parm);

  /* clear all modifiers */
  func = BLR_def_function(srna, "clear_soundeqs", "rna_Strip_SoundEqualizer_Curve_clear");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func,
                                  "Remove all graphical equalizers from the Equalizer modifier");

  rna_def_graphical_sound_equalizer(brna);
}

static void rna_def_pitch_modifier(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  srna = BLR_def_struct(brna, "PitchModifier", "StripModifier");
  BLR_def_struct_sdna(srna, "PitchModifierData");
  BLR_def_struct_ui_text(srna, "PitchModifier", "Shift Audio Pitch");

  prop = BLR_def_property(srna, "mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "mode");
  BLR_def_property_enum_items(prop, rna_enum_pitch_mode_items);
  BLR_def_property_ui_text(prop, "Mode", "Mode of the pitch shift");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_Pitch_mode_update");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);

  prop = BLR_def_property(srna, "semitones", PROP_INT, PROP_FACTOR);
  BLR_def_property_int_sdna(prop, nullptr, "semitones");
  BLR_def_property_range(prop, -12, 12);
  BLR_def_property_ui_text(prop, "Semitones", "Number of semitones to shift the pitch.");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_Pitch_semitones_update");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);

  prop = BLR_def_property(srna, "cents", PROP_INT, PROP_FACTOR);
  BLR_def_property_int_sdna(prop, nullptr, "cents");
  BLR_def_property_range(prop, -100, 100);
  BLR_def_property_ui_text(prop, "Cents", "A cent is one one-hundredth of a semi-tone.");
  BLR_def_property_update(
      prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_Pitch_semitones_update");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);

  prop = BLR_def_property(srna, "ratio", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "ratio");
  BLR_def_property_range(prop, 0.5, 2);
  BLR_def_property_ui_range(prop, 0.5f, 2.0f, 0.1f, -1);
  BLR_def_property_ui_text(prop, "Ratio", "Factor by which the audio pitch is scaled.");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);

  prop = BLR_def_property(srna, "preserve_formant", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "preserve_formant", 0);
  BLR_def_property_ui_text(prop,
                           "Preserve Vocal Formants",
                           "Whether to preserve the vocal formants when shifting the pitch.");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);

  prop = BLR_def_property(srna, "quality", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "quality");
  BLR_def_property_enum_items(prop, rna_enum_pitch_quality_items);
  BLR_def_property_ui_text(prop, "Quality", "Quality of the pitch shifting");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
}

static void rna_def_echo_modifier(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "EchoModifier", "StripModifier");
  BLR_def_struct_sdna(srna, "EchoModifierData");
  BLR_def_struct_ui_text(srna, "EchoModifier", "Tooltip");

  prop = BLR_def_property(srna, "delay", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "delay");
  BLR_def_property_range(prop, 0.05, 5.0);
  BLR_def_property_ui_range(prop, 0.05f, 5.0f, 0.2f, -1);
  BLR_def_property_ui_text(prop, "Delay", "The delay of the effect in seconds");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);

  prop = BLR_def_property(srna, "feedback", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "feedback");
  BLR_def_property_range(prop, 0, 1.0);
  BLR_def_property_ui_range(prop, 0.0, 1.0f, 0.1f, 2);
  BLR_def_property_ui_text(prop, "Feedback", "The feedback of the effect");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);

  prop = BLR_def_property(srna, "mix", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "mix");
  BLR_def_property_range(prop, 0, 1.0);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 0.1f, 2);
  BLR_def_property_ui_text(prop, "Mix", "The wet/dry mix of the effect");
  BLR_def_property_update(prop, NC_SCENE | ND_SEQUENCER, "rna_StripModifier_update");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
}

static void rna_def_sound_modifiers(BlenderRNA *brna)
{
  rna_def_sound_equalizer_modifier(brna);
  rna_def_pitch_modifier(brna);
  rna_def_echo_modifier(brna);
}

void BLR_def_sequencer(BlenderRNA *brna)
{
  rna_def_color_balance(brna);

  rna_def_strip_element(brna);
  rna_def_retiming_key(brna);
  rna_def_strip_proxy(brna);
  rna_def_strip_color_balance(brna);
  rna_def_strip_crop(brna);
  rna_def_strip_transform(brna);

  rna_def_strip(brna);
  rna_def_editor(brna);
  rna_def_channel(brna);

  rna_def_image(brna);
  rna_def_meta(brna);
  rna_def_scene(brna);
  rna_def_movie(brna);
  rna_def_movieclip(brna);
  rna_def_mask(brna);
  rna_def_sound(brna);
  rna_def_effect(brna);
  rna_def_effects(brna);
  rna_def_modifiers(brna);
  rna_def_sound_modifiers(brna);

  BLR_api_strip_retiming_keys(brna);
}

}  // namespace blinder

#endif
