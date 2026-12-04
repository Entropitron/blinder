/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLD_mask_types.h"
#include "BLD_object_types.h" /* SELECT */
#include "BLD_scene_types.h"

#include "BLDT_translation.hh"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "rna_internal.hh"

#include "WM_types.hh"

#ifdef BLR_RUNTIME

#  include <algorithm>
#  include <fmt/format.h>

#  include "BLD_movieclip_types.h"

#  include "BLI_listbase.hh"
#  include "BLI_math_vector_c.hh"
#  include "BLI_string.hh"
#  include "BLI_string_utf8.hh"

#  include "BLK_global.hh"
#  include "BLK_mask.hh"
#  include "BLK_movieclip.hh"
#  include "BLK_tracking.hh"

#  include "DEG_depsgraph.hh"

#  include "BLR_access.hh"

#  include "WM_api.hh"

namespace blinder {

static void rna_Mask_update_data(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Mask *mask = id_cast<Mask *>(ptr->owner_id);

  WM_main_add_notifier(NC_MASK | ND_DATA, mask);
  DEG_id_tag_update(&mask->id, 0);
}

static void rna_Mask_update_parent(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  MaskParent *parent = static_cast<MaskParent *>(ptr->data);

  if (parent->id) {
    if (GS(parent->id->name) == ID_MC) {
      MovieClip *clip = id_cast<MovieClip *>(parent->id);
      MovieTracking *tracking = &clip->tracking;
      MovieTrackingObject *tracking_object = BLK_tracking_object_get_named(tracking,
                                                                           parent->parent);

      if (tracking_object) {
        int clip_framenr = BLK_movieclip_remap_scene_to_clip_frame(clip, scene->r.cfra);

        if (parent->type == MASK_PARENT_POINT_TRACK) {
          MovieTrackingTrack *track = BLK_tracking_object_find_track_with_name(tracking_object,
                                                                               parent->sub_parent);

          if (track) {
            MovieTrackingMarker *marker = BLK_tracking_marker_get(track, clip_framenr);
            float marker_pos_ofs[2], parmask_pos[2];
            MovieClipUser user = {};

            BLK_movieclip_user_set_frame(&user, scene->r.cfra);

            add_v2_v2v2(marker_pos_ofs, marker->pos, track->offset);

            BLK_mask_coord_from_movieclip(clip, &user, parmask_pos, marker_pos_ofs);

            copy_v2_v2(parent->parent_orig, parmask_pos);
          }
        }
        else /* if (parent->type == MASK_PARENT_PLANE_TRACK) */ {
          MovieTrackingPlaneTrack *plane_track = BLK_tracking_object_find_plane_track_with_name(
              tracking_object, parent->sub_parent);
          if (plane_track) {
            MovieTrackingPlaneMarker *plane_marker = BLK_tracking_plane_marker_get(plane_track,
                                                                                   clip_framenr);

            memcpy(parent->parent_corners_orig,
                   plane_marker->corners,
                   sizeof(parent->parent_corners_orig));
            zero_v2(parent->parent_orig);
          }
        }
      }
    }
  }

  rna_Mask_update_data(bmain, scene, ptr);
}

static StructRNA *rna_MaskParent_id_typef(PointerRNA *ptr)
{
  MaskParent *mpar = static_cast<MaskParent *>(ptr->data);

  return ID_code_to_RNA_type(mpar->id_type);
}

static void rna_MaskParent_id_type_set(PointerRNA *ptr, int value)
{
  MaskParent *mpar = static_cast<MaskParent *>(ptr->data);

  /* change ID-type to the new type */
  mpar->id_type = value;

  /* clear the id-block if the type is invalid */
  if ((mpar->id) && (GS(mpar->id->name) != mpar->id_type)) {
    mpar->id = nullptr;
  }
}

static void rna_Mask_layers_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Mask *mask = id_cast<Mask *>(ptr->owner_id);

  rna_iterator_listbase_begin(iter, ptr, &mask->masklayers, nullptr);
}

static int rna_Mask_layer_active_index_get(PointerRNA *ptr)
{
  Mask *mask = id_cast<Mask *>(ptr->owner_id);

  return mask->masklay_act;
}

static void rna_Mask_layer_active_index_set(PointerRNA *ptr, int value)
{
  Mask *mask = id_cast<Mask *>(ptr->owner_id);

  mask->masklay_act = value;
}

static void rna_Mask_layer_active_index_range(
    PointerRNA *ptr, int *min, int *max, int *softmin, int *softmax)
{
  Mask *mask = id_cast<Mask *>(ptr->owner_id);

  *min = 0;
  *max = max_ii(0, mask->masklay_tot - 1);

  *softmin = *min;
  *softmax = *max;
}

static std::optional<std::string> rna_MaskLayer_path(const PointerRNA *ptr)
{
  const MaskLayer *masklay = static_cast<MaskLayer *>(ptr->data);
  char name_esc[sizeof(masklay->name) * 2];
  BLI_str_escape(name_esc, masklay->name, sizeof(name_esc));
  return fmt::format("layers[\"{}\"]", name_esc);
}

static PointerRNA rna_Mask_layer_active_get(PointerRNA *ptr)
{
  Mask *mask = id_cast<Mask *>(ptr->owner_id);
  MaskLayer *masklay = BLK_mask_layer_active(mask);

  return BLR_pointer_create_with_parent(*ptr, BLR_MaskLayer, masklay);
}

