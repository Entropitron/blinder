/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edrend
 */

#ifdef WITH_CYCLES

#  include "render_intern.hh" /* own include */

#  include <fmt/format.h>
#  include <mutex>
#  include <string>
#  include <utility>

#  include "MEM_guardedalloc.h"

#  include "BLD_image_types.h"
#  include "BLD_userdef_types.h"
#  include "BLD_windowmanager_enums.h"

#  include "BLD_fileops.hh"
#  include "BLD_listbase.hh"
#  include "BLD_path_utils.hh"
#  include "BLD_set.hh"
#  include "BLD_string.hh"
#  include "BLD_task.hh"
#  include "BLD_utildefines.hh"
#  include "BLD_vector.hh"

#  include "BLK_bpath.hh"
#  include "BLK_context.hh"
#  include "BLK_global.hh"
#  include "BLK_image.hh"
#  include "BLK_lib_query.hh"
#  include "BLK_main.hh"
#  include "BLK_node.hh"
#  include "BLK_report.hh"

#  include "BLDT_translation.hh"

#  include "BLR_access.hh"
#  include "BLR_define.hh"

#  include "UI_interface_icons.hh"
#  include "UI_interface_layout.hh"
#  include "UI_resources.hh"

#  include "WM_api.hh"

#  include "CCL_api.h"

