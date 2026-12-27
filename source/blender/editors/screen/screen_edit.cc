/* SPDX-FileCopyrightText: 2008 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edscr
 */

#include <cmath>
#include <cstring>
#include <limits>

#include "BLD_space_types.h"
#include "MEM_guardedalloc.h"

#include "BLD_object_types.h"
#include "BLD_scene_types.h"
#include "BLD_userdef_types.h"

#include "BLD_listbase.hh"
#include "BLD_rect.hh"
#include "BLD_string_utf8.hh"
#include "BLD_utildefines.hh"

#include "BLK_context.hh"
#include "BLK_global.hh"
#include "BLK_icons.hh"
#include "BLK_image.hh"
#include "BLK_layer.hh"
#include "BLK_lib_id.hh"
#include "BLK_main.hh"
#include "BLK_report.hh"
#include "BLK_scene.hh"
#include "BLK_screen.hh"
#include "BLK_sound.hh"
#include "BLK_workspace.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "ED_clip.hh"
#include "ED_node.hh"
#include "ED_screen.hh"
#include "ED_screen_types.hh"

#include "BLR_access.hh"
#include "BLR_enum_types.hh"

#include "UI_interface.hh"

#include "WM_message.hh"
#include "WM_toolsystem.hh"

#include "DEG_depsgraph_query.hh"

#include "screen_intern.hh" /* own module include */

