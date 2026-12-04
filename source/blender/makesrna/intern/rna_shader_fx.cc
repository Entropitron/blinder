/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cfloat>
#include <climits>
#include <cstdlib>

#include "BLD_gpencil_legacy_types.h"
#include "BLD_shader_fx_types.h"

#include "BLI_math_rotation_c.hh"

#include "BLDT_translation.hh"

#include "BLK_animsys.hh"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"
#include "BLR_path.hh"

#include "rna_internal.hh"

#include "WM_api.hh"
#include "WM_types.hh"

namespace blinder {

const EnumPropertyItem rna_enum_object_shaderfx_type_items[] = {
    {eShaderFxType_Blur, "FX_BLUR", ICON_SHADERFX, "Blur", "Apply Gaussian Blur to object"},
    {eShaderFxType_Colorize,
     "FX_COLORIZE",
     ICON_SHADERFX,
     "Colorize",
     "Apply different tint effects"},
    {eShaderFxType_Flip, "FX_FLIP", ICON_SHADERFX, "Flip", "Flip image"},
    {eShaderFxType_Glow, "FX_GLOW", ICON_SHADERFX, "Glow", "Create a glow effect"},
    {eShaderFxType_Pixel, "FX_PIXEL", ICON_SHADERFX, "Pixelate", "Pixelate image"},
    {eShaderFxType_Rim, "FX_RIM", ICON_SHADERFX, "Rim", "Add a rim to the image"},
    {eShaderFxType_Shadow, "FX_SHADOW", ICON_SHADERFX, "Shadow", "Create a shadow effect"},
    {eShaderFxType_Swirl, "FX_SWIRL", ICON_SHADERFX, "Swirl", "Create a rotation distortion"},
    {eShaderFxType_Wave,
     "FX_WAVE",
     ICON_SHADERFX,
     "Wave Distortion",
     "Apply sinusoidal deformation"},
    {0, nullptr, 0, nullptr, nullptr},
};

static const EnumPropertyItem rna_enum_shaderfx_rim_modes_items[] = {
    {eShaderFxRimMode_Normal, "NORMAL", 0, "Regular", ""},
    {eShaderFxRimMode_Overlay, "OVERLAY", 0, "Overlay", ""},
    {eShaderFxRimMode_Add, "ADD", 0, "Add", ""},
    {eShaderFxRimMode_Subtract, "SUBTRACT", 0, "Subtract", ""},
    {eShaderFxRimMode_Multiply, "MULTIPLY", 0, "Multiply", ""},
    {eShaderFxRimMode_Divide, "DIVIDE", 0, "Divide", ""},
    {0, nullptr, 0, nullptr, nullptr}};

static const EnumPropertyItem rna_enum_shaderfx_glow_modes_items[] = {
    {eShaderFxGlowMode_Luminance, "LUMINANCE", 0, "Luminance", ""},
    {eShaderFxGlowMode_Color, "COLOR", 0, "Color", ""},
    {0, nullptr, 0, nullptr, nullptr}};

static const EnumPropertyItem rna_enum_shaderfx_colorize_modes_items[] = {
    {eShaderFxColorizeMode_GrayScale, "GRAYSCALE", 0, "Gray Scale", ""},
    {eShaderFxColorizeMode_Sepia, "SEPIA", 0, "Sepia", ""},
    {eShaderFxColorizeMode_Duotone, "DUOTONE", 0, "Duotone", ""},
    {eShaderFxColorizeMode_Transparent, "TRANSPARENT", 0, "Transparent", ""},
    {eShaderFxColorizeMode_Custom, "CUSTOM", 0, "Custom", ""},
    {0, nullptr, 0, nullptr, nullptr}};

static const EnumPropertyItem rna_enum_glow_blend_modes_items[] = {
    {eGplBlendMode_Regular, "REGULAR", 0, "Regular", ""},
    {eGplBlendMode_Add, "ADD", 0, "Add", ""},
    {eGplBlendMode_Subtract, "SUBTRACT", 0, "Subtract", ""},
    {eGplBlendMode_Multiply, "MULTIPLY", 0, "Multiply", ""},
    {eGplBlendMode_Divide, "DIVIDE", 0, "Divide", ""},
    {0, nullptr, 0, nullptr, nullptr}};

}  // namespace blinder