static void rna_Mask_layer_active_set(PointerRNA *ptr, PointerRNA value, ReportList * /*reports*/)
{
  Mask *mask = id_cast<Mask *>(ptr->owner_id);
  MaskLayer *masklay = static_cast<MaskLayer *>(value.data);

  BLK_mask_layer_active_set(mask, masklay);
}

static void rna_MaskLayer_splines_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  MaskLayer *masklay = static_cast<MaskLayer *>(ptr->data);

  rna_iterator_listbase_begin(iter, ptr, &masklay->splines, nullptr);
}

static void rna_MaskLayer_name_set(PointerRNA *ptr, const char *value)
{
  Mask *mask = id_cast<Mask *>(ptr->owner_id);
  MaskLayer *masklay = static_cast<MaskLayer *>(ptr->data);
  char oldname[sizeof(masklay->name)], newname[sizeof(masklay->name)];

  /* need to be on the stack */
  STRNCPY(oldname, masklay->name);
  STRNCPY_UTF8(newname, value);

  BLK_mask_layer_rename(*G_MAIN, mask, masklay, oldname, newname);
}

static PointerRNA rna_MaskLayer_active_spline_get(PointerRNA *ptr)
{
  MaskLayer *masklay = static_cast<MaskLayer *>(ptr->data);

  return BLR_pointer_create_with_parent(*ptr, BLR_MaskSpline, masklay->act_spline);
}

static void rna_MaskLayer_active_spline_set(PointerRNA *ptr,
                                            PointerRNA value,
                                            ReportList * /*reports*/)
{
  MaskLayer *masklay = static_cast<MaskLayer *>(ptr->data);
  MaskSpline *spline = static_cast<MaskSpline *>(value.data);
  int index = BLI_findindex(&masklay->splines, spline);

  if (index != -1) {
    masklay->act_spline = spline;
  }
  else {
    masklay->act_spline = nullptr;
  }
}

static PointerRNA rna_MaskLayer_active_spline_point_get(PointerRNA *ptr)
{
  MaskLayer *masklay = static_cast<MaskLayer *>(ptr->data);

  return BLR_pointer_create_with_parent(*ptr, BLR_MaskSplinePoint, masklay->act_point);
}

static void rna_MaskLayer_active_spline_point_set(PointerRNA *ptr,
                                                  PointerRNA value,
                                                  ReportList * /*reports*/)
{
  MaskLayer *masklay = static_cast<MaskLayer *>(ptr->data);
  MaskSpline *spline;
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(value.data);

  masklay->act_point = nullptr;

  for (spline = masklay->splines.first(); spline; spline = spline->next) {
    if (point >= spline->points && point < spline->points + spline->tot_point) {
      masklay->act_point = point;

      break;
    }
  }
}

static void rna_MaskSplinePoint_handle1_get(PointerRNA *ptr, float *values)
{
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);
  BezTriple *bezt = &point->bezt;
  copy_v2_v2(values, bezt->vec[0]);
}

static void rna_MaskSplinePoint_handle1_set(PointerRNA *ptr, const float *values)
{
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);
  BezTriple *bezt = &point->bezt;
  copy_v2_v2(bezt->vec[0], values);
}

static void rna_MaskSplinePoint_handle2_get(PointerRNA *ptr, float *values)
{
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);
  BezTriple *bezt = &point->bezt;
  copy_v2_v2(values, bezt->vec[2]);
}

static void rna_MaskSplinePoint_handle2_set(PointerRNA *ptr, const float *values)
{
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);
  BezTriple *bezt = &point->bezt;
  copy_v2_v2(bezt->vec[2], values);
}

static void rna_MaskSplinePoint_ctrlpoint_get(PointerRNA *ptr, float *values)
{
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);
  BezTriple *bezt = &point->bezt;
  copy_v2_v2(values, bezt->vec[1]);
}

static void rna_MaskSplinePoint_ctrlpoint_set(PointerRNA *ptr, const float *values)
{
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);
  BezTriple *bezt = &point->bezt;
  copy_v2_v2(bezt->vec[1], values);
}

static int rna_MaskSplinePoint_handle_type_get(PointerRNA *ptr)
{
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);
  BezTriple *bezt = &point->bezt;

  return bezt->h1;
}

static MaskSpline *mask_spline_from_point(Mask *mask, MaskSplinePoint *point)
{
  MaskLayer *mask_layer;
  for (mask_layer = mask->masklayers.first(); mask_layer; mask_layer = mask_layer->next) {
    MaskSpline *spline;
    for (spline = mask_layer->splines.first(); spline; spline = spline->next) {
      if (point >= spline->points && point < spline->points + spline->tot_point) {
        return spline;
      }
    }
  }
  return nullptr;
}

static void mask_point_check_stick(MaskSplinePoint *point)
{
  BezTriple *bezt = &point->bezt;
  if (bezt->h1 == HD_ALIGN && bezt->h2 == HD_ALIGN) {
    float vec[3];
    sub_v3_v3v3(vec, bezt->vec[0], bezt->vec[1]);
    add_v3_v3v3(bezt->vec[2], bezt->vec[1], vec);
  }
}

