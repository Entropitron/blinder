/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cfloat>
#include <cstdlib>

#include "BLR_define.hh"

#include "BLD_math_rotation_c.hh"

#include "rna_internal.hh"

#include "BLD_world_types.h"

#include "WM_types.hh"

#ifdef BLR_RUNTIME

#  include "BLK_context.hh"
#  include "BLK_layer.hh"
#  include "BLK_main.hh"
#  include "BLK_texture.h"

#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"

#  include "ED_node.hh"

#  include "WM_api.hh"

namespace blinder {

static PointerRNA rna_World_lighting_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_WorldLighting, ptr->owner_id);
}

static PointerRNA rna_World_mist_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_WorldMistSettings, ptr->owner_id);
}

static void rna_World_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  World *wo = id_cast<World *>(ptr->owner_id);

  DEG_id_tag_update(&wo->id, 0);
  WM_main_add_notifier(NC_WORLD | ND_WORLD, wo);
}

#  if 0
static void rna_World_draw_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  World *wo = (World *)ptr->owner_id;

  DEG_id_tag_update(&wo->id, 0);
  WM_main_add_notifier(NC_WORLD | ND_WORLD_DRAW, wo);
}
#  endif

static void rna_World_draw_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  World *wo = id_cast<World *>(ptr->owner_id);

  DEG_id_tag_update(&wo->id, 0);
  WM_main_add_notifier(NC_WORLD | ND_WORLD_DRAW, wo);
  WM_main_add_notifier(NC_OBJECT | ND_DRAW, nullptr);
}

void rna_World_lightgroup_get(PointerRNA *ptr, char *value)
{
  LightgroupMembership *lgm = (id_cast<World *>(ptr->owner_id))->lightgroup;
  char value_buf[sizeof(lgm->name)];
  int len = BLK_lightgroup_membership_get(lgm, value_buf);
  memcpy(value, value_buf, len + 1);
}

int rna_World_lightgroup_length(PointerRNA *ptr)
{
  LightgroupMembership *lgm = (id_cast<World *>(ptr->owner_id))->lightgroup;
  return BLK_lightgroup_membership_length(lgm);
}

void rna_World_lightgroup_set(PointerRNA *ptr, const char *value)
{
  BLK_lightgroup_membership_set(&(id_cast<World *>(ptr->owner_id))->lightgroup, value);
}

bool rna_World_use_nodes_get(PointerRNA * /*ptr*/)
{
  /* #use_nodes is deprecated. Worlds always use nodes. */
  return true;
}

void rna_World_use_nodes_set(PointerRNA * /*ptr*/, bool /*new_value*/)
{
  /* #use_nodes is deprecated. Setting the property has no effect.
   * Note: Users will get a warning through the RNA deprecation warning, so no need to log a
   * warning here. */
}

}  // namespace blinder

#else