#ifdef BLR_RUNTIME

#  include <fmt/format.h>

#  include "BLI_string.hh"
#  include "BLI_string_utf8.hh"

#  include "BLK_global.hh"
#  include "BLK_lib_id.hh"
#  include "BLK_shader_fx.hh"

#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"

namespace blinder {

static StructRNA *rna_ShaderFx_refine(PointerRNA *ptr)
{
  ShaderFxData *md = static_cast<ShaderFxData *>(ptr->data);

  switch (ShaderFxType(md->type)) {
    case eShaderFxType_Blur:
      return BLR_ShaderFxBlur;
    case eShaderFxType_Colorize:
      return BLR_ShaderFxColorize;
    case eShaderFxType_Wave:
      return BLR_ShaderFxWave;
    case eShaderFxType_Pixel:
      return BLR_ShaderFxPixel;
    case eShaderFxType_Rim:
      return BLR_ShaderFxRim;
    case eShaderFxType_Shadow:
      return BLR_ShaderFxShadow;
    case eShaderFxType_Swirl:
      return BLR_ShaderFxSwirl;
    case eShaderFxType_Flip:
      return BLR_ShaderFxFlip;
    case eShaderFxType_Glow:
      return BLR_ShaderFxGlow;
      /* Default */
    case eShaderFxType_None:
    case NUM_SHADER_FX_TYPES:
    default:
      return BLR_ShaderFx;
  }

  return BLR_ShaderFx;
}

static void rna_ShaderFx_name_set(PointerRNA *ptr, const char *value)
{
  ShaderFxData *gmd = static_cast<ShaderFxData *>(ptr->data);
  char oldname[sizeof(gmd->name)];

  /* make a copy of the old name first */
  STRNCPY(oldname, gmd->name);

  /* copy the new name into the name slot */
  STRNCPY_UTF8(gmd->name, value);

  /* make sure the name is truly unique */
  if (ptr->owner_id) {
    Object *ob = id_cast<Object *>(ptr->owner_id);
    BLK_shaderfx_unique_name(&ob->shader_fx, gmd);

    /* Fix all the animation data which may link to this. */
    BLK_animdata_fix_paths(ob->id,
                           "shader_effects",
                           BLR_path_name_to_infix(oldname),
                           BLR_path_name_to_infix(gmd->name),
                           /*verify_paths=*/true,
                           *G_MAIN);
  }
}

static std::optional<std::string> rna_ShaderFx_path(const PointerRNA *ptr)
{
  const ShaderFxData *gmd = static_cast<ShaderFxData *>(ptr->data);
  char name_esc[sizeof(gmd->name) * 2];

  BLI_str_escape(name_esc, gmd->name, sizeof(name_esc));
  return fmt::format("shader_effects[\"{}\"]", name_esc);
}

static void rna_ShaderFx_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  DEG_id_tag_update(ptr->owner_id, ID_RECALC_GEOMETRY);
  WM_main_add_notifier(NC_OBJECT | ND_SHADERFX, ptr->owner_id);
}

static void rna_ShaderFx_dependency_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  rna_ShaderFx_update(bmain, scene, ptr);
  DEG_relations_tag_update(bmain);
}

/* Objects */

static void shaderfx_object_set(Object *self, Object **ob_p, int type, PointerRNA value)
{
  Object *ob = static_cast<Object *>(value.data);

  if (!self || ob != self) {
    if (!ob || type == OB_EMPTY || ob->type == type) {
      id_lib_extern(id_cast<ID *>(ob));
      *ob_p = ob;
    }
  }
}

#  define BLR_FX_OBJECT_SET(_type, _prop, _obtype) \
    static void rna_##_type##ShaderFx_##_prop##_set( \
        PointerRNA *ptr, PointerRNA value, ReportList * /*reports*/) \
    { \
      _type##ShaderFxData *tmd = (_type##ShaderFxData *)ptr->data; \
      shaderfx_object_set((Object *)ptr->owner_id, &tmd->_prop, _obtype, value); \
    }

