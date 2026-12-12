/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

/* Allow using deprecated functionality for .blend file I/O. */
#define BLD_DEPRECATED_ALLOW

#include <cstddef>
#include <cstdio>
#include <cstring>
#include <optional>

#include "MEM_guardedalloc.h"

#include "BLD_anim_types.h"
#include "BLD_brush_types.h"
#include "BLD_collection_types.h"
#include "BLD_curveprofile_types.h"
#include "BLD_gpencil_legacy_types.h"
#include "BLD_lightprobe_types.h"
#include "BLD_linestyle_types.h"
#include "BLD_mask_types.h"
#include "BLD_material_types.h"
#include "BLD_mesh_types.h"
#include "BLD_node_types.h"
#include "BLD_object_types.h"
#include "BLD_rigidbody_types.h"
#include "BLD_scene_types.h"
#include "BLD_screen_types.h"
#include "BLD_sequence_types.h"
#include "BLD_sound_types.h"
#include "BLD_space_types.h"
#include "BLD_text_types.h"
#include "BLD_userdef_types.h"
#include "BLD_vfont_types.h"
#include "BLD_view3d_types.h"
#include "BLD_windowmanager_types.h"
#include "BLD_world_types.h"

#include "BLD_function_ref.hh"
#include "BLD_listbase.hh"
#include "BLD_math_base_c.hh"
#include "BLD_math_rotation_c.hh"
#include "BLD_path_utils.hh"
#include "BLD_string_utf8.hh"
#include "BLD_string_utils.hh"
#include "BLD_threads.hh"
#include "BLD_utildefines.hh"

#include "BLO_readfile.hh"

#include "BLDT_translation.hh"

#include "BLK_action.hh"
#include "BLK_anim_data.hh"
#include "BLK_animsys.hh"
#include "BLK_bpath.hh"
#include "BLK_callbacks.hh"
#include "BLK_collection.hh"
#include "BLK_colortools.hh"
#include "BLK_curveprofile.h"
#include "BLK_duplilist.hh"
#include "BLK_editmesh.hh"
#include "BLK_effect.h"
#include "BLK_fcurve.hh"
#include "BLK_idprop.hh"
#include "BLK_idtype.hh"
#include "BLK_image.hh"
#include "BLK_image_format.hh"
#include "BLK_layer.hh"
#include "BLK_lib_id.hh"
#include "BLK_lib_query.hh"
#include "BLK_lib_remap.hh"
#include "BLK_main.hh"
#include "BLK_mesh_types.hh"
#include "BLK_node_legacy_types.hh"
#include "BLK_node_runtime.hh"
#include "BLK_paint.hh"
#include "BLK_paint_types.hh"
#include "BLK_pointcache.h"
#include "BLK_preview_image.hh"
#include "BLK_rigidbody.h"
#include "BLK_scene.hh"
#include "BLK_scene_runtime.hh"
#include "BLK_screen.hh"
#include "BLK_sound.hh"
#include "BLK_unit.hh"
#include "BLK_workspace.hh"

#include "ANIM_action.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"
#include "DEG_depsgraph_debug.hh"
#include "DEG_depsgraph_query.hh"

#include "NOD_eval_log.hh"

#include "RE_engine.h"

#include "BLR_access.hh"

#ifdef WITH_SEQUENCER
#  include "SEQ_iterator.hh"
#  include "SEQ_sequencer.hh"
#endif

#include "BLO_read_write.hh"

#include "IMB_colormanagement.hh"
#include "IMB_imbuf.hh"

#include "DRW_engine.hh"

#include "bmesh.hh"
#include "versioning_common.hh"

namespace blinder {

/* -------------------------------------------------------------------- */
/** \name Scene Data-Block
 * \{ */

using bke::CompositorRuntime;
using bke::SceneRuntime;
using bke::SequencerRuntime;

CompositorRuntime::~CompositorRuntime()
{
  if (preview_depsgraph) {
    DEG_graph_free(preview_depsgraph);
  }
}

SequencerRuntime::~SequencerRuntime()
{
  DEG_graph_free(depsgraph);
}

CurveMapping *BLK_sculpt_default_cavity_curve()

{
  CurveMapping *cumap = BLK_curvemapping_add(1, 0, 0, 1, 1);

  cumap->flag &= ~CUMA_EXTEND_EXTRAPOLATE;
  cumap->preset = CURVE_PRESET_LINE;

  BLK_curvemap_reset(cumap->cm, &cumap->clipr, cumap->preset, CurveMapSlopeType::Positive);
  BLK_curvemapping_changed(cumap, false);
  BLK_curvemapping_init(cumap);

  return cumap;
}

CurveMapping *BLK_paint_default_curve()
{
  CurveMapping *cumap = BLK_curvemapping_add(1, 0, 0, 1, 1);
  BLK_curvemap_reset(cumap->cm, &cumap->clipr, CURVE_PRESET_LINE, CurveMapSlopeType::Positive);
  BLK_curvemapping_init(cumap);

  return cumap;
}

CurveMapping *BLK_paint_default_curve_inverted()
{
  CurveMapping *cumap = BLK_curvemapping_add(1, 0, 0, 1, 1);
  BLK_curvemap_reset(cumap->cm, &cumap->clipr, CURVE_PRESET_LINE, CurveMapSlopeType::Negative);
  BLK_curvemapping_init(cumap);

  return cumap;
}

static void scene_init_data(ID *id)
{
  Scene *scene = id_cast<Scene *>(id);
  const char *colorspace_name;
  SceneRenderView *srv;
  CurveMapping *mblur_shutter_curve;

  INIT_DEFAULT_STRUCT_AFTER(scene, id);

  STRNCPY(scene->r.bake.filepath, U.renderdir);

  mblur_shutter_curve = &scene->r.mblur_shutter_curve;
  BLK_curvemapping_set_defaults(mblur_shutter_curve, 1, 0.0f, 0.0f, 1.0f, 1.0f, HD_AUTO);
  BLK_curvemapping_init(mblur_shutter_curve);
  BLK_curvemap_reset(mblur_shutter_curve->cm,
                     &mblur_shutter_curve->clipr,
                     CURVE_PRESET_MAX,
                     CurveMapSlopeType::PositiveNegative);

  scene->toolsettings = MEM_new<ToolSettings>(__func__);
  /* Unlike other Paint structs, the `ImagePaintSettings` is default allocated, so it needs to be
   * explicitly initialized when a new scene is created to ensure runtime data is in a consistent
   * state. */
  BLK_paint_init(nullptr, scene, PaintMode::Texture2D, false);

  scene->toolsettings->autokey_mode = U.autokey_mode;

  scene->toolsettings->unified_paint_settings.curve_rand_hue = BLK_paint_default_curve();
  scene->toolsettings->unified_paint_settings.curve_rand_saturation = BLK_paint_default_curve();
  scene->toolsettings->unified_paint_settings.curve_rand_value = BLK_paint_default_curve();

  /* Grease pencil multi-frame falloff curve. */
  scene->toolsettings->gp_sculpt.cur_falloff = BLK_curvemapping_add(1, 0.0f, 0.0f, 1.0f, 1.0f);
  CurveMapping *gp_falloff_curve = scene->toolsettings->gp_sculpt.cur_falloff;
  BLK_curvemapping_init(gp_falloff_curve);
  BLK_curvemap_reset(gp_falloff_curve->cm,
                     &gp_falloff_curve->clipr,
                     CURVE_PRESET_GAUSS,
                     CurveMapSlopeType::Positive);

  scene->toolsettings->gp_sculpt.cur_primitive = BLK_curvemapping_add(1, 0.0f, 0.0f, 1.0f, 1.0f);
  CurveMapping *gp_primitive_curve = scene->toolsettings->gp_sculpt.cur_primitive;
  BLK_curvemapping_init(gp_primitive_curve);
  BLK_curvemap_reset(gp_primitive_curve->cm,
                     &gp_primitive_curve->clipr,
                     CURVE_PRESET_BELL,
                     CurveMapSlopeType::Positive);

  scene->unit.system = USER_UNIT_METRIC;
  scene->unit.scale_length = 1.0f;
  scene->unit.length_unit = uchar(BLK_unit_base_of_type_get(USER_UNIT_METRIC, B_UNIT_LENGTH));
  scene->unit.mass_unit = uchar(BLK_unit_base_of_type_get(USER_UNIT_METRIC, B_UNIT_MASS));
  scene->unit.time_unit = uchar(BLK_unit_base_of_type_get(USER_UNIT_METRIC, B_UNIT_TIME));
  scene->unit.temperature_unit = uchar(
      BLK_unit_base_of_type_get(USER_UNIT_METRIC, B_UNIT_TEMPERATURE));

  {
    ParticleEditSettings *pset;
    pset = &scene->toolsettings->particle;
    for (size_t i = 1; i < ARRAY_SIZE(pset->brush); i++) {
      pset->brush[i] = pset->brush[0];
    }
    pset->brush[PE_BRUSH_CUT].strength = 1.0f;
  }

  /* EEVEE is the upstream default. Headless builds do not register it, so a new
   * scene uses Cycles instead of a name that cannot render. */
  if (RE_engines_is_registered(RE_engine_id_BLENDER_EEVEE)) {
    STRNCPY_UTF8(scene->r.engine, RE_engine_id_BLENDER_EEVEE);
  }
  else if (RE_engines_is_registered(RE_engine_id_CYCLES)) {
    STRNCPY_UTF8(scene->r.engine, RE_engine_id_CYCLES);
  }
  else {
    STRNCPY_UTF8(scene->r.engine, RE_engine_id_BLENDER_EEVEE);
  }

  STRNCPY(scene->r.pic, U.renderdir);

  /* NOTE: in header_info.c the scene copy happens...,
   * if you add more to renderdata it has to be checked there. */

  /* multiview - stereo */
  BLK_scene_add_render_view(scene, STEREO_LEFT_NAME);
  srv = scene->r.views.first();
  STRNCPY(srv->suffix, STEREO_LEFT_SUFFIX);

  BLK_scene_add_render_view(scene, STEREO_RIGHT_NAME);
  srv = scene->r.views.last();
  STRNCPY(srv->suffix, STEREO_RIGHT_SUFFIX);

  /* color management */
  colorspace_name = IMB_colormanagement_role_colorspace_name_get(COLOR_ROLE_DEFAULT_SEQUENCER);

  BLK_color_managed_display_settings_init(&scene->display_settings);
  BLK_color_managed_view_settings_init(&scene->view_settings, &scene->display_settings, "AgX");
  IMB_colormanagement_colorspace_settings_set(&scene->sequencer_colorspace_settings,
                                              colorspace_name);

  BLK_image_format_init(&scene->r.im_format);
  BLK_image_format_init(&scene->r.bake.im_format);

  /* Curve Profile */
  scene->toolsettings->custom_bevel_profile_preset = BLK_curveprofile_add(PROF_PRESET_LINE);

  /* Sequencer */
#ifdef WITH_SEQUENCER
  scene->toolsettings->sequencer_tool_settings = seq::tool_settings_init();
#else
  scene->toolsettings->sequencer_tool_settings = nullptr;
#endif

  for (size_t i = 0; i < ARRAY_SIZE(scene->orientation_slots); i++) {
    scene->orientation_slots[i].index_custom = -1;
  }

  /* Master Collection */
  scene->master_collection = BLK_collection_master_add(scene);

  BLK_view_layer_add(nullptr, scene, DATA_("ViewLayer"), nullptr, VIEWLAYER_ADD_NEW);

  scene->runtime = MEM_new<SceneRuntime>(__func__);
}

static void scene_copy_data(Main *bmain,
                            std::optional<Library *> owner_library,
                            ID *id_dst,
                            const ID *id_src,
                            const int flag)
{
  Scene *scene_dst = id_cast<Scene *>(id_dst);
  const Scene *scene_src = id_cast<const Scene *>(id_src);
  /* Never handle user-count here for own sub-data. */
  const int flag_subdata = flag | LIB_ID_CREATE_NO_USER_REFCOUNT;
  /* Always need allocation of the embedded ID data. */
  const int flag_embedded_id_data = flag_subdata & ~LIB_ID_CREATE_NO_ALLOCATE;

  scene_dst->ed = nullptr;
  scene_dst->depsgraph_hash = nullptr;
  scene_dst->fps_info = nullptr;

  /* Master Collection */
  if (scene_src->master_collection) {
    BLK_id_copy_in_lib(bmain,
                       owner_library,
                       &scene_src->master_collection->id,
                       &scene_dst->id,
                       reinterpret_cast<ID **>(&scene_dst->master_collection),
                       flag_embedded_id_data);
  }

  /* View Layers */
  if (bmain) {
    for (ViewLayer &view_layer : scene_src->view_layers) {
      BLK_view_layer_synced_ensure(*bmain, scene_src, &view_layer);
    }
  }
  BLD_duplicatelist(&scene_dst->view_layers, &scene_src->view_layers);
  for (ViewLayer *view_layer_src = scene_src->view_layers.first(),
                 *view_layer_dst = scene_dst->view_layers.first();
       view_layer_src;
       view_layer_src = view_layer_src->next, view_layer_dst = view_layer_dst->next)
  {
    BLK_view_layer_copy_data(scene_dst, scene_src, view_layer_dst, view_layer_src, flag_subdata);
  }

  BLK_copy_time_markers(scene_dst->markers, scene_src->markers, flag);

  BLD_duplicatelist(&(scene_dst->transform_spaces), &(scene_src->transform_spaces));
  BLD_duplicatelist(&(scene_dst->r.views), &(scene_src->r.views));
  BLK_keyingsets_copy(&(scene_dst->keyingsets), &(scene_src->keyingsets));

  if (scene_src->rigidbody_world) {
    scene_dst->rigidbody_world = BLK_rigidbody_world_copy(scene_src->rigidbody_world,
                                                          flag_subdata);
  }

  /* copy color management settings */
  BLK_color_managed_display_settings_copy(&scene_dst->display_settings,
                                          &scene_src->display_settings);
  BLK_color_managed_view_settings_copy(&scene_dst->view_settings, &scene_src->view_settings);
  BLK_color_managed_colorspace_settings_copy(&scene_dst->sequencer_colorspace_settings,
                                             &scene_src->sequencer_colorspace_settings);

  BLK_image_format_copy(&scene_dst->r.im_format, &scene_src->r.im_format);
  BLK_image_format_copy(&scene_dst->r.bake.im_format, &scene_src->r.bake.im_format);

  BLK_curvemapping_copy_data(&scene_dst->r.mblur_shutter_curve, &scene_src->r.mblur_shutter_curve);

  /* tool settings */
  scene_dst->toolsettings = BLK_toolsettings_copy(scene_src->toolsettings, flag_subdata);

  if (scene_src->display.shading.prop) {
    scene_dst->display.shading.prop = IDP_CopyProperty(scene_src->display.shading.prop);
  }

  /* sequencer data */
#ifdef WITH_SEQUENCER
  if (scene_src->ed) {
    scene_dst->ed = MEM_new<Editing>(__func__);
    scene_dst->ed->cache_flag = scene_src->ed->cache_flag;
    scene_dst->ed->show_missing_media_flag = scene_src->ed->show_missing_media_flag;
    scene_dst->ed->proxy_storage = scene_src->ed->proxy_storage;
    STRNCPY(scene_dst->ed->proxy_dir, scene_src->ed->proxy_dir);
    seq::seqbase_duplicate_recursive(bmain,
                                     scene_src,
                                     scene_dst,
                                     &scene_dst->ed->seqbase,
                                     &scene_src->ed->seqbase,
                                     /* NOTE: Never use #StripDuplicate::Data here (would generate
                                      * recursive ID duplication not, supported at all here). */
                                     seq::StripDuplicate::All,
                                     flag_subdata);
    BLD_duplicatelist(&scene_dst->ed->channels, &scene_src->ed->channels);
  }
#endif

  if ((flag & LIB_ID_COPY_NO_PREVIEW) == 0) {
    BLK_previewimg_id_copy(&scene_dst->id, &scene_src->id);
  }
  else {
    scene_dst->preview = nullptr;
  }

  BLK_scene_copy_data_eevee(scene_dst, scene_src);

  bke::compositor::copy_effects(*scene_dst, *scene_src, flag_subdata);

  scene_dst->runtime = MEM_new<SceneRuntime>(__func__);
}

#ifndef WITH_SEQUENCER
static void sequencer_editing_free_file_data(Scene *scene);
#endif

static void scene_free_data(ID *id)
{
  Scene *scene = id_cast<Scene *>(id);

  const bool do_id_user = false;
#ifdef WITH_SEQUENCER
  seq::editing_free(scene, do_id_user);
#else
  sequencer_editing_free_file_data(scene);
  (void)do_id_user;
#endif

  BLK_keyingsets_free(&scene->keyingsets);

  BLD_assert_msg(!scene->nodetree && !scene->compositing_node_group,
                 "Pointer should not be valid after blend file reading.");

  if (scene->rigidbody_world) {
    /* Prevent rigidbody freeing code to follow other IDs pointers, this should never be allowed
     * nor necessary from here, and with new undo code, those pointers may be fully invalid or
     * worse, pointing to data actually belonging to new BMain! */
    scene->rigidbody_world->constraints = nullptr;
    scene->rigidbody_world->group = nullptr;
    BLK_rigidbody_free_world(scene);
  }

  BLK_free_time_markers(scene->markers, do_id_user);
  scene->transform_spaces.free_no_destruct();
  scene->r.views.free_no_destruct();

  BLK_toolsettings_free(scene->toolsettings);
  scene->toolsettings = nullptr;

  BLK_scene_free_depsgraph_hash(scene);

  MEM_SAFE_DELETE_VOID(scene->fps_info);

  BLK_sound_destroy_scene(scene);

  BLK_color_managed_view_settings_free(&scene->view_settings);
  BLK_image_format_free(&scene->r.im_format);
  BLK_image_format_free(&scene->r.bake.im_format);

  BLK_previewimg_id_free(&scene->id);
  BLK_curvemapping_free_data(&scene->r.mblur_shutter_curve);

  for (ViewLayer &view_layer : scene->view_layers.items_mutable()) {
    BLD_remlink(&scene->view_layers, &view_layer);
    BLK_view_layer_free_ex(&view_layer, do_id_user);
  }

  /* Master Collection */
  /* TODO: what to do with do_id_user? it's also true when just
   * closing the file which seems wrong? should decrement users
   * for objects directly in the master collection? then other
   * collections in the scene need to do it too? */
  if (scene->master_collection) {
    BLK_collection_free_data(scene->master_collection);
    BLK_libblock_free_data_py(&scene->master_collection->id);
    MEM_delete(scene->master_collection);
    scene->master_collection = nullptr;
  }

  if (scene->display.shading.prop) {
    IDP_FreeProperty(scene->display.shading.prop);
    scene->display.shading.prop = nullptr;
  }

  bke::compositor::free_effects(*scene);

  /* These are freed on `do_versions`. */
  BLD_assert(scene->layer_properties == nullptr);

  MEM_delete(scene->runtime);
}

static void scene_foreach_rigidbodyworldSceneLooper(RigidBodyWorld * /*rbw*/,
                                                    ID **id_pointer,
                                                    void *user_data,
                                                    const LibraryForeachIDCallbackFlag cb_flag)
{
  LibraryForeachIDData *data = static_cast<LibraryForeachIDData *>(user_data);
  BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(
      data, BLK_lib_query_foreachid_process(data, id_pointer, cb_flag));
}

/**
 * This code is shared by both the regular `foreach_id` looper, and the code trying to restore or
 * preserve ID pointers like brushes across undo-steps.
 */
enum eSceneForeachUndoPreserveProcess {
  /* Undo when preserving tool-settings from old scene, we also want to try to preserve that ID
   * pointer from its old scene's value. */
  SCENE_FOREACH_UNDO_RESTORE,
  /* Undo when preserving tool-settings from old scene, we want to keep the new value of that ID
   * pointer. */
  SCENE_FOREACH_UNDO_NO_RESTORE,
};

static void scene_foreach_toolsettings_id_pointer_process(
    ID **id_p,
    const eSceneForeachUndoPreserveProcess action,
    BlendLibReader *reader,
    ID **id_old_p,
    const uint cb_flag)
{
  switch (action) {
    case SCENE_FOREACH_UNDO_RESTORE: {
      ID *id_old = *id_old_p;
      /* Old data has not been remapped to new values of the pointers, if we want to keep the old
       * pointer here we need its new address. */
      ID *id_old_new = id_old != nullptr ? BLO_read_get_new_id_address_from_session_uid(
                                               reader, id_old->session_uid) :
                                           nullptr;
      /* The new address may be the same as the old one, in which case there is nothing to do. */
      if (id_old_new == id_old) {
        break;
      }
      if (id_old_new != nullptr) {
        BLD_assert(id_old == id_old_new->orig_id);
        *id_old_p = id_old_new;
        if (cb_flag & IDWALK_CB_USER) {
          id_us_plus_no_lib(id_old_new);
          id_us_min(id_old);
        }
        break;
      }

      /* We failed to find a new valid pointer for the previous ID, just keep the current one as
       * if we had been under #SCENE_FOREACH_UNDO_NO_RESTORE case.
       *
       * There is a nasty twist here though: a previous call to 'undo_preserve' on the Scene ID may
       * have modified it, even though the undo step detected it as unmodified. In such case, the
       * value of `*id_p` may end up also pointing to an invalid (no more in newly read Main) ID,
       * so it also needs to be checked from its `session_uid`. */
      ID *id = *id_p;
      ID *id_new = id != nullptr ?
                       BLO_read_get_new_id_address_from_session_uid(reader, id->session_uid) :
                       nullptr;
      if (id_new != id) {
        *id_p = id_new;
        if (cb_flag & IDWALK_CB_USER) {
          id_us_plus_no_lib(id_new);
          id_us_min(id);
        }
      }
      std::swap(*id_p, *id_old_p);
      break;
    }
    case SCENE_FOREACH_UNDO_NO_RESTORE:
      /* Counteract the swap of the whole ToolSettings container struct. */
      std::swap(*id_p, *id_old_p);
      break;
  }
}

/**
 * Special handling is needed here, as `scene_foreach_toolsettings` (and its dependency
 * `scene_foreach_paint`) are also used by `scene_undo_preserve`,
 * where `LibraryForeachIDData *data` is nullptr.
 */
#define BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER_P( \
    _data, _id_p, _do_undo_restore, _action, _reader, _id_old_p, _cb_flag) \
  { \
    if (_do_undo_restore) { \
      scene_foreach_toolsettings_id_pointer_process( \
          (ID **)(_id_p), _action, _reader, (ID **)(_id_old_p), _cb_flag); \
    } \
    else { \
      BLD_assert((_data) != nullptr); \
      BLK_LIB_FOREACHID_PROCESS_IDSUPER_P(_data, _id_p, _cb_flag); \
    } \
  } \
  (void)0

