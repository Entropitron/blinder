/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include "BLD_gpencil_legacy_types.h"
#include "BLD_scene_types.h"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"
#include "BLR_path.hh"

#include "rna_internal.hh"

#include "WM_types.hh"

#ifdef BLR_RUNTIME

#  include <fmt/format.h>

#  include "BLDT_translation.hh"

#  include "BLD_listbase.hh"
#  include "BLD_math_base_c.hh"
#  include "BLD_memory_utils.hh"
#  include "BLD_string.hh"
#  include "BLD_string_utf8.hh"
#  include "BLD_string_utils.hh"

#  include "BLK_animsys.hh"
#  include "BLK_annotations.h"
#  include "BLK_global.hh"
#  include "BLK_icons.hh"
#  include "BLK_report.hh"

#  include "DEG_depsgraph.hh"

#  include "WM_api.hh"

namespace blinder {

static bGPdata *rna_annotations(const PointerRNA *ptr)
{
  return reinterpret_cast<bGPdata *>(ptr->owner_id);
}

static void rna_annotation_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  DEG_id_tag_update(ptr->owner_id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_GPENCIL | NA_EDITED, nullptr);
}

/* Poll Callback to filter legacy GP Datablocks to only show those for Annotations */
bool rna_GPencil_datablocks_annotations_poll(PointerRNA * /*ptr*/, const PointerRNA value)
{
  bGPdata *gpd = static_cast<bGPdata *>(value.data);
  return (gpd->flag & GP_DATA_ANNOTATIONS) != 0;
}

static bGPDframe *rna_annotation_frame_new(bGPDlayer *layer,
                                           ReportList *reports,
                                           int frame_number,
                                           bool active)
{
  bGPDframe *frame;

  if (BLK_annotations_layer_frame_find(layer, frame_number)) {
    BLK_reportf(reports, RPT_ERROR, "Frame already exists on this frame number %d", frame_number);
    return nullptr;
  }

  frame = BLK_annotations_frame_addnew(layer, frame_number);
  if (active) {
    layer->actframe = BLK_annotations_layer_frame_get(layer, frame_number, GP_GETFRAME_USE_PREV);
  }
  WM_main_add_notifier(NC_GPENCIL | NA_EDITED, nullptr);

  return frame;
}

static void rna_annotation_frame_remove(bGPDlayer *layer,
                                        ReportList *reports,
                                        PointerRNA *frame_ptr)
{
  bGPDframe *frame = static_cast<bGPDframe *>(frame_ptr->data);
  if (BLD_findindex(&layer->frames, frame) == -1) {
    BLK_report(reports, RPT_ERROR, "Frame not found in annotation layer");
    return;
  }

  BLK_annotations_layer_frame_delete(layer, frame);
  frame_ptr->invalidate();

  WM_main_add_notifier(NC_GPENCIL | NA_EDITED, nullptr);
}

static bGPDframe *rna_annotation_frame_copy(bGPDlayer *layer, bGPDframe *src)
{
  bGPDframe *frame = BLK_annotations_frame_duplicate(src, true);

  while (BLK_annotations_layer_frame_find(layer, frame->framenum)) {
    frame->framenum++;
  }

  BLD_addtail(&layer->frames, frame);

  WM_main_add_notifier(NC_GPENCIL | NA_EDITED, nullptr);

  return frame;
}

static bGPDlayer *rna_annotation_layer_new(bGPdata *gpd, const char *name, bool setactive)
{
  bGPDlayer *gpl = BLK_annotations_layer_addnew(gpd, name, setactive != 0, false);

  WM_main_add_notifier(NC_GPENCIL | ND_DATA | NA_EDITED, nullptr);

  return gpl;
}

static void rna_annotation_layer_remove(bGPdata *gpd, ReportList *reports, PointerRNA *layer_ptr)
{
  bGPDlayer *layer = static_cast<bGPDlayer *>(layer_ptr->data);
  if (BLD_findindex(&gpd->layers, layer) == -1) {
    BLK_report(reports, RPT_ERROR, "Layer not found in annotation data");
    return;
  }

  BLK_annotations_layer_delete(gpd, layer);
  layer_ptr->invalidate();

  WM_main_add_notifier(NC_GPENCIL | ND_DATA | NA_EDITED, nullptr);
}

