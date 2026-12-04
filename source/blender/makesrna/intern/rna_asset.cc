/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLD_path_utils.hh"
#include "BLDT_translation.hh"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "BLD_asset_types.h"
#include "BLD_defs.h"

#include "rna_internal.hh"

namespace blinder {

const EnumPropertyItem rna_enum_asset_library_type_items[] = {
    {ASSET_LIBRARY_ALL,
     "ALL",
     0,
     "All Libraries",
     "Show assets from all of the listed asset libraries"},
    {ASSET_LIBRARY_LOCAL,
     "LOCAL",
     0,
     "Current File",
     "Show the assets currently available in this Blinder session"},
    {ASSET_LIBRARY_ESSENTIALS,
     "ESSENTIALS",
     0,
     "Essentials",
     "Show basic building blocks and utilities coming with Blinder"},
    {ASSET_LIBRARY_ONLINE_ESSENTIALS,
     "ONLINE_ESSENTIALS",
     0,
     "Online Essentials",
     "Show additional building blocks and utilities available online"},
    {ASSET_LIBRARY_CUSTOM,
     "CUSTOM",
     0,
     "Custom",
     "Show assets from the asset libraries configured in the Preferences"},
    {0, nullptr, 0, nullptr, nullptr},
};

/* Note that these identifiers are written to the asset index, see #asset_indexer.cc. */
const EnumPropertyItem rna_enum_asset_import_method_items[] = {
    {ASSET_IMPORT_LINK, "LINK", ICON_LINK_BLEND, "Link", "Import the assets as linked data-block"},
    {ASSET_IMPORT_APPEND,
     "APPEND",
     ICON_APPEND_BLEND,
     "Append",
     "Import the assets as copied data-block, with no link to the original asset data-block"},
    {ASSET_IMPORT_APPEND_REUSE,
     "APPEND_REUSE",
     ICON_APPEND_BLEND,
     "Append (Reuse Data)",
     "Import the assets as copied data-block while avoiding multiple copies of nested, "
     "typically heavy data. For example the textures of a material asset, or the mesh of an "
     "object asset, don't have to be copied every time this asset is imported. The instances of "
     "the asset share the data instead."},
    {ASSET_IMPORT_PACK,
     "PACK",
     ICON_PACKAGE,
     "Pack",
     "Import the asset as linked data-block, and pack it in the current file (ensures that it "
     "remains unchanged in case the library data is modified, is not available anymore, etc.)"},
    {0, nullptr, 0, nullptr, nullptr},
};

}  // namespace blinder

#ifdef BLR_RUNTIME

#  include <algorithm>
#  include <fmt/format.h>

#  include "AS_asset_library.hh"
#  include "AS_asset_representation.hh"
#  include "AS_essentials_library.hh"

#  include "BLK_asset.hh"
#  include "BLK_context.hh"
#  include "BLK_preferences.h"
#  include "BLK_report.hh"

#  include "BLD_listbase.hh"
#  include "BLD_string.hh"
#  include "BLD_uuid.hh"

#  include "ED_fileselect.hh"

#  include "BLR_access.hh"

namespace blinder {

using namespace asset_system;

static std::optional<std::string> rna_AssetMetaData_path(const PointerRNA * /*ptr*/)
{
  return "asset_data";
}

static bool rna_AssetMetaData_editable_from_owner_id(const ID *owner_id,
                                                     const AssetMetaData *asset_data,
                                                     const char **r_info)
{
  if (owner_id && asset_data && (owner_id->asset_data == asset_data)) {
    return true;
  }

  if (r_info) {
    *r_info = N_(
        "Asset metadata from external libraries cannot be edited. Only assets stored in the "
        "current file can be edited.");
  }
  return false;
}

int rna_AssetMetaData_editable(const PointerRNA *ptr, const char **r_info)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);

  return rna_AssetMetaData_editable_from_owner_id(ptr->owner_id, asset_data, r_info) ?
             PROP_EDITABLE :
             PropertyFlag(0);
}

