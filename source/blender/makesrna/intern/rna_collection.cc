/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLK_file_handler.hh"

#include "BLD_collection_types.h"

#include "BLD_path_utils.hh"
#include "BLD_utildefines.hh"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "rna_internal.hh"

#include "WM_types.hh"

namespace blinder {

const EnumPropertyItem rna_enum_collection_color_items[] = {
    {COLLECTION_COLOR_NONE, "NONE", ICON_X, "None", "Assign no color tag to the collection"},
    {COLLECTION_COLOR_01, "COLOR_01", ICON_COLLECTION_COLOR_01, "Color 01", ""},
    {COLLECTION_COLOR_02, "COLOR_02", ICON_COLLECTION_COLOR_02, "Color 02", ""},
    {COLLECTION_COLOR_03, "COLOR_03", ICON_COLLECTION_COLOR_03, "Color 03", ""},
    {COLLECTION_COLOR_04, "COLOR_04", ICON_COLLECTION_COLOR_04, "Color 04", ""},
    {COLLECTION_COLOR_05, "COLOR_05", ICON_COLLECTION_COLOR_05, "Color 05", ""},
    {COLLECTION_COLOR_06, "COLOR_06", ICON_COLLECTION_COLOR_06, "Color 06", ""},
    {COLLECTION_COLOR_07, "COLOR_07", ICON_COLLECTION_COLOR_07, "Color 07", ""},
    {COLLECTION_COLOR_08, "COLOR_08", ICON_COLLECTION_COLOR_08, "Color 08", ""},
    {0, nullptr, 0, nullptr, nullptr},
};
/* Minus 1 for NONE & 1 for the nullptr sentinel. */
BLD_STATIC_ASSERT(ARRAY_SIZE(rna_enum_collection_color_items) - 2 == COLLECTION_COLOR_TOT,
                  "Collection color total is an invalid size");

}  // namespace blinder

#ifdef BLR_RUNTIME

#  include <string>

#  include <fmt/format.h>

#  include "BLD_object_types.h"
#  include "BLD_scene_types.h"

#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"
#  include "DEG_depsgraph_query.hh"

#  include "BLD_listbase.hh"

#  include "BLK_collection.hh"
#  include "BLK_global.hh"
#  include "BLK_idprop.hh"
#  include "BLK_layer.hh"
#  include "BLK_lib_id.hh"
#  include "BLK_library.hh"
#  include "BLK_report.hh"

#  include "BLDT_translation.hh"

#  include "WM_api.hh"

#  include "BLR_access.hh"

namespace blinder {

static void rna_Collection_all_objects_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Collection *collection = static_cast<Collection *>(ptr->data);
  ListBaseT<Base> collection_objects = BLK_collection_object_cache_get(collection);
  rna_iterator_listbase_begin(iter, ptr, &collection_objects, nullptr);
}

static PointerRNA rna_Collection_all_objects_get(CollectionPropertyIterator *iter)
{
  ListBaseIterator *internal = &iter->internal.listbase;

  /* we are actually iterating a ObjectBase list, so override get */
  Base *base = reinterpret_cast<Base *>(internal->link);
  return BLR_id_pointer_create(&base->object->id);
}

static void rna_Collection_objects_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Collection *collection = static_cast<Collection *>(ptr->data);
  rna_iterator_listbase_begin(iter, ptr, &collection->gobject, nullptr);
}

static PointerRNA rna_Collection_objects_get(CollectionPropertyIterator *iter)
{
  ListBaseIterator *internal = &iter->internal.listbase;

  /* we are actually iterating a ObjectBase list, so override get */
  CollectionObject *cob = reinterpret_cast<CollectionObject *>(internal->link);
  return BLR_id_pointer_create(&cob->ob->id);
}

static bool rna_collection_objects_edit_check(Collection *collection,
                                              ReportList *reports,
                                              Object *object)
{
  if (!DEG_is_original(collection)) {
    BLK_reportf(
        reports, RPT_ERROR, "Collection '%s' is not an original ID", collection->id.name + 2);
    return false;
  }
  if (!DEG_is_original(object)) {
    BLK_reportf(reports, RPT_ERROR, "Collection '%s' is not an original ID", object->id.name + 2);
    return false;
  }

  std::string reason;
  if (!BLK_collection_is_content_editable(collection, &reason)) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Could not (un)link the object '%s'. %s",
                object->id.name + 2,
                reason.c_str());
    return false;
  }

  return true;
}

static void rna_Collection_objects_link(Collection *collection,
                                        Main *bmain,
                                        ReportList *reports,
                                        Object *object)
{
  if (!rna_collection_objects_edit_check(collection, reports, object)) {
    return;
  }
  if (!BLK_collection_object_add(bmain, collection, object)) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Object '%s' already in collection '%s'",
                object->id.name + 2,
                collection->id.name + 2);
    return;
  }

  DEG_id_tag_update(&collection->id, ID_RECALC_SYNC_TO_EVAL);
  DEG_relations_tag_update(bmain);
  WM_main_add_notifier(NC_OBJECT | ND_DRAW, &object->id);
}

static void rna_Collection_objects_unlink(Collection *collection,
                                          Main *bmain,
                                          ReportList *reports,
                                          Object *object)
{
  if (!rna_collection_objects_edit_check(collection, reports, object)) {
    return;
  }
  if (!BLK_collection_object_remove(bmain, collection, object, false)) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Object '%s' not in collection '%s'",
                object->id.name + 2,
                collection->id.name + 2);
    return;
  }

  DEG_id_tag_update(&collection->id, ID_RECALC_SYNC_TO_EVAL);
  DEG_relations_tag_update(bmain);
  WM_main_add_notifier(NC_OBJECT | ND_DRAW, &object->id);
}

