/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup spfile
 *
 * The file browser was removed. This file keeps a space type so screens that
 * still contain one can be read, and the path helpers import/export still call.
 */

#include "MEM_guardedalloc.h"

#include "BLD_screen_types.h"
#include "BLD_space_types.h"
#include "BLD_windowmanager_types.h"

#include "BLI_listbase.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"
#include "BLI_string_utf8.hh"

#include "BLK_blendfile.hh"
#include "BLK_context.hh"
#include "BLK_main.hh"
#include "BLK_report.hh"
#include "BLK_screen.hh"

#include "BLO_read_write.hh"

#include "ED_fileselect.hh"
#include "ED_screen.hh"
#include "ED_space_api.hh"

#include "BLR_access.hh"

#include "UI_resources.hh"
#include "UI_view2d.hh"

#include "WM_api.hh"
#include "WM_types.hh"

namespace blinder {

static void file_region_draw(const bContext * /*C*/, ARegion * /*region*/) {}

static void file_window_region_init(wmWindowManager * /*wm*/, ARegion *region)
{
  region->v2d.scroll = (V2D_SCROLL_RIGHT | V2D_SCROLL_BOTTOM);
  region->v2d.align = (V2D_ALIGN_NO_NEG_X | V2D_ALIGN_NO_POS_Y);
  region->v2d.keepzoom = (V2D_LOCKZOOM_X | V2D_LOCKZOOM_Y | V2D_LIMITZOOM | V2D_KEEPASPECT);
  region->v2d.keeptot = V2D_KEEPTOT_STRICT;
  region->v2d.minzoom = region->v2d.maxzoom = 1.0f;
  ui::view2d_region_reinit(&region->v2d, ui::V2D_COMMONVIEW_LIST, region->winx, region->winy);
}

static void file_header_region_init(wmWindowManager * /*wm*/, ARegion *region)
{
  ED_region_header_init(region);
}

static SpaceLink *file_create(const ScrArea * /*area*/, const Scene * /*scene*/)
{
  SpaceFile *sfile = MEM_new<SpaceFile>("initfile");
  sfile->spacetype = SPACE_FILE;

  ARegion *region = BLK_area_region_new();
  BLI_addtail(&sfile->regionbase, region);
  region->regiontype = RGN_TYPE_HEADER;
  region->alignment = RGN_ALIGN_TOP;

  region = BLK_area_region_new();
  BLI_addtail(&sfile->regionbase, region);
  region->regiontype = RGN_TYPE_WINDOW;
  region->v2d.scroll = (V2D_SCROLL_RIGHT | V2D_SCROLL_BOTTOM);
  region->v2d.align = (V2D_ALIGN_NO_NEG_X | V2D_ALIGN_NO_POS_Y);
  region->v2d.keepzoom = (V2D_LOCKZOOM_X | V2D_LOCKZOOM_Y | V2D_LIMITZOOM | V2D_KEEPASPECT);
  region->v2d.keeptot = V2D_KEEPTOT_STRICT;
  region->v2d.minzoom = region->v2d.maxzoom = 1.0f;

  return reinterpret_cast<SpaceLink *>(sfile);
}

static void file_free(SpaceLink *sl)
{
  SpaceFile *sfile = reinterpret_cast<SpaceFile *>(sl);
  sfile->files = nullptr;
  sfile->folders_prev = nullptr;
  sfile->folders_next = nullptr;
  sfile->folder_histories = {nullptr, nullptr};
  MEM_SAFE_DELETE(sfile->params);
  MEM_SAFE_DELETE(sfile->asset_params);
  sfile->runtime = nullptr;
  MEM_SAFE_DELETE(sfile->layout);
}

static void file_init(wmWindowManager * /*wm*/, ScrArea * /*area*/) {}

static void file_exit(wmWindowManager * /*wm*/, ScrArea * /*area*/) {}

static SpaceLink *file_duplicate(SpaceLink *sl)
{
  SpaceFile *sfileo = reinterpret_cast<SpaceFile *>(sl);
  SpaceFile *sfilen = MEM_dupalloc(sfileo);
  sfilen->op = nullptr;
  sfilen->runtime = nullptr;
  sfilen->previews_timer = nullptr;
  sfilen->smoothscroll_timer = nullptr;
  sfilen->files = nullptr;
  sfilen->layout = nullptr;
  sfilen->folders_prev = nullptr;
  sfilen->folders_next = nullptr;
  sfilen->folder_histories = {nullptr, nullptr};
  if (sfileo->params) {
    sfilen->params = MEM_dupalloc(sfileo->params);
  }
  if (sfileo->asset_params) {
    sfilen->asset_params = MEM_dupalloc(sfileo->asset_params);
  }
  return reinterpret_cast<SpaceLink *>(sfilen);
}

static void file_space_blend_read_data(BlendDataReader *reader, SpaceLink *sl)
{
  SpaceFile *sfile = reinterpret_cast<SpaceFile *>(sl);
  sfile->folders_prev = sfile->folders_next = nullptr;
  sfile->folder_histories.clear_no_delete();
  sfile->files = nullptr;
  sfile->layout = nullptr;
  sfile->op = nullptr;
  sfile->previews_timer = nullptr;
  sfile->tags = eFileTags{};
  sfile->runtime = nullptr;
  BLO_read_struct(reader, FileSelectParams, &sfile->params);
  BLO_read_struct(reader, FileAssetSelectParams, &sfile->asset_params);
  if (sfile->params) {
    sfile->params->rename_id = nullptr;
  }
  if (sfile->asset_params) {
    sfile->asset_params->base_params.rename_id = nullptr;
  }
}

static void file_space_blend_write(BlendWriter *writer, SpaceLink *sl)
{
  SpaceFile *sfile = reinterpret_cast<SpaceFile *>(sl);
  writer->write_struct_cast<SpaceFile>(sl, [](BlendStructWriter<SpaceFile> &struct_writer) {
    struct_writer.shallow_data.runtime = nullptr;
  });
  if (sfile->params) {
    writer->write_struct(sfile->params);
  }
  if (sfile->asset_params) {
    writer->write_struct(sfile->asset_params);
  }
}

void ED_spacetype_file()
{
  std::unique_ptr<SpaceType> st = std::make_unique<SpaceType>();
  st->spaceid = SPACE_FILE;
  STRNCPY_UTF8(st->name, "File");
  st->struct_size = sizeof(SpaceFile);
  st->create = file_create;
  st->free = file_free;
  st->init = file_init;
  st->exit = file_exit;
  st->duplicate = file_duplicate;
  st->blend_read_data = file_space_blend_read_data;
  st->blend_write = file_space_blend_write;

  ARegionType *art = MEM_new_zeroed<ARegionType>("spacetype file region");
  art->regionid = RGN_TYPE_WINDOW;
  art->init = file_window_region_init;
  art->draw = file_region_draw;
  art->keymapflag = ED_KEYMAP_UI | ED_KEYMAP_VIEW2D;
  BLI_addhead(&st->regiontypes, art);

  art = MEM_new_zeroed<ARegionType>("spacetype file region");
  art->regionid = RGN_TYPE_HEADER;
  art->prefsizey = HEADERY;
  art->keymapflag = ED_KEYMAP_UI | ED_KEYMAP_VIEW2D | ED_KEYMAP_HEADER;
  art->init = file_header_region_init;
  art->draw = file_region_draw;
  BLI_addhead(&st->regiontypes, art);

  /* Startup screens store these regions. Register them so file load does not
   * drop them and print a warning onto the headless protocol stream. */
  for (const int regionid :
       {RGN_TYPE_TOOLS, RGN_TYPE_UI, RGN_TYPE_EXECUTE, RGN_TYPE_TOOL_PROPS})
  {
    art = MEM_new_zeroed<ARegionType>("spacetype file extra region");
    art->regionid = regionid;
    art->keymapflag = ED_KEYMAP_UI;
    art->draw = file_region_draw;
    BLI_addhead(&st->regiontypes, art);
  }

  BLK_spacetype_register(std::move(st));
}

void ED_file_init() {}

void ED_file_exit() {}

void ED_operatormacros_file() {}

FileSelectParams *ED_fileselect_get_active_params(const SpaceFile *sfile)
{
  if (!sfile) {
    return nullptr;
  }
  switch (eFileBrowse_Mode(sfile->browse_mode)) {
    case FILE_BROWSE_MODE_FILES:
      return sfile->params;
    case FILE_BROWSE_MODE_ASSETS:
      return reinterpret_cast<FileSelectParams *>(sfile->asset_params);
  }
  return nullptr;
}

FileSelectParams *ED_fileselect_get_file_params(const SpaceFile *sfile)
{
  return (sfile->browse_mode == FILE_BROWSE_MODE_FILES) ? sfile->params : nullptr;
}

FileAssetSelectParams *ED_fileselect_get_asset_params(const SpaceFile *sfile)
{
  return (sfile->browse_mode == FILE_BROWSE_MODE_ASSETS) ? sfile->asset_params : nullptr;
}

bool ED_fileselect_is_file_browser(const SpaceFile *sfile)
{
  return sfile->browse_mode == FILE_BROWSE_MODE_FILES;
}

bool ED_fileselect_is_asset_browser(const SpaceFile *sfile)
{
  return sfile->browse_mode == FILE_BROWSE_MODE_ASSETS;
}

asset_system::AssetLibrary *ED_fileselect_active_asset_library_get(const SpaceFile * /*sfile*/)
{
  return nullptr;
}

void ED_fileselect_activate_by_id(SpaceFile * /*sfile*/, ID * /*asset_id*/, const bool /*deferred*/)
{
}

void ED_fileselect_activate_by_relpath(SpaceFile * /*sfile*/, const char * /*relative_path*/) {}

void ED_fileselect_deselect_all(SpaceFile * /*sfile*/) {}

void ED_fileselect_set_params_from_userdef(SpaceFile * /*sfile*/) {}

void ED_fileselect_params_to_userdef(SpaceFile * /*sfile*/) {}

void ED_file_change_dir_ex(bContext * /*C*/, ScrArea * /*area*/) {}

void ED_file_change_dir(bContext * /*C*/) {}

void ED_file_read_bookmarks() {}

void ED_file_path_button(bScreen * /*screen*/,
                         SpaceFile * /*sfile*/,
                         FileSelectParams * /*params*/,
                         ui::Block * /*block*/)
{
}

int ED_file_icon(const FileDirEntry * /*file*/)
{
  return ICON_FILE_BLANK;
}

ScrArea *ED_fileselect_handler_area_find(const wmWindow *win, const wmOperator *file_operator)
{
  bScreen *screen = WM_window_get_active_screen(win);
  ED_screen_areas_iter (win, screen, area) {
    if (area->spacetype == SPACE_FILE) {
      SpaceFile *sfile = area->spacedata.first_as<SpaceFile>();
      if (sfile->op == file_operator) {
        return area;
      }
    }
  }
  return nullptr;
}

ScrArea *ED_fileselect_handler_area_find_any_with_op(const wmWindow *win)
{
  const bScreen *screen = WM_window_get_active_screen(win);
  ED_screen_areas_iter (win, screen, area) {
    if (area->spacetype != SPACE_FILE) {
      continue;
    }
    const SpaceFile *sfile = area->spacedata.first_as<SpaceFile>();
    if (sfile->op) {
      return area;
    }
  }
  return nullptr;
}

void ED_fileselect_ensure_default_filepath(bContext *C, wmOperator *op, const char *extension)
{
  if (!BLR_struct_property_is_set_ex(op->ptr, "filepath", false)) {
    Main *bmain = CTX_data_main(C);
    char filepath[FILE_MAX];
    const char *blendfile_path = BLK_main_blendfile_path(bmain);
    if (blendfile_path[0] == '\0') {
      STRNCPY(filepath, "Untitled");
    }
    else {
      STRNCPY(filepath, blendfile_path);
    }
    BLI_path_extension_replace(filepath, sizeof(filepath), extension);
    BLR_string_set(op->ptr, "filepath", filepath);
  }
}

Vector<std::string> ED_fileselect_selected_files_full_paths(const SpaceFile * /*sfile*/)
{
  return {};
}

static bool file_is_blend_backup(const char *path)
{
  const char *str = BLI_path_extension_or_end(path);
  if (BLI_path_extension_check(path, ".blend")) {
    return false;
  }
  const size_t a = strlen(str);
  if (a == 0 || a >= 7) {
    return false;
  }
  return BLI_strcasestr(str, ".blend") != nullptr;
}

int ED_path_extension_type(const char *path)
{
  if (BLK_blendfile_extension_check(path)) {
    return FILE_TYPE_BLENDER;
  }
  if (file_is_blend_backup(path)) {
    return FILE_TYPE_BLENDER_BACKUP;
  }
  if (BLI_path_extension_check(path, ".py")) {
    return FILE_TYPE_PYSCRIPT;
  }
  if (BLI_path_extension_check_n(path, ".ttf", ".otf", ".woff", ".woff2", nullptr)) {
    return FILE_TYPE_FTFONT;
  }
  if (BLI_path_extension_check(path, ".abc")) {
    return FILE_TYPE_ALEMBIC;
  }
  if (BLI_path_extension_check_n(path, ".usd", ".usda", ".usdc", ".usdz", nullptr)) {
    return FILE_TYPE_USD;
  }
  if (BLI_path_extension_check_n(
          path, ".obj", ".fbx", ".glb", ".gltf", ".ply", ".stl", ".svg", nullptr))
  {
    return FILE_TYPE_OBJECT_IO;
  }
  if (BLI_path_extension_check(path, ".zip")) {
    return FILE_TYPE_ARCHIVE;
  }
  return 0;
}

int ED_file_extension_icon(const char *path)
{
  switch (ED_path_extension_type(path)) {
    case FILE_TYPE_BLENDER:
      return ICON_FILE_BLEND;
    case FILE_TYPE_BLENDER_BACKUP:
      return ICON_FILE_BACKUP;
    case FILE_TYPE_PYSCRIPT:
      return ICON_FILE_SCRIPT;
    case FILE_TYPE_FTFONT:
      return ICON_FILE_FONT;
    case FILE_TYPE_ALEMBIC:
    case FILE_TYPE_USD:
    case FILE_TYPE_OBJECT_IO:
      return ICON_FILE_3D;
    case FILE_TYPE_ARCHIVE:
      return ICON_FILE_ARCHIVE;
    default:
      return ICON_FILE_BLANK;
  }
}

struct FSMenu {
  FSMenuEntry *system = nullptr;
  FSMenuEntry *system_bookmarks = nullptr;
  FSMenuEntry *bookmarks = nullptr;
  FSMenuEntry *recent = nullptr;
  FSMenuEntry *other = nullptr;
};

static FSMenuEntry *&fsmenu_category(FSMenu &fsmenu, FSMenuCategory category)
{
  switch (category) {
    case FS_CATEGORY_SYSTEM:
      return fsmenu.system;
    case FS_CATEGORY_SYSTEM_BOOKMARKS:
      return fsmenu.system_bookmarks;
    case FS_CATEGORY_BOOKMARKS:
      return fsmenu.bookmarks;
    case FS_CATEGORY_RECENT:
      return fsmenu.recent;
    case FS_CATEGORY_OTHER:
      return fsmenu.other;
  }
  return fsmenu.other;
}

FSMenu *ED_fsmenu_get()
{
  static FSMenu fsmenu;
  return &fsmenu;
}

FSMenuEntry *ED_fsmenu_get_category(FSMenu *fsmenu, FSMenuCategory category)
{
  return fsmenu ? fsmenu_category(*fsmenu, category) : nullptr;
}

void ED_fsmenu_set_category(FSMenu *fsmenu, FSMenuCategory category, FSMenuEntry *fsm_head)
{
  if (fsmenu) {
    fsmenu_category(*fsmenu, category) = fsm_head;
  }
}

int ED_fsmenu_get_nentries(FSMenu *fsmenu, FSMenuCategory category)
{
  int count = 0;
  for (FSMenuEntry *entry = ED_fsmenu_get_category(fsmenu, category); entry; entry = entry->next) {
    count++;
  }
  return count;
}

FSMenuEntry *ED_fsmenu_get_entry(FSMenu *fsmenu, FSMenuCategory category, int idx)
{
  FSMenuEntry *entry = ED_fsmenu_get_category(fsmenu, category);
  for (int i = 0; entry && i < idx; i++) {
    entry = entry->next;
  }
  return entry;
}

char *ED_fsmenu_entry_get_path(FSMenuEntry *fsentry)
{
  return fsentry ? fsentry->path : nullptr;
}

void ED_fsmenu_entry_set_path(FSMenuEntry *fsentry, const char *path)
{
  if (fsentry == nullptr) {
    return;
  }
  MEM_SAFE_DELETE(fsentry->path);
  fsentry->path = path ? BLI_strdup(path) : nullptr;
}

char *ED_fsmenu_entry_get_name(FSMenuEntry *fsentry)
{
  return fsentry ? fsentry->name : nullptr;
}

void ED_fsmenu_entry_set_name(FSMenuEntry *fsentry, const char *name)
{
  if (fsentry) {
    STRNCPY(fsentry->name, name ? name : "");
  }
}

int ED_fsmenu_entry_get_icon(FSMenuEntry *fsentry)
{
  return fsentry ? fsentry->icon : ICON_NONE;
}

void ED_fsmenu_entry_set_icon(FSMenuEntry *fsentry, int icon)
{
  if (fsentry) {
    fsentry->icon = icon;
  }
}

}  // namespace blinder

extern "C" const char *file_context_dir[] = {
    "active_file",
    "selected_files",
    "asset_library_reference",
    "asset",
    "selected_assets",
    "id",
    "selected_ids",
    nullptr,
};