namespace blinder {

/* adds no space data */
static ScrArea *screen_addarea_ex(ScrAreaMap *area_map,
                                  ScrVert *bottom_left,
                                  ScrVert *top_left,
                                  ScrVert *top_right,
                                  ScrVert *bottom_right,
                                  const eSpace_Type space_type)
{
  ScrArea *area = MEM_new<ScrArea>("addscrarea");

  area->v1 = bottom_left;
  area->v2 = top_left;
  area->v3 = top_right;
  area->v4 = bottom_right;
  area->spacetype = space_type;

  BLD_addtail(&area_map->areabase, area);

  return area;
}
static ScrArea *screen_addarea(bScreen *screen,
                               ScrVert *left_bottom,
                               ScrVert *left_top,
                               ScrVert *right_top,
                               ScrVert *right_bottom,
                               const eSpace_Type space_type)
{
  return screen_addarea_ex(
      AREAMAP_FROM_SCREEN(screen), left_bottom, left_top, right_top, right_bottom, space_type);
}

bScreen *screen_add(Main *bmain, const char *name, const rcti *rect)
{
  bScreen *screen = BLK_id_new<bScreen>(bmain, name);

  ScrVert *sv1 = screen_geom_vertex_add(screen, rect->xmin, rect->ymin);
  ScrVert *sv2 = screen_geom_vertex_add(screen, rect->xmin, rect->ymax - 1);
  ScrVert *sv3 = screen_geom_vertex_add(screen, rect->xmax - 1, rect->ymax - 1);
  ScrVert *sv4 = screen_geom_vertex_add(screen, rect->xmax - 1, rect->ymin);

  screen_geom_edge_add(screen, sv1, sv2);
  screen_geom_edge_add(screen, sv2, sv3);
  screen_geom_edge_add(screen, sv3, sv4);
  screen_geom_edge_add(screen, sv4, sv1);

  /* dummy type, no spacedata */
  screen_addarea(screen, sv1, sv2, sv3, sv4, SPACE_EMPTY);

  return screen;
}

eScreenDir area_getorientation(ScrArea *sa_a, ScrArea *sa_b)
{
  if (sa_a == nullptr || sa_b == nullptr || sa_a == sa_b) {
    return SCREEN_DIR_NONE;
  }

  short left_a = sa_a->v1->vec.x;
  short right_a = sa_a->v3->vec.x;
  short top_a = sa_a->v3->vec.y;
  short bottom_a = sa_a->v1->vec.y;

  short left_b = sa_b->v1->vec.x;
  short right_b = sa_b->v3->vec.x;
  short top_b = sa_b->v3->vec.y;
  short bottom_b = sa_b->v1->vec.y;

  /* How much these areas share a common edge. */
  short overlapx = std::min(right_a, right_b) - std::max(left_a, left_b);
  short overlapy = std::min(top_a, top_b) - std::max(bottom_a, bottom_b);

  /* Minimum overlap required. */
  const short minx = std::min({int(AREAJOINTOLERANCEX), right_a - left_a, right_b - left_b});
  const short miny = std::min({int(AREAJOINTOLERANCEY), top_a - bottom_a, top_b - bottom_b});

  if (top_a == bottom_b && overlapx >= minx) {
    return eScreenDir(1); /* sa_a to bottom of sa_b = N */
  }
  if (bottom_a == top_b && overlapx >= minx) {
    return eScreenDir(3); /* sa_a on top of sa_b = S */
  }
  if (left_a == right_b && overlapy >= miny) {
    return eScreenDir{}; /* sa_a to right of sa_b = W */
  }
  if (right_a == left_b && overlapy >= miny) {
    return eScreenDir(2); /* sa_a to left of sa_b = E */
  }

  return eScreenDir(-1);
}

void screen_area_spacelink_add(const Scene *scene, ScrArea *area, eSpace_Type space_type)
{
  SpaceType *stype = BLK_spacetype_from_id(space_type);
  SpaceLink *slink = stype->create(area, scene);

  area->regionbase = slink->regionbase;

  BLD_addhead(&area->spacedata, slink);
  slink->regionbase.clear_no_delete();
}

/* ****************** EXPORTED API TO OTHER MODULES *************************** */

/* screen sets cursor based on active region */
static void region_cursor_set_ex(wmWindow *win, ScrArea *area, ARegion *region, bool swin_changed)
{
  BLD_assert(WM_window_get_active_screen(win)->active_region == region);
  if (win->tag_cursor_refresh || swin_changed ||
      (region->runtime->type && region->runtime->type->event_cursor))
  {
    win->tag_cursor_refresh = false;
    ED_region_cursor_set(win, area, region);
  }
}

static void region_cursor_set(wmWindow *win, bool swin_changed)
{
  bScreen *screen = WM_window_get_active_screen(win);

  /* Don't touch cursor if something else is controlling it, like button handling. See #51739. */
  if (win->grabcursor) {
    return;
  }
  ED_screen_areas_iter (win, screen, area) {
    for (ARegion &region : area->regionbase) {
      if (&region == screen->active_region) {
        region_cursor_set_ex(win, area, &region, swin_changed);
        return;
      }
    }
  }
}

void ED_screen_do_listen(bContext *C, const wmNotifier *note)
{
  wmWindow *win = CTX_wm_window(C);
  bScreen *screen = CTX_wm_screen(C);

  /* generic notes */
  switch (note->category) {
    case NC_WM:
      if (note->data == ND_FILEREAD) {
        screen->do_draw = true;
      }
      break;
    case NC_WINDOW:
      if (WM_capabilities_flag() & WM_CAPABILITY_WINDOW_DECORATION_STYLES) {
        WM_window_decoration_style_apply(win, screen);
      }
      screen->do_draw = true;
      break;
    case NC_SCREEN:
      if (note->action == NA_EDITED) {
        if (WM_capabilities_flag() & WM_CAPABILITY_WINDOW_DECORATION_STYLES) {
          WM_window_decoration_style_apply(win, screen);
        }
        screen->do_draw = screen->do_refresh = true;
      }
      break;
    case NC_SCENE:
      if (note->data == ND_MODE) {
        region_cursor_set(win, true);
      }
      break;
  }
}

static bool region_poll(const bContext *C,
                        const bScreen *screen,
                        const ScrArea *area,
                        const ARegion *region)
{
  if (!region->runtime->type) {
    BLD_assert_unreachable();
    return false;
  }
  if (!region->runtime->type->poll) {
    /* Show region by default. */
    return true;
  }

  RegionPollParams params = {nullptr};
  params.screen = screen;
  params.area = area;
  params.region = region;
  params.context = C;

  return region->runtime->type->poll(&params);
}

bool area_regions_poll(bContext *C, const bScreen *screen, ScrArea *area)
{
  bScreen *prev_screen = CTX_wm_screen(C);
  ScrArea *prev_area = CTX_wm_area(C);
  ARegion *prev_region = CTX_wm_region(C);

  CTX_wm_screen_set(C, const_cast<bScreen *>(screen));
  CTX_wm_area_set(C, area);

  bool any_changed = false;
  for (ARegion &region : area->regionbase) {
    const int old_region_flag = region.flag;

    region.flag &= ~RGN_FLAG_POLL_FAILED;

    CTX_wm_region_set(C, &region);
    if (region_poll(C, screen, area, &region) == false) {
      region.flag |= RGN_FLAG_POLL_FAILED;
    }
    else if (region.runtime->type && region.runtime->type->on_poll_success) {
      region.runtime->type->on_poll_success(C, &region);
    }

    if (old_region_flag != region.flag) {
      any_changed = true;

      /* Enforce complete re-init. */
      region.v2d.flag &= ~V2D_IS_INIT;

      const bool is_hidden = region.flag & (RGN_FLAG_HIDDEN | RGN_FLAG_POLL_FAILED);
      /* Don't re-init areas, caller is expected to handle that. In fact, this code might actually
       * run as part of #ED_area_init(). */
      const bool do_init = false;
      ED_region_visibility_change_update_ex(C, area, &region, is_hidden, do_init);
    }
  }

  CTX_wm_screen_set(C, prev_screen);
  CTX_wm_area_set(C, prev_area);
  CTX_wm_region_set(C, prev_region);

  return any_changed;
}

/**
 * \return true if any region polling state changed, and a screen refresh is needed.
 */
static bool screen_regions_poll(bContext *C, wmWindow *win, const bScreen *screen)
{
  wmWindow *prev_win = CTX_wm_window(C);
  ScrArea *prev_area = CTX_wm_area(C);
  ARegion *prev_region = CTX_wm_region(C);

  CTX_wm_window_set(C, win);

  bool any_changed = false;
  ED_screen_areas_iter (win, screen, area) {
    if (area_regions_poll(C, screen, area)) {
      any_changed = true;
    }
  }

  CTX_wm_window_set(C, prev_win);
  CTX_wm_area_set(C, prev_area);
  CTX_wm_region_set(C, prev_region);

  return any_changed;
}

/**
 * Refreshes the active screen of \a win if #bScreen.do_refresh is set. Region polling is also done
 * here, which will trigger a refresh on changes.
 *
 * Screen refreshes should only be necessary if the screen layout changes in some way.
 */
static void screen_refresh_if_needed(bContext *C, wmWindowManager *wm, wmWindow *win)
{
  bScreen *screen = WM_window_get_active_screen(win);

  /* Exception for background mode, we only need the screen context. */
  if (!G.background) {
    if (screen->do_refresh) {
      ED_screen_areas_iter (win, screen, area) {
        /* Ensure all area and region types are set before polling, it depends on it (see #130583).
         */
        ED_area_and_region_types_init(area);
      }
    }

    /* Returns true if a change was done that requires refreshing. */
    if (screen_regions_poll(C, win, screen)) {
      screen->do_refresh = true;
    }

    if (!screen->do_refresh) {
      return;
    }

    /* Called even when creating the ghost window fails in #WM_window_open. */
    if (win->runtime->ghostwin) {
      /* Header size depends on DPI, let's verify. */
      WM_window_dpi_set_userdef(win);
    }

    ED_screen_global_areas_refresh(win);

    screen_geom_vertices_scale(win, screen);

    ED_screen_areas_iter (win, screen, area) {
      /* Set space-type and region callbacks, calls init() */
      /* Sets sub-windows for regions, adds handlers. */
      ED_area_init(C, win, area);
    }

    /* wake up animtimer */
    if (screen->animtimer) {
      WM_event_timer_sleep(wm, win, screen->animtimer, false);
    }
  }

  if (G.debug & G_DEBUG_EVENTS) {
    printf("%s: set screen\n", __func__);
  }
  screen->do_refresh = false;
  /* Prevent multi-window errors. */
  screen->winid = win->winid;

  screen->context = reinterpret_cast<void *>(ed_screen_context);
}

void ED_screen_refresh(bContext *C, wmWindowManager *wm, wmWindow *win)
{
  bScreen *screen = WM_window_get_active_screen(win);
  /* Enforce full refresh. */
  screen->do_refresh = true;
  screen_refresh_if_needed(C, wm, win);
}

void ED_screens_init(bContext *C, Main *bmain, wmWindowManager *wm)
{
  wmWindow *prev_ctx_win = CTX_wm_window(C);
  BLD_SCOPED_DEFER([&]() { CTX_wm_window_set(C, prev_ctx_win); });

  for (wmWindow &win : wm->windows) {
    /* Region polls may need window/screen context. */
    CTX_wm_window_set(C, &win);

    if (BLK_workspace_active_get(win.workspace_hook) == nullptr) {
      BLK_workspace_active_set(win.workspace_hook, bmain->workspaces.first());
    }

    ED_screen_refresh(C, wm, &win);
    if (win.runtime->eventstate) {
      ED_screen_set_active_region(nullptr, &win, win.runtime->eventstate->xy);
    }
  }

  if (U.uiflag & USER_HEADER_FROM_PREF) {
    for (bScreen &screen : bmain->screens) {
      BLK_screen_header_alignment_reset(&screen);
    }
  }
}

void ED_screen_ensure_updated(bContext *C, wmWindowManager *wm, wmWindow *win)
{
  screen_refresh_if_needed(C, wm, win);
}

/* *********** exit calls are for closing running stuff ******** */

void ED_region_exit(bContext *C, ARegion *region)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  wmWindow *win = CTX_wm_window(C);
  ARegion *prevar = CTX_wm_region(C);

  if (region->runtime->type && region->runtime->type->exit) {
    region->runtime->type->exit(wm, region);
  }

  CTX_wm_region_set(C, region);

  WM_event_remove_handlers(C, &region->runtime->handlers);
  WM_event_modal_handler_region_replace(win, region, nullptr);

  /* Stop panel animation in this region if there are any. */
  for (Panel &panel : region->panels) {
    ui::panel_stop_animation(C, &panel);
  }