static bool rna_Collection_objects_override_apply(Main *bmain,
                                                  RNAPropertyOverrideApplyContext &rnaapply_ctx)
{
  PointerRNA *ptr_dst = &rnaapply_ctx.ptr_dst;
  PropertyRNA *prop_dst = rnaapply_ctx.prop_dst;
  PointerRNA *ptr_item_dst = &rnaapply_ctx.ptr_item_dst;
  PointerRNA *ptr_item_src = &rnaapply_ctx.ptr_item_src;
  IDOverrideLibraryPropertyOperation *opop = rnaapply_ctx.liboverride_operation;

  BLD_assert_msg(opop->operation == LIBOVERRIDE_OP_REPLACE,
                 "Unsupported RNA override operation on collections' objects");
  UNUSED_VARS_NDEBUG(opop);

  Collection *coll_dst = id_cast<Collection *>(ptr_dst->owner_id);

  if (!ptr_item_dst->has_type() || !ptr_item_src->has_type()) {
    // BLD_assert_msg(0, "invalid source or destination object.");
    return false;
  }

  Object *ob_dst = static_cast<Object *>(ptr_item_dst->data);
  Object *ob_src = static_cast<Object *>(ptr_item_src->data);

  if (ob_src == ob_dst) {
    return true;
  }

  if (!BLK_collection_object_replace(bmain, coll_dst, ob_dst, ob_src)) {
    BLD_assert_msg(0, "Could not find destination object in destination collection!");
    return false;
  }

  BLR_property_update_main(bmain, nullptr, ptr_dst, prop_dst);
  return true;
}

static void rna_Collection_children_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Collection *collection = static_cast<Collection *>(ptr->data);
  rna_iterator_listbase_begin(iter, ptr, &collection->children, nullptr);
}

static PointerRNA rna_Collection_children_get(CollectionPropertyIterator *iter)
{
  ListBaseIterator *internal = &iter->internal.listbase;

  /* we are actually iterating a CollectionChild list, so override get */
  CollectionChild *child = reinterpret_cast<CollectionChild *>(internal->link);
  return BLR_id_pointer_create(&child->collection->id);
}

static bool rna_collection_children_edit_check(Collection *collection,
                                               ReportList *reports,
                                               Collection *child)
{
  if (!DEG_is_original(collection)) {
    BLK_reportf(
        reports, RPT_ERROR, "Collection '%s' is not an original ID", collection->id.name + 2);
    return false;
  }
  if (!DEG_is_original(child)) {
    BLK_reportf(reports, RPT_ERROR, "Collection '%s' is not an original ID", child->id.name + 2);
    return false;
  }

  std::string reason;
  if (!BLK_collection_is_content_editable(collection, &reason)) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Could not (un)link the collection '%s'. %s",
                child->id.name + 2,
                reason.c_str());
    return false;
  }
  return true;
}

static void rna_Collection_children_link(Collection *collection,
                                         Main *bmain,
                                         ReportList *reports,
                                         Collection *child)
{
  if (!rna_collection_children_edit_check(collection, reports, child)) {
    return;
  }
  if (!BLK_collection_child_add(bmain, collection, child)) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Collection '%s' already in collection '%s'",
                child->id.name + 2,
                collection->id.name + 2);
    return;
  }

  DEG_id_tag_update(&collection->id, ID_RECALC_SYNC_TO_EVAL);
  DEG_relations_tag_update(bmain);
  WM_main_add_notifier(NC_OBJECT | ND_DRAW, &child->id);
}

static void rna_Collection_children_unlink(Collection *collection,
                                           Main *bmain,
                                           ReportList *reports,
                                           Collection *child)
{
  if (!rna_collection_children_edit_check(collection, reports, child)) {
    return;
  }
  if (!BLK_collection_child_remove(bmain, collection, child)) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Collection '%s' not in collection '%s'",
                child->id.name + 2,
                collection->id.name + 2);
    return;
  }

  DEG_id_tag_update(&collection->id, ID_RECALC_SYNC_TO_EVAL);
  DEG_relations_tag_update(bmain);
  WM_main_add_notifier(NC_OBJECT | ND_DRAW, &child->id);
}

static bool rna_Collection_children_override_apply(Main *bmain,
                                                   RNAPropertyOverrideApplyContext &rnaapply_ctx)
{
  PointerRNA *ptr_dst = &rnaapply_ctx.ptr_dst;
  PropertyRNA *prop_dst = rnaapply_ctx.prop_dst;
  PointerRNA *ptr_item_dst = &rnaapply_ctx.ptr_item_dst;
  PointerRNA *ptr_item_src = &rnaapply_ctx.ptr_item_src;
  IDOverrideLibraryPropertyOperation *opop = rnaapply_ctx.liboverride_operation;

  BLD_assert_msg(opop->operation == LIBOVERRIDE_OP_REPLACE,
                 "Unsupported RNA override operation on collections' children");
  UNUSED_VARS_NDEBUG(opop);

  Collection *coll_dst = id_cast<Collection *>(ptr_dst->owner_id);

  if (!ptr_item_dst->has_type() || !ptr_item_src->has_type()) {
    /* This can happen when reference and overrides differ, just ignore then. */
    return false;
  }

  Collection *subcoll_dst = static_cast<Collection *>(ptr_item_dst->data);
  Collection *subcoll_src = static_cast<Collection *>(ptr_item_src->data);

  CollectionChild *collchild_dst = static_cast<CollectionChild *>(
      BLD_findptr(&coll_dst->children, subcoll_dst, offsetof(CollectionChild, collection)));

  if (collchild_dst == nullptr) {
    BLD_assert_msg(0, "Could not find destination sub-collection in destination collection!");
    return false;
  }

  /* XXX TODO: We most certainly rather want to have a 'swap object pointer in collection'
   * util in BLK_collection. This is only temp quick dirty test! */
  id_us_min(&collchild_dst->collection->id);
  collchild_dst->collection = subcoll_src;
  id_us_plus(&collchild_dst->collection->id);

  BLK_collection_object_cache_free(bmain, coll_dst, 0);
  BLK_main_collection_sync(bmain);

  BLR_property_update_main(bmain, nullptr, ptr_dst, prop_dst);
  return true;
}