namespace blinder {

static const EnumPropertyItem world_probe_resolution_items[] = {
    {LIGHT_PROBE_RESOLUTION_128, "128", 0, "128", ""},
    {LIGHT_PROBE_RESOLUTION_256, "256", 0, "256", ""},
    {LIGHT_PROBE_RESOLUTION_512, "512", 0, "512", ""},
    {LIGHT_PROBE_RESOLUTION_1024, "1024", 0, "1024", ""},
    {LIGHT_PROBE_RESOLUTION_2048, "2048", 0, "2048", ""},
    {LIGHT_PROBE_RESOLUTION_4096, "4096", 0, "4096", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

static void rna_def_lighting(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "WorldLighting", nullptr);
  BLR_def_struct_sdna(srna, "World");
  BLR_def_struct_nested(brna, srna, "World");
  BLR_def_struct_ui_text(srna, "Lighting", "Lighting for a World data-block");

  /* ambient occlusion */
  prop = BLR_def_property(srna, "ao_factor", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "aoenergy");
  BLR_def_property_range(prop, 0, INT_MAX);
  BLR_def_property_ui_range(prop, 0, 1, 0.1, 2);
  BLR_def_property_ui_text(prop, "Factor", "Factor for ambient occlusion blending");
  BLR_def_property_update(prop, 0, "rna_World_update");

  prop = BLR_def_property(srna, "distance", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "aodist");
  BLR_def_property_range(prop, 0, FLT_MAX);
  BLR_def_property_ui_text(
      prop, "Distance", "Length of rays, defines how far away other faces give occlusion effect");
  BLR_def_property_update(prop, 0, "rna_World_update");
}

static void rna_def_world_mist(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem falloff_items[] = {
      {WO_MIST_QUADRATIC, "QUADRATIC", 0, "Quadratic", "Use quadratic progression"},
      {WO_MIST_LINEAR, "LINEAR", 0, "Linear", "Use linear progression"},
      {WO_MIST_INVERSE_QUADRATIC,
       "INVERSE_QUADRATIC",
       0,
       "Inverse Quadratic",
       "Use inverse quadratic progression"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "WorldMistSettings", nullptr);
  BLR_def_struct_sdna(srna, "World");
  BLR_def_struct_nested(brna, srna, "World");
  BLR_def_struct_ui_text(srna, "World Mist", "Mist settings for a World data-block");

  prop = BLR_def_property(srna, "use_mist", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mode", WO_MIST);
  BLR_def_property_ui_text(
      prop, "Use Mist", "Occlude objects with the environment color as they are further away");
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  prop = BLR_def_property(srna, "intensity", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "misi");
  BLR_def_property_range(prop, 0, 1);
  BLR_def_property_ui_text(prop, "Minimum", "Overall minimum intensity of the mist effect");
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  prop = BLR_def_property(srna, "start", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "miststa");
  BLR_def_property_range(prop, 0, FLT_MAX);
  BLR_def_property_ui_range(prop, 0, 10000, 10, 2);
  BLR_def_property_ui_text(
      prop, "Start", "Starting distance of the mist, measured from the camera");
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  prop = BLR_def_property(srna, "depth", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "mistdist");
  BLR_def_property_range(prop, 0, FLT_MAX);
  BLR_def_property_ui_range(prop, 0, 10000, 10, 2);
  BLR_def_property_ui_text(prop, "Depth", "Distance over which the mist effect fades in");
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  prop = BLR_def_property(srna, "height", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "misthi");
  BLR_def_property_range(prop, 0, 100);
  BLR_def_property_ui_text(prop, "Height", "Control how much mist density decreases with height");
  BLR_def_property_update(prop, 0, "rna_World_update");

  prop = BLR_def_property(srna, "falloff", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "mistype");
  BLR_def_property_enum_items(prop, falloff_items);
  BLR_def_property_ui_text(prop, "Falloff", "Type of transition used to fade mist");
  BLR_def_property_update(prop, 0, "rna_World_draw_update");
}

void BLR_def_world(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const float default_world_color[] = {0.05f, 0.05f, 0.05f};

  srna = BLR_def_struct(brna, "World", "ID");
  BLR_def_struct_ui_text(
      srna,
      "World",
      "World data-block describing the environment and ambient lighting of a scene");
  BLR_def_struct_ui_icon(srna, ICON_WORLD_DATA);

  rna_def_animdata_common(srna);

  /* Flags */
  prop = BLR_def_property(srna, "use_eevee_finite_volume", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", WO_USE_EEVEE_FINITE_VOLUME);
  BLR_def_property_ui_text(prop,
                           "Finite Volume",
                           "The world's volume used to be rendered by EEVEE Legacy. Conversion is "
                           "needed for it to render properly.");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);

  /* colors */
  prop = BLR_def_property(srna, "color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_float_sdna(prop, nullptr, "horr");
  BLR_def_property_array(prop, 3);
  BLR_def_property_float_array_default(prop, default_world_color);
  BLR_def_property_ui_text(prop, "Color", "Color of the background");
  // BLR_def_property_update(prop, 0, "rna_World_update");
  /* render-only uses this */
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  /* nested structs */
  prop = BLR_def_property(srna, "light_settings", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "WorldLighting");
  BLR_def_property_pointer_funcs(prop, "rna_World_lighting_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Lighting", "World lighting settings");

  prop = BLR_def_property(srna, "mist_settings", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "WorldMistSettings");
  BLR_def_property_pointer_funcs(prop, "rna_World_mist_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Mist", "World mist settings");

  /* nodes */
  prop = BLR_def_property(srna, "node_tree", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "nodetree");
  BLR_def_property_clear_flag(prop, PROP_PTR_NO_OWNERSHIP);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Node Tree", "Node tree for node based worlds");

  prop = BLR_def_property(srna, "use_nodes", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "use_nodes", 1);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_ui_text(prop, "Use Nodes", "Use shader nodes to render the world");
  BLR_def_property_boolean_funcs(prop, "rna_World_use_nodes_get", "rna_World_use_nodes_set");
  BLR_def_property_deprecated(prop,
                              "Worlds always use nodes. Use World.node_tree instead. "
                              "Setting the property has no effect, and getting it always returns "
                              "True.",
                              500,
                              600);

  /* Lightgroup Membership */
  prop = BLR_def_property(srna, "lightgroup", PROP_STRING, PROP_NONE);
  BLR_def_property_string_funcs(
      prop, "rna_World_lightgroup_get", "rna_World_lightgroup_length", "rna_World_lightgroup_set");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Lightgroup", "Lightgroup that the world belongs to");
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  /* Reflection Probe Baking. */
  prop = BLR_def_property(srna, "probe_resolution", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "probe_resolution");
  BLR_def_property_enum_items(prop, world_probe_resolution_items);
  BLR_def_property_ui_text(prop, "Resolution", "Resolution when baked to a texture");
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  prop = BLR_def_property(srna, "sun_threshold", PROP_FLOAT, PROP_NONE);
  BLR_def_property_ui_text(prop,
                           "Sun Threshold",
                           "If non-zero, the maximum value for world contribution that will be "
                           "recorded inside the world light probe. The excess contribution is "
                           "converted to a sun light. This reduces the light bleeding caused by "
                           "very bright light sources.");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  prop = BLR_def_property(srna, "sun_angle", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_range(prop, DEG2RADF(0.0f), DEG2RADF(180.0f));
  BLR_def_property_ui_text(
      prop, "Sun Angle", "Angular diameter of the Sun as seen from the Earth");
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  prop = BLR_def_property(srna, "use_sun_shadow", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", WO_USE_SUN_SHADOW);
  BLR_def_property_ui_text(prop, "Use Shadow", "Enable sun shadow casting");
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  prop = BLR_def_property(srna, "sun_shadow_maximum_resolution", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0001f, 0.020f, 0.05f, 4);
  BLR_def_property_ui_text(prop,
                           "Shadows Resolution Limit",
                           "Maximum size of a shadow map pixel. Higher values use less memory at "
                           "the cost of shadow quality.");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  prop = BLR_def_property(srna, "sun_shadow_filter_radius", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, 5.0f, 1.0f, 2);
  BLR_def_property_ui_text(
      prop, "Shadow Filter Radius", "Blur shadow aliasing using Percentage Closer Filtering");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  prop = BLR_def_property(srna, "use_sun_shadow_jitter", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", WO_USE_SUN_SHADOW_JITTER);
  BLR_def_property_ui_text(
      prop,
      "Shadow Jitter",
      "Enable jittered soft shadows to increase shadow precision (disabled in viewport unless "
      "enabled in the render settings). Has a high performance impact.");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  prop = BLR_def_property(srna, "sun_shadow_jitter_overblur", PROP_FLOAT, PROP_PERCENTAGE);
  BLR_def_property_range(prop, 0.0f, 100.0f);
  BLR_def_property_ui_range(prop, 0.0f, 20.0f, 10.0f, 0);
  BLR_def_property_ui_text(
      prop,
      "Shadow Jitter Overblur",
      "Apply shadow tracing to each jittered sample to reduce under-sampling artifacts");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_update(prop, 0, "rna_World_draw_update");

  rna_def_lighting(brna);
  rna_def_world_mist(brna);
}

}  // namespace blinder

#endif
