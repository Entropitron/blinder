/* SPDX-FileCopyrightText: 2026 Blinder Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 *
 * Headless stubs for desktop WindowManager chrome removed from Blinder:
 * hardware cursors, drag-and-drop, interactive gestures, stereo3d, tooltips,
 * playanim, and IME overlay drawing.
 */

#include <cstring>
#include <functional>
#include <optional>
#include <string>

#include "BLD_array.hh"
#include "BLD_listBase.h"
#include "BLD_math_vector_types.hh"
#include "BLD_span.hh"
#include "BLD_utildefines.hh"

#include "BLD_screen_types.h"
#include "BLD_windowmanager_types.h"

#include "WM_api.hh"
#include "WM_types.hh"
#include "wm.hh"
#include "wm_cursors.hh"
#include "wm_event_system.hh"
#include "wm_window.hh"

namespace blinder {

/* -------------------------------------------------------------------- */
/* Cursors (`wm_cursors.cc`) */

void wm_init_cursor_data() {}

void WM_cursor_set(wmWindow * /*win*/, int /*curs*/) {}

bool WM_cursor_set_from_tool(wmWindow * /*win*/, const ScrArea * /*area*/, const ARegion * /*region*/)
{
  return false;
}

bool WM_cursor_modal_is_set_ok(const wmWindow * /*win*/)
{
  return false;
}

void WM_cursor_modal_set(wmWindow * /*win*/, int /*val*/) {}

void WM_cursor_modal_restore(wmWindow * /*win*/) {}

void WM_cursor_wait(bool /*val*/) {}

void WM_cursor_grab_enable(wmWindow * /*win*/,
                           const eWM_CursorWrapAxis /*wrap*/,
                           const rcti * /*wrap_region*/,
                           const bool /*hide*/)
{
}

void WM_cursor_grab_disable(wmWindow * /*win*/, const int /*mouse_ungrab_xy*/[2]) {}

bool wm_cursor_arrow_move(wmWindow * /*win*/, const wmEvent * /*event*/)
{
  return false;
}

void WM_cursor_time(wmWindow * /*win*/, int /*nr*/) {}

void WM_cursor_progress(wmWindow * /*win*/, float /*progress_factor*/) {}

/* -------------------------------------------------------------------- */
/* Drag and drop (`wm_dragdrop.cc`) */

static ListBaseT<wmDropBox> g_empty_dropbox_list = {nullptr, nullptr};
static wmDropBox g_dummy_dropbox = {};
static const std::string g_empty_drag_string;

ListBaseT<wmDropBox> *WM_dropboxmap_find(const char * /*idname*/,
                                         int /*spaceid*/,
                                         int /*regionid*/)
{
  return &g_empty_dropbox_list;
}

wmDropBox *WM_dropbox_add(ListBaseT<wmDropBox> * /*lb*/,
                          const char * /*idname*/,
                          bool (*/*poll*/)(bContext *C, wmDrag *drag, const wmEvent *event),
                          void (*/*copy*/)(bContext *C, wmDrag *drag, wmDropBox *drop),
                          void (*/*cancel*/)(Main *bmain, wmDrag *drag, wmDropBox *drop),
                          WMDropboxTooltipFunc /*tooltip*/)
{
  g_dummy_dropbox = {};
  return &g_dummy_dropbox;
}

void WM_drag_global_prefetch_handler_add(
    const eWM_DragDataType /*drag_type*/,
    const std::function<void(bContext &C, wmDrag &drag)> /*on_drag_start*/)
{
}

void WM_dropbox_update_ot() {}

void wm_dropbox_free() {}

wmDrag *WM_drag_data_create(
    bContext * /*C*/, int /*icon*/, eWM_DragDataType /*type*/, void * /*poin*/, uint /*flags*/)
{
  return nullptr;
}

void WM_event_start_prepared_drag(bContext * /*C*/, wmDrag * /*drag*/) {}

void WM_event_start_drag(
    bContext * /*C*/, int /*icon*/, eWM_DragDataType /*type*/, void * /*poin*/, uint /*flags*/)
{
}

void wm_drags_exit(wmWindowManager * /*wm*/, wmWindow * /*win*/) {}

void WM_event_drag_image(wmDrag * /*drag*/, const ImBuf * /*imb*/, float /*scale*/) {}

void WM_event_drag_path_override_poin_data_with_space_file_paths(const bContext * /*C*/,
                                                                 wmDrag * /*drag*/)
{
}

void WM_event_drag_preview_icon(wmDrag * /*drag*/, int /*icon_id*/) {}

void WM_drag_data_free(eWM_DragDataType /*dragtype*/, void * /*poin*/) {}

void WM_drag_free(wmDrag * /*drag*/) {}

void WM_drag_free_list(ListBaseT<wmDrag> * /*lb*/) {}

void wm_drop_prepare(bContext * /*C*/, wmDrag * /*drag*/, wmDropBox * /*drop*/) {}

void wm_drop_end(bContext * /*C*/, wmDrag * /*drag*/, wmDropBox * /*drop*/) {}

void wm_drags_handle_events(bContext * /*C*/, const wmEvent * /*event*/) {}

wm::OpCallContext wm_drop_operator_context_get(const wmDropBox * /*drop*/)
{
  return wm::OpCallContext::InvokeDefault;
}

void WM_drag_add_local_ID(wmDrag * /*drag*/, ID * /*id*/, ID * /*from_parent*/) {}

ID *WM_drag_get_local_ID(const wmDrag * /*drag*/, short /*idcode*/)
{
  return nullptr;
}

ID *WM_drag_get_local_ID_from_event(const wmEvent * /*event*/, short /*idcode*/)
{
  return nullptr;
}

bool WM_drag_is_ID_type(const wmDrag * /*drag*/, int /*idcode*/)
{
  return false;
}

wmDragAsset *WM_drag_create_asset_data(const asset_system::AssetRepresentation * /*asset*/,
                                       const AssetImportSettings & /*import_settings*/)
{
  return nullptr;
}

wmDragAsset *WM_drag_get_asset_data(const wmDrag * /*drag*/, int /*idcode*/)
{
  return nullptr;
}

AssetMetaData *WM_drag_get_asset_meta_data(const wmDrag * /*drag*/, int /*idcode*/)
{
  return nullptr;
}

ID *WM_drag_asset_id_import(const bContext * /*C*/,
                            wmDragAsset * /*asset_drag*/,
                            const int /*flag_extra*/)
{
  return nullptr;
}

bool WM_drag_asset_will_import_linked(const wmDrag * /*drag*/)
{
  return false;
}

bool WM_drag_asset_will_import_packed(const wmDrag * /*drag*/)
{
  return false;
}

ID *WM_drag_get_local_ID_or_import_from_asset(const bContext * /*C*/,
                                              const wmDrag * /*drag*/,
                                              int /*idcode*/)
{
  return nullptr;
}

void WM_drag_free_imported_drag_ID(Main * /*bmain*/, wmDrag * /*drag*/, wmDropBox * /*drop*/) {}

wmDragAssetCatalog *WM_drag_get_asset_catalog_data(const wmDrag * /*drag*/)
{
  return nullptr;
}

void WM_drag_add_asset_list_item(wmDrag * /*drag*/,
                                 const asset_system::AssetRepresentation * /*asset*/)
{
}

const ListBaseT<wmDragAssetListItem> *WM_drag_asset_list_get(const wmDrag * /*drag*/)
{
  return nullptr;
}

std::optional<bool> wm_drag_asset_path_exists(const wmDrag * /*drag*/)
{
  return std::nullopt;
}

wmDragPath *WM_drag_create_path_data(Span<const char *> /*paths*/)
{
  return nullptr;
}

const char *WM_drag_get_single_path(const wmDrag * /*drag*/)
{
  return nullptr;
}

const char *WM_drag_get_single_path(const wmDrag * /*drag*/, int /*file_type*/)
{
  return nullptr;
}

bool WM_drag_has_path_file_type(const wmDrag * /*drag*/, int /*file_type*/)
{
  return false;
}

Span<std::string> WM_drag_get_paths(const wmDrag * /*drag*/)
{
  return {};
}

int WM_drag_get_path_file_type(const wmDrag * /*drag*/)
{
  return 0;
}

const std::string &WM_drag_get_string(const wmDrag * /*drag*/)
{
  return g_empty_drag_string;
}

std::string WM_drag_get_string_firstline(const wmDrag * /*drag*/)
{
  return {};
}

const std::string WM_drag_get_item_name(wmDrag * /*drag*/)
{
  return {};
}

void WM_drag_draw_item_name_fn(bContext * /*C*/,
                               wmWindow * /*win*/,
                               wmDrag * /*drag*/,
                               const int /*xy*/[2])
{
}

void WM_drag_draw_default_fn(bContext * /*C*/,
                             wmWindow * /*win*/,
                             wmDrag * /*drag*/,
                             const int /*xy*/[2])
{
}

void wm_drags_draw(bContext * /*C*/, wmWindow * /*win*/) {}

/* -------------------------------------------------------------------- */
/* Gestures (`wm_gesture.cc`, `wm_gesture_ops.cc`) */

wmGesture *WM_gesture_new(wmWindow * /*window*/,
                          const ARegion * /*region*/,
                          const wmEvent * /*event*/,
                          int /*type*/)
{
  return nullptr;
}

void WM_gesture_end(wmWindow * /*win*/, wmGesture * /*gesture*/) {}

void WM_gestures_free_all(wmWindow * /*win*/) {}

void WM_gestures_remove(wmWindow * /*win*/) {}

bool WM_gesture_is_modal_first(const wmGesture * /*gesture*/)
{
  return false;
}

void wm_gesture_draw(wmWindow * /*win*/) {}

void wm_gesture_tag_redraw(wmWindow * /*win*/) {}

wmOperatorStatus WM_gesture_box_invoke(bContext * /*C*/,
                                       wmOperator * /*op*/,
                                       const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

wmOperatorStatus WM_gesture_box_modal(bContext * /*C*/,
                                      wmOperator * /*op*/,
                                      const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

void WM_gesture_box_cancel(bContext * /*C*/, wmOperator * /*op*/) {}

wmOperatorStatus WM_gesture_circle_invoke(bContext * /*C*/,
                                          wmOperator * /*op*/,
                                          const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

wmOperatorStatus WM_gesture_circle_modal(bContext * /*C*/,
                                         wmOperator * /*op*/,
                                         const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

void WM_gesture_circle_cancel(bContext * /*C*/, wmOperator * /*op*/) {}

wmOperatorStatus WM_gesture_lines_invoke(bContext * /*C*/,
                                         wmOperator * /*op*/,
                                         const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

wmOperatorStatus WM_gesture_lines_modal(bContext * /*C*/,
                                        wmOperator * /*op*/,
                                        const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

void WM_gesture_lines_cancel(bContext * /*C*/, wmOperator * /*op*/) {}

wmOperatorStatus WM_gesture_lasso_invoke(bContext * /*C*/,
                                         wmOperator * /*op*/,
                                         const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

wmOperatorStatus WM_gesture_lasso_modal(bContext * /*C*/,
                                        wmOperator * /*op*/,
                                        const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

void WM_gesture_lasso_cancel(bContext * /*C*/, wmOperator * /*op*/) {}

Array<int2> WM_gesture_lasso_path_to_array(bContext * /*C*/, wmOperator * /*op*/)
{
  return {};
}

wmOperatorStatus WM_gesture_polyline_invoke(bContext * /*C*/,
                                            wmOperator * /*op*/,
                                            const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

wmOperatorStatus WM_gesture_polyline_modal(bContext * /*C*/,
                                           wmOperator * /*op*/,
                                           const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

void WM_gesture_polyline_cancel(bContext * /*C*/, wmOperator * /*op*/) {}

wmOperatorStatus WM_gesture_straightline_invoke(bContext * /*C*/,
                                                wmOperator * /*op*/,
                                                const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

wmOperatorStatus WM_gesture_straightline_active_side_invoke(bContext * /*C*/,
                                                            wmOperator * /*op*/,
                                                            const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

wmOperatorStatus WM_gesture_straightline_modal(bContext * /*C*/,
                                               wmOperator * /*op*/,
                                               const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

wmOperatorStatus WM_gesture_straightline_oneshot_modal(bContext * /*C*/,
                                                       wmOperator * /*op*/,
                                                       const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

void WM_gesture_straightline_cancel(bContext * /*C*/, wmOperator * /*op*/) {}

/* -------------------------------------------------------------------- */
/* Playanim (`wm_playanim.cc`) */

int WM_main_playanim(int /*argc*/, const char ** /*argv*/)
{
  return 0;
}

/* -------------------------------------------------------------------- */
/* Stereo 3D (`wm_stereo.cc`) */

void wm_stereo3d_draw_sidebyside(wmWindow * /*win*/, int /*view*/) {}

void wm_stereo3d_draw_topbottom(wmWindow * /*win*/, int /*view*/) {}

bool WM_stereo3d_enabled(wmWindow * /*win*/, bool /*skip_stereo3d_check*/)
{
  return false;
}

void wm_stereo3d_mouse_offset_apply(wmWindow * /*win*/, int /*r_mouse_xy*/[2]) {}

wmOperatorStatus wm_stereo3d_set_exec(bContext * /*C*/, wmOperator * /*op*/)
{
  return OPERATOR_CANCELLED;
}

wmOperatorStatus wm_stereo3d_set_invoke(bContext * /*C*/,
                                        wmOperator * /*op*/,
                                        const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

void wm_stereo3d_set_draw(bContext * /*C*/, wmOperator * /*op*/) {}

bool wm_stereo3d_set_check(bContext * /*C*/, wmOperator * /*op*/)
{
  return false;
}

void wm_stereo3d_set_cancel(bContext * /*C*/, wmOperator * /*op*/) {}

/* -------------------------------------------------------------------- */
/* Tooltips (`wm_tooltip.cc`) */

double WM_tooltip_time_closed()
{
  return 0.0;
}

void WM_tooltip_immediate_init(bContext * /*C*/,
                               wmWindow * /*win*/,
                               ScrArea * /*area*/,
                               ARegion * /*region*/,
                               wmTooltipInitFn /*init*/)
{
}

void WM_tooltip_timer_init_ex(bContext * /*C*/,
                              wmWindow * /*win*/,
                              ScrArea * /*area*/,
                              ARegion * /*region*/,
                              wmTooltipInitFn /*init*/,
                              double /*delay*/)
{
}

void WM_tooltip_timer_init(bContext * /*C*/,
                           wmWindow * /*win*/,
                           ScrArea * /*area*/,
                           ARegion * /*region*/,
                           wmTooltipInitFn /*init*/)
{
}

void WM_tooltip_timer_clear(bContext * /*C*/, wmWindow * /*win*/) {}

void WM_tooltip_clear(bContext * /*C*/, wmWindow * /*win*/) {}

void WM_tooltip_init(bContext * /*C*/, wmWindow * /*win*/) {}

void WM_tooltip_refresh(bContext * /*C*/, wmWindow * /*win*/) {}

}  // namespace blinder

#ifdef WITH_INPUT_IME
#  include "ED_ime.hh"

namespace blinder::ed::ime {

void region_overlay_draw(wmWindow * /*win*/,
                         const ARegion * /*region*/,
                         const float /*pixelsize*/,
                         const ARegionIMECursor & /*cursor*/)
{
}

}  // namespace blinder::ed::ime
#endif