static void rna_Collection_flag_set(PointerRNA *ptr, const bool value, const eCollection_Flag flag)
{
  Collection *collection = static_cast<Collection *>(ptr->data);

  if (collection->flag & COLLECTION_IS_MASTER) {
    return;
  }

  if (value) {
    collection->flag |= flag;
  }
  else {
    collection->flag &= ~flag;
  }
}

static void rna_Collection_hide_select_set(PointerRNA *ptr, bool value)
{
  rna_Collection_flag_set(ptr, value, COLLECTION_HIDE_SELECT);
}

static void rna_Collection_hide_viewport_set(PointerRNA *ptr, bool value)
{
  rna_Collection_flag_set(ptr, value, COLLECTION_HIDE_VIEWPORT);
}

static void rna_Collection_hide_render_set(PointerRNA *ptr, bool value)
{
  rna_Collection_flag_set(ptr, value, COLLECTION_HIDE_RENDER);
}

static void rna_Collection_flag_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  Collection *collection = static_cast<Collection *>(ptr->data);
  BLK_collection_object_cache_free(bmain, collection, 0);
  BLK_main_collection_sync(bmain);

  DEG_id_tag_update(&collection->id, ID_RECALC_SYNC_TO_EVAL);
  DEG_relations_tag_update(bmain);
  WM_main_add_notifier(NC_SCENE | ND_OB_SELECT, scene);
}

static int rna_Collection_color_tag_get(PointerRNA *ptr)
{
  Collection *collection = static_cast<Collection *>(ptr->data);

  return collection->color_tag;
}

static void rna_Collection_color_tag_set(PointerRNA *ptr, int value)
{
  Collection *collection = static_cast<Collection *>(ptr->data);

  if (collection->flag & COLLECTION_IS_MASTER) {
    return;
  }

  collection->color_tag = CollectionColorTag(value);
}

static void rna_Collection_color_tag_update(Main * /*bmain*/, Scene *scene, PointerRNA * /*ptr*/)
{
  WM_main_add_notifier(NC_SCENE | ND_LAYER_CONTENT, scene);
}

static void rna_Collection_instance_offset_update(Main * /*bmain*/,
                                                  Scene * /*scene*/,
                                                  PointerRNA *ptr)
{
  Collection *collection = static_cast<Collection *>(ptr->data);
  DEG_id_tag_update(&collection->id, ID_RECALC_GEOMETRY);
}

static std::optional<std::string> rna_CollectionLightLinking_path(const PointerRNA *ptr)
{
  Collection *collection = id_cast<Collection *>(ptr->owner_id);
  CollectionLightLinking *collection_light_linking = static_cast<CollectionLightLinking *>(
      ptr->data);

  int counter;

  counter = 0;
  for (CollectionObject &collection_object : collection->gobject) {
    if (&collection_object.light_linking == collection_light_linking) {
      return fmt::format("collection_objects[{}].light_linking", counter);
    }
    ++counter;
  }

  counter = 0;
  for (CollectionChild &collection_child : collection->children) {
    if (&collection_child.light_linking == collection_light_linking) {
      return fmt::format("collection_children[{}].light_linking", counter);
    }
    ++counter;
  }

  return "..";
}

static void rna_CollectionLightLinking_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  /* The light linking collection comes from the collection. It does not have shading component,
   * but is collected to objects via hierarchy component. Tagging its hierarchy for update will
   * lead the objects which use the collection to update its shading. */
  DEG_id_tag_update(ptr->owner_id, ID_RECALC_HIERARCHY);

  /* Tag relations for update so that an updated state of light sets is calculated. */
  DEG_relations_tag_update(bmain);
}

static void rna_Collection_sort_index_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  Collection *collection = id_cast<Collection *>(ptr->owner_id);
  if (collection != nullptr) {
    DEG_id_tag_update(&collection->id, ID_RECALC_SYNC_TO_EVAL | ID_RECALC_HIERARCHY);
    DEG_relations_tag_update(bmain);
    WM_main_add_notifier(NC_SCENE | ND_LAYER, nullptr);
  }
}

static PointerRNA rna_CollectionImport_archive_library_get(PointerRNA *ptr)
{
  const CollectionImport *data = reinterpret_cast<CollectionImport *>(ptr->data);
  return BLR_pointer_create_discrete(ptr->owner_id, BLR_Library, data->runtime->archive_library);
}