static std::optional<std::string> rna_AssetTag_path(const PointerRNA *ptr)
{
  const AssetTag *asset_tag = static_cast<const AssetTag *>(ptr->data);
  char asset_tag_name_esc[sizeof(asset_tag->name) * 2];
  BLD_str_escape(asset_tag_name_esc, asset_tag->name, sizeof(asset_tag_name_esc));
  return fmt::format("asset_data.tags[\"{}\"]", asset_tag_name_esc);
}

static int rna_AssetTag_editable(const PointerRNA *ptr, const char **r_info)
{
  AssetTag *asset_tag = static_cast<AssetTag *>(ptr->data);
  ID *owner_id = ptr->owner_id;
  if (owner_id && owner_id->asset_data) {
    BLD_assert_msg(BLD_findindex(&owner_id->asset_data->tags, asset_tag) != -1,
                   "The owner of the asset tag pointer is not the asset ID containing the tag");
    UNUSED_VARS_NDEBUG(asset_tag);
  }

  return rna_AssetMetaData_editable_from_owner_id(
             ptr->owner_id, owner_id ? owner_id->asset_data : nullptr, r_info) ?
             PROP_EDITABLE :
             PropertyFlag(0);
}

static AssetTag *rna_AssetMetaData_tag_new(
    ID *id, AssetMetaData *asset_data, ReportList *reports, const char *name, bool skip_if_exists)
{
  const char *disabled_info = nullptr;
  if (!rna_AssetMetaData_editable_from_owner_id(id, asset_data, &disabled_info)) {
    BLK_report(reports, RPT_WARNING, disabled_info);
    return nullptr;
  }

  AssetTag *tag = nullptr;

  if (skip_if_exists) {
    AssetTagEnsureResult result = BLK_asset_metadata_tag_ensure(asset_data, name);

    if (!result.is_new) {
      BLK_reportf(
          reports, RPT_WARNING, "Tag '%s' already present for given asset", result.tag->name);
      /* Report, but still return valid item. */
    }
    tag = result.tag;
  }
  else {
    tag = BLK_asset_metadata_tag_add(asset_data, name);
  }

  return tag;
}

static void rna_AssetMetaData_tag_remove(ID *id,
                                         AssetMetaData *asset_data,
                                         ReportList *reports,
                                         PointerRNA *tag_ptr)
{
  const char *disabled_info = nullptr;
  if (!rna_AssetMetaData_editable_from_owner_id(id, asset_data, &disabled_info)) {
    BLK_report(reports, RPT_WARNING, disabled_info);
    return;
  }

  AssetTag *tag = static_cast<AssetTag *>(tag_ptr->data);
  if (BLD_findindex(&asset_data->tags, tag) == -1) {
    BLK_reportf(reports, RPT_ERROR, "Tag '%s' not found in given asset", tag->name);
    return;
  }

  BLK_asset_metadata_tag_remove(asset_data, tag);
  tag_ptr->invalidate();
}

static IDProperty **rna_AssetMetaData_idprops(PointerRNA *ptr)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);
  return &asset_data->properties;
}

static void rna_AssetMetaData_author_get(PointerRNA *ptr, char *value)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);

  if (asset_data->author) {
    strcpy(value, asset_data->author);
  }
  else {
    value[0] = '\0';
  }
}

static int rna_AssetMetaData_author_length(PointerRNA *ptr)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);
  return asset_data->author ? strlen(asset_data->author) : 0;
}

static void rna_AssetMetaData_author_set(PointerRNA *ptr, const char *value)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);

  if (asset_data->author) {
    MEM_delete(asset_data->author);
  }

  if (value[0]) {
    asset_data->author = BLD_strdup(value);
  }
  else {
    asset_data->author = nullptr;
  }
}

static void rna_AssetMetaData_description_get(PointerRNA *ptr, char *value)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);

  if (asset_data->description) {
    strcpy(value, asset_data->description);
  }
  else {
    value[0] = '\0';
  }
}

static int rna_AssetMetaData_description_length(PointerRNA *ptr)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);
  return asset_data->description ? strlen(asset_data->description) : 0;
}

