/* SPDX-FileCopyrightText: 2016 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include "BLD_cachefile_types.h"
#include "BLD_scene_types.h"

#include "BLDT_translation.hh"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "rna_internal.hh"

namespace blinder {

const EnumPropertyItem rna_enum_velocity_unit_items[] = {
    {CACHEFILE_VELOCITY_UNIT_SECOND, "SECOND", 0, "Second", ""},
    {CACHEFILE_VELOCITY_UNIT_FRAME, "FRAME", 0, "Frame", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

}

#ifdef BLR_RUNTIME

#  include "BLI_listbase.hh"
#  include "BLI_math_base_c.hh"

#  include "BLK_cachefile.hh"
#  include "BLK_context.hh"
#  include "BLK_report.hh"

#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"

#  include "WM_api.hh"
#  include "WM_types.hh"

#  ifdef WITH_ALEMBIC
#    include "ABC_alembic.h"
#  endif

namespace blinder {

static void rna_CacheFile_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  CacheFile *cache_file = static_cast<CacheFile *>(ptr->data);

  DEG_id_tag_update(&cache_file->id, ID_RECALC_SYNC_TO_EVAL);
  WM_main_add_notifier(NC_OBJECT | ND_DRAW, nullptr);
}

static void rna_CacheFileLayer_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  CacheFile *cache_file = id_cast<CacheFile *>(ptr->owner_id);

  DEG_id_tag_update(&cache_file->id, ID_RECALC_SYNC_TO_EVAL);
  WM_main_add_notifier(NC_OBJECT | ND_DRAW, nullptr);
}

static void rna_CacheFile_object_paths_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  CacheFile *cache_file = static_cast<CacheFile *>(ptr->data);
  rna_iterator_listbase_begin(iter, ptr, &cache_file->object_paths, nullptr);
}

static PointerRNA rna_CacheFile_active_layer_get(PointerRNA *ptr)
{
  CacheFile *cache_file = id_cast<CacheFile *>(ptr->owner_id);
  return BLR_pointer_create_with_parent(
      *ptr, BLR_CacheFileLayer, BLK_cachefile_get_active_layer(cache_file));
}

static void rna_CacheFile_active_layer_set(PointerRNA *ptr, PointerRNA value, ReportList *reports)
{
  CacheFile *cache_file = id_cast<CacheFile *>(ptr->owner_id);
  int index = BLI_findindex(&cache_file->layers, value.data);
  if (index == -1) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Layer '%s' not found in object '%s'",
                (static_cast<CacheFileLayer *>(value.data))->filepath,
                cache_file->id.name + 2);
    return;
  }

  cache_file->active_layer = index + 1;
}

static int rna_CacheFile_active_layer_index_get(PointerRNA *ptr)
{
  CacheFile *cache_file = id_cast<CacheFile *>(ptr->owner_id);
  return cache_file->active_layer - 1;
}

static void rna_CacheFile_active_layer_index_set(PointerRNA *ptr, int value)
{
  CacheFile *cache_file = id_cast<CacheFile *>(ptr->owner_id);
  cache_file->active_layer = value + 1;
}

static void rna_CacheFile_active_layer_index_range(
    PointerRNA *ptr, int *min, int *max, int * /*softmin*/, int * /*softmax*/)
{
  CacheFile *cache_file = id_cast<CacheFile *>(ptr->owner_id);

  *min = 0;
  *max = max_ii(0, cache_file->layers.count() - 1);
}

static void rna_CacheFileLayer_hidden_flag_set(PointerRNA *ptr, const bool value)
{
  CacheFileLayer *layer = static_cast<CacheFileLayer *>(ptr->data);

  if (value) {
    layer->flag |= CACHEFILE_LAYER_HIDDEN;
  }
  else {
    layer->flag &= ~CACHEFILE_LAYER_HIDDEN;
  }
}

static CacheFileLayer *rna_CacheFile_layer_new(CacheFile *cache_file,
                                               bContext *C,
                                               ReportList *reports,
                                               const char *filepath)
{
  CacheFileLayer *layer = BLK_cachefile_add_layer(cache_file, filepath);
  if (layer == nullptr) {
    BLK_reportf(
        reports, RPT_ERROR, "Cannot add a layer to CacheFile '%s'", cache_file->id.name + 2);
    return nullptr;
  }

  Depsgraph *depsgraph = CTX_data_ensure_evaluated_depsgraph(C);
  BLK_cachefile_reload(depsgraph, cache_file);
  WM_main_add_notifier(NC_OBJECT | ND_DRAW, nullptr);
  return layer;
}