  if (region->regiontype == RGN_TYPE_TEMPORARY) {
    /* This may be a popup region such as a popover or splash screen.
     * In the case of popups which spawn popups it's possible for
     * the parent popup to be freed *before* a popup which created it.
     * The child may have a reference to the freed parent unless cleared here, see: #122132.
     *
     * Having parent popups freed before the popups they spawn could be investigated although
     * they're not technically nested as they're both stored in #Screen::regionbase. */
    WM_event_ui_handler_region_popup_replace(win, region, nullptr);
  }

  WM_draw_region_free(region);
  /* The region is not in a state that it can be visible in anymore. Reinitializing is needed. */
  region->runtime->visible = false;

  MEM_SAFE_DELETE(region->runtime->headerstr);

  if (region->runtime->regiontimer) {
    WM_event_timer_remove(wm, win, region->runtime->regiontimer);
    region->runtime->regiontimer = nullptr;
  }

  WM_msgbus_clear_by_owner(wm->runtime->message_bus, region);

  CTX_wm_region_set(C, prevar);
}

void ED_area_exit(bContext *C, ScrArea *area)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  wmWindow *win = CTX_wm_window(C);
  ScrArea *prevsa = CTX_wm_area(C);

  if (area->type && area->type->exit) {
    area->type->exit(wm, area);
  }

  CTX_wm_area_set(C, area);

  for (ARegion &region : area->regionbase) {
    ED_region_exit(C, &region);
  }

  WM_event_remove_handlers(C, &area->handlers);
  WM_event_modal_handler_area_replace(win, area, nullptr);

  CTX_wm_area_set(C, prevsa);
}

void ED_screen_exit(bContext *C, wmWindow *window, bScreen *screen)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  wmWindow *prevwin = CTX_wm_window(C);

  CTX_wm_window_set(C, window);

  if (screen->animtimer) {
    screen_stop_playback(CTX_data_main(C), wm, window, screen);
  }
  screen->animtimer = nullptr;
  screen->scrubbing = false;

  screen->active_region = nullptr;

  for (ARegion &region : screen->regionbase) {
    ED_region_exit(C, &region);
  }
  for (ScrArea &area : screen->areabase) {
    ED_area_exit(C, &area);
  }
  /* Don't use ED_screen_areas_iter here, it skips hidden areas. */
  for (ScrArea &area : window->global_areas.areabase) {
    ED_area_exit(C, &area);
  }

  /* mark it available for use for other windows */
  screen->winid = 0;

  if (prevwin && !WM_window_is_temp_screen(prevwin)) {
    /* use previous window if possible */
    CTX_wm_window_set(C, prevwin);
  }
  else {
    /* none otherwise */
    CTX_wm_window_set(C, nullptr);
  }
}

StringRefNull ED_area_name(const ScrArea *area)
{
  if (area->type && area->type->space_name_get) {
    return area->type->space_name_get(area);
  }

  const int index = BLR_enum_from_value(rna_enum_space_type_items, area->spacetype);
  const EnumPropertyItem item = rna_enum_space_type_items[index];
  return item.name;
}

/* *********************************** */

/* case when on area-edge or in azones, or outside window */
static void screen_cursor_set(wmWindow *win, const int xy[2])
{
  const bScreen *screen = WM_window_get_active_screen(win);
  AZone *az = nullptr;
  ScrArea *area = nullptr;

  for (ScrArea &area_iter : screen->areabase) {
    az = ED_area_actionzone_find_xy(&area_iter, xy);
    /* We used to exclude AZONE_REGION_SCROLL as those used
     * to overlap screen edges, but they no longer do so. */
    if (az) {
      area = &area_iter;
      break;
    }
  }

  if (area) {
    if (az->type == AZONE_AREA) {
      WM_cursor_set(win, WM_CURSOR_EDIT);
    }
    else if (az->type == AZONE_REGION_SCROLL) {
      WM_cursor_set(win, WM_CURSOR_DEFAULT);
    }
    else if (az->type == AZONE_REGION_QUAD) {
      WM_cursor_set(win, WM_CURSOR_NSEW_SCROLL);
    }
    else if (az->type == AZONE_REGION) {
      if (ELEM(az->edge, AE_LEFT_TO_TOPRIGHT, AE_RIGHT_TO_TOPLEFT)) {
        WM_cursor_set(win, WM_CURSOR_X_MOVE);
      }
      else {
        WM_cursor_set(win, WM_CURSOR_Y_MOVE);
      }
    }
  }
  else {
    ScrEdge *actedge = screen_geom_find_active_scredge(win, screen, xy[0], xy[1]);

    if (actedge) {
      if (screen_geom_edge_is_horizontal(actedge)) {
        rcti screen_rect;
        WM_window_screen_rect_calc(win, &screen_rect);
        /* Check if edge is at top of screen (with small threshold that scales with interface). */
        if (actedge->v1->vec.y >= screen_rect.ymax - int(2.0f * UI_SCALE_FAC)) {
          WM_cursor_set(win, WM_CURSOR_DEFAULT);
        }
        else {
          WM_cursor_set(win, WM_CURSOR_Y_MOVE);
        }
      }
      else {
        WM_cursor_set(win, WM_CURSOR_X_MOVE);
      }
    }
    else {
      WM_cursor_set(win, WM_CURSOR_DEFAULT);
    }
  }
}

void ED_screen_set_active_region(bContext *C, wmWindow *win, const int xy[2])
{
  bScreen *screen = WM_window_get_active_screen(win);
  if (screen == nullptr) {
    return;
  }

  ScrArea *area = nullptr;
  ARegion *region_prev = screen->active_region;

  ED_screen_areas_iter (win, screen, area_iter) {
    if (xy[0] > (area_iter->totrct.xmin + BORDERPADDING) &&
        xy[0] < (area_iter->totrct.xmax - BORDERPADDING))
    {
      if (xy[1] > (area_iter->totrct.ymin + BORDERPADDING) &&
          xy[1] < (area_iter->totrct.ymax - BORDERPADDING))
      {
        if (ED_area_azones_update(area_iter, xy) == nullptr) {
          area = area_iter;
          break;
        }
      }
    }
  }
  if (area) {
    /* Make overlap active when mouse over. */
    for (ARegion &region : area->regionbase) {
      if (ED_region_contains_xy(&region, xy)) {
        screen->active_region = &region;
        break;
      }
    }
  }
  else {
    screen->active_region = nullptr;
  }

  if (region_prev != screen->active_region || !screen->active_region) {
    WM_window_status_area_tag_redraw(win);
  }

  /* Check for redraw headers. */
  if (region_prev != screen->active_region) {

    ED_screen_areas_iter (win, screen, area_iter) {
      bool do_draw = false;

      for (ARegion &region : area_iter->regionbase) {
        /* Call old area's deactivate if assigned. */
        if (&region == region_prev && area_iter->type && area_iter->type->deactivate) {
          area_iter->type->deactivate(area_iter);
        }

        if (&region == region_prev && &region != screen->active_region) {
          wmGizmoMap *gzmap = region_prev->runtime->gizmo_map;
          if (gzmap) {
            if (WM_gizmo_highlight_set(gzmap, nullptr)) {
              ED_region_tag_redraw_no_rebuild(region_prev);
            }
          }
        }

        if (ELEM(&region, region_prev, screen->active_region)) {
          do_draw = true;
        }
      }

      if (do_draw) {
        for (ARegion &region : area_iter->regionbase) {
          if (ELEM(region.regiontype, RGN_TYPE_HEADER, RGN_TYPE_TOOL_HEADER)) {
            ED_region_tag_redraw_no_rebuild(&region);
          }
        }
      }
    }

    /* Ensure test-motion values are never shared between regions. */
    const int mval[2] = {-1, -1};
    const bool use_cycle = !WM_cursor_test_motion_and_update(mval);
    UNUSED_VARS(use_cycle);
  }

  /* Cursors, for time being set always on edges,
   * otherwise the active region doesn't switch. */
  if (screen->active_region == nullptr) {
    screen_cursor_set(win, xy);
  }
  else {
    /* Notifier invokes freeing the buttons... causing a bit too much redraws. */
    region_cursor_set_ex(win, area, screen->active_region, region_prev != screen->active_region);

    if (region_prev != screen->active_region) {
      /* This used to be a notifier, but needs to be done immediate
       * because it can undo setting the right button as active due
       * to delayed notifier handling. */
      if (C) {
        ui::UI_screen_free_active_but_highlight(C, screen);
      }
    }
  }

}