static std::optional<std::string> rna_annotation_layer_path(const PointerRNA *ptr)
{
  bGPDlayer *gpl = static_cast<bGPDlayer *>(ptr->data);
  char name_esc[sizeof(gpl->info) * 2];

  BLD_str_escape(name_esc, gpl->info, sizeof(name_esc));

  return fmt::format("layers[\"{}\"]", name_esc);
}

static int rna_annotation_layer_active_frame_editable(const PointerRNA *ptr,
                                                      const char ** /*r_info*/)
{
  bGPDlayer *gpl = static_cast<bGPDlayer *>(ptr->data);

  /* surely there must be other criteria too... */
  if (gpl->flag & GP_LAYER_LOCKED) {
    return 0;
  }
  return PROP_EDITABLE;
}

static void rna_annotation_layer_info_set(PointerRNA *ptr, const char *value)
{
  bGPdata *gpd = rna_annotations(ptr);
  bGPDlayer *gpl = static_cast<bGPDlayer *>(ptr->data);

  char oldname[sizeof(gpl->info)] = "";
  STRNCPY_UTF8(oldname, gpl->info);

  /* copy the new name into the name slot */
  STRNCPY_UTF8(gpl->info, value);

  BLD_uniquename(
      &gpd->layers, gpl, DATA_("GP_Layer"), '.', offsetof(bGPDlayer, info), sizeof(gpl->info));

  /* now fix animation paths */
  if (ptr->owner_id) {
    BLK_animdata_fix_paths(*ptr->owner_id,
                           "layers",
                           BLR_path_name_to_infix(oldname),
                           BLR_path_name_to_infix(gpl->info),
                           /*verify_paths=*/true,
                           *G_MAIN);
  }

  /* Fix mask layers. */
  for (bGPDlayer &gpl_ : gpd->layers) {
    for (bGPDlayer_Mask &mask : gpl_.mask_layers) {
      if (STREQ(mask.name, oldname)) {
        STRNCPY(mask.name, gpl->info);
      }
    }
  }
}

static int rna_annotation_active_layer_index_get(PointerRNA *ptr)
{
  bGPdata *gpd = rna_annotations(ptr);
  bGPDlayer *gpl = BLK_annotations_layer_active_get(gpd);

  return BLD_findindex(&gpd->layers, gpl);
}

static void rna_annotation_active_layer_index_set(PointerRNA *ptr, int value)
{
  bGPdata *gpd = rna_annotations(ptr);
  bGPDlayer *gpl = static_cast<bGPDlayer *>(BLD_findlink(&gpd->layers, value));

  BLK_annotations_layer_active_set(gpd, gpl);

  /* Now do standard updates... */
  DEG_id_tag_update(&gpd->id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_GPENCIL | ND_DATA | NA_EDITED | ND_SPACE_PROPERTIES, nullptr);
}

static void rna_annotation_active_layer_index_range(
    PointerRNA *ptr, int *min, int *max, int *softmin, int *softmax)
{
  bGPdata *gpd = rna_annotations(ptr);

  *min = 0;
  *max = max_ii(0, gpd->layers.count() - 1);

  *softmin = *min;
  *softmax = *max;
}

static const EnumPropertyItem *rna_annotation_active_layer_itemf(bContext *C,
                                                                 PointerRNA *ptr,
                                                                 PropertyRNA * /*prop*/,
                                                                 bool *r_free)
{
  bGPdata *gpd = rna_annotations(ptr);
  bGPDlayer *gpl;
  EnumPropertyItem *item = nullptr, item_tmp = {0};
  int totitem = 0;
  int i = 0;

  if (ELEM(nullptr, C, gpd)) {
    return rna_enum_dummy_NULL_items;
  }

  /* Existing layers */
  for (gpl = gpd->layers.first(), i = 0; gpl; gpl = gpl->next, i++) {
    item_tmp.identifier = gpl->info;
    item_tmp.name = gpl->info;
    item_tmp.value = i;

    item_tmp.icon = (gpd->flag & GP_DATA_ANNOTATIONS) ? BLK_icon_gplayer_color_ensure(gpl) :
                                                        ICON_GREASEPENCIL;

    BLR_enum_item_add(&item, &totitem, &item_tmp);
  }

  BLR_enum_item_end(&item, &totitem);
  *r_free = true;

  return item;
}

