/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edasset
 *
 * Asset-library preference helpers that used to live in the preferences editor.
 */

#include "AS_remote_library.hh"

#include "BLI_listbase.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"

#include "BLT_translation.hh"

#include "BKE_context.hh"
#include "BKE_preferences.h"

#include "ED_asset_library_ui.hh"
#include "ED_asset_list.hh"
#include "ED_userpref.hh"

#include "WM_api.hh"

namespace blender {

static constexpr int fixed_library_items = 2;

static Vector<AnyAssetLibraryDefinition> userpref_asset_libraries()
{
  Vector<AnyAssetLibraryDefinition> result;
  result.append(AnyAssetLibraryDefinition{ASSET_LIBRARY_ALL, nullptr});
  result.append(AnyAssetLibraryDefinition{ASSET_LIBRARY_ESSENTIALS, nullptr});

  Vector<bUserAssetLibrary *> extension_libraries;
  for (bUserAssetLibrary &user_library : U.asset_libraries) {
    if (!USER_EXPERIMENTAL_TEST(&U, use_remote_asset_libraries) &&
        (user_library.flag & ASSET_LIBRARY_USE_REMOTE_URL))
    {
      continue;
    }
    if (BKE_preferences_extension_asset_library_repo_get(&U, &user_library)) {
      extension_libraries.append(&user_library);
      continue;
    }
    result.append(AnyAssetLibraryDefinition{ASSET_LIBRARY_CUSTOM, &user_library});
  }

  for (bUserExtensionRepo &repo : U.extension_repos) {
    bool has_repo_row = false;
    for (bUserAssetLibrary *user_library : extension_libraries) {
      if (BKE_preferences_extension_asset_library_repo_get(&U, user_library) != &repo) {
        continue;
      }
      if (!has_repo_row) {
        result.append(AnyAssetLibraryDefinition{ASSET_LIBRARY_CUSTOM, nullptr, &repo});
        has_repo_row = true;
      }
      result.append(AnyAssetLibraryDefinition{ASSET_LIBRARY_CUSTOM, user_library, &repo});
    }
  }
  return result;
}

static int userpref_asset_libraries_count()
{
  if (USER_EXPERIMENTAL_TEST(&U, use_remote_asset_libraries)) {
    int count = U.asset_libraries.count() + fixed_library_items;
    for (bUserExtensionRepo &repo : U.extension_repos) {
      for (bUserAssetLibrary &user_library : U.asset_libraries) {
        if (BKE_preferences_extension_asset_library_repo_get(&U, &user_library) == &repo) {
          count++;
          break;
        }
      }
    }
    return count;
  }
  return userpref_asset_libraries().size();
}

static std::optional<int> userpref_asset_library_index(const bUserAssetLibrary &user_library)
{
  int index = 0;
  for (const AnyAssetLibraryDefinition &library : userpref_asset_libraries()) {
    if (library.user_library == &user_library) {
      return index;
    }
    index++;
  }
  return std::nullopt;
}

bUserAssetLibrary *ED_userpref_asset_library_active_get()
{
  const Vector<AnyAssetLibraryDefinition> libraries = userpref_asset_libraries();
  if (!libraries.index_range().contains(U.active_asset_library)) {
    return nullptr;
  }
  return libraries[U.active_asset_library].user_library;
}

void ED_userpref_asset_library_active_set(const bUserAssetLibrary &asset_library)
{
  if (const std::optional<int> index = userpref_asset_library_index(asset_library)) {
    U.active_asset_library = *index;
  }
}

bUserAssetLibrary *ED_userpref_asset_library_new(const bContext *C,
                                                 const char *name,
                                                 const char *dirpath,
                                                 bUserAssetLibraryAddType library_type,
                                                 bool is_project_defined,
                                                 std::optional<UUID> uuid,
                                                 std::optional<char *> auth_token)
{
  char final_name[FILE_MAX];
  STRNCPY(final_name, name);
  bUserAssetLibrary *new_library = nullptr;

  switch (library_type) {
    case bUserAssetLibraryAddType::Local: {
      char final_dirpath[FILE_MAX];
      STRNCPY(final_dirpath, dirpath);
      BLI_path_slash_rstrip(final_dirpath);
      if (!final_name[0] && !STREQ(final_dirpath, "{project_root}")) {
        BLI_path_split_file_part(final_dirpath, final_name, sizeof(final_name));
      }
      if (!final_name[0]) {
        STRNCPY(final_name, DATA_("Local Asset Library"));
      }
      if (is_project_defined) {
        new_library = BKE_preferences_project_asset_library_add(
            &U, final_name, final_dirpath, uuid);
      }
      else {
        new_library = BKE_preferences_asset_library_add(&U, final_name, final_dirpath);
      }
      break;
    }
    case bUserAssetLibraryAddType::Remote: {
      if (!final_name[0]) {
        BKE_preferences_remote_to_name(dirpath, final_name);
      }
      if (!final_name[0]) {
        STRNCPY(final_name, DATA_("Remote Asset Library"));
      }
      if (is_project_defined) {
        new_library = BKE_preferences_project_remote_asset_library_add(
            &U, final_name, dirpath, auth_token.value_or(nullptr));
      }
      else {
        new_library = BKE_preferences_remote_asset_library_add(
            &U, final_name, dirpath, auth_token.value_or(nullptr));
      }
      break;
    }
  }

  if (!is_project_defined) {
    bUserAssetLibrary *first_project_library = nullptr;
    for (bUserAssetLibrary &library : U.asset_libraries) {
      if (library.flag & ASSET_LIBRARY_PROJECT_DEFINED) {
        first_project_library = &library;
        break;
      }
    }
    if (first_project_library) {
      BLI_remlink(&U.asset_libraries, new_library);
      BLI_insertlinkbefore(&U.asset_libraries, first_project_library, new_library);
    }
  }

  ED_userpref_asset_library_active_set(*new_library);
  if (new_library->flag & ASSET_LIBRARY_USE_REMOTE_URL) {
    asset_system::remote_library_request_download(*new_library);
  }
  WM_main_add_notifier(NC_WINDOW | ND_SPACE_ASSET_PARAMS, nullptr);
  ed::asset::list::clear_all_library(C);
  return new_library;
}

void ED_userpref_asset_library_remove(bContext *C, bUserAssetLibrary *asset_library)
{
  const bool use_remote_libraries = USER_EXPERIMENTAL_TEST(&U, use_remote_asset_libraries);
  const bool is_remote_library = asset_library->flag & ASSET_LIBRARY_USE_REMOTE_URL;
  if (!(is_remote_library && !use_remote_libraries)) {
    BKE_preferences_asset_library_remove(&U, asset_library);
  }
  const int count_remaining = userpref_asset_libraries_count();
  CLAMP(U.active_asset_library, 0, count_remaining - 1);
  WM_main_add_notifier(NC_SPACE | ND_SPACE_ASSET_PARAMS, nullptr);
  ed::asset::list::clear_all_library(C);
}

}  // namespace blender
