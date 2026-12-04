/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLD_math_rotation_c.hh"

#include "BLDT_translation.hh"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "rna_internal.hh"

#include "BLD_linestyle_types.h"
#include "BLD_material_types.h"
#include "BLD_texture_types.h"

#include "WM_api.hh"
#include "WM_types.hh"

namespace blinder {

const EnumPropertyItem rna_enum_linestyle_color_modifier_type_items[] = {
    {LS_MODIFIER_ALONG_STROKE, "ALONG_STROKE", ICON_MODIFIER, "Along Stroke", ""},
    {LS_MODIFIER_CREASE_ANGLE, "CREASE_ANGLE", ICON_MODIFIER, "Crease Angle", ""},
    {LS_MODIFIER_CURVATURE_3D, "CURVATURE_3D", ICON_MODIFIER, "Curvature 3D", ""},
    {LS_MODIFIER_DISTANCE_FROM_CAMERA,
     "DISTANCE_FROM_CAMERA",
     ICON_MODIFIER,
     "Distance from Camera",
     ""},
    {LS_MODIFIER_DISTANCE_FROM_OBJECT,
     "DISTANCE_FROM_OBJECT",
     ICON_MODIFIER,
     "Distance from Object",
     ""},
    {LS_MODIFIER_MATERIAL, "MATERIAL", ICON_MODIFIER, "Material", ""},
    {LS_MODIFIER_NOISE, "NOISE", ICON_MODIFIER, "Noise", ""},
    {LS_MODIFIER_TANGENT, "TANGENT", ICON_MODIFIER, "Tangent", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_linestyle_alpha_modifier_type_items[] = {
    {LS_MODIFIER_ALONG_STROKE, "ALONG_STROKE", ICON_MODIFIER, "Along Stroke", ""},
    {LS_MODIFIER_CREASE_ANGLE, "CREASE_ANGLE", ICON_MODIFIER, "Crease Angle", ""},
    {LS_MODIFIER_CURVATURE_3D, "CURVATURE_3D", ICON_MODIFIER, "Curvature 3D", ""},
    {LS_MODIFIER_DISTANCE_FROM_CAMERA,
     "DISTANCE_FROM_CAMERA",
     ICON_MODIFIER,
     "Distance from Camera",
     ""},
    {LS_MODIFIER_DISTANCE_FROM_OBJECT,
     "DISTANCE_FROM_OBJECT",
     ICON_MODIFIER,
     "Distance from Object",
     ""},
    {LS_MODIFIER_MATERIAL, "MATERIAL", ICON_MODIFIER, "Material", ""},
    {LS_MODIFIER_NOISE, "NOISE", ICON_MODIFIER, "Noise", ""},
    {LS_MODIFIER_TANGENT, "TANGENT", ICON_MODIFIER, "Tangent", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_linestyle_thickness_modifier_type_items[] = {
    {LS_MODIFIER_ALONG_STROKE, "ALONG_STROKE", ICON_MODIFIER, "Along Stroke", ""},
    {LS_MODIFIER_CALLIGRAPHY, "CALLIGRAPHY", ICON_MODIFIER, "Calligraphy", ""},
    {LS_MODIFIER_CREASE_ANGLE, "CREASE_ANGLE", ICON_MODIFIER, "Crease Angle", ""},
    {LS_MODIFIER_CURVATURE_3D, "CURVATURE_3D", ICON_MODIFIER, "Curvature 3D", ""},
    {LS_MODIFIER_DISTANCE_FROM_CAMERA,
     "DISTANCE_FROM_CAMERA",
     ICON_MODIFIER,
     "Distance from Camera",
     ""},
    {LS_MODIFIER_DISTANCE_FROM_OBJECT,
     "DISTANCE_FROM_OBJECT",
     ICON_MODIFIER,
     "Distance from Object",
     ""},
    {LS_MODIFIER_MATERIAL, "MATERIAL", ICON_MODIFIER, "Material", ""},
    {LS_MODIFIER_NOISE, "NOISE", ICON_MODIFIER, "Noise", ""},
    {LS_MODIFIER_TANGENT, "TANGENT", ICON_MODIFIER, "Tangent", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_linestyle_geometry_modifier_type_items[] = {
    {LS_MODIFIER_2D_OFFSET, "2D_OFFSET", ICON_MODIFIER, "2D Offset", ""},
    {LS_MODIFIER_2D_TRANSFORM, "2D_TRANSFORM", ICON_MODIFIER, "2D Transform", ""},
    {LS_MODIFIER_BACKBONE_STRETCHER,
     "BACKBONE_STRETCHER",
     ICON_MODIFIER,
     "Backbone Stretcher",
     ""},
    {LS_MODIFIER_BEZIER_CURVE, "BEZIER_CURVE", ICON_MODIFIER, "Bézier Curve", ""},
    {LS_MODIFIER_BLUEPRINT, "BLUEPRINT", ICON_MODIFIER, "Blueprint", ""},
    {LS_MODIFIER_GUIDING_LINES, "GUIDING_LINES", ICON_MODIFIER, "Guiding Lines", ""},
    {LS_MODIFIER_PERLIN_NOISE_1D, "PERLIN_NOISE_1D", ICON_MODIFIER, "Perlin Noise 1D", ""},
    {LS_MODIFIER_PERLIN_NOISE_2D, "PERLIN_NOISE_2D", ICON_MODIFIER, "Perlin Noise 2D", ""},
    {LS_MODIFIER_POLYGONIZATION, "POLYGONIZATION", ICON_MODIFIER, "Polygonization", ""},
    {LS_MODIFIER_SAMPLING, "SAMPLING", ICON_MODIFIER, "Sampling", ""},
    {LS_MODIFIER_SIMPLIFICATION, "SIMPLIFICATION", ICON_MODIFIER, "Simplification", ""},
    {LS_MODIFIER_SINUS_DISPLACEMENT,
     "SINUS_DISPLACEMENT",
     ICON_MODIFIER,
     "Sinus Displacement",
     ""},
    {LS_MODIFIER_SPATIAL_NOISE, "SPATIAL_NOISE", ICON_MODIFIER, "Spatial Noise", ""},
    {LS_MODIFIER_TIP_REMOVER, "TIP_REMOVER", ICON_MODIFIER, "Tip Remover", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

}  // namespace blinder

#ifdef BLR_RUNTIME

#  include <fmt/format.h>

#  include "BLD_string.hh"
#  include "BLD_string_utf8.hh"
#  include "BLD_string_utils.hh"

#  include "BLK_context.hh"
#  include "BLK_linestyle.h"
#  include "BLK_texture.h"

#  include "DEG_depsgraph.hh"

#  include "ED_node.hh"

#  include "BLR_access.hh"

namespace blinder {

static StructRNA *rna_LineStyle_color_modifier_refine(PointerRNA *ptr)
{
  LineStyleModifier *m = static_cast<LineStyleModifier *>(ptr->data);

  switch (m->type) {
    case LS_MODIFIER_ALONG_STROKE:
      return BLR_LineStyleColorModifier_AlongStroke;
    case LS_MODIFIER_DISTANCE_FROM_CAMERA:
      return BLR_LineStyleColorModifier_DistanceFromCamera;
    case LS_MODIFIER_DISTANCE_FROM_OBJECT:
      return BLR_LineStyleColorModifier_DistanceFromObject;
    case LS_MODIFIER_MATERIAL:
      return BLR_LineStyleColorModifier_Material;
    case LS_MODIFIER_TANGENT:
      return BLR_LineStyleColorModifier_Tangent;
    case LS_MODIFIER_NOISE:
      return BLR_LineStyleColorModifier_Noise;
    case LS_MODIFIER_CREASE_ANGLE:
      return BLR_LineStyleColorModifier_CreaseAngle;
    case LS_MODIFIER_CURVATURE_3D:
      return BLR_LineStyleColorModifier_Curvature_3D;
    default:
      return BLR_LineStyleColorModifier;
  }
}

static StructRNA *rna_LineStyle_alpha_modifier_refine(PointerRNA *ptr)
{
  LineStyleModifier *m = static_cast<LineStyleModifier *>(ptr->data);

  switch (m->type) {
    case LS_MODIFIER_ALONG_STROKE:
      return BLR_LineStyleAlphaModifier_AlongStroke;
    case LS_MODIFIER_DISTANCE_FROM_CAMERA:
      return BLR_LineStyleAlphaModifier_DistanceFromCamera;
    case LS_MODIFIER_DISTANCE_FROM_OBJECT:
      return BLR_LineStyleAlphaModifier_DistanceFromObject;
    case LS_MODIFIER_MATERIAL:
      return BLR_LineStyleAlphaModifier_Material;
    case LS_MODIFIER_TANGENT:
      return BLR_LineStyleAlphaModifier_Tangent;
    case LS_MODIFIER_NOISE:
      return BLR_LineStyleAlphaModifier_Noise;
    case LS_MODIFIER_CREASE_ANGLE:
      return BLR_LineStyleAlphaModifier_CreaseAngle;
    case LS_MODIFIER_CURVATURE_3D:
      return BLR_LineStyleAlphaModifier_Curvature_3D;
    default:
      return BLR_LineStyleAlphaModifier;
  }
}

static StructRNA *rna_LineStyle_thickness_modifier_refine(PointerRNA *ptr)
{
  LineStyleModifier *m = static_cast<LineStyleModifier *>(ptr->data);

  switch (m->type) {
    case LS_MODIFIER_ALONG_STROKE:
      return BLR_LineStyleThicknessModifier_AlongStroke;
    case LS_MODIFIER_DISTANCE_FROM_CAMERA:
      return BLR_LineStyleThicknessModifier_DistanceFromCamera;
    case LS_MODIFIER_DISTANCE_FROM_OBJECT:
      return BLR_LineStyleThicknessModifier_DistanceFromObject;
    case LS_MODIFIER_MATERIAL:
      return BLR_LineStyleThicknessModifier_Material;
    case LS_MODIFIER_CALLIGRAPHY:
      return BLR_LineStyleThicknessModifier_Calligraphy;
    case LS_MODIFIER_TANGENT:
      return BLR_LineStyleThicknessModifier_Tangent;
    case LS_MODIFIER_NOISE:
      return BLR_LineStyleThicknessModifier_Noise;
    case LS_MODIFIER_CREASE_ANGLE:
      return BLR_LineStyleThicknessModifier_CreaseAngle;
    case LS_MODIFIER_CURVATURE_3D:
      return BLR_LineStyleThicknessModifier_Curvature_3D;
    default:
      return BLR_LineStyleThicknessModifier;
  }
}

static StructRNA *rna_LineStyle_geometry_modifier_refine(PointerRNA *ptr)
{
  LineStyleModifier *m = static_cast<LineStyleModifier *>(ptr->data);

  switch (m->type) {
    case LS_MODIFIER_SAMPLING:
      return BLR_LineStyleGeometryModifier_Sampling;
    case LS_MODIFIER_BEZIER_CURVE:
      return BLR_LineStyleGeometryModifier_BezierCurve;
    case LS_MODIFIER_SINUS_DISPLACEMENT:
      return BLR_LineStyleGeometryModifier_SinusDisplacement;
    case LS_MODIFIER_SPATIAL_NOISE:
      return BLR_LineStyleGeometryModifier_SpatialNoise;
    case LS_MODIFIER_PERLIN_NOISE_1D:
      return BLR_LineStyleGeometryModifier_PerlinNoise1D;
    case LS_MODIFIER_PERLIN_NOISE_2D:
      return BLR_LineStyleGeometryModifier_PerlinNoise2D;
    case LS_MODIFIER_BACKBONE_STRETCHER:
      return BLR_LineStyleGeometryModifier_BackboneStretcher;
    case LS_MODIFIER_TIP_REMOVER:
      return BLR_LineStyleGeometryModifier_TipRemover;
    case LS_MODIFIER_POLYGONIZATION:
      return BLR_LineStyleGeometryModifier_Polygonalization;
    case LS_MODIFIER_GUIDING_LINES:
      return BLR_LineStyleGeometryModifier_GuidingLines;
    case LS_MODIFIER_BLUEPRINT:
      return BLR_LineStyleGeometryModifier_Blueprint;
    case LS_MODIFIER_2D_OFFSET:
      return BLR_LineStyleGeometryModifier_2DOffset;
    case LS_MODIFIER_2D_TRANSFORM:
      return BLR_LineStyleGeometryModifier_2DTransform;
    case LS_MODIFIER_SIMPLIFICATION:
      return BLR_LineStyleGeometryModifier_Simplification;
    default:
      return BLR_LineStyleGeometryModifier;
  }
}

static std::optional<std::string> rna_LineStyle_color_modifier_path(const PointerRNA *ptr)
{
  const LineStyleModifier *m = static_cast<LineStyleModifier *>(ptr->data);
  char name_esc[sizeof(m->name) * 2];
  BLD_str_escape(name_esc, m->name, sizeof(name_esc));
  return fmt::format("color_modifiers[\"{}\"]", name_esc);
}

static std::optional<std::string> rna_LineStyle_alpha_modifier_path(const PointerRNA *ptr)
{
  const LineStyleModifier *m = static_cast<LineStyleModifier *>(ptr->data);
  char name_esc[sizeof(m->name) * 2];
  BLD_str_escape(name_esc, m->name, sizeof(name_esc));
  return fmt::format("alpha_modifiers[\"{}\"]", name_esc);
}

static std::optional<std::string> rna_LineStyle_thickness_modifier_path(const PointerRNA *ptr)
{
  const LineStyleModifier *m = static_cast<LineStyleModifier *>(ptr->data);
  char name_esc[sizeof(m->name) * 2];
  BLD_str_escape(name_esc, m->name, sizeof(name_esc));
  return fmt::format("thickness_modifiers[\"{}\"]", name_esc);
}

static std::optional<std::string> rna_LineStyle_geometry_modifier_path(const PointerRNA *ptr)
{
  const LineStyleModifier *m = static_cast<LineStyleModifier *>(ptr->data);
  char name_esc[sizeof(m->name) * 2];
  BLD_str_escape(name_esc, m->name, sizeof(name_esc));
  return fmt::format("geometry_modifiers[\"{}\"]", name_esc);
}

static void rna_LineStyleColorModifier_name_set(PointerRNA *ptr, const char *value)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(ptr->owner_id);
  LineStyleModifier *m = static_cast<LineStyleModifier *>(ptr->data);

  STRNCPY_UTF8(m->name, value);
  BLD_uniquename(&linestyle->color_modifiers,
                 m,
                 "ColorModifier",
                 '.',
                 offsetof(LineStyleModifier, name),
                 sizeof(m->name));
}

static void rna_LineStyleAlphaModifier_name_set(PointerRNA *ptr, const char *value)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(ptr->owner_id);
  LineStyleModifier *m = static_cast<LineStyleModifier *>(ptr->data);

  STRNCPY_UTF8(m->name, value);
  BLD_uniquename(&linestyle->alpha_modifiers,
                 m,
                 "AlphaModifier",
                 '.',
                 offsetof(LineStyleModifier, name),
                 sizeof(m->name));
}

static void rna_LineStyleThicknessModifier_name_set(PointerRNA *ptr, const char *value)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(ptr->owner_id);
  LineStyleModifier *m = static_cast<LineStyleModifier *>(ptr->data);

  STRNCPY_UTF8(m->name, value);
  BLD_uniquename(&linestyle->thickness_modifiers,
                 m,
                 "ThicknessModifier",
                 '.',
                 offsetof(LineStyleModifier, name),
                 sizeof(m->name));
}

static void rna_LineStyleGeometryModifier_name_set(PointerRNA *ptr, const char *value)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(ptr->owner_id);
  LineStyleModifier *m = static_cast<LineStyleModifier *>(ptr->data);

  STRNCPY_UTF8(m->name, value);
  BLD_uniquename(&linestyle->geometry_modifiers,
                 m,
                 "GeometryModifier",
                 '.',
                 offsetof(LineStyleModifier, name),
                 sizeof(m->name));
}

static void rna_LineStyle_mtex_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(ptr->owner_id);
  rna_iterator_array_begin(
      iter, ptr, static_cast<void *>(linestyle->mtex), sizeof(MTex *), MAX_MTEX, 0, nullptr);
}

static PointerRNA rna_LineStyle_active_texture_get(PointerRNA *ptr)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(ptr->owner_id);
  Tex *tex;

  tex = give_current_linestyle_texture(linestyle);
  return BLR_id_pointer_create(reinterpret_cast<ID *>(tex));
}

static void rna_LineStyle_active_texture_set(PointerRNA *ptr,
                                             PointerRNA value,
                                             ReportList * /*reports*/)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(ptr->owner_id);

  set_current_linestyle_texture(linestyle, static_cast<Tex *>(value.data));
}

static void rna_LineStyle_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  FreestyleLineStyle *linestyle = id_cast<FreestyleLineStyle *>(ptr->owner_id);

  DEG_id_tag_update(&linestyle->id, 0);
  WM_main_add_notifier(NC_LINESTYLE, linestyle);
}

static void rna_LineStyle_use_nodes_update(bContext *C, PointerRNA *ptr)
{
  FreestyleLineStyle *linestyle = static_cast<FreestyleLineStyle *>(ptr->data);

  if (linestyle->use_nodes && linestyle->nodetree == nullptr) {
    BLK_linestyle_default_shader(C, linestyle);
  }

  rna_LineStyle_update(CTX_data_main(C), CTX_data_scene(C), ptr);
}

static LineStyleModifier *rna_LineStyle_color_modifier_add(FreestyleLineStyle *linestyle,
                                                           ReportList *reports,
                                                           const char *name,
                                                           int type)
{
  LineStyleModifier *modifier = BLK_linestyle_color_modifier_add(
      linestyle, name, eLineStyleModifier_Type(type));

  if (!modifier) {
    BLK_report(reports, RPT_ERROR, "Failed to add the color modifier");
    return nullptr;
  }

  DEG_id_tag_update(&linestyle->id, 0);
  WM_main_add_notifier(NC_LINESTYLE, linestyle);

  return modifier;
}

static void rna_LineStyle_color_modifier_remove(FreestyleLineStyle *linestyle,
                                                ReportList *reports,
                                                PointerRNA *modifier_ptr)
{
  LineStyleModifier *modifier = static_cast<LineStyleModifier *>(modifier_ptr->data);

  if (BLK_linestyle_color_modifier_remove(linestyle, modifier) == -1) {
    BLK_reportf(reports, RPT_ERROR, "Color modifier '%s' could not be removed", modifier->name);
    return;
  }

  modifier_ptr->invalidate();

  DEG_id_tag_update(&linestyle->id, 0);
  WM_main_add_notifier(NC_LINESTYLE, linestyle);
}

static LineStyleModifier *rna_LineStyle_alpha_modifier_add(FreestyleLineStyle *linestyle,
                                                           ReportList *reports,
                                                           const char *name,
                                                           int type)
{
  LineStyleModifier *modifier = BLK_linestyle_alpha_modifier_add(
      linestyle, name, eLineStyleModifier_Type(type));

  if (!modifier) {
    BLK_report(reports, RPT_ERROR, "Failed to add the alpha modifier");
    return nullptr;
  }

  DEG_id_tag_update(&linestyle->id, 0);
  WM_main_add_notifier(NC_LINESTYLE, linestyle);

  return modifier;
}

static void rna_LineStyle_alpha_modifier_remove(FreestyleLineStyle *linestyle,
                                                ReportList *reports,
                                                PointerRNA *modifier_ptr)
{
  LineStyleModifier *modifier = static_cast<LineStyleModifier *>(modifier_ptr->data);

  if (BLK_linestyle_alpha_modifier_remove(linestyle, modifier) == -1) {
    BLK_reportf(reports, RPT_ERROR, "Alpha modifier '%s' could not be removed", modifier->name);
    return;
  }

  modifier_ptr->invalidate();

  DEG_id_tag_update(&linestyle->id, 0);
  WM_main_add_notifier(NC_LINESTYLE, linestyle);
}

static LineStyleModifier *rna_LineStyle_thickness_modifier_add(FreestyleLineStyle *linestyle,
                                                               ReportList *reports,
                                                               const char *name,
                                                               int type)
{
  LineStyleModifier *modifier = BLK_linestyle_thickness_modifier_add(
      linestyle, name, eLineStyleModifier_Type(type));

  if (!modifier) {
    BLK_report(reports, RPT_ERROR, "Failed to add the thickness modifier");
    return nullptr;
  }

  DEG_id_tag_update(&linestyle->id, 0);
  WM_main_add_notifier(NC_LINESTYLE, linestyle);

  return modifier;
}

static void rna_LineStyle_thickness_modifier_remove(FreestyleLineStyle *linestyle,
                                                    ReportList *reports,
                                                    PointerRNA *modifier_ptr)
{
  LineStyleModifier *modifier = static_cast<LineStyleModifier *>(modifier_ptr->data);

  if (BLK_linestyle_thickness_modifier_remove(linestyle, modifier) == -1) {
    BLK_reportf(
        reports, RPT_ERROR, "Thickness modifier '%s' could not be removed", modifier->name);
    return;
  }

  modifier_ptr->invalidate();

  DEG_id_tag_update(&linestyle->id, 0);
  WM_main_add_notifier(NC_LINESTYLE, linestyle);
}

static LineStyleModifier *rna_LineStyle_geometry_modifier_add(FreestyleLineStyle *linestyle,
                                                              ReportList *reports,
                                                              const char *name,
                                                              int type)
{
  LineStyleModifier *modifier = BLK_linestyle_geometry_modifier_add(
      linestyle, name, eLineStyleModifier_Type(type));

  if (!modifier) {
    BLK_report(reports, RPT_ERROR, "Failed to add the geometry modifier");
    return nullptr;
  }

  DEG_id_tag_update(&linestyle->id, 0);
  WM_main_add_notifier(NC_LINESTYLE, linestyle);

  return modifier;
}

static void rna_LineStyle_geometry_modifier_remove(FreestyleLineStyle *linestyle,
                                                   ReportList *reports,
                                                   PointerRNA *modifier_ptr)
{
  LineStyleModifier *modifier = static_cast<LineStyleModifier *>(modifier_ptr->data);

  if (BLK_linestyle_geometry_modifier_remove(linestyle, modifier) == -1) {
    BLK_reportf(reports, RPT_ERROR, "Geometry modifier '%s' could not be removed", modifier->name);
    return;
  }

  modifier_ptr->invalidate();

  DEG_id_tag_update(&linestyle->id, 0);
  WM_main_add_notifier(NC_LINESTYLE, linestyle);
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_linestyle_mtex(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem texco_items[] = {
      {TEXCO_WINDOW, "WINDOW", 0, "Window", "Use screen coordinates as texture coordinates"},
      {TEXCO_GLOB, "GLOBAL", 0, "Global", "Use global coordinates for the texture coordinates"},
      {TEXCO_STROKE,
       "ALONG_STROKE",
       0,
       "Along stroke",
       "Use stroke length for texture coordinates"},
      {TEXCO_ORCO,
       "ORCO",
       0,
       "Generated",
       "Use the original undeformed coordinates of the object"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem prop_mapping_items[] = {
      {MTEX_FLAT, "FLAT", 0, "Flat", "Map X and Y coordinates directly"},
      {MTEX_CUBE, "CUBE", 0, "Cube", "Map using the normal vector"},
      {MTEX_TUBE, "TUBE", 0, "Tube", "Map with Z as central axis"},
      {MTEX_SPHERE, "SPHERE", 0, "Sphere", "Map with Z as central axis"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem prop_x_mapping_items[] = {
      {0, "NONE", 0, "None", ""},
      {1, "X", 0, "X", ""},
      {2, "Y", 0, "Y", ""},
      {3, "Z", 0, "Z", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem prop_y_mapping_items[] = {
      {0, "NONE", 0, "None", ""},
      {1, "X", 0, "X", ""},
      {2, "Y", 0, "Y", ""},
      {3, "Z", 0, "Z", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem prop_z_mapping_items[] = {
      {0, "NONE", 0, "None", ""},
      {1, "X", 0, "X", ""},
      {2, "Y", 0, "Y", ""},
      {3, "Z", 0, "Z", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "LineStyleTextureSlot", "TextureSlot");
  BLR_def_struct_sdna(srna, "MTex");
  BLR_def_struct_ui_text(
      srna, "LineStyle Texture Slot", "Texture slot for textures in a LineStyle data-block");

  prop = BLR_def_property(srna, "mapping_x", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "projx");
  BLR_def_property_enum_items(prop, prop_x_mapping_items);
  BLR_def_property_ui_text(prop, "X Mapping", "");
  BLR_def_property_update(prop, 0, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "mapping_y", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "projy");
  BLR_def_property_enum_items(prop, prop_y_mapping_items);
  BLR_def_property_ui_text(prop, "Y Mapping", "");
  BLR_def_property_update(prop, 0, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "mapping_z", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "projz");
  BLR_def_property_enum_items(prop, prop_z_mapping_items);
  BLR_def_property_ui_text(prop, "Z Mapping", "");
  BLR_def_property_update(prop, 0, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "mapping", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, prop_mapping_items);
  BLR_def_property_ui_text(prop, "Mapping", "");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_IMAGE);
  BLR_def_property_update(prop, 0, "rna_LineStyle_update");

  /* map to */
  prop = BLR_def_property(srna, "use_map_color_diffuse", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mapto", MAP_COL);
  BLR_def_property_ui_text(prop, "Diffuse Color", "The texture affects basic color of the stroke");
  BLR_def_property_update(prop, 0, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_map_alpha", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mapto", MAP_ALPHA);
  BLR_def_property_ui_text(prop, "Alpha", "The texture affects the alpha value");
  BLR_def_property_update(prop, 0, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "texture_coords", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "texco");
  BLR_def_property_enum_items(prop, texco_items);
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_TEXTURE);
  BLR_def_property_ui_text(prop,
                           "Texture Coordinates",
                           "Texture coordinates used to map the texture onto the background");
  BLR_def_property_update(prop, 0, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "alpha_factor", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "alphafac");
  BLR_def_property_ui_range(prop, -1, 1, 10, 3);
  BLR_def_property_ui_text(prop, "Alpha Factor", "Amount texture affects alpha");
  BLR_def_property_update(prop, 0, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "diffuse_color_factor", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "colfac");
  BLR_def_property_ui_range(prop, 0, 1, 10, 3);
  BLR_def_property_ui_text(prop, "Diffuse Color Factor", "Amount texture affects diffuse color");
  BLR_def_property_update(prop, 0, "rna_LineStyle_update");
}

static void rna_def_modifier_type_common(StructRNA *srna,
                                         const EnumPropertyItem *modifier_type_items,
                                         const bool blend,
                                         const bool color)
{
  PropertyRNA *prop;

  /* TODO: Check this is not already defined somewhere else, e.g. in nodes... */
  static const EnumPropertyItem value_blend_items[] = {
      {LS_VALUE_BLEND, "MIX", 0, "Mix", ""},
      {LS_VALUE_ADD, "ADD", 0, "Add", ""},
      {LS_VALUE_SUB, "SUBTRACT", 0, "Subtract", ""},
      {LS_VALUE_MULT, "MULTIPLY", 0, "Multiply", ""},
      {LS_VALUE_DIV, "DIVIDE", 0, "Divide", ""},
      {LS_VALUE_DIFF, "DIFFERENCE", 0, "Difference", ""},
      {LS_VALUE_MIN, "MINIMUM", 0, "Minimum", ""},
      {LS_VALUE_MAX, "MAXIMUM", 0, "Maximum", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "modifier.type");
  BLR_def_property_enum_items(prop, modifier_type_items);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Modifier Type", "Type of the modifier");

  if (blend) {
    prop = BLR_def_property(srna, "blend", PROP_ENUM, PROP_NONE);
    BLR_def_property_enum_sdna(prop, nullptr, "modifier.blend");
    BLR_def_property_enum_items(prop, (color) ? rna_enum_ramp_blend_items : value_blend_items);
    BLR_def_property_ui_text(
        prop, "Blend", "Specify how the modifier value is blended into the base value");
    BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

    prop = BLR_def_property(srna, "influence", PROP_FLOAT, PROP_FACTOR);
    BLR_def_property_float_sdna(prop, nullptr, "modifier.influence");
    BLR_def_property_range(prop, 0.0f, 1.0f);
    BLR_def_property_ui_text(
        prop, "Influence", "Influence factor by which the modifier changes the property");
    BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");
  }

  prop = BLR_def_property(srna, "use", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "modifier.flags", LS_MODIFIER_ENABLED);
  BLR_def_property_ui_text(prop, "Use", "Enable or disable this modifier during stroke rendering");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "expanded", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "modifier.flags", LS_MODIFIER_EXPANDED);
  BLR_def_property_ui_text(prop, "Expanded", "True if the modifier tab is expanded");
}

static void rna_def_color_modifier(StructRNA *srna)
{
  rna_def_modifier_type_common(srna, rna_enum_linestyle_color_modifier_type_items, true, true);
}

static void rna_def_alpha_modifier(StructRNA *srna)
{
  rna_def_modifier_type_common(srna, rna_enum_linestyle_alpha_modifier_type_items, true, false);
}

static void rna_def_thickness_modifier(StructRNA *srna)
{
  rna_def_modifier_type_common(
      srna, rna_enum_linestyle_thickness_modifier_type_items, true, false);
}

static void rna_def_geometry_modifier(StructRNA *srna)
{
  rna_def_modifier_type_common(
      srna, rna_enum_linestyle_geometry_modifier_type_items, false, false);
}

static void rna_def_modifier_color_ramp_common(StructRNA *srna, int range)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "color_ramp", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "color_ramp");
  BLR_def_property_struct_type(prop, "ColorRamp");
  BLR_def_property_ui_text(prop, "Color Ramp", "Color ramp used to change line color");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  if (range) {
    prop = BLR_def_property(srna, "range_min", PROP_FLOAT, PROP_DISTANCE);
    BLR_def_property_float_sdna(prop, nullptr, "range_min");
    BLR_def_property_ui_text(
        prop, "Range Min", "Lower bound of the input range the mapping is applied");
    BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

    prop = BLR_def_property(srna, "range_max", PROP_FLOAT, PROP_DISTANCE);
    BLR_def_property_float_sdna(prop, nullptr, "range_max");
    BLR_def_property_ui_text(
        prop, "Range Max", "Upper bound of the input range the mapping is applied");
    BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");
  }
}

static void rna_def_modifier_curve_common(StructRNA *srna, bool range, bool value)
{
  PropertyRNA *prop;

  static const EnumPropertyItem mapping_items[] = {
      {0, "LINEAR", 0, "Linear", "Use linear mapping"},
      {LS_MODIFIER_USE_CURVE, "CURVE", 0, "Curve", "Use curve mapping"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "mapping", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flags");
  BLR_def_property_enum_items(prop, mapping_items);
  BLR_def_property_ui_text(prop, "Mapping", "Select the mapping type");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "invert", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flags", LS_MODIFIER_INVERT);
  BLR_def_property_ui_text(prop, "Invert", "Invert the fade-out direction of the linear mapping");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "curve", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "curve");
  BLR_def_property_struct_type(prop, "CurveMapping");
  BLR_def_property_ui_text(prop, "Curve", "Curve used for the curve mapping");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  if (range) {
    prop = BLR_def_property(srna, "range_min", PROP_FLOAT, PROP_DISTANCE);
    BLR_def_property_float_sdna(prop, nullptr, "range_min");
    BLR_def_property_ui_text(
        prop, "Range Min", "Lower bound of the input range the mapping is applied");
    BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

    prop = BLR_def_property(srna, "range_max", PROP_FLOAT, PROP_DISTANCE);
    BLR_def_property_float_sdna(prop, nullptr, "range_max");
    BLR_def_property_ui_text(
        prop, "Range Max", "Upper bound of the input range the mapping is applied");
    BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");
  }

  if (value) {
    prop = BLR_def_property(srna, "value_min", PROP_FLOAT, PROP_NONE);
    BLR_def_property_float_sdna(prop, nullptr, "value_min");
    BLR_def_property_ui_text(prop, "Value Min", "Minimum output value of the mapping");
    BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

    prop = BLR_def_property(srna, "value_max", PROP_FLOAT, PROP_NONE);
    BLR_def_property_float_sdna(prop, nullptr, "value_max");
    BLR_def_property_ui_text(prop, "Value Max", "Maximum output value of the mapping");
    BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");
  }
}

static void rna_def_modifier_material_common(StructRNA *srna)
{
  PropertyRNA *prop;

  static const EnumPropertyItem mat_attr_items[] = {
      {LS_MODIFIER_MATERIAL_LINE, "LINE", 0, "Line Color", ""},
      {LS_MODIFIER_MATERIAL_LINE_R, "LINE_R", 0, "Line Color Red", ""},
      {LS_MODIFIER_MATERIAL_LINE_G, "LINE_G", 0, "Line Color Green", ""},
      {LS_MODIFIER_MATERIAL_LINE_B, "LINE_B", 0, "Line Color Blue", ""},
      {LS_MODIFIER_MATERIAL_LINE_A, "LINE_A", 0, "Line Color Alpha", ""},
      {LS_MODIFIER_MATERIAL_DIFF, "DIFF", 0, "Diffuse Color", ""},
      {LS_MODIFIER_MATERIAL_DIFF_R, "DIFF_R", 0, "Diffuse Color Red", ""},
      {LS_MODIFIER_MATERIAL_DIFF_G, "DIFF_G", 0, "Diffuse Color Green", ""},
      {LS_MODIFIER_MATERIAL_DIFF_B, "DIFF_B", 0, "Diffuse Color Blue", ""},
      {LS_MODIFIER_MATERIAL_SPEC, "SPEC", 0, "Specular Color", ""},
      {LS_MODIFIER_MATERIAL_SPEC_R, "SPEC_R", 0, "Specular Color Red", ""},
      {LS_MODIFIER_MATERIAL_SPEC_G, "SPEC_G", 0, "Specular Color Green", ""},
      {LS_MODIFIER_MATERIAL_SPEC_B, "SPEC_B", 0, "Specular Color Blue", ""},
      {LS_MODIFIER_MATERIAL_SPEC_HARD, "SPEC_HARD", 0, "Specular Hardness", ""},
      {LS_MODIFIER_MATERIAL_ALPHA, "ALPHA", 0, "Alpha Transparency", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "material_attribute", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "mat_attr");
  BLR_def_property_enum_items(prop, mat_attr_items);
  BLR_def_property_ui_text(prop, "Material Attribute", "Specify which material attribute is used");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");
}

static void rna_def_linestyle_modifiers(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem blueprint_shape_items[] = {
      {LS_MODIFIER_BLUEPRINT_CIRCLES,
       "CIRCLES",
       0,
       "Circles",
       "Draw a blueprint using circular contour strokes"},
      {LS_MODIFIER_BLUEPRINT_ELLIPSES,
       "ELLIPSES",
       0,
       "Ellipses",
       "Draw a blueprint using elliptic contour strokes"},
      {LS_MODIFIER_BLUEPRINT_SQUARES,
       "SQUARES",
       0,
       "Squares",
       "Draw a blueprint using square contour strokes"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem transform_pivot_items[] = {
      {LS_MODIFIER_2D_TRANSFORM_PIVOT_CENTER, "CENTER", 0, "Stroke Center", ""},
      {LS_MODIFIER_2D_TRANSFORM_PIVOT_START, "START", 0, "Stroke Start", ""},
      {LS_MODIFIER_2D_TRANSFORM_PIVOT_END, "END", 0, "Stroke End", ""},
      {LS_MODIFIER_2D_TRANSFORM_PIVOT_PARAM, "PARAM", 0, "Stroke Point Parameter", ""},
      {LS_MODIFIER_2D_TRANSFORM_PIVOT_ABSOLUTE, "ABSOLUTE", 0, "Absolute 2D Point", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "LineStyleModifier", nullptr);
  BLR_def_struct_ui_text(srna, "Line Style Modifier", "Base type to define modifiers");

  /* line color modifiers */

  srna = BLR_def_struct(brna, "LineStyleColorModifier", "LineStyleModifier");
  BLR_def_struct_sdna(srna, "LineStyleModifier");
  BLR_def_struct_refine_func(srna, "rna_LineStyle_color_modifier_refine");
  BLR_def_struct_path_func(srna, "rna_LineStyle_color_modifier_path");
  BLR_def_struct_ui_text(
      srna, "Line Style Color Modifier", "Base type to define line color modifiers");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "name");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_LineStyleColorModifier_name_set");
  BLR_def_property_ui_text(prop, "Modifier Name", "Name of the modifier");
  BLR_def_property_update(prop, NC_LINESTYLE, nullptr);
  BLR_def_struct_name_property(srna, prop);

  srna = BLR_def_struct(brna, "LineStyleColorModifier_AlongStroke", "LineStyleColorModifier");
  BLR_def_struct_ui_text(srna, "Along Stroke", "Change line color along stroke");
  rna_def_color_modifier(srna);
  rna_def_modifier_color_ramp_common(srna, false);

  srna = BLR_def_struct(
      brna, "LineStyleColorModifier_DistanceFromCamera", "LineStyleColorModifier");
  BLR_def_struct_ui_text(
      srna, "Distance from Camera", "Change line color based on the distance from the camera");
  rna_def_color_modifier(srna);
  rna_def_modifier_color_ramp_common(srna, true);

  srna = BLR_def_struct(
      brna, "LineStyleColorModifier_DistanceFromObject", "LineStyleColorModifier");
  BLR_def_struct_ui_text(
      srna, "Distance from Object", "Change line color based on the distance from an object");
  rna_def_color_modifier(srna);
  rna_def_modifier_color_ramp_common(srna, true);

  prop = BLR_def_property(srna, "target", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "target");
  BLR_def_property_struct_type(prop, "Object");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Target", "Target object from which the distance is measured");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(brna, "LineStyleColorModifier_Material", "LineStyleColorModifier");
  BLR_def_struct_ui_text(srna, "Material", "Change line color based on a material attribute");
  rna_def_color_modifier(srna);
  rna_def_modifier_material_common(srna);
  rna_def_modifier_color_ramp_common(srna, false);

  prop = BLR_def_property(srna, "use_ramp", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flags", LS_MODIFIER_USE_RAMP);
  BLR_def_property_ui_text(prop, "Ramp", "Use color ramp to map the BW average into an RGB color");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(brna, "LineStyleColorModifier_Tangent", "LineStyleColorModifier");
  BLR_def_struct_ui_text(srna, "Tangent", "Change line color based on the direction of a stroke");
  rna_def_color_modifier(srna);
  rna_def_modifier_color_ramp_common(srna, false);

  srna = BLR_def_struct(brna, "LineStyleColorModifier_Noise", "LineStyleColorModifier");
  BLR_def_struct_ui_text(srna, "Noise", "Change line color based on random noise");
  rna_def_color_modifier(srna);
  rna_def_modifier_color_ramp_common(srna, false);

  prop = BLR_def_property(srna, "amplitude", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "amplitude");
  BLR_def_property_ui_text(prop, "Amplitude", "Amplitude of the noise");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "period", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "period");
  BLR_def_property_ui_text(prop, "Period", "Period of the noise");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "seed", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "seed");
  BLR_def_property_range(prop, 1, SHRT_MAX);
  BLR_def_property_ui_text(prop, "Seed", "Seed for the noise generation");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(brna, "LineStyleColorModifier_CreaseAngle", "LineStyleColorModifier");
  BLR_def_struct_ui_text(
      srna, "Crease Angle", "Change line color based on the underlying crease angle");
  rna_def_color_modifier(srna);
  rna_def_modifier_color_ramp_common(srna, false);

  prop = BLR_def_property(srna, "angle_min", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "min_angle");
  BLR_def_property_ui_text(prop, "Min Angle", "Minimum angle to modify thickness");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "angle_max", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "max_angle");
  BLR_def_property_ui_text(prop, "Max Angle", "Maximum angle to modify thickness");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(brna, "LineStyleColorModifier_Curvature_3D", "LineStyleColorModifier");
  BLR_def_struct_ui_text(
      srna, "Curvature 3D", "Change line color based on the radial curvature of 3D mesh surfaces");
  rna_def_color_modifier(srna);
  rna_def_modifier_color_ramp_common(srna, false);

  prop = BLR_def_property(srna, "curvature_min", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "min_curvature");
  BLR_def_property_ui_text(prop, "Min Curvature", "Minimum Curvature");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "curvature_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "max_curvature");
  BLR_def_property_ui_text(prop, "Max Curvature", "Maximum Curvature");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  /* alpha transparency modifiers */

  srna = BLR_def_struct(brna, "LineStyleAlphaModifier", "LineStyleModifier");
  BLR_def_struct_sdna(srna, "LineStyleModifier");
  BLR_def_struct_refine_func(srna, "rna_LineStyle_alpha_modifier_refine");
  BLR_def_struct_path_func(srna, "rna_LineStyle_alpha_modifier_path");
  BLR_def_struct_ui_text(
      srna, "Line Style Alpha Modifier", "Base type to define alpha transparency modifiers");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "name");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_LineStyleAlphaModifier_name_set");
  BLR_def_property_ui_text(prop, "Modifier Name", "Name of the modifier");
  BLR_def_property_update(prop, NC_LINESTYLE, nullptr);
  BLR_def_struct_name_property(srna, prop);

  srna = BLR_def_struct(brna, "LineStyleAlphaModifier_AlongStroke", "LineStyleAlphaModifier");
  BLR_def_struct_ui_text(srna, "Along Stroke", "Change alpha transparency along stroke");
  rna_def_alpha_modifier(srna);
  rna_def_modifier_curve_common(srna, false, false);

  srna = BLR_def_struct(
      brna, "LineStyleAlphaModifier_DistanceFromCamera", "LineStyleAlphaModifier");
  BLR_def_struct_ui_text(srna,
                         "Distance from Camera",
                         "Change alpha transparency based on the distance from the camera");
  rna_def_alpha_modifier(srna);
  rna_def_modifier_curve_common(srna, true, false);

  srna = BLR_def_struct(
      brna, "LineStyleAlphaModifier_DistanceFromObject", "LineStyleAlphaModifier");
  BLR_def_struct_ui_text(srna,
                         "Distance from Object",
                         "Change alpha transparency based on the distance from an object");
  rna_def_alpha_modifier(srna);
  rna_def_modifier_curve_common(srna, true, false);

  prop = BLR_def_property(srna, "target", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "target");
  BLR_def_property_struct_type(prop, "Object");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Target", "Target object from which the distance is measured");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(brna, "LineStyleAlphaModifier_Material", "LineStyleAlphaModifier");
  BLR_def_struct_ui_text(
      srna, "Material", "Change alpha transparency based on a material attribute");
  rna_def_alpha_modifier(srna);
  rna_def_modifier_material_common(srna);
  rna_def_modifier_curve_common(srna, false, false);

  srna = BLR_def_struct(brna, "LineStyleAlphaModifier_Tangent", "LineStyleAlphaModifier");
  BLR_def_struct_ui_text(
      srna, "Tangent", "Alpha transparency based on the direction of the stroke");
  rna_def_alpha_modifier(srna);
  rna_def_modifier_curve_common(srna, false, false);

  srna = BLR_def_struct(brna, "LineStyleAlphaModifier_Noise", "LineStyleAlphaModifier");
  BLR_def_struct_ui_text(srna, "Noise", "Alpha transparency based on random noise");
  rna_def_alpha_modifier(srna);
  rna_def_modifier_curve_common(srna, false, false);

  prop = BLR_def_property(srna, "amplitude", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "amplitude");
  BLR_def_property_ui_text(prop, "Amplitude", "Amplitude of the noise");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "period", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "period");
  BLR_def_property_ui_text(prop, "Period", "Period of the noise");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "seed", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "seed");
  BLR_def_property_range(prop, 1, SHRT_MAX);
  BLR_def_property_ui_text(prop, "Seed", "Seed for the noise generation");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(brna, "LineStyleAlphaModifier_CreaseAngle", "LineStyleAlphaModifier");
  BLR_def_struct_ui_text(
      srna, "Crease Angle", "Alpha transparency based on the angle between two adjacent faces");
  rna_def_alpha_modifier(srna);
  rna_def_modifier_curve_common(srna, false, false);

  prop = BLR_def_property(srna, "angle_min", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "min_angle");
  BLR_def_property_ui_text(prop, "Min Angle", "Minimum angle to modify thickness");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "angle_max", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "max_angle");
  BLR_def_property_ui_text(prop, "Max Angle", "Maximum angle to modify thickness");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(brna, "LineStyleAlphaModifier_Curvature_3D", "LineStyleAlphaModifier");
  BLR_def_struct_ui_text(srna,
                         "Curvature 3D",
                         "Alpha transparency based on the radial curvature of 3D mesh surfaces");
  rna_def_alpha_modifier(srna);
  rna_def_modifier_curve_common(srna, false, false);

  prop = BLR_def_property(srna, "curvature_min", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "min_curvature");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(prop, "Min Curvature", "Minimum Curvature");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "curvature_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "max_curvature");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(prop, "Max Curvature", "Maximum Curvature");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  /* line thickness modifiers */
  srna = BLR_def_struct(brna, "LineStyleThicknessModifier", "LineStyleModifier");
  BLR_def_struct_sdna(srna, "LineStyleModifier");
  BLR_def_struct_refine_func(srna, "rna_LineStyle_thickness_modifier_refine");
  BLR_def_struct_path_func(srna, "rna_LineStyle_thickness_modifier_path");
  BLR_def_struct_ui_text(
      srna, "Line Style Thickness Modifier", "Base type to define line thickness modifiers");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "name");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_LineStyleThicknessModifier_name_set");
  BLR_def_property_ui_text(prop, "Modifier Name", "Name of the modifier");
  BLR_def_property_update(prop, NC_LINESTYLE, nullptr);
  BLR_def_struct_name_property(srna, prop);

  srna = BLR_def_struct(brna, "LineStyleThicknessModifier_Tangent", "LineStyleThicknessModifier");
  BLR_def_struct_ui_text(srna, "Tangent", "Thickness based on the direction of the stroke");
  rna_def_thickness_modifier(srna);
  rna_def_modifier_curve_common(srna, false, false);

  prop = BLR_def_property(srna, "thickness_min", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "min_thickness");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(prop, "Min Thickness", "Minimum thickness");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "thickness_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "max_thickness");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(prop, "Max Thickness", "Maximum thickness");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(
      brna, "LineStyleThicknessModifier_AlongStroke", "LineStyleThicknessModifier");
  BLR_def_struct_ui_text(srna, "Along Stroke", "Change line thickness along stroke");
  rna_def_thickness_modifier(srna);
  rna_def_modifier_curve_common(srna, false, true);

  srna = BLR_def_struct(
      brna, "LineStyleThicknessModifier_DistanceFromCamera", "LineStyleThicknessModifier");
  BLR_def_struct_ui_text(
      srna, "Distance from Camera", "Change line thickness based on the distance from the camera");
  rna_def_thickness_modifier(srna);
  rna_def_modifier_curve_common(srna, true, true);

  srna = BLR_def_struct(
      brna, "LineStyleThicknessModifier_DistanceFromObject", "LineStyleThicknessModifier");
  BLR_def_struct_ui_text(
      srna, "Distance from Object", "Change line thickness based on the distance from an object");
  rna_def_thickness_modifier(srna);
  rna_def_modifier_curve_common(srna, true, true);

  prop = BLR_def_property(srna, "target", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "target");
  BLR_def_property_struct_type(prop, "Object");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Target", "Target object from which the distance is measured");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(brna, "LineStyleThicknessModifier_Material", "LineStyleThicknessModifier");
  BLR_def_struct_ui_text(srna, "Material", "Change line thickness based on a material attribute");
  rna_def_thickness_modifier(srna);
  rna_def_modifier_material_common(srna);
  rna_def_modifier_curve_common(srna, false, true);

  srna = BLR_def_struct(
      brna, "LineStyleThicknessModifier_Calligraphy", "LineStyleThicknessModifier");
  BLR_def_struct_ui_text(
      srna,
      "Calligraphy",
      "Change line thickness so that stroke looks like made with a calligraphic pen");
  rna_def_thickness_modifier(srna);

  prop = BLR_def_property(srna, "orientation", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "orientation");
  BLR_def_property_ui_text(prop, "Orientation", "Angle of the main direction");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "thickness_min", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "min_thickness");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(
      prop,
      "Min Thickness",
      "Minimum thickness in the direction perpendicular to the main direction");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "thickness_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "max_thickness");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(prop, "Max Thickness", "Maximum thickness in the main direction");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(brna, "LineStyleThicknessModifier_Noise", "LineStyleThicknessModifier");
  BLR_def_struct_ui_text(srna, "Noise", "Line thickness based on random noise");
  rna_def_thickness_modifier(srna);

  prop = BLR_def_property(srna, "amplitude", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "amplitude");
  BLR_def_property_ui_text(prop, "Amplitude", "Amplitude of the noise");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "period", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "period");
  BLR_def_property_ui_text(prop, "Period", "Period of the noise");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "seed", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "seed");
  BLR_def_property_range(prop, 1, SHRT_MAX);
  BLR_def_property_ui_text(prop, "Seed", "Seed for the noise generation");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_asymmetric", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flags", LS_THICKNESS_ASYMMETRIC);
  BLR_def_property_ui_text(prop, "Asymmetric", "Allow thickness to be assigned asymmetrically");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(
      brna, "LineStyleThicknessModifier_Curvature_3D", "LineStyleThicknessModifier");
  BLR_def_struct_ui_text(
      srna, "Curvature 3D", "Line thickness based on the radial curvature of 3D mesh surfaces");
  rna_def_thickness_modifier(srna);
  rna_def_modifier_curve_common(srna, false, false);