static void rna_AssetMetaData_description_set(PointerRNA *ptr, const char *value)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);

  if (asset_data->description) {
    MEM_delete(asset_data->description);
  }

  if (value[0]) {
    asset_data->description = BLD_strdup(value);
  }
  else {
    asset_data->description = nullptr;
  }
}

static void rna_AssetMetaData_copyright_get(PointerRNA *ptr, char *value)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);

  if (asset_data->copyright) {
    strcpy(value, asset_data->copyright);
  }
  else {
    value[0] = '\0';
  }
}

static int rna_AssetMetaData_copyright_length(PointerRNA *ptr)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);
  return asset_data->copyright ? strlen(asset_data->copyright) : 0;
}

static void rna_AssetMetaData_copyright_set(PointerRNA *ptr, const char *value)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);

  if (asset_data->copyright) {
    MEM_delete(asset_data->copyright);
  }

  if (value[0]) {
    asset_data->copyright = BLD_strdup(value);
  }
  else {
    asset_data->copyright = nullptr;
  }
}

static void rna_AssetMetaData_license_get(PointerRNA *ptr, char *value)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);

  if (asset_data->license) {
    strcpy(value, asset_data->license);
  }
  else {
    value[0] = '\0';
  }
}

static int rna_AssetMetaData_license_length(PointerRNA *ptr)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);
  return asset_data->license ? strlen(asset_data->license) : 0;
}

static void rna_AssetMetaData_license_set(PointerRNA *ptr, const char *value)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);

  if (asset_data->license) {
    MEM_delete(asset_data->license);
  }

  if (value[0]) {
    asset_data->license = BLD_strdup(value);
  }
  else {
    asset_data->license = nullptr;
  }
}

static void rna_AssetMetaData_active_tag_range(
    PointerRNA *ptr, int *min, int *max, int *softmin, int *softmax)
{
  const AssetMetaData *asset_data = static_cast<const AssetMetaData *>(ptr->data);
  *min = *softmin = 0;
  *max = *softmax = std::max(int(asset_data->tot_tags - 1), 0);
}

static void rna_AssetMetaData_catalog_id_get(PointerRNA *ptr, char *value)
{
  const AssetMetaData *asset_data = static_cast<const AssetMetaData *>(ptr->data);
  BLD_uuid_format(value, asset_data->catalog_id);
}

static int rna_AssetMetaData_catalog_id_length(PointerRNA * /*ptr*/)
{
  return UUID_STRING_SIZE - 1;
}

static void rna_AssetMetaData_catalog_id_set(PointerRNA *ptr, const char *value)
{
  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);
  bUUID new_uuid;

  if (value[0] == '\0') {
    BLK_asset_metadata_catalog_id_clear(asset_data);
    return;
  }

  if (!BLD_uuid_parse_string(&new_uuid, value)) {
    /* TODO(@sybren): raise ValueError exception once that's possible from an RNA setter. */
    printf("UUID %s not formatted correctly, ignoring new value\n", value);
    return;
  }

  /* This just sets the new UUID and clears the catalog simple name. The actual
   * catalog simple name will be updated by some update function, as it
   * needs the asset library from the context. */
  /* TODO(Sybren): write that update function. */
  BLK_asset_metadata_catalog_id_set(asset_data, new_uuid, "");
}

void rna_AssetMetaData_catalog_id_update(bContext *C, PointerRNA *ptr)
{
  SpaceFile *sfile = CTX_wm_space_file(C);
  if (sfile == nullptr) {
    /* Until there is a proper Asset Service available, it's only possible to get the asset library
     * from within the asset browser context. */
    return;
  }

  asset_system::AssetLibrary *asset_library = ED_fileselect_active_asset_library_get(sfile);
  if (asset_library == nullptr) {
    /* The SpaceFile may not be an asset browser but a regular file browser. */
    return;
  }

  AssetMetaData *asset_data = static_cast<AssetMetaData *>(ptr->data);
  asset_library->refresh_catalog_simplename(asset_data);
}

