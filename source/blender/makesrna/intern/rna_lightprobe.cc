/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "rna_internal.hh"

#include "BLD_lightprobe_types.h"

#include "WM_types.hh"

#ifdef BLR_RUNTIME

#  include "MEM_guardedalloc.h"

#  include "BLK_main.hh"
#  include "DEG_depsgraph.hh"

#  include "BLD_collection_types.h"
#  include "BLD_object_types.h"

#  include "WM_api.hh"

namespace blinder {

static StructRNA *rna_LightProbe_refine(PointerRNA *ptr)
{
  LightProbe *probe = static_cast<LightProbe *>(ptr->data);
  switch (probe->type) {
    case LIGHTPROBE_TYPE_PLANE:
      return BLR_LightProbePlane;
    case LIGHTPROBE_TYPE_SPHERE:
      return BLR_LightProbeSphere;
    case LIGHTPROBE_TYPE_VOLUME:
      return BLR_LightProbeVolume;
    default:
      return BLR_LightProbe;
  }
}

static void rna_LightProbe_recalc(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  DEG_id_tag_update(ptr->owner_id, ID_RECALC_GEOMETRY);
}

}  // namespace blinder

#else

namespace blinder {

static EnumPropertyItem parallax_type_items[] = {
    {LIGHTPROBE_SHAPE_ELLIPSOID, "ELIPSOID", ICON_NONE, "Sphere", ""},
    {LIGHTPROBE_SHAPE_BOX, "BOX", ICON_NONE, "Box", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

static EnumPropertyItem lightprobe_type_items[] = {
    {LIGHTPROBE_TYPE_SPHERE,
     "SPHERE",
     ICON_LIGHTPROBE_SPHERE,
     "Sphere",
     "Light probe that captures precise lighting from all directions at a single point in space"},
    {LIGHTPROBE_TYPE_PLANE,
     "PLANE",
     ICON_LIGHTPROBE_PLANE,
     "Plane",
     "Light probe that captures incoming light from a single direction on a plane"},
    {LIGHTPROBE_TYPE_VOLUME,
     "VOLUME",
     ICON_LIGHTPROBE_VOLUME,
     "Volume",
     "Light probe that captures low frequency lighting inside a volume"},
    {0, nullptr, 0, nullptr, nullptr},
};

static void rna_def_lightprobe(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "LightProbe", "ID");
  BLR_def_struct_refine_func(srna, "rna_LightProbe_refine");
  BLR_def_struct_ui_text(
      srna, "LightProbe", "Light Probe data-block for lighting capture objects");
  BLR_def_struct_ui_icon(srna, ICON_OUTLINER_DATA_LIGHTPROBE);

  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, lightprobe_type_items);
  BLR_def_property_ui_text(prop, "Type", "Type of light probe");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "clip_start", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "clipsta");
  BLR_def_property_range(prop, 1e-6f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.001f, FLT_MAX, 10, 3);
  BLR_def_property_ui_text(
      prop, "Clip Start", "Probe clip start, below which objects will not appear in reflections");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "show_clip", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LIGHTPROBE_FLAG_SHOW_CLIP_DIST);
  BLR_def_property_ui_text(prop, "Clipping", "Show the clipping distances in the 3D view");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "show_influence", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LIGHTPROBE_FLAG_SHOW_INFLUENCE);
  BLR_def_property_ui_text(prop, "Influence", "Show the influence volume in the 3D view");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "influence_distance", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "distinf");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_text(prop, "Influence Distance", "Influence distance of the probe");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

#  if 1 /* Deprecated: Remove in Blinder 4.5 */
  prop = BLR_def_property(srna, "visibility_buffer_bias", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "vis_bias");
  BLR_def_property_range(prop, 0.001f, 9999.0f);
  BLR_def_property_ui_range(prop, 0.001f, 5.0f, 1.0, 3);
  BLR_def_property_ui_text(
      prop, "Visibility Bias", "Bias for reducing self shadowing (Deprecated)");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "visibility_bleed_bias", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "vis_bleedbias");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop,
                           "Visibility Bleed Bias",
                           "Bias for reducing light-bleed on variance shadow maps (Deprecated)");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "visibility_blur", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "vis_blur");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(
      prop, "Visibility Blur", "Filter size of the visibility blur (Deprecated)");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "visibility_collection", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "Collection");
  BLR_def_property_pointer_sdna(prop, nullptr, "visibility_grp");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(
      prop, "Visibility Collection", "Restrict objects visible for this probe (Deprecated)");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "invert_visibility_collection", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LIGHTPROBE_FLAG_INVERT_GROUP);
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Invert Collection", "Invert visibility collection (Deprecated)");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");
#  endif

  /* Data preview */
  prop = BLR_def_property(srna, "show_data", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LIGHTPROBE_FLAG_SHOW_DATA);
  BLR_def_property_ui_icon(prop, ICON_HIDE_ON, 1);
  BLR_def_property_ui_text(
      prop, "Display Data (Deprecated)", "Deprecated, use use_data_display instead");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "use_data_display", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LIGHTPROBE_FLAG_SHOW_DATA);
  BLR_def_property_ui_text(
      prop, "Display Data", "Display sampled data in the viewport to debug captured light");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "data_display_size", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "data_display_size");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.01f, 1.0f, 1, 3);
  BLR_def_property_ui_text(prop, "Display Data Size", "Viewport display size of the sampled data");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  /* common */
  rna_def_animdata_common(srna);
}