  prop = BLR_def_property(srna, "thickness_min", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "min_thickness");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(prop, "Min Thickness", "Minimum thickness");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "thickness_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "max_thickness");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(prop, "Max Thickness", "Maximum thickness");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "curvature_min", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "min_curvature");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(prop, "Min Curvature", "Minimum Curvature");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "curvature_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "max_curvature");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(prop, "Max Curvature", "Maximum Curvature");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(
      brna, "LineStyleThicknessModifier_CreaseAngle", "LineStyleThicknessModifier");
  BLR_def_struct_ui_text(
      srna, "Crease Angle", "Line thickness based on the angle between two adjacent faces");
  rna_def_thickness_modifier(srna);
  rna_def_modifier_curve_common(srna, false, false);

  prop = BLR_def_property(srna, "angle_min", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "min_angle");
  BLR_def_property_ui_text(prop, "Min Angle", "Minimum angle to modify thickness");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "angle_max", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "max_angle");
  BLR_def_property_ui_text(prop, "Max Angle", "Maximum angle to modify thickness");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "thickness_min", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "min_thickness");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(prop, "Min Thickness", "Minimum thickness");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "thickness_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "max_thickness");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(prop, "Max Thickness", "Maximum thickness");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  /* geometry modifiers */

  srna = BLR_def_struct(brna, "LineStyleGeometryModifier", "LineStyleModifier");
  BLR_def_struct_sdna(srna, "LineStyleModifier");
  BLR_def_struct_refine_func(srna, "rna_LineStyle_geometry_modifier_refine");
  BLR_def_struct_path_func(srna, "rna_LineStyle_geometry_modifier_path");
  BLR_def_struct_ui_text(
      srna, "Line Style Geometry Modifier", "Base type to define stroke geometry modifiers");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "name");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_LineStyleGeometryModifier_name_set");
  BLR_def_property_ui_text(prop, "Modifier Name", "Name of the modifier");
  BLR_def_property_update(prop, NC_LINESTYLE, nullptr);
  BLR_def_struct_name_property(srna, prop);

  srna = BLR_def_struct(brna, "LineStyleGeometryModifier_Sampling", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(
      srna,
      "Sampling",
      "Specify a new sampling value that determines the resolution of stroke polylines");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "sampling", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "sampling");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(
      prop, "Sampling", "New sampling value to be used for subsequent modifiers");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(
      brna, "LineStyleGeometryModifier_BezierCurve", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(srna,
                         "Bézier Curve",
                         "Replace stroke backbone geometry by a Bézier curve approximation of the "
                         "original backbone geometry");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "error", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "error");
  BLR_def_property_ui_text(prop,
                           "Error",
                           "Maximum distance allowed between the new Bézier curve and the "
                           "original backbone geometry");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_AMOUNT);
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(
      brna, "LineStyleGeometryModifier_SinusDisplacement", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(
      srna, "Sinus Displacement", "Add sinus displacement to stroke backbone geometry");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "wavelength", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_sdna(prop, nullptr, "wavelength");
  BLR_def_property_range(prop, 0.0001f, FLT_MAX);
  BLR_def_property_ui_text(prop, "Wavelength", "Wavelength of the sinus displacement");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "amplitude", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "amplitude");
  BLR_def_property_ui_text(prop, "Amplitude", "Amplitude of the sinus displacement");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "phase", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "phase");
  BLR_def_property_ui_text(prop, "Phase", "Phase of the sinus displacement");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(
      brna, "LineStyleGeometryModifier_SpatialNoise", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(srna, "Spatial Noise", "Add spatial noise to stroke backbone geometry");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "amplitude", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "amplitude");
  BLR_def_property_ui_text(prop, "Amplitude", "Amplitude of the spatial noise");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "scale");
  BLR_def_property_ui_text(prop, "Scale", "Scale of the spatial noise");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "octaves", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "octaves");
  BLR_def_property_ui_text(
      prop, "Octaves", "Number of octaves (i.e., the amount of detail of the spatial noise)");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "smooth", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flags", LS_MODIFIER_SPATIAL_NOISE_SMOOTH);
  BLR_def_property_ui_text(prop, "Smooth", "If true, the spatial noise is smooth");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_FREESTYLELINESTYLE);
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_pure_random", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flags", LS_MODIFIER_SPATIAL_NOISE_PURERANDOM);
  BLR_def_property_ui_text(
      prop, "Pure Random", "If true, the spatial noise does not show any coherence");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(
      brna, "LineStyleGeometryModifier_PerlinNoise1D", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(
      srna, "Perlin Noise 1D", "Add one-dimensional Perlin noise to stroke backbone geometry");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "frequency", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "frequency");
  BLR_def_property_ui_text(prop, "Frequency", "Frequency of the Perlin noise");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "amplitude", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "amplitude");
  BLR_def_property_ui_text(prop, "Amplitude", "Amplitude of the Perlin noise");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "octaves", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "octaves");
  BLR_def_property_ui_text(
      prop, "Octaves", "Number of octaves (i.e., the amount of detail of the Perlin noise)");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "angle", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "angle");
  BLR_def_property_ui_text(prop, "Angle", "Displacement direction");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "seed", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "seed");
  BLR_def_property_ui_text(
      prop,
      "Seed",
      "Seed for random number generation (if negative, time is used as a seed instead)");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(
      brna, "LineStyleGeometryModifier_PerlinNoise2D", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(
      srna, "Perlin Noise 2D", "Add two-dimensional Perlin noise to stroke backbone geometry");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "frequency", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "frequency");
  BLR_def_property_ui_text(prop, "Frequency", "Frequency of the Perlin noise");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "amplitude", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "amplitude");
  BLR_def_property_ui_text(prop, "Amplitude", "Amplitude of the Perlin noise");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "octaves", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "octaves");
  BLR_def_property_ui_text(
      prop, "Octaves", "Number of octaves (i.e., the amount of detail of the Perlin noise)");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "angle", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "angle");
  BLR_def_property_ui_text(prop, "Angle", "Displacement direction");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "seed", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "seed");
  BLR_def_property_ui_text(
      prop,
      "Seed",
      "Seed for random number generation (if negative, time is used as a seed instead)");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(
      brna, "LineStyleGeometryModifier_BackboneStretcher", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(
      srna, "Backbone Stretcher", "Stretch the beginning and the end of stroke backbone");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "backbone_length", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "backbone_length");
  BLR_def_property_ui_text(prop, "Backbone Length", "Amount of backbone stretching");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(brna, "LineStyleGeometryModifier_TipRemover", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(
      srna,
      "Tip Remover",
      "Remove a piece of stroke at the beginning and the end of stroke backbone");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "tip_length", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "tip_length");
  BLR_def_property_ui_text(prop, "Tip Length", "Length of tips to be removed");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(
      brna, "LineStyleGeometryModifier_Polygonalization", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(
      srna, "Polygonalization", "Modify the stroke geometry so that it looks more 'polygonal'");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "error", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "error");
  BLR_def_property_ui_text(
      prop,
      "Error",
      "Maximum distance between the original stroke and its polygonal approximation");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_AMOUNT);
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(
      brna, "LineStyleGeometryModifier_GuidingLines", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(
      srna,
      "Guiding Lines",
      "Modify the stroke geometry so that it corresponds to its main direction line");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "offset", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "offset");
  BLR_def_property_ui_text(
      prop, "Offset", "Displacement that is applied to the main direction line along its normal");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(brna, "LineStyleGeometryModifier_Blueprint", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(
      srna,
      "Blueprint",
      "Produce a blueprint using circular, elliptic, and square contour strokes");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "shape", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flags");
  BLR_def_property_enum_items(prop, blueprint_shape_items);
  BLR_def_property_ui_text(prop, "Shape", "Select the shape of blueprint contour strokes");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "rounds", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "rounds");
  BLR_def_property_range(prop, 1, 1000);
  BLR_def_property_ui_text(prop, "Rounds", "Number of rounds in contour strokes");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "backbone_length", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "backbone_length");
  BLR_def_property_ui_text(prop, "Backbone Length", "Amount of backbone stretching");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "random_radius", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "random_radius");
  BLR_def_property_ui_text(prop, "Random Radius", "Randomness of the radius");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "random_center", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "random_center");
  BLR_def_property_ui_text(prop, "Random Center", "Randomness of the center");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "random_backbone", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "random_backbone");
  BLR_def_property_ui_text(prop, "Random Backbone", "Randomness of the backbone stretching");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(brna, "LineStyleGeometryModifier_2DOffset", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(
      srna, "2D Offset", "Add two-dimensional offsets to stroke backbone geometry");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "start", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "start");
  BLR_def_property_ui_text(
      prop, "Start", "Displacement that is applied from the beginning of the stroke");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "end", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "end");
  BLR_def_property_ui_text(prop, "End", "Displacement that is applied from the end of the stroke");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "x", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "x");
  BLR_def_property_ui_text(
      prop, "X", "Displacement that is applied to the X coordinates of stroke vertices");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "y", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "y");
  BLR_def_property_ui_text(
      prop, "Y", "Displacement that is applied to the Y coordinates of stroke vertices");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(
      brna, "LineStyleGeometryModifier_2DTransform", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(srna,
                         "2D Transform",
                         "Apply two-dimensional scaling and rotation to stroke backbone geometry");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "pivot", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "pivot");
  BLR_def_property_enum_items(prop, transform_pivot_items);
  BLR_def_property_ui_text(prop, "Pivot", "Pivot of scaling and rotation operations");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "scale_x", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "scale_x");
  BLR_def_property_flag(prop, PROP_PROPORTIONAL);
  BLR_def_property_ui_text(prop, "Scale X", "Scaling factor that is applied along the X axis");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "scale_y", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "scale_y");
  BLR_def_property_flag(prop, PROP_PROPORTIONAL);
  BLR_def_property_ui_text(prop, "Scale Y", "Scaling factor that is applied along the Y axis");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "angle", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "angle");
  BLR_def_property_ui_text(prop, "Rotation Angle", "Rotation angle");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "pivot_u", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "pivot_u");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop,
                           "Stroke Point Parameter",
                           "Pivot in terms of the stroke point parameter u (0 <= u <= 1)");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "pivot_x", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "pivot_x");
  BLR_def_property_ui_text(prop, "Pivot X", "2D X coordinate of the absolute pivot");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "pivot_y", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "pivot_y");
  BLR_def_property_ui_text(prop, "Pivot Y", "2D Y coordinate of the absolute pivot");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  srna = BLR_def_struct(
      brna, "LineStyleGeometryModifier_Simplification", "LineStyleGeometryModifier");
  BLR_def_struct_ui_text(srna, "Simplification", "Simplify the stroke set");
  rna_def_geometry_modifier(srna);

  prop = BLR_def_property(srna, "tolerance", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "tolerance");
  BLR_def_property_ui_text(prop, "Tolerance", "Distance below which segments will be merged");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");
}

