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

#include "BLD_scene_types.h"
#include "BLD_volume_types.h"

#include "BLK_volume_enums.hh"

#include "BLI_string_utf8_symbols.hh"

#include "BLDT_translation.hh"
struct DummyVolumeGridData;
namespace blinder {

const EnumPropertyItem rna_enum_volume_grid_data_type_items[] = {
    {VOLUME_GRID_BOOLEAN, "BOOLEAN", 0, "Boolean", "Boolean"},
    {VOLUME_GRID_FLOAT, "FLOAT", 0, "Float", "Single precision float"},
    {VOLUME_GRID_DOUBLE, "DOUBLE", 0, "Double", "Double precision"},
    {VOLUME_GRID_INT, "INT", 0, "Integer", "32-bit integer"},
    {VOLUME_GRID_INT64, "INT64", 0, "Integer 64-bit", "64-bit integer"},
    {VOLUME_GRID_MASK, "MASK", 0, "Mask", "No data, boolean mask of active voxels"},
    {VOLUME_GRID_VECTOR_FLOAT, "VECTOR_FLOAT", 0, "Vector", "3D float vector"},
    {VOLUME_GRID_VECTOR_DOUBLE, "VECTOR_DOUBLE", 0, "Double Vector", "3D double vector"},
    {VOLUME_GRID_VECTOR_INT, "VECTOR_INT", 0, "Integer Vector", "3D integer vector"},
    {VOLUME_GRID_POINTS,
     "POINTS",
     0,
     "Points (Unsupported)",
     "Points grid, currently unsupported by volume objects"},
    {VOLUME_GRID_UNKNOWN, "UNKNOWN", 0, "Unknown", "Unsupported data type"},
    {0, nullptr, 0, nullptr, nullptr},
};

}

/**
 * Dummy type used as a stand-in for the actual #VolumeGridData class. Generated RNA callbacks need
 * a C struct as the main "self" argument. The struct does not have to be an actual DNA struct.
 * This dummy struct is used as a placeholder for the callbacks and reinterpreted as the actual
 * VolumeGrid type.
 */
#ifdef BLR_RUNTIME

#  include "BLI_math_base_c.hh"

#  include "BLK_volume.hh"

#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"

#  include "WM_api.hh"
#  include "WM_types.hh"