static void rna_def_lightprobe_plane(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "LightProbePlane", "LightProbe");
  BLR_def_struct_sdna(srna, "LightProbe");
  BLR_def_struct_ui_text(
      srna,
      "Planar Probe",
      "Light probe that captures incoming light from a single direction on a plane");
  BLR_def_struct_ui_icon(srna, ICON_LIGHTPROBE_PLANE);

  prop = BLR_def_property(srna, "parallax_distance", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "distpar");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_text(prop,
                           "Parallax Radius",
                           "Amount of parallax to use for reflections on Blended materials or "
                           "Shader To RGB evaluation");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);
}

static void rna_def_lightprobe_sphere(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "LightProbeSphere", "LightProbe");
  BLR_def_struct_sdna(srna, "LightProbe");
  BLR_def_struct_ui_text(
      srna,
      "Spherical Probe",
      "Light probe that captures precise lighting from all directions at a single point in space");
  BLR_def_struct_ui_icon(srna, ICON_LIGHTPROBE_SPHERE);

  prop = BLR_def_property(srna, "influence_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "attenuation_type");
  BLR_def_property_enum_items(prop, parallax_type_items);
  BLR_def_property_ui_text(prop, "Type", "Type of influence volume");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "falloff", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Falloff", "Control how fast the probe influence decreases");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "clip_end", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "clipend");
  BLR_def_property_range(prop, 1e-6f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.001f, FLT_MAX, 10, 3);
  BLR_def_property_ui_text(
      prop, "Clip End", "Probe clip end, beyond which objects will not appear in reflections");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  /* Custom parallax */
  prop = BLR_def_property(srna, "use_custom_parallax", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LIGHTPROBE_FLAG_CUSTOM_PARALLAX);
  BLR_def_property_ui_text(
      prop, "Use Custom Parallax", "Enable custom settings for the parallax correction volume");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "show_parallax", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LIGHTPROBE_FLAG_SHOW_PARALLAX);
  BLR_def_property_ui_text(prop, "Parallax", "Show the parallax correction volume in the 3D view");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "parallax_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, parallax_type_items);
  BLR_def_property_ui_text(prop, "Type", "Type of parallax volume");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "parallax_distance", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "distpar");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_text(prop, "Parallax Radius", "Lowest corner of the parallax bounding box");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);
}