static const EnumPropertyItem *rna_AssetMetaData_preferred_import_method_itemf(
    bContext * /*C*/, PointerRNA * /*ptr*/, PropertyRNA * /*prop*/, bool *r_free)
{
  EnumPropertyItem *items = nullptr;
  int items_num = 0;
  for (const EnumPropertyItem *item = rna_enum_asset_import_method_items; item->identifier; item++)
  {
    switch (eAssetImportMethod(item->value)) {
      case ASSET_IMPORT_APPEND_REUSE: {
        if (U.experimental.no_data_block_packing) {
          BLR_enum_item_add(&items, &items_num, item);
        }
        break;
      }
      case ASSET_IMPORT_PACK: {
        if (!U.experimental.no_data_block_packing) {
          BLR_enum_item_add(&items, &items_num, item);
        }
        break;
      }
      default: {
        BLR_enum_item_add(&items, &items_num, item);
        break;
      }
    }
  }
  BLR_enum_item_end(&items, &items_num);
  *r_free = true;
  return items;
}

int rna_AssetMetaData_preferred_import_method_default(PointerRNA * /*ptr*/, PropertyRNA * /*prop*/)
{
  return U.experimental.no_data_block_packing ? ASSET_IMPORT_APPEND_REUSE : ASSET_IMPORT_PACK;
}

static int rna_AssetLibrary_type_get(PointerRNA *ptr)
{
  asset_system::AssetLibrary *asset_library = static_cast<asset_system::AssetLibrary *>(ptr->data);
  return asset_library->library_type();
}

static bool rna_AssetLibrary_is_editable_get(PointerRNA *ptr)
{
  asset_system::AssetLibrary *asset_library = static_cast<asset_system::AssetLibrary *>(ptr->data);
  return !asset_library->is_read_only();
}

static PointerRNA rna_AssetLibrary_user_library_get(PointerRNA *ptr)
{
  const asset_system::AssetLibrary *asset_library = static_cast<asset_system::AssetLibrary *>(
      ptr->data);
  const std::optional<AssetLibraryReference> library_ref = asset_library->library_reference();
  if (!library_ref || (library_ref->type != ASSET_LIBRARY_CUSTOM)) {
    return {};
  }
  bUserAssetLibrary *user_library = BLK_preferences_asset_library_find_index(
      &U, library_ref->custom_library_index);
  return BLR_pointer_create_discrete(nullptr, BLR_UserAssetLibrary, user_library);
}

static const char *rna_AssetLibrary_online_assets_url()
{
  return asset_system::online_essentials_url().c_str();
}

static const char *rna_AssetLibrary_online_assets_cache_path()
{
  return asset_system::online_essentials_cache_directory_path().c_str();
}

static void rna_AssetRepresentation_name_get(PointerRNA *ptr, char *value)
{
  const AssetRepresentation *asset = static_cast<const AssetRepresentation *>(ptr->data);
  const StringRefNull name = asset->get_name();
  BLD_strncpy(value, name.c_str(), name.size() + 1);
}

static int rna_AssetRepresentation_name_length(PointerRNA *ptr)
{
  const AssetRepresentation *asset = static_cast<const AssetRepresentation *>(ptr->data);
  const StringRefNull name = asset->get_name();
  return name.size();
}

static PointerRNA rna_AssetRepresentation_owner_asset_library_get(PointerRNA *ptr)
{
  AssetRepresentation *asset = static_cast<AssetRepresentation *>(ptr->data);
  return BLR_pointer_create_discrete(nullptr, BLR_AssetLibrary, &asset->owner_asset_library());
}

static PointerRNA rna_AssetRepresentation_metadata_get(PointerRNA *ptr)
{
  const AssetRepresentation *asset = static_cast<const AssetRepresentation *>(ptr->data);

  AssetMetaData &asset_data = asset->get_metadata();

  /* Note that for local ID assets, the asset metadata is owned by the ID. Let the pointer inherit
   * accordingly, so that the #PointerRNA.owner_id is set to the ID, and the metadata can be
   * recognized as editable. */

  if (asset->is_local_id()) {
    PointerRNA id_ptr = BLR_id_pointer_create(asset->local_id());
    return BLR_pointer_create_with_parent(id_ptr, BLR_AssetMetaData, &asset_data);
  }

  return BLR_pointer_create_with_parent(*ptr, BLR_AssetMetaData, &asset_data);
}