static PointerRNA rna_CollectionImport_import_properties_get(PointerRNA *ptr)
{
  const CollectionImport *data = reinterpret_cast<CollectionImport *>(ptr->data);

  /* If the File Handler or Operator is missing, we allow the data to be accessible
   * as generic ID properties. */
  blinder::bke::FileHandlerType *fh = blinder::bke::file_handler_find(data->fh_idname);
  if (!fh) {
    return BLR_pointer_create_discrete(
        ptr->owner_id, BLR_IDPropertyWrapPtr, data->import_properties);
  }

  wmOperatorType *ot = WM_operatortype_find(fh->import_operator, false);
  if (!ot) {
    return BLR_pointer_create_discrete(
        ptr->owner_id, BLR_IDPropertyWrapPtr, data->import_properties);
  }

  return BLR_pointer_create_discrete(ptr->owner_id, ot->srna, data->import_properties);
}

static void rna_CollectionExport_name_set(PointerRNA *ptr, const char *value)
{
  CollectionExport *data = reinterpret_cast<CollectionExport *>(ptr->data);
  BLK_collection_exporter_name_set(nullptr, data, value);
}

static CollectionExport *rna_CollectionExport_new(Collection *collection,
                                                  ReportList *reports,
                                                  int type,
                                                  const char *name)
{
  bke::FileHandlerType *fh = nullptr;
  Span<std::unique_ptr<bke::FileHandlerType>> types = bke::file_handlers();
  if (types.index_range().contains(type)) {
    fh = types[type].get();
  }
  if (fh) {
    CollectionExport *exporter = BLK_collection_exporter_add(
        collection, fh->idname, name ? const_cast<char *>(name) : fh->label);

    WM_main_add_notifier(NC_SCENE, nullptr);
    return exporter;
  }
  else {
    BLK_reportf(reports, RPT_ERROR, "File handler not found");
    return nullptr;
  }
}

static void rna_CollectionExport_remove(Collection *collection, CollectionExport *exporter)
{
  BLK_collection_exporter_remove(collection, exporter);
  WM_main_add_notifier(NC_SCENE, nullptr);
}

static void rna_CollectionExport_move(Collection *collection,
                                      ReportList *reports,
                                      const int from,
                                      const int to)
{
  if (!BLK_collection_exporter_move(collection, from, to)) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Could not move collection exporter from index '%d' to '%d'",
                from,
                to);
    return;
  }

  WM_main_add_notifier(NC_SCENE, nullptr);
}

static const EnumPropertyItem *rna_CollectionExport_type_itemf(bContext * /*C*/,
                                                               PointerRNA * /*ptr*/,
                                                               PropertyRNA * /*prop*/,
                                                               bool *r_free)
{
  EnumPropertyItem *item = nullptr, item_tmp = {0};
  int totitem = 0;
  Span<std::unique_ptr<bke::FileHandlerType>> types = bke::file_handlers();

  for (const int i : types.index_range()) {
    bke::FileHandlerType *fh = types[i].get();
    if (WM_operatortype_find(fh->export_operator, true)) {
      item_tmp.value = i;
      item_tmp.identifier = fh->idname;
      item_tmp.name = fh->label;

      BLR_enum_item_add(&item, &totitem, &item_tmp);
    }
  }

  if (totitem == 0) {
    *r_free = false;
    return rna_enum_dummy_NULL_items;
  }

  BLR_enum_item_end(&item, &totitem);
  *r_free = true;

  return item;
}

static PointerRNA rna_CollectionExport_export_properties_get(PointerRNA *ptr)
{
  const CollectionExport *data = reinterpret_cast<CollectionExport *>(ptr->data);

  /* If the File Handler or Operator is missing, we allow the data to be accessible
   * as generic ID properties. */
  bke::FileHandlerType *fh = bke::file_handler_find(data->fh_idname);
  if (!fh) {
    return BLR_pointer_create_discrete(
        ptr->owner_id, BLR_IDPropertyWrapPtr, data->export_properties);
  }

  wmOperatorType *ot = WM_operatortype_find(fh->export_operator, false);
  if (!ot) {
    return BLR_pointer_create_discrete(
        ptr->owner_id, BLR_IDPropertyWrapPtr, data->export_properties);
  }

  return BLR_pointer_create_discrete(ptr->owner_id, ot->srna, data->export_properties);
}

static const char *rna_CollectionImport_filepath_value_from_idprop(CollectionImport *data)
{
  if (IDProperty *group = data->import_properties) {
    IDProperty *filepath_prop = IDP_GetPropertyFromGroup(group, "filepath");
    if (filepath_prop && filepath_prop->type == IDP_STRING) {
      return IDP_string_get(filepath_prop);
    }
  }
  return nullptr;
}

