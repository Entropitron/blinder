/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 *
 * Minimal stub RNA structs and enums for removed Freestyle LineStyle.
 */

#include "BLD_linestyle_types.h"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"
#include "rna_internal.hh"

#include "UI_resources.hh"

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

#ifndef BLR_RUNTIME

namespace blinder {

static void def_ls_struct(BlenderRNA *brna,
                          const char *name,
                          const char *parent = nullptr,
                          const char *sdna = nullptr)
{
  StructRNA *srna = BLR_def_struct(brna, name, parent);
  if (sdna) {
    BLR_def_struct_sdna(srna, sdna);
  }
}

void BLR_def_linestyle(BlenderRNA *brna)
{
  def_ls_struct(brna, "LineStyleTextureSlot", "TextureSlot", "MTex");
  def_ls_struct(brna, "LineStyleModifier", nullptr, "LineStyleModifier");
  def_ls_struct(brna, "LineStyleColorModifier", "LineStyleModifier", "LineStyleModifier");
  def_ls_struct(brna, "LineStyleColorModifier_AlongStroke", "LineStyleColorModifier");
  def_ls_struct(brna, "LineStyleColorModifier_DistanceFromCamera", "LineStyleColorModifier");
  def_ls_struct(brna, "LineStyleColorModifier_DistanceFromObject", "LineStyleColorModifier");
  def_ls_struct(brna, "LineStyleColorModifier_Material", "LineStyleColorModifier");
  def_ls_struct(brna, "LineStyleColorModifier_Tangent", "LineStyleColorModifier");
  def_ls_struct(brna, "LineStyleColorModifier_Noise", "LineStyleColorModifier");
  def_ls_struct(brna, "LineStyleColorModifier_CreaseAngle", "LineStyleColorModifier");
  def_ls_struct(brna, "LineStyleColorModifier_Curvature_3D", "LineStyleColorModifier");
  def_ls_struct(brna, "LineStyleAlphaModifier", "LineStyleModifier", "LineStyleModifier");
  def_ls_struct(brna, "LineStyleAlphaModifier_AlongStroke", "LineStyleAlphaModifier");
  def_ls_struct(brna, "LineStyleAlphaModifier_DistanceFromCamera", "LineStyleAlphaModifier");
  def_ls_struct(brna, "LineStyleAlphaModifier_DistanceFromObject", "LineStyleAlphaModifier");
  def_ls_struct(brna, "LineStyleAlphaModifier_Material", "LineStyleAlphaModifier");
  def_ls_struct(brna, "LineStyleAlphaModifier_Tangent", "LineStyleAlphaModifier");
  def_ls_struct(brna, "LineStyleAlphaModifier_Noise", "LineStyleAlphaModifier");
  def_ls_struct(brna, "LineStyleAlphaModifier_CreaseAngle", "LineStyleAlphaModifier");
  def_ls_struct(brna, "LineStyleAlphaModifier_Curvature_3D", "LineStyleAlphaModifier");
  def_ls_struct(brna, "LineStyleThicknessModifier", "LineStyleModifier", "LineStyleModifier");
  def_ls_struct(brna, "LineStyleThicknessModifier_Tangent", "LineStyleThicknessModifier");
  def_ls_struct(brna, "LineStyleThicknessModifier_AlongStroke", "LineStyleThicknessModifier");
  def_ls_struct(
      brna, "LineStyleThicknessModifier_DistanceFromCamera", "LineStyleThicknessModifier");
  def_ls_struct(
      brna, "LineStyleThicknessModifier_DistanceFromObject", "LineStyleThicknessModifier");
  def_ls_struct(brna, "LineStyleThicknessModifier_Material", "LineStyleThicknessModifier");
  def_ls_struct(brna, "LineStyleThicknessModifier_Calligraphy", "LineStyleThicknessModifier");
  def_ls_struct(brna, "LineStyleThicknessModifier_Noise", "LineStyleThicknessModifier");
  def_ls_struct(brna, "LineStyleThicknessModifier_Curvature_3D", "LineStyleThicknessModifier");
  def_ls_struct(brna, "LineStyleThicknessModifier_CreaseAngle", "LineStyleThicknessModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier", "LineStyleModifier", "LineStyleModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_Sampling", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_BezierCurve", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_SinusDisplacement", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_SpatialNoise", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_PerlinNoise1D", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_PerlinNoise2D", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_BackboneStretcher", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_TipRemover", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_Polygonalization", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_GuidingLines", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_Blueprint", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_2DOffset", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_2DTransform", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleGeometryModifier_Simplification", "LineStyleGeometryModifier");
  def_ls_struct(brna, "LineStyleColorModifiers", nullptr, "FreestyleLineStyle");
  def_ls_struct(brna, "LineStyleAlphaModifiers", nullptr, "FreestyleLineStyle");
  def_ls_struct(brna, "LineStyleThicknessModifiers", nullptr, "FreestyleLineStyle");
  def_ls_struct(brna, "LineStyleGeometryModifiers", nullptr, "FreestyleLineStyle");
  def_ls_struct(brna, "FreestyleLineStyle", "ID");
}

}  // namespace blinder

#endif