/**
 * Add an area and geometry (screen-edges and -vertices) for it to \a area_map,
 * with coordinates/dimensions matching \a rect.
 */
static ScrArea *screen_area_create_with_geometry(ScrAreaMap *area_map,
                                                 const rcti *rect,
                                                 eSpace_Type space_type)
{
  ScrVert *bottom_left = screen_geom_vertex_add_ex(area_map, rect->xmin, rect->ymin);
  ScrVert *top_left = screen_geom_vertex_add_ex(area_map, rect->xmin, rect->ymax);
  ScrVert *top_right = screen_geom_vertex_add_ex(area_map, rect->xmax, rect->ymax);
  ScrVert *bottom_right = screen_geom_vertex_add_ex(area_map, rect->xmax, rect->ymin);

  screen_geom_edge_add_ex(area_map, bottom_left, top_left);
  screen_geom_edge_add_ex(area_map, top_left, top_right);
  screen_geom_edge_add_ex(area_map, top_right, bottom_right);
  screen_geom_edge_add_ex(area_map, bottom_right, bottom_left);

  return screen_addarea_ex(area_map, bottom_left, top_left, top_right, bottom_right, space_type);
}

static void screen_area_set_geometry_rect(ScrArea *area, const rcti *rect)
{
  area->v1->vec.x = rect->xmin;
  area->v1->vec.y = rect->ymin;
  area->v2->vec.x = rect->xmin;
  area->v2->vec.y = rect->ymax;
  area->v3->vec.x = rect->xmax;
  area->v3->vec.y = rect->ymax;
  area->v4->vec.x = rect->xmax;
  area->v4->vec.y = rect->ymin;
}

static void screen_global_area_refresh(wmWindow *win,
                                       bScreen *screen,
                                       const eSpace_Type space_type,
                                       GlobalAreaAlign align,
                                       const rcti *rect,
                                       const short height_cur,
                                       const short height_min,
                                       const short height_max)
{
  /* Full-screens shouldn't have global areas. Don't touch them. */
  if (screen->state == SCREENFULL) {
    return;
  }

  ScrArea *area = nullptr;
  for (ScrArea &area_iter : win->global_areas.areabase) {
    if (area_iter.spacetype == space_type) {
      area = &area_iter;
      break;
    }
  }

  if (area) {
    screen_area_set_geometry_rect(area, rect);
  }
  else {
    area = screen_area_create_with_geometry(&win->global_areas, rect, space_type);
    screen_area_spacelink_add(WM_window_get_active_scene(win), area, space_type);

    /* Data specific to global areas. */
    area->global = MEM_new<ScrGlobalAreaData>(__func__);
    area->global->size_max = height_max;
    area->global->size_min = height_min;
    area->global->align = align;
  }

  if (area->global->cur_fixed_height != height_cur) {
    /* Refresh layout if size changes. */
    area->global->cur_fixed_height = height_cur;
    screen->do_refresh = true;
  }
}

static int screen_global_header_size()
{
  return int(ceilf(ED_area_headersize() / UI_SCALE_FAC));
}

static void screen_global_topbar_area_refresh(wmWindow *win, bScreen *screen)
{
  const short size = screen_global_header_size();
  rcti rect;

  /* Use content rect to account for CSD, converted to inclusive bounds for area geometry. */
  WM_window_rect_calc(win, &rect);
  rect.xmax -= 1;
  rect.ymin = (rect.ymax - 1) - size;
  rect.ymax -= 1;

  screen_global_area_refresh(
      win, screen, SPACE_TOPBAR, GLOBAL_AREA_ALIGN_TOP, &rect, size, size, size);
}

static void screen_global_statusbar_area_refresh(wmWindow *win, bScreen *screen)
{
  const short size_min = 1;
  const short size_max = 0.85f * screen_global_header_size();
  const short size = (screen->flag & SCREEN_COLLAPSE_STATUSBAR) ? size_min : size_max;
  rcti rect;

  /* Use content rect to account for CSD, converted to inclusive bounds for area geometry. */
  WM_window_rect_calc(win, &rect);
  rect.xmax -= 1;
  rect.ymax = rect.ymin + size_max;

  screen_global_area_refresh(
      win, screen, SPACE_STATUSBAR, GLOBAL_AREA_ALIGN_BOTTOM, &rect, size, size_min, size_max);
}

void ED_screen_global_areas_refresh(wmWindow *win)
{
  /* Don't create global area for child and temporary windows. */
  bScreen *screen = BLK_workspace_active_screen_get(win->workspace_hook);
  if (!WM_window_is_main_top_level(win)) {
    if (win->global_areas.areabase.first_) {
      screen->do_refresh = true;
      BLK_screen_area_map_free(&win->global_areas);
    }
    return;
  }

  screen_global_topbar_area_refresh(win, screen);
  screen_global_statusbar_area_refresh(win, screen);
}

/* -------------------------------------------------------------------- */
/* Screen changing */

void screen_change_prepare(
    bScreen *screen_old, bScreen *screen_new, Main *bmain, bContext *C, wmWindow *win)
{
  UNUSED_VARS_NDEBUG(bmain);
  BLD_assert(BLD_findindex(&bmain->screens, screen_new) != -1);

  if (screen_old != screen_new) {
    wmTimer *wt = screen_old->animtimer;

    /* Remove popup handlers (menus), while unlikely, it's possible an "error"
     * popup is displayed when switching screens.
     * Ideally popups from reported errors would remain so the error isn't hidden from the user.
     * On the other hand this is a rare occurrence, script developers will often show errors
     * in a console too, so it's not such a priority to relocate these to the new screen.
     * See: #144958. */
    ui::popup_handlers_remove_all(C, &win->runtime->modalhandlers);

    /* remove handlers referencing areas in old screen */
    for (ScrArea &area : screen_old->areabase) {
      WM_event_remove_handlers_by_area(&win->runtime->modalhandlers, &area);
    }

    /* we put timer to sleep, so screen_exit has to think there's no timer */
    screen_old->animtimer = nullptr;
    if (wt) {
      WM_event_timer_sleep(CTX_wm_manager(C), win, wt, true);
    }
    ED_screen_exit(C, win, screen_old);

    /* Same scene, "transfer" playback to new screen. */
    if (wt) {
      screen_new->animtimer = wt;
    }
  }
}

