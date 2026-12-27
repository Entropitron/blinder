/* SPDX-FileCopyrightText: 2008 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include <cmath>
#include <cstddef>
#include <cstdlib>
#include <cstring>
#include <optional>

#include "CLG_log.h"

#include "MEM_guardedalloc.h"

#include "BLD_listbase.hh"
#include "BLD_math_matrix_c.hh"
#include "BLD_math_vector_c.hh"
#include "BLD_string_utf8.hh"
#include "BLD_string_utils.hh"
#include "BLD_utildefines.hh"

#include "BLDT_translation.hh"

/* Allow using deprecated functionality for .blend file I/O. */
#define BLD_DEPRECATED_ALLOW
#include "BLD_scene_types.h"

#include "BLD_brush_types.h"
#include "BLD_gpencil_legacy_types.h"
#include "BLD_material_types.h"
#include "BLD_meshdata_types.h"
#include "BLD_userdef_types.h"

#include "BLK_action.hh"
#include "BLK_anim_data.hh"
#include "BLK_annotations.h"
#include "BLK_brush.hh"
#include "BLK_collection.hh"
#include "BLK_colortools.hh"
#include "BLK_deform.hh"
#include "BLK_icons.hh"
#include "BLK_idtype.hh"
#include "BLK_image.hh"
#include "BLK_lib_id.hh"
#include "BLK_lib_query.hh"
#include "BLK_main.hh"
#include "BLK_material.hh"
#include "BLK_paint.hh"

#include "DEG_depsgraph.hh"

#include "BLD_math_color_c.hh"
#include "BLD_string_utf8.hh"

#include "BLO_read_write.hh"

#include "IMB_colormanagement.hh"

namespace blinder {

/* -------------------------------------------------------------------- */
/** \name Annotations Data Block
 * \{ */

static CLG_LogRef LOG = {"geom.annotations"};

static void greasepencil_copy_data(Main * /*bmain*/,
                                   std::optional<Library *> /*owner_library*/,
                                   ID *id_dst,
                                   const ID *id_src,
                                   const int /*flag*/)
{
  bGPdata *gpd_dst = id_cast<bGPdata *>(id_dst);
  const bGPdata *gpd_src = id_cast<const bGPdata *>(id_src);

  /* duplicate material array */
  if (gpd_src->mat) {
    gpd_dst->mat = MEM_dupalloc(gpd_src->mat);
  }

  BLK_defgroup_copy_list(&gpd_dst->vertex_group_names, &gpd_src->vertex_group_names);

  /* copy layers */
  gpd_dst->layers.clear_no_delete();
  for (bGPDlayer &gpl_src : gpd_src->layers) {
    /* make a copy of source layer and its data */

    /* TODO: here too could add unused flags... */
    bGPDlayer *gpl_dst = BLK_annotations_layer_duplicate(&gpl_src, true, true);

    /* Apply local layer transform to all frames. Calc the active frame is not enough
     * because onion skin can use more frames. This is more slow but required here. */
    if (gpl_dst->actframe != nullptr) {
      bool transformed = (!is_zero_v3(gpl_dst->location) || !is_zero_v3(gpl_dst->rotation) ||
                          !is_one_v3(gpl_dst->scale));
      if (transformed) {
        loc_eul_size_to_mat4(
            gpl_dst->layer_mat, gpl_dst->location, gpl_dst->rotation, gpl_dst->scale);
        bool do_onion = ((gpl_dst->onion_flag & GP_LAYER_ONIONSKIN) != 0);
        bGPDframe *init_gpf = do_onion ? gpl_dst->frames.first() : gpl_dst->actframe;
        for (bGPDframe *gpf = init_gpf; gpf; gpf = gpf->next) {
          for (bGPDstroke &gps : gpf->strokes) {
            bGPDspoint *pt;
            int i;
            for (i = 0, pt = gps.points; i < gps.totpoints; i++, pt++) {
              mul_m4_v3(gpl_dst->layer_mat, &pt->x);
            }
          }
          /* if not onion, exit loop. */
          if (!do_onion) {
            break;
          }
        }
      }
    }

    BLD_addtail(&gpd_dst->layers, gpl_dst);
  }
}

static void greasepencil_free_data(ID *id)
{
  /* Really not ideal, but for now will do... In theory custom behaviors like not freeing cache
   * should be handled through specific API, and not be part of the generic one. */
  BLK_annotations_free_data(id_cast<bGPdata *>(id), true);
}

static void greasepencil_foreach_id(ID *id, LibraryForeachIDData *data)
{
  bGPdata *annotations = id_cast<bGPdata *>(id);
  /* materials */
  for (int i = 0; i < annotations->totcol; i++) {
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, annotations->mat[i], IDWALK_CB_USER);
  }