#define BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_FUNCTION_CALL( \
    _data, _do_undo_restore, _func_call) \
  { \
    if (_do_undo_restore) { \
      _func_call; \
    } \
    else { \
      BLD_assert((_data) != nullptr); \
      BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(_data, _func_call); \
    } \
  } \
  (void)0

static void scene_foreach_paint(LibraryForeachIDData *data,
                                Paint *paint,
                                const bool do_undo_restore,
                                BlendLibReader *reader,
                                Paint *paint_old)
{
  /* `paint` may be nullptr in 'undo_preserve' case, when the relevant sub-data does not exist in
   * newly read toolsettings, but does exist in old existing ones.
   *
   * This function should never be called in case the old toolsettings do not have the relevant
   * `paint_old` data. */
  BLD_assert(paint_old != nullptr);

  Brush *brush_tmp = nullptr;
  Brush **brush_p = paint ? &paint->brush : &brush_tmp;
  BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER_P(data,
                                                    brush_p,
                                                    do_undo_restore,
                                                    SCENE_FOREACH_UNDO_RESTORE,
                                                    reader,
                                                    &paint_old->brush,
                                                    IDWALK_CB_NOP);

  Palette *palette_tmp = nullptr;
  Palette **palette_p = paint ? &paint->palette : &palette_tmp;
  BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER_P(data,
                                                    palette_p,
                                                    do_undo_restore,
                                                    SCENE_FOREACH_UNDO_RESTORE,
                                                    reader,
                                                    &paint_old->palette,
                                                    IDWALK_CB_USER);
}

static void scene_foreach_toolsettings(LibraryForeachIDData *data,
                                       ToolSettings *toolsett,
                                       const bool do_undo_restore,
                                       BlendLibReader *reader,
                                       ToolSettings *toolsett_old)
{
  /* In regular foreach_id case, only one set of data is processed, both pointers are expected to
   * be the same.
   *
   * In undo_preserve case, both pointers may be different (see #lib_link_all for why they may be
   * the same in some cases). */
  BLD_assert(do_undo_restore || (toolsett == toolsett_old));
  BLD_assert(!ELEM(nullptr, toolsett, toolsett_old));

  /* NOTE: In 'undo_preserve' case, the 'old' data is the source of truth here, since it is the one
   * that will be re-used in newly read Main and therefore needs valid, existing in new Main, ID
   * pointers. */

  BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER_P(data,
                                                    &toolsett->particle.scene,
                                                    do_undo_restore,
                                                    SCENE_FOREACH_UNDO_NO_RESTORE,
                                                    reader,
                                                    &toolsett_old->particle.scene,
                                                    IDWALK_CB_NOP);
  BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER_P(data,
                                                    &toolsett->particle.object,
                                                    do_undo_restore,
                                                    SCENE_FOREACH_UNDO_NO_RESTORE,
                                                    reader,
                                                    &toolsett_old->particle.object,
                                                    IDWALK_CB_NOP);
  BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER_P(data,
                                                    &toolsett->particle.shape_object,
                                                    do_undo_restore,
                                                    SCENE_FOREACH_UNDO_NO_RESTORE,
                                                    reader,
                                                    &toolsett_old->particle.shape_object,
                                                    IDWALK_CB_NOP);

  scene_foreach_paint(
      data, &toolsett->imapaint.paint, do_undo_restore, reader, &toolsett_old->imapaint.paint);
  BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER_P(data,
                                                    &toolsett->imapaint.stencil,
                                                    do_undo_restore,
                                                    SCENE_FOREACH_UNDO_RESTORE,
                                                    reader,
                                                    &toolsett_old->imapaint.stencil,
                                                    IDWALK_CB_USER);
  BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER_P(data,
                                                    &toolsett->imapaint.clone,
                                                    do_undo_restore,
                                                    SCENE_FOREACH_UNDO_RESTORE,
                                                    reader,
                                                    &toolsett_old->imapaint.clone,
                                                    IDWALK_CB_USER);
  BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER_P(data,
                                                    &toolsett->imapaint.canvas,
                                                    do_undo_restore,
                                                    SCENE_FOREACH_UNDO_RESTORE,
                                                    reader,
                                                    &toolsett_old->imapaint.canvas,
                                                    IDWALK_CB_USER);

  /* These two Object pointers should just follow the normal Undo behavior. See #153065. */
  BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER_P(data,
                                                    &toolsett->anim_mirror_object,
                                                    do_undo_restore,
                                                    SCENE_FOREACH_UNDO_NO_RESTORE,
                                                    reader,
                                                    &toolsett_old->anim_mirror_object,
                                                    IDWALK_CB_NOP);
  BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER_P(data,
                                                    &toolsett->anim_relative_object,
                                                    do_undo_restore,
                                                    SCENE_FOREACH_UNDO_NO_RESTORE,
                                                    reader,
                                                    &toolsett_old->anim_relative_object,
                                                    IDWALK_CB_NOP);

  Paint *paint, *paint_old;

  if (toolsett_old->vpaint) {
    paint = toolsett->vpaint ? &toolsett->vpaint->paint : nullptr;
    paint_old = &toolsett_old->vpaint->paint;
    BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_FUNCTION_CALL(
        data,
        do_undo_restore,
        scene_foreach_paint(data, paint, do_undo_restore, reader, paint_old));
  }
  if (toolsett_old->wpaint) {
    paint = toolsett->wpaint ? &toolsett->wpaint->paint : nullptr;
    paint_old = &toolsett_old->wpaint->paint;
    BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_FUNCTION_CALL(
        data,
        do_undo_restore,
        scene_foreach_paint(data, paint, do_undo_restore, reader, paint_old));
  }
  if (toolsett_old->sculpt) {
    paint = toolsett->sculpt ? &toolsett->sculpt->paint : nullptr;
    paint_old = &toolsett_old->sculpt->paint;
    BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_FUNCTION_CALL(
        data,
        do_undo_restore,
        scene_foreach_paint(data, paint, do_undo_restore, reader, paint_old));

    /* WARNING: Handling this object pointer is fairly intricated, to support both 'regular'
     * foreach_id processing (in which case both sets of data, current and old, are the same), and
     * the restore-after-undo cases. It does not have a helper, because so far it is the only case
     * of having to deal with non-'paint' data in a sub-toolsett struct. */
    Object *gravity_object = toolsett->sculpt ? toolsett->sculpt->gravity_object : nullptr;
    Object *gravity_object_old = toolsett_old->sculpt->gravity_object;
    BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER_P(data,
                                                      &gravity_object,
                                                      do_undo_restore,
                                                      SCENE_FOREACH_UNDO_NO_RESTORE,
                                                      reader,
                                                      &gravity_object_old,
                                                      IDWALK_CB_NOP);
    if (toolsett->sculpt) {
      toolsett->sculpt->gravity_object = gravity_object;
    }
    /* Do not re-assign `gravity_object_old` object if both current and old data are the same
     * (foreach_id case), that would nullify assignment above, making remapping cases fail. */
    if (toolsett_old != toolsett) {
      toolsett_old->sculpt->gravity_object = gravity_object_old;
    }
  }
  if (toolsett_old->gp_paint) {
    paint = toolsett->gp_paint ? &toolsett->gp_paint->paint : nullptr;
    paint_old = &toolsett_old->gp_paint->paint;
    BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_FUNCTION_CALL(
        data,
        do_undo_restore,
        scene_foreach_paint(data, paint, do_undo_restore, reader, paint_old));
  }
  if (toolsett_old->gp_vertexpaint) {
    paint = toolsett->gp_vertexpaint ? &toolsett->gp_vertexpaint->paint : nullptr;
    paint_old = &toolsett_old->gp_vertexpaint->paint;
    BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_FUNCTION_CALL(
        data,
        do_undo_restore,
        scene_foreach_paint(data, paint, do_undo_restore, reader, paint_old));
  }
  if (toolsett_old->gp_sculptpaint) {
    paint = toolsett->gp_sculptpaint ? &toolsett->gp_sculptpaint->paint : nullptr;
    paint_old = &toolsett_old->gp_sculptpaint->paint;
    BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_FUNCTION_CALL(
        data,
        do_undo_restore,
        scene_foreach_paint(data, paint, do_undo_restore, reader, paint_old));
  }
  if (toolsett_old->gp_weightpaint) {
    paint = toolsett->gp_weightpaint ? &toolsett->gp_weightpaint->paint : nullptr;
    paint_old = &toolsett_old->gp_weightpaint->paint;
    BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_FUNCTION_CALL(
        data,
        do_undo_restore,
        scene_foreach_paint(data, paint, do_undo_restore, reader, paint_old));
  }
  if (toolsett_old->curves_sculpt) {
    paint = toolsett->curves_sculpt ? &toolsett->curves_sculpt->paint : nullptr;
    paint_old = &toolsett_old->curves_sculpt->paint;
    BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_FUNCTION_CALL(
        data,
        do_undo_restore,
        scene_foreach_paint(data, paint, do_undo_restore, reader, paint_old));
  }

  BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER_P(
      data,
      &toolsett->gp_sculpt.guide.reference_object,
      do_undo_restore,
      SCENE_FOREACH_UNDO_NO_RESTORE,
      reader,
      &toolsett_old->gp_sculpt.guide.reference_object,
      IDWALK_CB_NOP);
}

#undef BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_IDSUPER
#undef BLK_LIB_FOREACHID_UNDO_PRESERVE_PROCESS_FUNCTION_CALL

static void scene_foreach_layer_collection(LibraryForeachIDData *data,
                                           ListBaseT<LayerCollection> *lb,
                                           const bool is_master)
{
  const int data_flags = BLK_lib_query_foreachid_process_flags_get(data);

  for (LayerCollection &lc : *lb) {
    if ((data_flags & IDWALK_NO_ORIG_POINTERS_ACCESS) == 0 && lc.collection != nullptr) {
      BLD_assert(is_master == ((lc.collection->id.flag & ID_FLAG_EMBEDDED_DATA) != 0));
    }
    const LibraryForeachIDCallbackFlag cb_flag = is_master ? IDWALK_CB_EMBEDDED_NOT_OWNING :
                                                             IDWALK_CB_NOP;
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, lc.collection, cb_flag | IDWALK_CB_DIRECT_WEAK_LINK);
    scene_foreach_layer_collection(data, &lc.layer_collections, false);
  }
}

#ifdef WITH_SEQUENCER
static bool strip_foreach_member_id_cb(Strip *strip, void *user_data)
{
  LibraryForeachIDData *data = static_cast<LibraryForeachIDData *>(user_data);

/* Only for deprecated data. */
#define FOREACHID_PROCESS_ID_NOCHECK(_data, _id_super, _cb_flag) \
  { \
    BLK_lib_query_foreachid_process((_data), reinterpret_cast<ID **>(&(_id_super)), (_cb_flag)); \
    if (BLK_lib_query_foreachid_iter_stop(_data)) { \
      return false; \
    } \
  } \
  ((void)0)

#define FOREACHID_PROCESS_IDSUPER(_data, _id_super, _cb_flag) \
  { \
    CHECK_TYPE(&((_id_super)->id), ID *); \
    FOREACHID_PROCESS_ID_NOCHECK(_data, _id_super, _cb_flag); \
  } \
  ((void)0)

  FOREACHID_PROCESS_IDSUPER(data, strip->scene, IDWALK_CB_NEVER_SELF);
  FOREACHID_PROCESS_IDSUPER(data, strip->scene_camera, IDWALK_CB_NOP);
  FOREACHID_PROCESS_IDSUPER(data, strip->clip, IDWALK_CB_USER);
  FOREACHID_PROCESS_IDSUPER(data, strip->mask, IDWALK_CB_USER);
  FOREACHID_PROCESS_IDSUPER(data, strip->sound, IDWALK_CB_USER);
  IDP_foreach_property(strip->prop, IDP_TYPE_FILTER_ID, [&](IDProperty *prop) {
    BLK_lib_query_idpropertiesForeachIDLink_callback(prop, data);
  });
  IDP_foreach_property(strip->system_properties, IDP_TYPE_FILTER_ID, [&](IDProperty *prop) {
    BLK_lib_query_idpropertiesForeachIDLink_callback(prop, data);
  });
  if (strip->type == STRIP_TYPE_COMPOSITOR && strip->effectdata) {
    CompositorEffectVars *comp_data = static_cast<CompositorEffectVars *>(strip->effectdata);
    FOREACHID_PROCESS_IDSUPER(data, comp_data->node_group, IDWALK_CB_USER);
    IDP_foreach_property(comp_data->system_properties, IDP_TYPE_FILTER_ID, [&](IDProperty *prop) {
      BLK_lib_query_idpropertiesForeachIDLink_callback(prop, data);
    });
  }
  /* TODO: This could use `seq::foreach_strip_modifier_id`, but because `FOREACHID_PROCESS_IDSUPER`
   * doesn't take IDs but "ID supers", it makes it a bit more cumbersome. */
  for (StripModifierData &smd : strip->modifiers) {
    FOREACHID_PROCESS_IDSUPER(data, smd.mask_id, IDWALK_CB_USER);
    if (smd.type == eSeqModifierType_Compositor) {
      auto *modifier_data = reinterpret_cast<SequencerCompositorModifierData *>(&smd);
      FOREACHID_PROCESS_IDSUPER(data, modifier_data->node_group, IDWALK_CB_USER);
    }
    IDP_foreach_property(smd.system_properties, IDP_TYPE_FILTER_ID, [&](IDProperty *prop) {
      BLK_lib_query_idpropertiesForeachIDLink_callback(prop, data);
    });
  }

  if (strip->type == STRIP_TYPE_TEXT && strip->effectdata) {
    TextVars *text_data = static_cast<TextVars *>(strip->effectdata);
    FOREACHID_PROCESS_IDSUPER(data, text_data->text_font, IDWALK_CB_USER);
  }

#undef FOREACHID_PROCESS_IDSUPER
#undef FOREACHID_PROCESS_ID_NOCHECK

  return true;
}
#endif


static void scene_foreach_id(ID *id, LibraryForeachIDData *data)
{
  Scene *scene = reinterpret_cast<Scene *>(id);
  const int flag = BLK_lib_query_foreachid_process_flags_get(data);

  BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, scene->camera, IDWALK_CB_NOP);
  BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, scene->world, IDWALK_CB_USER);
  BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, scene->set, IDWALK_CB_NEVER_SELF);
  BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, scene->clip, IDWALK_CB_USER);
  BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, scene->gpd, IDWALK_CB_USER);
  BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, scene->r.bake.cage_object, IDWALK_CB_NOP);
  BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, scene->compositing_node_group, IDWALK_CB_USER);

  bke::compositor::for_each_id_in_effects(*scene, *data);

  if (scene->nodetree) {
    /* nodetree **are owned by IDs**, treat them as mere sub-data and not real ID! */
    BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(
        data, BLK_library_foreach_ID_embedded(data, (ID **)&scene->nodetree));
  }
#ifdef WITH_SEQUENCER
  if (scene->ed) {
    BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(
        data, seq::foreach_strip(&scene->ed->seqbase, strip_foreach_member_id_cb, data));
  }