void screen_change_update(bContext *C, wmWindow *win, bScreen *screen)
{
  Scene *scene = WM_window_get_active_scene(win);
  WorkSpace *workspace = BLK_workspace_active_get(win->workspace_hook);
  WorkSpaceLayout *layout = BLK_workspace_layout_find(workspace, screen);

  CTX_wm_window_set(C, win); /* stores C->wm.screen... hrmf */

  ED_screen_refresh(C, CTX_wm_manager(C), win);

  BLK_screen_view3d_scene_sync(screen, scene); /* sync new screen with scene data */
  WM_event_add_notifier(C, NC_WINDOW, nullptr);
  WM_event_add_notifier(C, NC_SCREEN | ND_LAYOUTSET, layout);

  /* Makes button highlights work. */
  WM_event_add_mousemove(win);
}

bool ED_screen_change(bContext *C, bScreen *screen)
{
  Main *bmain = CTX_data_main(C);
  wmWindow *win = CTX_wm_window(C);
  WorkSpace *workspace = BLK_workspace_active_get(win->workspace_hook);
  WorkSpaceLayout *layout = BLK_workspace_layout_find(workspace, screen);
  bScreen *screen_old = CTX_wm_screen(C);

  /* Get the actual layout/screen to be activated (guaranteed to be unused, even if that means
   * having to duplicate an existing one). */
  WorkSpaceLayout *layout_new = ED_workspace_screen_change_ensure_unused_layout(
      bmain, workspace, layout, layout, win);
  bScreen *screen_new = BLK_workspace_layout_screen_get(layout_new);

  screen_change_prepare(screen_old, screen_new, bmain, C, win);

  if (screen_old != screen_new) {
    WM_window_set_active_screen(win, workspace, screen_new);
    screen_change_update(C, win, screen_new);

    return true;
  }

  return false;
}

static void screen_set_3dview_camera(
    const Main &bmain, Scene *scene, ViewLayer *view_layer, ScrArea *area, View3D *v3d)
{
  /* Fix any cameras that are used in the 3d view but not in the scene. */
  BLK_screen_view3d_sync(v3d, scene);

  BLK_view_layer_synced_ensure(bmain, scene, view_layer);
  if (!v3d->camera || !BLK_view_layer_base_find(view_layer, v3d->camera)) {
    v3d->camera = BLK_view_layer_camera_find(bmain, scene, view_layer);
  }
  ListBaseT<ARegion> *regionbase;

  /* regionbase is in different place depending if space is active. */
  if (v3d == area->spacedata.first_) {
    regionbase = &area->regionbase;
  }
  else {
    regionbase = &v3d->regionbase;
  }

  for (ARegion &region : *regionbase) {
    if (region.regiontype != RGN_TYPE_WINDOW) {
      continue;
    }
    RegionView3D *rv3d = static_cast<RegionView3D *>(region.regiondata);
    /* Keep the information about RV3D_CAMOB even when no camera can be found.
     * This prevents jumping off the camera view while scrubbing through the
     * Sequencer with some Scene strips without scene. */
    if (!v3d->camera) {
      if (rv3d->persp == RV3D_CAMOB) {
        rv3d->persp = RV3D_PERSP;
        rv3d->rflag |= RV3D_WAS_CAMOB;
      }
    }
    else if ((rv3d->rflag & RV3D_WAS_CAMOB) != 0) {
      rv3d->persp = RV3D_CAMOB;
      rv3d->rflag &= ~RV3D_WAS_CAMOB;
    }
  }
}

void ED_screen_scene_change(bContext *C,
                            wmWindow *win,
                            Scene *scene,
                            const bool refresh_toolsystem)
{
#if 0
  ViewLayer *view_layer_old = WM_window_get_active_view_layer(win);
#endif

  /* Switch scene. */
  win->scene = scene;
  if (CTX_wm_window(C) == win) {
    CTX_data_scene_set(C, scene);
  }

  /* Ensure the view layer name is updated. */
  WM_window_ensure_active_view_layer(win);
  ViewLayer *view_layer = WM_window_get_active_view_layer(win);

#if 0
  /* Mode Syncing. */
  if (view_layer_old) {
    WorkSpace *workspace = CTX_wm_workspace(C);
    Object *obact_new = BLK_view_layer_active_object_get(view_layer);
    UNUSED_VARS(obact_new);
    eObjectMode object_mode_old = workspace->object_mode;
    Object *obact_old = BLK_view_layer_active_object_get(view_layer_old);
    UNUSED_VARS(obact_old, object_mode_old);
  }
#endif

  /* Update 3D view cameras. */
  const Main *bmain = CTX_data_main(C);
  const bScreen *screen = WM_window_get_active_screen(win);
  for (ScrArea &area : screen->areabase) {
    for (SpaceLink &sl : area.spacedata) {
      if (sl.spacetype == SPACE_VIEW3D) {
        View3D *v3d = reinterpret_cast<View3D *>(&sl);
        screen_set_3dview_camera(*bmain, scene, view_layer, &area, v3d);
      }
    }
  }

  if (refresh_toolsystem) {
    WM_toolsystem_refresh_screen_window(*bmain, win);
  }
}

ScrArea *ED_screen_full_newspace(bContext *C, ScrArea *area, int type)
{
  bScreen *newscreen = nullptr;
  ScrArea *newsa = nullptr;
  SpaceLink *newsl;

  if (!area || area->full == nullptr) {
    newscreen = ED_screen_state_maximized_create(C);
    newsa = newscreen->areabase.first();
    BLD_assert(newsa->spacetype == SPACE_EMPTY);
  }

  if (!newsa) {
    newsa = area;
  }

  BLD_assert(newsa);
  newsl = newsa->spacedata.first();

  /* Tag the active space before changing, so we can identify it when user wants to go back. */
  if (newsl && (newsl->link_flag & SPACE_FLAG_TYPE_TEMPORARY) == 0) {
    newsl->link_flag |= SPACE_FLAG_TYPE_WAS_ACTIVE;
  }

  ED_area_newspace(C, newsa, type, (newsl && newsl->link_flag & SPACE_FLAG_TYPE_TEMPORARY));

  if (newscreen) {
    ED_screen_change(C, newscreen);
  }

  return newsa;
}

void ED_screen_full_prevspace(bContext *C, ScrArea *area)
{
  BLD_assert(area->full);

  if (area->flag & AREA_FLAG_STACKED_FULLSCREEN) {
    /* Stacked full-screen -> only go back to previous area and don't toggle out of full-screen. */
    ED_area_prevspace(C, area);
  }
  else {
    ED_screen_restore_temp_type(C, area);
  }
}

void ED_screen_restore_temp_type(bContext *C, ScrArea *area)
{
  SpaceLink *sl = area->spacedata.first_as<SpaceLink>();

  /* In case nether functions below run. */
  ED_area_tag_redraw(area);

  if (sl->link_flag & SPACE_FLAG_TYPE_TEMPORARY) {
    ED_area_prevspace(C, area);
  }

  if (area->full) {
    ED_screen_state_toggle(C, CTX_wm_window(C), area, SCREENMAXIMIZED);
  }
}