  for (bGPDlayer &gplayer : annotations->layers) {
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, gplayer.parent, IDWALK_CB_NOP);
  }
}

static void greasepencil_blend_write(BlendWriter *writer, ID *id, const void *id_address)
{
  bGPdata *gpd = id_cast<bGPdata *>(id);

  /* Clean up, important in undo case to reduce false detection of changed data-blocks. */
  /* XXX not sure why the whole run-time data is not cleared in reading code,
   * for now mimicking it here. */
  gpd->runtime.sbuffer = nullptr;
  gpd->runtime.sbuffer_used = 0;
  gpd->runtime.sbuffer_size = 0;

  /* write gpd data block to file */
  writer->write_id_struct(id_address, gpd);
  BLK_id_blend_write(writer, &gpd->id);

  BLK_defbase_blend_write(writer, &gpd->vertex_group_names);

  writer->write_pointer_array(gpd->totcol, gpd->mat);

  /* write grease-pencil layers to file */
  writer->write_struct_list(&gpd->layers);
  for (bGPDlayer &gpl : gpd->layers) {
    /* Write mask list. */
    writer->write_struct_list(&gpl.mask_layers);
    /* write this layer's frames to file */
    writer->write_struct_list(&gpl.frames);
    for (bGPDframe &gpf : gpl.frames) {
      /* write strokes */
      writer->write_struct_list(&gpf.strokes);
      for (bGPDstroke &gps : gpf.strokes) {
        writer->write_struct_array(gps.totpoints, gps.points);
        writer->write_struct_array(gps.tot_triangles, gps.triangles);
        BLK_defvert_blend_write(writer, gps.totpoints, gps.dvert);
        if (gps.editcurve != nullptr) {
          bGPDcurve *gpc = gps.editcurve;
          writer->write_struct(gpc);
          writer->write_struct_array(gpc->tot_curve_points, gpc->curve_points);
        }
      }
    }
  }
}

void BLK_annotations_blend_read_data(BlendDataReader *reader, bGPdata *gpd)
{
  /* We must firstly have some grease-pencil data to link! */
  if (gpd == nullptr) {
    return;
  }

  /* Ensure full object-mode for linked annotations. */
  if (ID_IS_LINKED(gpd)) {
    gpd->flag &= ~GP_DATA_STROKE_PAINTMODE;
    gpd->flag &= ~GP_DATA_STROKE_EDITMODE;
    gpd->flag &= ~GP_DATA_STROKE_SCULPTMODE;
    gpd->flag &= ~GP_DATA_STROKE_WEIGHTMODE;
    gpd->flag &= ~GP_DATA_STROKE_VERTEXMODE;
  }

  /* init stroke buffer */
  gpd->runtime.sbuffer = nullptr;
  gpd->runtime.sbuffer_used = 0;
  gpd->runtime.sbuffer_size = 0;

  /* Relink palettes (old palettes deprecated, only to convert old files). */
  BLO_read_struct_list(reader, bGPDpalette, &gpd->palettes);
  if (gpd->palettes.first() != nullptr) {
    for (bGPDpalette &palette : gpd->palettes) {
      BLO_read_struct_list(reader, PaletteColor, &palette.colors);
    }
  }

  BLO_read_struct_list(reader, bDeformGroup, &gpd->vertex_group_names);

  /* Materials. */
  BLO_read_pointer_array_and_validate_size(reader, &gpd->mat, &gpd->totcol);

  /* Relink layers. */
  BLO_read_struct_list(reader, bGPDlayer, &gpd->layers);

  for (bGPDlayer &gpl : gpd->layers) {
    /* Relink frames. */
    BLO_read_struct_list(reader, bGPDframe, &gpl.frames);

    BLO_read_struct(reader, bGPDframe, &gpl.actframe);

    gpl.runtime.icon_id = 0;

    /* Relink masks. */
    BLO_read_struct_list(reader, bGPDlayer_Mask, &gpl.mask_layers);

    for (bGPDframe &gpf : gpl.frames) {
      /* Relink strokes (and their points). */
      BLO_read_struct_list(reader, bGPDstroke, &gpf.strokes);

      for (bGPDstroke &gps : gpf.strokes) {
        /* Relink stroke points array. */
        BLO_read_array_and_validate_size(reader, &gps.points, &gps.totpoints);
        /* Relink geometry. */
        BLO_read_array_and_validate_size(reader, &gps.triangles, &gps.tot_triangles);

        /* Relink stroke edit curve. */
        BLO_read_struct(reader, bGPDcurve, &gps.editcurve);
        if (gps.editcurve != nullptr) {
          /* Relink curve point array. */
          bGPDcurve *gpc = gps.editcurve;
          BLO_read_array_and_validate_size(
              reader, &gps.editcurve->curve_points, &gpc->tot_curve_points);
        }

        /* Relink weight data. */
        if (gps.dvert && BLO_read_array(reader, &gps.dvert, gps.totpoints)) {
          BLK_defvert_blend_read(reader, gps.totpoints, gps.dvert);
        }
      }
    }
  }
}