namespace blinder {

static std::optional<std::string> rna_VolumeRender_path(const PointerRNA * /*ptr*/)
{
  return "render";
}

static std::optional<std::string> rna_VolumeDisplay_path(const PointerRNA * /*ptr*/)
{
  return "display";
}

/* Updates */

static void rna_Volume_update_display(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Volume *volume = id_cast<Volume *>(ptr->owner_id);
  WM_main_add_notifier(NC_GEOM | ND_DATA, volume);
}

static void rna_Volume_update_filepath(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Volume *volume = id_cast<Volume *>(ptr->owner_id);
  BLK_volume_unload(volume);
  DEG_id_tag_update(&volume->id, ID_RECALC_SYNC_TO_EVAL);
  WM_main_add_notifier(NC_GEOM | ND_DATA, volume);
}

static void rna_Volume_update_is_sequence(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  rna_Volume_update_filepath(bmain, scene, ptr);
  DEG_relations_tag_update(bmain);
}

static void rna_Volume_velocity_grid_set(PointerRNA *ptr, const char *value)
{
  Volume *volume = static_cast<Volume *>(ptr->data);
  if (!BLK_volume_set_velocity_grid_by_name(volume, value)) {
    WM_global_reportf(RPT_ERROR, "Could not find grid with name %s", value);
  }
  WM_main_add_notifier(NC_GEOM | ND_DATA, volume);
}

/* Grid */

static void rna_VolumeGrid_name_get(PointerRNA *ptr, char *value)
{
  auto *grid = static_cast<const bke::VolumeGridData *>(ptr->data);
  strcpy(value, bke::volume_grid::get_name(*grid).c_str());
}

static int rna_VolumeGrid_name_length(PointerRNA *ptr)
{
  auto *grid = static_cast<const bke::VolumeGridData *>(ptr->data);
  return bke::volume_grid::get_name(*grid).size();
}

static int rna_VolumeGrid_data_type_get(PointerRNA *ptr)
{
  const auto *grid = static_cast<const bke::VolumeGridData *>(ptr->data);
  return bke::volume_grid::get_type(*grid);
}

static int rna_VolumeGrid_channels_get(PointerRNA *ptr)
{
  const auto *grid = static_cast<const bke::VolumeGridData *>(ptr->data);
  return bke::volume_grid::get_channels_num(bke::volume_grid::get_type(*grid));
}

static void rna_VolumeGrid_matrix_object_get(PointerRNA *ptr, float *value)
{
  auto *grid = static_cast<const bke::VolumeGridData *>(ptr->data);
  *reinterpret_cast<float4x4 *>(value) = bke::volume_grid::get_transform_matrix(*grid);
}

static bool rna_VolumeGrid_is_loaded_get(PointerRNA *ptr)
{
  auto *grid = static_cast<const bke::VolumeGridData *>(ptr->data);
  return bke::volume_grid::is_loaded(*grid);
}

static bool rna_VolumeGrid_load(ID * /*id*/, DummyVolumeGridData *dummy_grid)
{
  auto *grid = reinterpret_cast<const bke::VolumeGridData *>(dummy_grid);
  bke::volume_grid::load(*grid);
  return bke::volume_grid::error_message_from_load(*grid).empty();
}

static void rna_VolumeGrid_unload(ID * /*id*/, DummyVolumeGridData * /*dummy_grid*/)
{
  /* This is handled transparently. The grid is unloaded automatically if it's not used and the
   * memory cache is full. */
}

/* Grids Iterator */

static void rna_Volume_grids_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Volume *volume = static_cast<Volume *>(ptr->data);
  int num_grids = BLK_volume_num_grids(volume);
  iter->internal.count.ptr = volume;
  iter->internal.count.item = 0;
  iter->valid = (iter->internal.count.item < num_grids);
}

static void rna_Volume_grids_next(CollectionPropertyIterator *iter)
{
  Volume *volume = static_cast<Volume *>(iter->internal.count.ptr);
  int num_grids = BLK_volume_num_grids(volume);
  iter->internal.count.item++;
  iter->valid = (iter->internal.count.item < num_grids);
}

static void rna_Volume_grids_end(CollectionPropertyIterator * /*iter*/) {}

static PointerRNA rna_Volume_grids_get(CollectionPropertyIterator *iter)
{
  Volume *volume = static_cast<Volume *>(iter->internal.count.ptr);
  const bke::VolumeGridData *grid = BLK_volume_grid_get(volume, iter->internal.count.item);
  return BLR_pointer_create_with_parent(iter->parent, BLR_VolumeGrid, (void *)grid);
}

static int rna_Volume_grids_length(PointerRNA *ptr)
{
  Volume *volume = static_cast<Volume *>(ptr->data);
  return BLK_volume_num_grids(volume);
}

/* Active Grid */

static void rna_VolumeGrids_active_index_range(
    PointerRNA *ptr, int *min, int *max, int * /*softmin*/, int * /*softmax*/)
{
  Volume *volume = static_cast<Volume *>(ptr->data);
  int num_grids = BLK_volume_num_grids(volume);

  *min = 0;
  *max = max_ii(0, num_grids - 1);
}

static int rna_VolumeGrids_active_index_get(PointerRNA *ptr)
{
  Volume *volume = static_cast<Volume *>(ptr->data);
  int num_grids = BLK_volume_num_grids(volume);
  return clamp_i(volume->active_grid, 0, max_ii(num_grids - 1, 0));
}

