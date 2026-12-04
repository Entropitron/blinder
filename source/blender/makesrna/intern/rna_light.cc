/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLI_math_rotation_c.hh"

#include "BLDT_translation.hh"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"
#include "BLR_types.hh"
#include "rna_internal.hh"

#include "BLD_light_types.h"

#include "IMB_colormanagement.hh"

#ifdef BLR_RUNTIME

#  include "MEM_guardedalloc.h"

#  include "BLI_math_matrix_types.hh"

#  include "BLK_context.hh"
#  include "BLK_light.h"
#  include "BLK_main.hh"
#  include "BLK_texture.h"

#  include "DEG_depsgraph.hh"

#  include "NOD_defaults.hh"

#  include "WM_api.hh"
#  include "WM_types.hh"

#  include "ED_node.hh"

namespace blinder {

static StructRNA *rna_Light_refine(PointerRNA *ptr)
{
  Light *la = static_cast<Light *>(ptr->data);

  switch (la->type) {
    case LA_LOCAL:
      return BLR_PointLight;
    case LA_SUN:
      return BLR_SunLight;
    case LA_SPOT:
      return BLR_SpotLight;
    case LA_AREA:
      return BLR_AreaLight;
    default:
      return BLR_Light;
  }
}

static void rna_Light_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Light *la = id_cast<Light *>(ptr->owner_id);

  DEG_id_tag_update(&la->id, 0);
  WM_main_add_notifier(NC_LAMP | ND_LIGHTING, la);
}

static void rna_Light_draw_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Light *la = id_cast<Light *>(ptr->owner_id);

  DEG_id_tag_update(&la->id, 0);
  WM_main_add_notifier(NC_LAMP | ND_LIGHTING_DRAW, la);
}

static bool rna_Light_use_nodes_get(PointerRNA * /*ptr*/)
{
  /* #use_nodes is deprecated. All lights now use nodes. */
  return true;
}

static void rna_Light_use_nodes_set(PointerRNA * /*ptr*/, bool /*new_value*/)
{
  /* #use_nodes is deprecated. Setting the property has no effect.
   * Note: Users will get a warning through the RNA deprecation warning, so no need to log a
   * warning here. */
  return;
}

static void rna_Light_temperature_color_get(PointerRNA *ptr, float *color)
{
  Light *la = static_cast<Light *>(ptr->data);

  if (la->mode & LA_USE_TEMPERATURE) {
    float rgb[4];
    IMB_colormanagement_blackbody_temperature_to_rgb(rgb, la->temperature);

    color[0] = rgb[0];
    color[1] = rgb[1];
    color[2] = rgb[2];
  }
  else {
    copy_v3_fl(color, 1.0f);
  }
}

static float rna_Light_area(Light *light, const float matrix_world[16])
{
  float4x4 mat(matrix_world);
  return BLK_light_area(*light, mat);
}

}  // namespace blinder

#else