#endif

  BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(data,
                                          BLK_keyingsets_foreach_id(data, &scene->keyingsets));

  /* This pointer can be nullptr during old files reading, better be safe than sorry. */
  if (scene->master_collection != nullptr) {
    BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(
        data, BLK_library_foreach_ID_embedded(data, (ID **)&scene->master_collection));
  }

  for (ViewLayer &view_layer : scene->view_layers) {
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, view_layer.mat_override, IDWALK_CB_USER);
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, view_layer.world_override, IDWALK_CB_USER);
    BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(
        data,
        IDP_foreach_property(view_layer.id_properties, IDP_TYPE_FILTER_ID, [&](IDProperty *prop) {
          BLK_lib_query_idpropertiesForeachIDLink_callback(prop, data);
        }));
    BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(
        data,
        IDP_foreach_property(
            view_layer.system_properties, IDP_TYPE_FILTER_ID, [&](IDProperty *prop) {
              BLK_lib_query_idpropertiesForeachIDLink_callback(prop, data);
            }));

    /* FIXME: Although ideally this should always have access to synced data, this is not always
     * the case (FOREACH_ID can be called in context where re-syncing is blocked, while effectively
     * modifying the view-layer or collections data, see e.g. #id_delete code which remaps all
     * deleted ID usages to null).
     *
     * There is no obvious solution to this problem, so for now working around with some 'band-aid'
     * special code and asserts.
     *
     * In the future, there may be need for a new `IDWALK_CB` flag to mark existing pointer values
     * as unsafe to access in such cases. */
    const Main *bmain = BLK_lib_query_foreachid_process_main_get(data);
    const bool is_synced = bmain ? BLK_view_layer_synced_ensure(*bmain, scene, &view_layer) :
                                   BLK_view_layer_is_synced(view_layer);
    if (!is_synced) {
      BLD_assert_msg((flag & IDWALK_RECURSE) == 0,
                     "foreach_id should never recurse in case it cannot ensure that all "
                     "view-layers are in synced with their collections");
    }
    for (Base &base : *BLK_view_layer_object_bases_unsynced_get(&view_layer)) {
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(
          data,
          base.object,
          IDWALK_CB_NOP | IDWALK_CB_OVERRIDE_LIBRARY_NOT_OVERRIDABLE | IDWALK_CB_DIRECT_WEAK_LINK);
    }

    BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(
        data, scene_foreach_layer_collection(data, &view_layer.layer_collections, true));

    for (FreestyleModuleConfig &fmc : view_layer.freestyle_config.modules) {
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, fmc.script, IDWALK_CB_NOP);
    }

    for (FreestyleLineSet &fls : view_layer.freestyle_config.linesets) {
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, fls.group, IDWALK_CB_USER);
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, fls.linestyle, IDWALK_CB_USER);
    }
  }

  for (TimeMarker &marker : scene->markers) {
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, marker.camera, IDWALK_CB_NOP);
    BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(
        data, IDP_foreach_property(marker.prop, IDP_TYPE_FILTER_ID, [&](IDProperty *prop) {
          BLK_lib_query_idpropertiesForeachIDLink_callback(prop, data);
        }));
  }

  ToolSettings *toolsett = scene->toolsettings;
  if (toolsett) {
    BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(
        data, scene_foreach_toolsettings(data, toolsett, false, nullptr, toolsett));
  }

  if (scene->rigidbody_world) {
    BLK_LIB_FOREACHID_PROCESS_FUNCTION_CALL(
        data,
        BLK_rigidbody_world_id_loop(
            scene->rigidbody_world, scene_foreach_rigidbodyworldSceneLooper, data));
  }

  if (flag & IDWALK_DO_DEPRECATED_POINTERS) {
    for (Base &base_legacy : scene->base.items_mutable()) {
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, base_legacy.object, IDWALK_CB_NOP);
    }

    for (SceneRenderLayer &srl : scene->r.layers) {
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, srl.mat_override, IDWALK_CB_USER);
      for (FreestyleModuleConfig &fmc : srl.freestyleConfig.modules) {
        BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, fmc.script, IDWALK_CB_NOP);
      }
      for (FreestyleLineSet &fls : srl.freestyleConfig.linesets) {
        BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, fls.linestyle, IDWALK_CB_USER);
        BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, fls.group, IDWALK_CB_USER);
      }
    }
  }
}

#ifdef WITH_SEQUENCER
static bool strip_foreach_path_callback(Strip *strip, void *user_data)
{
  if (STRIP_HAS_PATH(strip)) {
    StripElem *se = strip->data->stripdata;
    BPathForeachPathData *bpath_data = static_cast<BPathForeachPathData *>(user_data);

    if (ELEM(strip->type, STRIP_TYPE_MOVIE, STRIP_TYPE_SOUND) && se) {
      BLK_bpath_foreach_path_dirfile_fixed_process(bpath_data,
                                                   strip->data->dirpath,
                                                   sizeof(strip->data->dirpath),
                                                   se->filename,
                                                   sizeof(se->filename));
    }
    else if ((strip->type == STRIP_TYPE_IMAGE) && se) {
      /* NOTE: An option not to loop over all strips could be useful? */
      uint len = uint(strip->data->stripdata_num);
      uint i;

      if (bpath_data->flag & BLK_BPATH_FOREACH_PATH_SKIP_MULTIFILE) {
        /* only operate on one path */
        len = std::min(1u, len);
      }

      for (i = 0; i < len; i++, se++) {
        BLK_bpath_foreach_path_dirfile_fixed_process(bpath_data,
                                                     strip->data->dirpath,
                                                     sizeof(strip->data->dirpath),
                                                     se->filename,
                                                     sizeof(se->filename));
      }
    }
    else {
      /* simple case */
      BLK_bpath_foreach_path_fixed_process(
          bpath_data, strip->data->dirpath, sizeof(strip->data->dirpath));
    }
  }
  return true;
}
#endif


static void scene_foreach_path(ID *id, BPathForeachPathData *bpath_data)
{
#ifdef WITH_SEQUENCER
  Scene *scene = id_cast<Scene *>(id);
  if (scene->ed != nullptr) {
    seq::foreach_strip(&scene->ed->seqbase, strip_foreach_path_callback, bpath_data);
  }
#else
  UNUSED_VARS(id, bpath_data);
#endif
}

static void scene_foreach_working_space_color(ID *id, const IDTypeForeachColorFunctionCallback &fn)
{
  Scene *scene = id_cast<Scene *>(id);

  BLK_paint_settings_foreach_mode(scene->toolsettings, [&fn](Paint &paint) {
    fn.single(paint.unified_paint_settings.color);
    fn.single(paint.unified_paint_settings.secondary_color);
  });
}

static void scene_foreach_asset_weak_reference(ID *id, FunctionRef<void(AssetWeakReference &)> fn)
{
  Scene *scene = id_cast<Scene *>(id);

  BLK_paint_settings_foreach_mode(scene->toolsettings, [&fn](Paint &paint) {
    BLK_paint_foreach_asset_weak_reference(paint, fn);
  });
}

static void scene_foreach_cache(ID *id,
                                IDTypeForeachCacheFunctionCallback function_callback,
                                void *user_data)
{
  Scene *scene = id_cast<Scene *>(id);
#ifdef WITH_SEQUENCER
  if (scene->ed != nullptr) {
    IDCacheKey key;
    key.id_session_uid = id->session_uid;
    /* Preserve VSE thumbnail cache across global undo steps. */
    key.identifier = offsetof(Editing, runtime) + offsetof(seq::EditingRuntime, thumbnail_cache);
    function_callback(
        id, &key, reinterpret_cast<void **>(&scene->ed->runtime->thumbnail_cache), 0, user_data);
  }
#else
  UNUSED_VARS(id, function_callback, user_data, scene);
#endif
}

static void scene_blend_write_compositor_forward_compat(Scene &scene,
                                                        const bNodeTree &compositing_node_group,
                                                        BlendWriter *writer)
{
  bNodeTree *temp_nodetree_copy = bke::node_tree_copy_tree_ex(
      compositing_node_group, nullptr, false);

  temp_nodetree_copy->id.flag |= ID_FLAG_EMBEDDED_DATA;
  temp_nodetree_copy->owner_id = &scene.id;
  temp_nodetree_copy->id.lib = scene.id.lib;
  /* Set deprecated chunksize for forward compatibility. */
  temp_nodetree_copy->chunksize = 256;

  /* The Composite node was replaced by the Group Output node in 5.0, so we add one to ensure
   * forward compatibility. */
  bNodeSocket *group_output_first_input = nullptr;
  bNode *composite_node = nullptr;
  bNodeSocket *composite_input = nullptr;
  bke::bNodeType ntype;
  for (bNode &node : temp_nodetree_copy->nodes.items_mutable()) {
    if (node.is_type("NodeGroupOutput"_ustr) && (node.flag & NODE_DO_OUTPUT)) {
      composite_node = &version_node_add_unknown(*temp_nodetree_copy,
                                                 ntype,
                                                 "CompositorNodeComposite",
                                                 CMP_NODE_COMPOSITE_DEPRECATED,
                                                 "Composite",
                                                 "Final render output",
                                                 "COMPOSITE",
                                                 NODE_CLASS_OUTPUT,
                                                 140.0f,
                                                 100.0f,
                                                 true);
      composite_input = &version_node_add_socket(
          *temp_nodetree_copy, *composite_node, SOCK_IN, "NodeSocketColor", "Image");

      composite_node->location[0] = node.location[0] - 20.0f;
      composite_node->location[1] = node.location[1];
      group_output_first_input = node.inputs.first();
      break;
    }
  }

  bNodeLink *ngroup_input_link = nullptr;
  for (bNodeLink &link : temp_nodetree_copy->links.items_reversed_mutable()) {
    if (link.tosock && link.tosock == group_output_first_input) {
      ngroup_input_link = &link;
      break;
    }
  }
  if (ngroup_input_link) {
    version_node_add_link(*temp_nodetree_copy,
                          *ngroup_input_link->fromnode,
                          *ngroup_input_link->fromsock,
                          *composite_node,
                          *composite_input);
  }

  BLO_Write_IDBuffer temp_embedded_id_buffer{temp_nodetree_copy->id, writer};
  bNodeTree *temp_nodetree = reinterpret_cast<bNodeTree *>(temp_embedded_id_buffer.get());
  writer->write_embedded_id_struct(scene.nodetree, temp_nodetree);

  /* Todo(#140111): Forward compatibility support will be removed in 6.0. Do not write an embedded
   * nodetree at `scene->nodetree` anymore. */
  bke::node_tree_blend_write(writer, temp_nodetree);

  bke::node_tree_free_embedded_tree(temp_nodetree_copy);
  MEM_delete(temp_nodetree_copy);
  temp_nodetree_copy = nullptr;
  MEM_delete_void(reinterpret_cast<void *>(scene.nodetree));
  scene.nodetree = nullptr;
  scene.compositing_node_group = nullptr;
}

static void scene_blend_write(BlendWriter *writer, ID *id, const void *id_address)
{
  Scene *sce = id_cast<Scene *>(id);
  const bool is_write_undo = writer->is_undo();

  if (is_write_undo) {
    /* Clean up, important in undo case to reduce false detection of changed data-blocks. */
    /* XXX This UI data should not be stored in Scene at all... */
    sce->cursor = View3DCursor{};
  }

  /* Todo(#140111): Forward compatibility support will be removed in 6.0. */
  if (!is_write_undo) {
    for (const SceneCompositorEffect &effect : sce->compositor_effects) {
      if (bke::compositor::is_effect_enabled(effect, bke::compositor::ExecutionMode::Render)) {
        sce->compositing_node_group = effect.node_group;
        break;
      }
    }
  }

  /* Todo(#140111): Forward compatibility support will be removed in 6.0. Do not initialize the
   * address of `scene->nodetree` anymore. */
  if (sce->compositing_node_group && !is_write_undo) {
    /* #Scene::nodetree is written for forward compatibility.
     * The pointer must be valid before writing the scene. */
    /* We need a valid, unique (within that Scene ID) memory address as 'UID' of the written
     * embedded node tree. The simplest and safest solution to obtain this is to actually allocate
     * a dummy byte. */
    sce->nodetree = reinterpret_cast<bNodeTree *>(MEM_new_uninitialized(1, "dummy pointer"));
  }

  /* Todo(#140111): Forward compatibility support will be removed in 6.0. Remove mapping between
   * `scene->use_nodes` and `scene->r.scemode`. */
  if (sce->compositing_node_group && sce->r.scemode & R_DOCOMP) {
    sce->use_nodes = true;
  }

  /* write LibData */
  writer->write_id_struct(id_address, sce);
  BLK_id_blend_write(writer, &sce->id);

  BLK_keyingsets_blend_write(writer, &sce->keyingsets);

  /* direct data */
  ToolSettings *ts = sce->toolsettings;

  writer->write_struct(ts);

  if (ts->unified_paint_settings.curve_rand_hue) {
    BLK_curvemapping_blend_write(writer, ts->unified_paint_settings.curve_rand_hue);
  }

  if (ts->unified_paint_settings.curve_rand_saturation) {
    BLK_curvemapping_blend_write(writer, ts->unified_paint_settings.curve_rand_saturation);
  }

  if (ts->unified_paint_settings.curve_rand_value) {
    BLK_curvemapping_blend_write(writer, ts->unified_paint_settings.curve_rand_value);
  }

  if (ts->vpaint) {
    writer->write_struct(ts->vpaint);
    BLK_paint_blend_write(writer, &ts->vpaint->paint);
  }
  if (ts->wpaint) {
    writer->write_struct(ts->wpaint);
    BLK_paint_blend_write(writer, &ts->wpaint->paint);
  }
  if (ts->sculpt) {
    writer->write_struct(ts->sculpt);
    if (ts->sculpt->automasking_cavity_curve) {
      BLK_curvemapping_blend_write(writer, ts->sculpt->automasking_cavity_curve);
    }
    if (ts->sculpt->automasking_cavity_curve_op) {
      BLK_curvemapping_blend_write(writer, ts->sculpt->automasking_cavity_curve_op);
    }

    BLK_paint_blend_write(writer, &ts->sculpt->paint);
  }
  if (ts->uvsculpt.curve_distance_falloff) {
    BLK_curvemapping_blend_write(writer, ts->uvsculpt.curve_distance_falloff);
  }
  if (ts->gp_paint) {
    writer->write_struct(ts->gp_paint);
    BLK_paint_blend_write(writer, &ts->gp_paint->paint);
  }
  if (ts->gp_vertexpaint) {
    writer->write_struct(ts->gp_vertexpaint);
    BLK_paint_blend_write(writer, &ts->gp_vertexpaint->paint);
  }
  if (ts->gp_sculptpaint) {
    writer->write_struct(ts->gp_sculptpaint);
    BLK_paint_blend_write(writer, &ts->gp_sculptpaint->paint);
  }
  if (ts->gp_weightpaint) {
    writer->write_struct(ts->gp_weightpaint);
    BLK_paint_blend_write(writer, &ts->gp_weightpaint->paint);
  }
  if (ts->curves_sculpt) {
    writer->write_struct(ts->curves_sculpt);
    BLK_paint_blend_write(writer, &ts->curves_sculpt->paint);
  }
  /* write grease-pencil custom ipo curve to file */
  if (ts->gp_interpolate.custom_ipo) {
    BLK_curvemapping_blend_write(writer, ts->gp_interpolate.custom_ipo);
  }
  /* write grease-pencil multi-frame falloff curve to file */
  if (ts->gp_sculpt.cur_falloff) {
    BLK_curvemapping_blend_write(writer, ts->gp_sculpt.cur_falloff);
  }
  /* write grease-pencil primitive curve to file */
  if (ts->gp_sculpt.cur_primitive) {
    BLK_curvemapping_blend_write(writer, ts->gp_sculpt.cur_primitive);
  }
  /* Write the curve profile to the file. */
  if (ts->custom_bevel_profile_preset) {
    BLK_curveprofile_blend_write(writer, ts->custom_bevel_profile_preset);
  }
  if (ts->sequencer_tool_settings) {
    writer->write_struct(ts->sequencer_tool_settings);
  }

  BLK_paint_blend_write(writer, &ts->imapaint.paint);

  Editing *ed = sce->ed;
  if (ed) {
    writer->write_struct(ed);

#ifdef WITH_SEQUENCER
    seq::blend_write(writer, &ed->seqbase);
#endif
    for (SeqTimelineChannel &channel : ed->channels) {
      writer->write_struct(&channel);
    }
    /* new; meta stack too, even when its nasty restore code */
    for (MetaStack &ms : ed->metastack) {
      writer->write_struct(&ms);
    }
  }

  /* writing dynamic list of TimeMarkers to the blend file */
  BLK_time_markers_blend_write(writer, sce->markers);

  /* writing dynamic list of TransformOrientations to the blend file */
  for (TransformOrientation &ts : sce->transform_spaces) {
    writer->write_struct(&ts);
  }

  /* writing MultiView to the blend file */
  for (SceneRenderView &srv : sce->r.views) {
    writer->write_struct(&srv);
  }

  if (sce->compositing_node_group && !is_write_undo) {
    scene_blend_write_compositor_forward_compat(*sce, *sce->compositing_node_group, writer);
  }

  BLK_color_managed_view_settings_blend_write(writer, &sce->view_settings);
  BLK_image_format_blend_write(writer, &sce->r.im_format);
  BLK_image_format_blend_write(writer, &sce->r.bake.im_format);

  /* writing RigidBodyWorld data to the blend file */
  if (sce->rigidbody_world) {
    /* Set deprecated pointers to prevent crashes of older Blenders */
    sce->rigidbody_world->pointcache = sce->rigidbody_world->shared->pointcache;
    sce->rigidbody_world->ptcaches = sce->rigidbody_world->shared->ptcaches;
    writer->write_struct(sce->rigidbody_world);

    writer->write_struct(sce->rigidbody_world->shared);
    writer->write_struct(sce->rigidbody_world->effector_weights);
    BLK_ptcache_blend_write(writer, &(sce->rigidbody_world->shared->ptcaches));
  }

  BLK_previewimg_blend_write(writer, sce->preview);
  BLK_curvemapping_curves_blend_write(writer, &sce->r.mblur_shutter_curve);

  for (ViewLayer &view_layer : sce->view_layers) {
    BLK_view_layer_blend_write(writer, sce, &view_layer);
  }

  if (sce->master_collection) {
    BLO_Write_IDBuffer temp_embedded_id_buffer{sce->master_collection->id, writer};
    Collection *temp_collection = reinterpret_cast<Collection *>(temp_embedded_id_buffer.get());
    BLK_collection_blend_write_prepare_nolib(writer, temp_collection);
    writer->write_embedded_id_struct(sce->master_collection, temp_collection);
    BLK_collection_blend_write_nolib(writer, temp_collection);
  }

  BLK_screen_view3d_shading_blend_write(writer, &sce->display.shading);

  bke::compositor::write_effects(*sce, *writer);

  /* Freed on `do_versions()`. */
  BLD_assert(sce->layer_properties == nullptr);
}

static void direct_link_paint_helper(BlendDataReader *reader, const Scene *scene, Paint **paint)
{
  /* TODO: is this needed. */
  BLO_read_struct(reader, Paint, paint);

  if (*paint) {
    BLK_paint_blend_read_data(reader, scene, *paint);
  }
}

#ifndef WITH_SEQUENCER
/** Free sequencer DNA the file reader allocated.
 *
 * `seq::editing_free` lives in the sequencer library. When that library is not
 * linked, startup files still contain an `Editing` block and its channels.
 * Nested strip data is not read in this configuration, so only the lists
 * `scene_blend_read_data` actually loads are released.
 */