static void greasepencil_blend_read_data(BlendDataReader *reader, ID *id)
{
  bGPdata *gpd = id_cast<bGPdata *>(id);
  BLK_annotations_blend_read_data(reader, gpd);
}

IDTypeInfo IDType_ID_GD_LEGACY = {
    .id_code = bGPdata::id_type,
    .id_filter = FILTER_ID_GD_LEGACY,
    .dependencies_id_types = FILTER_ID_MA,
    .main_listbase_index = INDEX_ID_GD_LEGACY,
    .struct_size = sizeof(bGPdata),
    .name = "Annotation",
    .name_plural = N_("annotations"),
    .translation_context = BLDT_I18NCONTEXT_ID_GPENCIL,
    .flags = IDTYPE_FLAGS_APPEND_IS_REUSABLE,
    .asset_type_info = nullptr,

    .init_data = nullptr,
    .copy_data = greasepencil_copy_data,
    .free_data = greasepencil_free_data,
    .make_local = nullptr,
    .foreach_id = greasepencil_foreach_id,
    .foreach_cache = nullptr,
    .foreach_path = nullptr,
    .foreach_working_space_color = nullptr,
    .foreach_asset_weak_reference = nullptr,
    .owner_pointer_get = nullptr,

    .blend_write = greasepencil_blend_write,
    .blend_read_data = greasepencil_blend_read_data,
    .blend_read_after_liblink = nullptr,

    .blend_read_undo_preserve = nullptr,

    .lib_override_apply_post = nullptr,
};

void BLK_annotations_free_point_weights(MDeformVert *dvert)
{
  if (dvert == nullptr) {
    return;
  }
  MEM_SAFE_DELETE(dvert->dw);
}

void BLK_annotations_free_stroke_weights(bGPDstroke *gps)
{
  if (gps == nullptr || gps->dvert == nullptr) {
    return;
  }
  for (int i = 0; i < gps->totpoints; i++) {
    BLK_annotations_free_point_weights(&gps->dvert[i]);
  }
}

void BLK_annotations_free_stroke_editcurve(bGPDstroke *gps)
{
  if (gps == nullptr || gps->editcurve == nullptr) {
    return;
  }
  MEM_delete(gps->editcurve->curve_points);
  MEM_delete(gps->editcurve);
  gps->editcurve = nullptr;
}

void BLK_annotations_free_stroke(bGPDstroke *gps)
{
  if (gps == nullptr) {
    return;
  }
  MEM_SAFE_DELETE(gps->points);
  if (gps->dvert) {
    BLK_annotations_free_stroke_weights(gps);
    MEM_delete(gps->dvert);
  }
  MEM_SAFE_DELETE(gps->triangles);
  BLK_annotations_free_stroke_editcurve(gps);
  MEM_delete(gps);
}

bool BLK_annotations_free_strokes(bGPDframe *gpf)
{
  const bool changed = !gpf->strokes.is_empty();
  for (bGPDstroke &gps : gpf->strokes.items_mutable()) {
    BLK_annotations_free_stroke(&gps);
  }
  gpf->strokes.clear_no_delete();
  return changed;
}

void BLK_annotations_free_frames(bGPDlayer *gpl)
{
  if (gpl == nullptr) {
    return;
  }
  for (bGPDframe *gpf = gpl->frames.first(), *next; gpf; gpf = next) {
    next = gpf->next;
    BLK_annotations_free_strokes(gpf);
    BLD_freelinkN(&gpl->frames, gpf);
  }
  gpl->actframe = nullptr;
}

void BLK_annotations_free_layer_masks(bGPDlayer *gpl)
{
  for (bGPDlayer_Mask *mask = gpl->mask_layers.first(), *next; mask; mask = next) {
    next = mask->next;
    BLD_freelinkN(&gpl->mask_layers, mask);
  }
}