static void rna_VolumeGrids_active_index_set(PointerRNA *ptr, int value)
{
  Volume *volume = static_cast<Volume *>(ptr->data);
  volume->active_grid = value;
}

/* Loading */

static bool rna_VolumeGrids_is_loaded_get(PointerRNA *ptr)
{
  Volume *volume = static_cast<Volume *>(ptr->data);
  return BLK_volume_is_loaded(volume);
}

/* Error Message */

static void rna_VolumeGrids_error_message_get(PointerRNA *ptr, char *value)
{
  Volume *volume = static_cast<Volume *>(ptr->data);
  strcpy(value, BLK_volume_grids_error_msg(volume));
}

static int rna_VolumeGrids_error_message_length(PointerRNA *ptr)
{
  Volume *volume = static_cast<Volume *>(ptr->data);
  return strlen(BLK_volume_grids_error_msg(volume));
}

/* Frame Filepath */
static void rna_VolumeGrids_frame_filepath_get(PointerRNA *ptr, char *value)
{
  Volume *volume = static_cast<Volume *>(ptr->data);
  strcpy(value, BLK_volume_grids_frame_filepath(volume));
}

static int rna_VolumeGrids_frame_filepath_length(PointerRNA *ptr)
{
  Volume *volume = static_cast<Volume *>(ptr->data);
  return strlen(BLK_volume_grids_frame_filepath(volume));
}

static bool rna_Volume_load(Volume *volume, Main *bmain)
{
  return BLK_volume_load(volume, bmain);
}

static bool rna_Volume_save(Volume *volume, Main *bmain, ReportList *reports, const char *filepath)
{
  return BLK_volume_save(volume, bmain, reports, filepath);
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_volume_grid(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "VolumeGrid", nullptr);
  BLR_def_struct_sdna(srna, "DummyVolumeGridData");
  BLR_def_struct_ui_text(srna, "Volume Grid", "3D volume grid");
  BLR_def_struct_ui_icon(srna, ICON_VOLUME_DATA);

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_string_funcs(
      prop, "rna_VolumeGrid_name_get", "rna_VolumeGrid_name_length", nullptr);
  BLR_def_property_ui_text(prop, "Name", "Volume grid name");
  BLR_def_struct_name_property(srna, prop);

  prop = BLR_def_property(srna, "data_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_enum_funcs(prop, "rna_VolumeGrid_data_type_get", nullptr, nullptr);
  BLR_def_property_enum_items(prop, rna_enum_volume_grid_data_type_items);
  BLR_def_property_ui_text(prop, "Data Type", "Data type of voxel values");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_VOLUME);

  prop = BLR_def_property(srna, "channels", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_int_funcs(prop, "rna_VolumeGrid_channels_get", nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Channels", "Number of dimensions of the grid data type");

  prop = BLR_def_property(srna, "matrix_object", PROP_FLOAT, PROP_MATRIX);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_multi_array(prop, 2, rna_matrix_dimsize_4x4);
  BLR_def_property_float_funcs(prop, "rna_VolumeGrid_matrix_object_get", nullptr, nullptr);
  BLR_def_property_ui_text(
      prop, "Matrix Object", "Transformation matrix from voxel index to object space");

  prop = BLR_def_property(srna, "is_loaded", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_boolean_funcs(prop, "rna_VolumeGrid_is_loaded_get", nullptr);
  BLR_def_property_ui_text(prop, "Is Loaded", "Grid tree is loaded in memory");
  /* API */
  FunctionRNA *func;
  PropertyRNA *parm;

  func = BLR_def_function(srna, "load", "rna_VolumeGrid_load");
  BLR_def_function_ui_description(func, "Load grid tree from file");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID);
  parm = BLR_def_boolean(func, "success", false, "", "True if grid tree was successfully loaded");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "unload", "rna_VolumeGrid_unload");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID);
  BLR_def_function_ui_description(
      func, "Unload grid tree and voxel data from memory, leaving only metadata");
}