static bGPDstroke *rna_annotation_stroke_new(bGPDframe *frame)
{
  /* Use MEM_new<T> for struct allocation. */
  bGPDstroke *stroke = MEM_new<bGPDstroke>("gp_stroke");
  if (stroke == nullptr) {
    return nullptr;
  }

  /* Set some default values. */
  stroke->thickness = 1;
  stroke->fill_opacity_fac = 1.0f;
  stroke->hardness = 1.0f;
  stroke->uv_scale = 1.0f;
  stroke->flag = GP_STROKE_3DSPACE;
  stroke->mat_nr = 0;
  stroke->caps[0] = GP_STROKE_CAP_ROUND;
  stroke->caps[1] = GP_STROKE_CAP_ROUND;

  BLD_addtail(&frame->strokes, stroke);
  WM_main_add_notifier(NC_GPENCIL | ND_DATA, nullptr);
  return stroke;
}

static void rna_annotation_stroke_remove(bGPDframe *frame,
                                         ReportList *reports,
                                         PointerRNA *stroke_ptr)
{
  bGPDstroke *stroke = static_cast<bGPDstroke *>(stroke_ptr->data);

  if (BLD_findindex(&frame->strokes, stroke) == -1) {
    BLK_reportf(reports, RPT_ERROR, "Stroke not found in frame");
    return;
  }

  BLD_remlink(&frame->strokes, stroke);
  BLK_annotations_free_stroke(stroke);

  /* Clear ptrs. */
  stroke_ptr->data = nullptr;
  stroke_ptr->type = nullptr;

  WM_main_add_notifier(NC_GPENCIL | ND_DATA, nullptr);
}

static void rna_annotation_stroke_point_add(bGPDstroke *stroke,
                                            const int count,
                                            const float pressure,
                                            const float strength)
{
  /* Count is always >=1(RNA min set to 1). */
  if (count <= 0) {
    return;
  }

  const int old_count = stroke->totpoints;
  const int new_count = old_count + count;

  bGPDspoint *old_points = stroke->points;
  stroke->points = MEM_new_array<bGPDspoint>(new_count, "gp_stroke_points");

  /* Copy existing points using assignment (void* cast to avoid -Wclass-memaccess). */
  if (old_points && old_count > 0) {
    uninitialized_move_n(old_points, old_count, stroke->points);
  }

  for (int i = old_count; i < new_count; i++) {
    bGPDspoint *pt = &stroke->points[i];
    pt->pressure = pressure;
    pt->strength = strength;
    pt->time = 0.0f;
    pt->x = 0.0f;
    pt->y = 0.0f;
    pt->z = 0.0f;
  }

  if (old_points) {
    MEM_delete(old_points);
  }

  stroke->totpoints = new_count;

  WM_main_add_notifier(NC_GPENCIL | ND_DATA, nullptr);
}