void ED_screen_full_restore(bContext *C, ScrArea *area)
{
  wmWindow *win = CTX_wm_window(C);
  SpaceLink *sl = area->spacedata.first_as<SpaceLink>();
  bScreen *screen = CTX_wm_screen(C);
  eScreen_State state = (screen ? screen->state : SCREENMAXIMIZED);

  /* If full-screen area has a temporary space (such as a file browser or full-screen render
   * overlaid on top of an existing setup) then return to the previous space. */

  if (sl->next) {
    if (sl->link_flag & SPACE_FLAG_TYPE_TEMPORARY) {
      ED_screen_full_prevspace(C, area);
    }
    else {
      ED_screen_state_toggle(C, win, area, state);
    }
    /* WARNING: 'area' may be freed */
  }
  /* otherwise just tile the area again */
  else {
    ED_screen_state_toggle(C, win, area, state);
  }
}

/**
 * \param toggle_area: If this is set, its space data will be swapped with the one of the new empty
 *                     area, when toggling back it can be swapped back again.
 * \return The newly created screen with the non-normal area.
 *
 * \note The caller must run #ED_screen_change this is not done in this function
 * as it would attempt to initialize areas that don't yet have a space-type assigned
 * (converting them to 3D view without creating the space-data).
 */
static bScreen *screen_state_to_nonnormal(bContext *C,
                                          wmWindow *win,
                                          ScrArea *toggle_area,
                                          eScreen_State state)
{
  Main *bmain = CTX_data_main(C);
  WorkSpace *workspace = WM_window_get_active_workspace(win);

  /* change from SCREENNORMAL to new state */
  WorkSpaceLayout *layout_new;
  ScrArea *newa;
  char newname[MAX_ID_NAME - 2];

  BLD_assert(ELEM(state, SCREENMAXIMIZED, SCREENFULL));

  bScreen *oldscreen = WM_window_get_active_screen(win);

  oldscreen->state = state;
  SNPRINTF_UTF8(newname, "%s-%s", oldscreen->id.name + 2, "nonnormal");

  layout_new = ED_workspace_layout_add(bmain, workspace, win, newname);

  bScreen *screen = BLK_workspace_layout_screen_get(layout_new);
  screen->state = state;
  screen->redraws_flag = oldscreen->redraws_flag;
  screen->temp = oldscreen->temp;
  screen->flag = oldscreen->flag;

  /* timer */
  screen->animtimer = oldscreen->animtimer;
  oldscreen->animtimer = nullptr;

  newa = screen->areabase.first();

  /* swap area */
  if (toggle_area) {
    ED_area_data_swap(newa, toggle_area);
    newa->flag = toggle_area->flag; /* mostly for AREA_FLAG_WASFULLSCREEN */
    newa->quadview_ratio[0] = toggle_area->quadview_ratio[0];
    newa->quadview_ratio[1] = toggle_area->quadview_ratio[1];
  }

  if (state == SCREENFULL) {
    /* temporarily hide global areas */
    for (ScrArea &glob_area : win->global_areas.areabase) {
      glob_area.global->flag |= GLOBAL_AREA_IS_HIDDEN;
    }
    /* temporarily hide the side panels/header */
    for (ARegion &region : newa->regionbase) {
      region.flagfullscreen = region.flag;

      if (ELEM(region.regiontype,
               RGN_TYPE_UI,
               RGN_TYPE_HEADER,
               RGN_TYPE_TOOL_HEADER,
               RGN_TYPE_FOOTER,
               RGN_TYPE_TOOLS,
               RGN_TYPE_NAV_BAR,
               RGN_TYPE_EXECUTE,
               RGN_TYPE_ASSET_SHELF))
      {
        region.flag |= RGN_FLAG_HIDDEN;
      }
    }

    /* Temporarily hide gizmos and overlays. */
    screen->fullscreen_flag = eScreen_Fullscreen_Flag{};
    if (newa->spacetype == SPACE_VIEW3D) {
      View3D *v3d = newa->spacedata.first_as<View3D>();
      if (v3d && !(v3d->gizmo_flag & V3D_GIZMO_HIDE_NAVIGATE)) {
        screen->fullscreen_flag |= FULLSCREEN_RESTORE_GIZMO_NAVIGATE;
        v3d->gizmo_flag |= V3D_GIZMO_HIDE_NAVIGATE;
      }
      if (v3d && !(v3d->overlay.flag & V3D_OVERLAY_HIDE_TEXT)) {
        screen->fullscreen_flag |= FULLSCREEN_RESTORE_TEXT;
        v3d->overlay.flag |= V3D_OVERLAY_HIDE_TEXT;
      }
      if (v3d && (v3d->overlay.flag & V3D_OVERLAY_STATS)) {
        screen->fullscreen_flag |= FULLSCREEN_RESTORE_STATS;
        v3d->overlay.flag &= ~V3D_OVERLAY_STATS;
      }
    }
    else if (newa->spacetype == SPACE_CLIP) {
      SpaceClip *sc = newa->spacedata.first_as<SpaceClip>();
      if (sc && !(sc->gizmo_flag & SCLIP_GIZMO_HIDE_NAVIGATE)) {
        screen->fullscreen_flag |= FULLSCREEN_RESTORE_GIZMO_NAVIGATE;
        sc->gizmo_flag |= SCLIP_GIZMO_HIDE_NAVIGATE;
      }
    }
    else if (newa->spacetype == SPACE_SEQ) {
      SpaceSeq *sseq = newa->spacedata.first_as<SpaceSeq>();
      if (sseq && !(sseq->gizmo_flag & SEQ_GIZMO_HIDE_NAVIGATE)) {
        screen->fullscreen_flag |= FULLSCREEN_RESTORE_GIZMO_NAVIGATE;
        sseq->gizmo_flag |= SEQ_GIZMO_HIDE_NAVIGATE;
      }
    }
    else if (newa->spacetype == SPACE_IMAGE) {
      SpaceImage *sima = newa->spacedata.first_as<SpaceImage>();
      if (sima && !(sima->gizmo_flag & SI_GIZMO_HIDE_NAVIGATE)) {
        screen->fullscreen_flag |= FULLSCREEN_RESTORE_GIZMO_NAVIGATE;
        sima->gizmo_flag |= SI_GIZMO_HIDE_NAVIGATE;
      }
    }
  }

  if (toggle_area) {
    toggle_area->full = oldscreen;
  }
  newa->full = oldscreen;

  ED_area_tag_refresh(newa);

  return screen;
}

bScreen *ED_screen_state_maximized_create(bContext *C)
{
  return screen_state_to_nonnormal(C, CTX_wm_window(C), nullptr, SCREENMAXIMIZED);
}