static void rna_MaskSplinePoint_handle_type_set(PointerRNA *ptr, int value)
{
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);
  BezTriple *bezt = &point->bezt;
  MaskSpline *spline = mask_spline_from_point(id_cast<Mask *>(ptr->owner_id), point);

  bezt->h1 = bezt->h2 = eBezTriple_Handle(value);
  mask_point_check_stick(point);
  BLK_mask_calc_handle_point(spline, point);
}

static int rna_MaskSplinePoint_handle_left_type_get(PointerRNA *ptr)
{
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);
  BezTriple *bezt = &point->bezt;

  return bezt->h1;
}

static void rna_MaskSplinePoint_handle_left_type_set(PointerRNA *ptr, int value)
{
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);
  BezTriple *bezt = &point->bezt;
  MaskSpline *spline = mask_spline_from_point(id_cast<Mask *>(ptr->owner_id), point);

  bezt->h1 = eBezTriple_Handle(value);
  mask_point_check_stick(point);
  BLK_mask_calc_handle_point(spline, point);
}

static int rna_MaskSplinePoint_handle_right_type_get(PointerRNA *ptr)
{
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);
  BezTriple *bezt = &point->bezt;

  return bezt->h2;
}

static void rna_MaskSplinePoint_handle_right_type_set(PointerRNA *ptr, int value)
{
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);
  BezTriple *bezt = &point->bezt;
  MaskSpline *spline = mask_spline_from_point(id_cast<Mask *>(ptr->owner_id), point);

  bezt->h2 = eBezTriple_Handle(value);
  mask_point_check_stick(point);
  BLK_mask_calc_handle_point(spline, point);
}

/* ** API ** */

static MaskLayer *rna_Mask_layers_new(Mask *mask, const char *name)
{
  MaskLayer *masklay = BLK_mask_layer_new(mask, name);

  WM_main_add_notifier(NC_MASK | NA_EDITED, mask);

  return masklay;
}

static void rna_Mask_layers_remove(Mask *mask, ReportList *reports, PointerRNA *masklay_ptr)
{
  MaskLayer *masklay = static_cast<MaskLayer *>(masklay_ptr->data);
  if (BLI_findindex(&mask->masklayers, masklay) == -1) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Mask layer '%s' not found in mask '%s'",
                masklay->name,
                mask->id.name + 2);
    return;
  }

  BLK_mask_layer_remove(mask, masklay);
  masklay_ptr->invalidate();

  WM_main_add_notifier(NC_MASK | NA_EDITED, mask);
}

static void rna_Mask_layers_clear(Mask *mask)
{
  BLK_mask_layer_free_list(&mask->masklayers);

  WM_main_add_notifier(NC_MASK | NA_EDITED, mask);
}

static void rna_MaskSplinePoint_handle_single_select_set(PointerRNA *ptr, bool value)
{
  Mask *mask = id_cast<Mask *>(ptr->owner_id);
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);

  BLK_mask_point_select_set_handle(point, MASK_WHICH_HANDLE_STICK, value);

  DEG_id_tag_update(&mask->id, ID_RECALC_SELECT);
  WM_main_add_notifier(NC_MASK | NA_SELECTED, mask);
}

static bool rna_MaskSplinePoint_handle_single_select_get(PointerRNA *ptr)
{
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(ptr->data);

  return BLK_mask_point_is_handle_selected(point, MASK_WHICH_HANDLE_STICK);
}

static MaskSpline *rna_MaskLayer_spline_new(ID *id, MaskLayer *mask_layer)
{
  Mask *mask = id_cast<Mask *>(id);
  MaskSpline *new_spline;

  new_spline = BLK_mask_spline_add(mask_layer);

  WM_main_add_notifier(NC_MASK | NA_EDITED, mask);

  return new_spline;
}

static void rna_MaskLayer_spline_remove(ID *id,
                                        MaskLayer *mask_layer,
                                        ReportList *reports,
                                        PointerRNA *spline_ptr)
{
  Mask *mask = id_cast<Mask *>(id);
  MaskSpline *spline = static_cast<MaskSpline *>(spline_ptr->data);

  if (BLK_mask_spline_remove(mask_layer, spline) == false) {
    BLK_reportf(
        reports, RPT_ERROR, "Mask layer '%s' does not contain spline given", mask_layer->name);
    return;
  }

  spline_ptr->invalidate();

  DEG_id_tag_update(&mask->id, ID_RECALC_GEOMETRY);
}

static void rna_Mask_start_frame_set(PointerRNA *ptr, int value)
{
  Mask *data = static_cast<Mask *>(ptr->data);
  /* MINFRAME not MINAFRAME, since some output formats can't taken negative frames */
  CLAMP(value, MINFRAME, MAXFRAME);
  data->sfra = value;

  if (data->sfra >= data->efra) {
    data->efra = std::min(data->sfra, MAXFRAME);
  }
}

static void rna_Mask_end_frame_set(PointerRNA *ptr, int value)
{
  Mask *data = static_cast<Mask *>(ptr->data);
  CLAMP(value, MINFRAME, MAXFRAME);
  data->efra = value;

  if (data->sfra >= data->efra) {
    data->sfra = std::max(data->efra, MINFRAME);
  }
}