static void rna_CollectionImport_filepath_get(PointerRNA *ptr, char *value)
{
  CollectionImport *data = reinterpret_cast<CollectionImport *>(ptr->data);
  const char *value_src = rna_CollectionImport_filepath_value_from_idprop(data);
  strcpy(value, value_src ? value_src : "");
}
static int rna_CollectionImport_filepath_length(PointerRNA *ptr)
{
  CollectionImport *data = reinterpret_cast<CollectionImport *>(ptr->data);
  const char *value_src = rna_CollectionImport_filepath_value_from_idprop(data);
  return value_src ? strlen(value_src) : 0;
}
static void rna_CollectionImport_filepath_set(PointerRNA *ptr, const char *value)
{
  CollectionImport *data = reinterpret_cast<CollectionImport *>(ptr->data);
  if (!data->import_properties) {
    IDPropertyTemplate val{};
    data->import_properties = IDP_New(IDP_GROUP, &val, "import_properties");
  }
  IDProperty *group = data->import_properties;
  /* By convention all exporters are expected to have a `filepath` property.
   * See #WM_operator_properties_filesel. */
  const char *prop_id = "filepath";
  const size_t value_maxsize = FILE_MAX;
  IDProperty *prop = IDP_GetPropertyFromGroup(group, prop_id);
  if (prop && prop->type != IDP_STRING) {
    IDP_FreeFromGroup(group, prop);
    prop = nullptr;
  }
  if (prop == nullptr) {
    prop = IDP_NewStringMaxSize(value, value_maxsize, prop_id);
    IDP_AddToGroup(group, prop);
  }
  else {
    IDP_AssignStringMaxSize(prop, value, value_maxsize);
  }
}
static int rna_CollectionImport_filepath_is_editable(const PointerRNA *ptr, const char **r_info)
{
  CollectionImport *data = ptr->data_as<CollectionImport>();

  if (data->runtime && data->runtime->archive_library) {
    *r_info = N_("Path of imported external data cannot be edited");
    return 0;
  }
  return int(PROP_EDITABLE);
}

static const char *rna_CollectionExport_filepath_value_from_idprop(CollectionExport *data)
{
  if (IDProperty *group = data->export_properties) {
    IDProperty *filepath_prop = IDP_GetPropertyFromGroup(group, "filepath");
    if (filepath_prop && filepath_prop->type == IDP_STRING) {
      return IDP_string_get(filepath_prop);
    }
  }
  return nullptr;
}

static void rna_CollectionExport_filepath_get(PointerRNA *ptr, char *value)
{
  CollectionExport *data = reinterpret_cast<CollectionExport *>(ptr->data);
  const char *value_src = rna_CollectionExport_filepath_value_from_idprop(data);
  strcpy(value, value_src ? value_src : "");
}
static int rna_CollectionExport_filepath_length(PointerRNA *ptr)
{
  CollectionExport *data = reinterpret_cast<CollectionExport *>(ptr->data);
  const char *value_src = rna_CollectionExport_filepath_value_from_idprop(data);
  return value_src ? strlen(value_src) : 0;
}
static void rna_CollectionExport_filepath_set(PointerRNA *ptr, const char *value)
{
  CollectionExport *data = reinterpret_cast<CollectionExport *>(ptr->data);
  if (!data->export_properties) {
    IDPropertyTemplate val{};
    data->export_properties = IDP_New(IDP_GROUP, &val, "export_properties");
  }
  IDProperty *group = data->export_properties;
  /* By convention all exporters are expected to have a `filepath` property.
   * See #WM_operator_properties_filesel. */
  const char *prop_id = "filepath";
  const size_t value_maxsize = FILE_MAX;
  IDProperty *prop = IDP_GetPropertyFromGroup(group, prop_id);
  if (prop && prop->type != IDP_STRING) {
    IDP_FreeFromGroup(group, prop);
    prop = nullptr;
  }
  if (prop == nullptr) {
    prop = IDP_NewStringMaxSize(value, value_maxsize, prop_id);
    IDP_AddToGroup(group, prop);
  }
  else {
    IDP_AssignStringMaxSize(prop, value, value_maxsize);
  }
}

}  // namespace blinder

#else

namespace blinder {

/* collection.objects */
static void rna_def_collection_objects(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "CollectionObjects");
  srna = BLR_def_struct(brna, "CollectionObjects", nullptr);
  BLR_def_struct_sdna(srna, "Collection");
  BLR_def_struct_ui_text(srna, "Collection Objects", "Collection of collection objects");

  /* add object */
  func = BLR_def_function(srna, "link", "rna_Collection_objects_link");
  BLR_def_function_flag(func, FUNC_USE_REPORTS | FUNC_USE_MAIN);
  BLR_def_function_ui_description(func, "Add this object to a collection");
  parm = BLR_def_pointer(func, "object", "Object", "", "Object to add");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);

  /* remove object */
  func = BLR_def_function(srna, "unlink", "rna_Collection_objects_unlink");
  BLR_def_function_ui_description(func, "Remove this object from a collection");
  BLR_def_function_flag(func, FUNC_USE_REPORTS | FUNC_USE_MAIN);
  parm = BLR_def_pointer(func, "object", "Object", "", "Object to remove");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

/* collection.children */
static void rna_def_collection_children(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "CollectionChildren");
  srna = BLR_def_struct(brna, "CollectionChildren", nullptr);
  BLR_def_struct_sdna(srna, "Collection");
  BLR_def_struct_ui_text(srna, "Collection Children", "Collection of child collections");

  /* add child */
  func = BLR_def_function(srna, "link", "rna_Collection_children_link");
  BLR_def_function_flag(func, FUNC_USE_REPORTS | FUNC_USE_MAIN);
  BLR_def_function_ui_description(func, "Add this collection as child of this collection");
  parm = BLR_def_pointer(func, "child", "Collection", "", "Collection to add");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);

  /* remove child */
  func = BLR_def_function(srna, "unlink", "rna_Collection_children_unlink");
  BLR_def_function_ui_description(func, "Remove this child collection from a collection");
  BLR_def_function_flag(func, FUNC_USE_REPORTS | FUNC_USE_MAIN);
  parm = BLR_def_pointer(func, "child", "Collection", "", "Collection to remove");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

