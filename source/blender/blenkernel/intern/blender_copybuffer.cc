/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Used for copy/paste operator, (using a temporary file).
 */

#include <cstdlib>

#include "BLK_blender_copybuffer.hh" /* own include */
#include "BLK_blendfile_link_append.hh"
#include "BLK_context.hh"
#include "BLK_layer.hh"
#include "BLK_lib_id.hh"
#include "BLK_main.hh"

#include "DEG_depsgraph_build.hh"

#include "BLO_readfile.hh"
#include "BLO_writefile.hh"

#include "IMB_colormanagement.hh"

namespace blinder {

/* -------------------------------------------------------------------- */
/** \name Paste API based on 'partial' blend-files.
 * \{ */

/* Common helper for paste functions. */
static void copybuffer_append(BlendfileLinkAppendContext *lapp_context,
                              Main *bmain,
                              ReportList *reports)
{
  /* Tag existing IDs in given `bmain_dst` as already existing. */
  BLK_main_id_tag_all(bmain, ID_TAG_PRE_EXISTING, true);

  BLK_blendfile_link_append_context_init_done(lapp_context);

  BLK_blendfile_link(lapp_context, reports);

  /* Mark all library linked objects to be updated. */
  BLK_main_lib_objects_recalc_all(bmain);
  IMB_colormanagement_check_file_config(bmain);

  /* Append, rather than linking */
  BLK_blendfile_append(lapp_context, reports);

  /* Instantiate loose data in the scene (e.g. add object to the active collection). */
  BLK_blendfile_link_append_instantiate_loose(lapp_context, reports);

  BLK_blendfile_link_append_context_finalize(lapp_context);

  /* This must be unset, otherwise these object won't link into other scenes from this blend
   * file. */
  BLK_main_id_tag_all(bmain, ID_TAG_PRE_EXISTING, false);

  /* Recreate dependency graph to include new objects. */
  DEG_relations_tag_update(bmain);
}

Main *BLK_copybuffer_read(Main &reference_bmain,
                          const char *libname,
                          ReportList *reports,
                          const uint64_t id_types_mask)
{
  Main *bmain_src = BLK_main_new();
  BLK_main_init_from_reference(*bmain_src, reference_bmain);

  /* NOTE: No recursive append here (no `BLO_LIBLINK_APPEND_RECURSIVE`), external linked data
   * should remain linked. */
  const int flag = 0;
  const int id_tag_extra = 0;
  LibraryLink_Params liblink_params;
  BLO_library_link_params_init(&liblink_params, bmain_src, flag, id_tag_extra);

  BlendfileLinkAppendContext *lapp_context = BLK_blendfile_link_append_context_new(
      &liblink_params);
  BLK_blendfile_link_append_context_library_add(lapp_context, libname, nullptr);

  const int num_pasted = BLK_blendfile_link_append_context_item_idtypes_from_library_add(
      lapp_context, reports, id_types_mask, 0);
  if (num_pasted == BLENDFILE_LINK_APPEND_INVALID) {
    BLK_blendfile_link_append_context_free(lapp_context);
    BLK_main_free(bmain_src);
    return nullptr;
  }

  copybuffer_append(lapp_context, bmain_src, reports);

  BLK_blendfile_link_append_context_free(lapp_context);
  return bmain_src;
}

int BLK_copybuffer_paste(bContext *C,
                         const char *libname,
                         const int flag,
                         ReportList *reports,
                         const uint64_t id_types_mask)
{
  Main *bmain = CTX_data_main(C);
  Scene *scene = CTX_data_scene(C);
  ViewLayer *view_layer = CTX_data_view_layer(C);
  View3D *v3d = CTX_wm_view3d(C); /* may be nullptr. */
  const int id_tag_extra = 0;

  /* NOTE: No recursive append here, external linked data should remain linked. */
  BLD_assert((flag & BLO_LIBLINK_APPEND_RECURSIVE) == 0);

  LibraryLink_Params liblink_params;
  BLO_library_link_params_init_with_context(
      &liblink_params, bmain, flag, id_tag_extra, scene, view_layer, v3d);

  BlendfileLinkAppendContext *lapp_context = BLK_blendfile_link_append_context_new(
      &liblink_params);
  BLK_blendfile_link_append_context_library_add(lapp_context, libname, nullptr);

  const int num_pasted = BLK_blendfile_link_append_context_item_idtypes_from_library_add(
      lapp_context, reports, id_types_mask, 0);
  if (num_pasted == BLENDFILE_LINK_APPEND_INVALID) {
    BLK_blendfile_link_append_context_free(lapp_context);
    return 0;
  }

  BLK_view_layer_base_deselect_all(*bmain, scene, view_layer);

  copybuffer_append(lapp_context, bmain, reports);

  /* When doing regular, basic pasting of IDs, clear the CLIPBOARD_MARK flag. */
  BLK_main_id_flag_all(bmain, ID_FLAG_CLIPBOARD_MARK, false);

  BLK_blendfile_link_append_context_free(lapp_context);
  return num_pasted;
}

/** \} */

}  // namespace blinder