static void sequencer_free_loaded_strips(ListBaseT<Strip> *lb)
{
  for (Strip &strip : lb->items_mutable()) {
    if (!strip.seqbase.is_empty()) {
      sequencer_free_loaded_strips(&strip.seqbase);
    }
    MEM_delete(&strip);
  }
  lb->clear_no_delete();
}

static void sequencer_editing_free_file_data(Scene *scene)
{
  Editing *ed = scene->ed;
  if (ed == nullptr) {
    return;
  }

  sequencer_free_loaded_strips(&ed->seqbase);
  BLD_freelistN(&ed->channels);
  BLD_freelistN(&ed->metastack);
  /* `Editing` was allocated by the file reader, not `MEM_new`, and its
   * destructor is defined in the sequencer library. */
  MEM_delete_void(static_cast<void *>(ed));
  scene->ed = nullptr;
}
#endif

static void link_recurs_seq(BlendDataReader *reader, ListBaseT<Strip> *lb)
{
  BLO_read_struct_list(reader, Strip, lb);

  for (Strip &strip : lb->items_mutable()) {
    /* Sanity check. */
#ifdef WITH_SEQUENCER
    if (!seq::is_valid_strip_channel(&strip)) {
      BLD_freelinkN(lb, &strip);
      BLO_read_data_reports(reader)->count.sequence_strips_skipped++;
      continue;
    }
#endif
    if (strip.seqbase.first()) {
      link_recurs_seq(reader, &strip.seqbase);
    }
  }
}

static void scene_blend_read_data(BlendDataReader *reader, ID *id)
{
  Scene *sce = id_cast<Scene *>(id);

  sce->depsgraph_hash = nullptr;
  sce->fps_info = nullptr;

  sce->customdata_mask = CustomData_MeshMasks{};
  sce->customdata_mask_modal = CustomData_MeshMasks{};

  /* set users to one by default, not in lib-link, this will increase it for compo nodes */
  id_us_ensure_real(&sce->id);

  sce->runtime = MEM_new<SceneRuntime>(__func__);

  BLO_read_struct_list(reader, Base, &(sce->base));

  BLO_read_struct_list(reader, KeyingSet, &sce->keyingsets);
  BLK_keyingsets_blend_read_data(reader, &sce->keyingsets);

  BLO_read_struct(reader, Base, &sce->basact);

  BLO_read_struct(reader, ToolSettings, &sce->toolsettings);
  if (sce->toolsettings) {
    UnifiedPaintSettings *ups = &sce->toolsettings->unified_paint_settings;

    BLO_read_struct(reader, CurveMapping, &ups->curve_rand_hue);
    if (ups->curve_rand_hue) {
      BLK_curvemapping_blend_read(reader, ups->curve_rand_hue);
      BLK_curvemapping_init(ups->curve_rand_hue);
    }

    BLO_read_struct(reader, CurveMapping, &ups->curve_rand_saturation);
    if (ups->curve_rand_saturation) {
      BLK_curvemapping_blend_read(reader, ups->curve_rand_saturation);
      BLK_curvemapping_init(ups->curve_rand_saturation);
    }

    BLO_read_struct(reader, CurveMapping, &ups->curve_rand_value);
    if (ups->curve_rand_value) {
      BLK_curvemapping_blend_read(reader, ups->curve_rand_value);
      BLK_curvemapping_init(ups->curve_rand_value);
    }

    direct_link_paint_helper(reader, sce, reinterpret_cast<Paint **>(&sce->toolsettings->sculpt));
    direct_link_paint_helper(reader, sce, reinterpret_cast<Paint **>(&sce->toolsettings->vpaint));
    direct_link_paint_helper(reader, sce, reinterpret_cast<Paint **>(&sce->toolsettings->wpaint));
    direct_link_paint_helper(
        reader, sce, reinterpret_cast<Paint **>(&sce->toolsettings->gp_paint));
    direct_link_paint_helper(
        reader, sce, reinterpret_cast<Paint **>(&sce->toolsettings->gp_vertexpaint));
    direct_link_paint_helper(
        reader, sce, reinterpret_cast<Paint **>(&sce->toolsettings->gp_sculptpaint));
    direct_link_paint_helper(
        reader, sce, reinterpret_cast<Paint **>(&sce->toolsettings->gp_weightpaint));
    direct_link_paint_helper(
        reader, sce, reinterpret_cast<Paint **>(&sce->toolsettings->curves_sculpt));

    BLK_paint_blend_read_data(reader, sce, &sce->toolsettings->imapaint.paint);

    sce->toolsettings->particle.paintcursor = nullptr;
    sce->toolsettings->particle.scene = nullptr;
    sce->toolsettings->particle.object = nullptr;
    sce->toolsettings->gp_sculpt.paintcursor = nullptr;
    if (sce->toolsettings->uvsculpt.curve_distance_falloff) {
      BLO_read_struct(reader, CurveMapping, &sce->toolsettings->uvsculpt.curve_distance_falloff);
      BLK_curvemapping_blend_read(reader, sce->toolsettings->uvsculpt.curve_distance_falloff);
      BLK_curvemapping_init(sce->toolsettings->uvsculpt.curve_distance_falloff);
    }

    if (sce->toolsettings->sculpt) {
      BLO_read_struct(reader, CurveMapping, &sce->toolsettings->sculpt->automasking_cavity_curve);
      BLO_read_struct(
          reader, CurveMapping, &sce->toolsettings->sculpt->automasking_cavity_curve_op);

      if (sce->toolsettings->sculpt->automasking_cavity_curve) {
        BLK_curvemapping_blend_read(reader, sce->toolsettings->sculpt->automasking_cavity_curve);
        BLK_curvemapping_init(sce->toolsettings->sculpt->automasking_cavity_curve);
      }

      if (sce->toolsettings->sculpt->automasking_cavity_curve_op) {
        BLK_curvemapping_blend_read(reader,
                                    sce->toolsettings->sculpt->automasking_cavity_curve_op);
        BLK_curvemapping_init(sce->toolsettings->sculpt->automasking_cavity_curve_op);
      }
    }

    /* Relink grease pencil interpolation curves. */
    BLO_read_struct(reader, CurveMapping, &sce->toolsettings->gp_interpolate.custom_ipo);
    if (sce->toolsettings->gp_interpolate.custom_ipo) {
      BLK_curvemapping_blend_read(reader, sce->toolsettings->gp_interpolate.custom_ipo);
    }
    /* Relink grease pencil multi-frame falloff curve. */
    BLO_read_struct(reader, CurveMapping, &sce->toolsettings->gp_sculpt.cur_falloff);
    if (sce->toolsettings->gp_sculpt.cur_falloff) {
      BLK_curvemapping_blend_read(reader, sce->toolsettings->gp_sculpt.cur_falloff);
    }
    /* Relink grease pencil primitive curve. */
    BLO_read_struct(reader, CurveMapping, &sce->toolsettings->gp_sculpt.cur_primitive);
    if (sce->toolsettings->gp_sculpt.cur_primitive) {
      BLK_curvemapping_blend_read(reader, sce->toolsettings->gp_sculpt.cur_primitive);
    }

    /* Relink toolsettings curve profile. */
    BLO_read_struct(reader, CurveProfile, &sce->toolsettings->custom_bevel_profile_preset);
    if (sce->toolsettings->custom_bevel_profile_preset) {
      BLK_curveprofile_blend_read(reader, sce->toolsettings->custom_bevel_profile_preset);
    }

    BLO_read_raw_address(reader, &sce->toolsettings->paint_mode.canvas_image);
    BLO_read_struct(reader, SequencerToolSettings, &sce->toolsettings->sequencer_tool_settings);
  }

  if (sce->ed) {
    BLO_read_struct(reader, Editing, &sce->ed);
    Editing *ed = sce->ed;

    BLO_read_struct_no_us(reader, Strip, &ed->act_strip);
    BLO_read_struct_no_us(reader, Strip, &ed->current_meta_strip);
#ifdef WITH_SEQUENCER
    ed->runtime = MEM_new<seq::EditingRuntime>(__func__);
#else
    ed->runtime = nullptr;
#endif

    /* recursive link sequences, lb will be correctly initialized */
    link_recurs_seq(reader, &ed->seqbase);

    /* Read in sequence member data. */
#ifdef WITH_SEQUENCER
    seq::blend_read(reader, &ed->seqbase);
#endif
    BLO_read_struct_list(reader, SeqTimelineChannel, &ed->channels);

    /* stack */
    BLO_read_struct_list(reader, MetaStack, &(ed->metastack));

    for (MetaStack &ms : ed->metastack) {
      BLO_read_struct(reader, Strip, &ms.parent_strip);

      BLO_read_struct_no_us(reader, Strip, &ms.old_strip);
    }
  }

  /* Runtime */
  sce->r.mode &= ~R_NO_CAMERA_SWITCH;

  BLK_time_markers_blend_read(reader, sce->markers);

  BLO_read_struct_list(reader, TransformOrientation, &(sce->transform_spaces));
  BLO_read_struct_list(reader, SceneRenderLayer, &(sce->r.layers));
  BLO_read_struct_list(reader, SceneRenderView, &(sce->r.views));

  for (SceneRenderLayer &srl : sce->r.layers) {
    BLO_read_struct(reader, IDProperty, &srl.prop);
    IDP_BlendDataRead(reader, &srl.prop);
    BLO_read_struct_list(reader, FreestyleModuleConfig, &(srl.freestyleConfig.modules));
    BLO_read_struct_list(reader, FreestyleLineSet, &(srl.freestyleConfig.linesets));
  }

  BLK_color_managed_view_settings_blend_read_data(reader, &sce->view_settings);
  BLK_image_format_blend_read_data(reader, &sce->r.im_format);
  BLK_image_format_blend_read_data(reader, &sce->r.bake.im_format);

  BLO_read_struct(reader, RigidBodyWorld, &sce->rigidbody_world);
  RigidBodyWorld *rbw = sce->rigidbody_world;
  if (rbw) {
    BLO_read_struct(reader, RigidBodyWorld_Shared, &rbw->shared);

    if (rbw->shared == nullptr) {
      /* Link deprecated caches if they exist, so we can use them for versioning.
       * We should only do this when rbw->shared == nullptr, because those pointers
       * are always set (for compatibility with older Blenders). We mustn't link
       * the same pointcache twice. */
      BLK_ptcache_blend_read_data(reader, &rbw->ptcaches, &rbw->pointcache, false);

      /* make sure simulation starts from the beginning after loading file */
      if (rbw->pointcache) {
        rbw->ltime = float(rbw->pointcache->startframe);
      }
    }
    else {
      /* link caches */
      BLK_ptcache_blend_read_data(reader, &rbw->shared->ptcaches, &rbw->shared->pointcache, false);

      /* make sure simulation starts from the beginning after loading file */
      if (rbw->shared->pointcache) {
        rbw->ltime = float(rbw->shared->pointcache->startframe);
      }
    }

    BLK_rigidbody_world_init_runtime(rbw);
    rbw->objects = nullptr;
    rbw->numbodies = 0;

    /* set effector weights */
    BLO_read_struct(reader, EffectorWeights, &rbw->effector_weights);
    if (!rbw->effector_weights) {
      rbw->effector_weights = BLK_effector_add_weights(nullptr);
    }
  }

  BLO_read_struct(reader, PreviewImage, &sce->preview);
  BLK_previewimg_blend_read(reader, sce->preview);

  BLK_curvemapping_blend_read(reader, &sce->r.mblur_shutter_curve);

  /* insert into global old-new map for reading without UI (link_global accesses it again) */
  BLO_read_glob_list(reader, &sce->view_layers);
  for (ViewLayer &view_layer : sce->view_layers) {
    BLK_view_layer_blend_read_data(reader, &view_layer);
  }

  BLK_screen_view3d_shading_blend_read_data(reader, &sce->display.shading);

  BLO_read_struct(reader, IDProperty, &sce->layer_properties);
  IDP_BlendDataRead(reader, &sce->layer_properties);

  bke::compositor::read_effects(*sce, *reader);
}

/* patch for missing scene IDs, can't be in do-versions */
static void scene_blend_read_after_liblink(BlendLibReader *reader, ID *id)
{
  Scene *sce = reinterpret_cast<Scene *>(id);

  for (Base &base_legacy : sce->base.items_mutable()) {
    if (base_legacy.object == nullptr) {
      BLO_reportf_wrap(BLO_read_lib_reports(reader),
                       RPT_WARNING,
                       RPT_("LIB: object lost from scene: '%s'"),
                       sce->id.name + 2);
      BLD_remlink(&sce->base, &base_legacy);
      if (&base_legacy == sce->basact) {
        sce->basact = nullptr;
      }
      MEM_delete(&base_legacy);
    }
  }

  for (ViewLayer &view_layer : sce->view_layers) {
    BLK_view_layer_blend_read_after_liblink(reader, id, &view_layer);
  }

#ifdef USE_SETSCENE_CHECK
  if (sce->set != nullptr) {
    sce->flag |= SCE_READFILE_LIBLINK_NEED_SETSCENE_CHECK;
  }
#endif
  if (ID_IS_LINKED(sce)) {
    /* Linked scenes never have NLA tweak mode enabled. This works in concert with code in
     * BLK_animdata_blend_read_data, which also ensures that linked AnimData structs are never
     * linked in NLA tweak mode. */
    sce->flag &= ~SCE_NLA_EDIT_ON;
  }
}

static void scene_undo_preserve(BlendLibReader *reader, ID *id_new, ID *id_old)
{
  Scene *scene_new = id_cast<Scene *>(id_new);
  Scene *scene_old = id_cast<Scene *>(id_old);

  std::swap(scene_old->cursor, scene_new->cursor);
  if (scene_new->toolsettings != nullptr && scene_old->toolsettings != nullptr) {
    /* First try to restore ID pointers that can be and should be preserved (like brushes or
     * palettes), and counteract the swap of the whole ToolSettings structs below for the others
     * (like object ones). */
    scene_foreach_toolsettings(
        nullptr, scene_new->toolsettings, true, reader, scene_old->toolsettings);
    dna::shallow_swap(*scene_old->toolsettings, *scene_new->toolsettings);
  }
}

static void scene_lib_override_apply_post(ID *id_dst, ID * /*id_src*/)
{
  Scene *scene = id_cast<Scene *>(id_dst);

  if (scene->rigidbody_world != nullptr) {
    PTCacheID pid;
    BLK_ptcache_id_from_rigidbody(&pid, nullptr, scene->rigidbody_world);
    for (PointCache &point_cache : *pid.ptcaches) {
      point_cache.flag |= PTCACHE_FLAG_INFO_DIRTY;
    }
  }
}

IDTypeInfo IDType_ID_SCE = {
    .id_code = Scene::id_type,
    .id_filter = FILTER_ID_SCE,
    .dependencies_id_types = (FILTER_ID_OB | FILTER_ID_WO | FILTER_ID_SCE | FILTER_ID_MC |
                              FILTER_ID_MA | FILTER_ID_GR | FILTER_ID_TXT | FILTER_ID_LS |
                              FILTER_ID_MSK | FILTER_ID_SO | FILTER_ID_GD_LEGACY | FILTER_ID_BR |
                              FILTER_ID_PAL | FILTER_ID_IM | FILTER_ID_NT),
    .main_listbase_index = INDEX_ID_SCE,
    .struct_size = sizeof(Scene),
    .name = "Scene",
    .name_plural = N_("scenes"),
    .translation_context = BLDT_I18NCONTEXT_ID_SCENE,
    .flags = IDTYPE_FLAGS_NEVER_UNUSED,
    .asset_type_info = nullptr,

    .init_data = scene_init_data,
    .copy_data = scene_copy_data,
    .free_data = scene_free_data,
    /* For now default `BLK_lib_id_make_local_generic()` should work, may need more work though to
     * support all possible corner cases. */
    .make_local = nullptr,
    .foreach_id = scene_foreach_id,
    .foreach_cache = scene_foreach_cache,
    .foreach_path = scene_foreach_path,
    .foreach_working_space_color = scene_foreach_working_space_color,
    .foreach_asset_weak_reference = scene_foreach_asset_weak_reference,
    .owner_pointer_get = nullptr,

    .blend_write = scene_blend_write,
    .blend_read_data = scene_blend_read_data,
    .blend_read_after_liblink = scene_blend_read_after_liblink,

    .blend_read_undo_preserve = scene_undo_preserve,

    .lib_override_apply_post = scene_lib_override_apply_post,
};

/** \} */

/* -------------------------------------------------------------------- */
/** \name Scene member functions
 * \{ */

double Scene::frames_per_second() const
{
  return double(this->r.frs_sec) / double(this->r.frs_sec_base);
}

int Scene::playback_start() const
{
  if (this->r.flag & SCER_PRV_RANGE) {
    return this->r.psfra;
  }
  return this->r.sfra;
}

int Scene::playback_end() const
{
  if (this->r.flag & SCER_PRV_RANGE) {
    return this->r.pefra;
  }
  return this->r.efra;
}

/** \} */

const char *RE_engine_id_BLENDER_EEVEE = "BLENDER_EEVEE";
const char *RE_engine_id_BLENDER_EEVEE_NEXT = "BLENDER_EEVEE_NEXT";
const char *RE_engine_id_BLENDER_WORKBENCH = "BLENDER_WORKBENCH";
const char *RE_engine_id_CYCLES = "CYCLES";

static void remove_sequencer_fcurves(Scene *sce)
{
  std::optional<std::pair<animrig::Action *, animrig::Slot *>> action_and_slot =
      animrig::get_action_slot_pair(sce->id);
  if (!action_and_slot) {
    return;
  }

  animrig::Channelbag *channelbag = channelbag_for_action_slot(*action_and_slot->first,
                                                               action_and_slot->second->handle);
  if (!channelbag) {
    return;
  }

  /* Create a copy of the F-Curve pointers, so iteration is safe while they are removed. */
  Vector<FCurve *> fcurves = channelbag->fcurves();

  for (FCurve *fcurve : fcurves) {
    if (strstr(fcurve->rna_path().c_str(), "sequence_editor.strips_all")) {
      channelbag->fcurve_remove(*fcurve);
    }
  }
}