static int rna_AssetRepresentation_id_type_get(PointerRNA *ptr)
{
  const AssetRepresentation *asset = static_cast<const AssetRepresentation *>(ptr->data);
  return asset->get_id_type();
}

static PointerRNA rna_AssetRepresentation_local_id_get(PointerRNA *ptr)
{
  const AssetRepresentation *asset = static_cast<const AssetRepresentation *>(ptr->data);
  return BLR_id_pointer_create(asset->local_id());
}

static void rna_AssetRepresentation_full_library_path_get(PointerRNA *ptr, char *value)
{
  const AssetRepresentation *asset = static_cast<const AssetRepresentation *>(ptr->data);
  const std::string full_library_path = asset->full_library_path();
  BLD_strncpy(value, full_library_path.c_str(), full_library_path.size() + 1);
}

static int rna_AssetRepresentation_full_library_path_length(PointerRNA *ptr)
{
  const AssetRepresentation *asset = static_cast<const AssetRepresentation *>(ptr->data);
  const std::string full_library_path = asset->full_library_path();
  return full_library_path.size();
}

static void rna_AssetRepresentation_full_path_get(PointerRNA *ptr, char *value)
{
  const AssetRepresentation *asset = static_cast<const AssetRepresentation *>(ptr->data);
  const std::string full_path = asset->full_path();
  BLD_strncpy(value, full_path.c_str(), full_path.size() + 1);
}

static int rna_AssetRepresentation_full_path_length(PointerRNA *ptr)
{
  const AssetRepresentation *asset = static_cast<const AssetRepresentation *>(ptr->data);
  const std::string full_path = asset->full_path();
  return full_path.size();
}

static bool rna_AssetRepresentation_is_online_get(PointerRNA *ptr)
{
  const AssetRepresentation *asset = static_cast<const AssetRepresentation *>(ptr->data);
  return asset->is_online_only();
}

const EnumPropertyItem *rna_asset_library_ui_reference_itemf(bContext * /*C*/,
                                                             PointerRNA * /*ptr*/,
                                                             PropertyRNA * /*prop*/,
                                                             bool *r_free)
{

  EnumPropertyItem *item = nullptr;
  int totitem = 0;
  BLR_enum_item_add(&item, &totitem, &rna_enum_asset_library_type_items[0]);
  BLR_enum_item_add_separator(&item, &totitem);
  BLR_enum_item_add(&item, &totitem, &rna_enum_asset_library_type_items[1]);
  BLR_enum_item_add(&item, &totitem, &rna_enum_asset_library_type_items[2]);
  BLR_enum_item_end(&item, &totitem);
  *r_free = true;
  return item;

}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_asset_tag(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "AssetTag", nullptr);
  BLR_def_struct_path_func(srna, "rna_AssetTag_path");
  BLR_def_struct_ui_text(srna, "Asset Tag", "User defined tag (name token)");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_editable_func(prop, "rna_AssetTag_editable");
  BLR_def_property_string_maxlength(prop, MAX_NAME);
  BLR_def_property_ui_text(prop, "Name", "The identifier that makes up this tag");
  BLR_def_struct_name_property(srna, prop);
}

static void rna_def_asset_tags_api(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;

  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "AssetTags");
  srna = BLR_def_struct(brna, "AssetTags", nullptr);
  BLR_def_struct_sdna(srna, "AssetMetaData");
  BLR_def_struct_ui_text(srna, "Asset Tags", "Collection of custom asset tags");

  /* Tag collection */
  func = BLR_def_function(srna, "new", "rna_AssetMetaData_tag_new");
  BLR_def_function_ui_description(func, "Add a new tag to this asset");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_REPORTS);
  parm = BLR_def_string(func, "name", nullptr, MAX_NAME, "Name", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_boolean(func,
                         "skip_if_exists",
                         false,
                         "Skip if Exists",
                         "Do not add a new tag if one of the same type already exists");
  /* return type */
  parm = BLR_def_pointer(func, "tag", "AssetTag", "", "New tag");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_AssetMetaData_tag_remove");
  BLR_def_function_ui_description(func, "Remove an existing tag from this asset");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_REPORTS);
  /* tag to remove */
  parm = BLR_def_pointer(func, "tag", "AssetTag", "", "Removed tag");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