static void rna_MaskSpline_points_add(ID *id, MaskSpline *spline, int count)
{
  Mask *mask = id_cast<Mask *>(id);
  MaskLayer *layer;
  int active_point_index = -1;
  int i, spline_shape_index;

  if (count <= 0) {
    return;
  }

  for (layer = mask->masklayers.first(); layer; layer = layer->next) {
    if (BLI_findindex(&layer->splines, spline) != -1) {
      break;
    }
  }

  if (!layer) {
    /* Shall not happen actually */
    BLI_assert_msg(0, "No layer found for the spline");
    return;
  }

  if (layer->act_spline == spline) {
    active_point_index = layer->act_point - spline->points;
  }

  spline->points = static_cast<MaskSplinePoint *>(
      MEM_realloc_zeroed(spline->points, sizeof(MaskSplinePoint) * (spline->tot_point + count)));
  spline->tot_point += count;

  if (active_point_index >= 0) {
    layer->act_point = spline->points + active_point_index;
  }

  spline_shape_index = BLK_mask_layer_shape_spline_to_index(layer, spline);

  for (i = 0; i < count; i++) {
    int point_index = spline->tot_point - count + i;
    MaskSplinePoint *new_point = spline->points + point_index;
    new_point->bezt.h1 = new_point->bezt.h2 = HD_ALIGN;
    BLK_mask_calc_handle_point_auto(spline, new_point, true);
    BLK_mask_parent_init(&new_point->parent);

    /* Not efficient, but there's no other way for now */
    BLK_mask_layer_shape_changed_add(layer, spline_shape_index + point_index, true, true);
  }

  WM_main_add_notifier(NC_MASK | ND_DATA, mask);
  DEG_id_tag_update(&mask->id, 0);
}