ScrArea *ED_screen_state_toggle(bContext *C,
                                wmWindow *win,
                                ScrArea *area,
                                const eScreen_State state)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  WorkSpace *workspace = WM_window_get_active_workspace(win);

  if (area) {
    /* ensure we don't have a button active anymore, can crash when
     * switching screens with tooltip open because region and tooltip
     * are no longer in the same screen */
    for (ARegion &region : area->regionbase) {
      ui::blocklist_free(C, &region);
      if (region.runtime->regiontimer) {
        WM_event_timer_remove(wm, nullptr, region.runtime->regiontimer);
        region.runtime->regiontimer = nullptr;
      }
    }

    /* prevent hanging status prints */
    ED_area_status_text(area, nullptr);
    ED_workspace_status_text(C, nullptr);
  }
  bScreen *screen;
  if (area && area->full) {
    WorkSpaceLayout *layout_old = WM_window_get_active_layout(win);
    /* restoring back to SCREENNORMAL */
    screen = area->full;                                   /* the old screen to restore */
    bScreen *oldscreen = WM_window_get_active_screen(win); /* the one disappearing */

    BLD_assert(BLK_workspace_layout_screen_get(layout_old) != screen);
    BLD_assert(BLK_workspace_layout_screen_get(layout_old)->state != SCREENNORMAL);

    screen->state = SCREENNORMAL;
    screen->flag = oldscreen->flag;
    screen->fullscreen_flag = oldscreen->fullscreen_flag;

    /* Find old area we may have swapped dummy space data to. It's swapped back here. */
    ScrArea *fullsa = nullptr;
    for (ScrArea &old : screen->areabase) {
      /* area to restore from is always first */
      if (old.full && !fullsa) {
        fullsa = &old;
      }

      /* clear full screen state */
      old.full = nullptr;
    }

    area->full = nullptr;

    if (state == SCREENFULL) {
      /* unhide global areas */
      for (ScrArea &glob_area : win->global_areas.areabase) {
        glob_area.global->flag &= ~GLOBAL_AREA_IS_HIDDEN;
      }
      /* restore the old side panels/header visibility */
      for (ARegion &region : area->regionbase) {
        region.flag = eRegion_Flag(region.flagfullscreen);
      }
      /* Restore gizmos and overlays to their prior states. */
      if (area->spacetype == SPACE_VIEW3D) {
        View3D *v3d = area->spacedata.first_as<View3D>();
        if (v3d) {
          v3d->gizmo_flag = (screen->fullscreen_flag & FULLSCREEN_RESTORE_GIZMO_NAVIGATE) ?
                                v3d->gizmo_flag & ~V3D_GIZMO_HIDE_NAVIGATE :
                                v3d->gizmo_flag | V3D_GIZMO_HIDE_NAVIGATE;
          v3d->overlay.flag = (screen->fullscreen_flag & FULLSCREEN_RESTORE_TEXT) ?
                                  v3d->overlay.flag & ~V3D_OVERLAY_HIDE_TEXT :
                                  v3d->overlay.flag | V3D_OVERLAY_HIDE_TEXT;
          v3d->overlay.flag = (screen->fullscreen_flag & FULLSCREEN_RESTORE_STATS) ?
                                  v3d->overlay.flag | V3D_OVERLAY_STATS :
                                  v3d->overlay.flag & ~V3D_OVERLAY_STATS;
        }
      }
      else if (area->spacetype == SPACE_CLIP) {
        SpaceClip *sc = area->spacedata.first_as<SpaceClip>();
        if (sc) {
          sc->gizmo_flag = (screen->fullscreen_flag & FULLSCREEN_RESTORE_GIZMO_NAVIGATE) ?
                               sc->gizmo_flag & ~SCLIP_GIZMO_HIDE_NAVIGATE :
                               sc->gizmo_flag | SCLIP_GIZMO_HIDE_NAVIGATE;
        }
      }
      else if (area->spacetype == SPACE_SEQ) {
        SpaceSeq *sseq = area->spacedata.first_as<SpaceSeq>();
        if (sseq) {
          sseq->gizmo_flag = (screen->fullscreen_flag & FULLSCREEN_RESTORE_GIZMO_NAVIGATE) ?
                                 sseq->gizmo_flag & ~SEQ_GIZMO_HIDE_NAVIGATE :
                                 sseq->gizmo_flag | SEQ_GIZMO_HIDE_NAVIGATE;
        }
      }
      else if (area->spacetype == SPACE_IMAGE) {
        SpaceImage *sima = area->spacedata.first_as<SpaceImage>();
        if (sima) {
          sima->gizmo_flag = (screen->fullscreen_flag & FULLSCREEN_RESTORE_GIZMO_NAVIGATE) ?
                                 sima->gizmo_flag & ~SI_GIZMO_HIDE_NAVIGATE :
                                 sima->gizmo_flag | SI_GIZMO_HIDE_NAVIGATE;
        }
      }
    }

    if (fullsa) {
      ED_area_data_swap(fullsa, area);
      ED_area_tag_refresh(fullsa);
      fullsa->quadview_ratio[0] = area->quadview_ratio[0];
      fullsa->quadview_ratio[1] = area->quadview_ratio[1];
    }

    /* animtimer back */
    screen->animtimer = oldscreen->animtimer;
    oldscreen->animtimer = nullptr;

    ED_screen_change(C, screen);

    BLK_workspace_layout_remove(CTX_data_main(C), workspace, layout_old);

    /* After we've restored back to SCREENNORMAL, we have to wait with
     * screen handling as it uses the area coords which aren't updated yet.
     * Without doing so, the screen handling gets wrong area coords,
     * which in worst case can lead to crashes (see #43139) */
    screen->skip_handling = true;
  }
  else {
    ScrArea *toggle_area = area;

    /* use random area when we have no active one, e.g. when the
     * mouse is outside of the window and we open a file browser */
    if (!toggle_area || toggle_area->global) {
      bScreen *oldscreen = WM_window_get_active_screen(win);
      toggle_area = oldscreen->areabase.first();
    }

    screen = screen_state_to_nonnormal(C, win, toggle_area, state);

    ED_screen_change(C, screen);
  }

  BLD_assert(CTX_wm_screen(C) == screen);
  BLD_assert(CTX_wm_area(C) == nullptr); /* May have been freed. */

  /* Setting the area is only needed for Python scripts that call
   * operators in succession before returning to the main event loop.
   * Without this, scripts can't run any operators that require
   * an area after toggling full-screen for example (see: #89526).
   * NOTE: an old comment stated this was "bad code",
   * however it doesn't cause problems so leave as-is. */
  CTX_wm_area_set(C, screen->areabase.first());

  return screen->areabase.first();
}

ScrArea *ED_screen_temp_space_open(
    bContext *C, const char *title, eSpace_Type space_type, int display_type, bool dialog)
{
  switch (display_type) {
    case USER_TEMP_SPACE_DISPLAY_WINDOW:
      if (WM_window_open_temp(C, title, space_type, dialog)) {
        return CTX_wm_area(C);
      }
      break;
    case USER_TEMP_SPACE_DISPLAY_FULLSCREEN: {
      bScreen *ctx_screen = CTX_wm_screen(C);

      if (ctx_screen->state == SCREENMAXIMIZED) {
        /* Find the maximized area, check if it has the same type as the one we want to create. */
        for (ScrArea &screen_area : ctx_screen->areabase) {
          if (screen_area.full && screen_area.spacetype == space_type) {
            /* Return the existing area instead of recreating an area on top, which would make the
             * "Back to Previous" button seem ineffective. */
            return &screen_area;
          }
        }
      }

      ScrArea *ctx_area = CTX_wm_area(C);

      /* The current area is already fullscreen, stack the new area on top of it. */
      if (ctx_area != nullptr && ctx_area->full) {
        ScrArea *area = ctx_area;
        ED_area_newspace(C, ctx_area, space_type, true);
        area->flag |= AREA_FLAG_STACKED_FULLSCREEN;
        (area->spacedata.first())->link_flag |= SPACE_FLAG_TYPE_TEMPORARY;
        return area;
      }

      /* Create a new fullscreen area. */
      ScrArea *area = ED_screen_full_newspace(C, ctx_area, int(space_type));
      (area->spacedata.first())->link_flag |= SPACE_FLAG_TYPE_TEMPORARY;
      return area;
    }
  }

  return nullptr;
}

