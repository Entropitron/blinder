/* SPDX-FileCopyrightText: 2026 Blinder Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup asset_system
 *
 * Headless no-op stubs for the removed desktop asset browser / asset library system.
 */

#include <cstring>
#include <ostream>
#include <string>

#include "AS_asset_catalog.hh"
#include "AS_asset_catalog_path.hh"
#include "AS_asset_catalog_tree.hh"
#include "AS_asset_library.hh"
#include "AS_asset_representation.hh"
#include "AS_disk_file_hash_service.hh"
#include "AS_essentials_library.hh"
#include "AS_remote_library.hh"

#include "BLD_hash.hh"
#include "BLD_utildefines.hh"

namespace blinder {

namespace asset_system {

class AssetCatalogCollection {};
class AssetCatalogDefinitionFile {};

/* -------------------------------------------------------------------- */
/* AssetCatalogPath */

const char AssetCatalogPath::SEPARATOR = '/';

AssetCatalogPath::AssetCatalogPath(StringRef path) : path_(path) {}

AssetCatalogPath::AssetCatalogPath(std::string path) : path_(std::move(path)) {}

AssetCatalogPath::AssetCatalogPath(const char *path) : path_(path ? path : "") {}

AssetCatalogPath::AssetCatalogPath(AssetCatalogPath &&other_path) noexcept
    : path_(std::move(other_path.path_))
{
}

uint64_t AssetCatalogPath::hash() const
{
  return get_default_hash(path_);
}

uint64_t AssetCatalogPath::length() const
{
  return path_.length();
}

const char *AssetCatalogPath::c_str() const
{
  return path_.c_str();
}

const std::string &AssetCatalogPath::str() const
{
  return path_;
}

StringRefNull AssetCatalogPath::name() const
{
  return path_;
}

bool AssetCatalogPath::operator==(const AssetCatalogPath &other_path) const
{
  return path_ == other_path.path_;
}

bool AssetCatalogPath::operator!=(const AssetCatalogPath &other_path) const
{
  return path_ != other_path.path_;
}

bool AssetCatalogPath::operator<(const AssetCatalogPath &other_path) const
{
  return path_ < other_path.path_;
}

AssetCatalogPath AssetCatalogPath::operator/(const AssetCatalogPath &path_to_append) const
{
  if (path_.empty()) {
    return path_to_append;
  }
  if (path_to_append.path_.empty()) {
    return *this;
  }
  return AssetCatalogPath(path_ + SEPARATOR + path_to_append.path_);
}

AssetCatalogPath::operator bool() const
{
  return !path_.empty();
}

AssetCatalogPath AssetCatalogPath::from_user_input(const char *path)
{
  return AssetCatalogPath(path ? path : "");
}

AssetCatalogPath AssetCatalogPath::cleanup() const
{
  return *this;
}

bool AssetCatalogPath::is_contained_in(const AssetCatalogPath & /*other_path*/) const
{
  return false;
}

AssetCatalogPath AssetCatalogPath::parent() const
{
  return {};
}

AssetCatalogPath AssetCatalogPath::rebase(const AssetCatalogPath & /*from_path*/,
                                          const AssetCatalogPath & /*to_path*/) const
{
  return {};
}

void AssetCatalogPath::iterate_components(ComponentIteratorFn /*callback*/) const {}

std::string AssetCatalogPath::cleanup_component(StringRef component_name)
{
  return component_name;
}

std::ostream &operator<<(std::ostream &stream, const AssetCatalogPath &path_to_append)
{
  stream << path_to_append.path_;
  return stream;
}

/* -------------------------------------------------------------------- */
/* AssetCatalog / AssetCatalogFilter / AssetCatalogService */

const CatalogFilePath AssetCatalogService::DEFAULT_CATALOG_FILENAME = "blender_assets.cats.txt";

AssetCatalog::AssetCatalog(CatalogID catalog_id,
                           const AssetCatalogPath &path,
                           const std::string &simple_name)
    : catalog_id(catalog_id), path(path), simple_name(simple_name)
{
}

std::unique_ptr<AssetCatalog> AssetCatalog::from_path(const AssetCatalogPath &path)
{
  return std::make_unique<AssetCatalog>(UUID(), path, path.str());
}

void AssetCatalog::simple_name_refresh() {}

std::string AssetCatalog::sensible_simple_name_for_path(const AssetCatalogPath &path)
{
  return path.str();
}

AssetCatalogFilter::AssetCatalogFilter(Set<CatalogID> &&matching_catalog_ids,
                                       Set<CatalogID> &&known_catalog_ids)
    : matching_catalog_ids_(std::move(matching_catalog_ids)),
      known_catalog_ids_(std::move(known_catalog_ids))
{
}

bool AssetCatalogFilter::contains(CatalogID /*asset_catalog_id*/) const
{
  return false;
}

bool AssetCatalogFilter::is_known(CatalogID /*asset_catalog_id*/) const
{
  return false;
}

AssetCatalogService::AssetCatalogService(const CatalogFilePath &asset_library_root,
                                         std::optional<read_only_tag> read_only_tag)
    : asset_library_root_(asset_library_root), is_read_only_(read_only_tag.has_value())
{
}

AssetCatalogService::AssetCatalogService(read_only_tag) : is_read_only_(true) {}

AssetCatalogService::~AssetCatalogService() = default;

void AssetCatalogService::tag_has_unsaved_changes(AssetCatalog * /*edited_catalog*/) {}

bool AssetCatalogService::has_unsaved_changes() const
{
  return false;
}

bool AssetCatalogService::is_read_only() const
{
  return is_read_only_;
}

void AssetCatalogService::load_from_disk() {}

void AssetCatalogService::load_from_disk(const CatalogFilePath & /*file_or_directory_path*/) {}

void AssetCatalogService::add_from_existing(
    const AssetCatalogService & /*other_service*/,
    FunctionRef<void(const AssetCatalog &existing, const AssetCatalog &to_be_ignored)>
    /*on_duplicate_items*/)
{
}

bool AssetCatalogService::write_to_disk(const CatalogFilePath & /*blend_file_path*/)
{
  return true;
}

void AssetCatalogService::prepare_to_merge_on_write() {}

void AssetCatalogService::reload_catalogs() {}

AssetCatalog *AssetCatalogService::find_catalog(CatalogID /*catalog_id*/) const
{
  return nullptr;
}

AssetCatalog *AssetCatalogService::find_catalog_by_path(const AssetCatalogPath & /*path*/) const
{
  return nullptr;
}

bool AssetCatalogService::is_catalog_known(CatalogID /*catalog_id*/) const
{
  return false;
}

AssetCatalogFilter AssetCatalogService::create_catalog_filter(CatalogID /*active_catalog_id*/) const
{
  return AssetCatalogFilter({}, {});
}

AssetCatalog *AssetCatalogService::create_catalog(const AssetCatalogPath & /*catalog_path*/)
{
  return nullptr;
}

void AssetCatalogService::prune_catalogs_by_path(const AssetCatalogPath & /*path*/) {}

void AssetCatalogService::prune_catalogs_by_id(CatalogID /*catalog_id*/) {}

void AssetCatalogService::update_catalog_path(CatalogID /*catalog_id*/,
                                              const AssetCatalogPath & /*new_catalog_path*/)
{
}

std::shared_ptr<const AssetCatalogTree> AssetCatalogService::catalog_tree()
{
  if (!catalog_tree_) {
    catalog_tree_ = std::make_shared<AssetCatalogTree>();
  }
  return catalog_tree_;
}

bool AssetCatalogService::is_empty() const
{
  return true;
}

void AssetCatalogService::undo_push() {}

void AssetCatalogService::undo() {}

bool AssetCatalogService::is_undo_possbile() const
{
  return false;
}

void AssetCatalogService::redo() {}

bool AssetCatalogService::is_redo_possbile() const
{
  return false;
}

void AssetCatalogService::load_directory_recursive(const CatalogFilePath & /*directory_path*/) {}

void AssetCatalogService::load_single_file(const CatalogFilePath & /*catalog_definition_file_path*/)
{
}

bool AssetCatalogService::write_to_disk_ex(const CatalogFilePath & /*blend_file_path*/)
{
  return true;
}

void AssetCatalogService::untag_has_unsaved_changes() {}

bool AssetCatalogService::is_catalog_known_with_unsaved_changes(CatalogID /*catalog_id*/) const
{
  return false;
}

void AssetCatalogService::purge_catalogs_not_listed(const Set<CatalogID> & /*catalogs_to_keep*/) {}

void AssetCatalogService::delete_catalog_by_id_soft(CatalogID /*catalog_id*/) {}

void AssetCatalogService::delete_catalog_by_id_hard(CatalogID /*catalog_id*/) {}

std::unique_ptr<AssetCatalogDefinitionFile> AssetCatalogService::parse_catalog_file(
    const CatalogFilePath & /*catalog_definition_file_path*/)
{
  return nullptr;
}

std::unique_ptr<AssetCatalogDefinitionFile> AssetCatalogService::construct_cdf_in_memory(
    const CatalogFilePath & /*file_path*/) const
{
  return nullptr;
}

CatalogFilePath AssetCatalogService::find_suitable_cdf_path_for_writing(
    const CatalogFilePath & /*blend_file_path*/)
{
  return {};
}

std::unique_ptr<AssetCatalogTree> AssetCatalogService::read_into_tree() const
{
  return std::make_unique<AssetCatalogTree>();
}

void AssetCatalogService::invalidate_catalog_tree() {}

void AssetCatalogService::create_missing_catalogs() {}

void AssetCatalogService::tag_all_catalogs_as_unsaved_changes() {}

const AssetCatalogDefinitionFile *AssetCatalogService::get_catalog_definition_file() const
{
  return nullptr;
}

static const OwningAssetCatalogMap g_empty_catalog_map;

const OwningAssetCatalogMap &AssetCatalogService::get_catalogs() const
{
  return g_empty_catalog_map;
}

const OwningAssetCatalogMap &AssetCatalogService::get_deleted_catalogs() const
{
  return g_empty_catalog_map;
}

/* -------------------------------------------------------------------- */
/* AssetCatalogTree / AssetCatalogTreeItem */

AssetCatalogTreeItem::AssetCatalogTreeItem(StringRef name,
                                           CatalogID catalog_id,
                                           StringRef simple_name,
                                           const AssetCatalogTreeItem *parent)
    : name_(name), catalog_id_(catalog_id), simple_name_(simple_name), parent_(parent)
{
}

CatalogID AssetCatalogTreeItem::get_catalog_id() const
{
  return catalog_id_;
}

StringRefNull AssetCatalogTreeItem::get_simple_name() const
{
  return simple_name_;
}

StringRefNull AssetCatalogTreeItem::get_name() const
{
  return name_;
}

bool AssetCatalogTreeItem::has_unsaved_changes() const
{
  return has_unsaved_changes_;
}

AssetCatalogPath AssetCatalogTreeItem::catalog_path() const
{
  return AssetCatalogPath(name_);
}

int AssetCatalogTreeItem::count_parents() const
{
  return 0;
}

bool AssetCatalogTreeItem::has_children() const
{
  return !children_.empty();
}

void AssetCatalogTreeItem::foreach_child(ItemIterFn /*callback*/) const {}

void AssetCatalogTreeItem::foreach_item(ItemIterFn /*callback*/) const {}

void AssetCatalogTreeItem::foreach_item_recursive(const ChildMap & /*children_*/,
                                                  ItemIterFn /*callback*/)
{
}

void AssetCatalogTree::insert_item(const AssetCatalog & /*catalog*/,
                                   std::optional<StringRef> /*skip_prefix*/)
{
}

void AssetCatalogTree::foreach_item(ItemIterFn /*callback*/) const {}

void AssetCatalogTree::foreach_root_item(ItemIterFn /*callback*/) const {}

bool AssetCatalogTree::is_empty() const
{
  return true;
}

const AssetCatalogTreeItem *AssetCatalogTree::find_item(const AssetCatalogPath & /*path*/) const
{
  return nullptr;
}

const AssetCatalogTreeItem *AssetCatalogTree::find_root_item(
    const AssetCatalogPath & /*path*/) const
{
  return nullptr;
}

/* -------------------------------------------------------------------- */
/* Essentials / Remote / Hash service */

static const std::string g_empty_str;

StringRefNull essentials_directory_path()
{
  return g_empty_str;
}

StringRefNull online_essentials_cache_directory_path()
{
  return g_empty_str;
}

StringRefNull online_essentials_url()
{
  return g_empty_str;
}

bool is_online_essentials_url(StringRef /*url*/)
{
  return false;
}

bool is_online_essentials_dirpath(StringRef /*dirpath*/)
{
  return false;
}

bool skip_experimental_asset_catalog(const UUID & /*catalog_id*/)
{
  return false;
}

RemoteLibraryDefinitionRef::RemoteLibraryDefinitionRef(
    const bUserAssetLibrary & /*library_definition*/)
    : remote_url(g_empty_str), cache_dirpath(g_empty_str)
{
}

std::string remote_library_top_meta_file_path(const RemoteLibraryDefinitionRef & /*library*/)
{
  return {};
}

bool remote_library_url_ends_with_top_meta_file_name(const StringRef /*url*/)
{
  return false;
}

void foreach_registered_user_remote_library(FunctionRef<void(bUserAssetLibrary &)> /*fn*/) {}

StringRefNull OnlineAssetInfo::asset_file() const
{
  return g_empty_str;
}

float remote_library_total_asset_downloads_progress()
{
  return 0.0f;
}

bool remote_library_has_unfinished_asset_downloads()
{
  return false;
}

void remote_library_request_download(const RemoteLibraryDefinitionRef & /*library_definition*/) {}

void remote_library_cancel_all_listing_downloads(const bContext & /*C*/) {}

void remote_library_request_asset_download(const bContext & /*C*/,
                                           const AssetRepresentation & /*asset*/,
                                           ReportList * /*reports*/)
{
}

void remote_library_request_preview_download(const bContext & /*C*/,
                                             const AssetRepresentation & /*asset*/,
                                             const StringRef /*dst_filepath*/,
                                             ReportList * /*reports*/)
{
}

void remote_library_cancel_all_asset_downloads(bContext & /*C*/) {}

std::string remote_library_cache_directory_path(StringRefNull /*library_dirname*/)
{
  return {};
}

std::string remote_library_cache_directory_path_from_url(StringRef /*remote_url*/)
{
  return {};
}

std::string remote_library_asset_preview_path(const AssetRepresentation & /*asset*/)
{
  return {};
}

void RemoteLibraryLoadingStatus::begin_loading(StringRef /*url*/, float /*timeout*/) {}

void RemoteLibraryLoadingStatus::ping_still_loading(StringRef /*url*/) {}

void RemoteLibraryLoadingStatus::ping_new_pages(StringRef /*url*/) {}

void RemoteLibraryLoadingStatus::ping_new_preview(const bContext & /*C*/,
                                                  StringRef /*preview_full_filepath*/)
{
}

void RemoteLibraryLoadingStatus::ping_asset_file_progress(StringRef /*absolute_file_url*/,
                                                          int64_t /*size_in_bytes*/)
{
}

void RemoteLibraryLoadingStatus::ping_asset_file_download_succeeded(
    const bContext & /*C*/,
    StringRef /*library_url*/,
    StringRef /*absolute_file_url*/,
    StringRef /*local_file_abspath*/)
{
}

void RemoteLibraryLoadingStatus::ping_asset_file_download_failed(
    const bContext & /*C*/,
    StringRef /*library_url*/,
    StringRef /*absolute_file_url*/,
    StringRef /*local_file_abspath*/)
{
}

void RemoteLibraryLoadingStatus::ping_download_queue_done(const bContext & /*C*/) {}

void RemoteLibraryLoadingStatus::ping_metafiles_in_place(StringRef /*url*/) {}

void RemoteLibraryLoadingStatus::set_finished(StringRef /*url*/) {}

void RemoteLibraryLoadingStatus::set_cancelled(const StringRef /*url*/) {}

void RemoteLibraryLoadingStatus::set_failure(StringRef /*url*/,
                                             std::optional<StringRefNull> /*failure_message*/)
{
}

std::optional<StringRefNull> RemoteLibraryLoadingStatus::failure_message(StringRef /*url*/)
{
  return std::nullopt;
}

std::optional<RemoteLibraryLoadingStatus::Status> RemoteLibraryLoadingStatus::status(
    StringRef /*url*/)
{
  return std::nullopt;
}

std::optional<bool> RemoteLibraryLoadingStatus::metafiles_in_place(StringRef /*url*/)
{
  return std::nullopt;
}

std::optional<RemoteLibraryLoadingStatus::FileSystemTimePoint>
RemoteLibraryLoadingStatus::loading_start_time(const StringRef /*url*/)
{
  return std::nullopt;
}

std::optional<RemoteLibraryLoadingStatus::TimePoint> RemoteLibraryLoadingStatus::last_new_pages_time(
    StringRef /*url*/)
{
  return std::nullopt;
}

bool RemoteLibraryLoadingStatus::handle_timeout(StringRef /*url*/)
{
  return false;
}

void RemoteLibraryLoadingStatus::reset_timeout() {}

DiskFileHashService::DiskFileHashService(StringRef storage_path) : storage_path_(storage_path) {}

DiskFileHashService::~DiskFileHashService() = default;

std::string DiskFileHashService::get_hash(StringRef /*filepath*/, StringRef /*hash_algorithm*/)
{
  return {};
}

bool DiskFileHashService::file_matches(StringRef /*filepath*/,
                                       StringRef /*hash_algorithm*/,
                                       StringRef /*hexhash*/,
                                       int64_t /*size_in_bytes*/)
{
  return false;
}

void DiskFileHashService::release_python() {}

std::unique_ptr<DiskFileHashService> disk_file_hash_service_get(StringRef /*storage_path*/)
{
  return nullptr;
}

/* -------------------------------------------------------------------- */
/* AssetRepresentation */

AssetRepresentation::AssetRepresentation(StringRef relative_asset_path,
                                         StringRef name,
                                         int id_type,
                                         std::unique_ptr<AssetMetaData> metadata,
                                         AssetLibrary &owner_asset_library)
    : owner_asset_library_(owner_asset_library),
      relative_identifier_(relative_asset_path),
      asset_(static_cast<ID *>(nullptr))
{
  ExternalAsset ext;
  ext.name = name;
  ext.id_type = id_type;
  ext.metadata_ = std::move(metadata);
  asset_ = std::move(ext);
}

AssetRepresentation::AssetRepresentation(StringRef relative_asset_path,
                                         StringRef name,
                                         int id_type,
                                         std::unique_ptr<AssetMetaData> metadata,
                                         AssetLibrary &owner_asset_library,
                                         OnlineAssetInfo online_info)
    : owner_asset_library_(owner_asset_library),
      relative_identifier_(relative_asset_path),
      asset_(static_cast<ID *>(nullptr))
{
  ExternalAsset ext;
  ext.name = name;
  ext.id_type = id_type;
  ext.metadata_ = std::move(metadata);
  ext.online_info_ = std::make_unique<OnlineAssetInfo>(std::move(online_info));
  asset_ = std::move(ext);
}

AssetRepresentation::AssetRepresentation(ID &id, AssetLibrary &owner_asset_library)
    : owner_asset_library_(owner_asset_library), asset_(&id)
{
}

AssetRepresentation::~AssetRepresentation() = default;

AssetWeakReference AssetRepresentation::make_weak_reference() const
{
  return {};
}

void AssetRepresentation::ensure_previewable(const bContext & /*C*/, ReportList * /*reports*/) {}

PreviewImage *AssetRepresentation::get_preview() const
{
  return nullptr;
}

StringRefNull AssetRepresentation::get_name() const
{
  return g_empty_str;
}

ID_Type AssetRepresentation::get_id_type() const
{
  return ID_OB;
}

static AssetMetaData g_dummy_metadata = {};

AssetMetaData &AssetRepresentation::get_metadata() const
{
  return g_dummy_metadata;
}

StringRefNull AssetRepresentation::library_relative_identifier() const
{
  return relative_identifier_;
}

std::string AssetRepresentation::full_path() const
{
  return {};
}

std::string AssetRepresentation::full_library_path() const
{
  return {};
}

Span<OnlineAssetFile> AssetRepresentation::online_asset_files() const
{
  return {};
}

std::optional<int64_t> AssetRepresentation::online_asset_files_combined_size_in_bytes() const
{
  return std::nullopt;
}

std::optional<StringRefNull> AssetRepresentation::online_asset_preview_url() const
{
  return std::nullopt;
}

std::optional<StringRefNull> AssetRepresentation::online_asset_preview_hash() const
{
  return std::nullopt;
}

void AssetRepresentation::online_asset_mark_downloaded() {}

std::optional<eAssetImportMethod> AssetRepresentation::get_import_method() const
{
  return std::nullopt;
}

bool AssetRepresentation::may_override_import_method() const
{
  return true;
}

bool AssetRepresentation::get_use_relative_path() const
{
  return false;
}

ID *AssetRepresentation::local_id() const
{
  if (const auto *id_ptr = std::get_if<ID *>(&asset_)) {
    return *id_ptr;
  }
  return nullptr;
}

bool AssetRepresentation::is_local_id() const
{
  return std::holds_alternative<ID *>(asset_);
}

bool AssetRepresentation::is_online_only() const
{
  return false;
}

bool AssetRepresentation::is_potentially_editable_asset_blend() const
{
  return false;
}

RemoteAssetFileStatus AssetRepresentation::remote_file_status() const
{
  return RemoteAssetFileStatus::UNSET;
}

void AssetRepresentation::remote_file_status_set(RemoteAssetFileStatus /*status*/) {}

void AssetRepresentation::online_info_set(OnlineAssetInfo /*info*/) {}

bool AssetRepresentation::needs_download() const
{
  return false;
}

AssetLibrary &AssetRepresentation::owner_asset_library() const
{
  return owner_asset_library_;
}

/* -------------------------------------------------------------------- */
/* AssetLibrary */

bool AssetLibrary::save_catalogs_when_file_is_saved = false;

AssetLibrary::AssetLibrary(eAssetLibraryType library_type,
                           bool is_read_only,
                           StringRef name,
                           StringRef root_path)
    : library_type_(library_type),
      is_read_only_(is_read_only),
      name_(name),
      root_path_(std::make_shared<std::string>(root_path)),
      catalog_service_(std::make_shared<AssetCatalogService>())
{
}

AssetLibrary::~AssetLibrary() = default;

void AssetLibrary::foreach_loaded(FunctionRef<void(AssetLibrary &)> /*fn*/,
                                  bool /*include_all_library*/)
{
}

void AssetLibrary::force_remote_listing_download() const {}

const bUserAssetLibrary *AssetLibrary::user_asset_library() const
{
  return nullptr;
}

bool AssetLibrary::use_relative_paths() const
{
  return false;
}

std::optional<StringRefNull> AssetLibrary::remote_url() const
{
  return std::nullopt;
}

std::optional<StringRefNull> AssetLibrary::auth_token() const
{
  return std::nullopt;
}

AssetCatalogService &AssetLibrary::catalog_service() const
{
  return *catalog_service_;
}

std::shared_ptr<AssetCatalogService> AssetLibrary::catalog_service_ptr() const
{
  return catalog_service_;
}

std::weak_ptr<AssetRepresentation> AssetLibrary::add_external_on_disk_asset(
    StringRef /*relative_asset_path*/,
    StringRef /*name*/,
    int /*id_type*/,
    std::unique_ptr<AssetMetaData> /*metadata*/)
{
  return {};
}

std::weak_ptr<AssetRepresentation> AssetLibrary::add_external_online_asset(
    StringRef /*relative_asset_path*/,
    StringRef /*name*/,
    int /*id_type*/,
    std::unique_ptr<AssetMetaData> /*metadata*/,
    OnlineAssetInfo /*online_info*/)
{
  return {};
}

std::weak_ptr<AssetRepresentation> AssetLibrary::add_local_id_asset(ID & /*id*/)
{
  return {};
}

bool AssetLibrary::remove_asset(AssetRepresentation & /*asset*/)
{
  return false;
}

void AssetLibrary::remap_ids_and_remove_invalid(const bke::id::IDRemapper & /*mappings*/) {}

void AssetLibrary::refresh_catalog_simplename(AssetMetaData * /*asset_data*/) {}

void AssetLibrary::load_or_reload_catalogs() {}

void AssetLibrary::on_blend_save_handler_register() {}

void AssetLibrary::on_blend_save_handler_unregister() {}

void AssetLibrary::on_blend_save_post(Main * /*bmain*/,
                                      PointerRNA ** /*pointers*/,
                                      int /*num_pointers*/)
{
}

std::string AssetLibrary::resolve_asset_weak_reference_to_full_path(
    const AssetWeakReference & /*asset_reference*/)
{
  return {};
}

eAssetLibraryType AssetLibrary::library_type() const
{
  return library_type_;
}

StringRefNull AssetLibrary::name() const
{
  return name_;
}

StringRefNull AssetLibrary::root_path() const
{
  return root_path_ ? StringRefNull(*root_path_) : StringRefNull(g_empty_str);
}

bool AssetLibrary::is_read_only() const
{
  return is_read_only_;
}

void AssetLibrary::refresh_catalogs() {}

Vector<AssetLibraryReference> all_valid_asset_library_refs()
{
  return {};
}

AssetLibraryReference all_library_reference()
{
  AssetLibraryReference ref{};
  ref.type = ASSET_LIBRARY_ALL;
  return ref;
}

AssetLibraryReference essentials_library_reference()
{
  AssetLibraryReference ref{};
  ref.type = ASSET_LIBRARY_ESSENTIALS;
  return ref;
}

AssetLibraryReference current_file_library_reference()
{
  AssetLibraryReference ref{};
  ref.type = ASSET_LIBRARY_LOCAL;
  return ref;
}

AssetLibraryReference online_essentials_library_reference()
{
  AssetLibraryReference ref{};
  ref.type = ASSET_LIBRARY_ESSENTIALS;
  return ref;
}

void all_library_tag_catalogs_dirty() {}

void all_library_reload_catalogs_if_dirty() {}

bool is_or_contains_remote_libraries(const AssetLibraryReference & /*reference*/)
{
  return false;
}

bool contains_assets_from_remote_url(const AssetLibrary & /*library*/, StringRef /*remote_url*/)
{
  return false;
}

}  // namespace asset_system

asset_system::AssetLibrary *AS_asset_library_load(const Main * /*bmain*/,
                                                  const AssetLibraryReference & /*library_reference*/)
{
  return nullptr;
}

std::string AS_asset_library_root_path_from_library_ref(
    const AssetLibraryReference & /*library_reference*/)
{
  return {};
}

std::string AS_asset_library_find_suitable_root_path_from_path(StringRefNull /*input_path*/)
{
  return {};
}

std::string AS_asset_library_find_suitable_root_path_from_main(const Main * /*bmain*/)
{
  return {};
}

void AS_asset_libraries_exit() {}

asset_system::AssetLibrary *AS_asset_library_load_from_directory(const char * /*name*/,
                                                                 const char * /*library_dirpath*/)
{
  return nullptr;
}

std::string AS_asset_library_resolve_path(StringRef path)
{
  return path;
}

bool AS_asset_library_has_any_unsaved_catalogs()
{
  return false;
}

void AS_asset_library_remap_ids(const bke::id::IDRemapper & /*mappings*/) {}

void AS_asset_full_path_explode_from_weak_ref(const AssetWeakReference * /*asset_reference*/,
                                              char r_path_buffer[1282],
                                              char **r_dir,
                                              char **r_group,
                                              char **r_name)
{
  if (r_path_buffer) {
    r_path_buffer[0] = '\0';
  }
  if (r_dir) {
    *r_dir = nullptr;
  }
  if (r_group) {
    *r_group = nullptr;
  }
  if (r_name) {
    *r_name = nullptr;
  }
}

void AS_asset_library_import_method_ensure_valid(Main & /*bmain*/) {}

}  // namespace blinder
