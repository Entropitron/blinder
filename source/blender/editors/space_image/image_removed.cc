/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup spimage
 *
 * The image editor was removed. Screens can still store the space. Saving
 * modified images and the UV aspect helper stay, because file save and UV
 * unwrap call them. Image undo and image-sequence detection stay in their
 * own files for texture paint and volume import.
 */

#include <array>

#include "MEM_guardedalloc.h"

#include "DNA_image_types.h"
#include "DNA_object_types.h"
#include "DNA_mask_types.h"
#include "DNA_mesh_types.h"
#include "DNA_scene_types.h"
#include "DNA_screen_types.h"
#include "DNA_space_types.h"
#include "DNA_userdef_types.h"
#include "DNA_windowmanager_types.h"

#include "BLI_listbase.hh"
#include "BLI_set.hh"
#include "BLI_string_utf8.hh"

#include "BKE_colortools.hh"
#include "BKE_context.hh"
#include "BKE_image.hh"
#include "BKE_image_save.hh"
#include "BKE_library.hh"
#include "BKE_main.hh"
#include "BKE_report.hh"
#include "BKE_scene.hh"
#include "BKE_screen.hh"

#include "BLO_read_write.hh"

#include "ED_asset_shelf.hh"
#include "ED_image.hh"
#include "ED_mesh.hh"
#include "ED_screen.hh"
#include "ED_space_api.hh"

#include "UI_interface_c.hh"

#include "WM_api.hh"
#include "WM_types.hh"

extern "C" const char *image_context_dir[] = {"edit_image", "edit_mask", nullptr};