ToolSettings *BLK_toolsettings_copy(ToolSettings *toolsettings, const int flag)
{
  if (toolsettings == nullptr) {
    return nullptr;
  }
  ToolSettings *ts = MEM_dupalloc(toolsettings);
  if (toolsettings->vpaint) {
    ts->vpaint = MEM_dupalloc(toolsettings->vpaint);
    BLK_paint_copy(&toolsettings->vpaint->paint, &ts->vpaint->paint, flag);
  }
  if (toolsettings->wpaint) {
    ts->wpaint = MEM_dupalloc(toolsettings->wpaint);
    BLK_paint_copy(&toolsettings->wpaint->paint, &ts->wpaint->paint, flag);
  }
  if (toolsettings->sculpt) {
    ts->sculpt = MEM_dupalloc(toolsettings->sculpt);
    BLK_paint_copy(&toolsettings->sculpt->paint, &ts->sculpt->paint, flag);

    if (toolsettings->sculpt->automasking_cavity_curve) {
      ts->sculpt->automasking_cavity_curve = BLK_curvemapping_copy(
          toolsettings->sculpt->automasking_cavity_curve);
      BLK_curvemapping_init(ts->sculpt->automasking_cavity_curve);
    }

    if (toolsettings->sculpt->automasking_cavity_curve_op) {
      ts->sculpt->automasking_cavity_curve_op = BLK_curvemapping_copy(
          toolsettings->sculpt->automasking_cavity_curve_op);
      BLK_curvemapping_init(ts->sculpt->automasking_cavity_curve_op);
    }
  }
  if (toolsettings->uvsculpt.curve_distance_falloff) {
    ts->uvsculpt.curve_distance_falloff = BLK_curvemapping_copy(
        toolsettings->uvsculpt.curve_distance_falloff);
    BLK_curvemapping_init(ts->uvsculpt.curve_distance_falloff);
  }
  if (toolsettings->gp_paint) {
    ts->gp_paint = MEM_dupalloc(toolsettings->gp_paint);
    BLK_paint_copy(&toolsettings->gp_paint->paint, &ts->gp_paint->paint, flag);
  }
  if (toolsettings->gp_vertexpaint) {
    ts->gp_vertexpaint = MEM_dupalloc(toolsettings->gp_vertexpaint);
    BLK_paint_copy(&toolsettings->gp_vertexpaint->paint, &ts->gp_vertexpaint->paint, flag);
  }
  if (toolsettings->gp_sculptpaint) {
    ts->gp_sculptpaint = MEM_dupalloc(toolsettings->gp_sculptpaint);
    BLK_paint_copy(&toolsettings->gp_sculptpaint->paint, &ts->gp_sculptpaint->paint, flag);
  }
  if (toolsettings->gp_weightpaint) {
    ts->gp_weightpaint = MEM_dupalloc(toolsettings->gp_weightpaint);
    BLK_paint_copy(&toolsettings->gp_weightpaint->paint, &ts->gp_weightpaint->paint, flag);
  }
  if (toolsettings->curves_sculpt) {
    ts->curves_sculpt = MEM_dupalloc(toolsettings->curves_sculpt);
    BLK_paint_copy(&toolsettings->curves_sculpt->paint, &ts->curves_sculpt->paint, flag);
  }

  /* Color jitter curves in unified paint settings. */
  ts->unified_paint_settings.curve_rand_hue = BLK_curvemapping_copy(
      toolsettings->unified_paint_settings.curve_rand_hue);
  ts->unified_paint_settings.curve_rand_saturation = BLK_curvemapping_copy(
      toolsettings->unified_paint_settings.curve_rand_saturation);
  ts->unified_paint_settings.curve_rand_value = BLK_curvemapping_copy(
      toolsettings->unified_paint_settings.curve_rand_value);

  BLK_paint_copy(&toolsettings->imapaint.paint, &ts->imapaint.paint, flag);
  ts->particle.paintcursor = nullptr;
  ts->particle.scene = nullptr;
  ts->particle.object = nullptr;

  /* duplicate Grease Pencil interpolation curve */
  ts->gp_interpolate.custom_ipo = BLK_curvemapping_copy(toolsettings->gp_interpolate.custom_ipo);
  /* Duplicate Grease Pencil multi-frame falloff. */
  ts->gp_sculpt.cur_falloff = BLK_curvemapping_copy(toolsettings->gp_sculpt.cur_falloff);
  ts->gp_sculpt.cur_primitive = BLK_curvemapping_copy(toolsettings->gp_sculpt.cur_primitive);

  ts->custom_bevel_profile_preset = BLK_curveprofile_copy(
      toolsettings->custom_bevel_profile_preset);

#ifdef WITH_SEQUENCER
  ts->sequencer_tool_settings = seq::tool_settings_copy(toolsettings->sequencer_tool_settings);
#else
  ts->sequencer_tool_settings = nullptr;
#endif
  return ts;
}

void BLK_toolsettings_free(ToolSettings *toolsettings)
{
  if (toolsettings == nullptr) {
    return;
  }
  if (toolsettings->vpaint) {
    BLK_paint_free(&toolsettings->vpaint->paint);
    MEM_delete(toolsettings->vpaint);
  }
  if (toolsettings->wpaint) {
    BLK_paint_free(&toolsettings->wpaint->paint);
    MEM_delete(toolsettings->wpaint);
  }
  if (toolsettings->sculpt) {
    if (toolsettings->sculpt->automasking_cavity_curve) {
      BLK_curvemapping_free(toolsettings->sculpt->automasking_cavity_curve);
    }
    if (toolsettings->sculpt->automasking_cavity_curve_op) {
      BLK_curvemapping_free(toolsettings->sculpt->automasking_cavity_curve_op);
    }

    BLK_paint_free(&toolsettings->sculpt->paint);
    MEM_delete(toolsettings->sculpt);
  }
  if (toolsettings->uvsculpt.curve_distance_falloff) {
    BLK_curvemapping_free(toolsettings->uvsculpt.curve_distance_falloff);
  }
  if (toolsettings->gp_paint) {
    BLK_paint_free(&toolsettings->gp_paint->paint);
    MEM_delete(toolsettings->gp_paint);
  }
  if (toolsettings->gp_vertexpaint) {
    BLK_paint_free(&toolsettings->gp_vertexpaint->paint);
    MEM_delete(toolsettings->gp_vertexpaint);
  }
  if (toolsettings->gp_sculptpaint) {
    BLK_paint_free(&toolsettings->gp_sculptpaint->paint);
    MEM_delete(toolsettings->gp_sculptpaint);
  }
  if (toolsettings->gp_weightpaint) {
    BLK_paint_free(&toolsettings->gp_weightpaint->paint);
    MEM_delete(toolsettings->gp_weightpaint);
  }
  if (toolsettings->curves_sculpt) {
    BLK_paint_free(&toolsettings->curves_sculpt->paint);
    MEM_delete(toolsettings->curves_sculpt);
  }
  BLK_paint_free(&toolsettings->imapaint.paint);

  /* Color jitter curves in unified paint settings. */
  if (toolsettings->unified_paint_settings.curve_rand_hue) {
    BLK_curvemapping_free(toolsettings->unified_paint_settings.curve_rand_hue);
  }
  if (toolsettings->unified_paint_settings.curve_rand_saturation) {
    BLK_curvemapping_free(toolsettings->unified_paint_settings.curve_rand_saturation);
  }
  if (toolsettings->unified_paint_settings.curve_rand_value) {
    BLK_curvemapping_free(toolsettings->unified_paint_settings.curve_rand_value);
  }

  /* free Grease Pencil interpolation curve */
  if (toolsettings->gp_interpolate.custom_ipo) {
    BLK_curvemapping_free(toolsettings->gp_interpolate.custom_ipo);
  }
  /* free Grease Pencil multi-frame falloff curve */
  if (toolsettings->gp_sculpt.cur_falloff) {
    BLK_curvemapping_free(toolsettings->gp_sculpt.cur_falloff);
  }
  if (toolsettings->gp_sculpt.cur_primitive) {
    BLK_curvemapping_free(toolsettings->gp_sculpt.cur_primitive);
  }

  if (toolsettings->custom_bevel_profile_preset) {
    BLK_curveprofile_free(toolsettings->custom_bevel_profile_preset);
  }

  if (toolsettings->sequencer_tool_settings) {
#ifdef WITH_SEQUENCER
    seq::tool_settings_free(toolsettings->sequencer_tool_settings);
#else
    MEM_delete_void(static_cast<void *>(toolsettings->sequencer_tool_settings));
    toolsettings->sequencer_tool_settings = nullptr;
#endif
  }

  MEM_delete(toolsettings);
}

void BLK_scene_copy_data_eevee(Scene *sce_dst, const Scene *sce_src)
{
  /* Copy eevee data between scenes. */
  sce_dst->eevee = dna::shallow_copy(sce_src->eevee);
}

Scene *BLK_scene_duplicate(Main *bmain,
                           Scene *sce,
                           eSceneCopyMethod type,
                           eDupli_ID_Flags duplicate_flags,
                           /*eLibIDDuplicateFlags*/ uint duplicate_options)
{
  Scene *sce_copy;

  /* TODO: this should/could most likely be replaced by call to more generic code at some point...
   * But for now, let's keep it well isolated here. */
  if (type == SCE_COPY_EMPTY) {
    ListBaseT<SceneRenderView> rv;

    sce_copy = BLK_scene_add(bmain, sce->id.name + 2);

    rv = sce_copy->r.views;
    BLK_curvemapping_free_data(&sce_copy->r.mblur_shutter_curve);
    sce_copy->r = dna::shallow_copy(sce->r);
    sce_copy->r.views = rv;
    sce_copy->unit = sce->unit;
    sce_copy->physics_settings = sce->physics_settings;
    sce_copy->audio = sce->audio;
    BLK_scene_copy_data_eevee(sce_copy, sce);

    if (sce->id.properties) {
      sce_copy->id.properties = IDP_CopyProperty(sce->id.properties);
    }
    if (sce->id.system_properties) {
      sce_copy->id.system_properties = IDP_CopyProperty(sce->id.system_properties);
    }

    BLK_sound_destroy_scene(sce_copy);

    /* copy color management settings */
    BLK_color_managed_display_settings_copy(&sce_copy->display_settings, &sce->display_settings);
    BLK_color_managed_view_settings_copy(&sce_copy->view_settings, &sce->view_settings);
    BLK_color_managed_colorspace_settings_copy(&sce_copy->sequencer_colorspace_settings,
                                               &sce->sequencer_colorspace_settings);

    BLK_image_format_copy(&sce_copy->r.im_format, &sce->r.im_format);
    BLK_image_format_copy(&sce_copy->r.bake.im_format, &sce->r.bake.im_format);

    BLK_curvemapping_copy_data(&sce_copy->r.mblur_shutter_curve, &sce->r.mblur_shutter_curve);

    /* viewport display settings */
    sce_copy->display = sce->display;

    /* tool settings */
    BLK_toolsettings_free(sce_copy->toolsettings);
    sce_copy->toolsettings = BLK_toolsettings_copy(sce->toolsettings, 0);

    /* grease pencil */
    sce_copy->gpd = nullptr;

    sce_copy->preview = nullptr;

    return sce_copy;
  }

  /* Scene duplication is always root of duplication currently, and so `is_root_id` is always true.
   *
   * Keep `is_root_id` around though, as this allows the rest of the duplication code to stay in
   * sync with the layout and behavior as the other duplicate functions (see e.g.
   * #BLK_collection_duplicate or #BLK_object_duplicate).
   *
   * TODO: At some point it would be nice to deduplicate this logic and move common behavior into
   * generic ID management code, with IDType callbacks for specific duplication behavior only. */
  const bool is_subprocess = (duplicate_options & LIB_ID_DUPLICATE_IS_SUBPROCESS) != 0;
  const bool is_root_id = (duplicate_options & LIB_ID_DUPLICATE_IS_ROOT_ID) != 0;
  const int copy_flags = LIB_ID_COPY_DEFAULT;

  if (!is_subprocess) {
    BLK_main_id_newptr_and_tag_clear(bmain);
  }

  if (is_root_id) {
    /* In case root duplicated ID is linked, assume we want to get a local copy of it and
     * duplicate all expected linked data. */
    if (ID_IS_LINKED(sce)) {
      duplicate_flags = (duplicate_flags | USER_DUP_LINKED_ID);
    }
  }

  if (is_subprocess) {
    if (sce->id.newid != nullptr) {
      return id_cast<Scene *>(sce->id.newid);
    }
    sce_copy = id_cast<Scene *>(
        BLK_id_copy_for_duplicate(bmain, id_cast<ID *>(sce), duplicate_flags, copy_flags));
  }
  else {
    BLD_assert(sce->id.newid == nullptr);
    sce_copy = id_cast<Scene *>(BLK_id_copy(bmain, id_cast<ID *>(sce)));
    id_us_min(&sce_copy->id);
    /* Usages of the duplicated scene also need to be remapped in new duplicated IDs. */
    ID_NEW_SET(sce, sce_copy);

    /* In subprocesses, action data is duplicated in `BLK_id_copy_for_duplicate`, match that: */
    BLK_animdata_duplicate_id_action(bmain, &sce_copy->id, duplicate_flags);
  }
  id_us_ensure_real(&sce_copy->id);

  /* Extra actions, most notably SCE_FULL_COPY also duplicates several 'children' datablocks. */

  /* Exception for the compositor; Before 5.0, creating a linked copy of the scene created a new
   * compositing node tree with a Render Layers node that referred to the new scene.
   * To preserve this behavior, we make a full copy when creating a linked copy as well as a full
   * copy of the scene.*/
  for (SceneCompositorEffect &effect : sce->compositor_effects) {
    BLK_id_copy_for_duplicate(
        bmain, reinterpret_cast<ID *>(effect.node_group), duplicate_flags, copy_flags);
  }

  if (type == SCE_COPY_FULL) {
    /* Copy Freestyle LineStyle datablocks. */
    for (ViewLayer &view_layer_dst : sce_copy->view_layers) {
      for (FreestyleLineSet &lineset : view_layer_dst.freestyle_config.linesets) {
        BLK_id_copy_for_duplicate(
            bmain, id_cast<ID *>(lineset.linestyle), duplicate_flags, copy_flags);
      }
    }

    /* Full copy of world (included animations) */
    BLK_id_copy_for_duplicate(bmain, id_cast<ID *>(sce->world), duplicate_flags, copy_flags);

    /* Full copy of GreasePencil. */
    BLK_id_copy_for_duplicate(bmain, id_cast<ID *>(sce->gpd), duplicate_flags, copy_flags);

    /* Deep-duplicate collections and objects (using preferences' settings for which sub-data to
     * duplicate along the object itself). */
    BLK_collection_duplicate(bmain,
                             nullptr,
                             nullptr,
                             sce_copy->master_collection,
                             duplicate_flags,
                             LIB_ID_DUPLICATE_IS_SUBPROCESS);

    /* Rigid body world collections may not be instantiated as scene's collections, ensure they
     * also get properly duplicated. */
    if (sce_copy->rigidbody_world != nullptr) {
      if (sce_copy->rigidbody_world->group != nullptr) {
        BLK_collection_duplicate(bmain,
                                 nullptr,
                                 nullptr,
                                 sce_copy->rigidbody_world->group,
                                 duplicate_flags,
                                 LIB_ID_DUPLICATE_IS_SUBPROCESS);
      }
      if (sce_copy->rigidbody_world->constraints != nullptr) {
        BLK_collection_duplicate(bmain,
                                 nullptr,
                                 nullptr,
                                 sce_copy->rigidbody_world->constraints,
                                 duplicate_flags,
                                 LIB_ID_DUPLICATE_IS_SUBPROCESS);
      }
    }

    /* Duplicate receiver and blocker collections from the light linking settings.
     * If light linking used a collection from a scene collection, the light linking will end up
     * using the same duplicated collection as the scene collection.
     * If light linking used its own collection (outside any scene collection), the collection
     * will be duplicated, and the objects inside this collection will be remapped to the objects
     * from the duplicated scene. */
    FOREACH_SCENE_OBJECT_BEGIN (sce_copy, object) {
      if (!object->light_linking) {
        continue;
      }
      if (object->light_linking->receiver_collection) {
        BLK_collection_duplicate(bmain,
                                 nullptr,
                                 nullptr,
                                 object->light_linking->receiver_collection,
                                 duplicate_flags,
                                 LIB_ID_DUPLICATE_IS_SUBPROCESS);
      }
      if (object->light_linking->blocker_collection) {
        BLK_collection_duplicate(bmain,
                                 nullptr,
                                 nullptr,
                                 object->light_linking->blocker_collection,
                                 duplicate_flags,
                                 LIB_ID_DUPLICATE_IS_SUBPROCESS);
      }
    }
    FOREACH_SCENE_OBJECT_END;
  }
  else {
    /* Remove sequencer if not full copy */
    /* XXX Why in Hell? :/ */
    remove_sequencer_fcurves(sce_copy);
#ifdef WITH_SEQUENCER
    seq::editing_free(sce_copy, true);
#else
    sequencer_editing_free_file_data(sce_copy);
#endif
  }

  /* The final step is to ensure that all of the newly duplicated IDs are used by other newly
   * duplicated IDs, and some standard cleanup & updates. */
  if (!is_subprocess) {
    /* This code will follow into all ID links using an ID tagged with ID_TAG_NEW. */
    /* Unfortunate, but with some types (e.g. meshes), an object is considered in Edit mode if
     * its obdata contains edit mode runtime data. This can be the case of all newly duplicated
     * objects, as even though duplicate code move the object back in Object mode, they are still
     * using the original obdata ID, leading to them being falsely detected as being in Edit
     * mode, and therefore not remapping their obdata to the newly duplicated one. See #139715.
     */
    BLK_libblock_relink_to_newid(
        bmain, &sce_copy->id, ID_REMAP_FORCE_OBDATA_IN_EDITMODE | ID_REMAP_SKIP_USER_CLEAR);

#ifndef NDEBUG
    /* Call to `BLK_libblock_relink_to_newid` above is supposed to have cleared all those
     * flags. */
    ID *id_iter;
    FOREACH_MAIN_ID_BEGIN (bmain, id_iter) {
      BLD_assert((id_iter->tag & ID_TAG_NEW) == 0);
    }
    FOREACH_MAIN_ID_END;
#endif

    /* Cleanup. */
    BLK_main_id_newptr_and_tag_clear(bmain);

    BLK_main_collection_sync(bmain);
  }

  return sce_copy;
}

void BLK_scene_groups_relink(Scene *sce)
{
  if (sce->rigidbody_world) {
    BLK_rigidbody_world_groups_relink(sce->rigidbody_world);
  }
}

bool BLK_scene_can_be_removed(const Main *bmain, const Scene *scene)
{
  /* Linked scenes can always be removed. */
  if (ID_IS_LINKED(scene)) {
    return true;
  }
  /* Local scenes can only be removed, when there is at least one local scene left. */
  for (Scene &other_scene : bmain->scenes) {
    if (ID_IS_LINKED(&other_scene)) {
      /* Once the first linked scene is reached, there is no more local ones to check, so at this
       * point there is no other local scene and the given one cannot be deleted. */
      break;
    }
    if (&other_scene != scene) {
      return true;
    }
  }
  return false;
}

Scene *BLK_scene_find_replacement(const Main &bmain,
                                  const Scene &scene,
                                  FunctionRef<bool(const Scene &scene)> scene_validate_cb)
{
  UNUSED_VARS_NDEBUG(bmain);
  BLD_assert(BLD_findindex(&bmain.scenes, &scene) >= 0);

  /* Simply return a closest neighbor scene, unless a validate callback is provided and it rejects
   * the iterated scene. */
  for (Scene *scene_iter = static_cast<Scene *>(scene.id.prev); scene_iter != nullptr;
       scene_iter = static_cast<Scene *>(scene_iter->id.prev))
  {
    if (scene_validate_cb && !scene_validate_cb(*scene_iter)) {
      continue;
    }
    return scene_iter;
  }

  for (Scene *scene_iter = static_cast<Scene *>(scene.id.next); scene_iter != nullptr;
       scene_iter = static_cast<Scene *>(scene_iter->id.next))
  {
    if (scene_validate_cb && !scene_validate_cb(*scene_iter)) {
      continue;
    }
    return scene_iter;
  }

  return nullptr;
}