static void rna_def_asset_data(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "AssetMetaData", nullptr);
  BLR_def_struct_path_func(srna, "rna_AssetMetaData_path");
  BLR_def_struct_ui_text(srna, "Asset Data", "Additional data stored for an asset data-block");
  //  BLR_def_struct_ui_icon(srna, ICON_ASSET); /* TODO: Icon doesn't exist! */
  /* The struct has custom properties, but no pointer properties to other IDs! */
  /* FIXME: These need to remain 'user-defined' properties for now, as they are _not_ accessible
   * through RNA system.
   * Current situation is not great, as these idprops are technically system-defined (users have no
   * access/control over them), yet they behave as user-defined ones.
   * Ultimately it's a similar issue as with the 'Node Modifier' - though not sure the same
   * solution (actually using RNA access to them) would be desired here?. */
  BLR_def_struct_idprops_func(srna, "rna_AssetMetaData_idprops");
  BLR_def_struct_flag(srna, STRUCT_NO_DATABLOCK_IDPROPERTIES); /* Mandatory! */

  prop = BLR_def_property(srna, "author", PROP_STRING, PROP_NONE);
  BLR_def_property_editable_func(prop, "rna_AssetMetaData_editable");
  BLR_def_property_string_funcs(prop,
                                "rna_AssetMetaData_author_get",
                                "rna_AssetMetaData_author_length",
                                "rna_AssetMetaData_author_set");
  BLR_def_property_ui_text(prop, "Author", "Name of the creator of the asset");

  prop = BLR_def_property(srna, "description", PROP_STRING, PROP_NONE);
  BLR_def_property_editable_func(prop, "rna_AssetMetaData_editable");
  BLR_def_property_string_funcs(prop,
                                "rna_AssetMetaData_description_get",
                                "rna_AssetMetaData_description_length",
                                "rna_AssetMetaData_description_set");
  BLR_def_property_ui_text(
      prop, "Description", "A description of the asset to be displayed for the user");

  prop = BLR_def_property(srna, "copyright", PROP_STRING, PROP_NONE);
  BLR_def_property_editable_func(prop, "rna_AssetMetaData_editable");
  BLR_def_property_string_funcs(prop,
                                "rna_AssetMetaData_copyright_get",
                                "rna_AssetMetaData_copyright_length",
                                "rna_AssetMetaData_copyright_set");
  BLR_def_property_ui_text(
      prop,
      "Copyright",
      "Copyright notice for this asset. An empty copyright notice does not necessarily indicate "
      "that this is copyright-free. Contact the author if any clarification is needed.");

  prop = BLR_def_property(srna, "license", PROP_STRING, PROP_NONE);
  BLR_def_property_editable_func(prop, "rna_AssetMetaData_editable");
  BLR_def_property_string_funcs(prop,
                                "rna_AssetMetaData_license_get",
                                "rna_AssetMetaData_license_length",
                                "rna_AssetMetaData_license_set");
  BLR_def_property_ui_text(prop,
                           "License",
                           "The type of license this asset is distributed under. An empty license "
                           "name does not necessarily indicate that this is free of licensing "
                           "terms. Contact the author if any clarification is needed.");

  prop = BLR_def_property(srna, "tags", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "AssetTag");
  BLR_def_property_editable_func(prop, "rna_AssetMetaData_editable");
  BLR_def_property_ui_text(prop,
                           "Tags",
                           "Custom tags (name tokens) for the asset, used for filtering and "
                           "general asset management");
  rna_def_asset_tags_api(brna, prop);

  prop = BLR_def_property(srna, "active_tag", PROP_INT, PROP_NONE);
  BLR_def_property_int_funcs(prop, nullptr, nullptr, "rna_AssetMetaData_active_tag_range");
  BLR_def_property_ui_text(prop, "Active Tag", "Index of the tag set for editing");

  prop = BLR_def_property(srna, "catalog_id", PROP_STRING, PROP_NONE);
  BLR_def_property_string_funcs(prop,
                                "rna_AssetMetaData_catalog_id_get",
                                "rna_AssetMetaData_catalog_id_length",
                                "rna_AssetMetaData_catalog_id_set");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_AssetMetaData_catalog_id_update");
  BLR_def_property_ui_text(prop,
                           "Catalog UUID",
                           "Identifier for the asset's catalog, used by Blinder to look up the "
                           "asset's catalog path. Must be a UUID according to RFC4122.");

  prop = BLR_def_property(srna, "catalog_simple_name", PROP_STRING, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop,
                           "Catalog Simple Name",
                           "Simple name of the asset's catalog, for debugging and "
                           "data recovery purposes");

  prop = BLR_def_property(srna, "use_preferred_import_method", PROP_BOOLEAN, PROP_BOOLEAN);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", ASSETDATA_USE_OWN_IMPORT_METHOD);
  BLR_def_property_editable_func(prop, "rna_AssetMetaData_editable");
  BLR_def_property_ui_text(
      prop,
      "Use Preferred Import Method",
      "When \"Follow Asset or Preferences\" is selected for the import "
      "method in the Asset Browser, use the preferred import method of this asset");

  prop = BLR_def_property(srna, "preferred_import_method", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_asset_import_method_items);
  BLR_def_property_enum_funcs(
      prop, nullptr, nullptr, "rna_AssetMetaData_preferred_import_method_itemf");
  BLR_def_property_enum_default_func(prop, "rna_AssetMetaData_preferred_import_method_default");
  BLR_def_property_editable_func(prop, "rna_AssetMetaData_editable");
  BLR_def_property_ui_text(prop,
                           "Default Import Method",
                           /* TODO */
                           "");
}