static void rna_def_collection_exporters(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "CollectionExports");
  srna = BLR_def_struct(brna, "CollectionExports", nullptr);
  BLR_def_struct_sdna(srna, "Collection");
  BLR_def_struct_ui_text(srna, "Export Handlers", "Collection of export handlers");

  func = BLR_def_function(srna, "new", "rna_CollectionExport_new");
  BLR_def_function_ui_description(func, "Add an export handler to the collection");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_enum(
      func, "type", rna_enum_dummy_DEFAULT_items, 0, "Type", "The type of export handler to add");
  BLR_def_property_enum_funcs(parm, nullptr, nullptr, "rna_CollectionExport_type_itemf");
  BLR_def_parameter_flags(parm, PROP_ENUM_NO_CONTEXT, PARM_REQUIRED);
  BLR_def_string(func, "name", nullptr, 0, "Name", "Name of the new export handler");
  parm = BLR_def_pointer(func, "exporter", "CollectionExport", "", "Newly created export handler");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_CollectionExport_remove");
  BLR_def_function_ui_description(func, "Remove an export handler from the collection");
  parm = BLR_def_pointer(func, "exporter", "CollectionExport", "", "Export Handler to remove");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "move", "rna_CollectionExport_move");
  BLR_def_function_ui_description(func, "Move an export handler");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_int(
      func, "from_index", -1, INT_MIN, INT_MAX, "From Index", "Index to move", 0, 10000);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_int(func, "to_index", -1, INT_MIN, INT_MAX, "To Index", "Target index", 0, 10000);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

static void rna_def_collection_light_linking(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* TODO(sergey): Use proper icons. */
  static const EnumPropertyItem light_linking_state_items[] = {
      {COLLECTION_LIGHT_LINKING_STATE_INCLUDE, "INCLUDE", ICON_OUTLINER_OB_LIGHT, "Include", ""},
      {COLLECTION_LIGHT_LINKING_STATE_EXCLUDE, "EXCLUDE", ICON_LIGHT, "Exclude", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  BLR_define_lib_overridable(true);

  srna = BLR_def_struct(brna, "CollectionLightLinking", nullptr);
  BLR_def_struct_sdna(srna, "CollectionLightLinking");
  BLR_def_struct_ui_text(
      srna,
      "Collection Light Linking",
      "Light linking settings of objects and children collections of a collection");
  BLR_def_struct_path_func(srna, "rna_CollectionLightLinking_path");

  /* Light state. */
  prop = BLR_def_property(srna, "link_state", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, light_linking_state_items);
  BLR_def_property_ui_text(
      prop, "Link State", "Light or shadow receiving state of the object or collection");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_CollectionLightLinking_update");

  BLR_define_lib_overridable(false);
}

static void rna_def_collection_object(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "CollectionObject", nullptr);
  BLR_def_struct_sdna(srna, "CollectionObject");
  BLR_def_struct_ui_text(
      srna, "Collection Object", "Object of a collection with its collection related settings");

  BLR_define_lib_overridable(true);

  /* Sort Index. */
  prop = BLR_def_property(srna, "sort_index", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "sort_index");
  BLR_def_property_ui_text(
      prop, "Sort Index", "Custom sort index of the object in the collection");
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER, "rna_Collection_sort_index_update");

  /* Sort Index Child. */
  prop = BLR_def_property(srna, "parented_sort_index", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "parented_sort_index");
  BLR_def_property_ui_text(
      prop,
      "Sort Index Child",
      "Custom sort index when the object is shown under a parent of another object");
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER, "rna_Collection_sort_index_update");

  /* Light Linking. */
  prop = BLR_def_property(srna, "light_linking", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "CollectionLightLinking");
  BLR_def_property_ui_text(prop, "Light Linking", "Light linking settings of the collection");

  BLR_define_lib_overridable(false);
}

static void rna_def_collection_child(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "CollectionChild", nullptr);
  BLR_def_struct_sdna(srna, "CollectionChild");
  BLR_def_struct_ui_text(
      srna, "Collection Child", "Child collection with its collection related settings");

  BLR_define_lib_overridable(true);

  /* Sort Index. */
  prop = BLR_def_property(srna, "sort_index", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "sort_index");
  BLR_def_property_ui_text(
      prop, "Sort Index", "Custom sort index of the collection in the parent collection");
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER, "rna_Collection_sort_index_update");

  /* Light Linking. */
  prop = BLR_def_property(srna, "light_linking", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "CollectionLightLinking");
  BLR_def_property_ui_text(
      prop, "Light Linking", "Light linking settings of the collection object");

  BLR_define_lib_overridable(false);
}

static void rna_def_collection_importer_data(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "CollectionImport", nullptr);
  BLR_def_struct_sdna(srna, "CollectionImport");
  BLR_def_struct_ui_text(srna, "Collection Import Data", "Importer configured for the collection");

  prop = BLR_def_property(srna, "archive_library", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "runtime->archive_library");
  BLR_def_property_struct_type(prop, "Library");
  BLR_def_property_pointer_funcs(
      prop, "rna_CollectionImport_archive_library_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop,
                           "Imported Library",
                           "Archive library owning all imported data from this collection "
                           "importer (None if no data has been imported yet)");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "is_open", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", IO_HANDLER_PANEL_OPEN);
  BLR_def_property_ui_text(prop, "Is Open", "Whether the panel is expanded or closed");
  BLR_def_property_flag(prop, PROP_NO_DEG_UPDATE);
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_PROPERTIES, nullptr);

  prop = BLR_def_property(srna, "import_properties", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "PropertyGroup");
  BLR_def_property_ui_text(
      prop, "Import Properties", "Properties associated with the configured importer");
  BLR_def_property_pointer_funcs(
      prop, "rna_CollectionImport_import_properties_get", nullptr, nullptr, nullptr);

  /* Wrap the operator property for same reason as the CollectionExport filepath property below. */
  prop = BLR_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_string_funcs(prop,
                                "rna_CollectionImport_filepath_get",
                                "rna_CollectionImport_filepath_length",
                                "rna_CollectionImport_filepath_set");
  BLR_def_property_string_maxlength(prop, FILE_MAX);
  BLR_def_property_ui_text(prop, "File Path", "The file path used for importing");
  BLR_def_property_flag(prop, PROP_NO_DEG_UPDATE);
  BLR_def_property_editable_func(prop, "rna_CollectionImport_filepath_is_editable");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_PROPERTIES, nullptr);
}