Scene *BLK_scene_add(Main *bmain, const char *name)
{
  Scene *sce = BLK_id_new<Scene>(bmain, name);
  id_us_min(&sce->id);
  id_us_ensure_real(&sce->id);

  return sce;
}

bool BLK_scene_object_find(const Main &bmain, Scene *scene, Object *ob)
{
  for (ViewLayer &view_layer : scene->view_layers) {
    BLK_view_layer_synced_ensure(bmain, scene, &view_layer);
    if (BLD_findptr(BLK_view_layer_object_bases_get(&view_layer), ob, offsetof(Base, object))) {
      return true;
    }
  }
  return false;
}

Object *BLK_scene_object_find_by_name(const Main &bmain, const Scene *scene, const char *name)
{
  for (ViewLayer &view_layer : scene->view_layers) {
    BLK_view_layer_synced_ensure(bmain, scene, &view_layer);
    for (Base &base : *BLK_view_layer_object_bases_get(&view_layer)) {
      if (STREQ(base.object->id.name + 2, name)) {
        return base.object;
      }
    }
  }
  return nullptr;
}

void BLK_scene_set_background(Main *bmain, Scene *scene)
{
  /* check for cyclic sets, for reading old files but also for definite security (py?) */
  BLK_scene_validate_setscene(bmain, scene);

  /* Deselect objects (for data select). */
  for (Object &ob : bmain->objects) {
    ob.flag &= ~OB_SELECT;
  }

  /* copy layers and flags from bases to objects */
  for (ViewLayer &view_layer : scene->view_layers) {
    BLK_view_layer_synced_ensure(*bmain, scene, &view_layer);
    for (Base &base : *BLK_view_layer_object_bases_get(&view_layer)) {
      /* collection patch... */
      BLK_scene_object_base_flag_sync_from_base(&base);
    }
  }
  /* No full animation update, this to enable render code to work
   * (render code calls own animation updates). */
}

Scene *BLK_scene_set_name(Main *bmain, const char *name)
{
  Scene *sce = id_cast<Scene *>(BLK_libblock_find_name(bmain, ID_SCE, name));
  if (sce) {
    BLK_scene_set_background(bmain, sce);
    printf("Scene switch for render: '%s' in file: '%s'\n", name, BLK_main_blendfile_path(bmain));
    return sce;
  }

  printf("Can't find scene: '%s' in file: '%s'\n", name, BLK_main_blendfile_path(bmain));
  return nullptr;
}

int BLK_scene_base_iter_next(
    Depsgraph *depsgraph, SceneBaseIter *iter, Scene **scene, int val, Base **base, Object **ob)
{
  bool run_again = true;

  const Main *bmain = depsgraph ? DEG_get_bmain(depsgraph) : nullptr;

  /* init */
  if (val == 0) {
    iter->phase = F_START;
    iter->dupob = nullptr;
    iter->dupob_index = -1;
    iter->duplilist.clear();
    iter->dupli_refob = nullptr;
  }
  else {
    /* run_again is set when a duplilist has been ended */
    while (run_again) {
      run_again = false;

      /* the first base */
      if (iter->phase == F_START) {
        ViewLayer *view_layer = (depsgraph) ? DEG_get_evaluated_view_layer(depsgraph) :
                                              BLK_view_layer_context_active_PLACEHOLDER(*scene);
        if (bmain) {
          BLK_view_layer_synced_ensure(*bmain, *scene, view_layer);
        }
        else {
          BLD_assert(BLK_view_layer_is_synced(*view_layer));
        }
        *base = BLK_view_layer_object_bases_get(view_layer)->first();
        if (*base) {
          *ob = (*base)->object;
          iter->phase = F_SCENE;
        }
        else {
          /* exception: empty scene layer */
          while ((*scene)->set) {
            (*scene) = (*scene)->set;
            ViewLayer *view_layer_set = BLK_view_layer_default_render(*scene);
            if (bmain) {
              BLK_view_layer_synced_ensure(*bmain, *scene, view_layer_set);
            }
            else {
              BLD_assert(BLK_view_layer_is_synced(*view_layer_set));
            }
            ListBaseT<Base> *object_bases = BLK_view_layer_object_bases_get(view_layer_set);
            if (object_bases->first()) {
              *base = object_bases->first();
              *ob = (*base)->object;
              iter->phase = F_SCENE;
              break;
            }
          }
        }
      }
      else {
        if (*base && iter->phase != F_DUPLI) {
          *base = (*base)->next;
          if (*base) {
            *ob = (*base)->object;
          }
          else {
            if (iter->phase == F_SCENE) {
              /* (*scene) is finished, now do the set */
              while ((*scene)->set) {
                (*scene) = (*scene)->set;
                ViewLayer *view_layer_set = BLK_view_layer_default_render(*scene);
                if (bmain) {
                  BLK_view_layer_synced_ensure(*bmain, *scene, view_layer_set);
                }
                else {
                  BLD_assert(BLK_view_layer_is_synced(*view_layer_set));
                }
                ListBaseT<Base> *object_bases = BLK_view_layer_object_bases_get(view_layer_set);
                if (object_bases->first()) {
                  *base = object_bases->first();
                  *ob = (*base)->object;
                  break;
                }
              }
            }
          }
        }
      }

      if (*base == nullptr) {
        iter->phase = F_START;
      }
      else {
        if (iter->phase != F_DUPLI) {
          if (depsgraph && (*base)->object->transflag & OB_DUPLI) {
            /* Collections cannot be duplicated for meta-balls yet,
             * this enters eternal loop because of
             * makeDispListMBall getting called inside of collection_duplilist */
            if ((*base)->object->instance_collection == nullptr) {
              object_duplilist(depsgraph, (*base)->object, nullptr, iter->duplilist);

              iter->dupob = iter->duplilist.is_empty() ? nullptr : &iter->duplilist.first();
              iter->dupob_index = 0;

              if (!iter->dupob) {
                iter->duplilist.clear();
                iter->dupob_index = -1;
              }
              iter->dupli_refob = nullptr;
            }
          }
        }
        /* handle dupli's */
        if (iter->dupob) {
          (*base)->flag_legacy |= OB_FROMDUPLI;
          *ob = iter->dupob->ob;
          iter->phase = F_DUPLI;

          if (iter->dupli_refob != *ob) {
            if (iter->dupli_refob) {
              /* Restore previous object's real matrix. */
              copy_m4_m4(iter->dupli_refob->runtime->object_to_world.ptr(), iter->omat);
            }
            /* Backup new object's real matrix. */
            iter->dupli_refob = *ob;
            copy_m4_m4(iter->omat, iter->dupli_refob->object_to_world().ptr());
          }
          copy_m4_m4((*ob)->runtime->object_to_world.ptr(), iter->dupob->mat);

          if (++iter->dupob_index < iter->duplilist.size()) {
            iter->dupob = &iter->duplilist[iter->dupob_index];
          }
          else {
            iter->dupob = nullptr;
            iter->dupob_index = -1;
          }
        }
        else if (iter->phase == F_DUPLI) {
          iter->phase = F_SCENE;
          (*base)->flag_legacy &= ~OB_FROMDUPLI;

          if (iter->dupli_refob) {
            /* Restore last object's real matrix. */
            copy_m4_m4(iter->dupli_refob->runtime->object_to_world.ptr(), iter->omat);
            iter->dupli_refob = nullptr;
          }

          iter->duplilist.clear();
          run_again = true;
        }
      }
    }
  }

  return iter->phase;
}

bool BLK_scene_has_view_layer(const Scene *scene, const ViewLayer *layer)
{
  return BLD_findindex(&scene->view_layers, layer) != -1;
}

Scene *BLK_scene_find_from_collection(const Main *bmain, const Collection *collection)
{
  for (Scene &scene : bmain->scenes) {
    for (ViewLayer &layer : scene.view_layers) {
      if (BLK_view_layer_has_collection(&layer, collection)) {
        return &scene;
      }
    }
  }

  return nullptr;
}

Object *BLK_scene_camera_switch_find(const Scene *scene, const int time)
{
  if (scene->r.mode & R_NO_CAMERA_SWITCH) {
    return nullptr;
  }

  int frame = -(MAXFRAME + 1);
  int min_frame = MAXFRAME + 1;
  Object *camera = nullptr;
  Object *first_camera = nullptr;

  for (TimeMarker &m : scene->markers) {
    if (m.camera && (m.camera->visibility_flag & OB_HIDE_RENDER) == 0) {
      if ((m.frame <= time) && (m.frame > frame)) {
        camera = m.camera;
        frame = m.frame;

        if (frame == time) {
          break;
        }
      }

      if (m.frame < min_frame) {
        first_camera = m.camera;
        min_frame = m.frame;
      }
    }
  }

  if (camera == nullptr) {
    /* If there's no marker to the left of current frame,
     * use camera from left-most marker to solve all sort
     * of Schrodinger uncertainties.
     */
    return first_camera;
  }

  return camera;
}

bool BLK_scene_camera_switch_update(Scene *scene)
{
  Object *camera = BLK_scene_camera_switch_find(scene, int(BLK_scene_ctime_get(scene)));
  if (camera && (camera != scene->camera)) {
    scene->camera = camera;
    DEG_id_tag_update(&scene->id, ID_RECALC_SYNC_TO_EVAL | ID_RECALC_PARAMETERS);
    return true;
  }
  return false;
}

const char *BLK_scene_find_marker_name(const Scene *scene, int frame)
{
  const ListBaseT<TimeMarker> *markers = &scene->markers;
  const TimeMarker *m1, *m2;

  /* search through markers for match */
  for (m1 = markers->first(), m2 = markers->last(); m1 && m2; m1 = m1->next, m2 = m2->prev) {
    if (m1->frame == frame) {
      return m1->name;
    }

    if (m1 == m2) {
      break;
    }

    if (m2->frame == frame) {
      return m2->name;
    }
  }

  return nullptr;
}

const char *BLK_scene_find_last_marker_name(const Scene *scene, int frame)
{
  const TimeMarker *best_marker = nullptr;
  int best_frame = -MAXFRAME * 2;
  for (const TimeMarker &marker : scene->markers) {
    if (marker.frame == frame) {
      return marker.name;
    }

    if (marker.frame > best_frame && marker.frame < frame) {
      best_marker = &marker;
      best_frame = marker.frame;
    }
  }

  return best_marker ? best_marker->name : nullptr;
}

float BLK_scene_frame_snap_by_seconds(const Scene *scene,
                                      const double interval_in_seconds,
                                      const float frame)
{
  BLD_assert(interval_in_seconds > 0);
  BLD_assert(scene->frames_per_second() > 0);

  const double interval_in_frames = scene->frames_per_second() * interval_in_seconds;
  const double second_prev = interval_in_frames * floor(frame / interval_in_frames);
  const double second_next = second_prev + ceil(interval_in_frames);
  const double delta_prev = frame - second_prev;
  const double delta_next = second_next - frame;
  return float((delta_prev < delta_next) ? second_prev : second_next);
}

void BLK_scene_remove_rigidbody_object(Main *bmain, Scene *scene, Object *ob, const bool free_us)
{
  /* remove rigid body constraint from world before removing object */
  if (ob->rigidbody_constraint) {
    BLK_rigidbody_remove_constraint(bmain, scene, ob, free_us);
  }
  /* remove rigid body object from world before removing object */
  if (ob->rigidbody_object) {
    BLK_rigidbody_remove_object(bmain, scene, ob, free_us);
  }
}

bool BLK_scene_validate_setscene(Main *bmain, Scene *sce)
{
  Scene *sce_iter;
  int a, totscene;

  if (sce->set == nullptr) {
    return true;
  }
  totscene = bmain->scenes.count();

  for (a = 0, sce_iter = sce; sce_iter->set; sce_iter = sce_iter->set, a++) {
    /* more iterations than scenes means we have a cycle */
    if (a > totscene) {
      /* The tested scene gets zeroed, that's typically current scene. */
      sce->set = nullptr;
      return false;
    }
  }

  return true;
}

float BLK_scene_ctime_get(const Scene *scene)
{
  return BLK_scene_frame_to_ctime(scene, scene->r.cfra);
}

float BLK_scene_frame_to_ctime(const Scene *scene, const int frame)
{
  float ctime = frame;
  ctime += scene->r.subframe;
  ctime *= scene->r.framelen;

  return ctime;
}

float BLK_scene_frame_get(const Scene *scene)
{
  return scene->r.cfra + scene->r.subframe;
}

void BLK_scene_frame_set(Scene *scene, float frame)
{
  double intpart;
  scene->r.subframe = modf(double(frame), &intpart);
  scene->r.cfra = int(intpart);
}

ScenePlaybackRange BLK_scene_get_playback_range(const Scene *scene)
{
  if (scene->r.flag & SCER_PRV_RANGE) {
    return {scene->r.psfra, scene->r.pefra};
  }
  return {scene->r.sfra, scene->r.efra};
}

void BLK_scene_frame_clamp_for_playback(Scene *scene, const bool is_playing_forward)
{
  const ScenePlaybackRange range = BLK_scene_get_playback_range(scene);
  /* To avoid a flicker to the last frame, reset the current frame to the start of the playback
   * range relative to the playback direction. */
  if (is_playing_forward) {
    if (scene->r.cfra > range.end_frame) {
      scene->r.cfra = range.start_frame;
    }
  }
  else {
    if (scene->r.cfra < range.start_frame) {
      scene->r.cfra = range.end_frame;
    }
  }
  if (!(scene->r.flag & SCER_ALLOW_PREROLL)) {
    scene->r.cfra = clamp_i(scene->r.cfra, range.start_frame, range.end_frame);
  }
}

/* -------------------------------------------------------------------- */
/** \name Scene Orientation Slots
 * \{ */

TransformOrientationSlot *BLK_scene_orientation_slot_get(Scene *scene, int slot_index)
{
  if ((scene->orientation_slots[slot_index].flag & SELECT) == 0) {
    slot_index = SCE_ORIENT_DEFAULT;
  }
  return &scene->orientation_slots[slot_index];
}

TransformOrientationSlot *BLK_scene_orientation_slot_get_from_flag(Scene *scene, int flag)
{
  BLD_assert(flag && !(flag & ~(V3D_GIZMO_SHOW_OBJECT_TRANSLATE | V3D_GIZMO_SHOW_OBJECT_ROTATE |
                                V3D_GIZMO_SHOW_OBJECT_SCALE)));
  int slot_index = SCE_ORIENT_DEFAULT;
  if (flag & V3D_GIZMO_SHOW_OBJECT_TRANSLATE) {
    slot_index = SCE_ORIENT_TRANSLATE;
  }
  else if (flag & V3D_GIZMO_SHOW_OBJECT_ROTATE) {
    slot_index = SCE_ORIENT_ROTATE;
  }
  else if (flag & V3D_GIZMO_SHOW_OBJECT_SCALE) {
    slot_index = SCE_ORIENT_SCALE;
  }
  return BLK_scene_orientation_slot_get(scene, slot_index);
}

void BLK_scene_orientation_slot_set_index(TransformOrientationSlot *orient_slot, int orientation)
{
  const bool is_custom = orientation >= V3D_ORIENT_CUSTOM;
  orient_slot->type = is_custom ? V3D_ORIENT_CUSTOM : orientation;
  orient_slot->index_custom = is_custom ? (orientation - V3D_ORIENT_CUSTOM) : -1;
}

int BLK_scene_orientation_slot_get_index(const TransformOrientationSlot *orient_slot)
{
  return (orient_slot->type == V3D_ORIENT_CUSTOM) ?
             (orient_slot->type + orient_slot->index_custom) :
             orient_slot->type;
}

int BLK_scene_orientation_get_index(Scene *scene, int slot_index)
{
  TransformOrientationSlot *orient_slot = BLK_scene_orientation_slot_get(scene, slot_index);
  return BLK_scene_orientation_slot_get_index(orient_slot);
}

int BLK_scene_orientation_get_index_from_flag(Scene *scene, int flag)
{
  TransformOrientationSlot *orient_slot = BLK_scene_orientation_slot_get_from_flag(scene, flag);
  return BLK_scene_orientation_slot_get_index(orient_slot);
}

/** \} */

static bool check_rendered_viewport_visible(Main *bmain)
{
  wmWindowManager *wm = bmain->wm.first();
  for (const wmWindow &window : wm->windows) {
    const bScreen *screen = BLK_workspace_active_screen_get(window.workspace_hook);
    Scene *scene = window.scene;
    RenderEngineType *type = RE_engines_find(scene->r.engine);

    /* EEVEE and Workbench are not registered when WITH_DRAW_ENGINES is off. */
    if (type == nullptr || (type->flag & RE_INTERNAL) || !type->render) {
      continue;
    }

    for (ScrArea &area : screen->areabase) {
      View3D *v3d = area.spacedata.first_as<View3D>();
      if (area.spacetype != SPACE_VIEW3D) {
        continue;
      }
      if (v3d->shading.type == OB_RENDER) {
        return true;
      }
    }
  }
  return false;
}

/* TODO(@ideasman42): shouldn't we be able to use 'DEG_get_view_layer' here?
 * Currently this is nullptr on load, so don't. */
static void prepare_mesh_for_viewport_render(Main *bmain,
                                             const Scene *scene,
                                             ViewLayer *view_layer)
{
  /* This is needed to prepare mesh to be used by the render
   * engine from the viewport rendering. We do loading here
   * so all the objects which shares the same mesh datablock
   * are nicely tagged for update and updated.
   *
   * This makes it so viewport render engine doesn't need to
   * call loading of the edit data for the mesh objects.
   */
  BLK_view_layer_synced_ensure(*bmain, scene, view_layer);
  Object *obedit = BLK_view_layer_edit_object_get(view_layer);
  if (obedit) {
    if ((obedit->type == OB_MESH) &&
        ((obedit->id.recalc & ID_RECALC_ALL) || (obedit->data->recalc & ID_RECALC_ALL)))
    {
      if (check_rendered_viewport_visible(bmain)) {
        Mesh *mesh = id_cast<Mesh *>(obedit->data);
        BMesh *bm = BLK_editmesh_bmesh_get_for_write(mesh);
        BMeshToMeshParams params{};
        params.calc_object_remap = true;
        params.update_shapekey_indices = true;
        BM_mesh_bm_to_me(bmain, bm, mesh, &params);
        DEG_id_tag_update(&mesh->id, 0);
      }
    }
  }
}

void BLK_scene_update_sound(Depsgraph *depsgraph, Main *bmain)
{
  Scene *scene = DEG_get_evaluated_scene(depsgraph);
  const int recalc = scene->id.recalc;
  BLK_sound_ensure_scene(scene);
  if (recalc & ID_RECALC_FRAME_CHANGE) {
    BLK_sound_seek_scene(bmain, scene);
  }
  if (recalc & ID_RECALC_AUDIO_FPS) {
    BLK_sound_update_fps(bmain, scene);
  }
  if (recalc & ID_RECALC_AUDIO_VOLUME) {
    BLK_sound_set_scene_volume(scene, scene->audio.volume);
  }
  if (recalc & ID_RECALC_AUDIO_MUTE) {
    const bool is_mute = (DEG_get_mode(depsgraph) == DAG_EVAL_VIEWPORT) &&
                         (scene->audio.flag & AUDIO_MUTE);
    BLK_sound_mute_scene(scene, is_mute);
  }
  if (recalc & ID_RECALC_AUDIO_LISTENER) {
    BLK_sound_update_scene_listener(scene);
  }
  BLK_sound_update_scene(depsgraph, scene);
}