static void rna_def_asset_representation(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "AssetRepresentation", nullptr);
  BLR_def_struct_ui_text(srna,
                         "Asset Representation",
                         "Information about an entity that makes it possible for the asset system "
                         "to deal with the entity as asset");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_FILENAME);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_string_funcs(
      prop, "rna_AssetRepresentation_name_get", "rna_AssetRepresentation_name_length", nullptr);
  BLR_def_property_ui_text(prop, "Name", "");
  BLR_def_struct_name_property(srna, prop);

  prop = BLR_def_property(srna, "owner_asset_library", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "AssetLibrary");
  BLR_def_property_pointer_funcs(
      prop, "rna_AssetRepresentation_owner_asset_library_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Owner Asset Library", "The asset library containing this asset");

  prop = BLR_def_property(srna, "metadata", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "AssetMetaData");
  BLR_def_property_pointer_funcs(
      prop, "rna_AssetRepresentation_metadata_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Asset Metadata", "Additional information about the asset");

  prop = BLR_def_property(srna, "id_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_id_type_items);
  BLR_def_property_enum_funcs(prop, "rna_AssetRepresentation_id_type_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(
      prop,
      "Data-block Type",
      /* Won't ever actually return 'NONE' currently, this is just for information for once non-ID
       * assets are supported. */
      "The type of the data-block, if the asset represents one ('NONE' otherwise)");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_ID);

  prop = BLR_def_property(srna, "local_id", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "ID");
  BLR_def_property_pointer_funcs(
      prop, "rna_AssetRepresentation_local_id_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop,
                           "",
                           "The local data-block this asset represents; only valid if that is a "
                           "data-block in this file");

  prop = BLR_def_property(srna, "full_library_path", PROP_STRING, PROP_FILENAME);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_string_funcs(prop,
                                "rna_AssetRepresentation_full_library_path_get",
                                "rna_AssetRepresentation_full_library_path_length",
                                nullptr);

  BLR_def_property_ui_text(
      prop, "Full Library Path", "Absolute path to the .blend file containing this asset");

  prop = BLR_def_property(srna, "full_path", PROP_STRING, PROP_FILENAME);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_string_funcs(prop,
                                "rna_AssetRepresentation_full_path_get",
                                "rna_AssetRepresentation_full_path_length",
                                nullptr);

  BLR_def_property_ui_text(
      prop,
      "Full Path",
      "Absolute path to the .blend file containing this asset extended with the path "
      "of the asset inside the file");

  prop = BLR_def_property(srna, "is_online", PROP_BOOLEAN, PROP_BOOLEAN);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_boolean_funcs(prop, "rna_AssetRepresentation_is_online_get", nullptr);
  BLR_def_property_ui_text(
      prop, "Is Online", "True if this asset is accessed via internet, not stored on disk");
}