static void rna_CacheFile_layer_remove(CacheFile *cache_file, bContext *C, PointerRNA *layer_ptr)
{
  CacheFileLayer *layer = static_cast<CacheFileLayer *>(layer_ptr->data);
  BLK_cachefile_remove_layer(cache_file, layer);
  Depsgraph *depsgraph = CTX_data_ensure_evaluated_depsgraph(C);
  BLK_cachefile_reload(depsgraph, cache_file);
  WM_main_add_notifier(NC_OBJECT | ND_DRAW, nullptr);
}

}  // namespace blinder

#else

namespace blinder {

/* cachefile.object_paths */
static void rna_def_alembic_object_path(BlenderRNA *brna)
{
  StructRNA *srna = BLR_def_struct(brna, "CacheObjectPath", nullptr);
  BLR_def_struct_sdna(srna, "CacheObjectPath");
  BLR_def_struct_ui_text(srna, "Object Path", "Path of an object inside of an Alembic archive");
  BLR_def_struct_ui_icon(srna, ICON_NONE);

  BLR_define_lib_overridable(true);

  PropertyRNA *prop = BLR_def_property(srna, "path", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop, "Path", "Object path");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_EDITOR_FILEBROWSER);
  BLR_def_struct_name_property(srna, prop);

  BLR_define_lib_overridable(false);
}

/* cachefile.object_paths */
static void rna_def_cachefile_object_paths(BlenderRNA *brna, PropertyRNA *cprop)
{
  BLR_def_property_srna(cprop, "CacheObjectPaths");
  StructRNA *srna = BLR_def_struct(brna, "CacheObjectPaths", nullptr);
  BLR_def_struct_sdna(srna, "CacheFile");
  BLR_def_struct_ui_text(srna, "Object Paths", "Collection of object paths");
}

static void rna_def_cachefile_layer(BlenderRNA *brna)
{
  StructRNA *srna = BLR_def_struct(brna, "CacheFileLayer", nullptr);
  BLR_def_struct_sdna(srna, "CacheFileLayer");
  BLR_def_struct_ui_text(
      srna,
      "Cache Layer",
      "Layer of the cache, used to load or override data from the first the first layer");

  PropertyRNA *prop = BLR_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_ui_text(prop, "File Path", "Path to the archive");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_update(prop, 0, "rna_CacheFileLayer_update");

  prop = BLR_def_property(srna, "hide_layer", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CACHEFILE_LAYER_HIDDEN);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_CacheFileLayer_hidden_flag_set");
  BLR_def_property_ui_icon(prop, ICON_HIDE_OFF, -1);
  BLR_def_property_ui_text(prop, "Hide Layer", "Do not load data from this layer");
  BLR_def_property_update(prop, 0, "rna_CacheFileLayer_update");
}