void BLK_scene_update_tag_audio_volume(Depsgraph * /*depsgraph*/, Scene *scene)
{
  BLD_assert(DEG_is_evaluated(scene));
  /* The volume is actually updated in BLK_scene_update_sound(), from either
   * scene_graph_update_tagged() or from BLK_scene_graph_update_for_newframe(). */
  scene->id.recalc |= ID_RECALC_AUDIO_VOLUME;
}

/* TODO(sergey): This actually should become view_layer_graph or so.
 * Same applies to update_for_newframe.
 *
 * If only_if_tagged is truth then the function will do nothing if the dependency graph is up
 * to date already.
 */
static void scene_graph_update_tagged(Depsgraph *depsgraph, Main *bmain, bool only_if_tagged)
{
  if (only_if_tagged && DEG_is_fully_evaluated(depsgraph)) {
    return;
  }

  Scene *scene = DEG_get_input_scene(depsgraph);
  ViewLayer *view_layer = DEG_get_input_view_layer(depsgraph);
  bool used_multiple_passes = false;

  bool run_callbacks = DEG_id_type_any_updated(depsgraph);
  if (run_callbacks) {
    BLK_callback_exec_id(bmain, &scene->id, BLK_CB_EVT_DEPSGRAPH_UPDATE_PRE);
  }

  /* Cannot limit this to the currently evaluated scene/view layer, as the depsgraph may have
   * dependencies on others, see e.g. #158225, which pulls in another scene. */
  /* TODO: If this becomes a performance issue, we'll likely have to find a way in the depsgraph
   * itself to gather all 'known' scenes, and ensure that their viewlayers / collections
   * hierarchies are in sync. */
  BLK_main_view_layers_synced_ensure(bmain);

  for (int pass = 0; pass < 2; pass++) {
    /* (Re-)build dependency graph if needed. */
    DEG_graph_relations_update(depsgraph);
    /* Uncomment this to check if graph was properly tagged for update. */
    // DEG_debug_graph_relations_validate(depsgraph, bmain, scene, view_layer);
    /* Flush editing data if needed. */
    prepare_mesh_for_viewport_render(bmain, scene, view_layer);
    /* Update all objects: drivers, matrices, etc. flags set
     * by depsgraph or manual, no layer check here, gets correct flushed. */
    DEG_evaluate_on_refresh(depsgraph, DEG_EVALUATE_SYNC_WRITEBACK_YES);
    /* Update sound system. */
    BLK_scene_update_sound(depsgraph, bmain);
    /* Notify python about depsgraph update. */
    if (run_callbacks) {
      BLK_callback_exec_id_depsgraph(
          bmain, &scene->id, depsgraph, BLK_CB_EVT_DEPSGRAPH_UPDATE_POST);

      /* It is possible that the custom callback modified scene and removed some IDs from the main
       * database. In this case DEG_editors_update() will crash because it iterates over all IDs
       * which depsgraph was built for.
       *
       * The solution is to update relations prior to this call, avoiding access to freed IDs.
       * Should be safe because relations update is supposed to preserve flags of all IDs which are
       * still a part of the dependency graph. If an ID is kicked out of the dependency graph it
       * should also be fine because when/if it's added to another dependency graph it will need to
       * be tagged for an update anyway.
       *
       * If there are no relations changed by the callback this call will do nothing. */
      DEG_graph_relations_update(depsgraph);
    }

    /* If user callback did not tag anything for update we can skip second iteration.
     * Otherwise we update scene once again, but without running callbacks to bring
     * scene to a fully evaluated state with user modifications taken into account. */
    if (DEG_is_fully_evaluated(depsgraph)) {
      break;
    }

    /* Clear recalc flags for second pass, but back them up for editors update. */
    const bool backup = true;
    DEG_ids_clear_recalc(depsgraph, backup);
    used_multiple_passes = true;
    run_callbacks = false;
  }

  /* Inform editors about changes, using recalc flags from both passes. */
  if (used_multiple_passes) {
    DEG_ids_restore_recalc(depsgraph);
  }
  const bool is_time_update = false;
  DEG_editors_update(depsgraph, is_time_update);

  const bool backup = false;
  DEG_ids_clear_recalc(depsgraph, backup);
}

void BLK_scene_graph_update_tagged(Depsgraph *depsgraph, Main *bmain)
{
  scene_graph_update_tagged(depsgraph, bmain, false);
}

void BLK_scene_graph_evaluated_ensure(Depsgraph *depsgraph, Main *bmain)
{
  scene_graph_update_tagged(depsgraph, bmain, true);
}

void BLK_scene_graph_update_for_newframe_ex(Depsgraph *depsgraph, const bool clear_recalc)
{
  Scene *scene = DEG_get_input_scene(depsgraph);
  Main *bmain = DEG_get_bmain(depsgraph);
  bool used_multiple_passes = false;

  /* Keep this first. */
  BLK_callback_exec_id(bmain, &scene->id, BLK_CB_EVT_FRAME_CHANGE_PRE);

  /* Cannot limit this to the currently evaluated scene/view layer, as the depsgraph may have
   * dependencies on others, see e.g. #158225, which pulls in another scene. */
  /* TODO: If this becomes a performance issue, we'll likely have to find a way in the depsgraph
   * itself to gather all 'known' scenes, and ensure that their viewlayers / collections
   * hierarchies are in sync. */
  BLK_main_view_layers_synced_ensure(bmain);

  for (int pass = 0; pass < 2; pass++) {
    /* Update animated image textures for particles, modifiers, gpu, etc,
     * call this at the start so modifiers with textures don't lag 1 frame.
     */
    BLK_image_editors_update_frame(bmain, scene->r.cfra);
    DEG_graph_relations_update(depsgraph);
    /* Update all objects: drivers, matrices, etc. flags set
     * by depsgraph or manual, no layer check here, gets correct flushed.
     *
     * NOTE: Only update for new frame on first iteration. Second iteration is for ensuring user
     * edits from callback are properly taken into account. Doing a time update on those would
     * lose any possible unkeyed changes made by the handler. */
    if (pass == 0) {
      const float frame = BLK_scene_frame_get(scene);
      DEG_evaluate_on_framechange(depsgraph, frame, DEG_EVALUATE_SYNC_WRITEBACK_YES);
    }
    else {
      DEG_evaluate_on_refresh(depsgraph, DEG_EVALUATE_SYNC_WRITEBACK_YES);
    }
    /* Update sound system animation. */
    BLK_scene_update_sound(depsgraph, bmain);

    /* Notify editors and python about recalc. */
    if (pass == 0) {
      BLK_callback_exec_id_depsgraph(bmain, &scene->id, depsgraph, BLK_CB_EVT_FRAME_CHANGE_POST);

      /* NOTE: Similar to this case in scene_graph_update_tagged(). Need to ensure that
       * DEG_editors_update() doesn't access freed memory of possibly removed ID. */
      DEG_graph_relations_update(depsgraph);
    }

    /* If user callback did not tag anything for update we can skip second iteration.
     * Otherwise we update scene once again, but without running callbacks to bring
     * scene to a fully evaluated state with user modifications taken into account. */
    if (DEG_is_fully_evaluated(depsgraph)) {
      break;
    }

    /* Clear recalc flags for second pass, but back them up for editors update. */
    const bool backup = true;
    DEG_ids_clear_recalc(depsgraph, backup);
    used_multiple_passes = true;
  }

  /* Inform editors about changes, using recalc flags from both passes. */
  if (used_multiple_passes) {
    DEG_ids_restore_recalc(depsgraph);
  }

  const bool is_time_update = true;
  DEG_editors_update(depsgraph, is_time_update);

  /* Clear recalc flags, can be skipped for example renderers that will read these
   * and clear the flags later. */
  if (clear_recalc) {
    const bool backup = false;
    DEG_ids_clear_recalc(depsgraph, backup);
  }
}

void BLK_scene_graph_update_for_newframe(Depsgraph *depsgraph)
{
  BLK_scene_graph_update_for_newframe_ex(depsgraph, true);
}

void BLK_scene_view_layer_graph_evaluated_ensure(Main *bmain, Scene *scene, ViewLayer *view_layer)
{
  Depsgraph *depsgraph = BLK_scene_ensure_depsgraph(bmain, scene, view_layer);
  DEG_make_active(depsgraph);
  BLK_scene_graph_update_tagged(depsgraph, bmain);
}

SceneRenderView *BLK_scene_add_render_view(Scene *sce, const char *name)
{
  if (!name) {
    name = DATA_("RenderView");
  }

  SceneRenderView *srv = MEM_new<SceneRenderView>(__func__);
  STRNCPY_UTF8(srv->name, name);
  BLD_uniquename(&sce->r.views,
                 srv,
                 DATA_("RenderView"),
                 '.',
                 offsetof(SceneRenderView, name),
                 sizeof(srv->name));
  BLD_addtail(&sce->r.views, srv);

  return srv;
}

bool BLK_scene_remove_render_view(Scene *scene, SceneRenderView *srv)
{
  const int act = BLD_findindex(&scene->r.views, srv);

  if (act == -1) {
    return false;
  }
  if (scene->r.views.first() == scene->r.views.last()) {
    /* ensure 1 view is kept */
    return false;
  }

  BLD_remlink(&scene->r.views, srv);
  MEM_delete(srv);

  scene->r.actview = 0;

  return true;
}

/* render simplification */

int get_render_subsurf_level(const RenderData *r, int lvl, bool for_render)
{
  if (r->mode & R_SIMPLIFY) {
    if (for_render) {
      return min_ii(r->simplify_subsurf_render, lvl);
    }

    return min_ii(r->simplify_subsurf, lvl);
  }

  return lvl;
}

int get_render_child_particle_number(const RenderData *r, int child_num, bool for_render)
{
  if (r->mode & R_SIMPLIFY) {
    if (for_render) {
      return int(r->simplify_particles_render * child_num);
    }

    return int(r->simplify_particles * child_num);
  }

  return child_num;
}

Base *_setlooper_base_step(const Main &bmain, Scene **sce_iter, ViewLayer *view_layer, Base *base)
{
  if (base && base->next) {
    /* Common case, step to the next. */
    return base->next;
  }
  if ((base == nullptr) && (view_layer != nullptr)) {
    /* First time looping, return the scenes first base. */
    /* For the first loop we should get the layer from workspace when available. */
    BLK_view_layer_synced_ensure(bmain, *sce_iter, view_layer);
    ListBaseT<Base> *object_bases = BLK_view_layer_object_bases_get(view_layer);
    if (object_bases->first()) {
      return object_bases->first();
    }
    /* No base on this scene layer. */
    goto next_set;
  }
  else {
  next_set:
    /* Reached the end, get the next base in the set. */
    while ((*sce_iter = (*sce_iter)->set)) {
      ViewLayer *view_layer_set = BLK_view_layer_default_render(*sce_iter);
      base = BLK_view_layer_object_bases_get(view_layer_set)->first();

      if (base) {
        return base;
      }
    }
  }

  return nullptr;
}

bool BLK_scene_use_shading_nodes_custom(Scene *scene)
{
  RenderEngineType *type = RE_engines_find(scene->r.engine);
  return (type && type->flag & RE_USE_SHADING_NODES_CUSTOM);
}

bool BLK_scene_use_spherical_stereo(Scene *scene)
{
  RenderEngineType *type = RE_engines_find(scene->r.engine);
  return (type && type->flag & RE_USE_SPHERICAL_STEREO);
}

bool BLK_scene_uses_blender_eevee(const Scene *scene)
{
  return STREQ(scene->r.engine, RE_engine_id_BLENDER_EEVEE);
}

bool BLK_scene_uses_blender_workbench(const Scene *scene)
{
  return STREQ(scene->r.engine, RE_engine_id_BLENDER_WORKBENCH);
}

bool BLK_scene_uses_cycles(const Scene *scene)
{
  return STREQ(scene->r.engine, RE_engine_id_CYCLES);
}

bool BLK_scene_uses_shader_previews(const Scene *scene)
{
  return BLK_scene_uses_blender_eevee(scene) || BLK_scene_uses_cycles(scene);
}

/* This enumeration has to match the one defined in the Cycles addon. */
enum eCyclesFeatureSet {
  CYCLES_FEATURES_SUPPORTED = 0,
  CYCLES_FEATURES_EXPERIMENTAL = 1,
};

void BLK_scene_base_flag_to_objects(const Main &bmain, const Scene *scene, ViewLayer *view_layer)
{
  BLK_view_layer_synced_ensure(bmain, scene, view_layer);
  for (Base &base : *BLK_view_layer_object_bases_get(view_layer)) {
    BLK_scene_object_base_flag_sync_from_base(&base);
  }
}

void BLK_scene_object_base_flag_sync_from_base(Base *base)
{
  Object *ob = base->object;
  ob->base_flag = base->flag;
}

void BLK_scene_disable_color_management(Scene *scene)
{
  ColorManagedDisplaySettings *display_settings = &scene->display_settings;
  ColorManagedViewSettings *view_settings = &scene->view_settings;
  const char *view;
  const char *none_display_name;

  none_display_name = IMB_colormanagement_display_get_none_name();

  STRNCPY_UTF8(display_settings->display_device, none_display_name);

  view = IMB_colormanagement_view_get_raw_or_default_name(display_settings->display_device);

  if (view) {
    STRNCPY_UTF8(view_settings->view_transform, view);
  }
}

bool BLK_scene_check_rigidbody_active(const Scene *scene)
{
  return scene && scene->rigidbody_world && scene->rigidbody_world->group &&
         !(scene->rigidbody_world->flag & RBW_FLAG_MUTED);
}

int BLK_render_num_threads(const RenderData *rd)
{
  int threads;

  /* override set from command line? */
  threads = BLD_system_num_threads_override_get();

  if (threads > 0) {
    return threads;
  }

  /* fixed number of threads specified in scene? */
  if (rd->mode & R_FIXED_THREADS) {
    threads = rd->threads;
  }
  else {
    threads = BLD_system_thread_count();
  }

  return max_ii(threads, 1);
}

int BLK_scene_num_threads(const Scene *scene)
{
  return BLK_render_num_threads(&scene->r);
}

void BLK_render_resolution(const RenderData *r, const bool use_crop, int *r_width, int *r_height)
{
  *r_width = (r->xsch * r->size) / 100;
  *r_height = (r->ysch * r->size) / 100;

  if (use_crop && (r->mode & R_BORDER) && (r->mode & R_CROP)) {
    /* Compute the difference between the integer bounds instead of multiplying by the float
     * border size directly to be consistent with how the render pipeline computes render size, see
     * for instance render_init_from_main. That's because difference in rounding and imprecisions
     * can cause off by one errors. */
    *r_width = int(r->border.xmax * *r_width) - int(r->border.xmin * *r_width);
    *r_height = int(r->border.ymax * *r_height) - int(r->border.ymin * *r_height);
  }
}

int BLK_render_preview_pixel_size(const RenderData *r)
{
  if (r->preview_pixel_size == 0) {
    return (U.pixelsize > 1.5f) ? 2 : 1;
  }
  return r->preview_pixel_size;
}

/******************** multiview *************************/

int BLK_scene_multiview_num_views_get(const RenderData *rd)
{
  int totviews = 0;

  if ((rd->scemode & R_MULTIVIEW) == 0) {
    return 1;
  }

  if (rd->views_format == SCE_VIEWS_FORMAT_STEREO_3D) {
    SceneRenderView *srv = static_cast<SceneRenderView *>(
        BLD_findstring(&rd->views, STEREO_LEFT_NAME, offsetof(SceneRenderView, name)));
    if ((srv && srv->viewflag & SCE_VIEW_DISABLE) == 0) {
      totviews++;
    }

    srv = static_cast<SceneRenderView *>(
        BLD_findstring(&rd->views, STEREO_RIGHT_NAME, offsetof(SceneRenderView, name)));
    if ((srv && srv->viewflag & SCE_VIEW_DISABLE) == 0) {
      totviews++;
    }
  }
  else {
    for (SceneRenderView &srv : rd->views) {
      if ((srv.viewflag & SCE_VIEW_DISABLE) == 0) {
        totviews++;
      }
    }
  }
  return totviews;
}

bool BLK_scene_multiview_is_stereo3d(const RenderData *rd)
{
  SceneRenderView *srv[2];

  if ((rd->scemode & R_MULTIVIEW) == 0) {
    return false;
  }

  srv[0] = static_cast<SceneRenderView *>(
      BLD_findstring(&rd->views, STEREO_LEFT_NAME, offsetof(SceneRenderView, name)));
  srv[1] = static_cast<SceneRenderView *>(
      BLD_findstring(&rd->views, STEREO_RIGHT_NAME, offsetof(SceneRenderView, name)));

  return (srv[0] && ((srv[0]->viewflag & SCE_VIEW_DISABLE) == 0) && srv[1] &&
          ((srv[1]->viewflag & SCE_VIEW_DISABLE) == 0));
}

bool BLK_scene_multiview_is_render_view_active(const RenderData *rd, const SceneRenderView *srv)
{
  if (srv == nullptr) {
    return false;
  }

  if ((rd->scemode & R_MULTIVIEW) == 0) {
    return false;
  }

  if (srv->viewflag & SCE_VIEW_DISABLE) {
    return false;
  }

  if (rd->views_format == SCE_VIEWS_FORMAT_MULTIVIEW) {
    return true;
  }

  /* SCE_VIEWS_SETUP_BASIC */
  if (STR_ELEM(srv->name, STEREO_LEFT_NAME, STEREO_RIGHT_NAME)) {
    return true;
  }

  return false;
}

bool BLK_scene_multiview_is_render_view_first(const RenderData *rd, const char *viewname)
{
  if ((rd->scemode & R_MULTIVIEW) == 0) {
    return true;
  }

  if ((!viewname) || (!viewname[0])) {
    return true;
  }

  for (const SceneRenderView &srv : rd->views) {
    if (BLK_scene_multiview_is_render_view_active(rd, &srv)) {
      return STREQ(viewname, srv.name);
    }
  }

  return true;
}

bool BLK_scene_multiview_is_render_view_last(const RenderData *rd, const char *viewname)
{
  if ((rd->scemode & R_MULTIVIEW) == 0) {
    return true;
  }

  if ((!viewname) || (!viewname[0])) {
    return true;
  }

  for (const SceneRenderView &srv : rd->views.items_reversed()) {
    if (BLK_scene_multiview_is_render_view_active(rd, &srv)) {
      return STREQ(viewname, srv.name);
    }
  }

  return true;
}

SceneRenderView *BLK_scene_multiview_render_view_findindex(const RenderData *rd, const int view_id)
{
  SceneRenderView *srv;
  size_t nr;

  if ((rd->scemode & R_MULTIVIEW) == 0) {
    return nullptr;
  }

  for (srv = rd->views.first(), nr = 0; srv; srv = srv->next) {
    if (BLK_scene_multiview_is_render_view_active(rd, srv)) {
      if (nr++ == view_id) {
        return srv;
      }
    }
  }
  return srv;
}