BLR_FX_OBJECT_SET(Shadow, object, OB_EMPTY);
BLR_FX_OBJECT_SET(Swirl, object, OB_EMPTY);

#  undef BLR_FX_OBJECT_SET

}  // namespace blinder

#else

namespace blinder {

static void rna_def_shader_fx_blur(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ShaderFxBlur", "ShaderFx");
  BLR_def_struct_ui_text(srna, "Gaussian Blur Effect", "Gaussian Blur effect");
  BLR_def_struct_sdna(srna, "BlurShaderFxData");
  BLR_def_struct_ui_icon(srna, ICON_SHADERFX);

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "size", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "radius");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_text(prop, "Size", "Factor of Blur");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "samples", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "samples");
  BLR_def_property_range(prop, 0, 32);
  BLR_def_property_ui_range(prop, 0, 32, 2, -1);
  BLR_def_property_int_default(prop, 4);
  BLR_def_property_ui_text(prop, "Samples", "Number of Blur Samples (zero, disable blur)");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "rotation", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "rotation");
  BLR_def_property_range(prop, -FLT_MAX, FLT_MAX);
  BLR_def_property_ui_text(prop, "Rotation", "Rotation of the effect");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "use_dof_mode", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", FX_BLUR_DOF_MODE);
  BLR_def_property_ui_text(prop, "Use as Depth Of Field", "Blur using camera depth of field");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  BLR_define_lib_overridable(false);
}

static void rna_def_shader_fx_colorize(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ShaderFxColorize", "ShaderFx");
  BLR_def_struct_ui_text(srna, "Colorize Effect", "Colorize effect");
  BLR_def_struct_sdna(srna, "ColorizeShaderFxData");
  BLR_def_struct_ui_icon(srna, ICON_SHADERFX);

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "factor", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "factor");
  BLR_def_property_range(prop, 0, 1.0);
  BLR_def_property_ui_text(prop, "Factor", "Mix factor");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "low_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_float_sdna(prop, nullptr, "low_color");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Low Color", "First color used for effect");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "high_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_float_sdna(prop, nullptr, "high_color");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "High Color", "Second color used for effect");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "mode");
  BLR_def_property_enum_items(prop, rna_enum_shaderfx_colorize_modes_items);
  BLR_def_property_ui_text(prop, "Mode", "Effect mode");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  BLR_define_lib_overridable(false);
}

static void rna_def_shader_fx_wave(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem prop_shaderfx_wave_type_items[] = {
      {0, "HORIZONTAL", 0, "Horizontal", ""},
      {1, "VERTICAL", 0, "Vertical", ""},
      {0, nullptr, 0, nullptr, nullptr}};

  srna = BLR_def_struct(brna, "ShaderFxWave", "ShaderFx");
  BLR_def_struct_ui_text(srna, "Wave Deformation Effect", "Wave Deformation effect");
  BLR_def_struct_sdna(srna, "WaveShaderFxData");
  BLR_def_struct_ui_icon(srna, ICON_SHADERFX);

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "orientation", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "orientation");
  BLR_def_property_enum_items(prop, prop_shaderfx_wave_type_items);
  BLR_def_property_ui_text(prop, "Orientation", "Direction of the wave");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "amplitude", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "amplitude");
  BLR_def_property_range(prop, 0, FLT_MAX);
  BLR_def_property_ui_text(prop, "Amplitude", "Amplitude of Wave");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "period", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "period");
  BLR_def_property_range(prop, 0, FLT_MAX);
  BLR_def_property_ui_text(prop, "Period", "Period of Wave");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "phase", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "phase");
  BLR_def_property_range(prop, -FLT_MAX, FLT_MAX);
  BLR_def_property_ui_text(prop, "Phase", "Phase Shift of Wave");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  BLR_define_lib_overridable(false);
}

static void rna_def_shader_fx_pixel(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ShaderFxPixel", "ShaderFx");
  BLR_def_struct_ui_text(srna, "Pixelate Effect", "Pixelate effect");
  BLR_def_struct_sdna(srna, "PixelShaderFxData");
  BLR_def_struct_ui_icon(srna, ICON_SHADERFX);

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "size", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "size");
  BLR_def_property_range(prop, 1, SHRT_MAX);
  BLR_def_property_array(prop, 2);
  BLR_def_property_ui_text(prop, "Size", "Pixel size");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "use_antialiasing", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", FX_PIXEL_FILTER_NEAREST);
  BLR_def_property_ui_text(prop, "Antialiasing", "Antialias pixels");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  BLR_define_lib_overridable(false);
}