namespace blinder {

/* NOTE(@dingto): Don't define icons here,
 * so they don't show up in the Light UI (properties editor). */

const EnumPropertyItem rna_enum_light_type_items[] = {
    {LA_LOCAL, "POINT", 0, "Point", "Omnidirectional point light source"},
    {LA_SUN, "SUN", 0, "Sun", "Constant direction parallel ray light source"},
    {LA_SPOT, "SPOT", 0, "Spot", "Directional cone light source"},
    {LA_AREA, "AREA", 0, "Area", "Directional area light source"},
    {0, nullptr, 0, nullptr, nullptr},
};

static void rna_def_light_api(StructRNA *srna)
{
  FunctionRNA *func = BLR_def_function(srna, "area", "rna_Light_area");
  BLR_def_function_ui_description(func,
                                  "Compute light area based on type and shape. The normalize "
                                  "option divides light intensity by this area");
  PropertyRNA *parm = BLR_def_property(func, "matrix_world", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_multi_array(parm, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_ui_text(parm, "", "Object to world space transformation matrix");
  parm = BLR_def_property(func, "area", PROP_FLOAT, PROP_NONE);
  BLR_def_function_return(func, parm);
}

static void rna_def_light(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  static const float default_color[4] = {1.0f, 1.0f, 1.0f, 1.0f};

  srna = BLR_def_struct(brna, "Light", "ID");
  BLR_def_struct_sdna(srna, "Light");
  BLR_def_struct_refine_func(srna, "rna_Light_refine");
  BLR_def_struct_ui_text(srna, "Light", "Light data-block for lighting a scene");
  BLR_def_struct_translation_context(srna, BLDT_I18NCONTEXT_ID_LIGHT);
  BLR_def_struct_ui_icon(srna, ICON_LIGHT_DATA);

  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_light_type_items);
  BLR_def_property_ui_text(prop, "Type", "Type of light");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_LIGHT);
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "use_temperature", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mode", LA_USE_TEMPERATURE);
  BLR_def_property_ui_text(
      prop, "Use Temperature", "Use blackbody temperature to define a natural light color");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_LIGHT);
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  prop = BLR_def_property(srna, "color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_float_sdna(prop, nullptr, "r");
  BLR_def_property_array(prop, 3);
  BLR_def_property_float_array_default(prop, default_color);
  BLR_def_property_ui_text(prop, "Color", "Light color");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  prop = BLR_def_property(srna, "temperature", PROP_FLOAT, PROP_COLOR_TEMPERATURE);
  BLR_def_property_float_sdna(prop, nullptr, "temperature");
  BLR_def_property_range(prop, 800.0f, 20000.0f);
  BLR_def_property_ui_range(prop, 800.0f, 20000.0f, 400.0f, 1);
  BLR_def_property_ui_text(prop, "Temperature", "Light color temperature in Kelvin");
  BLR_def_property_update(prop, 0, "rna_Light_update");

  BLR_define_lib_overridable(false);

  /* Excluded from being overridable because it's a read-only property with a
   * dynamically-generated value based on the 'temperature' property above. */
  prop = BLR_def_property(srna, "temperature_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_array(prop, 3);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_float_funcs(prop, "rna_Light_temperature_color_get", nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Temperature Color", "Color from Temperature");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "specular_factor", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "spec_fac");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 0.01, 2);
  BLR_def_property_ui_text(prop, "Specular Factor", "Specular reflection multiplier");
  BLR_def_property_update(prop, 0, "rna_Light_update");

  prop = BLR_def_property(srna, "diffuse_factor", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "diff_fac");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 0.01, 2);
  BLR_def_property_ui_text(prop, "Diffuse Factor", "Diffuse reflection multiplier");
  BLR_def_property_update(prop, 0, "rna_Light_update");

  prop = BLR_def_property(srna, "transmission_factor", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "transmission_fac");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 0.01, 2);
  BLR_def_property_ui_text(prop, "Transmission Factor", "Transmission light multiplier");
  BLR_def_property_update(prop, 0, "rna_Light_update");

  prop = BLR_def_property(srna, "volume_factor", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "volume_fac");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 0.01, 2);
  BLR_def_property_ui_text(prop, "Volume Factor", "Volume light multiplier");
  BLR_def_property_update(prop, 0, "rna_Light_update");

  prop = BLR_def_property(srna, "use_custom_distance", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mode", LA_CUSTOM_ATTENUATION);
  BLR_def_property_ui_text(prop,
                           "Custom Attenuation",
                           "Use custom attenuation distance instead of global light threshold");
  BLR_def_property_update(prop, 0, "rna_Light_update");

  prop = BLR_def_property(srna, "cutoff_distance", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "att_dist");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.01f, 100.0f, 1.0, 2);
  BLR_def_property_ui_text(
      prop, "Cutoff Distance", "Distance at which the light influence will be set to 0");
  BLR_def_property_update(prop, 0, "rna_Light_update");

  prop = BLR_def_property(srna, "use_shadow", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mode", LA_SHADOW);
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  prop = BLR_def_property(srna, "exposure", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_default(prop, 0.0f);
  BLR_def_property_range(prop, -32.0f, 32.0f);
  BLR_def_property_ui_range(prop, -10.0f, 10.0f, 1, 3);
  BLR_def_property_ui_text(
      prop,
      "Exposure",
      "Scales the power of the light exponentially, multiplying the intensity by 2^exposure");
  BLR_def_property_update(prop, 0, "rna_Light_update");

  prop = BLR_def_property(srna, "normalize", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "mode", LA_UNNORMALIZED);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop,
                           "Normalize",
                           "Normalize intensity by light area, for consistent total light "
                           "output regardless of size and shape");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  BLR_define_lib_overridable(false);

  /* nodes */
  prop = BLR_def_property(srna, "node_tree", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "nodetree");
  BLR_def_property_clear_flag(prop, PROP_PTR_NO_OWNERSHIP);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Node Tree", "Node tree for node based lights");

  prop = BLR_def_property(srna, "use_nodes", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "use_nodes", 1);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Use Nodes", "Use shader nodes to render the light");
  BLR_def_property_boolean_funcs(prop, "rna_Light_use_nodes_get", "rna_Light_use_nodes_set");
  BLR_def_property_deprecated(prop,
                              "Unused but kept for compatibility reasons. Setting the property "
                              "has no effect, and getting it always returns True.",
                              501,
                              600);

  /* common */
  rna_def_animdata_common(srna);
  rna_def_light_api(srna);
}