void BLK_annotations_free_layers(ListBaseT<bGPDlayer> *list)
{
  if (list == nullptr) {
    return;
  }
  for (bGPDlayer *gpl = list->first(), *next; gpl; gpl = next) {
    next = gpl->next;
    BLK_annotations_free_frames(gpl);
    BLK_annotations_free_layer_masks(gpl);
    BLD_freelinkN(list, gpl);
  }
}

void BLK_annotations_free_legacy_palette_data(ListBaseT<bGPDpalette> *list)
{
  for (bGPDpalette &palette : list->items_mutable()) {
    palette.colors.free_no_destruct();
    MEM_delete(&palette);
  }
  list->clear_no_delete();
}

void BLK_annotations_free_data(bGPdata *gpd, bool /*free_all*/)
{
  BLK_annotations_free_layers(&gpd->layers);
  BLK_annotations_free_legacy_palette_data(&gpd->palettes);
  MEM_SAFE_DELETE(gpd->mat);
  gpd->vertex_group_names.free_no_destruct();
}

void BLK_annotations_tag(bGPdata *gpd)
{
  DEG_id_tag_update(&gpd->id, ID_RECALC_TRANSFORM | ID_RECALC_GEOMETRY);
}

bGPDframe *BLK_annotations_frame_addnew(bGPDlayer *gpl, int cframe)
{
  if (gpl == nullptr) {
    return nullptr;
  }
  if (bGPDframe *existing = BLK_annotations_layer_frame_find(gpl, cframe)) {
    return existing;
  }
  bGPDframe *gpf = MEM_new<bGPDframe>("bGPDframe");
  gpf->framenum = cframe;
  BLD_addtail(&gpl->frames, gpf);
  return gpf;
}

bGPDframe *BLK_annotations_frame_addcopy(bGPDlayer *gpl, int cframe)
{
  return BLK_annotations_frame_addnew(gpl, cframe);
}

bGPDlayer *BLK_annotations_layer_addnew(bGPdata *gpd,
                                        const char *name,
                                        const bool setactive,
                                        const bool /*add_to_header*/)
{
  if (gpd == nullptr) {
    return nullptr;
  }
  bGPDlayer *gpl = MEM_new<bGPDlayer>("bGPDlayer");
  gpl->opacity = 1.0f;
  gpl->thickness = 3;
  if (name) {
    STRNCPY_UTF8(gpl->info, name);
  }
  BLD_addtail(&gpd->layers, gpl);
  if (setactive) {
    BLK_annotations_layer_active_set(gpd, gpl);
  }
  return gpl;
}

bGPdata *BLK_annotations_data_addnew(Main *bmain, const char name[])
{
  bGPdata *gpd = static_cast<bGPdata *>(BLK_libblock_alloc(bmain, ID_GD_LEGACY, name, 0));
  gpd->flag = GP_DATA_ANNOTATIONS | GP_DATA_DISPINFO | GP_DATA_EXPAND;
  return gpd;
}

void BLK_gpencil_stroke_weights_duplicate(bGPDstroke *gps_src, bGPDstroke *gps_dst)
{
  if (gps_src == nullptr) {
    return;
  }
  BLK_defvert_array_copy(gps_dst->dvert, gps_src->dvert, gps_src->totpoints);
}

bGPDstroke *BLK_gpencil_stroke_duplicate(bGPDstroke *gps_src, bool dup_points, bool /*dup_curve*/)
{
  bGPDstroke *gps_dst = MEM_dupalloc(gps_src);
  gps_dst->prev = gps_dst->next = nullptr;
  gps_dst->triangles = MEM_dupalloc(gps_src->triangles);
  if (dup_points) {
    gps_dst->points = MEM_dupalloc(gps_src->points);
    gps_dst->dvert = MEM_dupalloc(gps_src->dvert);
    if (gps_src->dvert) {
      BLK_gpencil_stroke_weights_duplicate(gps_src, gps_dst);
    }
  }
  else {
    gps_dst->points = nullptr;
    gps_dst->dvert = nullptr;
  }
  gps_dst->editcurve = nullptr;
  return gps_dst;
}

bGPDframe *BLK_annotations_frame_duplicate(const bGPDframe *gpf_src, const bool dup_strokes)
{
  if (gpf_src == nullptr) {
    return nullptr;
  }
  bGPDframe *gpf_dst = MEM_dupalloc(gpf_src);
  gpf_dst->prev = gpf_dst->next = nullptr;
  gpf_dst->strokes.clear_no_delete();
  if (dup_strokes) {
    for (bGPDstroke &gps_src : gpf_src->strokes) {
      BLD_addtail(&gpf_dst->strokes, BLK_gpencil_stroke_duplicate(&gps_src, true, true));
    }
  }
  return gpf_dst;
}