namespace blinder {

/* -------------------------------------------------------------------- */
/** \name Texture Cache Image Gathering
 * \{ */

/* Gather all images referenced by shader node trees. */
static Set<const Image *> gather_cache_images(Main *bmain)
{
  Set<const Image *> images;

  FOREACH_NODETREE_BEGIN (bmain, ntree, id) {
    if (ntree->type != NTREE_SHADER) {
      continue;
    }
    BLK_library_foreach_ID_link(
        bmain,
        &ntree->id,
        [&](LibraryIDLinkCallbackData *cb_data) {
          ID *image_id = *cb_data->id_pointer;
          if (image_id && GS(image_id->name) == ID_IM) {
            Image *image = blinder::id_cast<Image *>(image_id);
            images.add(image);
          }
          return IDWALK_RET_NOP;
        },
        nullptr,
        IDWALK_READONLY);
  }
  FOREACH_NODETREE_END;

  return images;
}

/* Gather all source image files to the texture cache, expanding UDIM tiles and
 * optionally image sequences. */
static Vector<std::pair<const Image *, std::string>> gather_cache_filepaths(
    Main *bmain, const bool include_sequences)
{
  Vector<std::pair<const Image *, std::string>> filepaths;

  for (const Image *image : gather_cache_images(bmain)) {
    if (ELEM(image->source, IMA_SRC_MOVIE, IMA_SRC_GENERATED, IMA_SRC_VIEWER)) {
      continue;
    }
    if (BLK_image_has_packedfile(image)) {
      continue;
    }
    if (image->filepath[0] == '\0') {
      continue;
    }

    /* Get regular absolute path. */
    char filepath[FILE_MAX];
    STRNCPY(filepath, image->filepath);
    BLD_path_abs(filepath, ID_BLEND_PATH_FROM_GLOBAL(&image->id));
    BLD_path_normalize(filepath);

    /* Handle each UDIM tile. */
    if (image->source == IMA_SRC_TILED) {
      eUDIM_TILE_FORMAT tile_format = UDIM_TILE_FORMAT_NONE;
      char *udim_pattern = BLK_image_get_tile_strformat(filepath, &tile_format);

      if (tile_format != UDIM_TILE_FORMAT_NONE) {
        for (const ImageTile &tile : image->tiles) {
          char tile_filepath[FILE_MAX];
          BLK_image_set_filepath_from_tile_number(
              tile_filepath, udim_pattern, tile_format, tile.tile_number);
          if (BLD_is_file(tile_filepath)) {
            filepaths.append({image, tile_filepath});
          }
        }
        MEM_delete(udim_pattern);
        continue;
      }
    }

    /* Handle each image sequence frame. */
    if (image->source == IMA_SRC_SEQUENCE) {
      if (include_sequences) {
        BLK_bpath_sequence_filepaths_foreach(filepath, [&](StringRef frame_filepath) {
          filepaths.append({image, frame_filepath});
        });
      }
      continue;
    }

    /* Handle regular image. */
    if (BLD_is_file(filepath)) {
      filepaths.append({image, filepath});
    }
  }

  return filepaths;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Generate Texture Cache Operator
 * \{ */

struct GenerateTextureCacheJob {
  Main *bmain;
  bool include_sequences;
};

struct GenerateTextureCacheUI {
  int sequence_generate_num = 0;
};

static void generate_texture_cache(Main *bmain,
                                   ReportList *reports,
                                   const bool include_sequences,
                                   wmJobWorkerStatus *worker_status = nullptr)
{
  const Vector<std::pair<const Image *, std::string>> filepaths = gather_cache_filepaths(
      bmain, include_sequences);

  /* Determine which texture cache files need to be generated. */
  Set<std::string> found_tx;
  int uptodate_num = 0;
  Vector<std::pair<const Image *, std::string>> outdated;
  for (const auto &item : filepaths) {
    std::string tx_filepath;
    const bool up_to_date = CCL_resolve_texture_cache(
        item.first, item.second.c_str(), U.texture_cachedir, tx_filepath);
    if (tx_filepath.empty() || !found_tx.add(tx_filepath)) {
      continue;
    }
    if (up_to_date) {
      uptodate_num++;
    }
    else {
      outdated.append(item);
    }
  }

  /* Generate texture cache. */
  std::atomic<int> completed_num = 0;
  std::atomic<int> failed_num = 0;
  std::mutex reports_mutex;

  blinder::threading::parallel_for_each(outdated, [&](const auto &item) {
    if (worker_status) {
      if (G.is_break || worker_status->stop) {
        return;
      }
      worker_status->progress = (completed_num + failed_num) / float(outdated.size());
      worker_status->do_update = true;
    }

    if (CCL_generate_texture_cache(item.first, item.second.c_str(), U.texture_cachedir)) {
      completed_num++;
    }
    else {
      std::scoped_lock lock(reports_mutex);
      BLK_reportf(
          reports, RPT_ERROR, "Failed to generate texture cache for: %s", item.second.c_str());
      failed_num++;
    }
  });

  /* Report stats. */
  if (found_tx.is_empty()) {
    BLK_report(reports, RPT_INFO, "No image files found to generate tx files");
  }
  else {
    BLK_reportf(reports,
                (failed_num) ? RPT_WARNING : RPT_INFO,
                "Generated %d tx files, %d failed, %d up to date",
                completed_num.load(),
                failed_num.load(),
                uptodate_num);
  }
}

static void generate_texture_cache_startjob(void *customdata, wmJobWorkerStatus *worker_status)
{
  GenerateTextureCacheJob *job = static_cast<GenerateTextureCacheJob *>(customdata);
  generate_texture_cache(
      job->bmain, worker_status->reports, job->include_sequences, worker_status);
}

static wmOperatorStatus generate_texture_cache_exec(bContext *C, wmOperator *op)
{
  Main *bmain = CTX_data_main(C);
  const bool include_sequences = BLR_boolean_get(op->ptr, "generate_sequences");

  /* No dialog, execute immediately without job. */
  if (op->customdata == nullptr) {
    generate_texture_cache(bmain, op->reports, include_sequences);
    return OPERATOR_FINISHED;
  }

  MEM_delete(static_cast<GenerateTextureCacheUI *>(op->customdata));
  op->customdata = nullptr;

  wmWindowManager *wm = CTX_wm_manager(C);
  wmJob *wm_job = WM_jobs_get(wm,
                              CTX_wm_window(C),
                              bmain,
                              RPT_("Generating texture cache..."),
                              WM_JOB_PRIORITY | WM_JOB_PROGRESS,
                              WM_JOB_TYPE_GENERATE_TEXTURE_CACHE);

  GenerateTextureCacheJob *job = MEM_new<GenerateTextureCacheJob>(__func__);
  job->bmain = bmain;
  job->include_sequences = include_sequences;
  WM_jobs_customdata_set(wm_job, job, [](void *customdata) {
    MEM_delete(static_cast<GenerateTextureCacheJob *>(customdata));
  });

  WM_jobs_timer(wm_job, 0.2, NC_WM | ND_JOB, 0);
  WM_jobs_callbacks(wm_job, generate_texture_cache_startjob, nullptr, nullptr, nullptr);

  G.is_break = false;
  WM_jobs_start(wm, wm_job);

  return OPERATOR_FINISHED;
}

static wmOperatorStatus generate_texture_cache_invoke(bContext *C,
                                                      wmOperator *op,
                                                      const wmEvent * /*event*/)
{
  Main *bmain = CTX_data_main(C);

  /* Count files. */
  Set<std::string> found_tx;
  int regular_generate_num = 0;
  int sequence_generate_num = 0;
  int uptodate_num = 0;

  const bool include_sequences = true;
  const Vector<std::pair<const Image *, std::string>> filepaths = gather_cache_filepaths(
      bmain, include_sequences);
  for (const auto &item : filepaths) {
    const bool is_sequence = item.first->source == IMA_SRC_SEQUENCE;
    std::string tx_filepath;
    const bool up_to_date = CCL_resolve_texture_cache(
        item.first, item.second.c_str(), U.texture_cachedir, tx_filepath);
    if (tx_filepath.empty() || !found_tx.add(tx_filepath)) {
      continue;
    }
    if (up_to_date) {
      uptodate_num++;
    }
    else if (is_sequence) {
      sequence_generate_num++;
    }
    else {
      regular_generate_num++;
    }
  }

  /* Nothing to generate, just execute to show the message. */
  if (regular_generate_num == 0 && sequence_generate_num == 0) {
    return generate_texture_cache_exec(C, op);
  }

  /* Show confirmation dialog. */
  std::string message;
  if (uptodate_num > 0) {
    message += fmt::format(fmt::runtime(IFACE_("{} tx files up to date")), uptodate_num);
  }
  if (regular_generate_num > 0) {
    if (!message.empty()) {
      message += '\n';
    }
    message += fmt::format(fmt::runtime(IFACE_("{} tx files to be generated")),
                           regular_generate_num);
  }

  GenerateTextureCacheUI *data = MEM_new<GenerateTextureCacheUI>(__func__);
  data->sequence_generate_num = sequence_generate_num;
  op->customdata = data;

  return WM_operator_props_dialog_popup(C,
                                        op,
                                        300,
                                        IFACE_("Generate Texture Cache?"),
                                        IFACE_("Generate"),
                                        false,
                                        std::move(message),
                                        true);
}

static void generate_texture_cache_ui(bContext * /*C*/, wmOperator *op)
{
  ui::Layout &layout = *op->layout;
  const GenerateTextureCacheUI *data = static_cast<GenerateTextureCacheUI *>(op->customdata);

  if (data) {
    if (data->sequence_generate_num > 0) {
      const std::string label = fmt::format(
          fmt::runtime(IFACE_("Include {} image sequence tx files")), data->sequence_generate_num);
      layout.prop(op->ptr, "generate_sequences", UI_ITEM_NONE, label, ICON_NONE);
    }
  }
  else {
    /* Show unconditionally outside the confirmation dialog, like a redo panel. */
    layout.prop(op->ptr, "generate_sequences", UI_ITEM_NONE, nullptr, ICON_NONE);
  }
}

static void generate_texture_cache_cancel(bContext * /*C*/, wmOperator *op)
{
  if (op->customdata) {
    MEM_delete(static_cast<GenerateTextureCacheUI *>(op->customdata));
    op->customdata = nullptr;
  }
}

void RENDER_OT_generate_texture_cache(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Generate Texture Cache";
  ot->idname = "RENDER_OT_generate_texture_cache";
  ot->description = "Generate Cycles texture cache files for all images used in shader nodes";

  /* API callbacks. */
  ot->exec = generate_texture_cache_exec;
  ot->invoke = generate_texture_cache_invoke;
  ot->ui = generate_texture_cache_ui;
  ot->cancel = generate_texture_cache_cancel;

  /* flags */
  ot->flag = OPTYPE_REGISTER;

  /* properties */
  BLR_def_boolean(ot->srna,
                  "generate_sequences",
                  true,
                  "Image Sequences",
                  "Generate texture cache files for all frames of image sequences");
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Clear Texture Cache Operator
 * \{ */

static Set<std::string> gather_clear_tx_files(Main *bmain)
{
  Set<std::string> tx_files;

  const bool include_sequences = true;
  const Vector<std::pair<const Image *, std::string>> filepaths = gather_cache_filepaths(
      bmain, include_sequences);

  Set<std::string> source_filepaths;
  for (const auto &item : filepaths) {
    source_filepaths.add(item.second);
  }

  for (const auto &item : filepaths) {
    BLK_image_texture_cache_filepaths_foreach(
        item.second.c_str(), U.texture_cachedir, [&](StringRef cache_filepath) {
          /* Defensive check just in case a tx file was referenced directly even
           * though this should not be done. */
          if (source_filepaths.contains(cache_filepath)) {
            return;
          }
          tx_files.add(cache_filepath);
        });
  }

  return tx_files;
}

static wmOperatorStatus clear_texture_cache_exec(bContext *C, wmOperator *op)
{
  Main *bmain = CTX_data_main(C);

  const Set<std::string> tx_files = gather_clear_tx_files(bmain);

  int deleted_num = 0;
  for (const std::string &tx_filepath : tx_files) {
    if (BLD_delete(tx_filepath.c_str(), false, false) == 0) {
      deleted_num++;
    }
    else {
      BLK_reportf(op->reports, RPT_ERROR, "Failed to delete tx file: %s", tx_filepath.c_str());
    }
  }

  BLK_reportf(op->reports, RPT_INFO, "Deleted %d tx files", deleted_num);
  return OPERATOR_FINISHED;
}

static wmOperatorStatus clear_texture_cache_invoke(bContext *C,
                                                   wmOperator *op,
                                                   const wmEvent * /*event*/)
{
  Main *bmain = CTX_data_main(C);
  const int used_num = gather_clear_tx_files(bmain).size();

  if (used_num == 0) {
    BLK_report(op->reports, RPT_INFO, "No tx files to delete");
    return OPERATOR_CANCELLED;
  }

  const std::string message = fmt::format(fmt::runtime(IFACE_("{} tx files to be deleted")),
                                          used_num);

  return WM_operator_confirm_ex(C,
                                op,
                                IFACE_("Clear Texture Cache?"),
                                message.c_str(),
                                IFACE_("Clear Cache"),
                                ui::AlertIcon::Info,
                                false);
}

void RENDER_OT_clear_texture_cache(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Clear Texture Cache";
  ot->idname = "RENDER_OT_clear_texture_cache";
  ot->description = "Delete Cycles texture cache files from disk";

  /* API callbacks. */
  ot->exec = clear_texture_cache_exec;
  ot->invoke = clear_texture_cache_invoke;

  /* flags */
  ot->flag = OPTYPE_REGISTER;
}

/** \} */

}  // namespace blinder

#endif