static void rna_def_lightprobe_volume(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "LightProbeVolume", "LightProbe");
  BLR_def_struct_sdna(srna, "LightProbe");
  BLR_def_struct_ui_text(
      srna, "Volume Probe", "Light probe that captures low frequency lighting inside a volume");
  BLR_def_struct_ui_icon(srna, ICON_LIGHTPROBE_VOLUME);

  prop = BLR_def_property(srna, "intensity", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "intensity");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, 3.0f, 1.0, 3);
  BLR_def_property_ui_text(
      prop, "Intensity", "Modify the intensity of the lighting captured by this probe");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  /* Irradiance grid */
  prop = BLR_def_property(srna, "resolution_x", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "grid_resolution_x");
  BLR_def_property_range(prop, 1, 256);
  BLR_def_property_ui_text(
      prop, "Resolution X", "Number of samples along the x axis of the volume");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "resolution_y", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "grid_resolution_y");
  BLR_def_property_range(prop, 1, 256);
  BLR_def_property_ui_text(
      prop, "Resolution Y", "Number of samples along the y axis of the volume");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "resolution_z", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "grid_resolution_z");
  BLR_def_property_range(prop, 1, 256);
  BLR_def_property_ui_text(
      prop, "Resolution Z", "Number of samples along the z axis of the volume");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  /* NOTE: We reuse the same DNA for this property for historical reason, but we want a different
   * name and tooltip for it. */
  prop = BLR_def_property(srna, "capture_distance", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "clipend");
  BLR_def_property_range(prop, 1e-6f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.001f, FLT_MAX, 10, 1);
  BLR_def_property_ui_text(prop,
                           "Capture Distance",
                           "Distance around the probe volume that will be considered "
                           "during the bake");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "normal_bias", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "grid_normal_bias");
  BLR_def_property_ui_text(prop,
                           "Normal Bias",
                           "Offset sampling of the irradiance grid in "
                           "the surface normal direction to reduce light bleeding");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 1, 2);
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "view_bias", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "grid_view_bias");
  BLR_def_property_ui_text(prop,
                           "View Bias",
                           "Offset sampling of the irradiance grid in "
                           "the viewing direction to reduce light bleeding");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 1, 2);
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "facing_bias", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "grid_facing_bias");
  BLR_def_property_ui_text(
      prop, "Facing Bias", "Smoother irradiance interpolation but introduce light bleeding");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 1, 2);
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "bake_samples", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "grid_bake_samples");
  BLR_def_property_ui_text(
      prop, "Bake Samples", "Number of ray directions to evaluate when baking");
  BLR_def_property_range(prop, 1, INT_MAX);
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "surface_bias", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "grid_surface_bias");
  BLR_def_property_ui_text(
      prop, "Surface Offset", "Moves capture points away from surfaces to prevent artifacts");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "escape_bias", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "grid_escape_bias");
  BLR_def_property_ui_text(prop,
                           "Search Distance",
                           "Distance to search for valid capture positions to prevent "
                           "lighting artifacts");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "surfel_density", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "grid_surfel_density");
  BLR_def_property_range(prop, 1, INT_MAX);
  BLR_def_property_ui_text(
      prop,
      "Surfel Resolution",
      "Number of surfels to spawn in one local unit distance (higher values improve quality)");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "validity_threshold", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "grid_validity_threshold");
  BLR_def_property_ui_text(prop,
                           "Validity Threshold",
                           "Ratio of front-facing surface hits under which a grid sample will "
                           "not be considered for lighting");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 1, 2);
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "dilation_threshold", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "grid_dilation_threshold");
  BLR_def_property_ui_text(prop,
                           "Dilation Threshold",
                           "Ratio of front-facing surface hits under which a grid sample will "
                           "reuse neighbors grid sample lighting");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 1, 2);
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "dilation_radius", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "grid_dilation_radius");
  BLR_def_property_ui_text(
      prop,
      "Dilation Radius",
      "Radius in grid sample to search valid grid samples to copy into invalid grid samples");
  BLR_def_property_range(prop, 1.0f, 5.0f);
  BLR_def_property_ui_range(prop, 1.0f, 5.0f, 1, 2);
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "capture_world", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "grid_flag", LIGHTPROBE_GRID_CAPTURE_WORLD);
  BLR_def_property_ui_text(
      prop,
      "Capture World",
      "Bake incoming light from the world instead of just the visibility "
      "for more accurate lighting, but lose correct blending to surrounding irradiance volumes");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "capture_indirect", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "grid_flag", LIGHTPROBE_GRID_CAPTURE_INDIRECT);
  BLR_def_property_ui_text(prop,
                           "Capture Indirect",
                           "Bake light bounces from light sources for more accurate lighting");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "capture_emission", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "grid_flag", LIGHTPROBE_GRID_CAPTURE_EMISSION);
  BLR_def_property_ui_text(
      prop, "Capture Emission", "Bake emissive surfaces for more accurate lighting");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, nullptr);

  prop = BLR_def_property(srna, "clamp_direct", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "grid_clamp_direct");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, FLT_MAX, 1, 2);
  BLR_def_property_ui_text(
      prop, "Clamp Direct", "Clamp the direct lighting intensity to reduce noise (0 to disable)");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");

  prop = BLR_def_property(srna, "clamp_indirect", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "grid_clamp_indirect");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, FLT_MAX, 1, 2);
  BLR_def_property_ui_text(prop,
                           "Clamp Indirect",
                           "Clamp the indirect lighting intensity to reduce noise (0 to disable)");
  BLR_def_property_update(prop, NC_MATERIAL | ND_SHADING, "rna_LightProbe_recalc");
}

void BLR_def_lightprobe(BlenderRNA *brna)
{
  rna_def_lightprobe(brna);
  rna_def_lightprobe_plane(brna);
  rna_def_lightprobe_sphere(brna);
  rna_def_lightprobe_volume(brna);
}

}  // namespace blinder

#endif