static void rna_def_collection_exporter_data(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "CollectionExport", nullptr);
  BLR_def_struct_sdna(srna, "CollectionExport");
  BLR_def_struct_ui_text(srna, "Collection Export Data", "Exporter configured for the collection");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_struct_ui_text(srna, "Name", "");
  BLR_def_struct_name_property(srna, prop);
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_CollectionExport_name_set");

  prop = BLR_def_property(srna, "is_open", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", IO_HANDLER_PANEL_OPEN);
  BLR_def_property_ui_text(prop, "Is Open", "Whether the panel is expanded or closed");
  BLR_def_property_flag(prop, PROP_NO_DEG_UPDATE);
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_PROPERTIES, nullptr);

  prop = BLR_def_property(srna, "export_properties", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "PropertyGroup");
  BLR_def_property_ui_text(
      prop, "Export Properties", "Properties associated with the configured exporter");
  BLR_def_property_pointer_funcs(
      prop, "rna_CollectionExport_export_properties_get", nullptr, nullptr, nullptr);

  /* Wrap the operator property because exposing the operator property directly
   * causes problems, as the operator property typically wont support
   * #PROP_PATH_SUPPORTS_BLEND_RELATIVE, when the collection property does since
   * it's expanded before passing it to the operator, see #137856 & #137507. */
  prop = BLR_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_string_funcs(prop,
                                "rna_CollectionExport_filepath_get",
                                "rna_CollectionExport_filepath_length",
                                "rna_CollectionExport_filepath_set");
  BLR_def_property_string_maxlength(prop, FILE_MAX);
  BLR_def_property_ui_text(prop, "File Path", "The file path used for exporting");
  BLR_def_property_flag(prop, PROP_NO_DEG_UPDATE);
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_PROPERTIES, nullptr);
}