static void rna_annotation_stroke_point_remove(bGPDstroke *stroke,
                                               ReportList *reports,
                                               const int index)
{
  if (stroke->totpoints <= 0) {
    BLK_report(reports, RPT_ERROR, "Stroke has no points");
    return;
  }

  if (index < 0 || index >= stroke->totpoints) {
    BLK_reportf(reports, RPT_ERROR, "Index %d out of range [0, %d]", index, stroke->totpoints - 1);
    return;
  }

  if (stroke->totpoints == 1) {
    BLK_report(reports, RPT_ERROR, "Cannot remove last point from stroke");
    return;
  }

  const int new_count = stroke->totpoints - 1;

  bGPDspoint *old_points = stroke->points;
  stroke->points = MEM_new_array<bGPDspoint>(new_count, "gp_stroke_points");

  /* Copy points before removed index. */
  if (index > 0) {
    uninitialized_move_n(old_points, index, stroke->points);
  }

  /* Copy points after removed index. */
  if (index < new_count) {
    uninitialized_move_n(&old_points[index + 1], new_count - index, &stroke->points[index]);
  }

  MEM_delete(old_points);

  stroke->totpoints = new_count;

  WM_main_add_notifier(NC_GPENCIL | ND_DATA, nullptr);
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_annotation_strokes_api(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *parm;
  FunctionRNA *func;

  BLR_def_property_srna(cprop, "AnnotationStrokes");
  srna = BLR_def_struct(brna, "AnnotationStrokes", nullptr);
  BLR_def_struct_sdna(srna, "bGPDframe");
  BLR_def_struct_ui_text(srna, "Annotation Strokes", "Collection of annotation strokes");

  func = BLR_def_function(srna, "new", "rna_annotation_stroke_new");
  BLR_def_function_ui_description(func, "Add a new annotation stroke");
  parm = BLR_def_pointer(func, "stroke", "AnnotationStroke", "", "The newly created stroke");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_annotation_stroke_remove");
  BLR_def_function_ui_description(func, "Remove an annotation stroke");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "stroke", "AnnotationStroke", "", "The stroke to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

static void rna_def_annotation_stroke_points_api(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *parm;
  FunctionRNA *func;

  BLR_def_property_srna(cprop, "AnnotationStrokePoints");
  srna = BLR_def_struct(brna, "AnnotationStrokePoints", nullptr);
  BLR_def_struct_sdna(srna, "bGPDstroke");
  BLR_def_struct_ui_text(
      srna, "Annotation Stroke Points", "Collection of annotation stroke points");

  func = BLR_def_function(srna, "add", "rna_annotation_stroke_point_add");
  BLR_def_function_ui_description(func, "Add point(s) to the stroke");
  parm = BLR_def_int(func, "count", 1, 1, INT_MAX, "Count", "Number of points to add", 1, 100);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_float(func,
                "pressure",
                1.0f,
                0.0f,
                FLT_MAX,
                "Pressure",
                "Pressure/radius for new points",
                0.0f,
                10.0f);
  BLR_def_float(func,
                "strength",
                1.0f,
                0.0f,
                1.0f,
                "Strength",
                "Color strength/opacity for new points",
                0.0f,
                1.0f);

  func = BLR_def_function(srna, "remove", "rna_annotation_stroke_point_remove");
  BLR_def_function_ui_description(func, "Remove a point from the stroke");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_int(func, "index", 0, 0, INT_MAX, "Index", "Index of point to remove", 0, 10000);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

static void rna_def_annotation_stroke_point(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "AnnotationStrokePoint", nullptr);
  BLR_def_struct_sdna(srna, "bGPDspoint");
  BLR_def_struct_ui_text(srna, "Annotation Stroke Point", "Data point for freehand stroke curve");

  prop = BLR_def_property(srna, "co", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "x");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Coordinates", "");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");
}

static void rna_def_annotation_stroke(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "AnnotationStroke", nullptr);
  BLR_def_struct_sdna(srna, "bGPDstroke");
  BLR_def_struct_ui_text(srna, "Annotation Stroke", "Freehand curve defining part of a sketch");

  /* Points */
  prop = BLR_def_property(srna, "points", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "points", "totpoints");
  BLR_def_property_struct_type(prop, "AnnotationStrokePoint");
  BLR_def_property_ui_text(prop, "Stroke Points", "Stroke data points");
  rna_def_annotation_stroke_points_api(brna, prop);

  /* Display Mode. */
  static const EnumPropertyItem stroke_display_mode_items[] = {
      {GP_STROKE_3DSPACE, "3DSPACE", 0, "3D Space", "Stroke is in 3D space"},
      {GP_STROKE_2DSPACE,
       "2DSPACE",
       0,
       "2D Space",
       "Stroke is in 2D space, locked to the camera view"},
      {GP_STROKE_2DIMAGE, "2DIMAGE", 0, "2D Image", "Stroke is in 2D image/UV space"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "display_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, stroke_display_mode_items);
  BLR_def_property_ui_text(prop, "Display Mode", "Coordinate space that stroke is in");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, nullptr);
}

static void rna_def_annotation_frame(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "AnnotationFrame", nullptr);
  BLR_def_struct_sdna(srna, "bGPDframe");
  BLR_def_struct_ui_text(
      srna, "Annotation Frame", "Collection of related sketches on a particular frame");

  /* Strokes */
  prop = BLR_def_property(srna, "strokes", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "strokes", nullptr);
  BLR_def_property_struct_type(prop, "AnnotationStroke");
  BLR_def_property_ui_text(prop, "Strokes", "Freehand curves defining the sketch on this frame");
  rna_def_annotation_strokes_api(brna, prop);

  /* Frame Number */
  prop = BLR_def_property(srna, "frame_number", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "framenum");
  /* XXX NOTE: this cannot occur on the same frame as another sketch. */
  BLR_def_property_range(prop, -MAXFRAME, MAXFRAME);
  BLR_def_property_ui_text(prop, "Frame Number", "The frame on which this sketch appears");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");

  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", GP_FRAME_SELECT);
  BLR_def_property_ui_text(prop, "Select", "Frame is selected for editing in the Dope Sheet");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");
}