static void rna_def_shader_fx_rim(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ShaderFxRim", "ShaderFx");
  BLR_def_struct_ui_text(srna, "Rim Effect", "Rim effect");
  BLR_def_struct_sdna(srna, "RimShaderFxData");
  BLR_def_struct_ui_icon(srna, ICON_SHADERFX);

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "offset", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "offset");
  BLR_def_property_range(prop, SHRT_MIN, SHRT_MAX);
  BLR_def_property_ui_text(prop, "Offset", "Offset of the rim");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "rim_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_float_sdna(prop, nullptr, "rim_rgb");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Rim Color", "Color used for Rim");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "mask_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_float_sdna(prop, nullptr, "mask_rgb");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Mask Color", "Color that must be kept");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "mode");
  BLR_def_property_enum_items(prop, rna_enum_shaderfx_rim_modes_items);
  BLR_def_property_ui_text(prop, "Mode", "Blend mode");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "blur", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "blur");
  BLR_def_property_range(prop, 0, SHRT_MAX);
  BLR_def_property_ui_text(
      prop, "Blur", "Number of pixels for blurring rim (set to 0 to disable)");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "samples", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "samples");
  BLR_def_property_range(prop, 0, 32);
  BLR_def_property_ui_range(prop, 0, 32, 2, -1);
  BLR_def_property_int_default(prop, 4);
  BLR_def_property_ui_text(prop, "Samples", "Number of Blur Samples (zero, disable blur)");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  BLR_define_lib_overridable(false);
}

static void rna_def_shader_fx_shadow(BlenderRNA *brna)
{
  static const EnumPropertyItem prop_shaderfx_shadow_type_items[] = {
      {0, "HORIZONTAL", 0, "Horizontal", ""},
      {1, "VERTICAL", 0, "Vertical", ""},
      {0, nullptr, 0, nullptr, nullptr}};

  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ShaderFxShadow", "ShaderFx");
  BLR_def_struct_ui_text(srna, "Shadow Effect", "Shadow effect");
  BLR_def_struct_sdna(srna, "ShadowShaderFxData");
  BLR_def_struct_ui_icon(srna, ICON_SHADERFX);

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "object", PROP_POINTER, PROP_NONE);
  BLR_def_property_ui_text(prop, "Object", "Object to determine center of rotation");
  BLR_def_property_pointer_funcs(prop, nullptr, "rna_ShadowShaderFx_object_set", nullptr, nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_ID_SELF_CHECK);
  BLR_def_property_update(prop, 0, "rna_ShaderFx_dependency_update");

  prop = BLR_def_property(srna, "offset", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "offset");
  BLR_def_property_range(prop, SHRT_MIN, SHRT_MAX);
  BLR_def_property_ui_text(prop, "Offset", "Offset of the shadow");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "scale", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "scale");
  BLR_def_property_range(prop, -FLT_MAX, FLT_MAX);
  BLR_def_property_ui_text(prop, "Scale", "Scale of the shadow");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "shadow_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_float_sdna(prop, nullptr, "shadow_rgba");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Shadow Color", "Color used for Shadow");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "orientation", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "orientation");
  BLR_def_property_enum_items(prop, prop_shaderfx_shadow_type_items);
  BLR_def_property_ui_text(prop, "Orientation", "Direction of the wave");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "amplitude", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "amplitude");
  BLR_def_property_range(prop, 0, FLT_MAX);
  BLR_def_property_ui_text(prop, "Amplitude", "Amplitude of Wave");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "period", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "period");
  BLR_def_property_range(prop, 0, FLT_MAX);
  BLR_def_property_ui_text(prop, "Period", "Period of Wave");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "phase", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "phase");
  BLR_def_property_range(prop, -FLT_MAX, FLT_MAX);
  BLR_def_property_ui_text(prop, "Phase", "Phase Shift of Wave");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "rotation", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "rotation");
  BLR_def_property_range(prop, DEG2RAD(-360), DEG2RAD(360));
  BLR_def_property_ui_range(prop, DEG2RAD(-360), DEG2RAD(360), 5, 2);
  BLR_def_property_ui_text(prop, "Rotation", "Rotation around center or object");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "blur", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "blur");
  BLR_def_property_range(prop, 0, SHRT_MAX);
  BLR_def_property_ui_text(
      prop, "Blur", "Number of pixels for blurring shadow (set to 0 to disable)");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "samples", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "samples");
  BLR_def_property_range(prop, 0, 32);
  BLR_def_property_ui_range(prop, 0, 32, 2, -1);
  BLR_def_property_int_default(prop, 4);
  BLR_def_property_ui_text(prop, "Samples", "Number of Blur Samples (zero, disable blur)");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "use_object", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", FX_SHADOW_USE_OBJECT);
  BLR_def_property_ui_text(prop, "Use Object", "Use object as center of rotation");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "use_wave", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", FX_SHADOW_USE_WAVE);
  BLR_def_property_ui_text(prop, "Wave", "Use wave effect");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_GPENCIL);
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  BLR_define_lib_overridable(false);
}