static void rna_def_light_energy(StructRNA *srna, const short light_type)
{
  PropertyRNA *prop;

  BLR_define_lib_overridable(true);

  switch (light_type) {
    case LA_SUN: {
      /* Distant light strength has no unit defined,
       * it's proportional to 'watt/m^2' and is not sensitive to scene unit scale. */
      prop = BLR_def_property(srna, "energy", PROP_FLOAT, PROP_NONE);
      BLR_def_property_ui_range(prop, 0.0f, 10.0f, 1, 3);
      BLR_def_property_ui_text(
          prop, "Strength", "Sunlight strength in watts per meter squared (W/m²)");
      BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_LIGHT);
      BLR_def_property_update(prop, 0, "rna_Light_draw_update");
      break;
    }
    case LA_SPOT: {
      /* Lights with a location have radiometric power in Watts,
       * which is sensitive to scene unit scale. */
      prop = BLR_def_property(srna, "energy", PROP_FLOAT, PROP_NONE);
      BLR_def_property_ui_range(prop, 0.0f, 1000000.0f, 10, 3);
      BLR_def_property_ui_text(
          prop,
          "Power",
          "The energy this light would emit over its entire area "
          "if it wasn't limited by the spot angle, in units of radiant power (W)");
      BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_LIGHT);
      BLR_def_property_update(prop, 0, "rna_Light_draw_update");
      break;
    }
    default: {
      /* Lights with a location have radiometric power in Watts,
       * which is sensitive to scene unit scale. */
      prop = BLR_def_property(srna, "energy", PROP_FLOAT, PROP_NONE);
      BLR_def_property_ui_range(prop, 0.0f, 1000000.0f, 10, 3);
      BLR_def_property_ui_text(prop,
                               "Power",
                               "Light energy emitted over the entire area of the light in all "
                               "directions, in units of radiant power (W)");
      BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_LIGHT);
      BLR_def_property_update(prop, 0, "rna_Light_draw_update");
      break;
    }
  }

  BLR_define_lib_overridable(false);
}