static void rna_def_volume_grids(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *prop;

  BLR_def_property_srna(cprop, "VolumeGrids");
  srna = BLR_def_struct(brna, "VolumeGrids", nullptr);
  BLR_def_struct_sdna(srna, "Volume");
  BLR_def_struct_ui_text(srna, "Volume Grids", "3D volume grids");

  prop = BLR_def_property(srna, "active_index", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_funcs(prop,
                             "rna_VolumeGrids_active_index_get",
                             "rna_VolumeGrids_active_index_set",
                             "rna_VolumeGrids_active_index_range");
  BLR_def_property_ui_text(prop, "Active Grid Index", "Index of active volume grid");
  BLR_def_property_update(prop, 0, "rna_Volume_update_display");

  prop = BLR_def_property(srna, "error_message", PROP_STRING, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_string_funcs(
      prop, "rna_VolumeGrids_error_message_get", "rna_VolumeGrids_error_message_length", nullptr);
  BLR_def_property_ui_text(
      prop, "Error Message", "If loading grids failed, error message with details");

  prop = BLR_def_property(srna, "is_loaded", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_boolean_funcs(prop, "rna_VolumeGrids_is_loaded_get", nullptr);
  BLR_def_property_ui_text(prop, "Is Loaded", "List of grids and metadata are loaded in memory");

  prop = BLR_def_property(srna, "frame", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "runtime->frame");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop,
                           "Frame",
                           "Frame number that volume grids will be loaded at, based on scene time "
                           "and volume parameters");

  prop = BLR_def_property(srna, "frame_filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_string_funcs(prop,
                                "rna_VolumeGrids_frame_filepath_get",
                                "rna_VolumeGrids_frame_filepath_length",
                                nullptr);

  BLR_def_property_ui_text(prop,
                           "Frame File Path",
                           "Volume file used for loading the volume at the current frame. Empty "
                           "if the volume has not be loaded or the frame only exists in memory.");

  /* API */
  FunctionRNA *func;
  PropertyRNA *parm;

  func = BLR_def_function(srna, "load", "rna_Volume_load");
  BLR_def_function_ui_description(func, "Load list of grids and metadata from file");
  BLR_def_function_flag(func, FUNC_USE_MAIN);
  parm = BLR_def_boolean(func, "success", false, "", "True if grid list was successfully loaded");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "unload", "BLK_volume_unload");
  BLR_def_function_ui_description(func, "Unload all grid and voxel data from memory");

  func = BLR_def_function(srna, "save", "rna_Volume_save");
  BLR_def_function_ui_description(func, "Save grids and metadata to file");
  BLR_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_REPORTS);
  parm = BLR_def_string_file_path(func, "filepath", nullptr, 0, "", "File path to save to");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_boolean(func, "success", false, "", "True if grid list was successfully loaded");
  BLR_def_function_return(func, parm);
}