static void rna_def_shader_fx_glow(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ShaderFxGlow", "ShaderFx");
  BLR_def_struct_ui_text(srna, "Glow Effect", "Glow effect");
  BLR_def_struct_sdna(srna, "GlowShaderFxData");
  BLR_def_struct_ui_icon(srna, ICON_SHADERFX);

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "glow_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_float_sdna(prop, nullptr, "glow_color");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Glow Color", "Color used for generated glow");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "opacity", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "glow_color[3]");
  BLR_def_property_range(prop, 0.0, 1.0f);
  BLR_def_property_ui_text(prop, "Opacity", "Effect Opacity");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "select_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_float_sdna(prop, nullptr, "select_color");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Select Color", "Color selected to apply glow");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "mode");
  BLR_def_property_enum_items(prop, rna_enum_shaderfx_glow_modes_items);
  BLR_def_property_ui_text(prop, "Mode", "Glow mode");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "threshold", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "threshold");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 0.1f, 3);
  BLR_def_property_ui_text(prop, "Threshold", "Limit to select color for glow effect");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  /* Use blur fields to make compatible with blur filter */
  prop = BLR_def_property(srna, "size", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "blur");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_text(prop, "Size", "Size of the effect");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "samples", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "samples");
  BLR_def_property_range(prop, 1, 32);
  BLR_def_property_ui_range(prop, 1, 32, 2, -1);
  BLR_def_property_int_default(prop, 4);
  BLR_def_property_ui_text(prop, "Samples", "Number of Blur Samples");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "use_glow_under", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", FX_GLOW_USE_ALPHA);
  BLR_def_property_ui_text(
      prop, "Glow Under", "Glow only areas with alpha (not supported with Regular blend mode)");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "rotation", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "rotation");
  BLR_def_property_range(prop, -FLT_MAX, FLT_MAX);
  BLR_def_property_ui_text(prop, "Rotation", "Rotation of the effect");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  /* blend mode */
  prop = BLR_def_property(srna, "blend_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "blend_mode");
  BLR_def_property_enum_items(prop, rna_enum_glow_blend_modes_items);
  BLR_def_property_ui_text(prop, "Blend Mode", "Blend mode");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  BLR_define_lib_overridable(false);
}

static void rna_def_shader_fx_swirl(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ShaderFxSwirl", "ShaderFx");
  BLR_def_struct_ui_text(srna, "Swirl Effect", "Swirl effect");
  BLR_def_struct_sdna(srna, "SwirlShaderFxData");
  BLR_def_struct_ui_icon(srna, ICON_SHADERFX);

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "radius", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "radius");
  BLR_def_property_range(prop, 0, SHRT_MAX);
  BLR_def_property_ui_text(prop, "Radius", "Radius to apply");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "angle", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "angle");
  BLR_def_property_range(prop, DEG2RAD(-5 * 360), DEG2RAD(5 * 360));
  BLR_def_property_ui_range(prop, DEG2RAD(-5 * 360), DEG2RAD(5 * 360), 5, 2);
  BLR_def_property_ui_text(prop, "Angle", "Angle of rotation");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "use_transparent", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", FX_SWIRL_MAKE_TRANSPARENT);
  BLR_def_property_ui_text(prop, "Transparent", "Make image transparent outside of radius");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "object", PROP_POINTER, PROP_NONE);
  BLR_def_property_ui_text(prop, "Object", "Object to determine center location");
  BLR_def_property_pointer_funcs(prop, nullptr, "rna_SwirlShaderFx_object_set", nullptr, nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_ID_SELF_CHECK);
  BLR_def_property_update(prop, 0, "rna_ShaderFx_dependency_update");

  BLR_define_lib_overridable(false);
}