bGPDlayer *BLK_annotations_layer_duplicate(const bGPDlayer *gpl_src,
                                           const bool dup_frames,
                                           const bool dup_strokes)
{
  if (gpl_src == nullptr) {
    return nullptr;
  }
  bGPDlayer *gpl_dst = MEM_dupalloc(gpl_src);
  gpl_dst->prev = gpl_dst->next = nullptr;
  gpl_dst->frames.clear_no_delete();
  gpl_dst->mask_layers.clear_no_delete();
  if (dup_frames) {
    for (bGPDframe &gpf_src : gpl_src->frames) {
      bGPDframe *gpf_dst = BLK_annotations_frame_duplicate(&gpf_src, dup_strokes);
      BLD_addtail(&gpl_dst->frames, gpf_dst);
      if (&gpf_src == gpl_src->actframe) {
        gpl_dst->actframe = gpf_dst;
      }
    }
  }
  else {
    gpl_dst->actframe = nullptr;
  }
  return gpl_dst;
}

bGPdata *BLK_annotations_data_duplicate(Main *bmain, const bGPdata *gpd_src, bool internal_copy)
{
  if (gpd_src == nullptr) {
    return nullptr;
  }
  bGPdata *gpd_dst = internal_copy ? MEM_dupalloc(gpd_src) :
                                     id_cast<bGPdata *>(BLK_id_copy(bmain, &gpd_src->id));
  greasepencil_copy_data(bmain, std::nullopt, &gpd_dst->id, &gpd_src->id, 0);
  return gpd_dst;
}

bool BLK_annotations_layer_is_editable(const bGPDlayer *gpl)
{
  return gpl && (gpl->flag & (GP_LAYER_HIDE | GP_LAYER_LOCKED)) == 0;
}

bGPDframe *BLK_annotations_layer_frame_find(bGPDlayer *gpl, int cframe)
{
  if (gpl == nullptr) {
    return nullptr;
  }
  for (bGPDframe &gpf : gpl->frames) {
    if (gpf.framenum == cframe) {
      return &gpf;
    }
  }
  return nullptr;
}

bGPDframe *BLK_annotations_layer_frame_get(bGPDlayer *gpl, int cframe, eGP_GetFrame_Mode addnew)
{
  if (bGPDframe *found = BLK_annotations_layer_frame_find(gpl, cframe)) {
    return found;
  }
  if (addnew == GP_GETFRAME_USE_PREV) {
    return gpl ? gpl->actframe : nullptr;
  }
  return BLK_annotations_frame_addnew(gpl, cframe);
}

bool BLK_annotations_layer_frame_delete(bGPDlayer *gpl, bGPDframe *gpf)
{
  if (gpl == nullptr || gpf == nullptr) {
    return false;
  }
  BLK_annotations_free_strokes(gpf);
  BLD_freelinkN(&gpl->frames, gpf);
  if (gpl->actframe == gpf) {
    gpl->actframe = gpl->frames.first();
  }
  return true;
}

bGPDlayer *BLK_annotations_layer_named_get(bGPdata *gpd, const char *name)
{
  if (gpd == nullptr || name == nullptr) {
    return nullptr;
  }
  for (bGPDlayer &gpl : gpd->layers) {
    if (STREQ(gpl.info, name)) {
      return &gpl;
    }
  }
  return nullptr;
}

void BLK_annotations_layer_frames_sort(bGPDlayer * /*gpl*/, bool *r_has_duplicate_frames)
{
  if (r_has_duplicate_frames) {
    *r_has_duplicate_frames = false;
  }
}

bGPDlayer *BLK_annotations_layer_active_get(bGPdata *gpd)
{
  if (gpd == nullptr) {
    return nullptr;
  }
  for (bGPDlayer &gpl : gpd->layers) {
    if (gpl.flag & GP_LAYER_ACTIVE) {
      return &gpl;
    }
  }
  return gpd->layers.first();
}

void BLK_annotations_layer_active_set(bGPdata *gpd, bGPDlayer *active)
{
  if (gpd == nullptr || active == nullptr) {
    return;
  }
  for (bGPDlayer &gpl : gpd->layers) {
    gpl.flag &= ~GP_LAYER_ACTIVE;
  }
  active->flag |= GP_LAYER_ACTIVE;
}

void BLK_annotations_layer_delete(bGPdata *gpd, bGPDlayer *gpl)
{
  if (gpd == nullptr || gpl == nullptr) {
    return;
  }
  BLK_annotations_free_frames(gpl);
  BLK_annotations_free_layer_masks(gpl);
  BLD_freelinkN(&gpd->layers, gpl);
}

}  // namespace blinder