void ED_screen_animation_stop(Main *bmain,
                              wmWindowManager *wm,
                              FunctionRef<bool(const bScreen &screen)> should_stop_fn)
{
  /* Cannot use ED_window_animation_playing_no_scrub() here, because that only returns the window,
   * and we need the screen too. */
  for (wmWindow &win : wm->windows) {
    bScreen *screen = WM_window_get_active_screen(&win);
    if (!screen || !screen->animtimer) {
      continue;
    }
    if (!should_stop_fn(*screen)) {
      continue;
    }

    screen_stop_playback(bmain, wm, &win, screen);
  }
}

void ED_screen_animation_timer_remove(wmWindowManager *wm, wmWindow *win)
{
  /* `ED_screen_animation_playing` isn't used, as it also checks for screens with
   *  scrubbing enabled*/
  bScreen *stopscreen = ED_screen_animation_no_scrub(wm);
  if (!stopscreen) {
    return;
  }
  WM_event_timer_remove(wm, win, stopscreen->animtimer);
  stopscreen->animtimer = nullptr;
}

void ED_screen_animation_timer(
    bContext *C, Scene *scene, ViewLayer *view_layer, int redraws, int sync, int enable)
{
  bScreen *screen = CTX_wm_screen(C);
  wmWindowManager *wm = CTX_wm_manager(C);
  wmWindow *win = CTX_wm_window(C);

  ED_screen_animation_timer_remove(wm, win);

  if (enable) {
    ScreenAnimData *sad = MEM_new_zeroed<ScreenAnimData>("ScreenAnimData");

    screen->animtimer = WM_event_timer_add(wm, win, TIMER0, (1.0 / scene->frames_per_second()));

    sad->region = CTX_wm_region(C);
    sad->scene = scene;
    sad->view_layer = view_layer;

    sad->do_scene_syncing = false;

    sad->sfra = scene->r.cfra;
    /* Make sure that were are inside the scene or preview frame range. */
    BLK_scene_frame_clamp_for_playback(scene, enable > 0);
    if (scene->r.cfra != sad->sfra) {
      sad->flag |= ANIMPLAY_FLAG_JUMPED;
    }

    if (sad->flag & ANIMPLAY_FLAG_JUMPED) {
      DEG_id_tag_update(&scene->id, ID_RECALC_FRAME_CHANGE);
    }

    sad->redraws = redraws;
    sad->flag |= (enable < 0) ? ANIMPLAY_FLAG_REVERSE : 0;
    sad->flag |= (sync == 0) ? ANIMPLAY_FLAG_NO_SYNC : (sync == 1) ? ANIMPLAY_FLAG_SYNC : 0;

    ScrArea *area = CTX_wm_area(C);

    char spacetype = -1;

    if (area) {
      spacetype = area->spacetype;
    }

    sad->from_anim_edit = ELEM(spacetype, SPACE_GRAPH, SPACE_ACTION, SPACE_NLA);

    screen->animtimer->customdata = sad;
  }

  /* Notifier caught by top header, for button. */
  WM_event_add_notifier(C, NC_SCREEN | ND_ANIMPLAY, nullptr);
}

/* helper for screen_animation_play() - only to be used for TimeLine */
static ARegion *time_top_left_3dwindow(bScreen *screen)
{
  ARegion *region_top_left = nullptr;
  int min = 10000;

  for (ScrArea &area : screen->areabase) {
    if (area.spacetype == SPACE_VIEW3D) {
      for (ARegion &region : area.regionbase) {
        if (region.regiontype == RGN_TYPE_WINDOW) {
          if (region.winrct.xmin - region.winrct.ymin < min) {
            region_top_left = &region;
            min = region.winrct.xmin - region.winrct.ymin;
          }
        }
      }
    }
  }

  return region_top_left;
}

void ED_screen_animation_timer_update(bScreen *screen, int redraws)
{
  if (screen && screen->animtimer) {
    wmTimer *wt = screen->animtimer;
    ScreenAnimData *sad = static_cast<ScreenAnimData *>(wt->customdata);

    sad->redraws = redraws;
    sad->region = nullptr;
    if (redraws & TIME_REGION) {
      sad->region = time_top_left_3dwindow(screen);
    }
  }
}

void ED_update_for_newframe(Main *bmain, Depsgraph *depsgraph)
{
  Scene *scene = DEG_get_input_scene(depsgraph);

  DEG_time_tag_update(bmain);

  void *camera = BLK_scene_camera_switch_find(scene, int(BLK_scene_ctime_get(scene)));
  if (camera && scene->camera != camera) {
    scene->camera = static_cast<Object *>(camera);
    /* are there cameras in the views that are not in the scene? */
    for (bScreen &screen : bmain->screens) {
      BLK_screen_view3d_scene_sync(&screen, scene);
    }
    DEG_id_tag_update(&scene->id, ID_RECALC_SYNC_TO_EVAL | ID_RECALC_PARAMETERS);
  }

  ED_clip_update_frame(bmain, scene->r.cfra);

  /* this function applies the changes too */
  BLK_scene_graph_update_for_newframe(depsgraph);
}

Scene *ED_screen_scene_find_with_window(const bScreen *screen,
                                        const wmWindowManager *wm,
                                        wmWindow **r_window)
{
  for (wmWindow &win : wm->windows) {
    if (WM_window_get_active_screen(&win) == screen) {
      if (r_window) {
        *r_window = &win;
      }
      return WM_window_get_active_scene(&win);
    }
  }

  /* Can by nullptr when accessing a screen that isn't active. */
  return nullptr;
}

ScrArea *ED_screen_area_find_with_spacedata(const bScreen *screen,
                                            const SpaceLink *sl,
                                            const bool only_visible)
{
  if (only_visible) {
    for (ScrArea &area : screen->areabase) {
      if (area.spacedata.first() == sl) {
        return &area;
      }
    }
  }
  else {
    for (ScrArea &area : screen->areabase) {
      if (BLD_findindex(&area.spacedata, sl) != -1) {
        return &area;
      }
    }
  }
  return nullptr;
}

Scene *ED_screen_scene_find(const bScreen *screen, const wmWindowManager *wm)
{
  return ED_screen_scene_find_with_window(screen, wm, nullptr);
}

wmWindow *ED_screen_window_find(const bScreen *screen, const wmWindowManager *wm)
{
  for (wmWindow &win : wm->windows) {
    if (WM_window_get_active_screen(&win) == screen) {
      return &win;
    }
  }
  return nullptr;
}

}  // namespace blinder