static void rna_def_shader_fx_flip(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ShaderFxFlip", "ShaderFx");
  BLR_def_struct_ui_text(srna, "Flip Effect", "Flip effect");
  BLR_def_struct_sdna(srna, "FlipShaderFxData");
  BLR_def_struct_ui_icon(srna, ICON_SHADERFX);

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "use_flip_x", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", FX_FLIP_HORIZONTAL);
  BLR_def_property_ui_text(prop, "Horizontal", "Flip image horizontally");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  prop = BLR_def_property(srna, "use_flip_y", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", FX_FLIP_VERTICAL);
  BLR_def_property_ui_text(prop, "Vertical", "Flip image vertically");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");

  BLR_define_lib_overridable(false);
}

void BLR_def_shader_fx(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* data */
  srna = BLR_def_struct(brna, "ShaderFx", nullptr);
  BLR_def_struct_ui_text(srna, "ShaderFx", "Effect affecting the Grease Pencil object");
  BLR_def_struct_refine_func(srna, "rna_ShaderFx_refine");
  BLR_def_struct_path_func(srna, "rna_ShaderFx_path");
  BLR_def_struct_sdna(srna, "ShaderFxData");

  /* strings */
  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_ShaderFx_name_set");
  BLR_def_property_ui_text(prop, "Name", "Effect name");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX | NA_RENAME, nullptr);
  BLR_def_struct_name_property(srna, prop);

  /* enums */
  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_enum_sdna(prop, nullptr, "type");
  BLR_def_property_enum_items(prop, rna_enum_object_shaderfx_type_items);
  BLR_def_property_ui_text(prop, "Type", "");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_ID); /* Abused, for "Light"... */

  /* flags */
  prop = BLR_def_property(srna, "show_viewport", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mode", eShaderFxMode_Realtime);
  BLR_def_property_ui_text(prop, "Realtime", "Display effect in viewport");
  BLR_def_property_flag(prop, PROP_LIB_EXCEPTION);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");
  BLR_def_property_ui_icon(prop, ICON_RESTRICT_VIEW_ON, 1);

  prop = BLR_def_property(srna, "show_render", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mode", eShaderFxMode_Render);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Render", "Use effect during render");
  BLR_def_property_ui_icon(prop, ICON_RESTRICT_RENDER_ON, 1);
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, nullptr);

  prop = BLR_def_property(srna, "show_in_editmode", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mode", eShaderFxMode_Editmode);
  BLR_def_property_ui_text(prop, "Edit Mode", "Display effect in Edit mode");
  BLR_def_property_update(prop, NC_OBJECT | ND_SHADERFX, "rna_ShaderFx_update");
  BLR_def_property_ui_icon(prop, ICON_EDITMODE_HLT, 0);

  prop = BLR_def_property(srna, "show_expanded", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NO_DEG_UPDATE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ui_expand_flag", 0);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Expanded", "Set effect expansion in the user interface");
  BLR_def_property_ui_icon(prop, ICON_RIGHTARROW, 1);

  /* types */
  rna_def_shader_fx_blur(brna);
  rna_def_shader_fx_colorize(brna);
  rna_def_shader_fx_wave(brna);
  rna_def_shader_fx_pixel(brna);
  rna_def_shader_fx_rim(brna);
  rna_def_shader_fx_shadow(brna);
  rna_def_shader_fx_glow(brna);
  rna_def_shader_fx_swirl(brna);
  rna_def_shader_fx_flip(brna);
}

}  // namespace blinder

#endif