static void rna_def_volume_display(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "VolumeDisplay", nullptr);
  BLR_def_struct_ui_text(srna, "Volume Display", "Volume object display settings for 3D viewport");
  BLR_def_struct_sdna(srna, "VolumeDisplay");
  BLR_def_struct_path_func(srna, "rna_VolumeDisplay_path");

  prop = BLR_def_property(srna, "density", PROP_FLOAT, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_range(prop, 0.00001, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.1, 100.0, 1, 3);
  BLR_def_property_ui_text(prop, "Density", "Thickness of volume display in the viewport");
  BLR_def_property_update(prop, 0, "rna_Volume_update_display");

  static const EnumPropertyItem wireframe_type_items[] = {
      {VOLUME_WIREFRAME_NONE, "NONE", 0, "None", "Don't display volume in wireframe mode"},
      {VOLUME_WIREFRAME_BOUNDS,
       "BOUNDS",
       0,
       "Bounds",
       "Display single bounding box for the entire grid"},
      {VOLUME_WIREFRAME_BOXES,
       "BOXES",
       0,
       "Boxes",
       "Display bounding boxes for nodes in the volume tree"},
      {VOLUME_WIREFRAME_POINTS,
       "POINTS",
       0,
       "Points",
       "Display points for nodes in the volume tree"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem wireframe_detail_items[] = {
      {VOLUME_WIREFRAME_COARSE,
       "COARSE",
       0,
       "Coarse",
       "Display one box or point for each intermediate tree node"},
      {VOLUME_WIREFRAME_FINE,
       "FINE",
       0,
       "Fine",
       "Display box for each leaf node containing 8" BLI_STR_UTF8_MULTIPLICATION_SIGN "8 voxels"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem interpolation_method_items[] = {
      {VOLUME_DISPLAY_INTERP_LINEAR, "LINEAR", 0, "Linear", "Good smoothness and speed"},
      {VOLUME_DISPLAY_INTERP_CUBIC,
       "CUBIC",
       0,
       "Cubic",
       "Smoothed high quality interpolation, but slower"},
      {VOLUME_DISPLAY_INTERP_CLOSEST, "CLOSEST", 0, "Closest", "No interpolation"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem axis_slice_position_items[] = {
      {VOLUME_SLICE_AXIS_AUTO,
       "AUTO",
       0,
       "Auto",
       "Adjust slice direction according to the view direction"},
      {VOLUME_SLICE_AXIS_X, "X", 0, "X", "Slice along the X axis"},
      {VOLUME_SLICE_AXIS_Y, "Y", 0, "Y", "Slice along the Y axis"},
      {VOLUME_SLICE_AXIS_Z, "Z", 0, "Z", "Slice along the Z axis"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "wireframe_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, wireframe_type_items);
  BLR_def_property_ui_text(prop, "Wireframe", "Type of wireframe display");
  BLR_def_property_update(prop, 0, "rna_Volume_update_display");

  prop = BLR_def_property(srna, "wireframe_detail", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, wireframe_detail_items);
  BLR_def_property_ui_text(prop, "Wireframe Detail", "Amount of detail for wireframe display");
  BLR_def_property_update(prop, 0, "rna_Volume_update_display");

  prop = BLR_def_property(srna, "interpolation_method", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, interpolation_method_items);
  BLR_def_property_ui_text(
      prop, "Interpolation", "Interpolation method to use for volumes in solid mode");
  BLR_def_property_update(prop, 0, "rna_Volume_update_display");

  prop = BLR_def_property(srna, "use_slice", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "axis_slice_method", VOLUME_AXIS_SLICE_SINGLE);
  BLR_def_property_ui_text(prop, "Slice", "Perform a single slice of the domain object");
  BLR_def_property_update(prop, 0, "rna_Volume_update_display");

  prop = BLR_def_property(srna, "slice_axis", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, axis_slice_position_items);
  BLR_def_property_ui_text(prop, "Axis", "");
  BLR_def_property_update(prop, 0, "rna_Volume_update_display");

  prop = BLR_def_property(srna, "slice_depth", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_ui_range(prop, 0.0, 1.0, 0.1, 3);
  BLR_def_property_ui_text(prop, "Position", "Position of the slice");
  BLR_def_property_update(prop, 0, "rna_Volume_update_display");
}

static void rna_def_volume_render(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "VolumeRender", nullptr);
  BLR_def_struct_ui_text(srna, "Volume Render", "Volume object render settings");
  BLR_def_struct_sdna(srna, "VolumeRender");
  BLR_def_struct_path_func(srna, "rna_VolumeRender_path");

  static const EnumPropertyItem precision_items[] = {
      {VOLUME_PRECISION_FULL, "FULL", 0, "Full", "Use 32-bit floating-point numbers for all data"},
      {VOLUME_PRECISION_HALF, "HALF", 0, "Half", "Use 16-bit floating-point numbers for all data"},
      {VOLUME_PRECISION_VARIABLE, "VARIABLE", 0, "Variable", "Use variable bit quantization"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "precision", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, precision_items);
  BLR_def_property_ui_text(prop,
                           "Precision",
                           "Specify volume data precision. Lower values reduce memory consumption "
                           "at the cost of detail.");
  BLR_def_property_update(prop, 0, "rna_Volume_update_display");

  static const EnumPropertyItem space_items[] = {
      {VOLUME_SPACE_OBJECT,
       "OBJECT",
       0,
       "Object",
       "Keep volume opacity and detail the same regardless of object scale"},
      {VOLUME_SPACE_WORLD,
       "WORLD",
       0,
       "World",
       "Specify volume step size and density in world space"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "space", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, space_items);
  BLR_def_property_ui_text(
      prop, "Space", "Specify volume density and step size in object or world space");
  BLR_def_property_update(prop, 0, "rna_Volume_update_display");

  prop = BLR_def_property(srna, "step_size", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_range(prop, 0.0, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0, 100.0, 1, 3);
  BLR_def_property_ui_text(prop,
                           "Step Size",
                           "Distance between volume samples. Lower values render more detail at "
                           "the cost of performance. If set to zero, the step size is "
                           "automatically determined based on voxel size.");
  BLR_def_property_update(prop, 0, "rna_Volume_update_display");

  prop = BLR_def_property(srna, "clipping", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "clipping");
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_ui_range(prop, 0.0, 1.0, 0.1, 3);
  BLR_def_property_ui_text(
      prop,
      "Clipping",
      "Value under which voxels are considered empty space to optimize rendering");
  BLR_def_property_update(prop, 0, "rna_Volume_update_display");
}

static void rna_def_volume(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "Volume", "ID");
  BLR_def_struct_ui_text(srna, "Volume", "Volume data-block for 3D volume grids");
  BLR_def_struct_ui_icon(srna, ICON_VOLUME_DATA);

  /* File */
  prop = BLR_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "File Path", "Volume file used by this Volume data-block");
  BLR_def_property_update(prop, 0, "rna_Volume_update_filepath");

  prop = BLR_def_property(srna, "packed_file", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "packedfile");
  BLR_def_property_ui_text(prop, "Packed File", "");

  /* Sequence */
  prop = BLR_def_property(srna, "is_sequence", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "Sequence", "Whether the cache is separated in a series of files");
  BLR_def_property_update(prop, 0, "rna_Volume_update_is_sequence");

  prop = BLR_def_property(srna, "frame_start", PROP_INT, PROP_TIME);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_range(prop, MINAFRAMEF, MAXFRAMEF);
  BLR_def_property_ui_text(
      prop, "Start Frame", "Global starting frame of the sequence, assuming first has a #1");
  BLR_def_property_update(prop, 0, "rna_Volume_update_filepath");

  prop = BLR_def_property(srna, "frame_duration", PROP_INT, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_range(prop, 0, MAXFRAMEF);
  BLR_def_property_ui_text(prop, "Frames", "Number of frames of the sequence to use");
  BLR_def_property_update(prop, 0, "rna_Volume_update_filepath");

  prop = BLR_def_property(srna, "frame_offset", PROP_INT, PROP_NONE);
  BLR_def_property_ui_text(
      prop, "Offset", "Offset the number of the frame to use in the animation");
  BLR_def_property_update(prop, 0, "rna_Volume_update_filepath");

  static const EnumPropertyItem sequence_mode_items[] = {
      {VOLUME_SEQUENCE_CLIP, "CLIP", 0, "Clip", "Hide frames outside the specified frame range"},
      {VOLUME_SEQUENCE_EXTEND,
       "EXTEND",
       0,
       "Extend",
       "Repeat the start frame before, and the end frame after the frame range"},
      {VOLUME_SEQUENCE_REPEAT, "REPEAT", 0, "Repeat", "Cycle the frames in the sequence"},
      {VOLUME_SEQUENCE_PING_PONG,
       "PING_PONG",
       0,
       "Ping-Pong",
       "Repeat the frames, reversing the playback direction every other cycle"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "sequence_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_enum_items(prop, sequence_mode_items);
  BLR_def_property_ui_text(prop, "Sequence Mode", "Sequence playback mode");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_VOLUME);
  BLR_def_property_update(prop, 0, "rna_Volume_update_filepath");

  /* Grids */
  prop = BLR_def_property(srna, "grids", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "VolumeGrid");
  BLR_def_property_ui_text(prop, "Grids", "3D volume grids");
  BLR_def_property_collection_funcs(prop,
                                    "rna_Volume_grids_begin",
                                    "rna_Volume_grids_next",
                                    "rna_Volume_grids_end",
                                    "rna_Volume_grids_get",
                                    "rna_Volume_grids_length",
                                    nullptr,
                                    nullptr,
                                    nullptr);
  rna_def_volume_grids(brna, prop);

  /* Materials */
  prop = BLR_def_property(srna, "materials", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "mat", "totcol");
  BLR_def_property_struct_type(prop, "Material");
  BLR_def_property_ui_text(prop, "Materials", "");
  BLR_def_property_srna(prop, "IDMaterials"); /* see rna_ID.cc */
  BLR_def_property_collection_funcs(prop,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    "rna_IDMaterials_assign_int");

  /* Display */
  prop = BLR_def_property(srna, "display", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "display");
  BLR_def_property_struct_type(prop, "VolumeDisplay");
  BLR_def_property_ui_text(prop, "Display", "Volume display settings for 3D viewport");

  /* Render */
  prop = BLR_def_property(srna, "render", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "render");
  BLR_def_property_struct_type(prop, "VolumeRender");
  BLR_def_property_ui_text(prop, "Render", "Volume render settings for 3D viewport");

  /* Velocity. */
  prop = BLR_def_property(srna, "velocity_grid", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "velocity_grid");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_Volume_velocity_grid_set");
  BLR_def_property_ui_text(
      prop,
      "Velocity Grid",
      "Name of the velocity field, or the base name if the velocity is split into multiple grids");

  prop = BLR_def_property(srna, "velocity_unit", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "velocity_unit");
  BLR_def_property_enum_items(prop, rna_enum_velocity_unit_items);
  BLR_def_property_ui_text(
      prop,
      "Velocity Unit",
      "Define how the velocity vectors are interpreted with regard to time, 'frame' means "
      "the delta time is 1 frame, 'second' means the delta time is 1 / FPS");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_UNIT);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);

  prop = BLR_def_property(srna, "velocity_scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "velocity_scale");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_text(prop, "Velocity Scale", "Factor to control the amount of motion blur");

  /* Scalar grids for velocity. */
  prop = BLR_def_property(srna, "velocity_x_grid", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "runtime->velocity_x_grid");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop,
                           "Velocity X Grid",
                           "Name of the grid for the X axis component of the velocity field if it "
                           "was split into multiple grids");

  prop = BLR_def_property(srna, "velocity_y_grid", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "runtime->velocity_y_grid");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop,
                           "Velocity Y Grid",
                           "Name of the grid for the Y axis component of the velocity field if it "
                           "was split into multiple grids");

  prop = BLR_def_property(srna, "velocity_z_grid", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "runtime->velocity_z_grid");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop,
                           "Velocity Z Grid",
                           "Name of the grid for the Z axis component of the velocity field if it "
                           "was split into multiple grids");

  /* Common */
  rna_def_animdata_common(srna);
}

void BLR_def_volume(BlenderRNA *brna)
{
  rna_def_volume_grid(brna);
  rna_def_volume_display(brna);
  rna_def_volume_render(brna);
  rna_def_volume(brna);
}

}  // namespace blinder

#endif