const char *BLK_scene_multiview_render_view_name_get(const RenderData *rd, const int view_id)
{
  SceneRenderView *srv = BLK_scene_multiview_render_view_findindex(rd, view_id);

  if (srv) {
    return srv->name;
  }

  return "";
}

int BLK_scene_multiview_view_id_get(const RenderData *rd, const char *viewname)
{
  SceneRenderView *srv;
  size_t nr;

  if ((!rd) || ((rd->scemode & R_MULTIVIEW) == 0)) {
    return 0;
  }

  if ((!viewname) || (!viewname[0])) {
    return 0;
  }

  for (srv = rd->views.first(), nr = 0; srv; srv = srv->next) {
    if (BLK_scene_multiview_is_render_view_active(rd, srv)) {
      if (STREQ(viewname, srv->name)) {
        return nr;
      }

      nr += 1;
    }
  }

  return 0;
}

void BLK_scene_multiview_filepath_get(const SceneRenderView *srv,
                                      const char *filepath,
                                      char *r_filepath)
{
  BLD_strncpy(r_filepath, filepath, FILE_MAX);
  BLD_path_suffix(r_filepath, FILE_MAX, srv->suffix, "");
}

void BLK_scene_multiview_view_filepath_get(const RenderData *rd,
                                           const char *filepath,
                                           const char *viewname,
                                           char *r_filepath)
{
  SceneRenderView *srv;
  char suffix[FILE_MAX];

  srv = static_cast<SceneRenderView *>(
      BLD_findstring(&rd->views, viewname, offsetof(SceneRenderView, name)));
  if (srv) {
    STRNCPY(suffix, srv->suffix);
  }
  else {
    STRNCPY(suffix, viewname);
  }

  BLD_strncpy(r_filepath, filepath, FILE_MAX);
  BLD_path_suffix(r_filepath, FILE_MAX, suffix, "");
}

const char *BLK_scene_multiview_view_suffix_get(const RenderData *rd, const char *viewname)
{
  SceneRenderView *srv;

  if ((viewname == nullptr) || (viewname[0] == '\0')) {
    return viewname;
  }

  srv = static_cast<SceneRenderView *>(
      BLD_findstring(&rd->views, viewname, offsetof(SceneRenderView, name)));
  if (srv) {
    return srv->suffix;
  }

  return viewname;
}

const char *BLK_scene_multiview_view_id_suffix_get(const RenderData *rd, const int view_id)
{
  if ((rd->scemode & R_MULTIVIEW) == 0) {
    return "";
  }

  const char *viewname = BLK_scene_multiview_render_view_name_get(rd, view_id);
  return BLK_scene_multiview_view_suffix_get(rd, viewname);
}

void BLK_scene_multiview_view_prefix_get(const Scene *scene,
                                         const char *filepath,
                                         char *r_prefix,
                                         const char **r_ext)
{
  const char *unused;
  const char delims[] = {'.', '\0'};

  r_prefix[0] = '\0';

  /* Split `filepath` into base name and extension. */
  const size_t basename_len = BLD_str_rpartition(filepath, delims, r_ext, &unused);
  if (*r_ext == nullptr) {
    return;
  }
  BLD_assert(basename_len > 0);

  /* Split base name into prefix and known suffix. */
  for (SceneRenderView &srv : scene->r.views) {
    if (BLK_scene_multiview_is_render_view_active(&scene->r, &srv)) {
      const size_t suffix_len = strlen(srv.suffix);
      if (basename_len >= suffix_len &&
          STREQLEN(filepath + basename_len - suffix_len, srv.suffix, suffix_len))
      {
        BLD_strncpy(r_prefix, filepath, basename_len - suffix_len + 1);
        break;
      }
    }
  }
}

void BLK_scene_multiview_videos_dimensions_get(const RenderData *rd,
                                               const ImageFormatData *imf,
                                               const size_t width,
                                               const size_t height,
                                               size_t *r_width,
                                               size_t *r_height)
{
  if ((rd->scemode & R_MULTIVIEW) && imf->views_format == R_IMF_VIEWS_STEREO_3D) {
    IMB_stereo3d_write_dimensions(imf->stereo3d_format.display_mode,
                                  (imf->stereo3d_format.flag & S3D_SQUEEZED_FRAME) != 0,
                                  width,
                                  height,
                                  r_width,
                                  r_height);
  }
  else {
    *r_width = width;
    *r_height = height;
  }
}

int BLK_scene_multiview_num_videos_get(const RenderData *rd, const ImageFormatData *imf)
{
  if (BLK_imtype_is_movie(imf->imtype) == false) {
    return 0;
  }

  if ((rd->scemode & R_MULTIVIEW) == 0) {
    return 1;
  }

  if (imf->views_format == R_IMF_VIEWS_STEREO_3D) {
    return 1;
  }

  /* R_IMF_VIEWS_INDIVIDUAL */
  return BLK_scene_multiview_num_views_get(rd);
}

void BLK_scene_ppm_get(const RenderData *rd, double r_ppm[2])
{
  /* Should not be zero, prevent divide by zero if it is. */
  if (rd->ppm_base == 0.0f) [[unlikely]] {
    /* Zero PPM should be ignored. */
    r_ppm[0] = 0.0;
    r_ppm[1] = 0.0;
  }
  /* Non-square aspects result in a lower density on one dimension to indicate
   * the image should be stretched to match the original size causing the pixel
   * density to be lower on that dimension. */
  double xasp = 1.0, yasp = 1.0;
  if (rd->xasp < rd->yasp) {
    yasp = double(rd->xasp) / double(rd->yasp);
  }
  else if (rd->xasp > rd->yasp) {
    xasp = double(rd->yasp) / double(rd->xasp);
  }

  const double ppm_base = rd->ppm_base;
  const double ppm_factor = rd->ppm_factor;

  r_ppm[0] = (ppm_factor / ppm_base) * xasp;
  r_ppm[1] = (ppm_factor / ppm_base) * yasp;
}

/* Manipulation of depsgraph storage. */

/* This is a key which identifies depsgraph. */
struct DepsgraphKey {
  const ViewLayer *view_layer;
  /* TODO(sergey): Need to include window somehow (same layer might be in a
   * different states in different windows).
   */

  uint64_t hash() const
  {
    return get_default_hash(this->view_layer);
  }

  friend bool operator==(const DepsgraphKey &a, const DepsgraphKey &b) = default;
};

static void depsgraph_key_value_free(void *value)
{
  Depsgraph *depsgraph = static_cast<Depsgraph *>(value);
  DEG_graph_free(depsgraph);
}

void BLK_scene_allocate_depsgraph_hash(Scene *scene)
{
  scene->depsgraph_hash = MEM_new<SceneDepsgraphsMap>("Scene Depsgraph Hash");
}

void BLK_scene_ensure_depsgraph_hash(Scene *scene)
{
  if (scene->depsgraph_hash == nullptr) {
    BLK_scene_allocate_depsgraph_hash(scene);
  }
}

void BLK_scene_free_depsgraph_hash(Scene *scene)
{
  if (scene->depsgraph_hash == nullptr) {
    return;
  }
  for (Depsgraph *depsgraph : scene->depsgraph_hash->values()) {
    DEG_graph_free(depsgraph);
  }
  MEM_delete(scene->depsgraph_hash);
  scene->depsgraph_hash = nullptr;
}

void BLK_scene_free_view_layer_depsgraph(Scene *scene, ViewLayer *view_layer)
{
  if (scene->depsgraph_hash != nullptr) {
    DepsgraphKey key = {view_layer};
    if (Depsgraph *depsgraph = scene->depsgraph_hash->pop_default(key, nullptr)) {
      DEG_graph_free(depsgraph);
    }
  }
}

/* Query depsgraph for a specific contexts. */

static Depsgraph **scene_get_depsgraph_p(Scene *scene,
                                         ViewLayer *view_layer,
                                         const bool allocate_ghash_entry)
{
  /* bmain may be nullptr here! */
  BLD_assert(scene != nullptr);
  BLD_assert(view_layer != nullptr);
  BLD_assert(BLK_scene_has_view_layer(scene, view_layer));

  /* Make sure hash itself exists. */
  if (allocate_ghash_entry) {
    BLK_scene_ensure_depsgraph_hash(scene);
  }
  if (scene->depsgraph_hash == nullptr) {
    return nullptr;
  }

  DepsgraphKey key;
  key.view_layer = view_layer;

  if (!allocate_ghash_entry) {
    return scene->depsgraph_hash->lookup_ptr(key);
  }

  return &scene->depsgraph_hash->lookup_or_add(key, nullptr);
}

static Depsgraph **scene_ensure_depsgraph_p(Main *bmain, Scene *scene, ViewLayer *view_layer)
{
  BLD_assert(bmain != nullptr);

  Depsgraph **depsgraph_ptr = scene_get_depsgraph_p(scene, view_layer, true);
  if (depsgraph_ptr == nullptr) {
    /* The scene has no depsgraph hash. */
    return nullptr;
  }
  if (*depsgraph_ptr != nullptr) {
    /* The depsgraph was found, no need to allocate. */
    return depsgraph_ptr;
  }

  /* Allocate a new depsgraph. scene_get_depsgraph_p() already ensured that the pointer is stored
   * in the scene's depsgraph hash. */
  *depsgraph_ptr = DEG_graph_new(bmain, scene, view_layer, DAG_EVAL_VIEWPORT);

  /* TODO(sergey): Would be cool to avoid string format print,
   * but is a bit tricky because we can't know in advance whether
   * we will ever enable debug messages for this depsgraph.
   */
  char name[1024];
  SNPRINTF_UTF8(name, "%s :: %s", scene->id.name, view_layer->name);
  DEG_debug_name_set(*depsgraph_ptr, name);

  /* These viewport depsgraphs communicate changes to the editors. */
  DEG_enable_editors_update(*depsgraph_ptr);

  return depsgraph_ptr;
}

Depsgraph *BLK_scene_get_depsgraph(const Scene *scene, const ViewLayer *view_layer)
{
  BLD_assert(BLK_scene_has_view_layer(scene, view_layer));

  if (scene->depsgraph_hash == nullptr) {
    return nullptr;
  }

  DepsgraphKey key;
  key.view_layer = view_layer;
  return scene->depsgraph_hash->lookup_default(key, nullptr);
}

Depsgraph *BLK_scene_ensure_depsgraph(Main *bmain, Scene *scene, ViewLayer *view_layer)
{
  Depsgraph **depsgraph_ptr = scene_ensure_depsgraph_p(bmain, scene, view_layer);
  return (depsgraph_ptr != nullptr) ? *depsgraph_ptr : nullptr;
}

static char *scene_undo_depsgraph_gen_key(Scene *scene, ViewLayer *view_layer, char *key_full)
{
  if (key_full == nullptr) {
    key_full = MEM_new_array_zeroed<char>(MAX_ID_NAME + FILE_MAX + MAX_NAME, __func__);
  }

  size_t key_full_offset = BLD_strncpy_rlen(key_full, scene->id.name, MAX_ID_NAME);
  if (ID_IS_LINKED(scene)) {
    key_full_offset += BLD_strncpy_rlen(
        key_full + key_full_offset, scene->id.lib->filepath, FILE_MAX);
  }
  key_full_offset += BLD_strncpy_rlen(key_full + key_full_offset, view_layer->name, MAX_NAME);
  BLD_assert(key_full_offset < MAX_ID_NAME + FILE_MAX + MAX_NAME);

  return key_full;
}

GHash *BLK_scene_undo_depsgraphs_extract(Main *bmain)
{
  GHash *depsgraph_extract = BLD_ghash_new(
      BLD_ghashutil_strhash_p, BLD_ghashutil_strcmp, __func__);

  for (Scene &scene : bmain->scenes) {
    if (scene.depsgraph_hash == nullptr) {
      /* In some cases, e.g. when undo has to perform multiple steps at once, no depsgraph will
       * be built so this pointer may be nullptr. */
      continue;
    }
    for (ViewLayer &view_layer : scene.view_layers) {
      DepsgraphKey key;
      key.view_layer = &view_layer;
      Depsgraph **depsgraph = scene.depsgraph_hash->lookup_ptr(key);

      if (depsgraph != nullptr && *depsgraph != nullptr) {
        char *key_full = scene_undo_depsgraph_gen_key(&scene, &view_layer, nullptr);

        /* We steal the depsgraph from the scene. */
        BLD_ghash_insert(depsgraph_extract, key_full, *depsgraph);
        *depsgraph = nullptr;
      }
    }
  }

  return depsgraph_extract;
}

void BLK_scene_undo_depsgraphs_restore(Main *bmain, GHash *depsgraph_extract)
{
  for (Scene &scene : bmain->scenes) {
    for (ViewLayer &view_layer : scene.view_layers) {
      char key_full[MAX_ID_NAME + FILE_MAX + MAX_NAME] = {0};
      scene_undo_depsgraph_gen_key(&scene, &view_layer, key_full);

      Depsgraph **depsgraph_extract_ptr = reinterpret_cast<Depsgraph **>(
          BLD_ghash_lookup_p(depsgraph_extract, key_full));
      if (depsgraph_extract_ptr == nullptr) {
        continue;
      }
      BLD_assert(*depsgraph_extract_ptr != nullptr);

      Depsgraph **depsgraph_scene_ptr = scene_get_depsgraph_p(&scene, &view_layer, true);
      BLD_assert(depsgraph_scene_ptr != nullptr);
      BLD_assert(*depsgraph_scene_ptr == nullptr);

      /* We steal the depsgraph back from our 'extract' storage to the scene. */
      Depsgraph *depsgraph = *depsgraph_extract_ptr;

      DEG_graph_replace_owners(depsgraph, bmain, &scene, &view_layer);

      DEG_graph_tag_relations_update(depsgraph);

      *depsgraph_scene_ptr = depsgraph;
      *depsgraph_extract_ptr = nullptr;
    }
  }

  BLD_ghash_free(depsgraph_extract, MEM_delete_void, depsgraph_key_value_free);
}

/* -------------------------------------------------------------------- */
/** \name Scene Orientation
 * \{ */

void BLK_scene_transform_orientation_remove(Scene *scene, TransformOrientation *orientation)
{
  const int orientation_index = BLK_scene_transform_orientation_get_index(scene, orientation);

  for (int i = 0; i < ARRAY_SIZE(scene->orientation_slots); i++) {
    TransformOrientationSlot *orient_slot = &scene->orientation_slots[i];
    if (orient_slot->index_custom == orientation_index) {
      /* could also use orientation_index-- */
      orient_slot->type = V3D_ORIENT_GLOBAL;
      orient_slot->index_custom = -1;
    }
    else if (orient_slot->index_custom > orientation_index) {
      BLD_assert(orient_slot->type == V3D_ORIENT_CUSTOM);
      orient_slot->index_custom--;
    }
  }

  BLD_freelinkN(&scene->transform_spaces, orientation);
}

TransformOrientation *BLK_scene_transform_orientation_find(const Scene *scene, const int index)
{
  return static_cast<TransformOrientation *>(BLD_findlink(&scene->transform_spaces, index));
}

int BLK_scene_transform_orientation_get_index(const Scene *scene,
                                              const TransformOrientation *orientation)
{
  return BLD_findindex(&scene->transform_spaces, orientation);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Scene Cursor Rotation
 *
 * Matches #BLK_object_rot_to_mat3 and #BLK_object_mat3_to_rot.
 * \{ */

template<> float3x3 View3DCursor::matrix<float3x3>() const
{
  float3x3 mat;
  if (this->rotation_mode > 0) {
    eulO_to_mat3(mat.ptr(), this->rotation_euler, this->rotation_mode);
  }
  else if (this->rotation_mode == ROT_MODE_AXISANGLE) {
    axis_angle_to_mat3(mat.ptr(), this->rotation_axis, this->rotation_angle);
  }
  else {
    float tquat[4];
    normalize_qt_qt(tquat, this->rotation_quaternion);
    quat_to_mat3(mat.ptr(), tquat);
  }
  return mat;
}

math::Quaternion View3DCursor::rotation() const
{
  math::Quaternion quat;
  if (this->rotation_mode > 0) {
    eulO_to_quat(&quat.w, this->rotation_euler, this->rotation_mode);
  }
  else if (this->rotation_mode == ROT_MODE_AXISANGLE) {
    axis_angle_to_quat(&quat.w, this->rotation_axis, this->rotation_angle);
  }
  else {
    normalize_qt_qt(&quat.w, this->rotation_quaternion);
  }
  return quat;
}

void View3DCursor::set_matrix(const float3x3 &mat, const bool use_compat)
{
  BLD_ASSERT_UNIT_M3(mat.ptr());

  switch (this->rotation_mode) {
    case ROT_MODE_QUAT: {
      float quat[4];
      mat3_normalized_to_quat(quat, mat.ptr());
      if (use_compat) {
        float quat_orig[4];
        copy_v4_v4(quat_orig, this->rotation_quaternion);
        quat_to_compatible_quat(this->rotation_quaternion, quat, quat_orig);
      }
      else {
        copy_v4_v4(this->rotation_quaternion, quat);
      }
      break;
    }
    case ROT_MODE_AXISANGLE: {
      mat3_to_axis_angle(this->rotation_axis, &this->rotation_angle, mat.ptr());
      break;
    }
    default: {
      if (use_compat) {
        mat3_to_compatible_eulO(
            this->rotation_euler, this->rotation_euler, this->rotation_mode, mat.ptr());
      }
      else {
        mat3_to_eulO(this->rotation_euler, this->rotation_mode, mat.ptr());
      }
      break;
    }
  }
}

void View3DCursor::set_rotation(const math::Quaternion &quat, bool use_compat)
{
  BLD_ASSERT_UNIT_QUAT(&quat.w);

  switch (this->rotation_mode) {
    case ROT_MODE_QUAT: {
      if (use_compat) {
        float quat_orig[4];
        copy_v4_v4(quat_orig, this->rotation_quaternion);
        quat_to_compatible_quat(this->rotation_quaternion, &quat.w, quat_orig);
      }
      else {
        copy_qt_qt(this->rotation_quaternion, &quat.w);
      }
      break;
    }
    case ROT_MODE_AXISANGLE: {
      quat_to_axis_angle(this->rotation_axis, &this->rotation_angle, &quat.w);
      break;
    }
    default: {
      if (use_compat) {
        quat_to_compatible_eulO(
            this->rotation_euler, this->rotation_euler, this->rotation_mode, &quat.w);
      }
      else {
        quat_to_eulO(this->rotation_euler, this->rotation_mode, &quat.w);
      }
      break;
    }
  }
}

template<> float4x4 View3DCursor::matrix<float4x4>() const
{
  float4x4 mat(this->matrix<float3x3>());
  mat.location() = float3(this->location);
  return mat;
}

void View3DCursor::set_matrix(const float4x4 &mat, const bool use_compat)
{
  this->set_matrix(float3x3(mat), use_compat);
  copy_v3_v3(this->location, mat.location());
}

/** \} */

}  // namespace blinder
