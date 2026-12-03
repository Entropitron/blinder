/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edanimation
 *
 * Link stubs for the animation editor. The editor implementation was removed.
 * Keyframe insert and driver add/remove live next to animrig.
 */

#include "DNA_action_types.h"
#include "DNA_anim_types.h"
#include "DNA_cachefile_types.h"
#include "DNA_gpencil_legacy_types.h"
#include "DNA_mask_types.h"
#include "DNA_object_types.h"
#include "DNA_scene_types.h"
#include "DNA_sequence_types.h"

#include "BKE_context.hh"

#include "BLI_span.hh"
#include "BLI_vector.hh"

#include "DEG_depsgraph.hh"

#include "BKE_main.hh"

#include "DNA_layer_types.h"
#include "DNA_windowmanager_types.h"
#include "DNA_screen_types.h"

#include "BLI_listbase.hh"

#include "ED_anim_api.hh"
#include "ED_keyframes_draw.hh"
#include "ED_keyframes_edit.hh"
#include "ED_keyframes_keylist.hh"
#include "ED_keyframing.hh"
#include "ED_markers.hh"
#include "ED_time_scrub_ui.hh"

#pragma GCC diagnostic ignored "-Wunused-parameter"

namespace blender {
void ANIM_anim_channels_select_set(bAnimContext *ac, eAnimChannels_SetFlag sel) {
}

bool ANIM_animdata_context_getdata(bAnimContext *ac) {
  return false;
}

size_t ANIM_animdata_filter(bAnimContext *ac,
                            ListBaseT<bAnimListElem> *anim_data,
                            const eAnimFilter_Flags filter_mode,
                            void *data,
                            const eAnimCont_Types datatype) {
  return 0;
}

void ANIM_animdata_freelist(ListBaseT<bAnimListElem> *anim_data) {
}

bool ANIM_animdata_get_context(const bContext *C, bAnimContext *ac) {
  return false;
}

bAction *ANIM_channel_action_get(const bAnimListElem *ale) {
  return nullptr;
}

short ANIM_channel_setting_get(bAnimContext *ac, bAnimListElem *ale, eAnimChannel_Settings setting) {
  return 0;
}

void ANIM_copy_as_driver(ID *target_id, const char *target_path, const char *var_name) {
}

void ANIM_deselect_keys_in_animation_editors(bContext *C) {
}

bool ANIM_driver_can_paste() {
  return false;
}

void ANIM_driver_vars_copybuf_free() {
}

void ANIM_drivers_copybuf_free() {
}

void ANIM_editkeyframes_refresh(bAnimContext *ac) {
}

void ANIM_fcurves_copybuf_free() {
}

void ANIM_fmodifiers_copybuf_free() {
}

void ANIM_frame_channel_y_extents(bContext *C, bAnimContext *ac) {
}

short ANIM_get_normalization_flags(SpaceLink *space_link) {
  return 0;
}

void ANIM_id_update(Main *bmain, ID *id) {
}

void ANIM_list_elem_update(Main *bmain, Scene *scene, bAnimListElem *ale) {
}

bool ANIM_nla_mapping_allowed(const bAnimListElem *ale) {
  return false;
}

void ANIM_nla_mapping_apply_if_needed_fcurve(bAnimListElem *ale,
                                             FCurve *fcu,
                                             const bool restore,
                                             const bool only_keys) {
}

void ANIM_set_active_channel(bAnimContext *ac,
                             void *data,
                             eAnimCont_Types datatype,
                             eAnimFilter_Flags filter,
                             void *channel_data,
                             eAnim_ChannelType channel_type) {
}

void ANIM_sync_animchannels_to_data(const bContext *C) {
}

float ANIM_unit_mapping_get_factor(Scene *scene, ID *id, FCurve *fcu, short flag, float *r_offset) {
  if (r_offset) {
    *r_offset = 0.0f;
  }
  return 1.0f;
}

ListBaseT<TimeMarker> *ED_context_get_markers(const bContext *C) {
  return ED_scene_markers_get(C, CTX_data_scene(C));
}

AnimKeylist *ED_keylist_create() {
  return nullptr;
}

const ActKeyColumn *ED_keylist_find_exact(const AnimKeylist *keylist, const float cfra) {
  return nullptr;
}

const ActKeyColumn *ED_keylist_find_next(const AnimKeylist *keylist, const float cfra) {
  return nullptr;
}

const ActKeyColumn *ED_keylist_find_prev(const AnimKeylist *keylist, const float cfra) {
  return nullptr;
}

void ED_keylist_free(AnimKeylist *keylist) {
}

bool ED_keylist_is_empty(const AnimKeylist * /*keylist*/) {
  return true;
}

const ListBaseT<ActKeyColumn> *ED_keylist_listbase(const AnimKeylist *keylist) {
  return nullptr;
}

void ED_keylist_prepare_for_direct_access(AnimKeylist *keylist) {
}

void ED_keymap_anim(wmKeyConfig *keyconf) {
}

void ED_keymap_animchannels(wmKeyConfig *keyconf) {
}

void ED_keymap_marker(wmKeyConfig *keyconf) {
}

int ED_markers_find_nearest_marker_time(ListBaseT<TimeMarker> *markers, float x) {
  return 0;
}

ID *ED_markers_get_owner_id(const bContext *C, Scene *scene) {
  return scene ? &scene->id : nullptr;
}

void ED_markers_make_cfra_list(ListBaseT<TimeMarker> *markers,
                               ListBaseT<CfraElem> *lb,
                               const bool only_selected) {
}

int ED_markers_post_apply_transform(
    ListBaseT<TimeMarker> *markers, Scene *scene, int mode, float value, char side) {
  return 0;
}

bool ED_markers_region_visible(const ScrArea *area, const ARegion *region) {
  return false;
}

void ED_operatortypes_anim() {
}

void ED_operatortypes_animchannels() {
}

void ED_operatortypes_marker() {
}

ListBaseT<TimeMarker> *ED_scene_markers_get(const bContext *C, Scene *scene) {
  return scene ? &scene->markers : nullptr;
}

ListBaseT<TimeMarker> *ED_scene_markers_get_from_area(const Main &bmain,
                                                      Scene *scene,
                                                      ViewLayer *view_layer,
                                                      const ScrArea *area) {
  return scene ? &scene->markers : nullptr;
}

void animviz_build_motionpath_targets(Object *ob, Vector<MPathTarget> &r_targets) {
}

void animviz_calc_motionpaths(Depsgraph *depsgraph,
                              Scene *scene,
                              MutableSpan<MPathTarget> targets,
                              const int modified_frame) {
}

void animviz_clear_motionpath_preview(Span<MPathTarget> targets) {
}

Depsgraph *animviz_depsgraph_build(Main *bmain,
                                   Scene *scene,
                                   ViewLayer *view_layer,
                                   const Span<MPathTarget> targets) {
  return nullptr;
}

void animviz_motionpath_compute_range(Object *ob, Scene *scene) {
}

void animviz_update_motionpath_preview(Depsgraph &depsgraph, Span<MPathTarget> targets) {
}

void draw_keyframe_shape(const float x,
                         const float y,
                         float size,
                         const bool sel,
                         const eBezTriple_KeyframeType key_type,
                         const eKeyframeShapeDrawOpts mode,
                         const float alpha,
                         const KeyframeShaderBindings *sh_bindings,
                         const short handle_type,
                         const short extreme_type) {
}

void fcurve_to_keylist(AnimData *adt,
                       FCurve *fcu,
                       AnimKeylist *keylist,
                       const int saction_flag,
                       float2 range,
                       const bool use_nla_remapping) {
}

void grease_pencil_data_block_to_keylist(AnimData *adt,
                                         const GreasePencil *grease_pencil,
                                         AnimKeylist *keylist,
                                         const int saction_flag,
                                         const bool active_layer_only) {
}

bool keyframe_region_circle_test(const KeyframeEdit_CircleData *data_circle, const float xy[2]) {
  return false;
}

bool keyframe_region_lasso_test(const KeyframeEdit_LassoData *data_lasso, const float xy[2]) {
  return false;
}

void mask_to_keylist(bDopeSheet * /*ads*/, MaskLayer *masklay, AnimKeylist *keylist) {
}

void ob_to_keylist(
    bDopeSheet *ads, Object *ob, AnimKeylist *keylist, const int saction_flag, float2 range) {
}

void scene_to_keylist(
    bDopeSheet *ads, Scene *sce, AnimKeylist *keylist, const int saction_flag, float2 range) {
}

void summary_to_keylist(bAnimContext *ac,
                        AnimKeylist *keylist,
                        const int saction_flag,
                        float2 range) {
}

}  // namespace blender