void BLR_def_collections(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "Collection", "ID");
  BLR_def_struct_ui_text(srna, "Collection", "Collection of Object data-blocks");
  BLR_def_struct_ui_icon(srna, ICON_GROUP);
  /* This is done on save/load in `readfile.cc`,
   * removed if no objects are in the collection and not in a scene. */
  BLR_def_struct_clear_flag(srna, STRUCT_ID_REFCOUNT);

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "instance_offset", PROP_FLOAT, PROP_TRANSLATION);
  BLR_def_property_ui_text(
      prop, "Instance Offset", "Offset from the origin to use when instancing");
  BLR_def_property_ui_range(prop, -10000.0, 10000.0, 10, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Collection_instance_offset_update");

  prop = BLR_def_property(srna, "objects", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "Object");
  BLR_def_property_override_funcs(prop, nullptr, nullptr, "rna_Collection_objects_override_apply");
  BLR_def_property_ui_text(prop, "Objects", "Objects that are directly in this collection");
  BLR_def_property_collection_funcs(prop,
                                    "rna_Collection_objects_begin",
                                    "rna_iterator_listbase_next",
                                    "rna_iterator_listbase_end",
                                    "rna_Collection_objects_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);
  rna_def_collection_objects(brna, prop);

  prop = BLR_def_property(srna, "all_objects", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "Object");
  BLR_def_property_ui_text(
      prop, "All Objects", "Objects that are in this collection and its child collections");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  BLR_def_property_override_clear_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_collection_funcs(prop,
                                    "rna_Collection_all_objects_begin",
                                    "rna_iterator_listbase_next",
                                    "rna_iterator_listbase_end",
                                    "rna_Collection_all_objects_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);

  prop = BLR_def_property(srna, "children", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "Collection");
  BLR_def_property_override_funcs(
      prop, nullptr, nullptr, "rna_Collection_children_override_apply");
  BLR_def_property_ui_text(
      prop, "Children", "Collections that are immediate children of this collection");
  BLR_def_property_collection_funcs(prop,
                                    "rna_Collection_children_begin",
                                    "rna_iterator_listbase_next",
                                    "rna_iterator_listbase_end",
                                    "rna_Collection_children_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);
  rna_def_collection_children(brna, prop);

  /* Collection objects. */
  prop = BLR_def_property(srna, "collection_objects", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "CollectionObject");
  BLR_def_property_collection_sdna(prop, nullptr, "gobject", nullptr);
  BLR_def_property_ui_text(
      prop,
      "Collection Objects",
      "Objects of the collection with their parent-collection-specific settings");
  /* TODO(sergey): Functions to link and unlink objects. */

  /* Children collections. */
  prop = BLR_def_property(srna, "collection_children", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "CollectionChild");
  BLR_def_property_collection_sdna(prop, nullptr, "children", nullptr);
  BLR_def_property_ui_text(prop,
                           "Collection Children",
                           "Children collections with their parent-collection-specific settings");

  /* Importer Handler. */
  prop = BLR_def_property(srna, "importer", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "CollectionImport");
  BLR_def_property_ui_text(
      prop, "Collection Import Handler", "Import Handler configured for the collection");

  /* Export Handlers. */
  prop = BLR_def_property(srna, "exporters", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "CollectionExport");
  BLR_def_property_collection_sdna(prop, nullptr, "exporters", nullptr);
  BLR_def_property_ui_text(
      prop, "Collection Export Handlers", "Export Handlers configured for the collection");
  rna_def_collection_exporters(brna, prop);

  prop = BLR_def_property(srna, "active_exporter_index", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "Active Collection Exporter Index", "Active index in the exporters list");

  /* TODO(sergey): Functions to link and unlink collections. */

  /* Flags */
  prop = BLR_def_property(srna, "hide_select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", COLLECTION_HIDE_SELECT);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_Collection_hide_select_set");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_icon(prop, ICON_RESTRICT_SELECT_OFF, -1);
  BLR_def_property_ui_text(prop, "Disable Selection", "Disable selection in viewport");
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER_CONTENT, "rna_Collection_flag_update");

  prop = BLR_def_property(srna, "hide_viewport", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", COLLECTION_HIDE_VIEWPORT);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_Collection_hide_viewport_set");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_icon(prop, ICON_RESTRICT_VIEW_OFF, -1);
  BLR_def_property_ui_text(prop, "Disable in Viewports", "Globally disable in viewports");
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER_CONTENT, "rna_Collection_flag_update");

  prop = BLR_def_property(srna, "hide_render", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", COLLECTION_HIDE_RENDER);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_Collection_hide_render_set");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_icon(prop, ICON_RESTRICT_RENDER_OFF, -1);
  BLR_def_property_ui_text(prop, "Disable in Renders", "Globally disable in renders");
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER_CONTENT, "rna_Collection_flag_update");

  static const EnumPropertyItem rna_collection_lineart_usage[] = {
      {COLLECTION_LRT_INCLUDE,
       "INCLUDE",
       0,
       "Include",
       "Generate feature lines for this collection"},
      {COLLECTION_LRT_OCCLUSION_ONLY,
       "OCCLUSION_ONLY",
       0,
       "Occlusion Only",
       "Only use the collection to produce occlusion"},
      {COLLECTION_LRT_EXCLUDE, "EXCLUDE", 0, "Exclude", "Don't use this collection in Line Art"},
      {COLLECTION_LRT_INTERSECTION_ONLY,
       "INTERSECTION_ONLY",
       0,
       "Intersection Only",
       "Only generate intersection lines for this collection"},
      {COLLECTION_LRT_NO_INTERSECTION,
       "NO_INTERSECTION",
       0,
       "No Intersection",
       "Include this collection but do not generate intersection lines"},
      {COLLECTION_LRT_FORCE_INTERSECTION,
       "FORCE_INTERSECTION",
       0,
       "Force Intersection",
       "Generate intersection lines even with objects that disabled intersection"},
      {0, nullptr, 0, nullptr, nullptr}};

  prop = BLR_def_property(srna, "lineart_usage", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_collection_lineart_usage);
  BLR_def_property_ui_text(prop, "Usage", "How to use this collection in Line Art calculation");
  BLR_def_property_update(prop, NC_SCENE, nullptr);

  prop = BLR_def_property(srna, "lineart_use_intersection_mask", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "lineart_flags", 1);
  BLR_def_property_ui_text(
      prop, "Use Intersection Masks", "Use custom intersection mask for faces in this collection");
  BLR_def_property_update(prop, NC_SCENE, nullptr);

  prop = BLR_def_property(srna, "lineart_intersection_mask", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_bitset_array_sdna(
      prop, nullptr, "lineart_intersection_mask", 1 << 0, 8);
  BLR_def_property_ui_text(
      prop, "Masks", "Intersection generated by this collection will have this mask value");
  BLR_def_property_update(prop, NC_SCENE, nullptr);

  prop = BLR_def_property(srna, "lineart_intersection_priority", PROP_INT, PROP_NONE);
  BLR_def_property_ui_text(prop,
                           "Intersection Priority",
                           "The intersection line will be included into the object with the "
                           "higher intersection priority value");
  BLR_def_property_update(prop, NC_SCENE, nullptr);

  prop = BLR_def_property(srna, "use_lineart_intersection_priority", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_default(prop, false);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "lineart_flags", COLLECTION_LRT_USE_INTERSECTION_PRIORITY);
  BLR_def_property_ui_text(
      prop, "Use Intersection Priority", "Assign intersection priority value for this collection");
  BLR_def_property_update(prop, NC_SCENE, nullptr);

  prop = BLR_def_property(srna, "color_tag", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "color_tag");
  BLR_def_property_enum_funcs(
      prop, "rna_Collection_color_tag_get", "rna_Collection_color_tag_set", nullptr);
  BLR_def_property_enum_items(prop, rna_enum_collection_color_items);
  BLR_def_property_ui_text(prop, "Collection Color", "Color tag for a collection");
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER_CONTENT, "rna_Collection_color_tag_update");

  BLR_define_lib_overridable(false);

  rna_def_collection_light_linking(brna);
  rna_def_collection_object(brna);
  rna_def_collection_child(brna);
  rna_def_collection_importer_data(brna);
  rna_def_collection_exporter_data(brna);
}

}  // namespace blinder

#endif
