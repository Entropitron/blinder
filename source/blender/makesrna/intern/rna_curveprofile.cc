/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLD_curve_types.h"
#include "BLD_curveprofile_types.h"

#include "BLR_define.hh"
#include "rna_internal.hh"

#include "BLDT_translation.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#ifdef BLR_RUNTIME

#  include "BLR_access.hh"

#  include "BLK_curveprofile.h"

namespace blinder {

/**
 * Set both handle types for all selected points in the profile-- faster than changing types
 * for many points individually. Also set both handles for the points.
 */
static void rna_CurveProfilePoint_handle_type_set(PointerRNA *ptr, int value)
{
  CurveProfilePoint *point = static_cast<CurveProfilePoint *>(ptr->data);
  CurveProfile *profile = point->profile;

  if (profile) {
    BLK_curveprofile_selected_handle_set(profile, value, value);
    BLK_curveprofile_update(profile, PROF_UPDATE_NONE);
    WM_main_add_notifier(NC_GEOM | ND_DATA, nullptr);
  }
}

static void rna_CurveProfile_clip_set(PointerRNA *ptr, bool value)
{
  CurveProfile *profile = static_cast<CurveProfile *>(ptr->data);

  if (value) {
    profile->flag |= PROF_USE_CLIP;
  }
  else {
    profile->flag &= ~PROF_USE_CLIP;
  }

  BLK_curveprofile_update(profile, PROF_UPDATE_CLIP);
}

static void rna_CurveProfile_sample_straight_set(PointerRNA *ptr, bool value)
{
  CurveProfile *profile = static_cast<CurveProfile *>(ptr->data);

  if (value) {
    profile->flag |= PROF_SAMPLE_STRAIGHT_EDGES;
  }
  else {
    profile->flag &= ~PROF_SAMPLE_STRAIGHT_EDGES;
  }

  BLK_curveprofile_update(profile, PROF_UPDATE_NONE);
}

static void rna_CurveProfile_sample_even_set(PointerRNA *ptr, bool value)
{
  CurveProfile *profile = static_cast<CurveProfile *>(ptr->data);

  if (value) {
    profile->flag |= PROF_SAMPLE_EVEN_LENGTHS;
  }
  else {
    profile->flag &= ~PROF_SAMPLE_EVEN_LENGTHS;
  }

  BLK_curveprofile_update(profile, PROF_UPDATE_NONE);
}

static void rna_CurveProfile_remove_point(CurveProfile *profile,
                                          ReportList *reports,
                                          PointerRNA *point_ptr)
{
  CurveProfilePoint *point = static_cast<CurveProfilePoint *>(point_ptr->data);
  if (BLK_curveprofile_remove_point(profile, point) == false) {
    BLK_report(reports, RPT_ERROR, "Unable to remove path point");
    return;
  }

  point_ptr->invalidate();
}

static void rna_CurveProfile_evaluate(CurveProfile *profile,
                                      ReportList *reports,
                                      float length_portion,
                                      float location[2])
{
  if (!profile->table) {
    BLK_report(reports, RPT_ERROR, "CurveProfile table not initialized, call initialize()");
  }
  BLK_curveprofile_evaluate_length_portion(profile, length_portion, &location[0], &location[1]);
}

static void rna_CurveProfile_initialize(CurveProfile *profile, int segments_len)
{
  BLK_curveprofile_init(profile, short(segments_len));
}

static void rna_CurveProfile_update(CurveProfile *profile)
{
  BLK_curveprofile_update(profile, PROF_UPDATE_REMOVE_DOUBLES | PROF_UPDATE_CLIP);
}

}  // namespace blinder

#else