static void rna_def_freestyle_color_modifiers(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "LineStyleColorModifiers");
  srna = BLR_def_struct(brna, "LineStyleColorModifiers", nullptr);
  BLR_def_struct_sdna(srna, "FreestyleLineStyle");
  BLR_def_struct_ui_text(srna, "Color Modifiers", "Color modifiers for changing line colors");

  func = BLR_def_function(srna, "new", "rna_LineStyle_color_modifier_add");
  BLR_def_function_ui_description(func, "Add a color modifier to line style");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_string(
      func, "name", "ColorModifier", 0, "", "New name for the color modifier (not unique)");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_enum(func,
                      "type",
                      rna_enum_linestyle_color_modifier_type_items,
                      0,
                      "",
                      "Color modifier type to add");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(
      func, "modifier", "LineStyleColorModifier", "", "Newly added color modifier");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_LineStyle_color_modifier_remove");
  BLR_def_function_ui_description(func, "Remove a color modifier from line style");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(
      func, "modifier", "LineStyleColorModifier", "", "Color modifier to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

static void rna_def_freestyle_alpha_modifiers(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "LineStyleAlphaModifiers");
  srna = BLR_def_struct(brna, "LineStyleAlphaModifiers", nullptr);
  BLR_def_struct_sdna(srna, "FreestyleLineStyle");
  BLR_def_struct_ui_text(srna, "Alpha Modifiers", "Alpha modifiers for changing line alphas");

  func = BLR_def_function(srna, "new", "rna_LineStyle_alpha_modifier_add");
  BLR_def_function_ui_description(func, "Add a alpha modifier to line style");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_string(
      func, "name", "AlphaModifier", 0, "", "New name for the alpha modifier (not unique)");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_enum(func,
                      "type",
                      rna_enum_linestyle_alpha_modifier_type_items,
                      0,
                      "",
                      "Alpha modifier type to add");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(
      func, "modifier", "LineStyleAlphaModifier", "", "Newly added alpha modifier");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_LineStyle_alpha_modifier_remove");
  BLR_def_function_ui_description(func, "Remove a alpha modifier from line style");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(
      func, "modifier", "LineStyleAlphaModifier", "", "Alpha modifier to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

static void rna_def_freestyle_thickness_modifiers(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "LineStyleThicknessModifiers");
  srna = BLR_def_struct(brna, "LineStyleThicknessModifiers", nullptr);
  BLR_def_struct_sdna(srna, "FreestyleLineStyle");
  BLR_def_struct_ui_text(
      srna, "Thickness Modifiers", "Thickness modifiers for changing line thickness");

  func = BLR_def_function(srna, "new", "rna_LineStyle_thickness_modifier_add");
  BLR_def_function_ui_description(func, "Add a thickness modifier to line style");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_string(func,
                        "name",
                        "ThicknessModifier",
                        0,
                        "",
                        "New name for the thickness modifier (not unique)");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_enum(func,
                      "type",
                      rna_enum_linestyle_thickness_modifier_type_items,
                      0,
                      "",
                      "Thickness modifier type to add");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(
      func, "modifier", "LineStyleThicknessModifier", "", "Newly added thickness modifier");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_LineStyle_thickness_modifier_remove");
  BLR_def_function_ui_description(func, "Remove a thickness modifier from line style");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(
      func, "modifier", "LineStyleThicknessModifier", "", "Thickness modifier to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

static void rna_def_freestyle_geometry_modifiers(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "LineStyleGeometryModifiers");
  srna = BLR_def_struct(brna, "LineStyleGeometryModifiers", nullptr);
  BLR_def_struct_sdna(srna, "FreestyleLineStyle");
  BLR_def_struct_ui_text(
      srna, "Geometry Modifiers", "Geometry modifiers for changing line geometries");

  func = BLR_def_function(srna, "new", "rna_LineStyle_geometry_modifier_add");
  BLR_def_function_ui_description(func, "Add a geometry modifier to line style");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_string(
      func, "name", "GeometryModifier", 0, "", "New name for the geometry modifier (not unique)");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_enum(func,
                      "type",
                      rna_enum_linestyle_geometry_modifier_type_items,
                      0,
                      "",
                      "Geometry modifier type to add");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(
      func, "modifier", "LineStyleGeometryModifier", "", "Newly added geometry modifier");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_LineStyle_geometry_modifier_remove");
  BLR_def_function_ui_description(func, "Remove a geometry modifier from line style");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(
      func, "modifier", "LineStyleGeometryModifier", "", "Geometry modifier to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

static void rna_def_linestyle(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem panel_items[] = {
      {LS_PANEL_STROKES, "STROKES", 0, "Strokes", "Show the panel for stroke construction"},
      {LS_PANEL_COLOR, "COLOR", 0, "Color", "Show the panel for line color options"},
      {LS_PANEL_ALPHA, "ALPHA", 0, "Alpha", "Show the panel for alpha transparency options"},
      {LS_PANEL_THICKNESS,
       "THICKNESS",
       0,
       "Thickness",
       "Show the panel for line thickness options"},
      {LS_PANEL_GEOMETRY, "GEOMETRY", 0, "Geometry", "Show the panel for stroke geometry options"},
      {LS_PANEL_TEXTURE, "TEXTURE", 0, "Texture", "Show the panel for stroke texture options"},
#  if 0 /* hidden for now */
    {LS_PANEL_MISC, "MISC", 0, "Misc", "Show the panel for miscellaneous options"},
#  endif
      {0, nullptr, 0, nullptr, nullptr},
  };
  static const EnumPropertyItem chaining_items[] = {
      {LS_CHAINING_PLAIN, "PLAIN", 0, "Plain", "Plain chaining"},
      {LS_CHAINING_SKETCHY, "SKETCHY", 0, "Sketchy", "Sketchy chaining with a multiple touch"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  static const EnumPropertyItem cap_items[] = {
      {LS_CAPS_BUTT, "BUTT", 0, "Butt", "Butt cap (flat)"},
      {LS_CAPS_ROUND, "ROUND", 0, "Round", "Round cap (half-circle)"},
      {LS_CAPS_SQUARE, "SQUARE", 0, "Square", "Square cap (flat and extended)"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  static const EnumPropertyItem thickness_position_items[] = {
      {LS_THICKNESS_CENTER,
       "CENTER",
       0,
       "Center",
       "Silhouettes and border edges are centered along stroke geometry"},
      {LS_THICKNESS_INSIDE,
       "INSIDE",
       0,
       "Inside",
       "Silhouettes and border edges are drawn inside of stroke geometry"},
      {LS_THICKNESS_OUTSIDE,
       "OUTSIDE",
       0,
       "Outside",
       "Silhouettes and border edges are drawn outside of stroke geometry"},
      {LS_THICKNESS_RELATIVE,
       "RELATIVE",
       0,
       "Relative",
       "Silhouettes and border edges are shifted by a user-defined ratio"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  static const EnumPropertyItem sort_key_items[] = {
      {LS_SORT_KEY_DISTANCE_FROM_CAMERA,
       "DISTANCE_FROM_CAMERA",
       0,
       "Distance from Camera",
       "Sort by distance from camera (closer lines lie on top of further lines)"},
      {LS_SORT_KEY_2D_LENGTH,
       "2D_LENGTH",
       0,
       "2D Length",
       "Sort by curvilinear 2D length (longer lines lie on top of shorter lines)"},
      {LS_SORT_KEY_PROJECTED_X,
       "PROJECTED_X",
       0,
       "Projected X",
       "Sort by the projected X value in the image coordinate system"},
      {LS_SORT_KEY_PROJECTED_Y,
       "PROJECTED_Y",
       0,
       "Projected Y",
       "Sort by the projected Y value in the image coordinate system"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  static const EnumPropertyItem sort_order_items[] = {
      {0, "DEFAULT", 0, "Default", "Default order of the sort key"},
      {LS_REVERSE_ORDER, "REVERSE", 0, "Reverse", "Reverse order"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  static const EnumPropertyItem integration_type_items[] = {
      {LS_INTEGRATION_MEAN,
       "MEAN",
       0,
       "Mean",
       "The value computed for the chain is the mean of the values obtained for chain vertices"},
      {LS_INTEGRATION_MIN,
       "MIN",
       0,
       "Min",
       "The value computed for the chain is the minimum of the values obtained for chain "
       "vertices"},
      {LS_INTEGRATION_MAX,
       "MAX",
       0,
       "Max",
       "The value computed for the chain is the maximum of the values obtained for chain "
       "vertices"},
      {LS_INTEGRATION_FIRST,
       "FIRST",
       0,
       "First",
       "The value computed for the chain is the value obtained for the first chain vertex"},
      {LS_INTEGRATION_LAST,
       "LAST",
       0,
       "Last",
       "The value computed for the chain is the value obtained for the last chain vertex"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "FreestyleLineStyle", "ID");
  BLR_def_struct_ui_text(
      srna, "Freestyle Line Style", "Freestyle line style, reusable by multiple line sets");
  BLR_def_struct_ui_icon(srna, ICON_LINE_DATA);

  rna_def_mtex_common(brna,
                      srna,
                      "rna_LineStyle_mtex_begin",
                      "rna_LineStyle_active_texture_get",
                      "rna_LineStyle_active_texture_set",
                      nullptr,
                      "LineStyleTextureSlot",
                      "LineStyleTextureSlots",
                      "rna_LineStyle_update",
                      "rna_LineStyle_update");

  prop = BLR_def_property(srna, "panel", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "panel");
  BLR_def_property_enum_items(prop, panel_items);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Panel", "Select the property panel to be shown");

  prop = BLR_def_property(srna, "color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_float_sdna(prop, nullptr, "r");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Color", "Base line color, possibly modified by line color modifiers");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "alpha", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "alpha");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(
      prop,
      "Alpha Transparency",
      "Base alpha transparency, possibly modified by alpha transparency modifiers");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "thickness", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "thickness");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(
      prop, "Thickness", "Base line thickness, possibly modified by line thickness modifiers");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "thickness_position", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "thickness_position");
  BLR_def_property_enum_items(prop, thickness_position_items);
  BLR_def_property_ui_text(prop,
                           "Thickness Position",
                           "Thickness position of silhouettes and border edges (applicable when "
                           "plain chaining is used with the Same Object option)");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "thickness_ratio", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "thickness_ratio");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(
      prop,
      "Thickness Ratio",
      "A number between 0 (inside) and 1 (outside) specifying the relative position of "
      "stroke thickness");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "color_modifiers", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "color_modifiers", nullptr);
  BLR_def_property_struct_type(prop, "LineStyleColorModifier");
  BLR_def_property_ui_text(prop, "Color Modifiers", "List of line color modifiers");
  rna_def_freestyle_color_modifiers(brna, prop);

  prop = BLR_def_property(srna, "alpha_modifiers", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "alpha_modifiers", nullptr);
  BLR_def_property_struct_type(prop, "LineStyleAlphaModifier");
  BLR_def_property_ui_text(prop, "Alpha Modifiers", "List of alpha transparency modifiers");
  rna_def_freestyle_alpha_modifiers(brna, prop);

  prop = BLR_def_property(srna, "thickness_modifiers", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "thickness_modifiers", nullptr);
  BLR_def_property_struct_type(prop, "LineStyleThicknessModifier");
  BLR_def_property_ui_text(prop, "Thickness Modifiers", "List of line thickness modifiers");
  rna_def_freestyle_thickness_modifiers(brna, prop);

  prop = BLR_def_property(srna, "geometry_modifiers", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "geometry_modifiers", nullptr);
  BLR_def_property_struct_type(prop, "LineStyleGeometryModifier");
  BLR_def_property_ui_text(prop, "Geometry Modifiers", "List of stroke geometry modifiers");
  rna_def_freestyle_geometry_modifiers(brna, prop);

  prop = BLR_def_property(srna, "use_chaining", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", LS_NO_CHAINING);
  BLR_def_property_ui_text(prop, "Chaining", "Enable chaining of feature edges");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "chaining", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "chaining");
  BLR_def_property_enum_items(prop, chaining_items);
  BLR_def_property_ui_text(
      prop, "Chaining Method", "Select the way how feature edges are jointed to form chains");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "rounds", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "rounds");
  BLR_def_property_range(prop, 1, 1000);
  BLR_def_property_ui_text(prop, "Rounds", "Number of rounds in a sketchy multiple touch");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_same_object", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LS_SAME_OBJECT);
  BLR_def_property_ui_text(
      prop, "Same Object", "If true, only feature edges of the same object are joined");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_split_length", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LS_SPLIT_LENGTH);
  BLR_def_property_ui_text(
      prop, "Use Split Length", "Enable chain splitting by curvilinear 2D length");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "split_length", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "split_length");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(prop, "Split Length", "Curvilinear 2D length for chain splitting");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_angle_min", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LS_MIN_2D_ANGLE);
  BLR_def_property_ui_text(prop,
                           "Use Min 2D Angle",
                           "Split chains at points with angles smaller than the minimum 2D angle");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "angle_min", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "min_angle");
  BLR_def_property_range(prop, 0.0f, DEG2RADF(180.0f));
  BLR_def_property_ui_text(prop, "Min 2D Angle", "Minimum 2D angle for splitting chains");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_angle_max", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LS_MAX_2D_ANGLE);
  BLR_def_property_ui_text(prop,
                           "Use Max 2D Angle",
                           "Split chains at points with angles larger than the maximum 2D angle");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "angle_max", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "max_angle");
  BLR_def_property_range(prop, 0.0f, DEG2RADF(180.0f));
  BLR_def_property_ui_text(prop, "Max 2D Angle", "Maximum 2D angle for splitting chains");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_length_min", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LS_MIN_2D_LENGTH);
  BLR_def_property_ui_text(
      prop, "Use Min 2D Length", "Enable the selection of chains by a minimum 2D length");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "length_min", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "min_length");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(
      prop, "Min 2D Length", "Minimum curvilinear 2D length for the selection of chains");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_length_max", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LS_MAX_2D_LENGTH);
  BLR_def_property_ui_text(
      prop, "Use Max 2D Length", "Enable the selection of chains by a maximum 2D length");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "length_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "max_length");
  BLR_def_property_range(prop, 0.0f, 10000.0f);
  BLR_def_property_ui_text(
      prop, "Max 2D Length", "Maximum curvilinear 2D length for the selection of chains");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_chain_count", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LS_CHAIN_COUNT);
  BLR_def_property_ui_text(prop, "Use Chain Count", "Enable the selection of first N chains");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "chain_count", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "chain_count");
  BLR_def_property_ui_text(prop, "Chain Count", "Chain count for the selection of first N chains");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_split_pattern", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LS_SPLIT_PATTERN);
  BLR_def_property_ui_text(
      prop, "Use Split Pattern", "Enable chain splitting by dashed line patterns");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "split_dash1", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "split_dash1");
  BLR_def_property_range(prop, 0, USHRT_MAX);
  BLR_def_property_ui_text(prop, "Split Dash 1", "Length of the 1st dash for splitting");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "split_gap1", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "split_gap1");
  BLR_def_property_range(prop, 0, USHRT_MAX);
  BLR_def_property_ui_text(prop, "Split Gap 1", "Length of the 1st gap for splitting");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "split_dash2", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "split_dash2");
  BLR_def_property_range(prop, 0, USHRT_MAX);
  BLR_def_property_ui_text(prop, "Split Dash 2", "Length of the 2nd dash for splitting");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "split_gap2", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "split_gap2");
  BLR_def_property_range(prop, 0, USHRT_MAX);
  BLR_def_property_ui_text(prop, "Split Gap 2", "Length of the 2nd gap for splitting");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "split_dash3", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "split_dash3");
  BLR_def_property_range(prop, 0, USHRT_MAX);
  BLR_def_property_ui_text(prop, "Split Dash 3", "Length of the 3rd dash for splitting");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "split_gap3", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "split_gap3");
  BLR_def_property_range(prop, 0, USHRT_MAX);
  BLR_def_property_ui_text(prop, "Split Gap 3", "Length of the 3rd gap for splitting");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "material_boundary", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LS_MATERIAL_BOUNDARY);
  BLR_def_property_ui_text(prop,
                           "Material Boundary",
                           "If true, chains of feature edges are split at material boundaries");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_sorting", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", LS_NO_SORTING);
  BLR_def_property_ui_text(prop, "Sorting", "Arrange the stacking order of strokes");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "sort_key", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "sort_key");
  BLR_def_property_enum_items(prop, sort_key_items);
  BLR_def_property_ui_text(
      prop, "Sort Key", "Select the sort key to determine the stacking order of chains");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "sort_order", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, sort_order_items);
  BLR_def_property_ui_text(prop, "Sort Order", "Select the sort order");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "integration_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "integration_type");
  BLR_def_property_enum_items(prop, integration_type_items);
  BLR_def_property_ui_text(
      prop, "Integration Type", "Select the way how the sort key is computed for each chain");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_dashed_line", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LS_DASHED_LINE);
  BLR_def_property_ui_text(prop, "Dashed Line", "Enable or disable dashed line");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "caps", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "caps");
  BLR_def_property_enum_items(prop, cap_items);
  BLR_def_property_ui_text(prop, "Caps", "Select the shape of both ends of strokes");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "dash1", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "dash1");
  BLR_def_property_range(prop, 0, USHRT_MAX);
  BLR_def_property_ui_text(prop, "Dash 1", "Length of the 1st dash for dashed lines");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "gap1", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "gap1");
  BLR_def_property_range(prop, 0, USHRT_MAX);
  BLR_def_property_ui_text(prop, "Gap 1", "Length of the 1st gap for dashed lines");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "dash2", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "dash2");
  BLR_def_property_range(prop, 0, USHRT_MAX);
  BLR_def_property_ui_text(prop, "Dash 2", "Length of the 2nd dash for dashed lines");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "gap2", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "gap2");
  BLR_def_property_range(prop, 0, USHRT_MAX);
  BLR_def_property_ui_text(prop, "Gap 2", "Length of the 2nd gap for dashed lines");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "dash3", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "dash3");
  BLR_def_property_range(prop, 0, USHRT_MAX);
  BLR_def_property_ui_text(prop, "Dash 3", "Length of the 3rd dash for dashed lines");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "gap3", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "gap3");
  BLR_def_property_range(prop, 0, USHRT_MAX);
  BLR_def_property_ui_text(prop, "Gap 3", "Length of the 3rd gap for dashed lines");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "use_texture", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LS_TEXTURE);
  BLR_def_property_ui_text(prop, "Use Textures", "Enable or disable textured strokes");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  prop = BLR_def_property(srna, "texture_spacing", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "texstep");
  BLR_def_property_range(prop, 0.01f, 100.0f);
  BLR_def_property_ui_text(prop, "Texture Spacing", "Spacing for textures along stroke length");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_update");

  /* anim */
  rna_def_animdata_common(srna);

  /* nodes */
  prop = BLR_def_property(srna, "node_tree", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "nodetree");
  BLR_def_property_clear_flag(prop, PROP_PTR_NO_OWNERSHIP);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Node Tree", "Node tree for node-based shaders");

  prop = BLR_def_property(srna, "use_nodes", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "use_nodes", 1);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_ui_text(prop, "Use Nodes", "Use shader nodes for the line style");
  BLR_def_property_update(prop, NC_LINESTYLE, "rna_LineStyle_use_nodes_update");
}

void BLR_def_linestyle(BlenderRNA *brna)
{
  rna_def_linestyle_modifiers(brna);
  rna_def_linestyle(brna);
  rna_def_linestyle_mtex(brna);
}

}  // namespace blinder

#endif