static void rna_def_cachefile_layers(BlenderRNA *brna, PropertyRNA *cprop)
{
  BLR_def_property_srna(cprop, "CacheFileLayers");
  StructRNA *srna = BLR_def_struct(brna, "CacheFileLayers", nullptr);
  BLR_def_struct_sdna(srna, "CacheFile");
  BLR_def_struct_ui_text(srna, "Cache Layers", "Collection of cache layers");

  PropertyRNA *prop = BLR_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "CacheFileLayer");
  BLR_def_property_pointer_funcs(
      prop, "rna_CacheFile_active_layer_get", "rna_CacheFile_active_layer_set", nullptr, nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Active Layer", "Active layer of the CacheFile");

  /* Add a layer. */
  FunctionRNA *func = BLR_def_function(srna, "new", "rna_CacheFile_layer_new");
  BLR_def_function_flag(func, FUNC_USE_REPORTS | FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func, "Add a new layer");
  PropertyRNA *parm = BLR_def_string(
      func, "filepath", "File Path", 0, "", "File path to the archive used as a layer");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  /* Return type. */
  parm = BLR_def_pointer(func, "layer", "CacheFileLayer", "", "Newly created layer");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  /* Remove a layer. */
  func = BLR_def_function(srna, "remove", "rna_CacheFile_layer_remove");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func, "Remove an existing layer from the cache file");
  parm = BLR_def_pointer(func, "layer", "CacheFileLayer", "", "Layer to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

static void rna_def_cachefile(BlenderRNA *brna)
{
  StructRNA *srna = BLR_def_struct(brna, "CacheFile", "ID");
  BLR_def_struct_sdna(srna, "CacheFile");
  BLR_def_struct_ui_text(srna, "CacheFile", "");
  BLR_def_struct_ui_icon(srna, ICON_FILE);

  BLR_define_lib_overridable(true);

  PropertyRNA *prop = BLR_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_ui_text(prop, "File Path", "Path to external displacements file");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_update(prop, 0, "rna_CacheFile_update");

  prop = BLR_def_property(srna, "is_sequence", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_ui_text(
      prop, "Sequence", "Whether the cache is separated in a series of files");
  BLR_def_property_update(prop, 0, "rna_CacheFile_update");

  /* ----------------- For Scene time ------------------- */

  prop = BLR_def_property(srna, "override_frame", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_ui_text(prop,
                           "Override Frame",
                           "Whether to use a custom frame for looking up data in the cache file,"
                           " instead of using the current scene frame");
  BLR_def_property_update(prop, 0, "rna_CacheFile_update");

  prop = BLR_def_property(srna, "frame", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "frame");
  BLR_def_property_range(prop, -MAXFRAME, MAXFRAME);
  BLR_def_property_ui_text(prop,
                           "Frame",
                           "The time to use for looking up the data in the cache file,"
                           " or to determine which file to use in a file sequence");
  BLR_def_property_update(prop, 0, "rna_CacheFile_update");

  prop = BLR_def_property(srna, "frame_offset", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "frame_offset");
  BLR_def_property_range(prop, -MAXFRAME, MAXFRAME);
  BLR_def_property_ui_text(prop,
                           "Frame Offset",
                           "Subtracted from the current frame to use for "
                           "looking up the data in the cache file, or to "
                           "determine which file to use in a file sequence");
  BLR_def_property_update(prop, 0, "rna_CacheFile_update");

  /* ----------------- Axis Conversion ----------------- */

  prop = BLR_def_property(srna, "forward_axis", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "forward_axis");
  BLR_def_property_enum_items(prop, rna_enum_object_axis_items);
  BLR_def_property_ui_text(prop, "Forward", "");
  BLR_def_property_update(prop, 0, "rna_CacheFile_update");

  prop = BLR_def_property(srna, "up_axis", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "up_axis");
  BLR_def_property_enum_items(prop, rna_enum_object_axis_items);
  BLR_def_property_ui_text(prop, "Up", "");
  BLR_def_property_update(prop, 0, "rna_CacheFile_update");

  prop = BLR_def_property(srna, "scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "scale");
  BLR_def_property_range(prop, 0.0001f, 1000.0f);
  BLR_def_property_ui_text(
      prop,
      "Scale",
      "Value by which to enlarge or shrink the object with respect to the world's origin"
      " (only applicable through a Transform Cache constraint)");
  BLR_def_property_update(prop, 0, "rna_CacheFile_update");

  /* object paths */
  prop = BLR_def_property(srna, "object_paths", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "object_paths", nullptr);
  BLR_def_property_collection_funcs(prop,
                                    "rna_CacheFile_object_paths_begin",
                                    "rna_iterator_listbase_next",
                                    "rna_iterator_listbase_end",
                                    "rna_iterator_listbase_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_def_property_struct_type(prop, "CacheObjectPath");
  BLR_def_property_srna(prop, "CacheObjectPaths");
  BLR_def_property_ui_text(
      prop, "Object Paths", "Paths of the objects inside the Alembic archive");

  /* ----------------- Alembic Velocity Attribute ----------------- */

  prop = BLR_def_property(srna, "velocity_name", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop,
                           "Velocity Attribute",
                           "Name of the Alembic attribute used for generating motion blur data");
  BLR_def_property_update(prop, 0, "rna_CacheFile_update");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);

  prop = BLR_def_property(srna, "velocity_unit", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "velocity_unit");
  BLR_def_property_enum_items(prop, rna_enum_velocity_unit_items);
  BLR_def_property_ui_text(
      prop,
      "Velocity Unit",
      "Define how the velocity vectors are interpreted with regard to time, 'frame' means "
      "the delta time is 1 frame, 'second' means the delta time is 1 / FPS");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_UNIT);
  BLR_def_property_update(prop, 0, "rna_CacheFile_update");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);

  /* ----------------- Alembic Layers ----------------- */

  prop = BLR_def_property(srna, "layers", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "layers", nullptr);
  BLR_def_property_struct_type(prop, "CacheFileLayer");
  BLR_def_property_override_clear_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(prop, "Cache Layers", "Layers of the cache");
  rna_def_cachefile_layers(brna, prop);

  prop = BLR_def_property(srna, "active_index", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_int_sdna(prop, nullptr, "active_layer");
  BLR_def_property_int_funcs(prop,
                             "rna_CacheFile_active_layer_index_get",
                             "rna_CacheFile_active_layer_index_set",
                             "rna_CacheFile_active_layer_index_range");

  BLR_define_lib_overridable(false);

  rna_def_cachefile_object_paths(brna, prop);

  rna_def_animdata_common(srna);
}

void BLR_def_cachefile(BlenderRNA *brna)
{
  rna_def_cachefile(brna);
  rna_def_alembic_object_path(brna);
  rna_def_cachefile_layer(brna);
}

}  // namespace blinder

#endif