static void rna_def_asset_library_reference(BlenderRNA *brna)
{
  StructRNA *srna = BLR_def_struct(brna, "AssetLibraryReference", nullptr);
  BLR_def_struct_ui_text(
      srna, "Asset Library Reference", "Identifier to refer to the asset library");
}

static void rna_def_asset_library(BlenderRNA *brna)
{
  StructRNA *srna = BLR_def_struct(brna, "AssetLibrary", nullptr);
  BLR_def_struct_ui_text(srna, "Asset Library", "Container for asset catalogs and assets");

  PropertyRNA *prop;

  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_asset_library_type_items);
  BLR_def_property_enum_funcs(prop, "rna_AssetLibrary_type_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Library Type", "");

  prop = BLR_def_property(srna, "is_editable", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(prop, "rna_AssetLibrary_is_editable_get", nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(
      prop,
      "Is Editable",
      "Assets and catalogs in this library can be edited from the current Blinder instance");

  prop = BLR_def_property(srna, "user_library", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "UserAssetLibrary");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_pointer_funcs(
      prop, "rna_AssetLibrary_user_library_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(
      prop, "User Library", "The preferences entry defining this library, if there is one");

  FunctionRNA *func;
  PropertyRNA *parm;

  func = BLR_def_function(srna, "online_assets_url", "rna_AssetLibrary_online_assets_url");
  BLR_def_function_flag(func, FUNC_NO_SELF);
  parm = BLR_def_string(
      func, "url", nullptr, 0, "URL", "Remote location of the Online Essentials library");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(
      srna, "online_assets_cache_path", "rna_AssetLibrary_online_assets_cache_path");
  BLR_def_function_flag(func, FUNC_NO_SELF);
  parm = BLR_def_string(func,
                        "path",
                        nullptr,
                        0,
                        "Path",
                        "Local location of the Online Essentials library's disk cache");
  BLR_def_function_return(func, parm);
}

PropertyRNA *rna_def_asset_library_ui_reference_common(StructRNA *srna,
                                                       const char *get,
                                                       const char *set)
{
  PropertyRNA *prop = BLR_def_property(srna, "asset_library_reference", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_asset_library_type_items);
  BLR_def_property_enum_funcs(prop, get, set, "rna_asset_library_ui_reference_itemf");

  return prop;
}

static void rna_def_asset_weak_reference(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "AssetWeakReference", nullptr);
  BLR_def_struct_ui_text(srna, "Asset Weak Reference", "Weak reference to some asset");

  prop = BLR_def_property(srna, "asset_library_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_asset_library_type_items);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "asset_library_identifier", PROP_STRING, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "relative_asset_identifier", PROP_STRING, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
}

void BLR_def_asset(BlenderRNA *brna)
{
  BLR_define_animate_sdna(false);

  rna_def_asset_tag(brna);
  rna_def_asset_data(brna);
  rna_def_asset_library_reference(brna);
  rna_def_asset_library(brna);
  rna_def_asset_representation(brna);
  rna_def_asset_weak_reference(brna);

  BLR_define_animate_sdna(true);
}

}  // namespace blinder

#endif
