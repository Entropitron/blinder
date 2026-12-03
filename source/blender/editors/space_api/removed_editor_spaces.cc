/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edscenetypes
 *
 * Empty stand-ins for the properties, preferences, and clip editors.
 * Asset-library preference helpers live with the asset editor.
 */

#include <algorithm>
#include <string>

#include "MEM_guardedalloc.h"

#include "DNA_screen_types.h"
#include "DNA_space_types.h"
#include "DNA_userdef_types.h"

#include "BLI_listbase.hh"
#include "BLI_rect.hh"
#include "BLI_string_utf8.hh"

#include "BKE_movieclip.hh"
#include "BKE_screen.hh"

#include "BLO_read_write.hh"

#include "ED_buttons.hh"
#include "ED_clip.hh"
#include "ED_space_api.hh"
#include "ED_userpref.hh"

#include "UI_interface_c.hh"
#include "UI_interface_types.hh"

namespace blender {

void ED_operatortypes_userpref() {}

Vector<int> ED_userpref_tabs_list(SpaceUserPref * /*prefs*/)
{
  return {};
}

bool ED_userpref_tab_has_search_result(SpaceUserPref * /*sprefs*/, int /*index*/)
{
  return false;
}

void ED_userpref_search_string_set(SpaceUserPref * /*sprefs*/, const char * /*value*/) {}

int ED_userpref_search_string_length(SpaceUserPref * /*sprefs*/)
{
  return 0;
}

const char *ED_userpref_search_string_get(SpaceUserPref * /*sprefs*/)
{
  return "";
}

Vector<eSpaceButtons_Context> ED_buttons_tabs_list(const SpaceProperties * /*sbuts*/,
                                                   bool /*apply_filter*/)
{
  return {};
}

void ED_buttons_visible_tabs_menu(bContext * /*C*/, ui::Layout * /*layout*/, void * /*arg*/) {}

void ED_buttons_navbar_menu(bContext * /*C*/, ui::Layout * /*layout*/, void * /*arg*/) {}

bool ED_buttons_tab_has_search_result(SpaceProperties * /*sbuts*/, int /*index*/)
{
  return false;
}

void ED_buttons_search_string_set(SpaceProperties * /*sbuts*/, const char * /*value*/) {}

int ED_buttons_search_string_length(SpaceProperties * /*sbuts*/)
{
  return 0;
}

const char *ED_buttons_search_string_get(SpaceProperties * /*sbuts*/)
{
  return "";
}

bool ED_buttons_should_sync_with_outliner(const bContext * /*C*/,
                                          const SpaceProperties * /*sbuts*/,
                                          ScrArea * /*area*/)
{
  return false;
}

void ED_buttons_set_context(const bContext * /*C*/,
                            SpaceProperties * /*sbuts*/,
                            PointerRNA * /*ptr*/,
                            eSpaceButtons_Context /*context*/)
{
}

bool ED_space_clip_poll(bContext * /*C*/)
{
  return false;
}
bool ED_space_clip_view_clip_poll(bContext * /*C*/)
{
  return false;
}
bool ED_space_clip_view_clip_with_region_poll(bContext * /*C*/)
{
  return false;
}
bool ED_space_clip_tracking_poll(bContext * /*C*/)
{
  return false;
}
bool ED_space_clip_maskedit_poll(bContext * /*C*/)
{
  return false;
}
bool ED_space_clip_maskedit_visible_splines_poll(bContext * /*C*/)
{
  return false;
}
bool ED_space_clip_maskedit_mask_poll(bContext * /*C*/)
{
  return false;
}
bool ED_space_clip_maskedit_mask_visible_splines_poll(bContext * /*C*/)
{
  return false;
}

MovieClip *ED_space_clip_get_clip(const SpaceClip *sc)
{
  return sc ? sc->clip : nullptr;
}

void ED_space_clip_get_size(const SpaceClip *sc, int *r_width, int *r_height)
{
  if (sc && sc->clip) {
    BKE_movieclip_get_size(sc->clip, &sc->user, r_width, r_height);
  }
  else {
    *r_width = 1;
    *r_height = 1;
  }
}

void ED_space_clip_get_size_fl(const SpaceClip *sc, float r_size[2])
{
  int size_i[2];
  ED_space_clip_get_size(sc, &size_i[0], &size_i[1]);
  r_size[0] = size_i[0];
  r_size[1] = size_i[1];
}

void ED_space_clip_get_zoom(const SpaceClip *sc,
                            const ARegion *region,
                            float *r_zoomx,
                            float *r_zoomy)
{
  int width = 1;
  int height = 1;
  ED_space_clip_get_size(sc, &width, &height);
  width = std::max(width, 1);
  height = std::max(height, 1);
  *r_zoomx = float(BLI_rcti_size_x(&region->winrct) + 1) /
             (BLI_rctf_size_x(&region->v2d.cur) * width);
  *r_zoomy = float(BLI_rcti_size_y(&region->winrct) + 1) /
             (BLI_rctf_size_y(&region->v2d.cur) * height);
}

void ED_space_clip_get_aspect(const SpaceClip *sc, float *r_aspx, float *r_aspy)
{
  if (sc && sc->clip) {
    BKE_movieclip_get_aspect(sc->clip, r_aspx, r_aspy);
  }
  else {
    *r_aspx = *r_aspy = 1.0f;
  }
}

void ED_space_clip_get_aspect_dimension_aware(const SpaceClip *sc, float *r_aspx, float *r_aspy)
{
  ED_space_clip_get_aspect(sc, r_aspx, r_aspy);
}

int ED_space_clip_get_clip_frame_number(const SpaceClip *sc)
{
  if (sc == nullptr || sc->clip == nullptr) {
    return 0;
  }
  return int(BKE_movieclip_remap_scene_to_clip_frame(sc->clip, sc->user.framenr));
}

ImBuf *ED_space_clip_get_buffer(const SpaceClip * /*sc*/)
{
  return nullptr;
}

ImBuf *ED_space_clip_get_stable_buffer(const SpaceClip * /*sc*/,
                                       float /*loc*/[2],
                                       float * /*scale*/,
                                       float * /*angle*/)
{
  return nullptr;
}

bool ED_space_clip_get_position(const SpaceClip * /*sc*/,
                                const ARegion * /*region*/,
                                const int /*mval*/[2],
                                float r_fpos[2])
{
  r_fpos[0] = r_fpos[1] = 0.0f;
  return false;
}

bool ED_space_clip_color_sample(const SpaceClip * /*sc*/,
                                const ARegion * /*region*/,
                                const int /*mval*/[2],
                                float r_col[3])
{
  r_col[0] = r_col[1] = r_col[2] = 0.0f;
  return false;
}

void ED_clip_update_frame(const Main * /*mainp*/, int /*cfra*/) {}

bool ED_clip_view_selection(const bContext * /*C*/, const ARegion * /*region*/, bool /*fit*/)
{
  return false;
}

void ED_clip_select_all(const SpaceClip * /*sc*/, int /*action*/, bool *r_has_selection)
{
  if (r_has_selection) {
    *r_has_selection = false;
  }
}

bool ED_clip_can_select(bContext * /*C*/)
{
  return false;
}

void ED_clip_point_undistorted_pos(const SpaceClip * /*sc*/, const float co[2], float r_co[2])
{
  r_co[0] = co[0];
  r_co[1] = co[1];
}

void ED_clip_point_stable_pos(const SpaceClip * /*sc*/,
                              const ARegion * /*region*/,
                              float x,
                              float y,
                              float *xr,
                              float *yr)
{
  *xr = x;
  *yr = y;
}

void ED_clip_point_stable_pos__reverse(const SpaceClip * /*sc*/,
                                       const ARegion * /*region*/,
                                       const float co[2],
                                       float r_co[2])
{
  r_co[0] = co[0];
  r_co[1] = co[1];
}

void ED_clip_mouse_pos(const SpaceClip * /*sc*/,
                       const ARegion * /*region*/,
                       const int mval[2],
                       float r_co[2])
{
  r_co[0] = mval[0];
  r_co[1] = mval[1];
}

bool ED_space_clip_check_show_trackedit(const SpaceClip * /*sc*/)
{
  return false;
}

bool ED_space_clip_check_show_maskedit(const SpaceClip * /*sc*/)
{
  return false;
}

void ED_space_clip_set_clip(bContext * /*C*/,
                            bScreen * /*screen*/,
                            SpaceClip *sc,
                            MovieClip *clip)
{
  if (sc) {
    sc->clip = clip;
  }
}

Mask *ED_space_clip_get_mask(const SpaceClip *sc)
{
  return sc ? sc->mask_info.mask : nullptr;
}

void ED_space_clip_set_mask(bContext * /*C*/, SpaceClip *sc, Mask *mask)
{
  if (sc) {
    sc->mask_info.mask = mask;
  }
}

void ED_clip_view_lock_state_store(const bContext * /*C*/, ClipViewLockState *state)
{
  *state = {};
}

void ED_clip_view_lock_state_restore_no_jump(const bContext * /*C*/,
                                             const ClipViewLockState * /*state*/)
{
}

void ED_operatormacros_clip() {}

struct SpaceProperties_Runtime {
  char search_string[UI_MAX_NAME_STR];
};

struct SpaceUserPref_Runtime {
  std::string search_string;
};

static void add_region(ListBaseT<ARegion> *regions, eRegion_Type region_type, eRegion_Alignment alignment)
{
  ARegion *region = BKE_area_region_new();
  BLI_addtail(regions, region);
  region->regiontype = region_type;
  region->alignment = alignment;
}

static void add_region_type(SpaceType *st, int regionid)
{
  ARegionType *art = MEM_new_zeroed<ARegionType>("removed editor region");
  art->regionid = regionid;
  BLI_addhead(&st->regiontypes, art);
}

static SpaceLink *buttons_create(const ScrArea * /*area*/, const Scene * /*scene*/)
{
  SpaceProperties *sbuts = MEM_new<SpaceProperties>("initbuts");
  sbuts->runtime = MEM_new<SpaceProperties_Runtime>(__func__);
  sbuts->runtime->search_string[0] = '\0';
  sbuts->spacetype = SPACE_PROPERTIES;
  sbuts->mainb = sbuts->mainbuser = BCONTEXT_OBJECT;
  sbuts->visible_tabs = uint(-1);

  const eRegion_Alignment header_align = (U.uiflag & USER_HEADER_BOTTOM) ? RGN_ALIGN_BOTTOM :
                                                                        RGN_ALIGN_TOP;
  add_region(&sbuts->regionbase, RGN_TYPE_HEADER, header_align);
  add_region(&sbuts->regionbase, RGN_TYPE_NAV_BAR, RGN_ALIGN_LEFT);
  add_region(&sbuts->regionbase, RGN_TYPE_WINDOW, RGN_ALIGN_NONE);
  return reinterpret_cast<SpaceLink *>(sbuts);
}

static void buttons_free(SpaceLink *sl)
{
  SpaceProperties *sbuts = reinterpret_cast<SpaceProperties *>(sl);
  MEM_delete(sbuts->runtime);
  sbuts->runtime = nullptr;
}

static SpaceLink *buttons_duplicate(SpaceLink *sl)
{
  SpaceProperties *copy = MEM_dupalloc(reinterpret_cast<SpaceProperties *>(sl));
  copy->path = nullptr;
  copy->texuser = nullptr;
  copy->runtime = MEM_new<SpaceProperties_Runtime>(__func__);
  copy->runtime->search_string[0] = '\0';
  return reinterpret_cast<SpaceLink *>(copy);
}

static void buttons_blend_read_data(BlendDataReader * /*reader*/, SpaceLink *sl)
{
  SpaceProperties *sbuts = reinterpret_cast<SpaceProperties *>(sl);
  sbuts->runtime = MEM_new<SpaceProperties_Runtime>(__func__);
  sbuts->runtime->search_string[0] = '\0';
  sbuts->path = nullptr;
  sbuts->texuser = nullptr;
  sbuts->mainbo = sbuts->mainb;
  sbuts->mainbuser = sbuts->mainb;
}

static void buttons_blend_write(BlendWriter *writer, SpaceLink *sl)
{
  writer->write_struct_cast<SpaceProperties>(
      sl, [](BlendStructWriter<SpaceProperties> &struct_writer) {
        struct_writer.shallow_data.path = nullptr;
        struct_writer.shallow_data.texuser = nullptr;
        struct_writer.shallow_data.runtime = nullptr;
      });
}

void ED_spacetype_buttons()
{
  std::unique_ptr<SpaceType> st = std::make_unique<SpaceType>();
  st->spaceid = SPACE_PROPERTIES;
  STRNCPY_UTF8(st->name, "Buttons");
  st->struct_size = sizeof(SpaceProperties);
  st->create = buttons_create;
  st->free = buttons_free;
  st->duplicate = buttons_duplicate;
  st->blend_read_data = buttons_blend_read_data;
  st->blend_write = buttons_blend_write;
  add_region_type(st.get(), RGN_TYPE_WINDOW);
  add_region_type(st.get(), RGN_TYPE_HEADER);
  add_region_type(st.get(), RGN_TYPE_NAV_BAR);
  BKE_spacetype_register(std::move(st));
}

static SpaceLink *userpref_create(const ScrArea * /*area*/, const Scene * /*scene*/)
{
  SpaceUserPref *spref = MEM_new<SpaceUserPref>("inituserpref");
  spref->runtime = MEM_new<SpaceUserPref_Runtime>(__func__);
  spref->spacetype = SPACE_USERPREF;
  add_region(&spref->regionbase, RGN_TYPE_HEADER, RGN_ALIGN_BOTTOM);
  add_region(&spref->regionbase, RGN_TYPE_UI, RGN_ALIGN_LEFT);
  add_region(&spref->regionbase, RGN_TYPE_EXECUTE, RGN_ALIGN_BOTTOM | RGN_SPLIT_PREV);
  add_region(&spref->regionbase, RGN_TYPE_WINDOW, RGN_ALIGN_NONE);
  return reinterpret_cast<SpaceLink *>(spref);
}

static void userpref_free(SpaceLink *sl)
{
  SpaceUserPref *spref = reinterpret_cast<SpaceUserPref *>(sl);
  MEM_delete(spref->runtime);
  spref->runtime = nullptr;
}

static SpaceLink *userpref_duplicate(SpaceLink *sl)
{
  SpaceUserPref *copy = MEM_dupalloc(reinterpret_cast<SpaceUserPref *>(sl));
  copy->runtime = MEM_new<SpaceUserPref_Runtime>(__func__);
  return reinterpret_cast<SpaceLink *>(copy);
}

static void userpref_blend_read_data(BlendDataReader * /*reader*/, SpaceLink *sl)
{
  SpaceUserPref *spref = reinterpret_cast<SpaceUserPref *>(sl);
  spref->runtime = MEM_new<SpaceUserPref_Runtime>(__func__);
}

static void userpref_blend_write(BlendWriter *writer, SpaceLink *sl)
{
  writer->write_struct_cast<SpaceUserPref>(
      sl, [](BlendStructWriter<SpaceUserPref> &struct_writer) {
        struct_writer.shallow_data.runtime = nullptr;
      });
}

void ED_spacetype_userpref()
{
  std::unique_ptr<SpaceType> st = std::make_unique<SpaceType>();
  st->spaceid = SPACE_USERPREF;
  STRNCPY_UTF8(st->name, "Userpref");
  st->struct_size = sizeof(SpaceUserPref);
  st->create = userpref_create;
  st->free = userpref_free;
  st->duplicate = userpref_duplicate;
  st->blend_read_data = userpref_blend_read_data;
  st->blend_write = userpref_blend_write;
  add_region_type(st.get(), RGN_TYPE_WINDOW);
  add_region_type(st.get(), RGN_TYPE_HEADER);
  add_region_type(st.get(), RGN_TYPE_UI);
  add_region_type(st.get(), RGN_TYPE_EXECUTE);
  BKE_spacetype_register(std::move(st));
}

static SpaceLink *clip_create(const ScrArea * /*area*/, const Scene * /*scene*/)
{
  SpaceClip *sc = MEM_new<SpaceClip>(__func__);
  sc->spacetype = SPACE_CLIP;
  const eRegion_Alignment header_align = (U.uiflag & USER_HEADER_BOTTOM) ? RGN_ALIGN_BOTTOM :
                                                                        RGN_ALIGN_TOP;
  add_region(&sc->regionbase, RGN_TYPE_HEADER, header_align);
  add_region(&sc->regionbase, RGN_TYPE_TOOLS, RGN_ALIGN_LEFT);
  add_region(&sc->regionbase, RGN_TYPE_UI, RGN_ALIGN_RIGHT);
  add_region(&sc->regionbase, RGN_TYPE_CHANNELS, RGN_ALIGN_LEFT);
  add_region(&sc->regionbase, RGN_TYPE_PREVIEW, RGN_ALIGN_NONE);
  add_region(&sc->regionbase, RGN_TYPE_WINDOW, RGN_ALIGN_NONE);
  return reinterpret_cast<SpaceLink *>(sc);
}

static void clip_free(SpaceLink *sl)
{
  reinterpret_cast<SpaceClip *>(sl)->clip = nullptr;
}

static SpaceLink *clip_duplicate(SpaceLink *sl)
{
  SpaceClip *copy = MEM_dupalloc(reinterpret_cast<SpaceClip *>(sl));
  copy->scopes.track_search = nullptr;
  copy->scopes.track_preview = nullptr;
  copy->scopes.ok = false;
  return reinterpret_cast<SpaceLink *>(copy);
}

static void clip_blend_read_data(BlendDataReader * /*reader*/, SpaceLink *sl)
{
  SpaceClip *sc = reinterpret_cast<SpaceClip *>(sl);
  sc->scopes.track_search = nullptr;
  sc->scopes.track_preview = nullptr;
  sc->scopes.ok = false;
}

static void clip_blend_write(BlendWriter *writer, SpaceLink *sl)
{
  writer->write_struct_cast<SpaceClip>(sl, [](BlendStructWriter<SpaceClip> &struct_writer) {
    struct_writer.shallow_data.scopes.track_search = nullptr;
    struct_writer.shallow_data.scopes.track_preview = nullptr;
  });
}

void ED_spacetype_clip()
{
  std::unique_ptr<SpaceType> st = std::make_unique<SpaceType>();
  st->spaceid = SPACE_CLIP;
  STRNCPY_UTF8(st->name, "Clip");
  st->struct_size = sizeof(SpaceClip);
  st->create = clip_create;
  st->free = clip_free;
  st->duplicate = clip_duplicate;
  st->blend_read_data = clip_blend_read_data;
  st->blend_write = clip_blend_write;
  add_region_type(st.get(), RGN_TYPE_WINDOW);
  add_region_type(st.get(), RGN_TYPE_PREVIEW);
  add_region_type(st.get(), RGN_TYPE_UI);
  add_region_type(st.get(), RGN_TYPE_TOOLS);
  add_region_type(st.get(), RGN_TYPE_HEADER);
  add_region_type(st.get(), RGN_TYPE_CHANNELS);
  BKE_spacetype_register(std::move(st));
}

void uiTemplateTextureUser(ui::Layout * /*layout*/, bContext * /*C*/) {}

void uiTemplateTextureShow(ui::Layout * /*layout*/,
                           const bContext * /*C*/,
                           PointerRNA * /*ptr*/,
                           PropertyRNA * /*prop*/)
{
}

void uiTemplateMovieClip(ui::Layout * /*layout*/,
                         bContext * /*C*/,
                         PointerRNA * /*ptr*/,
                         StringRefNull /*propname*/,
                         bool /*compact*/)
{
}

void uiTemplateTrack(ui::Layout * /*layout*/, PointerRNA * /*ptr*/, StringRefNull /*propname*/) {}

void uiTemplateMarker(ui::Layout * /*layout*/,
                      PointerRNA * /*ptr*/,
                      StringRefNull /*propname*/,
                      PointerRNA * /*userptr*/,
                      PointerRNA * /*trackptr*/,
                      bool /*compact*/)
{
}

void uiTemplateMovieclipInformation(ui::Layout * /*layout*/,
                                    PointerRNA * /*ptr*/,
                                    StringRefNull /*propname*/,
                                    PointerRNA * /*userptr*/)
{
}

}  // namespace blender

extern "C" const char *buttons_context_dir[] = {
    "texture_slot", "scene",    "world",     "object",           "mesh",
    "armature",     "lattice",  "curve",     "meta_ball",        "light",
    "speaker",      "lightprobe", "camera",  "material",         "material_slot",
    "texture",      "texture_user", "texture_user_property", "texture_node", "bone",
    "edit_bone",    "pose_bone", "particle_system", "particle_system_editable", "particle_settings",
    "cloth",        "soft_body", "fluid",    "collision",        "brush",
    "dynamic_paint", "line_style", "collection", "gpencil",      "grease_pencil",
    "curves",       "pointcloud", "volume",  "strip",            "strip_modifier",
    nullptr,
};

extern "C" const char *clip_context_dir[] = {"edit_movieclip", "edit_mask", nullptr};
