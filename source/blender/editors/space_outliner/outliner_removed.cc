/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup spoutliner
 *
 * The outliner editor was removed. This file keeps a space type so screens that
 * still contain one can be read, and the ID icon lookup other editors call.
 */

#include "MEM_guardedalloc.h"

#include "DNA_ID.h"
#include "DNA_curve_types.h"
#include "DNA_light_types.h"
#include "DNA_lightprobe_types.h"
#include "DNA_node_types.h"
#include "DNA_object_types.h"
#include "DNA_screen_types.h"
#include "DNA_space_types.h"
#include "DNA_text_types.h"
#include "DNA_userdef_types.h"
#include "DNA_windowmanager_types.h"

#include "BLI_listbase.hh"
#include "BLI_string_utf8.hh"

#include "BLK_context.hh"
#include "BLK_lib_id.hh"
#include "BLK_library.hh"
#include "BLK_node.hh"
#include "BLK_screen.hh"

#include "BLO_read_write.hh"

#include "ED_fileselect.hh"
#include "ED_outliner.hh"
#include "ED_screen.hh"
#include "ED_space_api.hh"

#include "UI_interface.hh"
#include "UI_interface_icons.hh"
#include "UI_view2d.hh"

#include "WM_api.hh"
#include "WM_types.hh"

namespace blinder::ed::outliner {
struct SpaceOutliner_Runtime {};
}

