/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#pragma once

namespace blinder {

struct Depsgraph;
struct ID;
struct Main;
struct PointerRNA;

/**
 * Callbacks for One Off Actions
 * =============================
 *
 * - `{ACTION}` use in cases where only a single callback is required,
 *   `VERSION_UPDATE` and `RENDER_STATS` for example.
 *
 * \note avoid single callbacks if there is a chance `PRE/POST` are useful to differentiate
 * since renaming callbacks may break Python scripts.
 *
 * Callbacks for Common Actions
 * ============================
 *
 * - `{ACTION}_PRE` run before the action.
 * - `{ACTION}_POST` run after the action.
 *
 * Optional Additional Callbacks
 * -----------------------------
 *
 * - `{ACTION}_INIT` when the handler may manipulate the context used to run the action.
 *
 *   Examples where `INIT` functions may be useful are:
 *
 *   - When rendering, an `INIT` function may change the camera or render settings,
 *     things which a `PRE` function can't support as this information has already been used.
 *   - When saving an `INIT` function could temporarily change the preferences.
 *
 * - `{ACTION}_POST_FAIL` should be included if the action may fail.
 *
 *   Use this so a call to the `PRE` callback always has a matching call to `POST` or `POST_FAIL`.
 *
 * \note in most cases only `PRE/POST` are required.
 *
 * Callbacks for Background/Modal Tasks
 * ====================================
 *
 * - `{ACTION}_INIT`
 * - `{ACTION}_COMPLETE` when a background job has finished.
 * - `{ACTION}_CANCEL` When a background job is canceled partway through.
 *
 *   While cancellation may be caused by any number of reasons, common causes may include:
 *
 *   - Explicit user cancellation.
 *   - Exiting Blender.
 *   - Failure to acquire resources (such as disk-full, out of memory ... etc).
 *
 * \note `PRE/POST` handlers may be used along side modal task handlers
 * as is the case for rendering, where rendering an animation uses modal task handlers,
 * rendering a single frame has `PRE/POST` handlers.
 *
 * Python Access
 * =============
 *
 * All callbacks here must be exposed via the Python module `blinder.app.handlers`,
 * see `bpy_app_handlers.cc`.
 */
enum eCbEvent {
  BLK_CB_EVT_FRAME_CHANGE_PRE,
  BLK_CB_EVT_FRAME_CHANGE_POST,
  BLK_CB_EVT_RENDER_PRE,
  BLK_CB_EVT_RENDER_POST,
  BLK_CB_EVT_RENDER_WRITE,
  BLK_CB_EVT_RENDER_STATS,
  BLK_CB_EVT_RENDER_INIT,
  BLK_CB_EVT_RENDER_COMPLETE,
  BLK_CB_EVT_RENDER_CANCEL,
  BLK_CB_EVT_LOAD_PRE,
  BLK_CB_EVT_LOAD_POST,
  BLK_CB_EVT_LOAD_POST_FAIL,
  BLK_CB_EVT_SAVE_PRE,
  BLK_CB_EVT_SAVE_POST,
  BLK_CB_EVT_SAVE_POST_FAIL,
  BLK_CB_EVT_UNDO_PRE,
  BLK_CB_EVT_UNDO_POST,
  BLK_CB_EVT_REDO_PRE,
  BLK_CB_EVT_REDO_POST,
  BLK_CB_EVT_DEPSGRAPH_UPDATE_PRE,
  BLK_CB_EVT_DEPSGRAPH_UPDATE_POST,
  BLK_CB_EVT_VERSION_UPDATE,
  BLK_CB_EVT_LOAD_FACTORY_USERDEF_POST,
  BLK_CB_EVT_LOAD_FACTORY_STARTUP_POST,
  BLK_CB_EVT_XR_SESSION_START_PRE,
  BLK_CB_EVT_ANNOTATION_PRE,
  BLK_CB_EVT_ANNOTATION_POST,
  BLK_CB_EVT_OBJECT_BAKE_PRE,
  BLK_CB_EVT_OBJECT_BAKE_COMPLETE,
  BLK_CB_EVT_OBJECT_BAKE_CANCEL,
  BLK_CB_EVT_COMPOSITE_PRE,
  BLK_CB_EVT_COMPOSITE_POST,
  BLK_CB_EVT_COMPOSITE_CANCEL,
  BLK_CB_EVT_ANIMATION_PLAYBACK_PRE,
  BLK_CB_EVT_ANIMATION_PLAYBACK_POST,
  BLK_CB_EVT_TRANSLATION_UPDATE_POST,
  BLK_CB_EVT_EXTENSION_REPOS_UPDATE_PRE,
  BLK_CB_EVT_EXTENSION_REPOS_UPDATE_POST,
  BLK_CB_EVT_EXTENSION_REPOS_SYNC,
  BLK_CB_EVT_EXTENSION_REPOS_FILES_CLEAR,
  BLK_CB_EVT_BLENDIMPORT_PRE,
  BLK_CB_EVT_BLENDIMPORT_POST,
  BLK_CB_EVT_EXIT_PRE,
  BLK_CB_EVT_TOT,
};

struct bCallbackFuncStore {
  bCallbackFuncStore *next, *prev;
  void (*func)(Main *, PointerRNA **, int pointers_num, void *arg);
  void *arg;
  short alloc;
};

void BLK_callback_exec(Main *bmain, PointerRNA **pointers, int pointers_num, eCbEvent evt);
void BLK_callback_exec_null(Main *bmain, eCbEvent evt);
void BLK_callback_exec_id(Main *bmain, ID *id, eCbEvent evt);
void BLK_callback_exec_id_depsgraph(Main *bmain, ID *id, Depsgraph *depsgraph, eCbEvent evt);
void BLK_callback_exec_boolean(Main *bmain, bool value, eCbEvent evt);
void BLK_callback_exec_string(Main *bmain, const char *str, eCbEvent evt);
void BLK_callback_add(bCallbackFuncStore *funcstore, eCbEvent evt);
void BLK_callback_remove(bCallbackFuncStore *funcstore, eCbEvent evt);

void BLK_callback_global_init();
/**
 * Call on application exit.
 */
void BLK_callback_global_finalize();

}  // namespace blinder