static void rna_def_light_shadow(StructRNA *srna, bool sun)
{
  PropertyRNA *prop;

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "shadow_buffer_clip_start", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "clipsta");
  BLR_def_property_range(prop, 1e-6f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.001f, FLT_MAX, 10, 3);
  BLR_def_property_ui_text(prop,
                           "Shadow Buffer Clip Start",
                           "Shadow map clip start, below which objects will not generate shadows");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  prop = BLR_def_property(srna, "shadow_soft_size", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "radius");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0, 100, 0.1, 3);
  BLR_def_property_ui_text(
      prop, "Shadow Soft Size", "Light size for ray shadow sampling (Raytraced shadows)");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  /* Eevee */
  prop = BLR_def_property(srna, "shadow_filter_radius", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, 5.0f, 1.0f, 2);
  BLR_def_property_ui_text(
      prop, "Shadow Filter Radius", "Blur shadow aliasing using Percentage Closer Filtering");
  BLR_def_property_update(prop, 0, "rna_Light_update");

  prop = BLR_def_property(srna, "shadow_maximum_resolution", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0001f, 0.020f, 0.05f, 4);
  BLR_def_property_ui_text(prop,
                           "Shadows Resolution Limit",
                           "Minimum size of a shadow map pixel. Higher values use less memory at "
                           "the cost of shadow quality.");
  BLR_def_property_update(prop, 0, "rna_Light_update");

  prop = BLR_def_property(srna, "use_shadow_jitter", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mode", LA_SHADOW_JITTER);
  BLR_def_property_ui_text(
      prop,
      "Shadow Jitter",
      "Enable jittered soft shadows to increase shadow precision (disabled in viewport unless "
      "enabled in the render settings). Has a high performance impact.");
  BLR_def_property_update(prop, 0, "rna_Light_update");

  prop = BLR_def_property(srna, "shadow_jitter_overblur", PROP_FLOAT, PROP_PERCENTAGE);
  BLR_def_property_range(prop, 0.0f, 100.0f);
  BLR_def_property_ui_range(prop, 0.0f, 20.0f, 10.0f, 0);
  BLR_def_property_ui_text(
      prop,
      "Shadow Jitter Overblur",
      "Apply shadow tracing to each jittered sample to reduce under-sampling artifacts");
  BLR_def_property_update(prop, 0, "rna_Light_update");

  if (sun) {
    prop = BLR_def_property(srna, "shadow_cascade_max_distance", PROP_FLOAT, PROP_DISTANCE);
    BLR_def_property_float_sdna(prop, nullptr, "cascade_max_dist");
    BLR_def_property_range(prop, 0.0f, FLT_MAX);
    BLR_def_property_ui_text(prop,
                             "Cascade Max Distance",
                             "End distance of the cascaded shadow map (only in perspective view)");
    BLR_def_property_update(prop, 0, "rna_Light_update");

    prop = BLR_def_property(srna, "shadow_cascade_count", PROP_INT, PROP_NONE);
    BLR_def_property_int_sdna(prop, nullptr, "cascade_count");
    BLR_def_property_range(prop, 1, 4);
    BLR_def_property_ui_text(
        prop, "Cascade Count", "Number of texture used by the cascaded shadow map");
    BLR_def_property_update(prop, 0, "rna_Light_update");

    prop = BLR_def_property(srna, "shadow_cascade_exponent", PROP_FLOAT, PROP_FACTOR);
    BLR_def_property_float_sdna(prop, nullptr, "cascade_exponent");
    BLR_def_property_range(prop, 0.0f, 1.0f);
    BLR_def_property_ui_text(prop,
                             "Exponential Distribution",
                             "Higher value increase resolution towards the viewpoint");
    BLR_def_property_update(prop, 0, "rna_Light_update");

    prop = BLR_def_property(srna, "shadow_cascade_fade", PROP_FLOAT, PROP_FACTOR);
    BLR_def_property_float_sdna(prop, nullptr, "cascade_fade");
    BLR_def_property_range(prop, 0.0f, 1.0f);
    BLR_def_property_ui_text(
        prop, "Cascade Fade", "How smooth is the transition between each cascade");
    BLR_def_property_update(prop, 0, "rna_Light_update");
  }
  else {
    prop = BLR_def_property(srna, "use_absolute_resolution", PROP_BOOLEAN, PROP_NONE);
    BLR_def_property_boolean_sdna(prop, nullptr, "mode", LA_SHAD_RES_ABSOLUTE);
    BLR_def_property_ui_text(prop,
                             "Absolute Resolution Limit",
                             "Limit the resolution at 1 unit from the light origin instead of "
                             "relative to the shadowed pixel");
    BLR_def_property_update(prop, 0, "rna_Light_update");
  }

  BLR_define_lib_overridable(false);
}

static void rna_def_point_light(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "PointLight", "Light");
  BLR_def_struct_sdna(srna, "Light");
  BLR_def_struct_ui_text(srna, "Point Light", "Omnidirectional point Light");
  BLR_def_struct_ui_icon(srna, ICON_LIGHT_POINT);

  PropertyRNA *prop;
  prop = BLR_def_property(srna, "use_soft_falloff", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mode", LA_USE_SOFT_FALLOFF);
  BLR_def_property_ui_text(
      prop,
      "Soft Falloff",
      "Apply falloff to avoid sharp edges when the light geometry intersects with other objects");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  rna_def_light_energy(srna, LA_LOCAL);
  rna_def_light_shadow(srna, false);
}