namespace blinder {

static const EnumPropertyItem prop_handle_type_items[] = {
    {HD_AUTO, "AUTO", ICON_HANDLE_AUTO, "Auto Handle", ""},
    {HD_VECT, "VECTOR", ICON_HANDLE_VECTOR, "Vector Handle", ""},
    {HD_FREE, "FREE", ICON_HANDLE_FREE, "Free Handle", ""},
    {HD_ALIGN, "ALIGN", ICON_HANDLE_ALIGNED, "Aligned Free Handles", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

static void rna_def_curveprofilepoint(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "CurveProfilePoint", nullptr);
  BLR_def_struct_ui_text(srna, "CurveProfilePoint", "Point of a path used to define a profile");

  prop = BLR_def_property(srna, "location", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "x");
  BLR_def_property_array(prop, 2);
  BLR_def_property_ui_text(prop, "Location", "X/Y coordinates of the path point");

  prop = BLR_def_property(srna, "handle_type_1", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "h1");
  BLR_def_property_enum_items(prop, prop_handle_type_items);
  BLR_def_property_enum_funcs(prop, nullptr, "rna_CurveProfilePoint_handle_type_set", nullptr);
  BLR_def_property_ui_text(prop, "First Handle Type", "Path interpolation at this point");

  prop = BLR_def_property(srna, "handle_type_2", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "h2");
  BLR_def_property_enum_items(prop, prop_handle_type_items);
  BLR_def_property_enum_funcs(prop, nullptr, "rna_CurveProfilePoint_handle_type_set", nullptr);
  BLR_def_property_ui_text(prop, "Second Handle Type", "Path interpolation at this point");

  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", PROF_SELECT);
  BLR_def_property_ui_text(prop, "Select", "Selection state of the path point");
}

static void rna_def_curveprofile_points_api(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *parm;
  FunctionRNA *func;

  BLR_def_property_srna(cprop, "CurveProfilePoints");
  srna = BLR_def_struct(brna, "CurveProfilePoints", nullptr);
  BLR_def_struct_sdna(srna, "CurveProfile");
  BLR_def_struct_ui_text(srna, "Profile Point", "Collection of Profile Points");

  func = BLR_def_function(srna, "add", "BLK_curveprofile_insert");
  BLR_def_function_ui_description(func, "Add point to the profile");
  parm = BLR_def_float(func,
                       "x",
                       0.0f,
                       -FLT_MAX,
                       FLT_MAX,
                       "X Position",
                       "X Position for new point",
                       -FLT_MAX,
                       FLT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_float(func,
                       "y",
                       0.0f,
                       -FLT_MAX,
                       FLT_MAX,
                       "Y Position",
                       "Y Position for new point",
                       -FLT_MAX,
                       FLT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "point", "CurveProfilePoint", "", "New point");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_CurveProfile_remove_point");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Delete point from the profile");
  parm = BLR_def_pointer(func, "point", "CurveProfilePoint", "", "Point to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

static void rna_def_curveprofile(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  PropertyRNA *parm;
  FunctionRNA *func;

  static const EnumPropertyItem rna_enum_curveprofile_preset_items[] = {
      {PROF_PRESET_LINE, "LINE", 0, "Line", "Default"},
      {PROF_PRESET_SUPPORTS, "SUPPORTS", 0, "Support Loops", "Loops on each side of the profile"},
      {PROF_PRESET_CORNICE, "CORNICE", 0, "Cornice Molding", ""},
      {PROF_PRESET_CROWN, "CROWN", 0, "Crown Molding", ""},
      {PROF_PRESET_STEPS, "STEPS", 0, "Steps", "A number of steps defined by the segments"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "CurveProfile", nullptr);
  BLR_def_struct_ui_text(srna, "CurveProfile", "Profile Path editor used to build a profile path");

  prop = BLR_def_property(srna, "preset", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "preset");
  BLR_def_property_enum_items(prop, rna_enum_curveprofile_preset_items);
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_MESH);
  BLR_def_property_ui_text(prop, "Preset", "");

  prop = BLR_def_property(srna, "use_clip", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", PROF_USE_CLIP);
  BLR_def_property_ui_text(prop, "Clip", "Force the path view to fit a defined boundary");
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_CurveProfile_clip_set");

  prop = BLR_def_property(srna, "use_sample_straight_edges", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", PROF_SAMPLE_STRAIGHT_EDGES);
  BLR_def_property_ui_text(prop, "Sample Straight Edges", "Sample edges with vector handles");
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_CurveProfile_sample_straight_set");

  prop = BLR_def_property(srna, "use_sample_even_lengths", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", PROF_SAMPLE_EVEN_LENGTHS);
  BLR_def_property_ui_text(prop, "Sample Even Lengths", "Sample edges with even lengths");
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_CurveProfile_sample_even_set");

  func = BLR_def_function(srna, "update", "rna_CurveProfile_update");
  BLR_def_function_ui_description(func, "Refresh internal data, remove doubles and clip points");

  func = BLR_def_function(srna, "reset_view", "BLK_curveprofile_reset_view");
  BLR_def_function_ui_description(func, "Reset the curve profile grid to its clipping size");

  func = BLR_def_function(srna, "initialize", "rna_CurveProfile_initialize");
  parm = BLR_def_int(func,
                     "totsegments",
                     1,
                     1,
                     1000,
                     "",
                     "The number of segment values to"
                     " initialize the segments table with",
                     1,
                     100);
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  BLR_def_function_ui_description(func, "Set the number of display segments and fill tables");

  prop = BLR_def_property(srna, "points", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "path", "path_len");
  BLR_def_property_struct_type(prop, "CurveProfilePoint");
  BLR_def_property_ui_text(prop, "Points", "Profile control points");
  rna_def_curveprofile_points_api(brna, prop);

  prop = BLR_def_property(srna, "segments", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "segments", "segments_len");
  BLR_def_property_struct_type(prop, "CurveProfilePoint");
  BLR_def_property_ui_text(prop, "Segments", "Segments sampled from control points");

  func = BLR_def_function(srna, "evaluate", "rna_CurveProfile_evaluate");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Evaluate the at the given portion of the path length");
  parm = BLR_def_float(func,
                       "length_portion",
                       0.0f,
                       0.0f,
                       1.0f,
                       "Length Portion",
                       "Portion of the path length to travel before evaluation",
                       0.0f,
                       1.0f);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_float_vector(func,
                              "location",
                              2,
                              nullptr,
                              -100.0f,
                              100.0f,
                              "Location",
                              "The location at the given portion of the profile",
                              -100.0f,
                              100.0f);
  BLR_def_function_output(func, parm);
}

void BLR_def_profile(BlenderRNA *brna)
{
  rna_def_curveprofilepoint(brna);
  rna_def_curveprofile(brna);
}

}  // namespace blinder

#endif