static void rna_def_annotation_frames_api(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;

  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "AnnotationFrames");
  srna = BLR_def_struct(brna, "AnnotationFrames", nullptr);
  BLR_def_struct_sdna(srna, "bGPDlayer");
  BLR_def_struct_ui_text(srna, "Annotation Frames", "Collection of annotation frames");

  func = BLR_def_function(srna, "new", "rna_annotation_frame_new");
  BLR_def_function_ui_description(func, "Add a new annotation frame");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_int(func,
                     "frame_number",
                     1,
                     MINAFRAME,
                     MAXFRAME,
                     "Frame Number",
                     "The frame on which this sketch appears",
                     MINAFRAME,
                     MAXFRAME);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_boolean(func, "active", false, "Active", "");
  parm = BLR_def_pointer(func, "frame", "AnnotationFrame", "", "The newly created frame");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_annotation_frame_remove");
  BLR_def_function_ui_description(func, "Remove an annotation frame");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "frame", "AnnotationFrame", "Frame", "The frame to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));

  func = BLR_def_function(srna, "copy", "rna_annotation_frame_copy");
  BLR_def_function_ui_description(func, "Copy an annotation frame");
  parm = BLR_def_pointer(func, "source", "AnnotationFrame", "Source", "The source frame");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = BLR_def_pointer(func, "copy", "AnnotationFrame", "", "The newly copied frame");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);
}