namespace blender {

static void image_region_draw(const bContext * /*C*/, ARegion * /*region*/) {}

static void image_header_region_init(wmWindowManager * /*wm*/, ARegion *region)
{
  ED_region_header_init(region);
}

static SpaceLink *image_create(const ScrArea * /*area*/, const Scene * /*scene*/)
{
  SpaceImage *simage = MEM_new<SpaceImage>("initimage");
  simage->spacetype = SPACE_IMAGE;
  simage->zoom = 1.0f;
  simage->lock = true;
  simage->flag = SI_SHOW_GPENCIL | SI_USE_ALPHA | SI_COORDFLOATS;
  simage->uv_opacity = 1.0f;
  simage->uv_face_opacity = 1.0f;
  simage->uv_edge_opacity = 1.0f;
  simage->stretch_opacity = 1.0f;
  simage->overlay.flag = SI_OVERLAY_SHOW_OVERLAYS | SI_OVERLAY_SHOW_GRID_BACKGROUND;
  simage->overlay.passepartout_alpha = 0.5f;

  BKE_imageuser_default(&simage->iuser);
  simage->iuser.flag = IMA_SHOW_STEREO | IMA_ANIM_ALWAYS;
  BKE_scopes_new(&simage->scopes);
  simage->sample_line_hist.height = 100;
  simage->tile_grid_shape[0] = 1;
  simage->tile_grid_shape[1] = 1;
  simage->custom_grid_subdiv[0] = 10;
  simage->custom_grid_subdiv[1] = 10;

  ARegion *region = BKE_area_region_new();
  BLI_addtail(&simage->regionbase, region);
  region->regiontype = RGN_TYPE_HEADER;
  region->alignment = (U.uiflag & USER_HEADER_BOTTOM) ? RGN_ALIGN_BOTTOM : RGN_ALIGN_TOP;

  region = BKE_area_region_new();
  BLI_addtail(&simage->regionbase, region);
  region->regiontype = RGN_TYPE_WINDOW;

  return reinterpret_cast<SpaceLink *>(simage);
}

static void image_free(SpaceLink *sl)
{
  BKE_scopes_free(&reinterpret_cast<SpaceImage *>(sl)->scopes);
}

static void image_init(wmWindowManager * /*wm*/, ScrArea * /*area*/) {}

static SpaceLink *image_duplicate(SpaceLink *sl)
{
  SpaceImage *copy = MEM_dupalloc(reinterpret_cast<SpaceImage *>(sl));
  BKE_scopes_new(&copy->scopes);
  return reinterpret_cast<SpaceLink *>(copy);
}

static void image_operatortypes() {}
static void image_keymap(wmKeyConfig * /*keyconf*/) {}

static void image_space_blend_read_data(BlendDataReader * /*reader*/, SpaceLink *sl)
{
  SpaceImage *sima = reinterpret_cast<SpaceImage *>(sl);
  sima->iuser.scene = nullptr;
  sima->scopes.waveform_1 = nullptr;
  sima->scopes.waveform_2 = nullptr;
  sima->scopes.waveform_3 = nullptr;
  sima->scopes.vecscope = nullptr;
  sima->scopes.vecscope_rgb = nullptr;
  sima->scopes.ok = 0;
  BKE_scopes_new(&sima->scopes);
}

static void image_space_blend_write(BlendWriter *writer, SpaceLink *sl)
{
  writer->write_struct_cast<SpaceImage>(sl);
}

void ED_spacetype_image()
{
  std::unique_ptr<SpaceType> st = std::make_unique<SpaceType>();
  st->spaceid = SPACE_IMAGE;
  STRNCPY_UTF8(st->name, "Image");
  st->struct_size = sizeof(SpaceImage);
  st->create = image_create;
  st->free = image_free;
  st->init = image_init;
  st->duplicate = image_duplicate;
  st->operatortypes = image_operatortypes;
  st->keymap = image_keymap;
  st->blend_read_data = image_space_blend_read_data;
  st->blend_write = image_space_blend_write;

  ARegionType *art = MEM_new_zeroed<ARegionType>("spacetype image region");
  art->regionid = RGN_TYPE_WINDOW;
  art->keymapflag = ED_KEYMAP_UI | ED_KEYMAP_VIEW2D;
  art->draw = image_region_draw;
  BLI_addhead(&st->regiontypes, art);

  art = MEM_new_zeroed<ARegionType>("spacetype image header region");
  art->regionid = RGN_TYPE_HEADER;
  art->prefsizey = HEADERY;
  art->keymapflag = ED_KEYMAP_UI | ED_KEYMAP_VIEW2D | ED_KEYMAP_HEADER;
  art->init = image_header_region_init;
  art->layout = ED_region_header_layout;
  art->draw = ED_region_header_draw;
  BLI_addhead(&st->regiontypes, art);

  /* Startup screens store these regions. Register them so file load does not
   * drop them and print a warning onto the headless protocol stream. */
  for (const int regionid : {RGN_TYPE_UI, RGN_TYPE_TOOLS, RGN_TYPE_TOOL_HEADER, RGN_TYPE_ASSET_SHELF_HEADER}) {
    art = MEM_new_zeroed<ARegionType>("spacetype image extra region");
    art->regionid = regionid;
    art->keymapflag = ED_KEYMAP_UI;
    art->draw = image_region_draw;
    BLI_addhead(&st->regiontypes, art);
  }

  art = MEM_new_zeroed<ARegionType>("spacetype image asset shelf region");
  art->regionid = RGN_TYPE_ASSET_SHELF;
  art->keymapflag = ED_KEYMAP_UI | ED_KEYMAP_ASSET_SHELF;
  art->duplicate = ed::asset::shelf::region_duplicate;
  art->free = ed::asset::shelf::region_free;
  art->draw = image_region_draw;
  BLI_addhead(&st->regiontypes, art);

  BKE_spacetype_register(std::move(st));
}

static bool image_should_be_saved_when_modified(Image *ima)
{
  return !ELEM(ima->type, IMA_TYPE_R_RESULT, IMA_TYPE_COMPOSITE);
}

static bool image_should_be_saved(Image *ima, bool *r_is_format_writable)
{
  if (BKE_image_is_dirty_writable(ima, r_is_format_writable) &&
      ELEM(ima->source, IMA_SRC_FILE, IMA_SRC_GENERATED, IMA_SRC_TILED))
  {
    return image_should_be_saved_when_modified(ima);
  }
  return false;
}

static bool image_has_valid_path(Image *ima)
{
  return strchr(ima->filepath, '\\') || strchr(ima->filepath, '/');
}

static bool image_should_pack_during_save_all(const Image *ima)
{
  return (ima->source == IMA_SRC_GENERATED) ||
         (ima->source == IMA_SRC_TILED && !BKE_image_has_filepath(ima));
}

bool ED_image_should_save_modified(const Main *bmain)
{
  ReportList reports;
  BKE_reports_init(&reports, RPT_STORE);
  const uint modified_images_count = ED_image_save_all_modified_info(bmain, &reports);
  const bool should_save = modified_images_count || !reports.list.is_empty();
  BKE_reports_free(&reports);
  return should_save;
}

int ED_image_save_all_modified_info(const Main *bmain, ReportList *reports)
{
  Set<std::string> unique_paths;
  int num_saveable_images = 0;

  for (Image *ima = static_cast<Image *>(bmain->images.first()); ima;
       ima = static_cast<Image *>(ima->id.next))
  {
    bool is_format_writable = false;
    if (!image_should_be_saved(ima, &is_format_writable)) {
      continue;
    }
    if (BKE_image_has_packedfile(ima) || image_should_pack_during_save_all(ima)) {
      if (ID_IS_EDITABLE(ima)) {
        num_saveable_images++;
      }
      else {
        BKE_reportf(reports,
                    RPT_WARNING,
                    "Packed library image cannot be saved: \"%s\" from \"%s\"",
                    ima->id.name + 2,
                    ima->id.lib->filepath);
      }
    }
    else if (!is_format_writable) {
      BKE_reportf(reports,
                  RPT_WARNING,
                  "Image cannot be saved, use a different file format: \"%s\"",
                  ima->id.name + 2);
    }
    else if (image_has_valid_path(ima)) {
      num_saveable_images++;
      if (unique_paths.contains_as(ima->filepath)) {
        BKE_reportf(reports,
                    RPT_WARNING,
                    "Multiple images cannot be saved to an identical path: \"%s\"",
                    ima->filepath);
      }
      else {
        unique_paths.add(ima->filepath);
      }
    }
    else {
      BKE_reportf(reports,
                  RPT_WARNING,
                  "Image cannot be saved, no valid file path: \"%s\"",
                  ima->filepath);
    }
  }
  return num_saveable_images;
}

bool ED_image_save_all_modified(const bContext *C, ReportList *reports)
{
  Main *bmain = CTX_data_main(C);
  ED_image_save_all_modified_info(bmain, reports);
  bool ok = true;
  Scene *scene = CTX_data_scene(C);

  for (Image *ima = static_cast<Image *>(bmain->images.first()); ima;
       ima = static_cast<Image *>(ima->id.next))
  {
    bool is_format_writable = false;
    if (!image_should_be_saved(ima, &is_format_writable)) {
      continue;
    }
    if (BKE_image_has_packedfile(ima) || image_should_pack_during_save_all(ima)) {
      BKE_image_memorypack(ima);
    }
    else if (is_format_writable && image_has_valid_path(ima)) {
      ImageSaveOptions opts;
      if (BKE_image_save_options_init(&opts, bmain, scene, ima, nullptr, false, false)) {
        ok = BKE_image_save(reports, bmain, ima, nullptr, &opts) && ok;
      }
      BKE_image_save_options_free(&opts);
    }
  }
  return ok;
}

void ED_image_internal_autosave_flush(const Main *bmain)
{
  for (Image *ima = static_cast<Image *>(bmain->images.first()); ima;
       ima = static_cast<Image *>(ima->id.next))
  {
    bool is_format_writable = false;
    if (image_should_be_saved(ima, &is_format_writable) &&
        (BKE_image_has_packedfile(ima) || image_should_pack_during_save_all(ima) ||
         (is_format_writable && image_has_valid_path(ima))))
    {
      BKE_image_autosave_memorypack(ima);
    }
  }
}

void ED_image_get_uv_aspect(Image *ima, ImageUser *iuser, float *r_aspx, float *r_aspy)
{
  if (ima) {
    int w, h;
    BKE_image_get_aspect(ima, r_aspx, r_aspy);
    BKE_image_get_size(ima, iuser, &w, &h);
    *r_aspx *= float(w);
    *r_aspy *= float(h);
  }
  else {
    *r_aspx = 1.0f;
    *r_aspy = 1.0f;
  }
}

Image *ED_space_image(const SpaceImage *sima)
{
  return sima ? sima->image : nullptr;
}
void ED_space_image_set(Main * /*bmain*/, SpaceImage *sima, Image *ima, bool /*automatic*/)
{
  if (sima) {
    sima->image = ima;
  }
}
void ED_space_image_sync(Main * /*bmain*/, Image * /*image*/, bool /*ignore_render_viewer*/) {}
void ED_space_image_auto_set(const bContext * /*C*/, SpaceImage * /*sima*/) {}
Mask *ED_space_image_get_mask(const SpaceImage *sima)
{
  return sima ? sima->mask_info.mask : nullptr;
}
void ED_space_image_set_mask(bContext * /*C*/, SpaceImage *sima, Mask *mask)
{
  if (sima) {
    sima->mask_info.mask = mask;
  }
}
bool ED_space_image_get_position(SpaceImage * /*sima*/,
                                 ARegion * /*region*/,
                                 const int /*mval*/[2],
                                 float r_fpos[2])
{
  r_fpos[0] = r_fpos[1] = 0.0f;
  return false;
}
bool ED_space_image_color_sample(SpaceImage * /*sima*/,
                                 ARegion * /*region*/,
                                 const int /*mval*/[2],
                                 float r_col[3],
                                 bool *r_is_data)
{
  r_col[0] = r_col[1] = r_col[2] = 0.0f;
  if (r_is_data) {
    *r_is_data = false;
  }
  return false;
}
ImBuf *ED_space_image_acquire_buffer(SpaceImage * /*sima*/,
                                     void **r_lock,
                                     int /*tile*/,
                                     const bool /*ensure_host_buffer*/)
{
  if (r_lock) {
    *r_lock = nullptr;
  }
  return nullptr;
}
void ED_space_image_release_buffer(SpaceImage * /*sima*/, ImBuf * /*ibuf*/, void * /*lock*/) {}
int ED_space_image_get_display_channel_mask(ImBuf * /*ibuf*/)
{
  return 0;
}
bool ED_space_image_has_buffer(SpaceImage * /*sima*/)
{
  return false;
}
void ED_space_image_get_size(SpaceImage * /*sima*/, int *r_width, int *r_height)
{
  *r_width = 0;
  *r_height = 0;
}
void ED_space_image_get_size_fl(SpaceImage * /*sima*/, float r_size[2])
{
  r_size[0] = r_size[1] = 0.0f;
}
void ED_space_image_get_aspect(SpaceImage * /*sima*/, float *r_aspx, float *r_aspy)
{
  *r_aspx = 1.0f;
  *r_aspy = 1.0f;
}
void ED_space_image_get_zoom(SpaceImage *sima,
                             const ARegion * /*region*/,
                             float *r_zoomx,
                             float *r_zoomy)
{
  const float zoom = sima ? sima->zoom : 1.0f;
  *r_zoomx = zoom;
  *r_zoomy = zoom;
}
void ED_space_image_get_uv_aspect(SpaceImage * /*sima*/, float *r_aspx, float *r_aspy)
{
  *r_aspx = 1.0f;
  *r_aspy = 1.0f;
}
void ED_image_mouse_pos(SpaceImage * /*sima*/,
                        const ARegion * /*region*/,
                        const int /*mval*/[2],
                        float co[2])
{
  co[0] = co[1] = 0.0f;
}
void ED_image_view_center_to_point(SpaceImage * /*sima*/, float /*x*/, float /*y*/) {}
void ED_image_point_pos(SpaceImage * /*sima*/,
                        const ARegion * /*region*/,
                        float x,
                        float y,
                        float *r_x,
                        float *r_y)
{
  *r_x = x;
  *r_y = y;
}
void ED_image_point_pos__reverse(SpaceImage * /*sima*/,
                                 const ARegion * /*region*/,
                                 const float co[2],
                                 float r_co[2])
{
  r_co[0] = co[0];
  r_co[1] = co[1];
}
bool ED_image_slot_cycle(Image * /*image*/, int /*direction*/)
{
  return false;
}
void ED_space_image_scopes_update(const bContext * /*C*/,
                                  SpaceImage * /*sima*/,
                                  ImBuf * /*ibuf*/,
                                  bool /*use_view_settings*/)
{
}
bool ED_space_image_show_render(const SpaceImage *sima)
{
  return sima && sima->image && ELEM(sima->image->type, IMA_TYPE_R_RESULT, IMA_TYPE_COMPOSITE);
}
bool ED_space_image_show_paint(const SpaceImage * /*sima*/)
{
  return false;
}
bool ED_space_image_show_mask(const SpaceImage * /*sima*/)
{
  return false;
}
bool ED_space_image_show_uvedit(const SpaceImage *sima, Object *obedit)
{
  if (sima && (ED_space_image_show_render(sima) || sima->mode != SI_MODE_UV)) {
    return false;
  }
  if (obedit && obedit->type == OB_MESH) {
    return EDBM_uv_check(id_cast<const Mesh *>(obedit->data));
  }
  return false;
}
bool ED_space_image_check_show_maskedit(SpaceImage * /*sima*/, Object * /*obedit*/)
{
  return false;
}
bool ED_space_image_maskedit_poll(bContext * /*C*/)
{
  return false;
}
bool ED_space_image_maskedit_visible_splines_poll(bContext * /*C*/)
{
  return false;
}
bool ED_space_image_paint_curve(const bContext * /*C*/)
{
  return false;
}
bool ED_space_image_maskedit_mask_poll(bContext * /*C*/)
{
  return false;
}
bool ED_space_image_maskedit_mask_visible_splines_poll(bContext * /*C*/)
{
  return false;
}
bool ED_space_image_cursor_poll(bContext * /*C*/)
{
  return false;
}
bool ED_space_image_region_cursor_poll(bContext * /*C*/)
{
  return false;
}
void ED_image_draw_info(Scene * /*scene*/,
                        ARegion * /*region*/,
                        bool /*color_manage*/,
                        bool /*use_default_view*/,
                        int /*channels*/,
                        int /*x*/,
                        int /*y*/,
                        const unsigned char /*cp*/[4],
                        const float /*fp*/[4],
                        const float /*linearcol*/[4])
{
}
bool ED_space_image_show_cache(const SpaceImage * /*sima*/)
{
  return false;
}
bool ED_space_image_show_cache_and_mval_over(const SpaceImage * /*sima*/,
                                             ARegion * /*region*/,
                                             const int /*mval*/[2])
{
  return false;
}
float ED_space_image_zoom_level(const View2D * /*v2d*/, int /*grid_dimension*/)
{
  return 1.0f;
}
void ED_space_image_grid_steps(SpaceImage * /*sima*/,
                               float grid_steps_x[SI_GRID_STEPS_LEN],
                               float grid_steps_y[SI_GRID_STEPS_LEN],
                               int /*grid_dimension*/)
{
  for (int i = 0; i < SI_GRID_STEPS_LEN; i++) {
    grid_steps_x[i] = 0.0f;
    grid_steps_y[i] = 0.0f;
  }
}
float ED_space_image_increment_snap_value(int /*grid_dimensions*/,
                                          const float /*grid_steps*/[SI_GRID_STEPS_LEN],
                                          float /*zoom_factor*/)
{
  return 1.0f;
}
std::array<const char *, 4> ED_image_buttons_contexts(const bContext * /*C*/)
{
  return {nullptr};
}


void ED_space_image_paint_update(Main * /*bmain*/, wmWindowManager * /*wm*/, Scene * /*scene*/) {}

void uiTemplateImage(ui::Layout * /*layout*/,
                     bContext * /*C*/,
                     PointerRNA * /*ptr*/,
                     StringRefNull /*propname*/,
                     PointerRNA * /*userptr*/,
                     bool /*compact*/,
                     bool /*multiview*/)
{
}
void uiTemplateImageSettings(ui::Layout * /*layout*/,
                             bContext * /*C*/,
                             PointerRNA * /*imfptr*/,
                             bool /*color_management*/,
                             const char * /*panel_idname*/)
{
}
void uiTemplateImageStereo3d(ui::Layout * /*layout*/, PointerRNA * /*stereo3d_format_ptr*/) {}
void uiTemplateImageViews(ui::Layout * /*layout*/, PointerRNA * /*imaptr*/) {}
void uiTemplateImageFormatViews(ui::Layout * /*layout*/,
                                PointerRNA * /*imfptr*/,
                                PointerRNA * /*ptr*/)
{
}
void uiTemplateImageLayers(ui::Layout * /*layout*/,
                           bContext * /*C*/,
                           Image * /*ima*/,
                           ImageUser * /*iuser*/)
{
}
void uiTemplateImageInfo(ui::Layout * /*layout*/,
                         bContext * /*C*/,
                         Image * /*ima*/,
                         ImageUser * /*iuser*/)
{
}

}  // namespace blender