namespace blinder {

static void outliner_region_draw(const bContext * /*C*/, ARegion * /*region*/) {}

static void outliner_window_region_init(wmWindowManager * /*wm*/, ARegion *region)
{
  region->v2d.scroll |= (V2D_SCROLL_RIGHT | V2D_SCROLL_BOTTOM);
  region->v2d.scroll &= ~(V2D_SCROLL_LEFT | V2D_SCROLL_TOP);
  region->v2d.align = (V2D_ALIGN_NO_NEG_X | V2D_ALIGN_NO_POS_Y);
  region->v2d.keepzoom = (V2D_LOCKZOOM_X | V2D_LOCKZOOM_Y | V2D_LIMITZOOM | V2D_KEEPASPECT);
  region->v2d.keeptot = V2D_KEEPTOT_STRICT;
  region->v2d.minzoom = region->v2d.maxzoom = 1.0f;
  ui::view2d_region_reinit(&region->v2d, ui::V2D_COMMONVIEW_LIST, region->winx, region->winy);
}

static void outliner_header_region_init(wmWindowManager * /*wm*/, ARegion *region)
{
  ED_region_header_init(region);
}

static SpaceLink *outliner_create(const ScrArea * /*area*/, const Scene * /*scene*/)
{
  SpaceOutliner *space_outliner = MEM_new<SpaceOutliner>("initoutliner");
  space_outliner->runtime = MEM_new<ed::outliner::SpaceOutliner_Runtime>(__func__);
  space_outliner->spacetype = SPACE_OUTLINER;
  space_outliner->filter_id_type = ID_GR;
  space_outliner->show_restrict_flags = SO_RESTRICT_ENABLE | SO_RESTRICT_HIDE | SO_RESTRICT_RENDER;
  space_outliner->outlinevis = SO_VIEW_LAYER;
  space_outliner->sync_select_dirty |= WM_OUTLINER_SYNC_SELECT_FROM_ALL;
  space_outliner->flag = SO_SYNC_SELECT | SO_MODE_COLUMN | SO_SCROLL_TO_ACTIVE;
  space_outliner->filter = SO_FILTER_NO_VIEW_LAYERS;

  ARegion *region = BLK_area_region_new();
  BLI_addtail(&space_outliner->regionbase, region);
  region->regiontype = RGN_TYPE_HEADER;
  region->alignment = (U.uiflag & USER_HEADER_BOTTOM) ? RGN_ALIGN_BOTTOM : RGN_ALIGN_TOP;

  region = BLK_area_region_new();
  BLI_addtail(&space_outliner->regionbase, region);
  region->regiontype = RGN_TYPE_WINDOW;

  return reinterpret_cast<SpaceLink *>(space_outliner);
}

static void outliner_free(SpaceLink *sl)
{
  SpaceOutliner *space_outliner = reinterpret_cast<SpaceOutliner *>(sl);
  MEM_delete(space_outliner->runtime);
  space_outliner->runtime = nullptr;
  space_outliner->treestore = nullptr;
}

static void outliner_init(wmWindowManager * /*wm*/, ScrArea * /*area*/) {}

static SpaceLink *outliner_duplicate(SpaceLink *sl)
{
  SpaceOutliner *space_outliner = reinterpret_cast<SpaceOutliner *>(sl);
  SpaceOutliner *copy = MEM_new<SpaceOutliner>(__func__, *space_outliner);
  copy->runtime = MEM_new<ed::outliner::SpaceOutliner_Runtime>(__func__);
  copy->treestore = nullptr;
  return reinterpret_cast<SpaceLink *>(copy);
}

static void outliner_space_blend_read_data(BlendDataReader * /*reader*/, SpaceLink *sl)
{
  SpaceOutliner *space_outliner = reinterpret_cast<SpaceOutliner *>(sl);
  /* Drop the tree. The editor that built it is gone. */
  space_outliner->treestore = nullptr;
  space_outliner->runtime = MEM_new<ed::outliner::SpaceOutliner_Runtime>(__func__);
}

static void outliner_space_blend_write(BlendWriter *writer, SpaceLink *sl)
{
  writer->write_struct_cast<SpaceOutliner>(
      sl, [](BlendStructWriter<SpaceOutliner> &struct_writer) {
        struct_writer.shallow_data.treestore = nullptr;
        struct_writer.shallow_data.runtime = nullptr;
      });
}

static void outliner_operatortypes() {}

static void outliner_keymap(wmKeyConfig * /*keyconf*/) {}

void ED_spacetype_outliner()
{
  std::unique_ptr<SpaceType> st = std::make_unique<SpaceType>();

  st->spaceid = SPACE_OUTLINER;
  STRNCPY_UTF8(st->name, "Outliner");
  st->struct_size = sizeof(SpaceOutliner);

  st->create = outliner_create;
  st->free = outliner_free;
  st->init = outliner_init;
  st->duplicate = outliner_duplicate;
  st->operatortypes = outliner_operatortypes;
  st->keymap = outliner_keymap;
  st->blend_read_data = outliner_space_blend_read_data;
  st->blend_write = outliner_space_blend_write;

  ARegionType *art = MEM_new_zeroed<ARegionType>("spacetype outliner region");
  art->regionid = RGN_TYPE_WINDOW;
  art->keymapflag = ED_KEYMAP_UI | ED_KEYMAP_VIEW2D;
  art->init = outliner_window_region_init;
  art->draw = outliner_region_draw;
  BLI_addhead(&st->regiontypes, art);

  art = MEM_new_zeroed<ARegionType>("spacetype outliner header region");
  art->regionid = RGN_TYPE_HEADER;
  art->prefsizey = HEADERY;
  art->keymapflag = ED_KEYMAP_UI | ED_KEYMAP_VIEW2D | ED_KEYMAP_HEADER;
  art->init = outliner_header_region_init;
  art->layout = ED_region_header_layout;
  art->draw = ED_region_header_draw;
  BLI_addhead(&st->regiontypes, art);

  BLK_spacetype_register(std::move(st));
}

bool ED_outliner_collections_editor_poll(bContext * /*C*/)
{
  return false;
}

void ED_outliner_selected_objects_get(const bContext * /*C*/, ListBaseT<LinkData> * /*objects*/) {}

Base *ED_outliner_give_base_under_cursor(bContext * /*C*/, const int /*mval*/[2])
{
  return nullptr;
}

bool ED_outliner_give_rna_under_cursor(bContext * /*C*/, const int /*mval*/[2], PointerRNA *r_ptr)
{
  *r_ptr = {};
  return false;
}

void ED_outliner_select_sync_from_object_tag(bContext * /*C*/) {}
void ED_outliner_select_sync_from_edit_bone_tag(bContext * /*C*/) {}
void ED_outliner_select_sync_from_pose_bone_tag(bContext * /*C*/) {}
void ED_outliner_select_sync_from_sequence_tag(const bContext * /*C*/) {}
void ED_outliner_select_sync_from_all_tag(bContext * /*C*/) {}
void ED_outliner_select_sync_from_collection_tag(bContext * /*C*/) {}

bool ED_outliner_select_sync_is_dirty(const bContext * /*C*/)
{
  return false;
}

void ED_outliner_select_sync_from_outliner(bContext * /*C*/, SpaceOutliner * /*space_outliner*/) {}

void ED_outliner_select_sync_flag_outliners(const bContext * /*C*/) {}

bool ED_outliner_support_searching(const SpaceOutliner * /*space_outliner*/)
{
  return false;
}

int ED_outliner_icon_from_id(const ID &id)
{
  if (GS(id.name) == ID_OB) {
    return ui::icon_from_object_type(id_cast<Object *>(const_cast<ID *>(&id)));
  }

  switch (short(GS(id.name))) {
    case ID_SCE:
      return ICON_SCENE_DATA;
    case ID_ME:
      return ICON_OUTLINER_DATA_MESH;
    case ID_CU_LEGACY: {
      const Curve *cu = id_cast<Curve *>(const_cast<ID *>(&id));
      switch (cu->ob_type) {
        case OB_FONT:
          return ICON_OUTLINER_DATA_FONT;
        case OB_SURF:
          return ICON_OUTLINER_DATA_SURFACE;
        default:
          return ICON_OUTLINER_DATA_CURVE;
      }
    }
    case ID_MB:
      return ICON_OUTLINER_DATA_META;
    case ID_LT:
      return ICON_OUTLINER_DATA_LATTICE;
    case ID_LA: {
      const Light *la = id_cast<Light *>(const_cast<ID *>(&id));
      switch (la->type) {
        case LA_LOCAL:
          return ICON_LIGHT_POINT;
        case LA_SUN:
          return ICON_LIGHT_SUN;
        case LA_SPOT:
          return ICON_LIGHT_SPOT;
        case LA_AREA:
          return ICON_LIGHT_AREA;
        default:
          return ICON_OUTLINER_DATA_LIGHT;
      }
    }
    case ID_MA:
      return ICON_MATERIAL_DATA;
    case ID_TE:
      return ICON_TEXTURE_DATA;
    case ID_IM:
      return ICON_IMAGE_DATA;
    case ID_SPK:
    case ID_SO:
      return ICON_OUTLINER_DATA_SPEAKER;
    case ID_AR:
      return ICON_OUTLINER_DATA_ARMATURE;
    case ID_CA:
      return ICON_OUTLINER_DATA_CAMERA;
    case ID_KE:
      return ICON_SHAPEKEY_DATA;
    case ID_WO:
      return ICON_WORLD_DATA;
    case ID_AC:
      return ICON_ACTION;
    case ID_NLA:
      return ICON_NLA;
    case ID_TXT: {
      const Text *text = id_cast<Text *>(const_cast<ID *>(&id));
      if (text->filepath == nullptr || (text->flags & TXT_ISMEM)) {
        return ICON_FILE_TEXT;
      }
      return ED_file_extension_icon(text->filepath);
    }
    case ID_GR:
      return ICON_OUTLINER_COLLECTION;
    case ID_CV:
      return ICON_OUTLINER_DATA_CURVES;
    case ID_PT:
      return ICON_OUTLINER_DATA_POINTCLOUD;
    case ID_VO:
      return ICON_OUTLINER_DATA_VOLUME;
    case ID_LI:
      if (id.tag & ID_TAG_MISSING) {
        return ICON_LIBRARY_DATA_BROKEN;
      }
      if (reinterpret_cast<const Library *>(&id)->flag & LIBRARY_FLAG_IS_ARCHIVE) {
        return ICON_PACKAGE;
      }
      if (id_cast<Library *>(const_cast<ID *>(&id))->runtime->parent) {
        return ICON_LIBRARY_DATA_INDIRECT;
      }
      return ICON_LIBRARY_DATA_DIRECT;
    case ID_LS:
      return ICON_LINE_DATA;
    case ID_GP:
    case ID_GD_LEGACY:
      return ICON_OUTLINER_DATA_GREASEPENCIL;
    case ID_LP: {
      const LightProbe *lp = id_cast<LightProbe *>(const_cast<ID *>(&id));
      switch (lp->type) {
        case LIGHTPROBE_TYPE_SPHERE:
          return ICON_LIGHTPROBE_SPHERE;
        case LIGHTPROBE_TYPE_PLANE:
          return ICON_LIGHTPROBE_PLANE;
        case LIGHTPROBE_TYPE_VOLUME:
          return ICON_LIGHTPROBE_VOLUME;
        default:
          return ICON_LIGHTPROBE_SPHERE;
      }
    }
    case ID_BR:
      return ICON_BRUSH_DATA;
    case ID_SCR:
    case ID_WS:
      return ICON_WORKSPACE;
    case ID_MSK:
      return ICON_MOD_MASK;
    case ID_NT: {
      const bNodeTree *ntree = id_cast<bNodeTree *>(const_cast<ID *>(&id));
      return ntree->typeinfo->ui_icon;
    }
    case ID_MC:
      return ICON_SEQUENCE;
    case ID_PC:
      return ICON_CURVE_BEZCURVE;
    case ID_PA:
      return ICON_PARTICLES;
    case ID_PAL:
      return ICON_COLOR;
    case ID_VF:
      return ICON_FILE_FONT;
    default:
      return ICON_NONE;
  }
}

}  // namespace blinder