static void rna_def_annotation_layer(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "AnnotationLayer", nullptr);
  BLR_def_struct_sdna(srna, "bGPDlayer");
  BLR_def_struct_ui_text(srna, "Annotation Layer", "Collection of related sketches");
  BLR_def_struct_path_func(srna, "rna_annotation_layer_path");

  /* Name */
  prop = BLR_def_property(srna, "info", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop, "Info", "Layer name");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_annotation_layer_info_set");
  BLR_def_struct_name_property(srna, prop);
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA | NA_RENAME, "rna_annotation_update");

  /* Frames */
  prop = BLR_def_property(srna, "frames", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "frames", nullptr);
  BLR_def_property_struct_type(prop, "AnnotationFrame");
  BLR_def_property_ui_text(prop, "Frames", "Sketches for this layer on different frames");
  rna_def_annotation_frames_api(brna, prop);

  /* Active Frame */
  prop = BLR_def_property(srna, "active_frame", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "actframe");
  BLR_def_property_ui_text(prop, "Active Frame", "Frame currently being displayed for this layer");
  BLR_def_property_editable_func(prop, "rna_annotation_layer_active_frame_editable");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, nullptr);

  /* Layer Opacity (Annotations). */
  prop = BLR_def_property(srna, "annotation_opacity", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "opacity");
  BLR_def_property_range(prop, 0.0, 1.0f);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Opacity", "Annotation Layer Opacity");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");

  /* Stroke Drawing Color (Annotations) */
  prop = BLR_def_property(srna, "color", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Color", "Color for all strokes in this layer");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");

  /* Line Thickness (Annotations) */
  prop = BLR_def_property(srna, "thickness", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "thickness");
  BLR_def_property_range(prop, 1, 10);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Thickness", "Thickness of annotation strokes");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");

  /* Onion-Skinning */
  prop = BLR_def_property(srna, "use_annotation_onion_skinning", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "onion_flag", GP_LAYER_ONIONSKIN);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "Onion Skinning", "Display annotation onion skins before and after the current frame");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");

  prop = BLR_def_property(srna, "annotation_onion_before_range", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "gstep");
  BLR_def_property_range(prop, -1, 120);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "Frames Before", "Maximum number of frames to show before current frame");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");

  prop = BLR_def_property(srna, "annotation_onion_after_range", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "gstep_next");
  BLR_def_property_range(prop, -1, 120);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "Frames After", "Maximum number of frames to show after current frame");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");

  prop = BLR_def_property(srna, "annotation_onion_before_color", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "gcolor_prev");
  BLR_def_property_array(prop, 3);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Before Color", "Base color for ghosts before the active frame");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");

  prop = BLR_def_property(srna, "annotation_onion_after_color", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "gcolor_next");
  BLR_def_property_array(prop, 3);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "After Color", "Base color for ghosts after the active frame");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");

  prop = BLR_def_property(srna, "annotation_onion_use_custom_color", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "onion_flag", GP_LAYER_ONIONSKIN_CUSTOM_COLOR);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop,
                           "Custom Onion Skin Colors",
                           "Use custom colors for onion skinning instead of the theme");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");

  prop = BLR_def_property(srna, "annotation_hide", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", GP_LAYER_HIDE);
  BLR_def_property_ui_icon(prop, ICON_HIDE_OFF, -1);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Hide", "Set annotation Visibility");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");

  prop = BLR_def_property(srna, "lock", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", GP_LAYER_LOCKED);
  BLR_def_property_ui_icon(prop, ICON_UNLOCKED, 1);
  BLR_def_property_ui_text(
      prop, "Locked", "Protect layer from further editing and/or frame changes");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");

  prop = BLR_def_property(srna, "lock_frame", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", GP_LAYER_FRAMELOCK);
  BLR_def_property_ui_icon(prop, ICON_UNLOCKED, 1);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Frame Locked", "Lock current frame displayed by layer");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");

  prop = BLR_def_property(srna, "is_ruler", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", GP_LAYER_IS_RULER);
  BLR_def_property_ui_text(prop, "Ruler", "This is a special ruler layer");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", GP_LAYER_SELECT);
  BLR_def_property_ui_text(prop, "Select", "Layer is selected for editing in the Dope Sheet");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA | NA_SELECTED, "rna_annotation_update");

  /* In Front */
  prop = BLR_def_property(srna, "show_in_front", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", GP_LAYER_NO_XRAY);
  BLR_def_property_ui_text(prop, "In Front", "Make the layer display in front of objects");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");
}

static void rna_def_annotation_layers_api(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *prop;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "AnnotationLayers");
  srna = BLR_def_struct(brna, "AnnotationLayers", nullptr);
  BLR_def_struct_sdna(srna, "bGPdata");
  BLR_def_struct_ui_text(srna, "Annotation Layers", "Collection of annotation layers");

  func = BLR_def_function(srna, "new", "rna_annotation_layer_new");
  BLR_def_function_ui_description(func, "Add a new annotation layer");
  parm = BLR_def_string(func, "name", "Layer", MAX_NAME, "Name", "Name of the layer");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_boolean(
      func, "set_active", true, "Set Active", "Set the newly created layer to the active layer");
  parm = BLR_def_pointer(func, "layer", "AnnotationLayer", "", "The newly created layer");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_annotation_layer_remove");
  BLR_def_function_ui_description(func, "Remove a annotation layer");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(func, "layer", "AnnotationLayer", "", "The layer to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));

  prop = BLR_def_property(srna, "active_index", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_funcs(prop,
                             "rna_annotation_active_layer_index_get",
                             "rna_annotation_active_layer_index_set",
                             "rna_annotation_active_layer_index_range");
  BLR_def_property_ui_text(prop, "Active Layer Index", "Index of active annotation layer");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA | NA_SELECTED, nullptr);

  /* Active Layer - As an enum (for selecting active layer for annotations) */
  prop = BLR_def_property(srna, "active_note", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_funcs(prop,
                              "rna_annotation_active_layer_index_get",
                              "rna_annotation_active_layer_index_set",
                              "rna_annotation_active_layer_itemf");
  BLR_def_property_enum_items(
      prop, rna_enum_dummy_DEFAULT_items); /* purely dynamic, as it maps to user-data */
  BLR_def_property_ui_text(prop, "Active Note", "Note/Layer to add annotation strokes to");
  BLR_def_property_update(prop, NC_GPENCIL | ND_DATA, "rna_annotation_update");
}

static void rna_def_annotation_data(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* NOTE: This used to be the legacy Grease Pencil ID type. */
  srna = BLR_def_struct(brna, "Annotation", "ID");
  BLR_def_struct_sdna(srna, "bGPdata");
  BLR_def_struct_ui_text(srna, "Annotation", "Freehand annotation sketchbook");
  BLR_def_struct_ui_icon(srna, ICON_OUTLINER_DATA_GREASEPENCIL);

  /* Layers */
  prop = BLR_def_property(srna, "layers", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "layers", nullptr);
  BLR_def_property_struct_type(prop, "AnnotationLayer");
  BLR_def_property_ui_text(prop, "Layers", "");

  rna_def_annotation_layers_api(brna, prop);

  /* Animation Data */
  rna_def_animdata_common(srna);
}

void BLR_def_annotations(BlenderRNA *brna)
{
  rna_def_annotation_data(brna);
  rna_def_annotation_layer(brna);
  rna_def_annotation_frame(brna);
  rna_def_annotation_stroke(brna);
  rna_def_annotation_stroke_point(brna);
}

}  // namespace blinder

#endif