static void rna_def_area_light(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem prop_areashape_items[] = {
      {LA_AREA_SQUARE, "SQUARE", 0, "Square", ""},
      {LA_AREA_RECT, "RECTANGLE", 0, "Rectangle", ""},
      {LA_AREA_DISK, "DISK", 0, "Disk", ""},
      {LA_AREA_ELLIPSE, "ELLIPSE", 0, "Ellipse", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "AreaLight", "Light");
  BLR_def_struct_sdna(srna, "Light");
  BLR_def_struct_ui_text(srna, "Area Light", "Directional area Light");
  BLR_def_struct_ui_icon(srna, ICON_LIGHT_AREA);

  rna_def_light_energy(srna, LA_AREA);
  rna_def_light_shadow(srna, false);

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "shape", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "area_shape");
  BLR_def_property_enum_items(prop, prop_areashape_items);
  BLR_def_property_ui_text(prop, "Shape", "Shape of the area Light");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  prop = BLR_def_property(srna, "size", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "area_size");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0, 100, 0.1, 3);
  BLR_def_property_ui_text(
      prop, "Size", "Size of the area of the area light, X direction size for rectangle shapes");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  prop = BLR_def_property(srna, "size_y", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "area_sizey");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0, 100, 0.1, 3);
  BLR_def_property_ui_text(
      prop,
      "Size Y",
      "Size of the area of the area light in the Y direction for rectangle shapes");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  prop = BLR_def_property(srna, "spread", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "area_spread");
  BLR_def_property_range(prop, DEG2RADF(0.0f), DEG2RADF(180.0f));
  BLR_def_property_ui_text(
      prop,
      "Spread",
      "How widely the emitted light fans out, as in the case of a gridded softbox");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  BLR_define_lib_overridable(false);
}

static void rna_def_spot_light(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "SpotLight", "Light");
  BLR_def_struct_sdna(srna, "Light");
  BLR_def_struct_ui_text(srna, "Spot Light", "Directional cone Light");
  BLR_def_struct_ui_icon(srna, ICON_LIGHT_SPOT);

  rna_def_light_energy(srna, LA_SPOT);
  rna_def_light_shadow(srna, false);

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "use_square", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mode", LA_SQUARE);
  BLR_def_property_ui_text(prop, "Square", "Cast a square spot light shape");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  prop = BLR_def_property(srna, "spot_blend", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "spotblend");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Spot Blend", "The softness of the spotlight edge");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  prop = BLR_def_property(srna, "spot_size", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "spotsize");
  BLR_def_property_range(prop, DEG2RADF(1.0f), DEG2RADF(180.0f));
  BLR_def_property_ui_text(prop, "Beam Angle", "Angular diameter of the spotlight beam");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  prop = BLR_def_property(srna, "show_cone", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mode", LA_SHOW_CONE);
  BLR_def_property_ui_text(
      prop,
      "Show Cone",
      "Display transparent cone in 3D view to visualize which objects are contained in it");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  prop = BLR_def_property(srna, "use_soft_falloff", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mode", LA_USE_SOFT_FALLOFF);
  BLR_def_property_ui_text(
      prop,
      "Soft Falloff",
      "Apply falloff to avoid sharp edges when the light geometry intersects with other objects");
  BLR_def_property_update(prop, 0, "rna_Light_draw_update");

  BLR_define_lib_overridable(false);
}

static void rna_def_sun_light(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "SunLight", "Light");
  BLR_def_struct_sdna(srna, "Light");
  BLR_def_struct_ui_text(srna, "Sun Light", "Constant direction parallel ray Light");
  BLR_def_struct_ui_icon(srna, ICON_LIGHT_SUN);

  prop = BLR_def_property(srna, "angle", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "sun_angle");
  BLR_def_property_range(prop, DEG2RADF(0.0f), DEG2RADF(180.0f));
  BLR_def_property_ui_text(prop, "Angle", "Angular diameter of the Sun as seen from the Earth");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_update(prop, 0, "rna_Light_update");

  rna_def_light_energy(srna, LA_SUN);
  rna_def_light_shadow(srna, true);
}

void BLR_def_light(BlenderRNA *brna)
{
  rna_def_light(brna);
  rna_def_point_light(brna);
  rna_def_area_light(brna);
  rna_def_spot_light(brna);
  rna_def_sun_light(brna);
}

}  // namespace blinder

#endif