static void rna_MaskSpline_point_remove(ID *id,
                                        MaskSpline *spline,
                                        ReportList *reports,
                                        PointerRNA *point_ptr)
{
  Mask *mask = id_cast<Mask *>(id);
  MaskSplinePoint *point = static_cast<MaskSplinePoint *>(point_ptr->data);
  MaskSplinePoint *new_point_array;
  MaskLayer *layer;
  int active_point_index = -1;
  int point_index;

  for (layer = mask->masklayers.first(); layer; layer = layer->next) {
    if (BLI_findindex(&layer->splines, spline) != -1) {
      break;
    }
  }

  if (!layer) {
    /* Shall not happen actually */
    BLK_report(reports, RPT_ERROR, "Mask layer not found for given spline");
    return;
  }

  if (point < spline->points || point >= spline->points + spline->tot_point) {
    BLK_report(reports, RPT_ERROR, "Point is not found in given spline");
    return;
  }

  if (layer->act_spline == spline) {
    active_point_index = layer->act_point - spline->points;
  }

  point_index = point - spline->points;

  new_point_array = MEM_new_array<MaskSplinePoint>(size_t(spline->tot_point) - 1,
                                                   "remove mask point");

  memcpy(new_point_array, spline->points, sizeof(MaskSplinePoint) * point_index);
  memcpy(new_point_array + point_index,
         spline->points + point_index + 1,
         sizeof(MaskSplinePoint) * (spline->tot_point - point_index - 1));

  MEM_delete(spline->points);
  spline->points = new_point_array;
  spline->tot_point--;

  if (active_point_index >= 0) {
    if (active_point_index == point_index) {
      layer->act_point = nullptr;
    }
    else if (active_point_index < point_index) {
      layer->act_point = spline->points + active_point_index;
    }
    else {
      layer->act_point = spline->points + active_point_index - 1;
    }
  }

  BLK_mask_layer_shape_changed_remove(
      layer, BLK_mask_layer_shape_spline_to_index(layer, spline) + point_index, 1);

  WM_main_add_notifier(NC_MASK | ND_DATA, mask);
  DEG_id_tag_update(&mask->id, 0);

  point_ptr->invalidate();
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_maskParent(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem mask_id_type_items[] = {
      {ID_MC, "MOVIECLIP", ICON_SEQUENCE, "Movie Clip", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem parent_type_items[] = {
      {MASK_PARENT_POINT_TRACK, "POINT_TRACK", 0, "Point Track", ""},
      {MASK_PARENT_PLANE_TRACK, "PLANE_TRACK", 0, "Plane Track", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "MaskParent", nullptr);
  BLR_def_struct_ui_text(srna, "Mask Parent", "Parenting settings for masking element");

  /* Target Properties - ID-block to Drive */
  prop = BLR_def_property(srna, "id", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "ID");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_clear_flag(prop, PROP_ID_REFCOUNT);
  // BLR_def_property_editable_func(prop, "rna_maskSpline_id_editable");
  BLR_def_property_pointer_funcs(prop, nullptr, nullptr, "rna_MaskParent_id_typef", nullptr);
  BLR_def_property_ui_text(
      prop, "ID", "ID-block to which masking element would be parented to or to its property");
  BLR_def_property_update(prop, 0, "rna_Mask_update_parent");

  prop = BLR_def_property(srna, "id_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "id_type");
  BLR_def_property_enum_items(prop, mask_id_type_items);
  BLR_def_property_enum_default(prop, ID_MC);
  BLR_def_property_enum_funcs(prop, nullptr, "rna_MaskParent_id_type_set", nullptr);
  // BLR_def_property_editable_func(prop, "rna_MaskParent_id_type_editable");
  BLR_def_property_ui_text(prop, "ID Type", "Type of ID-block that can be used");
  BLR_def_property_update(prop, 0, "rna_Mask_update_parent");

  /* type */
  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, parent_type_items);
  BLR_def_property_ui_text(prop, "Parent Type", "Parent Type");
  BLR_def_property_update(prop, 0, "rna_Mask_update_parent");

  /* parent */
  prop = BLR_def_property(srna, "parent", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(
      prop, "Parent", "Name of parent object in specified data-block to which parenting happens");
  BLR_def_property_string_maxlength(prop, MAX_ID_NAME - 2);
  BLR_def_property_update(prop, 0, "rna_Mask_update_parent");

  /* sub_parent */
  prop = BLR_def_property(srna, "sub_parent", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(
      prop,
      "Sub Parent",
      "Name of parent sub-object in specified data-block to which parenting happens");
  BLR_def_property_string_maxlength(prop, MAX_ID_NAME - 2);
  BLR_def_property_update(prop, 0, "rna_Mask_update_parent");
}

static void rna_def_maskSplinePointUW(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "MaskSplinePointUW", nullptr);
  BLR_def_struct_ui_text(
      srna, "Mask Spline UW Point", "Single point in spline segment defining feather");

  /* u */
  prop = BLR_def_property(srna, "u", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "u");
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_ui_text(prop, "U", "U coordinate of point along spline segment");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  /* weight */
  prop = BLR_def_property(srna, "weight", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "w");
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_ui_text(prop, "Weight", "Weight of feather point");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  /* select */
  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", SELECT);
  BLR_def_property_ui_text(prop, "Select", "Selection status");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");
}

static void rna_def_maskSplinePoint(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem handle_type_items[] = {
      {HD_AUTO, "AUTO", 0, "Auto", ""},
      {HD_VECT, "VECTOR", 0, "Vector", ""},
      {HD_ALIGN, "ALIGNED", 0, "Aligned Single", ""},
      {HD_ALIGN_DOUBLESIDE, "ALIGNED_DOUBLESIDE", 0, "Aligned", ""},
      {HD_FREE, "FREE", 0, "Free", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  rna_def_maskSplinePointUW(brna);

  srna = BLR_def_struct(brna, "MaskSplinePoint", nullptr);
  BLR_def_struct_ui_text(
      srna, "Mask Spline Point", "Single point in spline used for defining mask");

  /* Vector values */
  prop = BLR_def_property(srna, "handle_left", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_array(prop, 2);
  BLR_def_property_float_funcs(
      prop, "rna_MaskSplinePoint_handle1_get", "rna_MaskSplinePoint_handle1_set", nullptr);
  BLR_def_property_ui_text(prop, "Handle 1", "Coordinates of the first handle");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  prop = BLR_def_property(srna, "co", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_array(prop, 2);
  BLR_def_property_float_funcs(
      prop, "rna_MaskSplinePoint_ctrlpoint_get", "rna_MaskSplinePoint_ctrlpoint_set", nullptr);
  BLR_def_property_ui_text(prop, "Control Point", "Coordinates of the control point");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  prop = BLR_def_property(srna, "handle_right", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_array(prop, 2);
  BLR_def_property_float_funcs(
      prop, "rna_MaskSplinePoint_handle2_get", "rna_MaskSplinePoint_handle2_set", nullptr);
  BLR_def_property_ui_text(prop, "Handle 2", "Coordinates of the second handle");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  /* handle_type */
  prop = BLR_def_property(srna, "handle_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_funcs(
      prop, "rna_MaskSplinePoint_handle_type_get", "rna_MaskSplinePoint_handle_type_set", nullptr);
  BLR_def_property_enum_items(prop, handle_type_items);
  BLR_def_property_ui_text(prop, "Handle Type", "Handle type");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  /* handle_type */
  prop = BLR_def_property(srna, "handle_left_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_funcs(prop,
                              "rna_MaskSplinePoint_handle_left_type_get",
                              "rna_MaskSplinePoint_handle_left_type_set",
                              nullptr);
  BLR_def_property_enum_items(prop, handle_type_items);
  BLR_def_property_ui_text(prop, "Handle 1 Type", "Handle type");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  /* handle_right */
  prop = BLR_def_property(srna, "handle_right_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_funcs(prop,
                              "rna_MaskSplinePoint_handle_right_type_get",
                              "rna_MaskSplinePoint_handle_right_type_set",
                              nullptr);
  BLR_def_property_enum_items(prop, handle_type_items);
  BLR_def_property_ui_text(prop, "Handle 2 Type", "Handle type");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  /* weight */
  prop = BLR_def_property(srna, "weight", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "bezt.weight");
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_ui_text(prop, "Weight", "Weight of the point");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  /* select */

  /* DEPRECATED */
  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "bezt.f2", SELECT);
  BLR_def_property_ui_text(
      prop,
      "Select",
      "Selection status of the control point. (Deprecated: use Select Control Point instead)");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  prop = BLR_def_property(srna, "select_left_handle", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "bezt.f1", SELECT);
  BLR_def_property_ui_text(prop, "Select Left Handle", "Selection status of the left handle");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  prop = BLR_def_property(srna, "select_control_point", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "bezt.f2", SELECT);
  BLR_def_property_ui_text(prop, "Select Control Point", "Selection status of the control point");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  prop = BLR_def_property(srna, "select_right_handle", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "bezt.f3", SELECT);
  BLR_def_property_ui_text(prop, "Select Right Handle", "Selection status of the right handle");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  prop = BLR_def_property(srna, "select_single_handle", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(prop,
                                 "rna_MaskSplinePoint_handle_single_select_get",
                                 "rna_MaskSplinePoint_handle_single_select_set");
  BLR_def_property_ui_text(
      prop, "Select Aligned Single Handle", "Selection status of the Aligned Single handle");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  /* parent */
  prop = BLR_def_property(srna, "parent", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "MaskParent");

  /* feather points */
  prop = BLR_def_property(srna, "feather_points", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "MaskSplinePointUW");
  BLR_def_property_collection_sdna(prop, nullptr, "uw", "tot_uw");
  BLR_def_property_ui_text(prop, "Feather Points", "Points defining feather");
}

static void rna_def_mask_splines(BlenderRNA *brna)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *prop;
  PropertyRNA *parm;

  srna = BLR_def_struct(brna, "MaskSplines", nullptr);
  BLR_def_struct_sdna(srna, "MaskLayer");
  BLR_def_struct_ui_text(srna, "Mask Splines", "Collection of masking splines");

  /* Create new spline */
  func = BLR_def_function(srna, "new", "rna_MaskLayer_spline_new");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID);
  BLR_def_function_ui_description(func, "Add a new spline to the layer");
  parm = BLR_def_pointer(func, "spline", "MaskSpline", "", "The newly created spline");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  /* Remove the spline */
  func = BLR_def_function(srna, "remove", "rna_MaskLayer_spline_remove");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID);
  BLR_def_function_ui_description(func, "Remove a spline from a layer");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "spline", "MaskSpline", "", "The spline to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));

  /* active spline */
  prop = BLR_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "MaskSpline");
  BLR_def_property_pointer_funcs(prop,
                                 "rna_MaskLayer_active_spline_get",
                                 "rna_MaskLayer_active_spline_set",
                                 nullptr,
                                 nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_NEVER_UNLINK);
  BLR_def_property_ui_text(prop, "Active Spline", "Active spline of masking layer");

  /* active point */
  prop = BLR_def_property(srna, "active_point", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "MaskSplinePoint");
  BLR_def_property_pointer_funcs(prop,
                                 "rna_MaskLayer_active_spline_point_get",
                                 "rna_MaskLayer_active_spline_point_set",
                                 nullptr,
                                 nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_NEVER_UNLINK);
  BLR_def_property_ui_text(prop, "Active Point", "Active point of masking layer");
}

static void rna_def_maskSplinePoints(BlenderRNA *brna)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  srna = BLR_def_struct(brna, "MaskSplinePoints", nullptr);
  BLR_def_struct_sdna(srna, "MaskSpline");
  BLR_def_struct_ui_text(srna, "Mask Spline Points", "Collection of masking spline points");

  /* Create new point */
  func = BLR_def_function(srna, "add", "rna_MaskSpline_points_add");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID);
  BLR_def_function_ui_description(func, "Add a number of point to this spline");
  parm = BLR_def_int(
      func, "count", 1, 0, INT_MAX, "Number", "Number of points to add to the spline", 0, INT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  /* Remove the point */
  func = BLR_def_function(srna, "remove", "rna_MaskSpline_point_remove");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID);
  BLR_def_function_ui_description(func, "Remove a point from a spline");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "point", "MaskSplinePoint", "", "The point to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

static void rna_def_maskSpline(BlenderRNA *brna)
{
  static const EnumPropertyItem spline_interpolation_items[] = {
      {MASK_SPLINE_INTERP_LINEAR, "LINEAR", 0, "Linear", ""},
      {MASK_SPLINE_INTERP_EASE, "EASE", 0, "Ease", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem spline_offset_mode_items[] = {
      {MASK_SPLINE_OFFSET_EVEN, "EVEN", 0, "Even", "Calculate even feather offset"},
      {MASK_SPLINE_OFFSET_SMOOTH,
       "SMOOTH",
       0,
       "Smooth",
       "Calculate feather offset as a second curve"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  StructRNA *srna;
  PropertyRNA *prop;

  rna_def_maskSplinePoint(brna);

  srna = BLR_def_struct(brna, "MaskSpline", nullptr);
  BLR_def_struct_ui_text(srna, "Mask spline", "Single spline used for defining mask shape");

  /* offset mode */
  prop = BLR_def_property(srna, "offset_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "offset_mode");
  BLR_def_property_enum_items(prop, spline_offset_mode_items);
  BLR_def_property_ui_text(
      prop, "Feather Offset", "The method used for calculating the feather offset");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_MASK);
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  /* weight interpolation */
  prop = BLR_def_property(srna, "weight_interpolation", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "weight_interp");
  BLR_def_property_enum_items(prop, spline_interpolation_items);
  BLR_def_property_ui_text(
      prop, "Weight Interpolation", "The type of weight interpolation for spline");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");

  /* cyclic */
  prop = BLR_def_property(srna, "use_cyclic", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", MASK_SPLINE_CYCLIC);
  BLR_def_property_ui_text(prop, "Cyclic", "Make this spline a closed loop");
  BLR_def_property_update(prop, NC_MASK | NA_EDITED, "rna_Mask_update_data");

  /* fill */
  prop = BLR_def_property(srna, "use_fill", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", MASK_SPLINE_NOFILL);
  BLR_def_property_ui_text(prop, "Fill", "Make this spline filled");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_MASK);
  BLR_def_property_update(prop, NC_MASK | NA_EDITED, "rna_Mask_update_data");

  /* self-intersection check */
  prop = BLR_def_property(srna, "use_self_intersection_check", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", MASK_SPLINE_NOINTERSECT);
  BLR_def_property_ui_text(
      prop, "Self Intersection Check", "Prevent feather from self-intersections");
  BLR_def_property_update(prop, NC_MASK | NA_EDITED, "rna_Mask_update_data");

  prop = BLR_def_property(srna, "points", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "MaskSplinePoint");
  BLR_def_property_collection_sdna(prop, nullptr, "points", "tot_point");
  BLR_def_property_ui_text(prop, "Points", "Collection of points");
  BLR_def_property_srna(prop, "MaskSplinePoints");
}

static void rna_def_mask_layer(BlenderRNA *brna)
{
  static const EnumPropertyItem masklay_blend_mode_items[] = {
      {MASK_BLEND_MERGE_ADD, "MERGE_ADD", 0, "Merge Add", ""},
      {MASK_BLEND_MERGE_SUBTRACT, "MERGE_SUBTRACT", 0, "Merge Subtract", ""},
      {MASK_BLEND_ADD, "ADD", 0, "Add", ""},
      {MASK_BLEND_SUBTRACT, "SUBTRACT", 0, "Subtract", ""},
      {MASK_BLEND_LIGHTEN, "LIGHTEN", 0, "Lighten", ""},
      {MASK_BLEND_DARKEN, "DARKEN", 0, "Darken", ""},
      {MASK_BLEND_MUL, "MUL", 0, "Multiply", ""},
      {MASK_BLEND_REPLACE, "REPLACE", 0, "Replace", ""},
      {MASK_BLEND_DIFFERENCE, "DIFFERENCE", 0, "Difference", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem fill_solver_items[] = {
      {MASK_FILL_SOLVER_SWEEP_LINE,
       "SWEEP_LINE",
       0,
       "Sweep Line",
       "Fast without support for self-intersection"},
      {MASK_FILL_SOLVER_CDT,
       "CDT",
       0,
       "Delaunay",
       "Constrained Delaunay Triangulation (CDT), robust with support for self-intersections"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  StructRNA *srna;
  PropertyRNA *prop;

  rna_def_maskSpline(brna);
  rna_def_mask_splines(brna);
  rna_def_maskSplinePoints(brna);

  srna = BLR_def_struct(brna, "MaskLayer", nullptr);
  BLR_def_struct_ui_text(srna, "Mask Layer", "Single layer used for masking pixels");
  BLR_def_struct_path_func(srna, "rna_MaskLayer_path");

  /* name */
  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop, "Name", "Unique name of layer");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_MaskLayer_name_set");
  BLR_def_property_string_maxlength(prop, MAX_ID_NAME - 2);
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");
  BLR_def_struct_name_property(srna, prop);

  /* splines */
  prop = BLR_def_property(srna, "splines", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_MaskLayer_splines_begin",
                                    "rna_iterator_listbase_next",
                                    "rna_iterator_listbase_end",
                                    "rna_iterator_listbase_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_def_property_struct_type(prop, "MaskSpline");
  BLR_def_property_ui_text(prop, "Splines", "Collection of splines which defines this layer");
  BLR_def_property_srna(prop, "MaskSplines");

  /* restrict */
  prop = BLR_def_property(srna, "hide", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "visibility_flag", MASK_HIDE_VIEW);
  BLR_def_property_ui_text(prop, "Restrict View", "Restrict visibility in the viewport");
  BLR_def_property_ui_icon(prop, ICON_RESTRICT_VIEW_OFF, -1);
  BLR_def_property_update(prop, NC_MASK | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "hide_select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "visibility_flag", MASK_HIDE_SELECT);
  BLR_def_property_ui_text(prop, "Restrict Select", "Restrict selection in the viewport");
  BLR_def_property_ui_icon(prop, ICON_RESTRICT_SELECT_OFF, -1);
  BLR_def_property_update(prop, NC_MASK | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "hide_render", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "visibility_flag", MASK_HIDE_RENDER);
  BLR_def_property_ui_text(prop, "Restrict Render", "Restrict renderability");
  BLR_def_property_ui_icon(prop, ICON_RESTRICT_RENDER_OFF, -1);
  BLR_def_property_update(prop, NC_MASK | NA_EDITED, nullptr);

  /* Select (for dope-sheet). */
  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", MASK_LAYERFLAG_SELECT);
  BLR_def_property_ui_text(prop, "Select", "Layer is selected for editing in the Dope Sheet");
  //  BLR_def_property_update(prop, NC_SCREEN | ND_MASK, nullptr);

  /* render settings */
  prop = BLR_def_property(srna, "alpha", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "alpha");
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 0.1, 3);
  BLR_def_property_ui_text(prop, "Opacity", "Render Opacity");
  BLR_def_property_update(prop, NC_MASK | NA_EDITED, nullptr);

  /* weight interpolation */
  prop = BLR_def_property(srna, "blend", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "blend");
  BLR_def_property_enum_items(prop, masklay_blend_mode_items);
  BLR_def_property_ui_text(prop, "Blend", "Method of blending mask layers");
  BLR_def_property_update(prop, 0, "rna_Mask_update_data");
  BLR_def_property_update(prop, NC_MASK | NA_EDITED, nullptr);

  prop = BLR_def_property(srna, "invert", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "blend_flag", MASK_BLENDFLAG_INVERT);
  BLR_def_property_ui_text(prop, "Invert", "Invert the mask black/white");
  BLR_def_property_update(prop, NC_MASK | NA_EDITED, nullptr);

  prop = BLR_def_property(srna, "falloff", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "falloff");
  BLR_def_property_enum_items(prop, rna_enum_proportional_falloff_curve_only_items);
  BLR_def_property_ui_text(prop, "Falloff", "Falloff type of the feather");
  BLR_def_property_translation_context(prop,
                                       BLDT_I18NCONTEXT_ID_CURVE_LEGACY); /* Abusing id_curve :/ */
  BLR_def_property_update(prop, NC_MASK | NA_EDITED, nullptr);

  /* filling options */
  prop = BLR_def_property(srna, "fill_solver", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "fill_solver");
  BLR_def_property_enum_items(prop, fill_solver_items);
  BLR_def_property_ui_text(prop, "Fill Solver", "Triangulation solver for filling 2D curves");
  BLR_def_property_update(prop, NC_MASK | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "use_fill_holes", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", MASK_LAYERFLAG_FILL_DISCRETE);
  BLR_def_property_ui_text(
      prop, "Calculate Holes", "Calculate holes when filling overlapping curves");
  BLR_def_property_update(prop, NC_MASK | NA_EDITED, nullptr);

  prop = BLR_def_property(srna, "use_fill_overlap", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", MASK_LAYERFLAG_FILL_OVERLAP);
  BLR_def_property_ui_text(prop,
                           "Calculate Overlap",
                           "Calculate self intersections and overlap before filling "
                           "(only for the sweep-line solver)");
  BLR_def_property_update(prop, NC_MASK | NA_EDITED, nullptr);
}

static void rna_def_masklayers(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *prop;

  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "MaskLayers");
  srna = BLR_def_struct(brna, "MaskLayers", nullptr);
  BLR_def_struct_sdna(srna, "Mask");
  BLR_def_struct_ui_text(srna, "Mask Layers", "Collection of layers used by mask");

  func = BLR_def_function(srna, "new", "rna_Mask_layers_new");
  BLR_def_function_ui_description(func, "Add layer to this mask");
  BLR_def_string(func, "name", nullptr, 0, "Name", "Name of new layer");
  parm = BLR_def_pointer(func, "layer", "MaskLayer", "", "New mask layer");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Mask_layers_remove");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove layer from this mask");
  parm = BLR_def_pointer(func, "layer", "MaskLayer", "", "Shape to be removed");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));

  /* clear all layers */
  func = BLR_def_function(srna, "clear", "rna_Mask_layers_clear");
  BLR_def_function_ui_description(func, "Remove all mask layers");

  /* active layer */
  prop = BLR_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "MaskLayer");
  BLR_def_property_pointer_funcs(
      prop, "rna_Mask_layer_active_get", "rna_Mask_layer_active_set", nullptr, nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_NEVER_UNLINK);
  BLR_def_property_ui_text(prop, "Active Shape", "Active layer in this mask");
}

static void rna_def_mask(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  rna_def_mask_layer(brna);

  srna = BLR_def_struct(brna, "Mask", "ID");
  BLR_def_struct_ui_text(srna, "Mask", "Mask data-block defining mask for compositing");
  BLR_def_struct_ui_icon(srna, ICON_MOD_MASK);

  /* mask layers */
  prop = BLR_def_property(srna, "layers", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Mask_layers_begin",
                                    "rna_iterator_listbase_next",
                                    "rna_iterator_listbase_end",
                                    "rna_iterator_listbase_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_def_property_struct_type(prop, "MaskLayer");
  BLR_def_property_ui_text(prop, "Layers", "Collection of layers which defines this mask");
  rna_def_masklayers(brna, prop);

  /* active masklay index */
  prop = BLR_def_property(srna, "active_layer_index", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "masklay_act");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_int_funcs(prop,
                             "rna_Mask_layer_active_index_get",
                             "rna_Mask_layer_active_index_set",
                             "rna_Mask_layer_active_index_range");
  BLR_def_property_ui_text(
      prop, "Active Shape Index", "Index of active layer in list of all mask's layers");
  BLR_def_property_update(prop, NC_MASK | ND_DRAW, nullptr);

  /* frame range */
  prop = BLR_def_property(srna, "frame_start", PROP_INT, PROP_TIME);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_int_sdna(prop, nullptr, "sfra");
  BLR_def_property_int_funcs(prop, nullptr, "rna_Mask_start_frame_set", nullptr);
  BLR_def_property_range(prop, MINFRAME, MAXFRAME);
  BLR_def_property_ui_text(prop, "Start Frame", "First frame of the mask (used for sequencer)");
  BLR_def_property_update(prop, NC_MASK | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "frame_end", PROP_INT, PROP_TIME);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_int_sdna(prop, nullptr, "efra");
  BLR_def_property_int_funcs(prop, nullptr, "rna_Mask_end_frame_set", nullptr);
  BLR_def_property_range(prop, MINFRAME, MAXFRAME);
  BLR_def_property_ui_text(prop, "End Frame", "Final frame of the mask (used for sequencer)");
  BLR_def_property_update(prop, NC_MASK | ND_DRAW, nullptr);

  /* pointers */
  rna_def_animdata_common(srna);
}

void BLR_def_mask(BlenderRNA *brna)
{
  rna_def_maskParent(brna);
  rna_def_mask(brna);
}

}  // namespace blinder

#endif
