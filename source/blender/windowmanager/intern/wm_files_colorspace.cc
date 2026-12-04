/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 *
 * Functions for handling file colorspaces.
 */

#include "BLD_colorspace.hh"
#include "BLD_listbase.hh"
#include "BLD_string.hh"

#include "BLK_context.hh"
#include "BLK_image.hh"
#include "BLK_main.hh"
#include "BLK_movieclip.hh"
#include "BLK_report.hh"

#include "BLD_windowmanager_enums.h"
#include "BLD_windowmanager_types.h"
#include "BLR_access.hh"
#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "IMB_colormanagement.hh"

#include "DEG_depsgraph.hh"

#include "UI_interface_c.hh"

#include "BLDT_translation.hh"

#include "ED_image.hh"
#include "ED_render.hh"

#include "RE_pipeline.h"

#ifdef WITH_SEQUENCER
#  include "SEQ_prefetch.hh"
#  include "SEQ_relations.hh"
#endif

#include "WM_api.hh"
#include "WM_types.hh"

#include "wm_files.hh"

namespace blinder {

/* -------------------------------------------------------------------- */
/** \name Set Working Color Space Operator
 * \{ */

static const EnumPropertyItem *working_space_itemf(bContext * /*C*/,
                                                   PointerRNA * /*ptr*/,
                                                   PropertyRNA * /*prop*/,
                                                   bool *r_free)
{
  EnumPropertyItem *item = nullptr;
  int totitem = 0;
  IMB_colormanagement_working_space_items_add(&item, &totitem);
  BLR_enum_item_end(&item, &totitem);
  *r_free = true;
  return item;
}

static bool wm_set_working_space_check_safe(bContext *C, wmOperator *op)
{
  const wmWindowManager *wm = CTX_wm_manager(C);
  const Main *bmain = CTX_data_main(C);
  const Scene *scene = CTX_data_scene(C);

  if (WM_jobs_has_running(wm, scene, WM_JOB_TYPE_ANY, WM_JOB_BACKGROUND)) {
    BLK_report(
        op->reports, RPT_WARNING, RPT_("Can't change working space while jobs are running"));
    return false;
  }

  if (ED_image_should_save_modified(bmain)) {
    BLK_report(op->reports,
               RPT_WARNING,
               RPT_("Can't change working space with modified images, save them first"));
    return false;
  }

  return true;
}

static wmOperatorStatus wm_set_working_color_space_exec(bContext *C, wmOperator *op)
{
  Main *bmain = CTX_data_main(C);
  const bool convert_colors = BLR_boolean_get(op->ptr, "convert_colors");
  const int working_space_index = BLR_enum_get(op->ptr, "working_space");
  const char *working_space = IMB_colormanagement_working_space_get_indexed_name(
      working_space_index);

  if (!wm_set_working_space_check_safe(C, op)) {
    return OPERATOR_CANCELLED;
  }

  if (working_space[0] == '\0' || STREQ(working_space, bmain->colorspace.scene_linear_name)) {
    return OPERATOR_CANCELLED;
  }

  /* Stop all viewport renders. */
  ED_render_engine_changed(bmain, true);
  RE_FreeAllPersistentData();

  /* Change working space. */
  IMB_colormanagement_working_space_set_from_name(working_space);

  if (convert_colors) {
    const bool depsgraph_tag = true;
    IMB_colormanagement_working_space_convert(bmain,
                                              bmain->colorspace.scene_linear_to_xyz,
                                              colorspace::xyz_to_scene_linear,
                                              depsgraph_tag);
  }

  STRNCPY(bmain->colorspace.scene_linear_name, working_space);
  bmain->colorspace.scene_linear_to_xyz = colorspace::scene_linear_to_xyz;

  /* Free all render, compositor and sequencer caches. */
  RE_FreeAllRenderResults();
  RE_FreeInteractiveCompositorRenders();
#ifdef WITH_SEQUENCER
  seq::prefetch_stop_all();
  for (Scene &scene : bmain->scenes) {
    seq::cache_cleanup(&scene, seq::CacheCleanup::All);
  }
#endif

  /* Free all images, they may have scene linear float buffers. */
  for (Image &image : bmain->images) {
    DEG_id_tag_update(&image.id, ID_RECALC_SOURCE);
    BLK_image_signal(bmain, &image, nullptr, IMA_SIGNAL_COLORMANAGE);
  }
  for (MovieClip &clip : bmain->movieclips) {
    BLK_movieclip_clear_cache(&clip);
    BLK_movieclip_free_gputexture(&clip);
    DEG_id_tag_update(&clip.id, ID_RECALC_SOURCE);
  }

  /* Redraw everything. */
  WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, nullptr);
  WM_main_add_notifier(NC_SCENE | ND_RENDER_OPTIONS, nullptr);
  WM_main_add_notifier(NC_SCENE | ND_NODES, nullptr);
  WM_main_add_notifier(NC_WINDOW, nullptr);

  return OPERATOR_FINISHED;
}

static wmOperatorStatus wm_set_working_color_space_invoke(bContext *C,
                                                          wmOperator *op,
                                                          const wmEvent *event)
{
  if (!wm_set_working_space_check_safe(C, op)) {
    return OPERATOR_CANCELLED;
  }

  if (BLR_enum_get(op->ptr, "working_space") == -1) {
    BLR_enum_set(op->ptr,
                 "working_space",
                 IMB_colormanagement_working_space_get_named_index(
                     IMB_colormanagement_working_space_get_default()));
  }

  const Main *bmain = CTX_data_main(C);
  const char *working_space = IMB_colormanagement_working_space_get_indexed_name(
      BLR_enum_get(op->ptr, "working_space"));
  if (STREQ(working_space, bmain->colorspace.scene_linear_name)) {
    return OPERATOR_CANCELLED;
  }

  return WM_operator_props_popup_confirm_ex(
      C,
      op,
      event,
      std::nullopt,
      IFACE_("Apply"),
      false,
      IFACE_("To match renders with the previous working space as closely as possible, "
             "colors in all materials, lights and geometry must be converted.\n\n"
             "Some node graphs cannot be converted accurately and may need manual fix-ups."));
}

void WM_OT_set_working_color_space(wmOperatorType *ot)
{
  ot->name = "Set Blend File Working Color Space";
  ot->idname = "WM_OT_set_working_color_space";
  ot->description = "Change the working color space of all colors in this blend file";

  ot->exec = wm_set_working_color_space_exec;
  ot->invoke = wm_set_working_color_space_invoke;

  ot->flag = OPTYPE_UNDO | OPTYPE_REGISTER;

  BLR_def_boolean(ot->srna,
                  "convert_colors",
                  true,
                  "Convert Colors in All Data-blocks",
                  "Change colors in all data-blocks to the new working space");
  PropertyRNA *prop = BLR_def_enum(ot->srna,
                                   "working_space",
                                   rna_enum_dummy_NULL_items,
                                   -1,
                                   "Working Space",
                                   "Color space to set");
  BLR_def_enum_funcs(prop, working_space_itemf);
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_COLOR_MANAGEMENT);

  ot->prop = prop;
}

/** \} */

}  // namespace blinder
