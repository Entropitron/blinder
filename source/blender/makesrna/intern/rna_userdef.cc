/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <climits>
#include <cstdlib>

#include "BLD_scene_types.h"
#include "BLD_sequence_types.h"
#include "BLD_userdef_types.h"

#include "BLD_math_base_c.hh"
#include "BLD_math_rotation_c.hh"
#include "BLD_string_utf8_symbols.hh"
#ifdef WIN32
#  include "BLD_winstuff.hh"
#endif

#include "BLDT_date_string.hh"
#include "BLDT_lang.hh"
#include "BLDT_translation.hh"

#include "BLK_studiolight.h"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "GPU_platform.hh"

#include "rna_internal.hh"

#include "UI_interface_c.hh"

#include "WM_api.hh"
#include "WM_keymap.hh"
#include "WM_types.hh"

namespace blinder {

const EnumPropertyItem rna_enum_preference_section_items[] = {
    {USER_SECTION_INTERFACE, "INTERFACE", 0, "Interface", ""},
    {USER_SECTION_VIEWPORT, "VIEWPORT", 0, "Viewport", ""},
    {USER_SECTION_LIGHT, "LIGHTS", 0, "Lights", ""},
    {USER_SECTION_EDITING, "EDITING", 0, "Editing", ""},
    {USER_SECTION_ANIMATION, "ANIMATION", 0, "Animation", ""},
    BLR_ENUM_ITEM_SEPR,
    {USER_SECTION_EXTENSIONS,
     "EXTENSIONS",
     0,
     "Get Extensions",
     "Browse, install and manage extensions from remote and local repositories"},
    BLR_ENUM_ITEM_SEPR,
    {USER_SECTION_ADDONS, "ADDONS", 0, "Add-ons", "Manage add-ons installed via Extensions"},
    {USER_SECTION_ASSETS,
     "ASSETS",
     0,
     "Asset Libraries",
     "Manage remote, local, and extension asset libraries"},
    {USER_SECTION_THEME, "THEMES", 0, "Themes", "Edit and save themes installed via Extensions"},
#if 0 /* def WITH_USERDEF_WORKSPACES */
    BLR_ENUM_ITEM_SEPR,
    {USER_SECTION_WORKSPACE_CONFIG, "WORKSPACE_CONFIG", 0, "Configuration File", ""},
    {USER_SECTION_WORKSPACE_ADDONS, "WORKSPACE_ADDONS", 0, "Add-on Overrides", ""},
    {USER_SECTION_WORKSPACE_KEYMAPS, "WORKSPACE_KEYMAPS", 0, "Keymap Overrides", ""},
#endif
    BLR_ENUM_ITEM_SEPR,
    {USER_SECTION_INPUT, "INPUT", 0, "Input", ""},
    {USER_SECTION_NAVIGATION, "NAVIGATION", 0, "Navigation", ""},
    {USER_SECTION_KEYMAP, "KEYMAP", 0, "Keymap", ""},
    BLR_ENUM_ITEM_SEPR,
    {USER_SECTION_SYSTEM, "SYSTEM", 0, "System", ""},
    {USER_SECTION_SAVE_LOAD, "SAVE_LOAD", 0, "Save & Load", ""},
    {USER_SECTION_FILE_PATHS, "FILE_PATHS", 0, "File Paths", ""},
    BLR_ENUM_ITEM_SEPR,
    {USER_SECTION_DEVELOPER_TOOLS, "DEVELOPER_TOOLS", 0, "Developer Tools", ""},
    {USER_SECTION_EXPERIMENTAL, "EXPERIMENTAL", 0, "Experimental", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

static const EnumPropertyItem rna_enum_date_format_items[] = {
    {int(date_string::DateFormat::Default),
     "DEFAULT",
     0,
     "Default",
     "Default date formatting based on output language"},
    {int(date_string::DateFormat::LE_Slash),
     "LE_SLASH",
     0,
     "dd/mm/yyyy",
     "Date format: dd/mm/yyyy, eg: 27/02/2019"},
    {int(date_string::DateFormat::LE_Dot),
     "LE_DOT",
     0,
     "dd.mm.yyyy",
     "Date format: dd.mm.yyyy, eg: 27.02.2019"},
    {int(date_string::DateFormat::LE_Dash),
     "LE_DASH",
     0,
     "dd-mm-yyyy",
     "Date format: dd-mm-yyyy, eg: 27-02-2019"},
    {int(date_string::DateFormat::ME_Slash),
     "ME_SLASH",
     0,
     "mm/dd/yyyy",
     "Date format: mm/dd/yyyy, eg: 02/27/2019"},
    {int(date_string::DateFormat::BE_Slash),
     "BE_SLASH",
     0,
     "yyyy/mm/dd",
     "Date format: yyyy/mm/dd, eg: 2019/02/27"},
    {int(date_string::DateFormat::BE_Dot),
     "BE_DOT",
     0,
     "yyyy.mm.dd",
     "Date format: yyyy.mm.dd, eg: 2019.02.27"},
    {int(date_string::DateFormat::BE_Dash),
     "BE_DASH",
     0,
     "yyyy-mm-dd",
     "Date format: yyyy-mm-dd, eg: 2019-02-27"},
    {0, nullptr, 0, nullptr, nullptr},
};

static const EnumPropertyItem audio_device_items[] = {
    {0, "None", 0, "None", "No device - there will be no audio output"},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_navigation_mode_items[] = {
    {VIEW_NAVIGATION_WALK,
     "WALK",
     0,
     "Walk",
     "Interactively walk or free navigate around the scene"},
    {VIEW_NAVIGATION_FLY, "FLY", 0, "Fly", "Use fly dynamics to navigate the scene"},
    {0, nullptr, 0, nullptr, nullptr},
};

#if defined(WITH_INTERNATIONAL) || !defined(BLR_RUNTIME)
static const EnumPropertyItem rna_enum_language_default_items[] = {
    {0,
     "DEFAULT",
     0,
     "Automatic (Automatic)",
     "Automatically choose the system-defined language if available, or fall-back to English "
     "(US)"},
    {0, nullptr, 0, nullptr, nullptr},
};
#endif

static const EnumPropertyItem rna_enum_studio_light_type_items[] = {
    {STUDIOLIGHT_TYPE_STUDIO, "STUDIO", 0, "Studio", ""},
    {STUDIOLIGHT_TYPE_WORLD, "WORLD", 0, "World", ""},
    {STUDIOLIGHT_TYPE_MATCAP, "MATCAP", 0, "MatCap", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

static const EnumPropertyItem rna_enum_userdef_viewport_aa_items[] = {
    {SCE_DISPLAY_AA_OFF,
     "OFF",
     0,
     "No Anti-Aliasing",
     "Scene will be rendering without any anti-aliasing"},
    {SCE_DISPLAY_AA_FXAA,
     "FXAA",
     0,
     "Single Pass Anti-Aliasing",
     "Scene will be rendered using a single pass anti-aliasing method (FXAA)"},
    {SCE_DISPLAY_AA_SAMPLES_5,
     "5",
     0,
     "5 Samples",
     "Scene will be rendered using 5 anti-aliasing samples"},
    {SCE_DISPLAY_AA_SAMPLES_8,
     "8",
     0,
     "8 Samples",
     "Scene will be rendered using 8 anti-aliasing samples"},
    {SCE_DISPLAY_AA_SAMPLES_11,
     "11",
     0,
     "11 Samples",
     "Scene will be rendered using 11 anti-aliasing samples"},
    {SCE_DISPLAY_AA_SAMPLES_16,
     "16",
     0,
     "16 Samples",
     "Scene will be rendered using 16 anti-aliasing samples"},
    {SCE_DISPLAY_AA_SAMPLES_32,
     "32",
     0,
     "32 Samples",
     "Scene will be rendered using 32 anti-aliasing samples"},
    {0, nullptr, 0, nullptr, nullptr},
};

static const EnumPropertyItem rna_enum_key_insert_channels[] = {
    {USER_ANIM_KEY_CHANNEL_LOCATION, "LOCATION", 0, "Location", ""},
    {USER_ANIM_KEY_CHANNEL_ROTATION, "ROTATION", 0, "Rotation", ""},
    {USER_ANIM_KEY_CHANNEL_SCALE, "SCALE", 0, "Scale", ""},
    {USER_ANIM_KEY_CHANNEL_ROTATION_MODE, "ROTATE_MODE", 0, "Rotation Mode", ""},
    {USER_ANIM_KEY_CHANNEL_CUSTOM_PROPERTIES, "CUSTOM_PROPS", 0, "Custom Properties", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

static const EnumPropertyItem rna_enum_preference_gpu_backend_items[] = {
    {GPU_BACKEND_OPENGL, "OPENGL", 0, "OpenGL", "Use OpenGL backend"},
    {GPU_BACKEND_METAL, "METAL", 0, "Metal", "Use Metal backend"},
    {GPU_BACKEND_VULKAN, "VULKAN", 0, "Vulkan", "Use Vulkan backend"},
    {0, nullptr, 0, nullptr, nullptr},
};
static const EnumPropertyItem rna_enum_preference_video_decoding_device_items[] = {
    {USER_VIDEO_DECODING_DEVICE_AUTOMATIC,
     "AUTOMATIC",
     0,
     "Automatic",
     "Use the first device that supports the video"},
    {USER_VIDEO_DECODING_DEVICE_VIDEOTOOLBOX, "VIDEOTOOLBOX", 0, "VideoToolbox", ""},
    {USER_VIDEO_DECODING_DEVICE_D3D11VA, "D3D11VA", 0, "Direct3D 11", ""},
    {USER_VIDEO_DECODING_DEVICE_CUDA, "CUDA", 0, "CUDA", ""},
    {USER_VIDEO_DECODING_DEVICE_VULKAN, "VULKAN", 0, "Vulkan", ""},
    {0, nullptr, 0, nullptr, nullptr},
};
static const EnumPropertyItem rna_enum_preference_gpu_preferred_device_items[] = {
    {0, "AUTO", 0, "Auto", "Auto detect best GPU for running Blender"},
    BLR_ENUM_ITEM_SEPR,
    {0, nullptr, 0, nullptr, nullptr},
};

static const EnumPropertyItem rna_enum_preferences_extension_repo_source_type_items[] = {
    {USER_EXTENSION_REPO_SOURCE_USER,
     "USER",
     0,
     "User",
     "Repository managed by the user, stored in user directories"},
    {USER_EXTENSION_REPO_SOURCE_SYSTEM,
     "SYSTEM",
     0,
     "System",
     "Read-only repository provided by the system"},
    {0, nullptr, 0, nullptr, nullptr},
};

}  // namespace blinder

#ifdef BLR_RUNTIME

#  include "AS_remote_library.hh"

#  include "BLD_listbase.hh"
#  include "BLD_math_vector_c.hh"
#  include "BLD_memory_cache.hh"
#  include "BLD_rand_c.hh"
#  include "BLD_string.hh"
#  include "BLD_string_utf8.hh"
#  include "BLD_string_utils.hh"

#  include "BLD_object_types.h"
#  include "BLD_screen_types.h"

#  include "BLK_addon.h"
#  include "BLK_appdir.hh"
#  include "BLK_blender.hh"
#  include "BLK_blender_project.hh"
#  include "BLK_blender_version.h"
#  include "BLK_callbacks.hh"
#  include "BLK_global.hh"
#  include "BLK_idprop.hh"
#  include "BLK_image.hh"
#  include "BLK_image_gpu.hh"
#  include "BLK_main.hh"
#  include "BLK_mesh_runtime.hh"
#  include "BLK_object.hh"
#  include "BLK_object_types.hh"
#  include "BLK_paint.hh"
#  include "BLK_preferences.h"
#  include "BLK_scene.hh"
#  include "BLK_screen.hh"
#  include "BLK_sound.hh"

#  include "DEG_depsgraph.hh"

#  include "GPU_capabilities.hh"
#  include "GPU_select.hh"
#  include "GPU_texture.hh"

#  include "BLDF_api.hh"

#  include "BLD_path_utils.hh"

#  include "MEM_CacheLimiterC-Api.h"
#  include "MEM_guardedalloc.h"

#  include "ED_screen.hh"
#  include "ED_userpref.hh"

#  include "UI_interface.hh"

#  include "AS_asset_library.hh"

namespace blinder {

static void rna_userdef_version_get(PointerRNA *ptr, int *value)
{
  UserDef *userdef = static_cast<UserDef *>(ptr->data);
  value[0] = userdef->versionfile / 100;
  value[1] = userdef->versionfile % 100;
  value[2] = userdef->subversionfile;
}

/** Mark the preferences as being changed so they are saved on exit. */
#  define USERDEF_TAG_DIRTY rna_userdef_is_dirty_update_impl()

void rna_userdef_is_dirty_update_impl()
{
  /* We can't use 'ptr->data' because this update function
   * is used for themes and other nested data. */
  if (U.runtime.is_dirty == false) {
    U.runtime.is_dirty = true;
    WM_main_add_notifier(NC_WINDOW, nullptr);
  }
}

void rna_userdef_is_dirty_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  /* WARNING: never use 'ptr' unless its type is checked. */
  rna_userdef_is_dirty_update_impl();
}

/** Take care not to use this if we expect 'is_dirty' to be tagged. */
static void rna_userdef_ui_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  WM_main_add_notifier(NC_WINDOW, nullptr);
}

static void rna_userdef_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  WM_main_add_notifier(NC_WINDOW, nullptr);
  USERDEF_TAG_DIRTY;
}

static void rna_userdef_update_compact_tabs(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  rna_userdef_update(bmain, scene, ptr);
  auto *wm = bmain->wm.first();
  if (!wm) {
    return;
  }
  for (wmWindow &win : wm->windows) {
    /* Notify regions so they can update its category tab width when showing only tabs. */
    WM_event_add_notifier_ex(wm, &win, NC_SCREEN | NA_EDITED, nullptr);
  }
}

static void rna_userdef_theme_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  /* Recreate gizmos when changing themes. */
  WM_reinit_gizmomap_all(bmain);

  rna_userdef_update(bmain, scene, ptr);
}

static void rna_userdef_theme_text_style_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  const uiStyle *style = ui::style_get();
  BLDF_default_size(style->widget.points);

  rna_userdef_update(bmain, scene, ptr);
}

static void rna_userdef_gizmo_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  WM_reinit_gizmomap_all(bmain);

  rna_userdef_update(bmain, scene, ptr);
}

static void rna_userdef_theme_update_icons(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  rna_userdef_theme_update(bmain, scene, ptr);
}

/* also used by buffer swap switching */
static void rna_userdef_gpu_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  /* font's are stored at each DPI level, without this we can easy load 100's of fonts */
  BLDF_cache_clear();

  WM_main_add_notifier(NC_WINDOW, nullptr);             /* full redraw */
  WM_main_add_notifier(NC_SCREEN | NA_EDITED, nullptr); /* refresh region sizes */
  USERDEF_TAG_DIRTY;
}

static void rna_userdef_gpu_and_text_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  rna_userdef_gpu_update(bmain, scene, ptr);
  WM_main_add_notifier(NC_UI | ND_UI_FONT, nullptr);
  USERDEF_TAG_DIRTY;
}

static void rna_userdef_screen_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  WM_main_add_notifier(NC_WINDOW, nullptr);
  WM_main_add_notifier(NC_SCREEN | NA_EDITED, nullptr); /* refresh region sizes */
  USERDEF_TAG_DIRTY;
}

static void rna_userdef_screen_update_header_default(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  if (U.uiflag & USER_HEADER_FROM_PREF) {
    for (bScreen *screen = bmain->screens.first(); screen;
         screen = static_cast<bScreen *>(screen->id.next))
    {
      BLK_screen_header_alignment_reset(screen);
    }
    rna_userdef_screen_update(bmain, scene, ptr);
  }
  USERDEF_TAG_DIRTY;
}

static void rna_userdef_font_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  BLDF_cache_clear();
  ui::reinit_font();
  ui::update_text_styles();
}

static void rna_userdef_language_update(Main *bmain, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  BLDT_lang_set(nullptr);

  if (!bke::preferences::exists()) {
    /* If changing language without current userprefs, enable all usage options. */
    U.transopts |= (USER_TR_IFACE | USER_TR_TOOLTIPS | USER_TR_REPORTS | USER_TR_NEWDATANAME);
  }

  BLK_callback_exec_null(bmain, BLK_CB_EVT_TRANSLATION_UPDATE_POST);
  WM_main_add_notifier(NC_UI | ND_UI_LANG, nullptr);
  USERDEF_TAG_DIRTY;
}

static void rna_userdef_translation_update(Main *bmain, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  BLK_callback_exec_null(bmain, BLK_CB_EVT_TRANSLATION_UPDATE_POST);
  WM_main_add_notifier(NC_WINDOW, nullptr);
  USERDEF_TAG_DIRTY;
}

static void rna_userdef_asset_library_name_set(PointerRNA *ptr, const char *value)
{
  bUserAssetLibrary *library = static_cast<bUserAssetLibrary *>(ptr->data);
  BLK_preferences_asset_library_name_set(&U, library, value);
}

static StructRNA *rna_UserAssetLibrary_refine(PointerRNA *ptr)
{
  const bUserAssetLibrary *library = static_cast<bUserAssetLibrary *>(ptr->data);
  return (library->flag & ASSET_LIBRARY_PROJECT_DEFINED) ? BLR_ProjectAssetLibrary :
                                                           BLR_PreferencesAssetLibrary;
}

static void rna_userdef_asset_library_path_set(PointerRNA *ptr, const char *value)
{
  bUserAssetLibrary *library = static_cast<bUserAssetLibrary *>(ptr->data);
  BLK_preferences_asset_library_path_set(library, value);
}

int rna_userdef_asset_library_path_editable(const PointerRNA *ptr, const char **r_info)
{
  bUserAssetLibrary *library = (bUserAssetLibrary *)ptr->data;
  if ((library->flag & ASSET_LIBRARY_USE_REMOTE_URL) != 0) {
    *r_info = N_("The download cache directory of remote asset libraries cannot be changed");
    return PropertyFlag(0);
  }

  return PROP_EDITABLE;
}

static void rna_userdef_asset_libraries_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  if (BLR_struct_is_a(ptr->type, BLR_ProjectAssetLibrary)) {
    bke::BlenderProject *project = BLK_blender_project_get(bmain);
    bke::with_blender_project_write_lock([&] { project->is_dirty = true; });
    WM_main_add_notifier(NC_WINDOW, nullptr);
    return;
  }
  rna_userdef_update(bmain, scene, ptr);
}

static void rna_userdef_asset_libraries_refresh(bContext *C, PointerRNA *ptr)
{
  /* Trigger refresh for the Asset Browser. */
  WM_event_add_notifier(C, NC_SPACE | ND_SPACE_ASSET_PARAMS, nullptr);

  if (BLR_struct_is_a(ptr->type, BLR_ProjectAssetLibrary)) {
    Main *bmain = CTX_data_main(C);
    bke::BlenderProject *project = BLK_blender_project_get(bmain);
    bke::with_blender_project_write_lock([&] { project->is_dirty = true; });
    WM_main_add_notifier(NC_WINDOW, nullptr);
    return;
  }
  rna_userdef_update(CTX_data_main(C), CTX_data_scene(C), ptr);
}

static void rna_userdef_asset_library_remote_url_set(PointerRNA *ptr, const char *value)
{
  bUserAssetLibrary *library = (bUserAssetLibrary *)ptr->data;
  BLK_preferences_remote_asset_library_url_set(library, value);
}

static void rna_userdef_asset_library_remote_url_update(bContext *C, PointerRNA *ptr)
{
  bUserAssetLibrary *library = (bUserAssetLibrary *)ptr->data;
  blinder::asset_system::remote_library_request_download(*library);
  rna_userdef_asset_libraries_refresh(C, ptr);
}

static void rna_userdef_asset_library_uuid_get(PointerRNA *ptr, char *value)
{
  const bUserAssetLibrary *library = (bUserAssetLibrary *)ptr->data;
  if (!library->invalid_uuid) {
    BLD_uuid_format(value, library->uuid);
  }
  else {
    value[0] = '\0';
  }
}

static int rna_userdef_asset_library_uuid_length(PointerRNA *ptr)
{
  const bUserAssetLibrary *library = (bUserAssetLibrary *)ptr->data;
  /* UUID_STRING_SIZE - 1 as we exclude the null terminator. */
  return (!library->invalid_uuid) ? UUID_STRING_SIZE - 1 : 0;
}

static void rna_userdef_asset_libraries_use_online_essentials_update(bContext *C, PointerRNA *ptr)
{
  rna_userdef_update(CTX_data_main(C), CTX_data_scene(C), ptr);
}

static void rna_userdef_asset_library_auth_token_get(PointerRNA *ptr, char *value)
{
  bUserAssetLibrary *library = static_cast<bUserAssetLibrary *>(ptr->data);
  if (library->auth_token) {
    strcpy(value, library->auth_token);
  }
  else {
    value[0] = '\0';
  }
}

static int rna_userdef_asset_library_auth_token_length(PointerRNA *ptr)
{
  bUserAssetLibrary *library = static_cast<bUserAssetLibrary *>(ptr->data);
  return (library->auth_token) ? strlen(library->auth_token) : 0;
}

static void rna_userdef_asset_library_auth_token_set(PointerRNA *ptr, const char *value)
{
  bUserAssetLibrary *library = static_cast<bUserAssetLibrary *>(ptr->data);

  if (library->auth_token) {
    /* Replace the existing token with random characters to avoid leaving it in memory. */
    RNG *rng = BLD_rng_new_srandom(uint(intptr_t(library->auth_token)));
    BLD_rng_get_char_n(rng, library->auth_token, strlen(library->auth_token));
    BLD_rng_free(rng);
    /* Now we can more comfortably delete the token. */
    MEM_delete(library->auth_token);
    library->auth_token = nullptr;
  }

  if (value[0]) {
    BLK_preferences_remote_asset_library_auth_token_set(library, value);
  }
}

static void rna_userdef_asset_library_use_auth_token_update(bContext * /*C*/, PointerRNA *ptr)
{
  bUserAssetLibrary *library = static_cast<bUserAssetLibrary *>(ptr->data);
  const bool use_auth_token = (library->flag & ASSET_LIBRARY_USE_AUTH_TOKEN) != 0;

  if (!use_auth_token && library->auth_token) {
    /* Make sure the token is wiped if we are not using it. */
    rna_userdef_asset_library_auth_token_set(ptr, "");
  }
}

/**
 * Use sparingly as a sync may be time consuming.
 * Any change that may cause loading remote data to change behavior
 * (such as the URL or access token) must use this update function.
 */
static void rna_userdef_extension_sync_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  BLK_callback_exec(bmain, &ptr, 1, BLK_CB_EVT_EXTENSION_REPOS_SYNC);
  WM_main_add_notifier(NC_WINDOW, nullptr);
  USERDEF_TAG_DIRTY;
}

static void rna_userdef_extension_repo_name_set(PointerRNA *ptr, const char *value)
{
  bUserExtensionRepo *repo = static_cast<bUserExtensionRepo *>(ptr->data);
  BLK_preferences_extension_repo_name_set(&U, repo, value);
}

static void rna_userdef_extension_repo_module_set(PointerRNA *ptr, const char *value)
{
  Main *bmain = G.main;
  bUserExtensionRepo *repo = static_cast<bUserExtensionRepo *>(ptr->data);
  BLK_callback_exec_null(bmain, BLK_CB_EVT_EXTENSION_REPOS_UPDATE_PRE);
  BLK_preferences_extension_repo_module_set(&U, repo, value);
  BLK_callback_exec_null(bmain, BLK_CB_EVT_EXTENSION_REPOS_UPDATE_POST);
}

static void rna_userdef_extension_repo_custom_directory_set(PointerRNA *ptr, const char *value)
{
  Main *bmain = G.main;
  bUserExtensionRepo *repo = static_cast<bUserExtensionRepo *>(ptr->data);
  BLK_callback_exec_null(bmain, BLK_CB_EVT_EXTENSION_REPOS_UPDATE_PRE);
  BLK_preferences_extension_repo_custom_dirpath_set(repo, value);
  BLK_callback_exec_null(bmain, BLK_CB_EVT_EXTENSION_REPOS_UPDATE_POST);
}

static void rna_userdef_extension_repo_directory_get(PointerRNA *ptr, char *value)
{
  const bUserExtensionRepo *repo = static_cast<bUserExtensionRepo *>(ptr->data);
  BLK_preferences_extension_repo_dirpath_get(repo, value, FILE_MAX);
}

static int rna_userdef_extension_repo_directory_length(PointerRNA *ptr)
{
  const bUserExtensionRepo *repo = static_cast<bUserExtensionRepo *>(ptr->data);
  char dirpath[FILE_MAX];
  return BLK_preferences_extension_repo_dirpath_get(repo, dirpath, sizeof(dirpath));
}

static void rna_userdef_extension_repo_access_token_get(PointerRNA *ptr, char *value)
{
  const bUserExtensionRepo *repo = static_cast<bUserExtensionRepo *>(ptr->data);
  if (repo->access_token) {
    strcpy(value, repo->access_token);
  }
  else {
    value[0] = '\0';
  }
}

static int rna_userdef_extension_repo_access_token_length(PointerRNA *ptr)
{
  const bUserExtensionRepo *repo = static_cast<bUserExtensionRepo *>(ptr->data);
  return (repo->access_token) ? strlen(repo->access_token) : 0;
}

static void rna_userdef_extension_repo_access_token_set(PointerRNA *ptr, const char *value)
{
  bUserExtensionRepo *repo = static_cast<bUserExtensionRepo *>(ptr->data);
  if (repo->access_token) {
    MEM_delete(repo->access_token);
  }
  repo->access_token = value[0] ? BLD_strdup(value) : nullptr;
}

static void rna_userdef_extension_repo_generic_flag_set_impl(PointerRNA *ptr,
                                                             const bool value,
                                                             const eUserExtensionRepo_Flag flag)
{
  Main *bmain = G.main;
  bUserExtensionRepo *repo = static_cast<bUserExtensionRepo *>(ptr->data);
  BLK_callback_exec_null(bmain, BLK_CB_EVT_EXTENSION_REPOS_UPDATE_PRE);
  SET_FLAG_FROM_TEST(repo->flag, value, flag);
  BLK_callback_exec_null(bmain, BLK_CB_EVT_EXTENSION_REPOS_UPDATE_POST);
}

static void rna_userdef_extension_repo_enabled_set(PointerRNA *ptr, bool value)
{
  rna_userdef_extension_repo_generic_flag_set_impl(ptr, !value, USER_EXTENSION_REPO_FLAG_DISABLED);
}

static void rna_userdef_extension_repo_use_custom_directory_set(PointerRNA *ptr, bool value)
{
  rna_userdef_extension_repo_generic_flag_set_impl(
      ptr, value, USER_EXTENSION_REPO_FLAG_USE_CUSTOM_DIRECTORY);
}

static void rna_userdef_extension_repo_use_remote_url_set(PointerRNA *ptr, bool value)
{
  rna_userdef_extension_repo_generic_flag_set_impl(
      ptr, value, USER_EXTENSION_REPO_FLAG_USE_REMOTE_URL);
}

static void rna_userdef_extension_repo_source_set(PointerRNA *ptr, int value)
{
  Main *bmain = G.main;
  bUserExtensionRepo *repo = static_cast<bUserExtensionRepo *>(ptr->data);
  BLK_callback_exec_null(bmain, BLK_CB_EVT_EXTENSION_REPOS_UPDATE_PRE);
  repo->source = eUserExtensionRepo_Source(value);
  BLK_callback_exec_null(bmain, BLK_CB_EVT_EXTENSION_REPOS_UPDATE_POST);
}

static void rna_userdef_script_autoexec_update(Main * /*bmain*/,
                                               Scene * /*scene*/,
                                               PointerRNA *ptr)
{
  UserDef *userdef = static_cast<UserDef *>(ptr->data);
  /* The command line takes precedence over the preference. */
  if (!G.autoexec_override.has_value()) {
    if (userdef->flag & USER_SCRIPT_AUTOEXEC_DISABLE) {
      G.f &= ~G_FLAG_SCRIPT_AUTOEXEC;
    }
    else {
      G.f |= G_FLAG_SCRIPT_AUTOEXEC;
    }
  }

  USERDEF_TAG_DIRTY;
}

static void rna_userdef_use_online_access_set(PointerRNA *ptr, bool value)
{
  /* A `set` function is needed to clear the override flags. */
  UserDef *userdef = static_cast<UserDef *>(ptr->data);

  if ((G.f & G_FLAG_INTERNET_ALLOW) == 0) {
    if (G.f & G_FLAG_INTERNET_OVERRIDE_PREF_OFFLINE) {
      /* The `editable` check should account for this, assert since this is security related. */
      BLD_assert_unreachable();
      return;
    }
  }

  const eUserPref_Flag old_flag = userdef->flag;

  if (value) {
    userdef->flag |= USER_INTERNET_ALLOW;
    G.f |= G_FLAG_INTERNET_ALLOW;
  }
  else {
    userdef->flag &= ~USER_INTERNET_ALLOW;
    G.f &= ~G_FLAG_INTERNET_ALLOW;
  }

  if (old_flag != userdef->flag) {
    /* Also clear the "User pressed 'Continue Offline' once"-flag when toggling internet access.
     * Otherwise users are forever stuck with the 'Continue Offline' choice. */
    userdef->extension_flag &= ~USER_EXTENSION_FLAG_ONLINE_ACCESS_HANDLED;
  }

  /* Once the user edits this option (even to set it to the value it was)
   * it's no longer considered overridden. */
  G.f &= ~G_FLAG_INTERNET_OVERRIDE_PREF_ANY;
}

static int rna_userdef_use_online_access_editable(const PointerRNA * /*ptr*/, const char **r_info)
{
  if ((G.f & G_FLAG_INTERNET_ALLOW) == 0) {
    /* Return 0 when blender was invoked with `--offline-mode` "forced". */
    if (G.f & G_FLAG_INTERNET_OVERRIDE_PREF_OFFLINE) {
      *r_info = N_("Launched with \"--offline-mode\", cannot be changed");
      return 0;
    }
  }
  return PROP_EDITABLE;
}

static void rna_userdef_script_directory_name_set(PointerRNA *ptr, const char *value)
{
  bUserScriptDirectory *script_dir = static_cast<bUserScriptDirectory *>(ptr->data);
  bool value_invalid = false;

  if (!value[0]) {
    value_invalid = true;
  }
  if (STREQ(value, "DEFAULT")) {
    value_invalid = true;
  }

  if (value_invalid) {
    value = DATA_("Untitled");
  }

  STRNCPY_UTF8(script_dir->name, value);
  BLD_uniquename(&U.script_directories,
                 script_dir,
                 value,
                 '.',
                 offsetof(bUserScriptDirectory, name),
                 sizeof(script_dir->name));
}

static bUserScriptDirectory *rna_userdef_script_directory_new()
{
  bUserScriptDirectory *script_dir = MEM_new<bUserScriptDirectory>(__func__);
  BLD_addtail(&U.script_directories, script_dir);
  USERDEF_TAG_DIRTY;
  return script_dir;
}

static void rna_userdef_script_directory_remove(ReportList *reports, PointerRNA *ptr)
{
  bUserScriptDirectory *script_dir = static_cast<bUserScriptDirectory *>(ptr->data);
  if (BLD_findindex(&U.script_directories, script_dir) == -1) {
    BLK_report(reports, RPT_ERROR, "Script directory not found");
    return;
  }

  BLD_freelinkN(&U.script_directories, script_dir);
  ptr->invalidate();
  USERDEF_TAG_DIRTY;
}

static bUserAssetLibrary *rna_userdef_asset_library_new(const bContext *C,
                                                        ReportList *reports,
                                                        const char *name,
                                                        const char *directory,
                                                        const char *remote_url,
                                                        const char *extension_id)
{
  const bool is_remote = remote_url && remote_url[0];
  const bool is_extension = extension_id && extension_id[0];
  if (is_extension && !is_remote) {
    BLK_report(reports, RPT_ERROR, "Extension defined asset libraries require a remote URL");
    return nullptr;
  }
  bUserAssetLibrary *new_library;
  if (is_extension) {
    /* NOTE: don't use #ED_userpref_asset_library_new which activates the library in the UI
     * and requests a download, the extension system manages these libraries. */
    new_library = BLK_preferences_remote_asset_library_add(
        &U, name ? name : "", remote_url, nullptr);
    STRNCPY(new_library->extension_id, extension_id);
    WM_main_add_notifier(NC_WINDOW | ND_SPACE_ASSET_PARAMS, nullptr);
  }
  else {
    new_library = ED_userpref_asset_library_new(
        C,
        name ? name : "",
        is_remote ? remote_url : (directory ? directory : ""),
        is_remote ? bUserAssetLibraryAddType::Remote : bUserAssetLibraryAddType::Local,
        false,
        {},
        {});
  }

  USERDEF_TAG_DIRTY;
  return new_library;
}

static PointerRNA rna_AssetLibraryCollection_active_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(
      *ptr, BLR_UserAssetLibrary, ED_userpref_asset_library_active_get());
}

static void rna_AssetLibraryCollection_active_set(PointerRNA * /*ptr*/,
                                                  PointerRNA value,
                                                  ReportList * /*reports*/)
{
  if (const bUserAssetLibrary *library = static_cast<bUserAssetLibrary *>(value.data)) {
    ED_userpref_asset_library_active_set(*library);
  }
}

static bool rna_userdef_asset_library_is_available(bUserAssetLibrary *library)
{
  return BLK_preferences_asset_library_is_available(&U, library);
}

static void rna_userdef_asset_library_remove(bContext *C, ReportList *reports, PointerRNA *ptr)
{
  bUserAssetLibrary *library = static_cast<bUserAssetLibrary *>(ptr->data);

  if (BLD_findindex(&U.asset_libraries, library) == -1) {
    BLK_report(reports, RPT_ERROR, "Asset Library not found");
    return;
  }

  ED_userpref_asset_library_remove(C, library);

  ptr->invalidate();
  USERDEF_TAG_DIRTY;
}

static bUserExtensionRepo *rna_userdef_extension_repo_new(const char *name,
                                                          const char *module,
                                                          const char *custom_directory,
                                                          const char *remote_url,
                                                          const int source)
{
  Main *bmain = G.main;
  BLK_callback_exec_null(bmain, BLK_CB_EVT_EXTENSION_REPOS_UPDATE_PRE);

  bUserExtensionRepo *repo = BLK_preferences_extension_repo_add(
      &U, name ? name : "", module ? module : "", custom_directory ? custom_directory : "");

  if (remote_url) {
    STRNCPY(repo->remote_url, remote_url);
  }

  if (repo->remote_url[0]) {
    repo->flag |= USER_EXTENSION_REPO_FLAG_USE_REMOTE_URL;
  }
  if (repo->custom_dirpath[0]) {
    repo->flag |= USER_EXTENSION_REPO_FLAG_USE_CUSTOM_DIRECTORY;
  }

  repo->source = eUserExtensionRepo_Source(source);

  BLK_callback_exec_null(bmain, BLK_CB_EVT_EXTENSION_REPOS_UPDATE_POST);
  USERDEF_TAG_DIRTY;
  return repo;
}

static void rna_userdef_extension_repo_remove(ReportList *reports, PointerRNA *ptr)
{
  Main *bmain = G.main;
  BLK_callback_exec_null(bmain, BLK_CB_EVT_EXTENSION_REPOS_UPDATE_PRE);

  bUserExtensionRepo *repo = static_cast<bUserExtensionRepo *>(ptr->data);
  if (BLD_findindex(&U.extension_repos, repo) == -1) {
    BLK_report(reports, RPT_ERROR, "Extension repository not found");
    return;
  }
  BLK_preferences_extension_repo_remove(&U, repo);
  ptr->invalidate();

  BLK_callback_exec_null(bmain, BLK_CB_EVT_EXTENSION_REPOS_UPDATE_POST);
  USERDEF_TAG_DIRTY;
}

static void rna_userdef_load_ui_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  UserDef *userdef = static_cast<UserDef *>(ptr->data);
  if (userdef->flag & USER_FILENOUI) {
    G.fileflags |= G_FILE_NO_UI;
  }
  else {
    G.fileflags &= ~G_FILE_NO_UI;
  }

  USERDEF_TAG_DIRTY;
}

static void rna_userdef_window_csd_params_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
#  ifdef WITH_GHOST_CSD
  WM_window_csd_params_update();
#  endif
  rna_userdef_update(bmain, scene, ptr);
}

static void rna_userdef_gl_texture_limit_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  BLK_image_free_all_gpu_texture_caches(bmain);
  rna_userdef_update(bmain, scene, ptr);
}

static void rna_userdef_undo_steps_set(PointerRNA *ptr, int value)
{
  UserDef *userdef = static_cast<UserDef *>(ptr->data);

  /* Do not allow 1 undo steps, useless and breaks undo/redo process (see #42531). */
  userdef->undosteps = (value == 1) ? 2 : value;
}

static int rna_userdef_autokeymode_get(PointerRNA *ptr)
{
  UserDef *userdef = static_cast<UserDef *>(ptr->data);
  short retval = userdef->autokey_mode;

  if (!(userdef->autokey_mode & AUTOKEY_ON)) {
    retval |= AUTOKEY_ON;
  }

  return retval;
}

static void rna_userdef_autokeymode_set(PointerRNA *ptr, int value)
{
  UserDef *userdef = static_cast<UserDef *>(ptr->data);

  if (value == AUTOKEY_MODE_NORMAL) {
    userdef->autokey_mode |= eAutokey_Mode(AUTOKEY_MODE_NORMAL - AUTOKEY_ON);
    userdef->autokey_mode &= ~eAutokey_Mode(AUTOKEY_MODE_EDITKEYS - AUTOKEY_ON);
  }
  else if (value == AUTOKEY_MODE_EDITKEYS) {
    userdef->autokey_mode |= eAutokey_Mode(AUTOKEY_MODE_EDITKEYS - AUTOKEY_ON);
    userdef->autokey_mode &= ~eAutokey_Mode(AUTOKEY_MODE_NORMAL - AUTOKEY_ON);
  }
}

static void rna_userdef_anim_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  WM_main_add_notifier(NC_SPACE | ND_SPACE_GRAPH, nullptr);
  WM_main_add_notifier(NC_SPACE | ND_SPACE_DOPESHEET, nullptr);
  USERDEF_TAG_DIRTY;
}

static void rna_userdef_input_devices(Main * /*bmain*/, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  WM_init_input_devices();
  USERDEF_TAG_DIRTY;
}

#  ifdef WITH_INPUT_NDOF
static void rna_userdef_ndof_deadzone_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  UserDef *userdef = static_cast<UserDef *>(ptr->data);
  WM_ndof_deadzone_set(userdef->ndof_deadzone);
  USERDEF_TAG_DIRTY;
}
#  endif

static void rna_userdef_keyconfig_reload_update(bContext *C,
                                                Main * /*bmain*/,
                                                Scene * /*scene*/,
                                                PointerRNA * /*ptr*/)
{
  WM_keyconfig_reload(C);
  USERDEF_TAG_DIRTY;
}

static void rna_userdef_timecode_style_set(PointerRNA *ptr, int value)
{
  UserDef *userdef = static_cast<UserDef *>(ptr->data);
  int required_size = userdef->v2d_min_gridsize;

  /* Set the time-code style. */
  userdef->timecode_style = eTimecodeStyles(value);

  /* Adjust the v2d grid-size if needed so that time-codes don't overlap
   * NOTE: most of these have been hand-picked to avoid overlaps while still keeping
   * things from getting too blown out. */
  switch (value) {
    case USER_TIMECODE_MINIMAL:
    case USER_TIMECODE_SECONDS_ONLY:
      /* 35 is great most of the time, but not that great for full-blown */
      required_size = 35;
      break;
    case USER_TIMECODE_SMPTE_MSF:
      required_size = 50;
      break;
    case USER_TIMECODE_SMPTE_FULL:
      /* the granddaddy! */
      required_size = 65;
      break;
    case USER_TIMECODE_MILLISECONDS:
      required_size = 45;
      break;
  }

  if (U.v2d_min_gridsize < required_size) {
    U.v2d_min_gridsize = required_size;
  }
}

static int rna_UserDef_mouse_emulate_3_button_modifier_get(PointerRNA *ptr)
{
#  if !defined(WIN32)
  UserDef *userdef = static_cast<UserDef *>(ptr->data);
  return userdef->mouse_emulate_3_button_modifier;
#  else
  UNUSED_VARS(ptr);
  return USER_EMU_MMB_MOD_ALT;
#  endif
}

static const EnumPropertyItem *rna_UseDef_active_section_itemf(bContext * /*C*/,
                                                               PointerRNA *ptr,
                                                               PropertyRNA * /*prop*/,
                                                               bool *r_free)
{
  UserDef *userdef = static_cast<UserDef *>(ptr->data);
  return BLK_preferences_active_section_itemf(userdef, r_free);
}

static PointerRNA rna_UserDef_view_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_PreferencesView, ptr->data);
}

static PointerRNA rna_UserDef_edit_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_PreferencesEdit, ptr->data);
}

static PointerRNA rna_UserDef_input_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_PreferencesInput, ptr->data);
}

static PointerRNA rna_UserDef_keymap_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_PreferencesKeymap, ptr->data);
}

static PointerRNA rna_UserDef_filepaths_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_PreferencesFilePaths, ptr->data);
}

static PointerRNA rna_UserDef_asset_libraries_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_PreferencesAssetLibraries, ptr->data);
}

static PointerRNA rna_UserDef_extensions_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_PreferencesExtensions, ptr->data);
}

static PointerRNA rna_UserDef_system_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_PreferencesSystem, ptr->data);
}

static PointerRNA rna_UserDef_apps_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_PreferencesApps, ptr->data);
}

/* Reevaluate objects with a subsurf modifier as the last in their modifiers stacks. */
static void rna_UserDef_subdivision_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  Object *ob;

  for (ob = bmain->objects.first(); ob; ob = static_cast<Object *>(ob->id.next)) {
    if (BLK_object_get_last_subsurf_modifier(ob) != nullptr) {
      DEG_id_tag_update(&ob->id, ID_RECALC_GEOMETRY);
    }
  }

  rna_userdef_update(bmain, scene, ptr);
}

static void rna_UserDef_audio_update(bContext *C, PointerRNA * /*ptr*/)
{
  ED_reset_audio_device(C);
  USERDEF_TAG_DIRTY;
}

static void rna_Userdef_memcache_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  const int64_t new_limit = int64_t(U.memcachelimit) * 1024 * 1024;
  MEM_CacheLimiter_set_maximum(new_limit);
  memory_cache::set_approximate_size_limit(new_limit);
  USERDEF_TAG_DIRTY;
}

static void rna_UserDef_weight_color_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  Object *ob;

  for (ob = bmain->objects.first(); ob; ob = static_cast<Object *>(ob->id.next)) {
    if (ob->mode & OB_MODE_WEIGHT_PAINT) {
      DEG_id_tag_update(&ob->id, ID_RECALC_GEOMETRY);
    }
  }

  rna_userdef_update(bmain, scene, ptr);
}

static void rna_UserDef_viewport_lights_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  /* If all lights are off gpu_draw resets them all, see: #27627,
   * so disallow them all to be disabled. */
  if (U.light_param[0].flag == 0 && U.light_param[1].flag == 0 && U.light_param[2].flag == 0 &&
      U.light_param[3].flag == 0)
  {
    SolidLight *light = static_cast<SolidLight *>(ptr->data);
    light->flag |= 1;
  }

  WM_main_add_notifier(NC_SPACE | ND_SPACE_VIEW3D | NS_VIEW3D_GPU, nullptr);
  rna_userdef_update(bmain, scene, ptr);
}

static bool rna_userdef_is_microsoft_store_install_get(PointerRNA * /*ptr*/)
{
#  ifdef WIN32
  return BLD_windows_is_store_install();
#  endif
  return false;
}

static void rna_userdef_autosave_update(Main *bmain, Scene *scene, PointerRNA *ptr)
{
  wmWindowManager *wm = bmain->wm.first();

  if (wm) {
    WM_file_autosave_init(wm);
  }
  rna_userdef_update(bmain, scene, ptr);
}

#  define BLR_USERDEF_EXPERIMENTAL_BOOLEAN_GET(member) \
    static bool rna_userdef_experimental_##member##_get(PointerRNA *ptr) \
    { \
      UserDef *userdef = POINTER_OFFSET(ptr->data, -offsetof(UserDef, experimental)); \
      return USER_EXPERIMENTAL_TEST(userdef, member); \
    }

static bAddon *rna_userdef_addon_new()
{
  ListBaseT<bAddon> *addons_list = &U.addons;
  bAddon *addon = BLK_addon_new();
  BLD_addtail(addons_list, addon);
  USERDEF_TAG_DIRTY;
  return addon;
}

static void rna_userdef_addon_remove(ReportList *reports, PointerRNA *addon_ptr)
{
  ListBaseT<bAddon> *addons_list = &U.addons;
  bAddon *addon = static_cast<bAddon *>(addon_ptr->data);
  if (BLD_findindex(addons_list, addon) == -1) {
    BLK_report(reports, RPT_ERROR, "Add-on is no longer valid");
    return;
  }
  BLD_remlink(addons_list, addon);
  BLK_addon_free(addon);
  addon_ptr->invalidate();
  USERDEF_TAG_DIRTY;
}

static bPathCompare *rna_userdef_pathcompare_new()
{
  bPathCompare *path_cmp = MEM_new<bPathCompare>("bPathCompare");
  BLD_addtail(&U.autoexec_paths, path_cmp);
  USERDEF_TAG_DIRTY;
  return path_cmp;
}

static void rna_userdef_pathcompare_remove(ReportList *reports, PointerRNA *path_cmp_ptr)
{
  bPathCompare *path_cmp = static_cast<bPathCompare *>(path_cmp_ptr->data);
  if (BLD_findindex(&U.autoexec_paths, path_cmp) == -1) {
    BLK_report(reports, RPT_ERROR, "Excluded path is no longer valid");
    return;
  }

  BLD_freelinkN(&U.autoexec_paths, path_cmp);
  path_cmp_ptr->invalidate();
  USERDEF_TAG_DIRTY;
}

static void rna_userdef_temp_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  BLK_tempdir_init(U.tempdir);
  USERDEF_TAG_DIRTY;
}

static void rna_userdef_text_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA * /*ptr*/)
{
  BLDF_cache_clear();
  ui::reinit_font();
  WM_main_add_notifier(NC_WINDOW, nullptr);
  WM_main_add_notifier(NC_UI | ND_UI_FONT, nullptr);
  USERDEF_TAG_DIRTY;
}

static PointerRNA rna_Theme_space_generic_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_ThemeSpaceGeneric, ptr->data);
}

static PointerRNA rna_Theme_gradient_colors_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_ThemeGradientColors, ptr->data);
}

static PointerRNA rna_Theme_space_gradient_get(PointerRNA *ptr)
{
  return BLR_pointer_create_with_parent(*ptr, BLR_ThemeSpaceGradient, ptr->data);
}

static const EnumPropertyItem *rna_userdef_audio_device_itemf(bContext * /*C*/,
                                                              PointerRNA * /*ptr*/,
                                                              PropertyRNA * /*prop*/,
                                                              bool *r_free)
{
  int index = 0;
  int totitem = 0;
  EnumPropertyItem *item = nullptr;

  int i;

  char **names = BLK_sound_get_device_names();

  for (i = 0; names[i]; i++) {
    EnumPropertyItem new_item = {i, names[i], 0, names[i], names[i]};
    BLR_enum_item_add(&item, &totitem, &new_item);
  }

#  if !defined(NDEBUG) || !defined(WITH_AUDASPACE)
  if (i == 0) {
    EnumPropertyItem new_item = {i, "SOUND_NONE", 0, "No Sound", ""};
    BLR_enum_item_add(&item, &totitem, &new_item);
  }
#  endif

  /* may be unused */
  UNUSED_VARS(index, audio_device_items);

  BLR_enum_item_end(&item, &totitem);
  *r_free = true;

  return item;
}

#  ifdef WITH_INTERNATIONAL
static const EnumPropertyItem *rna_lang_enum_properties_itemf(bContext * /*C*/,
                                                              PointerRNA * /*ptr*/,
                                                              PropertyRNA * /*prop*/,
                                                              bool * /*r_free*/)
{
  const EnumPropertyItem *items = BLDT_lang_RNA_enum_properties();
  if (items == nullptr) {
    items = rna_enum_language_default_items;
  }
  return items;
}
#  else
static int rna_lang_enum_properties_get_no_international(PointerRNA * /*ptr*/)
{
  /* This simply prevents warnings when accessing language
   * (since the actual value wont be in the enum, unless already `DEFAULT`). */
  return 0;
}
#  endif

static void rna_Theme_name_set(PointerRNA *ptr, const char *value)
{
  bTheme *btheme = static_cast<bTheme *>(ptr->data);
  STRNCPY_UTF8(btheme->name, value);
  BLD_uniquename(&U.themes, btheme, "Theme", '.', offsetof(bTheme, name), sizeof(btheme->name));
}

static void rna_Addon_module_set(PointerRNA *ptr, const char *value)
{
  bAddon *addon = static_cast<bAddon *>(ptr->data);

  /* The module may be empty (for newly created data), skip the preferences search.
   * Note that changing existing add-ons module isn't a common operation.
   * Support this to allow for an extension repositories module to change at run-time. */
  bAddonPrefType *apt = addon->module[0] ? BLK_addon_pref_type_find(addon->module, true) : nullptr;

  size_t module_len = STRNCPY_UTF8_RLEN(addon->module, value);

  /* Reserve half of `bAddon::module` for a package component.
   * Ensure the trailing component is less than half `sizeof(bAddon::module)`.
   * This is needed because the size of the add-on name should never work on not depending on
   * the user defined module prefix. Trimming off the trailing characters is a silent failure
   * however there isn't a practical way to notify the user an over long name was used.
   * In practice this is something only add-on developers should run into,
   * so it's more of a paper cut for developers. */
  const size_t submodule_len_limit = sizeof(bAddon::module) / 2;
  if (module_len >= submodule_len_limit) [[unlikely]] {
    char *submodule_end = addon->module + module_len;
    char *submodule_beg = addon->module;
    for (size_t i = module_len - 1; i > 0; i--) {
      if (addon->module[i] == '.') {
        submodule_beg = addon->module + i;
        break;
      }
    }
    if ((submodule_end - submodule_beg) > submodule_len_limit) {
      submodule_beg[submodule_len_limit] = '\0';
      BLD_str_utf8_invalid_strip(submodule_beg, submodule_len_limit);
    }
  }

  if (apt) {
    /* Keep the associated preferences. */
    STRNCPY(apt->idname, addon->module);
  }
}

static IDProperty **rna_AddonPref_idprops(PointerRNA *ptr)
{
  return reinterpret_cast<IDProperty **>(&ptr->data);
}

static PointerRNA rna_Addon_preferences_get(PointerRNA *ptr)
{
  bAddon *addon = static_cast<bAddon *>(ptr->data);
  bAddonPrefType *apt = BLK_addon_pref_type_find(addon->module, true);
  if (apt) {
    if (addon->prop == nullptr) {
      /* name is unimportant. */
      addon->prop = bke::idprop::create_group(addon->module, IDP_FLAG_STATIC_TYPE).release();
    }
    return BLR_pointer_create_with_parent(*ptr, apt->rna_ext.srna, addon->prop);
  }
  else {
    return {};
  }
}

static bool rna_AddonPref_unregister(Main *bmain, StructRNA *type)
{
  bAddonPrefType *apt = static_cast<bAddonPrefType *>(BLR_struct_blender_type_get(type));

  if (!apt) {
    return false;
  }
  ui::refresh_for_srna_unregister(bmain, type);
  BLR_struct_free_extension(type, &apt->rna_ext);
  BLR_struct_free(&BLR_blender_rna_get(), type);

  BLK_addon_pref_type_remove(apt);

  /* update while blender is running */
  WM_main_add_notifier(NC_WINDOW, nullptr);
  return true;
}

static StructRNA *rna_AddonPref_register(Main *bmain,
                                         ReportList *reports,
                                         void *data,
                                         const char *identifier,
                                         StructValidateFunc validate,
                                         StructCallbackFunc call,
                                         StructFreeFunc free)
{
  const char *error_prefix = "Registering add-on preferences class:";
  bAddonPrefType *apt, dummy_apt = {{'\0'}};
  bAddon dummy_addon = {nullptr};
  // bool have_function[1];

  /* Setup dummy add-on preference and it's type to store static properties in. */
  PointerRNA dummy_addon_ptr = BLR_pointer_create_discrete(
      nullptr, BLR_AddonPreferences, &dummy_addon);

  /* validate the python class */
  if (validate(&dummy_addon_ptr, data, nullptr /*have_function*/) != 0) {
    return nullptr;
  }

  STRNCPY(dummy_apt.idname, dummy_addon.module);
  if (strlen(identifier) >= sizeof(dummy_apt.idname)) {
    BLK_reportf(reports,
                RPT_ERROR,
                "%s '%s' is too long, maximum length is %d",
                error_prefix,
                identifier,
                int(sizeof(dummy_apt.idname)));
    return nullptr;
  }

  /* Check if we have registered this add-on preference type before, and remove it. */
  apt = BLK_addon_pref_type_find(dummy_addon.module, true);
  if (apt) {
    BLK_reportf(reports,
                RPT_INFO,
                "%s '%s', bl_idname '%s' has been registered before, unregistering previous",
                error_prefix,
                identifier,
                dummy_apt.idname);

    StructRNA *srna = apt->rna_ext.srna;
    if (!(srna && rna_AddonPref_unregister(bmain, srna))) {
      BLK_reportf(reports,
                  RPT_ERROR,
                  "%s '%s', bl_idname '%s' %s",
                  error_prefix,
                  identifier,
                  dummy_apt.idname,
                  srna ? "is built-in" : "could not be unregistered");

      return nullptr;
    }
  }

  /* Create a new add-on preference type. */
  apt = MEM_new_uninitialized<bAddonPrefType>("addonpreftype");
  memcpy(apt, &dummy_apt, sizeof(dummy_apt));
  BLK_addon_pref_type_add(apt);

  apt->rna_ext.srna = BLR_def_struct_ptr(&BLR_blender_rna_get(), identifier, BLR_AddonPreferences);
  apt->rna_ext.data = data;
  apt->rna_ext.call = call;
  apt->rna_ext.free = free;
  BLR_struct_blender_type_set(apt->rna_ext.srna, apt);

  //  apt->draw = (have_function[0]) ? header_draw : nullptr;

  /* update while blender is running */
  WM_main_add_notifier(NC_WINDOW, nullptr);

  return apt->rna_ext.srna;
}

/* placeholder, doesn't do anything useful yet */
static StructRNA *rna_AddonPref_refine(PointerRNA *ptr)
{
  return (ptr->type) ? ptr->type : BLR_AddonPreferences;
}

static float rna_ThemeUI_roundness_get(PointerRNA *ptr)
{
  /* Remap from relative radius to 0..1 range. */
  uiWidgetColors *tui = static_cast<uiWidgetColors *>(ptr->data);
  return tui->roundness * 2.0f;
}

static void rna_ThemeUI_roundness_set(PointerRNA *ptr, float value)
{
  uiWidgetColors *tui = static_cast<uiWidgetColors *>(ptr->data);
  tui->roundness = value * 0.5f;
}

/* Studio Light */
static void rna_UserDef_studiolight_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  rna_iterator_listbase_begin(iter, ptr, &BLK_studiolight_listbase(), nullptr);
}

static void rna_StudioLights_refresh(UserDef * /*userdef*/)
{
  BLK_studiolight_refresh();
}

static void rna_StudioLights_remove(UserDef * /*userdef*/, StudioLight *studio_light)
{
  BLK_studiolight_remove(studio_light);
}

static StudioLight *rna_StudioLights_load(UserDef * /*userdef*/, const char *filepath, int type)
{
  return BLK_studiolight_load(filepath, type);
}

/* TODO: Make it accept arguments. */
static StudioLight *rna_StudioLights_new(UserDef *userdef, const char *filepath)
{
  return BLK_studiolight_create(filepath, userdef->light_param, userdef->light_ambient);
}

/* StudioLight.name */
static void rna_UserDef_studiolight_name_get(PointerRNA *ptr, char *value)
{
  StudioLight *sl = static_cast<StudioLight *>(ptr->data);
  strcpy(value, sl->name);
}

static int rna_UserDef_studiolight_name_length(PointerRNA *ptr)
{
  StudioLight *sl = static_cast<StudioLight *>(ptr->data);
  return strlen(sl->name);
}

/* StudioLight.path */
static void rna_UserDef_studiolight_path_get(PointerRNA *ptr, char *value)
{
  StudioLight *sl = static_cast<StudioLight *>(ptr->data);
  strcpy(value, sl->filepath);
}

static int rna_UserDef_studiolight_path_length(PointerRNA *ptr)
{
  StudioLight *sl = static_cast<StudioLight *>(ptr->data);
  return strlen(sl->filepath);
}

/* StudioLight.index */
static int rna_UserDef_studiolight_index_get(PointerRNA *ptr)
{
  StudioLight *sl = static_cast<StudioLight *>(ptr->data);
  return sl->index;
}

/* StudioLight.is_user_defined */
static bool rna_UserDef_studiolight_is_user_defined_get(PointerRNA *ptr)
{
  StudioLight *sl = static_cast<StudioLight *>(ptr->data);
  return (sl->flag & STUDIOLIGHT_USER_DEFINED) != 0;
}

/* StudioLight.is_user_defined */
static bool rna_UserDef_studiolight_has_specular_highlight_pass_get(PointerRNA *ptr)
{
  StudioLight *sl = static_cast<StudioLight *>(ptr->data);
  return sl->flag & STUDIOLIGHT_SPECULAR_HIGHLIGHT_PASS;
}

/* StudioLight.type */

static int rna_UserDef_studiolight_type_get(PointerRNA *ptr)
{
  StudioLight *sl = static_cast<StudioLight *>(ptr->data);
  return sl->flag & STUDIOLIGHT_FLAG_ORIENTATIONS;
}

/* StudioLight.solid_lights */

static void rna_UserDef_studiolight_solid_lights_begin(CollectionPropertyIterator *iter,
                                                       PointerRNA *ptr)
{
  StudioLight *sl = static_cast<StudioLight *>(ptr->data);
  rna_iterator_array_begin(
      iter, ptr, sl->light, sizeof(*sl->light), ARRAY_SIZE(sl->light), 0, nullptr);
}

static int rna_UserDef_studiolight_solid_lights_length(PointerRNA * /*ptr*/)
{
  return ARRAY_SIZE((static_cast<StudioLight *>(nullptr))->light);
}

/* StudioLight.light_ambient */

static void rna_UserDef_studiolight_light_ambient_get(PointerRNA *ptr, float *values)
{
  StudioLight *sl = static_cast<StudioLight *>(ptr->data);
  copy_v3_v3(values, sl->light_ambient);
}

static const EnumPropertyItem *rna_userdef_date_format_itemf(bContext * /*C*/,
                                                             PointerRNA * /*ptr*/,
                                                             PropertyRNA * /*prop*/,
                                                             bool *r_free)
{
  int totitem = 0;
  EnumPropertyItem *result = nullptr;
  static std::string date_format_names[8];
  const char *lang = BLDT_lang_get();
  for (int i = 0; rna_enum_date_format_items[i].identifier != nullptr; i++) {
    const EnumPropertyItem *item = &rna_enum_date_format_items[i];
    constexpr std::tm test = {59, 59, 11, 20, 2, 60, 5, 139, 0}; /* March 20, 1960 11:59:59 */
    BLD_assert(i <= ARRAY_SIZE(date_format_names) - 1);
    date_format_names[i] = date_string::date(
        test, (i == 0) ? lang : nullptr, date_string::DateFormat(item->value));
    EnumPropertyItem new_item = {
        item->value, item->identifier, 0, date_format_names[i].c_str(), item->description};
    BLR_enum_item_add(&result, &totitem, &new_item);
  }
  BLR_enum_item_end(&result, &totitem);
  *r_free = true;
  return result;
}

int rna_show_statusbar_vram_editable(const PointerRNA * /*ptr*/, const char ** /*r_info*/)
{
  return GPU_mem_stats_supported() ? PROP_EDITABLE : PropertyFlag(0);
}

static const EnumPropertyItem *rna_preference_gpu_backend_itemf(bContext * /*C*/,
                                                                PointerRNA * /*ptr*/,
                                                                PropertyRNA * /*prop*/,
                                                                bool *r_free)
{
  int totitem = 0;
  EnumPropertyItem *result = nullptr;
  for (int i = 0; rna_enum_preference_gpu_backend_items[i].identifier != nullptr; i++) {
    const EnumPropertyItem *item = &rna_enum_preference_gpu_backend_items[i];
#  ifndef WITH_OPENGL_BACKEND
    if (item->value == GPU_BACKEND_OPENGL) {
      continue;
    }
#  endif
#  ifndef WITH_METAL_BACKEND
    if (item->value == GPU_BACKEND_METAL) {
      continue;
    }
#  endif
#  ifndef WITH_VULKAN_BACKEND
    if (item->value == GPU_BACKEND_VULKAN) {
      continue;
    }
#  endif
    BLR_enum_item_add(&result, &totitem, item);
  }

  BLR_enum_item_end(&result, &totitem);
  *r_free = true;
  return result;
}

static const EnumPropertyItem *rna_preference_video_decoding_device_itemf(bContext * /*C*/,
                                                                          PointerRNA * /*ptr*/,
                                                                          PropertyRNA * /*prop*/,
                                                                          bool *r_free)
{
  int totitem = 0;
  EnumPropertyItem *result = nullptr;
  for (int i = 0; rna_enum_preference_video_decoding_device_items[i].identifier != nullptr; i++) {
    const EnumPropertyItem *item = &rna_enum_preference_video_decoding_device_items[i];
#  ifdef __APPLE__
    if (ELEM(item->value,
             USER_VIDEO_DECODING_DEVICE_D3D11VA,
             USER_VIDEO_DECODING_DEVICE_CUDA,
             USER_VIDEO_DECODING_DEVICE_VULKAN))
    {
      continue;
    }
#  elif defined(_WIN32)
    if (item->value == USER_VIDEO_DECODING_DEVICE_VIDEOTOOLBOX) {
      continue;
    }
#  else
    if (ELEM(item->value,
             USER_VIDEO_DECODING_DEVICE_VIDEOTOOLBOX,
             USER_VIDEO_DECODING_DEVICE_D3D11VA))
    {
      continue;
    }
#  endif
    BLR_enum_item_add(&result, &totitem, item);
  }

  BLR_enum_item_end(&result, &totitem);
  *r_free = true;
  return result;
}

static const EnumPropertyItem *rna_preference_gpu_preferred_device_itemf(bContext * /*C*/,
                                                                         PointerRNA * /*ptr*/,
                                                                         PropertyRNA * /*prop*/,
                                                                         bool *r_free)
{
  int totitem = 0;
  EnumPropertyItem *result = nullptr;

  for (int i = 0; rna_enum_preference_gpu_preferred_device_items[i].identifier != nullptr; i++) {
    const EnumPropertyItem *item = &rna_enum_preference_gpu_preferred_device_items[i];
    BLR_enum_item_add(&result, &totitem, item);
  }
  int index = 1;
  for (const GPUDevice &gpu_device : GPU_platform_devices_list()) {
    EnumPropertyItem item = {};
    item.value = index;
    item.identifier = gpu_device.identifier.c_str();
    item.name = gpu_device.name.c_str();
    item.description = gpu_device.name.c_str();
    BLR_enum_item_add(&result, &totitem, &item);
    index += 1;
  }

  BLR_enum_item_end(&result, &totitem);
  *r_free = true;
  return result;
}

static int rna_preference_gpu_preferred_device_get(PointerRNA *ptr)
{
  UserDef *preferences = static_cast<UserDef *>(ptr->data);
  int index = 1;
  for (const GPUDevice &gpu_device : GPU_platform_devices_list()) {
    if (gpu_device.index == preferences->gpu_preferred_index &&
        gpu_device.vendor_id == preferences->gpu_preferred_vendor_id &&
        gpu_device.device_id == preferences->gpu_preferred_device_id)
    {
      /* Offset by one as first item in the list is always auto-detection. */
      return index;
    }
    index += 1;
  }

  return 0;
}

static void rna_preference_gpu_preferred_device_set(PointerRNA *ptr, int value)
{
  UserDef *preferences = static_cast<UserDef *>(ptr->data);
  if (value > 0) {
    value -= 1;
    Span<GPUDevice> devices = GPU_platform_devices_list();
    if (value < devices.size()) {
      const GPUDevice &device = devices[value];
      preferences->gpu_preferred_index = device.index;
      preferences->gpu_preferred_vendor_id = device.vendor_id;
      preferences->gpu_preferred_device_id = device.device_id;
      return;
    }
  }
  preferences->gpu_preferred_index = 0;
  preferences->gpu_preferred_vendor_id = 0u;
  preferences->gpu_preferred_device_id = 0u;
}

static const EnumPropertyItem *rna_preference_asset_libray_import_method_itemf(
    bContext * /*C*/, PointerRNA *ptr, PropertyRNA * /*prop*/, bool *r_free)
{
  const bUserAssetLibrary *library = static_cast<bUserAssetLibrary *>(ptr->data);

  EnumPropertyItem *items = nullptr;
  int items_num = 0;
  for (const EnumPropertyItem *item = rna_enum_asset_import_method_items; item->identifier; item++)
  {
    if ((library->flag & ASSET_LIBRARY_USE_REMOTE_URL) != 0) {
      if (item->value == ASSET_IMPORT_LINK) {
        /* Don't allow linking with remote libraries. */
        continue;
      }
    }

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

int rna_preference_asset_libray_import_method_default(PointerRNA *ptr, PropertyRNA * /*prop*/)
{
  if (BLR_struct_is_a(ptr->type, BLR_ProjectAssetLibrary)) {
    return ASSET_IMPORT_LINK;
  }
  return U.experimental.no_data_block_packing ? ASSET_IMPORT_APPEND_REUSE : ASSET_IMPORT_PACK;
}

static void rna_experimental_no_data_block_packing_update(bContext *C, PointerRNA *ptr)
{
  Main *bmain = CTX_data_main(C);
  Scene *scene = CTX_data_scene(C);
  rna_userdef_update(bmain, scene, ptr);
  AS_asset_library_import_method_ensure_valid(*bmain);
  rna_userdef_asset_libraries_refresh(C, ptr);
}

static void rna_experimental_use_3d_texture_paint_update(bContext *C, PointerRNA *ptr)
{
  Main *bmain = CTX_data_main(C);
  Scene *scene = CTX_data_scene(C);
  rna_userdef_update(bmain, scene, ptr);

  Depsgraph *depsgraph = CTX_data_depsgraph_pointer(C);
  Object *object = CTX_data_active_object(C);
  if (!object || (object->mode & OB_MODE_TEXTURE_PAINT) == 0) {
    return;
  }

  PropertyRNA *prop = BLR_struct_find_property(ptr, "use_3d_texture_paint");
  const bool new_value = BLR_property_boolean_get(ptr, prop);

  if (new_value) {
    if (object->runtime->sculpt_session == nullptr) {
      BLK_object_sculpt_data_create(object);
      DEG_id_tag_update(&object->id, ID_RECALC_GEOMETRY);
      BLK_scene_graph_evaluated_ensure(depsgraph, bmain);
      BLK_sculptsession_update_for_edit(depsgraph, object, true);
    }
  }
  else {
    BLK_sculptsession_free(object);
  }
}

}  // namespace blinder

#else

namespace blinder {

#  define USERDEF_TAG_DIRTY_PROPERTY_UPDATE_ENABLE \
    BLR_define_fallback_property_update(0, "rna_userdef_is_dirty_update")

#  define USERDEF_TAG_DIRTY_PROPERTY_UPDATE_DISABLE BLR_define_fallback_property_update(0, nullptr)

/* TODO(@sergey): This technically belongs to `blenlib`, but we don't link
 * makesrna against it.
 */

/* Get maximum addressable memory in megabytes, */
static size_t max_memory_in_megabytes()
{
  /* Maximum addressable bytes on this platform. */
  const size_t limit_bytes = size_t(1) << (sizeof(size_t[8]) - 1);
  /* Convert it to megabytes and return. */
  return (limit_bytes >> 20);
}

/* Same as #max_memory_in_megabytes, but clipped to int capacity. */
static int max_memory_in_megabytes_int()
{
  const size_t limit_megabytes = max_memory_in_megabytes();
  /* NOTE: The result will fit into integer. */
  return int(min_zz(limit_megabytes, size_t(INT_MAX)));
}

static void rna_def_userdef_theme_ui_font_style(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeFontStyle", nullptr);
  BLR_def_struct_sdna(srna, "uiFontStyle");
  BLR_def_struct_ui_text(srna, "Font Style", "Theme settings for Font");

  prop = BLR_def_property(srna, "points", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_range(prop, 6.0f, 32.0f);
  BLR_def_property_ui_range(prop, 8.0f, 20.0f, 10.0f, 1);
  BLR_def_property_ui_text(prop, "Points", "Font size in points");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_and_text_update");

  prop = BLR_def_property(srna, "character_weight", PROP_INT, PROP_NONE);
  BLR_def_property_int_default(prop, 400);
  BLR_def_property_range(prop, 100.0f, 900.0f);
  BLR_def_property_ui_range(prop, 100.0f, 900.0f, 50, 0);
  BLR_def_property_ui_text(
      prop, "Character Weight", "Weight of the characters. 100-900, 400 is normal.");
  BLR_def_property_update(prop, 0, "rna_userdef_text_update");

  prop = BLR_def_property(srna, "shadow", PROP_INT, PROP_NONE);
  BLR_def_property_range(prop, 0, 6);
  BLR_def_property_ui_text(prop, "Shadow Size", "Shadow type (0 none, 3, 5 blur, 6 outline)");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_text_style_update");

  prop = BLR_def_property(srna, "shadow_offset_x", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "shadx");
  BLR_def_property_range(prop, -10, 10);
  BLR_def_property_ui_text(prop, "Shadow X Offset", "Shadow offset in pixels");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_text_style_update");

  prop = BLR_def_property(srna, "shadow_offset_y", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "shady");
  BLR_def_property_range(prop, -10, 10);
  BLR_def_property_ui_text(prop, "Shadow Y Offset", "Shadow offset in pixels");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_text_style_update");

  prop = BLR_def_property(srna, "shadow_alpha", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "shadowalpha");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Shadow Alpha", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_text_style_update");

  prop = BLR_def_property(srna, "shadow_value", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "shadowcolor");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Shadow Brightness", "Shadow color in gray value");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_text_style_update");
}

static void rna_def_userdef_theme_ui_style(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  rna_def_userdef_theme_ui_font_style(brna);

  srna = BLR_def_struct(brna, "ThemeStyle", nullptr);
  BLR_def_struct_sdna(srna, "uiStyle");
  BLR_def_struct_ui_text(srna, "Style", "Theme settings for style sets");

  prop = BLR_def_property(srna, "panel_title", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "paneltitle");
  BLR_def_property_struct_type(prop, "ThemeFontStyle");
  BLR_def_property_ui_text(prop, "Panel Title Font", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "widget", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "widget");
  BLR_def_property_struct_type(prop, "ThemeFontStyle");
  BLR_def_property_ui_text(prop, "Widget Style", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "tooltip", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "tooltip");
  BLR_def_property_struct_type(prop, "ThemeFontStyle");
  BLR_def_property_ui_text(prop, "Tooltip Style", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_ui_wcol(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeWidgetColors", nullptr);
  BLR_def_struct_sdna(srna, "uiWidgetColors");
  BLR_def_struct_ui_text(srna, "Theme Widget Color Set", "Theme settings for widget color sets");

  prop = BLR_def_property(srna, "outline", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Outline", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "outline_sel", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Outline Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "inner", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Inner", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "inner_sel", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Inner Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "item", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Item", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Text", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "text_sel", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Text Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "show_shaded", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "shaded", 1);
  BLR_def_property_ui_text(prop, "Shaded", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "shadetop", PROP_INT, PROP_NONE);
  BLR_def_property_range(prop, -100, 100);
  BLR_def_property_ui_text(prop, "Shade Top", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "shadedown", PROP_INT, PROP_NONE);
  BLR_def_property_range(prop, -100, 100);
  BLR_def_property_ui_text(prop, "Shade Down", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "roundness", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_funcs(
      prop, "rna_ThemeUI_roundness_get", "rna_ThemeUI_roundness_set", nullptr);
  BLR_def_property_ui_text(prop, "Roundness", "Amount of edge rounding");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_ui_wcol_state(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeWidgetStateColors", nullptr);
  BLR_def_struct_sdna(srna, "uiWidgetStateColors");
  BLR_def_struct_ui_text(
      srna, "Theme Widget State Color", "Theme settings for widget state colors");

  prop = BLR_def_property(srna, "error", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Error", "Color for error items");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "warning", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Warning", "Color for warning items");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "info", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Info", "Color for informational items");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "success", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Success", "Color for successful items");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "inner_anim", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Animated", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "inner_anim_sel", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Animated Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "inner_key", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Keyframe", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "inner_key_sel", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Keyframe Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "inner_driven", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Driven", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "inner_driven_sel", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Driven Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "inner_overridden", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Overridden", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "inner_overridden_sel", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Overridden Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "inner_changed", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Changed", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "inner_changed_sel", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Changed Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "blend", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_ui_text(prop, "Blend", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static const EnumPropertyItem rna_enum_userdef_theme_background_types_items[] = {
    {TH_BACKGROUND_SINGLE_COLOR,
     "SINGLE_COLOR",
     0,
     "Single Color",
     "Use a solid color as viewport background"},
    {TH_BACKGROUND_GRADIENT_LINEAR,
     "LINEAR",
     0,
     "Linear Gradient",
     "Use a screen space vertical linear gradient as viewport background"},
    {TH_BACKGROUND_GRADIENT_RADIAL,
     "RADIAL",
     0,
     "Vignette",
     "Use a radial gradient as viewport background"},
    {0, nullptr, 0, nullptr, nullptr},
};

static void rna_def_userdef_theme_ui_gradient(BlenderRNA *brna)
{
  /* Fake struct, keep this for compatible theme presets. */
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeGradientColors", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(
      srna, "Theme Background Color", "Theme settings for background colors and gradient");

  prop = BLR_def_property(srna, "background_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "background_type");
  BLR_def_property_enum_items(prop, rna_enum_userdef_theme_background_types_items);
  BLR_def_property_ui_text(prop, "Background Type", "Type of background in the 3D viewport");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "high_gradient", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "back");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Gradient High/Off", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "gradient", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "back_grad");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Gradient Low", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_ui(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  rna_def_userdef_theme_ui_wcol(brna);
  rna_def_userdef_theme_ui_wcol_state(brna);
  rna_def_userdef_theme_ui_gradient(brna);

  srna = BLR_def_struct(brna, "ThemeUserInterface", nullptr);
  BLR_def_struct_sdna(srna, "ThemeUI");
  BLR_def_struct_ui_text(
      srna, "Theme User Interface", "Theme settings for user interface elements");

  prop = BLR_def_property(srna, "wcol_regular", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Regular Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_tool", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Tool Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_toolbar_item", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Toolbar Item Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_radio", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Radio Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_text", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Text Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_option", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Option Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_toggle", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Toggle Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_num", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Number Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_numslider", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Slider Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_box", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Box Backdrop Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_curve", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Curve Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_menu", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Menu Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_pulldown", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Pulldown Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_menu_back", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Menu Backdrop Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_pie_menu", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Pie Menu Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_tooltip", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Tooltip Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_menu_item", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Menu Item Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_scroll", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Scroll Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_progress", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Progress Bar Widget Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_list_item", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "List Item Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_state", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "State Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wcol_tab", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Tab Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "menu_shadow_fac", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_ui_text(
      prop, "Panel/Menu Shadow Strength", "Blending factor for panel and menu shadows");
  BLR_def_property_range(prop, 0.01f, 1.0f);
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "menu_shadow_width", PROP_INT, PROP_PIXEL);
  BLR_def_property_ui_text(
      prop, "Panel/Menu Shadow Width", "Width of panel and menu shadows, set to zero to disable");
  BLR_def_property_range(prop, 0.0f, 24.0f);
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "icon_alpha", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_ui_text(
      prop, "Icon Alpha", "Transparency of icons in the interface, to reduce contrast");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "icon_saturation", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_ui_text(prop, "Icon Saturation", "Saturation of icons in the interface");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "widget_emboss", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "widget_emboss");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(
      prop, "Widget Emboss", "Color of the 1px shadow line underlying widgets");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "link", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "link");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Link", "Color of link widgets");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "editor_border", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "editor_border");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Editor Border", "Color of the border between editors");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "editor_outline", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "editor_outline");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(
      prop, "Editor Outline", "Color of the outline of each editor, except the active one");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "editor_outline_active", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "editor_outline_active");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(
      prop, "Active Editor Outline", "Color of the outline of the active editor");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "widget_text_cursor", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "widget_text_cursor");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Text Cursor", "Color of the text insertion cursor (caret)");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "panel_roundness", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_ui_text(
      prop, "Panel Roundness", "Roundness of the corners of panels and sub-panels");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_float_default(prop, 0.4f);
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "panel_header", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_ui_text(prop, "Panel Header", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "panel_title", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Panel Title", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "panel_text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Panel Text", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "panel_back", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_ui_text(prop, "Panel Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "panel_sub_back", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_ui_text(prop, "Sub-Panel Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "panel_outline", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_ui_text(prop, "Panel Outline", "Color of the outline of top-level panels");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "panel_active", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(
      prop, "Active Panel Outline", "Color of the outline of top-level panels that are active");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Transparent Grid */
  prop = BLR_def_property(srna, "transparent_checker_primary", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "transparent_checker_primary");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Primary Color", "Primary color of checkerboard pattern indicating transparent areas");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "transparent_checker_secondary", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "transparent_checker_secondary");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop,
                           "Secondary Color",
                           "Secondary color of checkerboard pattern indicating transparent areas");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "transparent_checker_size", PROP_INT, PROP_PIXEL);
  BLR_def_property_ui_text(
      prop, "Checkerboard Size", "Size of checkerboard pattern indicating transparent areas");
  BLR_def_property_range(prop, 2, 48);
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* axis */
  prop = BLR_def_property(srna, "axis_x", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "xaxis");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "X Axis", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "axis_y", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "yaxis");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Y Axis", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "axis_z", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "zaxis");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Z Axis", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "axis_w", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "waxis");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "W Axis", "W-axis for quaternion and axis-angle rotations");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Generic gizmo colors. */
  prop = BLR_def_property(srna, "gizmo_hi", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "gizmo_hi");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Gizmo Highlight", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "gizmo_primary", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "gizmo_primary");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Gizmo Primary", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "gizmo_secondary", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "gizmo_secondary");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Gizmo Secondary", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "gizmo_view_align", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "gizmo_view_align");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Gizmo View Align", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "gizmo_a", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "gizmo_a");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Gizmo A", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "gizmo_b", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "gizmo_b");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Gizmo B", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Icon colors. */
  prop = BLR_def_property(srna, "icon_scene", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "icon_scene");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Scene", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "icon_collection", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "icon_collection");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Collection", "");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "icon_object", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "icon_object");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Object", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "icon_object_data", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "icon_object_data");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Object Data", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "icon_modifier", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "icon_modifier");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Modifier", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "icon_shading", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "icon_shading");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Shading", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "icon_folder", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "icon_folder");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "File Folders", "Color of folders in the file browser");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "icon_autokey", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "icon_autokey");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(
      prop, "Auto Keying Indicator", "Color of Auto Keying indicator when enabled");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "icon_border_intensity", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "icon_border_intensity");
  BLR_def_property_ui_text(
      prop, "Icon Border", "Control the intensity of the border around themes icons");
  BLR_def_property_ui_range(prop, 0.0, 1.0, 0.1, 2);
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update_icons");
}

/* Asset Shelf region */
static void rna_def_userdef_theme_regions_asset_shelf(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeRegionsAssetShelf", nullptr);
  BLR_def_struct_ui_text(srna, "Asset Shelf Region Theme", "Theme settings for asset shelves");

  prop = BLR_def_property(srna, "back", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "header_back", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Header Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

/* Channels region */
static void rna_def_userdef_theme_regions_channels(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeRegionsChannels", nullptr);
  BLR_def_struct_ui_text(srna, "Source List Region Settings", "");

  prop = BLR_def_property(srna, "back", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Text", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "text_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Selected Text", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

/* Scrubbing / Markers region */
static void rna_def_userdef_theme_regions_scrubbing(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeRegionsScrubbing", nullptr);
  BLR_def_struct_ui_text(srna, "Scrubbing & Markers Region Settings", "");

  prop = BLR_def_property(srna, "back", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Timestamp", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Marker properties */
  prop = BLR_def_property(srna, "time_marker", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Marker", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "time_marker_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Marker Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

/* Sidebar & Toolbar region */
static void rna_def_userdef_theme_regions_sidebars(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeRegionsSidebars", nullptr);
  BLR_def_struct_ui_text(srna, "Sidebar & Toolbar Region Settings", "");

  prop = BLR_def_property(srna, "back", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "tab_back", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Navigation/Tabs Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_regions(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  rna_def_userdef_theme_regions_channels(brna);
  rna_def_userdef_theme_regions_asset_shelf(brna);
  rna_def_userdef_theme_regions_scrubbing(brna);
  rna_def_userdef_theme_regions_sidebars(brna);

  srna = BLR_def_struct(brna, "ThemeRegions", nullptr);
  BLR_def_struct_ui_text(srna,
                         "Shared Region Properties",
                         "Theme settings for regions that are common among editors");

  prop = BLR_def_property(srna, "asset_shelf", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Asset Shelf", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "channels", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Channels", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "scrubbing", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Scrubbing / Markers", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "sidebars", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Toolbar / Sidebar", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_common_anim(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeCommonAnim", nullptr);
  BLR_def_struct_sdna(srna, "ThemeCommonAnim");
  BLR_def_struct_ui_text(srna, "Common Animation Properties", "Shared animation theme properties");

  prop = BLR_def_property(srna, "playhead", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "playhead");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Playhead", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "preview_range", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "preview_range");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Preview Range", "Color of preview range overlay");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "scene_strip_range", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "scene_strip_range");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Scene Strip Range", "Color of scene strip range overlay");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Channel properties */
  prop = BLR_def_property(srna, "channels", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Channels", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "channels_sub", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Sub-channels", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "channel_group", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "channel_group");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Channel Group", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "channel_group_active", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "channel_group_active");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Active Channel Group", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "channel", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Channel", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "channel_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Selected Channel", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Keyframe properties */
  prop = BLR_def_property(srna, "keyframe", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Keyframe", "Color of regular keyframe");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Keyframe Selected", "Color of selected keyframe");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_extreme", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Extreme Keyframe", "Color of extreme keyframe");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_extreme_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Extreme Keyframe Selected", "Color of selected extreme keyframe");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_breakdown", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Breakdown Keyframe", "Color of breakdown keyframe");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_breakdown_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Breakdown Keyframe Selected", "Color of selected breakdown keyframe");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_jitter", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Jitter Keyframe", "Color of jitter keyframe");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_jitter_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Jitter Keyframe Selected", "Color of selected jitter keyframe");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_moving_hold", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Moving Hold Keyframe", "Color of moving hold keyframe");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_moving_hold_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Moving Hold Keyframe Selected", "Color of selected moving hold keyframe");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_generated", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Generated Keyframe", "Color of generated keyframe");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_generated_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Generated Keyframe Selected", "Color of selected generated keyframe");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "long_key", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Long Key", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "long_key_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Long Key Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_common_curves(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeCommonCurves", nullptr);
  BLR_def_struct_sdna(srna, "ThemeCommonCurves");
  BLR_def_struct_ui_text(srna, "Common Curve Properties", "Shared curve theme properties");

  /* Curve handle colors. */
  prop = BLR_def_property(srna, "handle_free", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "handle_free");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Free Handle", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "handle_sel_free", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "handle_sel_free");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Free Handle Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "handle_auto", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "handle_auto");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Auto Handle", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "handle_sel_auto", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "handle_sel_auto");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Auto Handle Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "handle_vect", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "handle_vect");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Vector Handle", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "handle_sel_vect", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "handle_sel_vect");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Vector Handle Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "handle_align", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "handle_align");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Align Handle", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "handle_sel_align", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "handle_sel_align");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Align Handle Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "handle_auto_clamped", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "handle_auto_clamped");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Auto-Clamped Handle", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "handle_sel_auto_clamped", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "handle_sel_auto_clamped");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Auto-Clamped Handle Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Curve handle point colors & size. */
  prop = BLR_def_property(srna, "handle_vertex", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Handle Vertex", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "handle_vertex_select", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Handle Vertex Select", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "handle_vertex_size", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 1, 100);
  BLR_def_property_ui_text(prop, "Handle Vertex Size", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_common(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  rna_def_userdef_theme_common_anim(brna);
  rna_def_userdef_theme_common_curves(brna);

  srna = BLR_def_struct(brna, "ThemeCommon", nullptr);
  BLR_def_struct_ui_text(
      srna, "Common Theme Properties", "Theme properties shared by different editors");

  prop = BLR_def_property(srna, "anim", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Animation", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "curves", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(prop, "Curves", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_common(StructRNA *srna)
{
  PropertyRNA *prop;

  /* header */
  prop = BLR_def_property(srna, "header", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Header", "");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Text", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "text_hi", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Text Highlight", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_gradient(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeSpaceGradient", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Space Settings", "");

  /* gradient/background settings */
  prop = BLR_def_property(srna, "gradients", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "ThemeGradientColors");
  BLR_def_property_pointer_funcs(prop, "rna_Theme_gradient_colors_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Gradient Colors", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  rna_def_userdef_theme_space_common(srna);
}

static void rna_def_userdef_theme_space_generic(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeSpaceGeneric", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Space Settings", "");

  prop = BLR_def_property(srna, "back", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Window Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  rna_def_userdef_theme_space_common(srna);
}

static void rna_def_userdef_theme_spaces_main(StructRNA *srna)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "space", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "ThemeSpaceGeneric");
  BLR_def_property_pointer_funcs(prop, "rna_Theme_space_generic_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Theme Space", "Settings for space");
}

static void rna_def_userdef_theme_spaces_gradient(StructRNA *srna)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "space", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "ThemeSpaceGradient");
  BLR_def_property_pointer_funcs(prop, "rna_Theme_space_gradient_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Theme Space", "Settings for space");
}

static void rna_def_userdef_theme_spaces_vertex(StructRNA *srna, const bool has_vertex_active)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "vertex", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Vertex", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "vertex_select", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Vertex Select", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  if (has_vertex_active) {
    prop = BLR_def_property(srna, "vertex_active", PROP_FLOAT, PROP_COLOR_GAMMA);
    BLR_def_property_array(prop, 3);
    BLR_def_property_ui_text(prop, "Active Vertex", "");
    BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
  }

  prop = BLR_def_property(srna, "vertex_size", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 1, 32);
  BLR_def_property_ui_text(prop, "Vertex Size", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_spaces_edge(StructRNA *srna)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "edge_select", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Edge Selection", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "edge_mode_select", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Edge Mode Selection", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_spaces_face(StructRNA *srna, const bool has_face_orientation)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "face", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Face", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "face_select", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Face Selection", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "face_mode_select", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Face Mode Selection", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "facedot_size", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 1, 10);
  BLR_def_property_ui_text(prop, "Face Dot Size", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  if (has_face_orientation) {
    prop = BLR_def_property(srna, "face_back", PROP_FLOAT, PROP_COLOR_GAMMA);
    BLR_def_property_array(prop, 4);
    BLR_def_property_ui_text(prop, "Face Orientation Back", "");
    BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

    prop = BLR_def_property(srna, "face_front", PROP_FLOAT, PROP_COLOR_GAMMA);
    BLR_def_property_array(prop, 4);
    BLR_def_property_ui_text(prop, "Face Orientation Front", "");
    BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
  }
}

static void rna_def_userdef_theme_spaces_gpencil(StructRNA *srna)
{
  PropertyRNA *prop;

  prop = BLR_def_property(srna, "gp_wire_edit", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(
      prop, "Grease Pencil Wire Edit", "Grease Pencil wireframe color when in edit mode");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "gp_vertex", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Grease Pencil Vertex", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "gp_vertex_select", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Grease Pencil Vertex Select", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "gp_vertex_size", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 1, 10);
  BLR_def_property_ui_text(prop, "Grease Pencil Vertex Size", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_view3d(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_view3d */

  srna = BLR_def_struct(brna, "ThemeView3D", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme 3D Viewport", "Theme settings for the 3D viewport");

  rna_def_userdef_theme_spaces_gradient(srna);

  /* General Viewport options */

  prop = BLR_def_property(srna, "grid", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Grid", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "grid_major", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Major Grid Lines", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "grid_axis_brightness", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "grid_axis_brightness");
  BLR_def_property_float_default(prop, 0.46);
  BLR_def_property_ui_text(prop, "Grid Axis Brightness", "Brightness of the grid axis lines");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "clipping_border_3d", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Clipping Border", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wire", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Wire", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wire_edit", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Wire Edit", "Color for wireframe when in edit mode, but edge selection is active");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "edge_width", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 1, 32);
  BLR_def_property_ui_text(prop, "Edge Width", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Grease Pencil */

  rna_def_userdef_theme_spaces_gpencil(srna);

  prop = BLR_def_property(srna, "text_grease_pencil", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "time_gp_keyframe");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Grease Pencil Keyframe", "Color for indicating Grease Pencil keyframes");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Object specific options */

  prop = BLR_def_property(srna, "object_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "select");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Object Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "object_active", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "active");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Active Object", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Object type options */

  prop = BLR_def_property(srna, "camera", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Camera", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "empty", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Empty", "");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_ID);
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "light", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "lamp");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Light", "");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_LIGHT);
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "speaker", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Speaker", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Mesh Object specific */

  rna_def_userdef_theme_spaces_vertex(srna, false);
  rna_def_userdef_theme_spaces_edge(srna);
  rna_def_userdef_theme_spaces_face(srna, true);

  prop = BLR_def_property(srna, "bevel", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Bevel", "");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "seam", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Seam", "");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "sharp", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Sharp", "");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "crease", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Crease", "");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_WINDOWMANAGER);
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "freestyle", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Freestyle", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "extra_edge_len", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Edge Length Text", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "extra_edge_angle", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Edge Angle Text", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "extra_face_angle", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Face Angle Text", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "extra_face_area", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Face Area Text", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "editmesh_active", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Active Vertex/Edge/Face", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "normal", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Face Normal", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "vertex_normal", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Vertex Normal", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "split_normal", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "loop_normal");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Custom Normal", "");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "vertex_unreferenced", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Vertex Group Unreferenced", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "face_retopology", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Face Retopology", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Curve Object specific */

  prop = BLR_def_property(srna, "nurb_uline", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nurb_uline");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "NURBS U Lines", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "nurb_vline", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nurb_vline");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "NURBS V Lines", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "nurb_sel_uline", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nurb_sel_uline");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "NURBS Active U Lines", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "nurb_sel_vline", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nurb_sel_vline");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "NURBS Active V Lines", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Armature Object specific. */

  prop = BLR_def_property(srna, "bone_pose", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Bone Pose Selected", "Outline color of selected pose bones");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "bone_pose_active", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Bone Pose Active", "Outline color of active pose bones");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "bone_solid", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Bone Solid", "Default color of the solid shapes of bones");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "bone_locked_weight", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(
      prop,
      "Bone Locked Weight",
      "Shade for bones corresponding to a locked weight group during painting");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* Time specific. */
  prop = BLR_def_property(srna, "before_current_frame", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop,
      "Before Current Frame",
      "The color for things before the current frame (for onion skinning, motion paths, etc.)");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "after_current_frame", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop,
      "After Current Frame",
      "The color for things after the current frame (for onion skinning, motion paths, etc.)");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* misc */

  prop = BLR_def_property(srna, "bundle_solid", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "bundle_solid");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Bundle Solid", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "camera_path", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "camera_path");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Camera Path", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "camera_passepartout", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Camera Passepartout", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "skin_root", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Skin Root", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "view_overlay", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "View Overlay", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "transform", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Transform", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "outline_width", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 1, 5);
  BLR_def_property_ui_text(prop, "Outline Width", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "object_origin_size", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "obcenter_dia");
  BLR_def_property_range(prop, 4, 10);
  BLR_def_property_ui_text(
      prop, "Object Origin Size", "Diameter in pixels for object/light origin display");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_graph(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_graph */
  srna = BLR_def_struct(brna, "ThemeGraphEditor", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Graph Editor", "Theme settings for the graph editor");

  rna_def_userdef_theme_spaces_main(srna);

  prop = BLR_def_property(srna, "grid", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Grid", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  rna_def_userdef_theme_spaces_vertex(srna, true);
}

static void rna_def_userdef_theme_space_file(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_file */

  srna = BLR_def_struct(brna, "ThemeFileBrowser", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme File Browser", "Theme settings for the File Browser");

  rna_def_userdef_theme_spaces_main(srna);

  prop = BLR_def_property(srna, "row_alternate", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Alternate Rows", "Overlay color on every other row");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_outliner(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_outliner */

  srna = BLR_def_struct(brna, "ThemeOutliner", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Outliner", "Theme settings for the Outliner");

  rna_def_userdef_theme_spaces_main(srna);

  prop = BLR_def_property(srna, "match", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Filter Match", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "selected_highlight", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Selected Highlight", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "active", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Active Highlight", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "selected_object", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Selected Objects", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "active_object", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Active Object", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "edited_object", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Edited Object", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "row_alternate", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Alternate Rows", "Overlay color on every other row");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_userpref(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_userpref */

  srna = BLR_def_struct(brna, "ThemePreferences", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Preferences", "Theme settings for the Blender Preferences");

  prop = BLR_def_property(srna, "match", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Search Match", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  rna_def_userdef_theme_spaces_main(srna);
}

static void rna_def_userdef_theme_space_console(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_console */

  srna = BLR_def_struct(brna, "ThemeConsole", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Console", "Theme settings for the Console");

  rna_def_userdef_theme_spaces_main(srna);

  prop = BLR_def_property(srna, "line_output", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "console_output");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Line Output", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "line_input", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "console_input");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Line Input", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "line_info", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "console_info");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Line Info", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "line_error", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "console_error");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Line Error", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "cursor", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "console_cursor");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Cursor", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "select", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "console_select");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Selection", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_info(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_info */

  srna = BLR_def_struct(brna, "ThemeInfo", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Info", "Theme settings for Info");

  rna_def_userdef_theme_spaces_main(srna);

  prop = BLR_def_property(srna, "info_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Selected Line Background", "Background color of selected line");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "info_selected_text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Selected Line Text Color", "Text color of selected line");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "info_error_text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Error Icon Foreground", "Foreground color of Error icon");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "info_warning_text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Warning Icon Foreground", "Foreground color of Warning icon");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "info_info_text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Info Icon Foreground", "Foreground color of Info icon");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "info_debug", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Debug Icon Background", "Background color of Debug icon");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "info_debug_text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Debug Icon Foreground", "Foreground color of Debug icon");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "info_property", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Property Icon Background", "Background color of Property icon");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "info_property_text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Property Icon Foreground", "Foreground color of Property icon");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "info_operator", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Operator Icon Background", "Background color of Operator icon");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "info_operator_text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Operator Icon Foreground", "Foreground color of Operator icon");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_text(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_text */

  srna = BLR_def_struct(brna, "ThemeTextEditor", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Text Editor", "Theme settings for the Text Editor");

  rna_def_userdef_theme_spaces_main(srna);

  prop = BLR_def_property(srna, "line_numbers", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "line_numbers");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Line Numbers", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "line_numbers_background", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "grid");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Line Numbers Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  /* no longer used */
#  if 0
  prop = BLR_def_property(srna, "scroll_bar", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "shade1");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Scroll Bar", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
#  endif

  prop = BLR_def_property(srna, "selected_text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "shade2");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Selected Text", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "cursor", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "hilite");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Cursor", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "syntax_builtin", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxb");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Syntax Built-In", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "syntax_symbols", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxs");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Syntax Symbols", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "syntax_special", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxv");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Syntax Special", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "syntax_preprocessor", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxd");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Syntax Preprocessor", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "syntax_reserved", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxr");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Syntax Reserved", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "syntax_comment", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxc");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Syntax Comment", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "syntax_string", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxl");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Syntax String", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "syntax_numbers", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxn");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Syntax Numbers", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_node(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_node */

  srna = BLR_def_struct(brna, "ThemeNodeEditor", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Node Editor", "Theme settings for the Node Editor");

  rna_def_userdef_theme_spaces_main(srna);

  prop = BLR_def_property(srna, "grid", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Grid", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "node_outline", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "node_outline");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Node Outline", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "node_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "select");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Node Selected", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "node_active", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "active");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Active Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wire", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "wire");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Wires", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wire_inner", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxr");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Wire Color", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wire_select", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "edge_select");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Wire Select", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "node_backdrop", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxl");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Node Backdrop", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "converter_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxv");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Converter Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "color_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxb");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Color Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "group_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxc");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Group Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "group_socket_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "console_output");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Group Socket Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "frame_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "movie");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Frame Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "matte_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxs");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Matte Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "distor_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxd");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Distort Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "noodle_curving", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "noodle_curving");
  BLR_def_property_int_default(prop, 5);
  BLR_def_property_range(prop, 0, 10);
  BLR_def_property_ui_text(prop, "Noodle Curving", "Curving of the noodle");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "grid_levels", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "grid_levels");
  BLR_def_property_int_default(prop, 3);
  BLR_def_property_range(prop, 0, 3);
  BLR_def_property_ui_text(
      prop, "Grid Levels", "Number of subdivisions for the dot grid displayed in the background");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "dash_alpha", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_float_default(prop, 0.5f);
  BLR_def_property_ui_text(prop, "Dashed Lines Opacity", "Opacity for the dashed lines in wires");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "input_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "syntaxn");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Input Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "output_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nodeclass_output");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Output Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "filter_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nodeclass_filter");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Filter Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "vector_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nodeclass_vector");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Vector Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "texture_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nodeclass_texture");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Texture Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "shader_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nodeclass_shader");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Shader Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "script_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nodeclass_script");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Script Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "geometry_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nodeclass_geometry");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Geometry Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "attribute_node", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nodeclass_attribute");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Attribute Node", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "simulation_zone", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "node_zone_simulation");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Simulation Zone", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "repeat_zone", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "node_zone_repeat");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Repeat Zone", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "foreach_geometry_element_zone", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "node_zone_foreach_geometry_element");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "For Each Geometry Element Zone", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "closure_zone", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "node_zone_closure");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Closure Zone", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_buts(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_buts */

  srna = BLR_def_struct(brna, "ThemeProperties", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Properties", "Theme settings for the Properties");

  prop = BLR_def_property(srna, "match", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Search Match", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  rna_def_userdef_theme_spaces_main(srna);
}

static void rna_def_userdef_theme_space_image(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_image */

  srna = BLR_def_struct(brna, "ThemeImageEditor", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Image Editor", "Theme settings for the Image Editor");

  rna_def_userdef_theme_spaces_main(srna);

  prop = BLR_def_property(srna, "grid", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Grid", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  rna_def_userdef_theme_spaces_vertex(srna, false);
  rna_def_userdef_theme_spaces_face(srna, false);

  prop = BLR_def_property(srna, "editmesh_active", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Active Vertex/Edge/Face", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "wire_edit", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Wire Edit", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "edge_width", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 1, 32);
  BLR_def_property_ui_text(prop, "Edge Width", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "edge_select", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Edge Select", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "scope_back", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "preview_back");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Scope Region Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "preview_stitch_face", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "preview_stitch_face");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Stitch Preview Face", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "preview_stitch_edge", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "preview_stitch_edge");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Stitch Preview Edge", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "preview_stitch_vert", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "preview_stitch_vert");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Stitch Preview Vertex", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "preview_stitch_stitchable", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "preview_stitch_stitchable");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Stitch Preview Stitchable", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "preview_stitch_unstitchable", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "preview_stitch_unstitchable");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Stitch Preview Unstitchable", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "preview_stitch_active", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "preview_stitch_active");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Stitch Preview Active Island", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "uv_shadow", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "uv_shadow");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Texture Paint/Modifier UVs", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "metadatabg", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "metadatabg");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Metadata Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "metadatatext", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "metadatatext");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Metadata Text", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_seq(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_seq */

  srna = BLR_def_struct(brna, "ThemeSequenceEditor", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Sequence Editor", "Theme settings for the Sequence Editor");

  rna_def_userdef_theme_spaces_main(srna);

  prop = BLR_def_property(srna, "grid", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Grid", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "movie_strip", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "movie");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Movie Strip", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "movieclip_strip", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "movieclip");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Clip Strip", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "image_strip", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "image");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Image Strip", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "scene_strip", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "scene");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Scene Strip", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "audio_strip", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "audio");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Audio Strip", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "effect_strip", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "effect");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Effect Strip", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "transition_strip", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "transition");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Transition Strip", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "color_strip", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Color Strip", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "meta_strip", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "meta");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Meta Strip", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "mask_strip", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "mask");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Mask Strip", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "text_strip", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Text Strip", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "active_strip", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Active Strip", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "selected_strip", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Selected Strips", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_border", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "keyborder");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Keyframe Border", "Color of keyframe border");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_border_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "keyborder_select");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Keyframe Border Selected", "Color of selected keyframe border");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "preview_back", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "preview_back");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Preview Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "metadatabg", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "metadatabg");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Metadata Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "metadatatext", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "metadatatext");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Metadata Text", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "row_alternate", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Alternate Rows", "Overlay color on every other row");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "text_strip_cursor", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "text_strip_cursor");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Text Strip Cursor", "Text strip editing cursor");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "selected_text", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "selected_text");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Selected Text", "Text strip editing selection");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_action(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_action */

  srna = BLR_def_struct(brna, "ThemeDopeSheet", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Dope Sheet", "Theme settings for the Dope Sheet");

  rna_def_userdef_theme_spaces_main(srna);

  prop = BLR_def_property(srna, "grid", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Grid", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_border", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "keyborder");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Keyframe Border", "Color of keyframe border");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_border_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "keyborder_select");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Keyframe Border Selected", "Color of selected keyframe border");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_scale_factor", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "keyframe_scale_fac");
  BLR_def_property_float_default(prop, 1.0f);
  BLR_def_property_ui_text(
      prop, "Keyframe Scale Factor", "Scale factor for adjusting the height of keyframes");
  /* NOTE: These limits prevent buttons overlapping (min), and excessive size... (max). */
  BLR_def_property_range(prop, 0.8f, 5.0f);
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_DOPESHEET, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "summary", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "anim_active");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Summary", "Color of summary channel");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "anim_interpolation_linear", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(
      prop, "Linear Interpolation", "Color of lines showing linear interpolation mode");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "anim_interpolation_constant", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(
      prop, "Constant Interpolation", "Color of lines showing constant interpolation mode");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "anim_interpolation_other", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(
      prop, "Other Interpolation", "Color of lines showing easings & dynamic interpolation mode");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "simulated_frames", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "simulated_frames");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Simulated Frames", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_nla(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_nla */
  srna = BLR_def_struct(brna, "ThemeNLAEditor", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Nonlinear Animation", "Theme settings for the NLA Editor");

  rna_def_userdef_theme_spaces_main(srna);

  prop = BLR_def_property(srna, "grid", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Grid", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "active_action", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "anim_active");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Active Action", "Animation data-block has active action");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "active_action_unset", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "anim_non_active");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(
      prop, "No Active Action", "Animation data-block does not have active action");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "strips", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "strip");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Strips", "Unselected Action-Clip Strip");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "strips_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "strip_select");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Strips Selected", "Selected Action-Clip Strip");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "transition_strips", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nla_transition");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Transitions", "Unselected Transition Strip");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "transition_strips_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nla_transition_sel");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Transitions Selected", "Selected Transition Strip");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "meta_strips", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nla_meta");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Meta Strips", "Unselected Meta Strip (for grouping related strips)");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "meta_strips_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nla_meta_sel");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Meta Strips Selected", "Selected Meta Strip (for grouping related strips)");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "sound_strips", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nla_sound");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Sound Strips", "Unselected Sound Strip (for timing speaker sounds)");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "sound_strips_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nla_sound_sel");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Sound Strips Selected", "Selected Sound Strip (for timing speaker sounds)");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "tweak", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nla_tweaking");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Tweak", "Color for strip/action being \"tweaked\" or edited");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "tweak_duplicate", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "nla_tweakdupli");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop,
      "Tweak Duplicate Flag",
      "Warning/error indicator color for strips referencing the strip being tweaked");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_border", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "keyborder");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Keyframe Border", "Color of keyframe border");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "keyframe_border_selected", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "keyborder_select");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Keyframe Border Selected", "Color of selected keyframe border");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_colorset(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeBoneColorSet", nullptr);
  BLR_def_struct_sdna(srna, "ThemeWireColor");
  BLR_def_struct_ui_text(srna, "Theme Bone Color Set", "Theme settings for bone color sets");

  prop = BLR_def_property(srna, "normal", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "solid");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Regular", "Color used for the surface of bones");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);

  prop = BLR_def_property(srna, "select", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "select");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Select", "Color used for selected bones");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);

  prop = BLR_def_property(srna, "active", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Active", "Color used for active bones");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);

  prop = BLR_def_property(srna, "show_colored_constraints", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", TH_WIRECOLOR_CONSTCOLS);
  BLR_def_property_ui_text(
      prop, "Colored Constraints", "Allow the use of colors indicating constraints/keyed status");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_collection_color(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeCollectionColor", nullptr);
  BLR_def_struct_sdna(srna, "ThemeCollectionColor");
  BLR_def_struct_ui_text(srna, "Theme Collection Color", "Theme settings for collection colors");

  prop = BLR_def_property(srna, "color", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "color");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Color", "Collection Color Tag");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");
}

static void rna_def_userdef_theme_strip_color(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ThemeStripColor", nullptr);
  BLR_def_struct_sdna(srna, "ThemeStripColor");
  BLR_def_struct_ui_text(srna, "Theme Strip Color", "Theme settings for strip colors");

  prop = BLR_def_property(srna, "color", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "color");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Color", "Strip Color");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_clip(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_clip */

  srna = BLR_def_struct(brna, "ThemeClipEditor", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Clip Editor", "Theme settings for the Movie Clip Editor");

  rna_def_userdef_theme_spaces_main(srna);

  prop = BLR_def_property(srna, "grid", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Grid", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "marker_outline", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "marker_outline");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Marker Outline", "Color of marker's outline");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "marker", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "marker");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Marker", "Color of marker");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_MOVIECLIP);
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "active_marker", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "act_marker");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Active Marker", "Color of active marker");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "selected_marker", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "sel_marker");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Selected Marker", "Color of selected marker");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "disabled_marker", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "dis_marker");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Disabled Marker", "Color of disabled marker");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "locked_marker", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "lock_marker");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Locked Marker", "Color of locked marker");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "path_before", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "path_before");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Path Before", "Color of path before current frame");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "path_after", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "path_after");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Path After", "Color of path after current frame");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "path_keyframe_before", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Path Keyframe Before", "Color of keyframes on a path before current frame");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "path_keyframe_after", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Path Keyframe After", "Color of keyframes on a path after current frame");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "metadatabg", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "metadatabg");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Metadata Background", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  prop = BLR_def_property(srna, "metadatatext", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "metadatatext");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Metadata Text", "");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");
}

static void rna_def_userdef_theme_space_topbar(BlenderRNA *brna)
{
  StructRNA *srna;

  /* space_topbar */

  srna = BLR_def_struct(brna, "ThemeTopBar", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Top Bar", "Theme settings for the Top Bar");

  rna_def_userdef_theme_spaces_main(srna);
}

static void rna_def_userdef_theme_space_statusbar(BlenderRNA *brna)
{
  StructRNA *srna;

  /* space_statusbar */

  srna = BLR_def_struct(brna, "ThemeStatusBar", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Status Bar", "Theme settings for the Status Bar");

  rna_def_userdef_theme_spaces_main(srna);
}

static void rna_def_userdef_theme_space_spreadsheet(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* space_spreadsheet */

  srna = BLR_def_struct(brna, "ThemeSpreadsheet", nullptr);
  BLR_def_struct_sdna(srna, "ThemeSpace");
  BLR_def_struct_ui_text(srna, "Theme Spreadsheet", "Theme settings for the Spreadsheet");

  prop = BLR_def_property(srna, "row_alternate", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Alternate Rows", "Overlay color on every other row");
  BLR_def_property_update(prop, 0, "rna_userdef_theme_update");

  rna_def_userdef_theme_spaces_main(srna);
}

static void rna_def_userdef_themes(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem active_theme_area[] = {
      {0, "USER_INTERFACE", ICON_WORKSPACE, "User Interface", ""},
      {19, "STYLE", ICON_FONTPREVIEW, "Text Style", ""},
      {26, "REGIONS", ICON_NONE, "Regions", ""},
      {25, "COMMON", ICON_NONE, "Common", ""},
      {1, "VIEW_3D", ICON_VIEW3D, "3D Viewport", ""},
      {4, "DOPESHEET_EDITOR", ICON_ACTION, "Dope Sheet/Timeline", ""},
      {16, "FILE_BROWSER", ICON_FILEBROWSER, "File/Asset Browser", ""},
      {3, "GRAPH_EDITOR", ICON_GRAPH, "Graph Editor/Drivers", ""},
      {6, "IMAGE_EDITOR", ICON_IMAGE, "Image/UV Editor", ""},
      {15, "INFO", ICON_INFO, "Info", ""},
      {20, "CLIP_EDITOR", ICON_TRACKER, "Movie Clip Editor", ""},
      {9, "NODE_EDITOR", ICON_NODETREE, "Node Editor", ""},
      {5, "NLA_EDITOR", ICON_NLA, "Nonlinear Animation", ""},
      {12, "OUTLINER", ICON_OUTLINER, "Outliner", ""},
      {14, "PREFERENCES", ICON_PREFERENCES, "Preferences", ""},
      {11, "PROPERTIES", ICON_PROPERTIES, "Properties", ""},
      {17, "CONSOLE", ICON_CONSOLE, "Python Console", ""},
      {23, "SPREADSHEET", ICON_SPREADSHEET, "Spreadsheet"},
      {22, "STATUSBAR", ICON_STATUSBAR, "Status Bar", ""},
      {8, "TEXT_EDITOR", ICON_TEXT, "Text Editor", ""},
      {21, "TOPBAR", ICON_TOPBAR, "Top Bar", ""},
      {7, "SEQUENCE_EDITOR", ICON_SEQUENCE, "Video Sequencer", ""},
      {18, "BONE_COLOR_SETS", ICON_COLOR, "Bone Color Sets", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "Theme", nullptr);
  BLR_def_struct_sdna(srna, "bTheme");
  BLR_def_struct_ui_text(srna, "Theme", "User interface styling and color settings");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop, "Name", "Name of the theme");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_Theme_name_set");
  BLR_def_struct_name_property(srna, prop);
  /* XXX: for now putting this in presets is silly - its just Default */
  BLR_def_property_flag(prop, PROP_SKIP_SAVE);

  prop = BLR_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_string_sdna(prop, nullptr, "filepath");
  BLR_def_property_ui_text(
      prop, "File Path", "The path to the preset loaded into this theme (if any)");
  /* Don't store in presets. */
  BLR_def_property_flag(prop, PROP_SKIP_SAVE);
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "theme_area", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "active_theme_area");
  BLR_def_property_flag(prop, PROP_SKIP_SAVE);
  BLR_def_property_enum_items(prop, active_theme_area);
  BLR_def_property_ui_text(prop, "Active Theme Area", "");

  prop = BLR_def_property(srna, "user_interface", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "tui");
  BLR_def_property_struct_type(prop, "ThemeUserInterface");
  BLR_def_property_ui_text(prop, "User Interface", "");

  prop = BLR_def_property(srna, "regions", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "ThemeRegions");
  BLR_def_property_ui_text(prop, "Regions", "Theme properties for common editor regions");

  prop = BLR_def_property(srna, "common", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "ThemeCommon");
  BLR_def_property_ui_text(prop, "Common", "Theme properties shared by different editors");

  /* Space Types */
  prop = BLR_def_property(srna, "view_3d", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_view3d");
  BLR_def_property_struct_type(prop, "ThemeView3D");
  BLR_def_property_ui_text(prop, "3D Viewport", "");

  prop = BLR_def_property(srna, "graph_editor", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_graph");
  BLR_def_property_struct_type(prop, "ThemeGraphEditor");
  BLR_def_property_ui_text(prop, "Graph Editor", "");

  prop = BLR_def_property(srna, "file_browser", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_file");
  BLR_def_property_struct_type(prop, "ThemeFileBrowser");
  BLR_def_property_ui_text(prop, "File Browser", "");

  prop = BLR_def_property(srna, "nla_editor", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_nla");
  BLR_def_property_struct_type(prop, "ThemeNLAEditor");
  BLR_def_property_ui_text(prop, "Nonlinear Animation", "");

  prop = BLR_def_property(srna, "dopesheet_editor", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_action");
  BLR_def_property_struct_type(prop, "ThemeDopeSheet");
  BLR_def_property_ui_text(prop, "Dope Sheet", "");

  prop = BLR_def_property(srna, "image_editor", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_image");
  BLR_def_property_struct_type(prop, "ThemeImageEditor");
  BLR_def_property_ui_text(prop, "Image Editor", "");

  prop = BLR_def_property(srna, "sequence_editor", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_sequencer");
  BLR_def_property_struct_type(prop, "ThemeSequenceEditor");
  BLR_def_property_ui_text(prop, "Sequence Editor", "");

  prop = BLR_def_property(srna, "properties", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_properties");
  BLR_def_property_struct_type(prop, "ThemeProperties");
  BLR_def_property_ui_text(prop, "Properties", "");

  prop = BLR_def_property(srna, "text_editor", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_text");
  BLR_def_property_struct_type(prop, "ThemeTextEditor");
  BLR_def_property_ui_text(prop, "Text Editor", "");

  prop = BLR_def_property(srna, "node_editor", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_node");
  BLR_def_property_struct_type(prop, "ThemeNodeEditor");
  BLR_def_property_ui_text(prop, "Node Editor", "");

  prop = BLR_def_property(srna, "outliner", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_outliner");
  BLR_def_property_struct_type(prop, "ThemeOutliner");
  BLR_def_property_ui_text(prop, "Outliner", "");

  prop = BLR_def_property(srna, "info", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_info");
  BLR_def_property_struct_type(prop, "ThemeInfo");
  BLR_def_property_ui_text(prop, "Info", "");

  prop = BLR_def_property(srna, "preferences", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_preferences");
  BLR_def_property_struct_type(prop, "ThemePreferences");
  BLR_def_property_ui_text(prop, "Preferences", "");

  prop = BLR_def_property(srna, "console", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_console");
  BLR_def_property_struct_type(prop, "ThemeConsole");
  BLR_def_property_ui_text(prop, "Console", "");

  prop = BLR_def_property(srna, "clip_editor", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_clip");
  BLR_def_property_struct_type(prop, "ThemeClipEditor");
  BLR_def_property_ui_text(prop, "Clip Editor", "");

  prop = BLR_def_property(srna, "topbar", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_topbar");
  BLR_def_property_struct_type(prop, "ThemeTopBar");
  BLR_def_property_ui_text(prop, "Top Bar", "");

  prop = BLR_def_property(srna, "statusbar", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_statusbar");
  BLR_def_property_struct_type(prop, "ThemeStatusBar");
  BLR_def_property_ui_text(prop, "Status Bar", "");

  prop = BLR_def_property(srna, "spreadsheet", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "space_spreadsheet");
  BLR_def_property_struct_type(prop, "ThemeSpreadsheet");
  BLR_def_property_ui_text(prop, "Spreadsheet", "");
  /* end space types */

  prop = BLR_def_property(srna, "bone_color_sets", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_collection_sdna(prop, nullptr, "tarm", "");
  BLR_def_property_struct_type(prop, "ThemeBoneColorSet");
  BLR_def_property_ui_text(prop, "Bone Color Sets", "");

  prop = BLR_def_property(srna, "collection_color", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_collection_sdna(prop, nullptr, "collection_color", "");
  BLR_def_property_struct_type(prop, "ThemeCollectionColor");
  BLR_def_property_ui_text(prop, "Collection Color", "");

  prop = BLR_def_property(srna, "strip_color", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_collection_sdna(prop, nullptr, "strip_color", "");
  BLR_def_property_struct_type(prop, "ThemeStripColor");
  BLR_def_property_ui_text(prop, "Strip Color", "");
}

static void rna_def_userdef_addon(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "Addon", nullptr);
  BLR_def_struct_sdna(srna, "bAddon");
  BLR_def_struct_ui_text(srna, "Add-on", "Python add-ons to be loaded automatically");

  prop = BLR_def_property(srna, "module", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop, "Module", "Module name");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_Addon_module_set");
  BLR_def_struct_name_property(srna, prop);

  /* Collection active property */
  prop = BLR_def_property(srna, "preferences", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "AddonPreferences");
  BLR_def_property_pointer_funcs(prop, "rna_Addon_preferences_get", nullptr, nullptr, nullptr);
}

static void rna_def_userdef_studiolights(BlenderRNA *brna)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  srna = BLR_def_struct(brna, "StudioLights", nullptr);
  BLR_def_struct_sdna(srna, "UserDef");
  BLR_def_struct_ui_text(srna, "Studio Lights", "Collection of studio lights");

  func = BLR_def_function(srna, "load", "rna_StudioLights_load");
  BLR_def_function_ui_description(func, "Load studiolight from file");
  parm = BLR_def_string(
      func, "path", nullptr, 0, "File Path", "File path where the studio light file can be found");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_enum(func,
                      "type",
                      rna_enum_studio_light_type_items,
                      STUDIOLIGHT_TYPE_WORLD,
                      "Type",
                      "The type for the new studio light");
  BLR_def_property_translation_context(parm, BLDT_I18NCONTEXT_ID_LIGHT);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "studio_light", "StudioLight", "", "Newly created StudioLight");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "new", "rna_StudioLights_new");
  BLR_def_function_ui_description(func, "Create studiolight from default lighting");
  parm = BLR_def_string(
      func,
      "path",
      nullptr,
      0,
      "Path",
      "Path to the file that will contain the lighting info (without extension)");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "studio_light", "StudioLight", "", "Newly created StudioLight");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_StudioLights_remove");
  BLR_def_function_ui_description(func, "Remove a studio light");
  parm = BLR_def_pointer(func, "studio_light", "StudioLight", "", "The studio light to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);

  func = BLR_def_function(srna, "refresh", "rna_StudioLights_refresh");
  BLR_def_function_ui_description(func, "Refresh Studio Lights from disk");
}

static void rna_def_userdef_studiolight(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  BLR_define_verify_sdna(false);
  srna = BLR_def_struct(brna, "StudioLight", nullptr);
  BLR_def_struct_ui_text(srna, "Studio Light", "Studio light");

  prop = BLR_def_property(srna, "index", PROP_INT, PROP_NONE);
  BLR_def_property_int_funcs(prop, "rna_UserDef_studiolight_index_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Index", "");

  prop = BLR_def_property(srna, "is_user_defined", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(prop, "rna_UserDef_studiolight_is_user_defined_get", nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "User Defined", "");

  prop = BLR_def_property(srna, "has_specular_highlight_pass", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(
      prop, "rna_UserDef_studiolight_has_specular_highlight_pass_get", nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(
      prop,
      "Has Specular Highlight",
      "Studio light image file has separate \"diffuse\" and \"specular\" passes");

  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_studio_light_type_items);
  BLR_def_property_enum_funcs(prop, "rna_UserDef_studiolight_type_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Type", "");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_LIGHT);

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_funcs(
      prop, "rna_UserDef_studiolight_name_get", "rna_UserDef_studiolight_name_length", nullptr);
  BLR_def_property_ui_text(prop, "Name", "");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_struct_name_property(srna, prop);

  prop = BLR_def_property(srna, "path", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_funcs(
      prop, "rna_UserDef_studiolight_path_get", "rna_UserDef_studiolight_path_length", nullptr);
  BLR_def_property_ui_text(prop, "Path", "");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "solid_lights", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "light_param", "");
  BLR_def_property_struct_type(prop, "UserSolidLight");
  BLR_def_property_collection_funcs(prop,
                                    "rna_UserDef_studiolight_solid_lights_begin",
                                    "rna_iterator_array_next",
                                    "rna_iterator_array_end",
                                    "rna_iterator_array_get",
                                    "rna_UserDef_studiolight_solid_lights_length",
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_def_property_ui_text(
      prop, "Solid Lights", "Lights used to display objects in solid draw mode");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "light_ambient", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_array(prop, 3);
  BLR_def_property_float_funcs(
      prop, "rna_UserDef_studiolight_light_ambient_get", nullptr, nullptr);
  BLR_def_property_ui_text(
      prop, "Ambient Color", "Color of the ambient light that uniformly lit the scene");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  BLR_define_verify_sdna(true);
}

static void rna_def_userdef_pathcompare(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "PathCompare", nullptr);
  BLR_def_struct_sdna(srna, "bPathCompare");
  BLR_def_struct_ui_text(srna, "Path Compare", "Match paths against this value");

  prop = BLR_def_property(srna, "path", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_ui_text(prop, "Path", "");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_EDITOR_FILEBROWSER);
  BLR_def_struct_name_property(srna, prop);

  prop = BLR_def_property(srna, "use_glob", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_PATHCMP_GLOB);
  BLR_def_property_ui_text(prop, "Use Wildcard", "Enable wildcard globbing");
}

static void rna_def_userdef_addon_pref(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "AddonPreferences", nullptr);
  BLR_def_struct_ui_text(srna, "Add-on Preferences", "");
  BLR_def_struct_sdna(srna, "bAddon"); /* WARNING: only a bAddon during registration */

  BLR_def_struct_refine_func(srna, "rna_AddonPref_refine");
  BLR_def_struct_register_funcs(
      srna, "rna_AddonPref_register", "rna_AddonPref_unregister", nullptr);
  BLR_def_struct_system_idprops_func(srna, "rna_AddonPref_idprops");
  BLR_def_struct_flag(srna, STRUCT_NO_DATABLOCK_IDPROPERTIES); /* Mandatory! */

  USERDEF_TAG_DIRTY_PROPERTY_UPDATE_DISABLE;

  /* registration */
  BLR_define_verify_sdna(false);
  prop = BLR_def_property(srna, "bl_idname", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "module");
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_define_verify_sdna(true);

  USERDEF_TAG_DIRTY_PROPERTY_UPDATE_ENABLE;
}

static void rna_def_userdef_dothemes(BlenderRNA *brna)
{

  rna_def_userdef_theme_ui_style(brna);
  rna_def_userdef_theme_ui(brna);
  rna_def_userdef_theme_regions(brna);
  rna_def_userdef_theme_common(brna);

  rna_def_userdef_theme_space_generic(brna);
  rna_def_userdef_theme_space_gradient(brna);

  rna_def_userdef_theme_space_view3d(brna);
  rna_def_userdef_theme_space_graph(brna);
  rna_def_userdef_theme_space_file(brna);
  rna_def_userdef_theme_space_nla(brna);
  rna_def_userdef_theme_space_action(brna);
  rna_def_userdef_theme_space_image(brna);
  rna_def_userdef_theme_space_seq(brna);
  rna_def_userdef_theme_space_buts(brna);
  rna_def_userdef_theme_space_text(brna);
  rna_def_userdef_theme_space_node(brna);
  rna_def_userdef_theme_space_outliner(brna);
  rna_def_userdef_theme_space_info(brna);
  rna_def_userdef_theme_space_userpref(brna);
  rna_def_userdef_theme_space_console(brna);
  rna_def_userdef_theme_space_clip(brna);
  rna_def_userdef_theme_space_topbar(brna);
  rna_def_userdef_theme_space_statusbar(brna);
  rna_def_userdef_theme_space_spreadsheet(brna);
  rna_def_userdef_theme_colorset(brna);
  rna_def_userdef_theme_collection_color(brna);
  rna_def_userdef_theme_strip_color(brna);
  rna_def_userdef_themes(brna);
}

static void rna_def_userdef_solidlight(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "UserSolidLight", nullptr);
  BLR_def_struct_sdna(srna, "SolidLight");
  BLR_def_struct_ui_text(
      srna, "Solid Light", "Light used for Studio lighting in solid shading mode");

  prop = BLR_def_property(srna, "use", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", 1);
  BLR_def_property_boolean_default(prop, true);
  BLR_def_property_ui_text(prop, "Enabled", "Enable this light in solid shading mode");
  BLR_def_property_update(prop, 0, "rna_UserDef_viewport_lights_update");

  prop = BLR_def_property(srna, "smooth", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "smooth");
  BLR_def_property_float_default(prop, 0.5f);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Smooth", "Smooth the lighting from this light");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_OPERATOR_DEFAULT);
  BLR_def_property_update(prop, 0, "rna_UserDef_viewport_lights_update");

  prop = BLR_def_property(srna, "direction", PROP_FLOAT, PROP_DIRECTION);
  BLR_def_property_float_sdna(prop, nullptr, "vec");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Direction", "Direction that the light is shining");
  BLR_def_property_update(prop, 0, "rna_UserDef_viewport_lights_update");

  prop = BLR_def_property(srna, "specular_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_float_sdna(prop, nullptr, "spec");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Specular Color", "Color of the light's specular highlight");
  BLR_def_property_update(prop, 0, "rna_UserDef_viewport_lights_update");

  prop = BLR_def_property(srna, "diffuse_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_float_sdna(prop, nullptr, "col");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Diffuse Color", "Color of the light's diffuse highlight");
  BLR_def_property_update(prop, 0, "rna_UserDef_viewport_lights_update");
}

static void rna_def_userdef_walk_navigation(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "WalkNavigation", nullptr);
  BLR_def_struct_sdna(srna, "WalkNavigation");
  BLR_def_struct_ui_text(srna, "Walk Navigation", "Walk navigation settings");

  prop = BLR_def_property(srna, "mouse_speed", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.01f, 10.0f);
  BLR_def_property_ui_text(
      prop,
      "Mouse Sensitivity",
      "Speed factor for when looking around, high values mean faster mouse movement");

  prop = BLR_def_property(srna, "walk_speed", PROP_FLOAT, PROP_VELOCITY);
  BLR_def_property_range(prop, 0.01f, 100.0f);
  BLR_def_property_ui_text(prop, "Walk Speed", "Base speed for walking and flying");

  prop = BLR_def_property(srna, "walk_speed_factor", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.01f, 10.0f);
  BLR_def_property_ui_text(
      prop, "Speed Factor", "Multiplication factor when using the fast or slow modifiers");

  prop = BLR_def_property(srna, "view_height", PROP_FLOAT, PROP_UNIT_LENGTH);
  BLR_def_property_ui_range(prop, 0.1f, 10.0f, 0.1, 2);
  BLR_def_property_range(prop, 0.0f, 1000.0f);
  BLR_def_property_ui_text(prop, "View Height", "View distance from the floor when walking");

  prop = BLR_def_property(srna, "jump_height", PROP_FLOAT, PROP_UNIT_LENGTH);
  BLR_def_property_ui_range(prop, 0.1f, 10.0f, 0.1, 2);
  BLR_def_property_range(prop, 0.1f, 100.0f);
  BLR_def_property_ui_text(prop, "Jump Height", "Maximum height of a jump");

  prop = BLR_def_property(srna, "teleport_time", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0f, 10.0f);
  BLR_def_property_ui_text(
      prop, "Teleport Duration", "Interval of time warp when teleporting in navigation mode");

  prop = BLR_def_property(srna, "use_gravity", PROP_BOOLEAN, PROP_BOOLEAN);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_WALK_GRAVITY);
  BLR_def_property_ui_text(prop, "Gravity", "Walk with gravity, or free navigate");

  prop = BLR_def_property(srna, "use_mouse_reverse", PROP_BOOLEAN, PROP_BOOLEAN);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_WALK_MOUSE_REVERSE);
  BLR_def_property_ui_text(prop, "Reverse Mouse", "Reverse the vertical movement of the mouse");
}

static void rna_def_userdef_xr_navigation(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "XrNavigation", nullptr);
  BLR_def_struct_sdna(srna, "XrNavigation");
  BLR_def_struct_ui_text(srna, "VR Navigation", "VR navigation settings");

  prop = BLR_def_property(srna, "vignette_intensity", PROP_FLOAT, PROP_PERCENTAGE);
  BLR_def_property_range(prop, 0, 100.0);
  BLR_def_property_ui_range(prop, 0, 100.0, 1000, 0);
  BLR_def_property_ui_text(
      prop, "Vignette Intensity", "Intensity of vignette that appears when moving");

  prop = BLR_def_property(srna, "turn_speed", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_range(prop, 0, FLT_MAX);
  BLR_def_property_ui_range(prop, 0, FLT_MAX, 1000, 0);
  BLR_def_property_ui_text(prop, "Turn Speed", "Turn speed in degrees per second");

  prop = BLR_def_property(srna, "turn_amount", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_range(prop, 0, DEG2RAD(360));
  BLR_def_property_ui_range(prop, 0, DEG2RAD(360), 1000, 0);
  BLR_def_property_ui_text(prop, "Turn Amount", "Amount in degrees per turn when using snap turn");

  prop = BLR_def_property(srna, "snap_turn", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_XR_NAV_SNAP_TURN);
  BLR_def_property_ui_text(
      prop,
      "Snap Turn",
      "Instantly rotates the camera by a fixed angle instead of smoothly turning");

  prop = BLR_def_property(srna, "invert_rotation", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_XR_NAV_INVERT_ROTATION);
  BLR_def_property_ui_text(prop, "Invert Rotation", "Reverses the direction of rotation input");
}

static void rna_def_userdef_view(BlenderRNA *brna)
{
  static const EnumPropertyItem timecode_styles[] = {
      {USER_TIMECODE_MINIMAL,
       "MINIMAL",
       0,
       "Minimal Info",
       "Most compact representation, uses '+' as separator for sub-second frame numbers, "
       "with left and right truncation of the timecode as necessary"},
      {USER_TIMECODE_SMPTE_FULL,
       "SMPTE",
       0,
       "SMPTE (Full)",
       "Full SMPTE timecode (format is HH:MM:SS:FF)"},
      {USER_TIMECODE_SMPTE_MSF,
       "SMPTE_COMPACT",
       0,
       "SMPTE (Compact)",
       "SMPTE timecode showing minutes, seconds, and frames only - "
       "hours are also shown if necessary, but not by default"},
      {USER_TIMECODE_MILLISECONDS,
       "MILLISECONDS",
       0,
       "Compact with Decimals",
       "Similar to SMPTE (Compact), except that the decimal part of the second is shown instead "
       "of frames"},
      {USER_TIMECODE_SECONDS_ONLY,
       "SECONDS_ONLY",
       0,
       "Only Seconds",
       "Direct conversion of frame numbers to seconds"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem color_picker_types[] = {
      {USER_CP_CIRCLE_HSV,
       "CIRCLE_HSV",
       0,
       "Circle (HSV)",
       "A circular Hue/Saturation color wheel, with "
       "Value slider"},
      {USER_CP_CIRCLE_HSL,
       "CIRCLE_HSL",
       0,
       "Circle (HSL)",
       "A circular Hue/Saturation color wheel, with "
       "Lightness slider"},
      {USER_CP_SQUARE_SV,
       "SQUARE_SV",
       0,
       "Square (SV + H)",
       "A square showing Saturation/Value, with Hue slider"},
      {USER_CP_SQUARE_HS,
       "SQUARE_HS",
       0,
       "Square (HS + V)",
       "A square showing Hue/Saturation, with Value slider"},
      {USER_CP_SQUARE_HV,
       "SQUARE_HV",
       0,
       "Square (HV + S)",
       "A square showing Hue/Value, with Saturation slider"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem zoom_frame_modes[] = {
      {ZOOM_FRAME_MODE_KEEP_RANGE, "KEEP_RANGE", 0, "Keep Range", ""},
      {ZOOM_FRAME_MODE_SECONDS, "SECONDS", 0, "Seconds", ""},
      {ZOOM_FRAME_MODE_KEYFRAMES, "KEYFRAMES", 0, "Keyframes", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem line_width[] = {
      {-1, "THIN", 0, "Thin", "Thinner lines than the default"},
      {0, "AUTO", 0, "Default", "Automatic line width based on UI scale"},
      {1, "THICK", 0, "Thick", "Thicker lines than the default"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem render_display_types[] = {
      {USER_RENDER_DISPLAY_NONE,
       "NONE",
       0,
       "Keep User Interface",
       "Images are rendered without changing the user interface"},
      {USER_RENDER_DISPLAY_SCREEN,
       "SCREEN",
       0,
       "Maximized Area",
       "Images are rendered in a maximized Image Editor"},
      {USER_RENDER_DISPLAY_AREA,
       "AREA",
       0,
       "Image Editor",
       "Images are rendered in an Image Editor"},
      {USER_RENDER_DISPLAY_WINDOW,
       "WINDOW",
       0,
       "New Window",
       "Images are rendered in a new window"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  static const EnumPropertyItem temp_space_display_types[] = {
      {USER_TEMP_SPACE_DISPLAY_FULLSCREEN,
       "SCREEN", /* Could be FULLSCREEN, but keeping it consistent with render_display_types */
       0,
       "Maximized Area",
       "Open the temporary editor in a maximized screen"},
      {USER_TEMP_SPACE_DISPLAY_WINDOW,
       "WINDOW",
       0,
       "New Window",
       "Open the temporary editor in a new window"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  PropertyRNA *prop;
  StructRNA *srna;

  srna = BLR_def_struct(brna, "PreferencesView", nullptr);
  BLR_def_struct_sdna(srna, "UserDef");
  BLR_def_struct_nested(brna, srna, "Preferences");
  BLR_def_struct_ui_text(srna, "View & Controls", "Preferences related to viewing data");

  /* View. */
  prop = BLR_def_property(srna, "ui_scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_ui_text(
      prop, "UI Scale", "Changes the size of the fonts and widgets in the interface");
  BLR_def_property_range(prop, 0.5f, 6.0f);
  BLR_def_property_ui_range(prop, 0.5f, 3.0f, 1, 2);
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_and_text_update");

  prop = BLR_def_property(srna, "border_width", PROP_INT, PROP_NONE);
  BLR_def_property_ui_text(prop, "Border Width", "Size of the padding around each editor.");
  BLR_def_property_range(prop, 1.0f, 10.0f);
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "ui_line_width", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, line_width);
  BLR_def_property_ui_text(
      prop,
      "UI Line Width",
      "Changes the thickness of widget outlines, lines and dots in the interface");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  /* display */
  prop = BLR_def_property(srna, "show_tooltips", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_TOOLTIPS);
  BLR_def_property_ui_text(
      prop, "Tooltips", "Display tooltips (when disabled, hold Alt then hover to force display)");

  prop = BLR_def_property(srna, "show_tooltips_python", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_TOOLTIPS_PYTHON);
  BLR_def_property_ui_text(prop, "Python Tooltips", "Show Python references in tooltips");

  prop = BLR_def_property(srna, "show_developer_ui", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_DEVELOPER_UI);
  BLR_def_property_ui_text(
      prop, "Developer Extras", "Display advanced settings and tools for developers");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "show_area_handle", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_AREA_CORNER_HANDLE);
  BLR_def_property_ui_text(prop, "Corner Handles", "Show visible area maintenance corner handles");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "show_number_arrows", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag2", USER_ALWAYS_SHOW_NUMBER_ARROWS);
  BLR_def_property_ui_text(
      prop,
      "Show Numeric Input Arrows",
      "Display arrows in numeric input fields for increasing or decreasing values");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "show_object_info", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_DRAWVIEWINFO);
  BLR_def_property_ui_text(prop,
                           "Display Object Info",
                           "Include the name of the active object and the current frame number in "
                           "the text info overlay");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "show_view_name", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_SHOW_VIEWPORTNAME);
  BLR_def_property_ui_text(prop,
                           "Display View Name",
                           "Include the name of the view orientation in the text info overlay");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "show_splash", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "uiflag", USER_SPLASH_DISABLE);
  BLR_def_property_ui_text(prop, "Show Splash", "Display splash screen on startup");

  prop = BLR_def_property(srna, "show_playback_fps", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_SHOW_FPS);
  BLR_def_property_ui_text(prop,
                           "Display Playback Frame Rate (FPS)",
                           "Include the number of frames displayed per second in the text info "
                           "overlay while animation is played back");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "playback_fps_samples", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "playback_fps_samples");
  /* NOTE(@ideasman42): this maximum is arbitrary, 5000 samples averages over the last 10 seconds
   * for an animation playing back at 500fps, which seems like more than enough. */
  BLR_def_property_range(prop, 0, 5000);
  BLR_def_property_ui_range(prop, 0, 500, 1, 3);
  BLR_def_property_ui_text(
      prop,
      "FPS Average Samples",
      "The number of frames to use for calculating FPS average. "
      "Zero to calculate this automatically, where the number of samples matches the target FPS.");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "use_fresnel_edit", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "gpu_flag", USER_GPU_FLAG_FRESNEL_EDIT);
  BLR_def_property_ui_text(prop,
                           "Edit Mode",
                           "Enable a fresnel effect on edit mesh overlays.\n"
                           "It improves shape readability of very dense meshes, "
                           "but increases eye fatigue when modeling lower poly");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  USERDEF_TAG_DIRTY_PROPERTY_UPDATE_DISABLE;
  prop = BLR_def_property(srna, "show_addons_enabled_only", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "space_data.flag", USER_SPACEDATA_ADDONS_SHOW_ONLY_ENABLED);
  BLR_def_property_ui_text(prop,
                           "Enabled Add-ons Only",
                           "Only show enabled add-ons. Un-check to see all installed add-ons.");
  USERDEF_TAG_DIRTY_PROPERTY_UPDATE_ENABLE;

  static const EnumPropertyItem factor_display_items[] = {
      {USER_FACTOR_AS_FACTOR, "FACTOR", 0, "Factor", "Display factors as values between 0 and 1"},
      {USER_FACTOR_AS_PERCENTAGE, "PERCENTAGE", 0, "Percentage", "Display factors as percentages"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "factor_display_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, factor_display_items);
  BLR_def_property_ui_text(prop, "Factor Display Type", "How factor values are displayed");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  /* Weight Paint */

  prop = BLR_def_property(srna, "use_weight_color_range", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_CUSTOM_RANGE);
  BLR_def_property_ui_text(
      prop,
      "Use Weight Color Range",
      "Enable color range used for weight visualization in weight painting mode");
  BLR_def_property_update(prop, 0, "rna_UserDef_weight_color_update");

  prop = BLR_def_property(srna, "weight_color_range", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "coba_weight");
  BLR_def_property_struct_type(prop, "ColorRamp");
  BLR_def_property_ui_text(prop,
                           "Weight Color Range",
                           "Color range used for weight visualization in weight painting mode");
  BLR_def_property_update(prop, 0, "rna_UserDef_weight_color_update");

  prop = BLR_def_property(srna, "show_navigate_ui", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_SHOW_GIZMO_NAVIGATE);
  BLR_def_property_ui_text(
      prop,
      "Navigation Controls",
      "Show navigation controls in 2D and 3D views which do not have scroll bars");
  BLR_def_property_update(prop, 0, "rna_userdef_gizmo_update");

  /* menus */
  prop = BLR_def_property(srna, "use_mouse_over_open", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_MENUOPENAUTO);
  BLR_def_property_ui_text(
      prop,
      "Open on Mouse Over",
      "Open menu buttons and pull-downs automatically when the mouse is hovering");

  prop = BLR_def_property(srna, "menu_close_leave", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_MENU_CLOSE_LEAVE);
  BLR_def_property_ui_text(
      prop, "Close Menu on Leave", "Close menus when the mouse is moved out of the region.");

  prop = BLR_def_property(srna, "open_toplevel_delay", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "menuthreshold1");
  BLR_def_property_range(prop, 1, 40);
  BLR_def_property_ui_text(
      prop,
      "Top Level Menu Open Delay",
      "Time delay in 1/10 seconds before automatically opening top level menus");

  prop = BLR_def_property(srna, "open_sublevel_delay", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "menuthreshold2");
  BLR_def_property_range(prop, 1, 40);
  BLR_def_property_ui_text(
      prop,
      "Sub Level Menu Open Delay",
      "Time delay in 1/10 seconds before automatically opening sub level menus");

  prop = BLR_def_property(srna, "color_picker_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, color_picker_types);
  BLR_def_property_enum_sdna(prop, nullptr, "color_picker_type");
  BLR_def_property_ui_text(
      prop, "Color Picker Type", "Different styles of displaying the color picker widget");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  /* pie menus */
  prop = BLR_def_property(srna, "pie_initial_timeout", PROP_INT, PROP_NONE);
  BLR_def_property_range(prop, 0, 1000);
  BLR_def_property_ui_text(
      prop,
      "Recenter Timeout",
      "Pie menus will use the initial mouse position as center for this amount of time "
      "(in 1/100ths of sec)");

  prop = BLR_def_property(srna, "pie_tap_timeout", PROP_INT, PROP_NONE);
  BLR_def_property_range(prop, 0, 1000);
  BLR_def_property_ui_text(prop,
                           "Tap Key Timeout",
                           "Pie menu button held longer than this will dismiss menu on release "
                           "(in 1/100ths of sec)");

  prop = BLR_def_property(srna, "pie_animation_timeout", PROP_INT, PROP_NONE);
  BLR_def_property_range(prop, 0, 1000);
  BLR_def_property_ui_text(
      prop,
      "Animation Timeout",
      "Time needed to fully animate the pie to unfolded state (in 1/100ths of sec)");

  prop = BLR_def_property(srna, "pie_menu_radius", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 0, 1000);
  BLR_def_property_ui_text(prop, "Radius", "Pie menu size in pixels");

  prop = BLR_def_property(srna, "pie_menu_threshold", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 0, 1000);
  BLR_def_property_ui_text(
      prop, "Threshold", "Distance from center needed before a selection can be made");

  prop = BLR_def_property(srna, "pie_menu_confirm", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 0, 1000);
  BLR_def_property_ui_text(prop,
                           "Confirm Threshold",
                           "Distance threshold after which selection is made (zero to disable)");

  prop = BLR_def_property(srna, "use_save_prompt", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_SAVE_PROMPT);
  BLR_def_property_ui_text(
      prop, "Save Prompt", "Ask for confirmation when quitting with unsaved changes");

  prop = BLR_def_property(srna, "show_column_layout", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_PLAINMENUS);
  BLR_def_property_ui_text(prop, "Toolbox Column Layout", "Use a column layout for toolbox");

  prop = BLR_def_property(srna, "use_filter_brushes_by_tool", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_FILTER_BRUSHES_BY_TOOL);
  BLR_def_property_ui_text(prop,
                           "Filter Brushes by Tool",
                           "Only show brushes applicable for the currently active tool in the "
                           "asset shelf. Stored in the Preferences, which may have to be saved "
                           "manually if Auto-Save Preferences is disabled");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "asset_access", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_asset_access_items);
  BLR_def_property_ui_text(
      prop, "Asset Access", "Choose the visibility of online and offline assets");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  static const EnumPropertyItem header_align_items[] = {
      {0, "NONE", 0, "Keep Existing", "Keep existing header alignment"},
      {USER_HEADER_FROM_PREF, "TOP", 0, "Top", "Top aligned on load"},
      {USER_HEADER_FROM_PREF | USER_HEADER_BOTTOM,
       "BOTTOM",
       0,
       "Bottom",
       "Bottom align on load (except for property editors)"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  prop = BLR_def_property(srna, "header_align", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, header_align_items);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "uiflag");
  BLR_def_property_enum_default(prop, USER_HEADER_FROM_PREF | USER_HEADER_BOTTOM);
  BLR_def_property_ui_text(prop, "Header Position", "Default header position for new space-types");
  BLR_def_property_update(prop, 0, "rna_userdef_screen_update_header_default");

  prop = BLR_def_property(srna, "render_display_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, render_display_types);
  BLR_def_property_ui_text(
      prop, "Render Display Type", "Default location where rendered images will be displayed in");

  prop = BLR_def_property(srna, "filebrowser_display_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, temp_space_display_types);
  BLR_def_property_ui_text(prop,
                           "File Browser Display Type",
                           "Default location where the File Editor will be displayed in");

  prop = BLR_def_property(srna, "preferences_display_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, temp_space_display_types);
  BLR_def_property_ui_text(prop,
                           "Preferences Display Type",
                           "Default location where the Preferences will be displayed in");

  static const EnumPropertyItem text_hinting_items[] = {
      {0, "AUTO", 0, "Auto", ""},
      {USER_TEXT_HINTING_NONE, "NONE", 0, "None", ""},
      {USER_TEXT_HINTING_SLIGHT, "SLIGHT", 0, "Slight", ""},
      {USER_TEXT_HINTING_FULL, "FULL", 0, "Full", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  /* mini axis */
  static const EnumPropertyItem mini_axis_type_items[] = {
      {USER_MINI_AXIS_TYPE_NONE, "NONE", 0, "Off", ""},
      {USER_MINI_AXIS_TYPE_MINIMAL, "MINIMAL", 0, "Simple Axes", ""},
      {USER_MINI_AXIS_TYPE_GIZMO, "GIZMO", 0, "Interactive Navigation", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "mini_axis_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, mini_axis_type_items);
  BLR_def_property_ui_text(
      prop,
      "Mini Axes Type",
      "Show small rotating 3D axes in the top right corner of the 3D viewport");
  BLR_def_property_update(prop, 0, "rna_userdef_gizmo_update");

  prop = BLR_def_property(srna, "mini_axis_size", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "rvisize");
  BLR_def_property_range(prop, 10, 64);
  BLR_def_property_ui_text(prop, "Mini Axes Size", "The axes icon's size");
  BLR_def_property_update(prop, 0, "rna_userdef_gizmo_update");

  prop = BLR_def_property(srna, "mini_axis_brightness", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "rvibright");
  BLR_def_property_range(prop, 0, 10);
  BLR_def_property_ui_text(prop, "Mini Axes Brightness", "Brightness of the icon");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "smooth_view", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "smooth_viewtx");
  BLR_def_property_range(prop, 0, 1000);
  BLR_def_property_ui_text(
      prop, "Smooth View", "Time to animate the view in milliseconds, zero to disable");

  prop = BLR_def_property(srna, "rotation_angle", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "pad_rot_angle");
  BLR_def_property_range(prop, 0, 90);
  BLR_def_property_ui_text(
      prop, "Rotation Angle", "Rotation step for numerical pad keys (2 4 6 8)");

  /* 3D transform widget */
  prop = BLR_def_property(srna, "show_gizmo", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "gizmo_flag", USER_GIZMO_DRAW);
  BLR_def_property_ui_text(prop, "Gizmos", "Use transform gizmos by default");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "gizmo_size", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "gizmo_size");
  BLR_def_property_range(prop, 10, 200);
  BLR_def_property_ui_text(prop, "Gizmo Size", "Diameter of the gizmo");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "gizmo_size_navigate_v3d", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 30, 200);
  BLR_def_property_ui_text(prop, "Navigate Gizmo Size", "The Navigate Gizmo size");
  BLR_def_property_update(prop, 0, "rna_userdef_gizmo_update");

  /* Lookdev */
  prop = BLR_def_property(srna, "lookdev_sphere_size", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "lookdev_sphere_size");
  BLR_def_property_range(prop, 50, 400);
  BLR_def_property_ui_text(
      prop, "Reference Sphere Size", "Diameter of the HDRI reference spheres");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  /* View2D Grid Displays */
  prop = BLR_def_property(srna, "view2d_grid_spacing_min", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "v2d_min_gridsize");
  BLR_def_property_range(
      prop, 1, 500); /* XXX: perhaps the lower range should only go down to 5? */
  BLR_def_property_ui_text(prop,
                           "2D View Minimum Grid Spacing",
                           "Minimum number of pixels between each gridline in 2D Viewports");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  /* TODO: add a setter for this, so that we can bump up the minimum size as necessary... */
  prop = BLR_def_property(srna, "timecode_style", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, timecode_styles);
  BLR_def_property_enum_sdna(prop, nullptr, "timecode_style");
  BLR_def_property_enum_funcs(prop, nullptr, "rna_userdef_timecode_style_set", nullptr);
  BLR_def_property_ui_text(
      prop,
      "Timecode Style",
      "Format of timecode displayed when not displaying timing in terms of frames");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "view_frame_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, zoom_frame_modes);
  BLR_def_property_enum_sdna(prop, nullptr, "view_frame_type");
  BLR_def_property_ui_text(
      prop, "Zoom to Frame Type", "How zooming to frame focuses around current frame");

  prop = BLR_def_property(srna, "view_frame_keyframes", PROP_INT, PROP_NONE);
  BLR_def_property_range(prop, 1, 500);
  BLR_def_property_ui_text(prop, "Zoom Keyframes", "Keyframes around cursor that we zoom around");

  prop = BLR_def_property(srna, "view_frame_seconds", PROP_FLOAT, PROP_TIME);
  BLR_def_property_range(prop, 0.0, 10000.0);
  BLR_def_property_ui_text(prop, "Zoom Seconds", "Seconds around cursor that we zoom around");

  /* Text. */

  prop = BLR_def_property(srna, "use_text_antialiasing", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "text_render", USER_TEXT_DISABLE_AA);
  BLR_def_property_ui_text(
      prop, "Text Anti-Aliasing", "Smooth jagged edges of user interface text");
  BLR_def_property_update(prop, 0, "rna_userdef_text_update");

  prop = BLR_def_property(srna, "use_text_render_subpixelaa", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "text_render", USER_TEXT_RENDER_SUBPIXELAA);
  BLR_def_property_ui_text(
      prop, "Text Subpixel Anti-Aliasing", "Render text for optimal horizontal placement");
  BLR_def_property_update(prop, 0, "rna_userdef_text_update");

  prop = BLR_def_property(srna, "text_hinting", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "text_render");
  BLR_def_property_enum_items(prop, text_hinting_items);
  BLR_def_property_ui_text(
      prop, "Text Hinting", "Method for making user interface text render sharp");
  BLR_def_property_update(prop, 0, "rna_userdef_text_update");

  prop = BLR_def_property(srna, "font_path_ui", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_string_sdna(prop, nullptr, "font_path_ui");
  BLR_def_property_ui_text(prop, "Interface Font", "Path to interface font");
  BLR_def_property_update(prop, NC_WINDOW, "rna_userdef_font_update");

  prop = BLR_def_property(srna, "font_path_ui_mono", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_string_sdna(prop, nullptr, "font_path_ui_mono");
  BLR_def_property_ui_text(prop, "Monospaced Font", "Path to interface monospaced Font");
  BLR_def_property_update(prop, NC_WINDOW, "rna_userdef_font_update");

  /* Language. */

  prop = BLR_def_property(srna, "language", PROP_ENUM, PROP_NONE);
  /* Set this flag so scripts can access language information at run-time via `enum_items`. */
  BLR_def_property_flag(prop, PROP_ENUM_NO_CONTEXT);
  BLR_def_property_enum_items(prop, rna_enum_language_default_items);
#  ifdef WITH_INTERNATIONAL
  BLR_def_property_enum_funcs(prop, nullptr, nullptr, "rna_lang_enum_properties_itemf");
#  else
  BLR_def_property_enum_funcs(
      prop, "rna_lang_enum_properties_get_no_international", nullptr, nullptr);
#  endif
  BLR_def_property_ui_text(prop, "Language", "Language used for translation");
  BLR_def_property_update(prop, NC_WINDOW, "rna_userdef_language_update");

  prop = BLR_def_property(srna, "use_translate_tooltips", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "transopts", USER_TR_TOOLTIPS);
  BLR_def_property_ui_text(prop,
                           "Translate Tooltips",
                           "Translate the descriptions when hovering UI elements (recommended)");
  BLR_def_property_update(prop, 0, "rna_userdef_translation_update");

  prop = BLR_def_property(srna, "use_translate_interface", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "transopts", USER_TR_IFACE);
  BLR_def_property_ui_text(
      prop,
      "Translate Interface",
      "Translate all labels in menus, buttons and panels "
      "(note that this might make it hard to follow tutorials or the manual)");
  BLR_def_property_update(prop, 0, "rna_userdef_translation_update");

  prop = BLR_def_property(srna, "use_translate_reports", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "transopts", USER_TR_REPORTS);
  BLR_def_property_ui_text(
      prop, "Translate Reports", "Translate additional information, such as error messages");
  BLR_def_property_update(prop, 0, "rna_userdef_translation_update");

  prop = BLR_def_property(srna, "use_translate_new_dataname", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "transopts", USER_TR_NEWDATANAME);
  BLR_def_property_ui_text(prop,
                           "Translate New Names",
                           "Translate the names of new data-blocks (objects, materials...)");
  BLR_def_property_update(prop, 0, "rna_userdef_translation_update");

  prop = BLR_def_property(srna, "date_format", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_date_format_items);
  BLR_def_property_enum_funcs(prop, nullptr, nullptr, "rna_userdef_date_format_itemf");
  BLR_def_property_ui_text(prop, "Date Format", "Format for displaying date strings");
  BLR_def_property_update(prop, 0, "rna_userdef_language_update");

  static const EnumPropertyItem rna_enum_time_format_items[] = {
      {int(date_string::TimeFormat::H24),
       "H24",
       0,
       "24-Hour (23:59)",
       "Time format: 24-hour clock with colon, eg: 23:59"},
      {int(date_string::TimeFormat::H12),
       "H12",
       0,
       "12-Hour (11:59 PM)",
       "Time format: 12-hour clock, eg: 11:59 PM"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "time_format", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_time_format_items);
  BLR_def_property_ui_text(prop, "Time Format", "Format for displaying time strings");
  BLR_def_property_update(prop, 0, "rna_userdef_language_update");

  /* Status-bar. */

  prop = BLR_def_property(srna, "show_statusbar_memory", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "statusbar_flag", STATUSBAR_SHOW_MEMORY);
  BLR_def_property_ui_text(prop, "Show Memory", "Show Blender memory usage");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_INFO, "rna_userdef_update");

  prop = BLR_def_property(srna, "show_statusbar_vram", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "statusbar_flag", STATUSBAR_SHOW_VRAM);
  BLR_def_property_ui_text(prop, "Show VRAM", "Show GPU video memory usage");
  BLR_def_property_editable_func(prop, "rna_show_statusbar_vram_editable");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_INFO, "rna_userdef_update");

  prop = BLR_def_property(srna, "show_statusbar_version", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "statusbar_flag", STATUSBAR_SHOW_VERSION);
  BLR_def_property_ui_text(prop, "Show Version", "Show Blender version string");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_INFO, "rna_userdef_update");

  prop = BLR_def_property(srna, "show_statusbar_stats", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "statusbar_flag", STATUSBAR_SHOW_STATS);
  BLR_def_property_ui_text(prop, "Show Statistics", "Show scene statistics");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_INFO, "rna_userdef_update");

  prop = BLR_def_property(srna, "show_statusbar_scene_duration", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "statusbar_flag", STATUSBAR_SHOW_SCENE_DURATION);
  BLR_def_property_ui_text(prop, "Show Scene Duration", "Show scene duration");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_INFO, "rna_userdef_update");

  prop = BLR_def_property(srna, "show_extensions_updates", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "statusbar_flag", STATUSBAR_SHOW_EXTENSIONS_UPDATES);
  BLR_def_property_ui_text(prop, "Extensions Updates", "Show Extensions Update Count");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_INFO, "rna_userdef_update");

  /* Accessibility. */
  prop = BLR_def_property(srna, "use_reduce_motion", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_REDUCE_MOTION);
  BLR_def_property_ui_text(
      prop, "Reduce Motion", "Avoid animations and other motion effects in the interface");
  BLR_def_property_update(prop, 0, "rna_userdef_update");
}

static void rna_def_userdef_edit(BlenderRNA *brna)
{
  PropertyRNA *prop;
  StructRNA *srna;

  static const EnumPropertyItem auto_key_modes[] = {
      {AUTOKEY_MODE_NORMAL, "ADD_REPLACE_KEYS", 0, "Add/Replace", ""},
      {AUTOKEY_MODE_EDITKEYS, "REPLACE_KEYS", 0, "Replace", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem material_link_items[] = {
      {0,
       "OBDATA",
       0,
       "Object Data",
       "Toggle whether the material is linked to object data or the object block"},
      {USER_MAT_ON_OB,
       "OBJECT",
       0,
       "Object",
       "Toggle whether the material is linked to object data or the object block"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem object_align_items[] = {
      {0, "WORLD", 0, "World", "Align newly added objects to the world coordinate system"},
      {USER_ADD_VIEWALIGNED,
       "VIEW",
       0,
       "View",
       "Align newly added objects to the active 3D view orientation"},
      {USER_ADD_CURSORALIGNED,
       "CURSOR",
       0,
       "3D Cursor",
       "Align newly added objects to the 3D Cursor's rotation"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "PreferencesEdit", nullptr);
  BLR_def_struct_sdna(srna, "UserDef");
  BLR_def_struct_nested(brna, srna, "Preferences");
  BLR_def_struct_ui_text(srna, "Edit Methods", "Settings for interacting with Blender data");

  /* Edit Methods */

  prop = BLR_def_property(srna, "material_link", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, material_link_items);
  BLR_def_property_ui_text(
      prop,
      "Material Link To",
      "Toggle whether the material is linked to object data or the object block");

  prop = BLR_def_property(srna, "object_align", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, object_align_items);
  BLR_def_property_ui_text(
      prop, "Align Object To", "The default alignment for objects added from a 3D viewport menu");

  prop = BLR_def_property(srna, "use_enter_edit_mode", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_ADD_EDITMODE);
  BLR_def_property_ui_text(
      prop, "Enter Edit Mode", "Enter edit mode automatically after adding a new object");

  prop = BLR_def_property(srna, "collection_instance_empty_size", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.001f, FLT_MAX);
  BLR_def_property_ui_text(prop,
                           "Collection Instance Empty Size",
                           "Display size of the empty when new collection instances are created");

  /* Text Editor */

  prop = BLR_def_property(srna, "use_text_edit_auto_close", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "text_flag", USER_TEXT_EDIT_AUTO_CLOSE);
  BLR_def_property_ui_text(
      prop,
      "Auto Close Character Pairs",
      "Automatically close relevant character pairs when typing in the text editor");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_TEXT, nullptr);

  /* Undo */

  prop = BLR_def_property(srna, "undo_steps", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "undosteps");
  BLR_def_property_range(prop, 0, 256);
  BLR_def_property_int_funcs(prop, nullptr, "rna_userdef_undo_steps_set", nullptr);
  BLR_def_property_ui_text(
      prop, "Undo Steps", "Number of undo steps available (smaller values conserve memory)");

  prop = BLR_def_property(srna, "undo_memory_limit", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "undomemory");
  BLR_def_property_range(prop, 0, max_memory_in_megabytes_int());
  BLR_def_property_ui_text(
      prop, "Undo Memory Size", "Maximum memory usage in megabytes (0 means unlimited)");

  prop = BLR_def_property(srna, "use_global_undo", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_GLOBALUNDO);
  BLR_def_property_ui_text(
      prop,
      "Global Undo",
      "Global undo works by keeping a full copy of the file itself in memory, "
      "so takes extra memory");

  /* auto keyframing */
  prop = BLR_def_property(srna, "use_auto_keying", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "autokey_mode", AUTOKEY_ON);
  BLR_def_property_ui_text(prop,
                           "Auto Keying Enable",
                           "Automatic keyframe insertion for Objects and Bones "
                           "(default setting used for new Scenes)");

  prop = BLR_def_property(srna, "auto_keying_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, auto_key_modes);
  BLR_def_property_enum_funcs(
      prop, "rna_userdef_autokeymode_get", "rna_userdef_autokeymode_set", nullptr);
  BLR_def_property_ui_text(prop,
                           "Auto Keying Mode",
                           "Mode of automatic keyframe insertion for Objects and Bones "
                           "(default setting used for new Scenes)");

  prop = BLR_def_property(srna, "use_keyframe_insert_available", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "keying_flag", AUTOKEY_FLAG_INSERTAVAILABLE);
  BLR_def_property_ui_text(prop,
                           "Auto Keyframe Insert Available",
                           "Insert Keyframes only for properties that are already animated");

  prop = BLR_def_property(srna, "use_auto_keying_warning", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "keying_flag", AUTOKEY_FLAG_NOWARNING);
  BLR_def_property_ui_text(
      prop,
      "Show Auto Keying Warning",
      "Show warning indicators when transforming objects and bones if auto keying is enabled");

  /* keyframing settings */
  prop = BLR_def_property(srna, "key_insert_channels", PROP_ENUM, PROP_NONE);
  BLR_def_property_flag(prop, PROP_ENUM_FLAG);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "key_insert_channels");
  BLR_def_property_enum_items(prop, rna_enum_key_insert_channels);
  BLR_def_property_ui_text(prop,
                           "Default Key Channels",
                           "Which channels to insert keys at when no keying set is active");
  BLR_def_property_enum_default(prop,
                                USER_ANIM_KEY_CHANNEL_LOCATION | USER_ANIM_KEY_CHANNEL_ROTATION |
                                    USER_ANIM_KEY_CHANNEL_SCALE |
                                    USER_ANIM_KEY_CHANNEL_CUSTOM_PROPERTIES);

  prop = BLR_def_property(srna, "use_auto_keyframe_insert_needed", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "keying_flag", AUTOKEY_FLAG_INSERTNEEDED);
  BLR_def_property_ui_text(prop,
                           "Autokey Insert Needed",
                           "Auto-Keying will skip inserting keys that don't affect the animation");

  prop = BLR_def_property(srna, "use_keyframe_insert_needed", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "keying_flag", MANUALKEY_FLAG_INSERTNEEDED);
  BLR_def_property_ui_text(
      prop,
      "Keyframe Insert Needed",
      "When keying manually, skip inserting keys that don't affect the animation");

  prop = BLR_def_property(srna, "use_visual_keying", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "keying_flag", KEYING_FLAG_VISUALKEY);
  BLR_def_property_ui_text(
      prop, "Visual Keying", "Use Visual keying automatically for constrained objects");

  prop = BLR_def_property(srna, "use_insertkey_xyz_to_rgb", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "keying_flag", KEYING_FLAG_XYZ2RGB);
  BLR_def_property_ui_text(
      prop,
      "New F-Curve Colors - XYZ to RGB",
      "Color for newly added transformation F-Curves (Location, Rotation, Scale) "
      "and also Color is based on the transform axis");

  prop = BLR_def_property(srna, "use_anim_channel_group_colors", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "animation_flag", USER_ANIM_SHOW_CHANNEL_GROUP_COLORS);
  BLR_def_property_ui_text(
      prop,
      "Channel Group Colors",
      "Use animation channel group colors; generally this is used to show bone group colors");
  BLR_def_property_update(prop, 0, "rna_userdef_anim_update");

  prop = BLR_def_property(srna, "fcurve_new_auto_smoothing", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_fcurve_auto_smoothing_items);
  BLR_def_property_enum_sdna(prop, nullptr, "auto_smoothing_new");
  BLR_def_property_ui_text(prop,
                           "New Curve Smoothing Mode",
                           "Auto Handle Smoothing mode used for newly added F-Curves");

  prop = BLR_def_property(srna, "keyframe_new_interpolation_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_beztriple_interpolation_mode_items);
  BLR_def_property_enum_sdna(prop, nullptr, "ipo_new");
  BLR_def_property_ui_text(prop,
                           "New Interpolation Type",
                           "Interpolation mode used for first keyframe on newly added F-Curves "
                           "(subsequent keyframes take interpolation from preceding keyframe)");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_ACTION);

  prop = BLR_def_property(srna, "keyframe_new_handle_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_keyframe_handle_type_items);
  BLR_def_property_enum_sdna(prop, nullptr, "keyhandles_new");
  BLR_def_property_enum_default(prop, HD_AUTO_ANIM);
  BLR_def_property_ui_text(prop, "New Handles Type", "Handle type for handles of new keyframes");

  /* frame numbers */
  prop = BLR_def_property(srna, "use_negative_frames", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", USER_NONEGFRAMES);
  BLR_def_property_ui_text(prop,
                           "Allow Negative Frames",
                           "Current frame number can be manually set to a negative value");

  /* fcurve opacity */
  prop = BLR_def_property(srna, "fcurve_unselected_alpha", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "fcu_inactive_alpha");
  BLR_def_property_range(prop, 0.001f, 1.0f);
  BLR_def_property_ui_text(prop,
                           "Unselected F-Curve Opacity",
                           "The opacity of unselected F-Curves against the "
                           "background of the Graph Editor");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_GRAPH, "rna_userdef_update");

  /* FCurve keyframe visibility. */
  prop = BLR_def_property(srna, "show_only_selected_curve_keyframes", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "animation_flag", USER_ANIM_ONLY_SHOW_SELECTED_CURVE_KEYS);
  BLR_def_property_ui_text(prop,
                           "Only Show Selected F-Curve Keyframes",
                           "Only keyframes of selected F-Curves are visible and editable");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_GRAPH, "rna_userdef_update");

  /* Graph Editor line drawing quality. */
  prop = BLR_def_property(srna, "use_fcurve_high_quality_drawing", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "animation_flag", USER_ANIM_HIGH_QUALITY_DRAWING);
  BLR_def_property_ui_text(prop,
                           "F-Curve High Quality Drawing",
                           "Draw F-Curves using Anti-Aliasing (disable for better performance)");
  BLR_def_property_update(prop, NC_SPACE | ND_SPACE_GRAPH, "rna_userdef_update");

  /* grease pencil */
  prop = BLR_def_property(srna, "grease_pencil_manhattan_distance", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "gp_manhattandist");
  BLR_def_property_range(prop, 0, 100);
  BLR_def_property_ui_text(prop,
                           "Grease Pencil Manhattan Distance",
                           "Pixels moved by mouse per axis when drawing stroke");

  prop = BLR_def_property(srna, "grease_pencil_euclidean_distance", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "gp_euclideandist");
  BLR_def_property_range(prop, 0, 100);
  BLR_def_property_ui_text(prop,
                           "Grease Pencil Euclidean Distance",
                           "Distance moved by mouse when drawing stroke to include");

  prop = BLR_def_property(srna, "grease_pencil_eraser_radius", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "gp_eraser");
  BLR_def_property_range(prop, 1, 500);
  BLR_def_property_ui_text(prop, "Grease Pencil Eraser Radius", "Radius of eraser 'brush'");

  prop = BLR_def_property(srna, "grease_pencil_default_color", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "gpencil_new_layer_col");
  BLR_def_property_array(prop, 4);
  BLR_def_property_ui_text(prop, "Annotation Default Color", "Color of new annotation layers");

  /* sculpt and paint */

  prop = BLR_def_property(srna, "sculpt_paint_overlay_color", PROP_FLOAT, PROP_COLOR_GAMMA);
  BLR_def_property_float_sdna(prop, nullptr, "sculpt_paint_overlay_col");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(prop, "Sculpt/Paint Overlay Color", "Color of texture overlay");

  /* VSE */
  prop = BLR_def_property(srna, "connect_strips_by_default", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "sequencer_editor_flag", USER_SEQ_ED_CONNECT_STRIPS_BY_DEFAULT);
  BLR_def_property_ui_text(
      prop,
      "Connect Movie Strips by Default",
      "Connect newly added movie strips by default if they have multiple channels");

  prop = BLR_def_property(srna, "clamp_strips_by_default", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "sequencer_editor_flag", USER_SEQ_ED_CLAMP_STRIPS_BY_DEFAULT);
  BLR_def_property_ui_text(
      prop,
      "Clamp Strips by Default",
      "When slipping or adjusting handles, clamp movement to the underlying content bounds by "
      "default to avoid producing extra hold frames or silence");

  prop = BLR_def_property(srna, "default_strip_length", PROP_FLOAT, PROP_TIME_ABSOLUTE);
  BLR_def_property_float_sdna(prop, nullptr, "sequencer_default_strip_length");
  BLR_def_property_range(prop, 0.0f, 36000.0f);
  BLR_def_property_ui_range(prop, 0.1f, 360.0f, 10.0f, 3);
  BLR_def_property_ui_text(
      prop,
      "Default Strip Length",
      "Duration of newly added strips that have no inherent length, such as color, text and "
      "image strips");

  /* duplication linking */
  prop = BLR_def_property(srna, "use_duplicate_mesh", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_MESH);
  BLR_def_property_ui_text(
      prop, "Duplicate Mesh", "Causes mesh data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_surface", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_SURF);
  BLR_def_property_ui_text(
      prop, "Duplicate Surface", "Causes surface data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_curve", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_CURVE);
  BLR_def_property_ui_text(
      prop, "Duplicate Curve", "Causes curve data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_lattice", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_LATTICE);
  BLR_def_property_ui_text(
      prop, "Duplicate Lattice", "Causes lattice data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_text", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_FONT);
  BLR_def_property_ui_text(
      prop, "Duplicate Text", "Causes text data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_metaball", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_MBALL);
  BLR_def_property_ui_text(
      prop, "Duplicate Metaball", "Causes metaball data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_armature", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_ARM);
  BLR_def_property_ui_text(
      prop, "Duplicate Armature", "Causes armature data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_camera", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_CAMERA);
  BLR_def_property_ui_text(
      prop, "Duplicate Camera", "Causes camera data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_speaker", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_SPEAKER);
  BLR_def_property_ui_text(
      prop, "Duplicate Speaker", "Causes speaker data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_light", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_LAMP);
  BLR_def_property_ui_text(
      prop, "Duplicate Light", "Causes light data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_material", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_MAT);
  BLR_def_property_ui_text(
      prop, "Duplicate Material", "Causes material data to be duplicated with the object");

  /* Not implemented, keep because this is useful functionality. */
#  if 0
  prop = BLR_def_property(srna, "use_duplicate_texture", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_TEX);
  BLR_def_property_ui_text(
      prop, "Duplicate Texture", "Causes texture data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_fcurve", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_FCURVE);
  BLR_def_property_ui_text(
      prop, "Duplicate F-Curve", "Causes F-Curve data to be duplicated with the object");
#  endif

  prop = BLR_def_property(srna, "use_duplicate_action", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_ACT);
  BLR_def_property_ui_text(
      prop, "Duplicate Action", "Causes actions to be duplicated with the data-blocks");

  prop = BLR_def_property(srna, "use_duplicate_particle", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_PSYS);
  BLR_def_property_ui_text(
      prop, "Duplicate Particle", "Causes particle systems to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_lightprobe", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_LIGHTPROBE);
  BLR_def_property_ui_text(
      prop, "Duplicate Light Probe", "Causes light probe data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_grease_pencil", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_GPENCIL);
  BLR_def_property_ui_text(prop,
                           "Duplicate Grease Pencil",
                           "Causes Grease Pencil data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_curves", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_CURVES);
  BLR_def_property_ui_text(
      prop, "Duplicate Curves", "Causes curves data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_pointcloud", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_POINTCLOUD);
  BLR_def_property_ui_text(
      prop, "Duplicate Point Cloud", "Causes point cloud data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_volume", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_VOLUME);
  BLR_def_property_ui_text(
      prop, "Duplicate Volume", "Causes volume data to be duplicated with the object");

  prop = BLR_def_property(srna, "use_duplicate_node_tree", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "dupflag", USER_DUP_NTREE);
  BLR_def_property_ui_text(prop,
                           "Duplicate Node Tree",
                           "Make copies of node groups when duplicating nodes in the node editor");

  prop = BLR_def_property(srna, "node_use_insert_offset", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_NODE_AUTO_OFFSET);
  BLR_def_property_ui_text(prop,
                           "Auto-offset",
                           "Automatically offset the following or previous nodes in a "
                           "chain when inserting a new node");

  /* Currently only used for insert offset (aka auto-offset),
   * maybe also be useful for later stuff though. */
  prop = BLR_def_property(srna, "node_margin", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "node_margin");
  BLR_def_property_ui_text(
      prop, "Auto-offset Margin", "Minimum distance between nodes for Auto-offsetting nodes");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "node_preview_resolution", PROP_INT, PROP_PIXEL);
  BLR_def_property_int_sdna(prop, nullptr, "node_preview_res");
  BLR_def_property_range(prop, 50, 250);
  BLR_def_property_ui_text(prop,
                           "Node Preview Resolution",
                           "Resolution used for Shader node previews (should be changed for "
                           "performance convenience)");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  /* cursor */
  prop = BLR_def_property(srna, "use_cursor_lock_adjust", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_LOCK_CURSOR_ADJUST);
  BLR_def_property_ui_text(
      prop,
      "Cursor Lock Adjust",
      "Place the cursor without 'jumping' to the new location (when lock-to-cursor is used)");

  prop = BLR_def_property(srna, "use_mouse_depth_cursor", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_DEPTH_CURSOR);
  BLR_def_property_ui_text(
      prop, "Cursor Surface Project", "Use the surface depth for cursor placement");
}

static void rna_def_userdef_system(BlenderRNA *brna)
{
  PropertyRNA *prop;
  StructRNA *srna;

  static const EnumPropertyItem gl_texture_clamp_items[] = {
      {0, "CLAMP_OFF", 0, "Off", ""},
      {8192, "CLAMP_8192", 0, "8192", ""},
      {4096, "CLAMP_4096", 0, "4096", ""},
      {2048, "CLAMP_2048", 0, "2048", ""},
      {1024, "CLAMP_1024", 0, "1024", ""},
      {512, "CLAMP_512", 0, "512", ""},
      {256, "CLAMP_256", 0, "256", ""},
      {128, "CLAMP_128", 0, "128", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem anisotropic_items[] = {
      {1, "FILTER_0", 0, "Off", ""},
      {2, "FILTER_2", 0, "2" BLD_STR_UTF8_MULTIPLICATION_SIGN, ""},
      {4, "FILTER_4", 0, "4" BLD_STR_UTF8_MULTIPLICATION_SIGN, ""},
      {8, "FILTER_8", 0, "8" BLD_STR_UTF8_MULTIPLICATION_SIGN, ""},
      {16, "FILTER_16", 0, "16" BLD_STR_UTF8_MULTIPLICATION_SIGN, ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem audio_mixing_samples_items[] = {
      {256, "SAMPLES_256", 0, "256 Samples", "Set audio mixing buffer size to 256 samples"},
      {512, "SAMPLES_512", 0, "512 Samples", "Set audio mixing buffer size to 512 samples"},
      {1024, "SAMPLES_1024", 0, "1024 Samples", "Set audio mixing buffer size to 1024 samples"},
      {2048, "SAMPLES_2048", 0, "2048 Samples", "Set audio mixing buffer size to 2048 samples"},
      {4096, "SAMPLES_4096", 0, "4096 Samples", "Set audio mixing buffer size to 4096 samples"},
      {8192, "SAMPLES_8192", 0, "8192 Samples", "Set audio mixing buffer size to 8192 samples"},
      {16384,
       "SAMPLES_16384",
       0,
       "16384 Samples",
       "Set audio mixing buffer size to 16384 samples"},
      {32768,
       "SAMPLES_32768",
       0,
       "32768 Samples",
       "Set audio mixing buffer size to 32768 samples"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem audio_rate_items[] = {
#  if 0
    {8000, "RATE_8000", 0, "8 kHz", "Set audio sampling rate to 8000 samples per second"},
    {11025, "RATE_11025", 0, "11.025 kHz", "Set audio sampling rate to 11025 samples per second"},
    {16000, "RATE_16000", 0, "16 kHz", "Set audio sampling rate to 16000 samples per second"},
    {22050, "RATE_22050", 0, "22.05 kHz", "Set audio sampling rate to 22050 samples per second"},
    {32000, "RATE_32000", 0, "32 kHz", "Set audio sampling rate to 32000 samples per second"},
#  endif
      {44100, "RATE_44100", 0, "44.1 kHz", "Set audio sampling rate to 44100 samples per second"},
      {48000, "RATE_48000", 0, "48 kHz", "Set audio sampling rate to 48000 samples per second"},
#  if 0
    {88200, "RATE_88200", 0, "88.2 kHz", "Set audio sampling rate to 88200 samples per second"},
#  endif
      {96000, "RATE_96000", 0, "96 kHz", "Set audio sampling rate to 96000 samples per second"},
      {192000,
       "RATE_192000",
       0,
       "192 kHz",
       "Set audio sampling rate to 192000 samples per second"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem audio_format_items[] = {
      {0x01, "U8", 0, "8-bit Unsigned", "Set audio sample format to 8-bit unsigned integer"},
      {0x12, "S16", 0, "16-bit Signed", "Set audio sample format to 16-bit signed integer"},
      {0x13, "S24", 0, "24-bit Signed", "Set audio sample format to 24-bit signed integer"},
      {0x14, "S32", 0, "32-bit Signed", "Set audio sample format to 32-bit signed integer"},
      {0x24, "FLOAT", 0, "32-bit Float", "Set audio sample format to 32-bit float"},
      {0x28, "DOUBLE", 0, "64-bit Float", "Set audio sample format to 64-bit float"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem audio_channel_items[] = {
      {1, "MONO", 0, "Mono", "Set audio channels to mono"},
      {2, "STEREO", 0, "Stereo", "Set audio channels to stereo"},
      {4, "SURROUND4", 0, "4 Channels", "Set audio channels to 4 channels"},
      {6, "SURROUND51", 0, "5.1 Surround", "Set audio channels to 5.1 surround sound"},
      {8, "SURROUND71", 0, "7.1 Surround", "Set audio channels to 7.1 surround sound"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem seq_proxy_setup_options[] = {
      {USER_SEQ_PROXY_SETUP_MANUAL, "MANUAL", 0, "Manual", "Set up proxies manually"},
      {USER_SEQ_PROXY_SETUP_AUTOMATIC,
       "AUTOMATIC",
       0,
       "Automatic",
       "Build proxies for added movie and image strips in each preview size"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "PreferencesSystem", nullptr);
  BLR_def_struct_sdna(srna, "UserDef");
  BLR_def_struct_nested(brna, srna, "Preferences");
  BLR_def_struct_ui_text(srna, "System & OpenGL", "Graphics driver and operating system settings");

  /* UI settings. */

  prop = BLR_def_property(srna, "ui_scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_float_sdna(prop, nullptr, "scale_factor");
  BLR_def_property_ui_text(
      prop,
      "UI Scale",
      "Size multiplier to use when displaying custom user interface elements, so that "
      "they are scaled correctly on screens with different DPI. This value is based "
      "on operating system DPI settings and Blender display scale.");

  prop = BLR_def_property(srna, "ui_line_width", PROP_FLOAT, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_float_sdna(prop, nullptr, "pixelsize");
  BLR_def_property_ui_text(
      prop,
      "UI Line Width",
      "Suggested line thickness and point size in pixels, for add-ons displaying custom "
      "user interface elements, based on operating system settings and Blender UI scale");

  prop = BLR_def_property(srna, "dpi", PROP_INT, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "pixel_size", PROP_FLOAT, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_float_sdna(prop, nullptr, "pixelsize");

  /* Memory */

  prop = BLR_def_property(srna, "memory_cache_limit", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "memcachelimit");
  BLR_def_property_range(prop, 0, max_memory_in_megabytes_int());
  BLR_def_property_ui_text(prop, "Memory Cache Limit", "Memory cache limit (in megabytes)");
  BLR_def_property_update(prop, 0, "rna_Userdef_memcache_update");

  /* Nodes. */

  prop = BLR_def_property(srna, "nodes_stack_limit", PROP_INT, PROP_NONE);
  BLR_def_property_range(prop, 1, INT32_MAX);
  BLR_def_property_ui_text(
      prop,
      "Nodes Stack Limit",
      "Approximate maximum size of the call stack used by node group evaluation. "
      "For example, this corresponds to the number of allowed nested node "
      "groups. Setting this too high can result in crashes caused by "
      "running out of stack memory.");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  /* Sequencer proxy setup */

  prop = BLR_def_property(srna, "sequencer_proxy_setup", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, seq_proxy_setup_options);
  BLR_def_property_enum_sdna(prop, nullptr, "sequencer_proxy_setup");
  BLR_def_property_ui_text(prop, "Proxy Setup", "When and how proxies are created");

  /* Video hardware acceleration */
  prop = BLR_def_property(srna, "use_hardware_video_decoding", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "gpu_flag", USER_GPU_FLAG_VIDEO_DECODING);
  BLR_def_property_ui_text(prop,
                           "Hardware Video Decoding",
                           "Use the GPU to decode videos when supported. Videos that are already "
                           "open are not affected");

  prop = BLR_def_property(srna, "video_decoding_device", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "video_decoding_device");
  BLR_def_property_enum_items(prop, rna_enum_preference_video_decoding_device_items);
  BLR_def_property_enum_funcs(
      prop, nullptr, nullptr, "rna_preference_video_decoding_device_itemf");
  BLR_def_property_ui_text(prop,
                           "Video Decoding Device",
                           "Force a specific hardware device to decode videos with. Videos that "
                           "are already open are not affected");

  prop = BLR_def_property(srna, "scrollback", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "scrollback");
  BLR_def_property_range(prop, 32, 32768);
  BLR_def_property_ui_text(
      prop, "Scrollback", "Maximum number of lines to store for the console buffer");

  /* OpenGL */

  /* Viewport anti-aliasing */
  prop = BLR_def_property(srna, "use_overlay_smooth_wire", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "gpu_flag", USER_GPU_FLAG_OVERLAY_SMOOTH_WIRE);
  BLR_def_property_ui_text(
      prop, "Overlay Smooth Wires", "Enable overlay smooth wires, reducing aliasing");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "use_edit_mode_smooth_wire", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(
      prop, nullptr, "gpu_flag", USER_GPU_FLAG_NO_EDIT_MODE_SMOOTH_WIRE);
  BLR_def_property_ui_text(
      prop,
      "Edit Mode Smooth Wires",
      "Enable edit mode edge smoothing, reducing aliasing (requires restart)");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "use_rt_shadows", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "gpu_flag", USER_GPU_FLAG_WORKBENCH_RT_SHADOWS);
  BLR_def_property_ui_text(
      prop,
      "Raytraced Shadows",
      "Enable raytraced shadows. Requires Vulkan and a GPU with hardware raytracing support");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "use_region_overlap", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag2", USER_REGION_OVERLAP);
  BLR_def_property_ui_text(
      prop, "Region Overlap", "Display tool/property regions over the main region");
  BLR_def_property_update(prop, 0, "rna_userdef_gpu_update");

  prop = BLR_def_property(srna, "show_panel_tabs_compact", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag2", USER_UIFLAG2_PANEL_TABS_COMPACT);
  BLR_def_property_ui_text(
      prop,
      "Compact Sidebar Tabs",
      "Display sidebar tabs in a compact size that shows icons when available");
  BLR_def_property_update(prop, 0, "rna_userdef_update_compact_tabs");

  prop = BLR_def_property(srna, "viewport_aa", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_userdef_viewport_aa_items);
  BLR_def_property_ui_text(
      prop, "Viewport Anti-Aliasing", "Method of anti-aliasing in 3d viewport");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "solid_lights", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "light_param", "");
  BLR_def_property_struct_type(prop, "UserSolidLight");
  BLR_def_property_ui_text(
      prop, "Solid Lights", "Lights used to display objects in solid shading mode");

  prop = BLR_def_property(srna, "light_ambient", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_float_sdna(prop, nullptr, "light_ambient");
  BLR_def_property_array(prop, 3);
  BLR_def_property_ui_text(
      prop, "Ambient Color", "Color of the ambient light that uniformly lit the scene");
  BLR_def_property_update(prop, 0, "rna_UserDef_viewport_lights_update");

  prop = BLR_def_property(srna, "use_studio_light_edit", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "edit_studio_light", 1);
  BLR_def_property_ui_text(
      prop, "Edit Studio Light", "View the result of the studio light editor in the viewport");
  BLR_def_property_update(prop, 0, "rna_UserDef_viewport_lights_update");

  prop = BLR_def_property(srna, "gl_clip_alpha", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "glalphaclip");
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(
      prop, "Clip Alpha", "Clip alpha below this threshold in the 3D textured view");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  /* Textures */

  prop = BLR_def_property(srna, "anisotropic_filter", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "anisotropic_filter");
  BLR_def_property_enum_items(prop, anisotropic_items);
  BLR_def_property_ui_text(prop, "Anisotropic Filtering", "Quality of anisotropic filtering");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "gl_texture_limit", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "glreslimit");
  BLR_def_property_enum_items(prop, gl_texture_clamp_items);
  BLR_def_property_ui_text(
      prop, "GL Texture Limit", "Limit the texture size to save graphics memory");
  BLR_def_property_update(prop, 0, "rna_userdef_gl_texture_limit_update");

  prop = BLR_def_property(srna, "texture_time_out", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "textimeout");
  BLR_def_property_range(prop, 0, 3600);
  BLR_def_property_ui_text(
      prop,
      "Texture Time Out",
      "Time since last access of a GL texture in seconds after which it is freed "
      "(set to 0 to keep textures allocated)");

  prop = BLR_def_property(srna, "texture_collection_rate", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "texcollectrate");
  BLR_def_property_range(prop, 1, 3600);
  BLR_def_property_ui_text(
      prop,
      "Texture Collection Rate",
      "Number of seconds between each run of the GL texture garbage collector");

  prop = BLR_def_property(srna, "vbo_time_out", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "vbotimeout");
  BLR_def_property_range(prop, 0, 3600);
  BLR_def_property_ui_text(
      prop,
      "VBO Time Out",
      "Time since last access of a GL vertex buffer object in seconds after which it is freed "
      "(set to 0 to keep VBO allocated)");

  prop = BLR_def_property(srna, "vbo_collection_rate", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "vbocollectrate");
  BLR_def_property_range(prop, 1, 3600);
  BLR_def_property_ui_text(
      prop,
      "VBO Collection Rate",
      "Number of seconds between each run of the GL vertex buffer object garbage collector");

  /* GPU subdivision evaluation. */

  prop = BLR_def_property(srna, "use_gpu_subdivision", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "gpu_flag", USER_GPU_FLAG_SUBDIVISION_EVALUATION);
  BLR_def_property_ui_text(prop,
                           "GPU Subdivision",
                           "Enable GPU acceleration for evaluating the last subdivision surface "
                           "modifiers in the stack");
  BLR_def_property_update(prop, 0, "rna_UserDef_subdivision_update");

  /* GPU backend selection */
  prop = BLR_def_property(srna, "gpu_backend", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "gpu_backend");
  BLR_def_property_enum_items(prop, rna_enum_preference_gpu_backend_items);
  BLR_def_property_enum_funcs(prop, nullptr, nullptr, "rna_preference_gpu_backend_itemf");
  BLR_def_property_ui_text(
      prop,
      "GPU Backend",
      "GPU backend to use (requires restarting Blender for changes to take effect)");

  prop = BLR_def_property(srna, "gpu_preferred_device", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_preference_gpu_preferred_device_items);
  BLR_def_property_enum_funcs(prop,
                              "rna_preference_gpu_preferred_device_get",
                              "rna_preference_gpu_preferred_device_set",
                              "rna_preference_gpu_preferred_device_itemf");
  BLR_def_property_enum_default(prop, 0);
  BLR_def_property_ui_text(prop,
                           "Device",
                           "Preferred device to select during detection (requires restarting "
                           "Blender for changes to take effect)");

  prop = BLR_def_property(srna, "gpu_shader_workers", PROP_INT, PROP_NONE);
  BLR_def_property_range(prop, 0, 32);
  BLR_def_property_ui_text(prop,
                           "Shader Compilation Workers",
                           "Number of shader compilation threads or subprocesses, "
                           "clamped at the max threads supported by the CPU "
                           "(requires restarting Blender for changes to take effect). "
                           "A higher number increases the RAM usage while reducing "
                           "compilation time. A value of 0 will use automatic configuration. "
                           "(OpenGL only)");

  static const EnumPropertyItem shader_compilation_method_items[] = {
      {USER_SHADER_COMPILE_THREAD, "THREAD", 0, "Thread", "Use threads for compiling shaders"},
      {USER_SHADER_COMPILE_SUBPROCESS,
       "SUBPROCESS",
       0,
       "Subprocess",
       "Use subprocesses for compiling shaders"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "shader_compilation_method", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, shader_compilation_method_items);
  BLR_def_property_ui_text(prop,
                           "Shader Compilation Method",
                           "Compilation method used for compiling shaders in parallel. "
                           "Subprocess requires a lot more RAM for each worker "
                           "but might compile shaders faster on some systems. "
                           "Requires restarting Blender for changes to take effect. "
                           "(OpenGL only)");

  /* Network. */

  prop = BLR_def_property(srna, "use_online_access", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_INTERNET_ALLOW);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_userdef_use_online_access_set");
  BLR_def_property_ui_text(prop,
                           "Allow Online Access",
                           "Allow Blender to access the internet. Add-ons that follow this "
                           "setting will only connect to the internet if enabled. However, "
                           "Blender cannot prevent third-party add-ons from violating this rule.");
  BLR_def_property_editable_func(prop, "rna_userdef_use_online_access_editable");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "network_timeout", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "network_timeout");
  BLR_def_property_ui_text(
      prop,
      "Network Timeout",
      "The time in seconds to wait for online operations before a connection may "
      "fail with a time-out error. Zero uses the systems default.");

  prop = BLR_def_property(srna, "network_connection_limit", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "network_connection_limit");
  BLR_def_property_ui_text(
      prop,
      "Network Connection Limit",
      "Limit the number of simultaneous internet connections online operations may make at once. "
      "Zero disables the limit.");

  /* Audio */

  prop = BLR_def_property(srna, "audio_mixing_buffer", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "mixbufsize");
  BLR_def_property_enum_items(prop, audio_mixing_samples_items);
  BLR_def_property_ui_text(
      prop, "Audio Mixing Buffer", "Number of samples used by the audio mixing buffer");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_UserDef_audio_update");

  prop = BLR_def_property(srna, "audio_device", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "audiodevice");
  BLR_def_property_enum_items(prop, audio_device_items);
  BLR_def_property_enum_funcs(prop, nullptr, nullptr, "rna_userdef_audio_device_itemf");
  BLR_def_property_ui_text(prop, "Audio Device", "Audio output device");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_UserDef_audio_update");

  prop = BLR_def_property(srna, "audio_sample_rate", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "audiorate");
  BLR_def_property_enum_items(prop, audio_rate_items);
  BLR_def_property_ui_text(prop, "Audio Sample Rate", "Audio sample rate");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_UserDef_audio_update");

  prop = BLR_def_property(srna, "audio_sample_format", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "audioformat");
  BLR_def_property_enum_items(prop, audio_format_items);
  BLR_def_property_ui_text(prop, "Audio Sample Format", "Audio sample format");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_UserDef_audio_update");

  prop = BLR_def_property(srna, "audio_channels", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "audiochannels");
  BLR_def_property_enum_items(prop, audio_channel_items);
  BLR_def_property_ui_text(prop, "Audio Channels", "Audio channel count");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_UserDef_audio_update");

#  ifdef WITH_CYCLES
  prop = BLR_def_property(srna, "legacy_compute_device_type", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "compute_device_type");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_flag(prop, PROP_HIDDEN);
  BLR_def_property_ui_text(prop, "Legacy Compute Device Type", "For backwards compatibility only");
#  endif

  /* Registration and Unregistration */

  prop = BLR_def_property(srna, "register_all_users", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_REGISTER_ALL_USERS);
  BLR_def_property_ui_text(
      prop,
      "Register for All Users",
      "Make this Blender version open blend files for all users. Requires elevated privileges.");

  prop = BLR_def_boolean(
      srna,
      "is_microsoft_store_install",
      false,
      "Is Microsoft Store Install",
      "Whether this blender installation is a sandboxed Microsoft Store version");
  BLR_def_property_boolean_funcs(prop, "rna_userdef_is_microsoft_store_install_get", nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
}

static void rna_def_userdef_input(BlenderRNA *brna)
{
  PropertyRNA *prop;
  StructRNA *srna;

  static const EnumPropertyItem view_rotation_items[] = {
      {0, "TURNTABLE", 0, "Turntable", "Turntable keeps the Z-axis upright while orbiting"},
      {USER_TRACKBALL,
       "TRACKBALL",
       0,
       "Trackball",
       "Trackball allows you to tumble your view at any angle"},
      {0, nullptr, 0, nullptr, nullptr},
  };

#  ifdef WITH_INPUT_NDOF
  static const EnumPropertyItem ndof_view_navigation_items[] = {
      {NDOF_NAVIGATION_MODE_OBJECT,
       "OBJECT",
       0,
       "Object",
       "This mode is like reaching into the screen and holding the model in your hand. "
       "Push the 3D Mouse cap left, and the model moves left. Push right and the model "
       "moves right"},
      {NDOF_NAVIGATION_MODE_FLY,
       "FLY",
       0,
       "Fly",
       "Enables using the 3D Mouse as if it is a camera. "
       "Push into the scene and the camera moves forward into the scene. "
       "You are entering the scene as if flying around in it. "
       "This also inverts pan & zoom for 2D views"},
      {NDOF_NAVIGATION_MODE_DRONE,
       "DRONE",
       0,
       "Drone",
       "Enables a Fly Mode navigation but pushing the cap forward "
       "while looking down will not change the altitude of the camera."},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem ndof_zoom_direction_items[] = {
      {0,
       "NDOF_ZOOM_FORWARD",
       0,
       "Forward/Backward",
       "Zoom by pulling the 3D Mouse cap upwards or pushing the cap downwards"},
      {NDOF_SWAP_YZ_AXIS,
       "NDOF_ZOOM_UP",
       0,
       "Up/Down",
       "Zoom by pulling the 3D Mouse cap upwards or pushing the cap downwards"},
      {0, nullptr, 0, nullptr, nullptr},
  };
#  endif /* WITH_INPUT_NDOF */

  static const EnumPropertyItem tablet_api[] = {
      {USER_TABLET_AUTOMATIC,
       "AUTOMATIC",
       0,
       "Automatic",
       "Automatically choose Wintab or Windows Ink depending on the device"},
      {USER_TABLET_NATIVE,
       "WINDOWS_INK",
       0,
       "Windows Ink",
       "Use native Windows Ink API, for modern tablet and pen devices. Requires Windows 8 or "
       "newer."},
      {USER_TABLET_WINTAB,
       "WINTAB",
       0,
       "Wintab",
       "Use Wintab driver for older tablets and Windows versions"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem view_zoom_styles[] = {
      {USER_ZOOM_CONTINUE,
       "CONTINUE",
       0,
       "Continue",
       "Continuous zooming. The zoom direction and speed depends on how far along the set Zoom "
       "Axis the mouse has moved."},
      {USER_ZOOM_DOLLY,
       "DOLLY",
       0,
       "Dolly",
       "Zoom in and out based on mouse movement along the set Zoom Axis"},
      {USER_ZOOM_SCALE,
       "SCALE",
       0,
       "Scale",
       "Zoom in and out as if you are scaling the view, mouse movements relative to center"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem view_zoom_axes[] = {
      {0, "VERTICAL", 0, "Vertical", "Zoom in and out based on vertical mouse movement"},
      {USER_ZOOM_HORIZ,
       "HORIZONTAL",
       0,
       "Horizontal",
       "Zoom in and out based on horizontal mouse movement"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "PreferencesInput", nullptr);
  BLR_def_struct_sdna(srna, "UserDef");
  BLR_def_struct_nested(brna, srna, "Preferences");
  BLR_def_struct_ui_text(srna, "Input", "Settings for input devices");

  prop = BLR_def_property(srna, "view_zoom_method", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "viewzoom");
  BLR_def_property_enum_items(prop, view_zoom_styles);
  BLR_def_property_ui_text(prop, "Zoom Style", "Which style to use for viewport scaling");

  prop = BLR_def_property(srna, "view_zoom_axis", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "uiflag");
  BLR_def_property_enum_items(prop, view_zoom_axes);
  BLR_def_property_ui_text(prop, "Zoom Axis", "Axis of mouse movement to zoom in or out on");

  prop = BLR_def_property(srna, "use_multitouch_gestures", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "uiflag", USER_NO_MULTITOUCH_GESTURES);
  BLR_def_property_ui_text(
      prop,
      "Multi-touch Gestures",
      "Use multi-touch gestures for navigation with touchpad, instead of scroll wheel emulation");
  BLR_def_property_update(prop, 0, "rna_userdef_input_devices");

  prop = BLR_def_property(srna, "invert_mouse_zoom", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_ZOOM_INVERT);
  BLR_def_property_ui_text(
      prop, "Invert Zoom Direction", "Invert the axis of mouse movement for zooming");

  prop = BLR_def_property(srna, "use_mouse_depth_navigate", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_DEPTH_NAVIGATE);
  BLR_def_property_ui_text(
      prop,
      "Auto Depth",
      "Use the depth under the mouse to improve view pan/rotate/zoom functionality");

  /* view zoom */
  prop = BLR_def_property(srna, "use_zoom_to_mouse", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_ZOOM_TO_MOUSEPOS);
  BLR_def_property_ui_text(prop,
                           "Zoom to Mouse Position",
                           "Zoom in towards the mouse pointer's position in the 3D view, "
                           "rather than the 2D window center");

  /* view rotation */
  prop = BLR_def_property(srna, "use_auto_perspective", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_AUTOPERSP);
  BLR_def_property_ui_text(
      prop,
      "Auto Perspective",
      "Automatically switch between orthographic and perspective when changing "
      "from top/front/side views");

  prop = BLR_def_property(srna, "use_rotate_around_active", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_ORBIT_SELECTION);
  BLR_def_property_ui_text(prop,
                           "Orbit Around Selection",
                           "Use the selection (or the last stroke center in Paint modes) as the "
                           "pivot point for orbiting");

  prop = BLR_def_property(srna, "view_rotate_method", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, view_rotation_items);
  BLR_def_property_ui_text(prop, "Orbit Method", "Orbit method in the viewport");

  prop = BLR_def_property(srna, "use_mouse_continuous", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_CONTINUOUS_MOUSE);
  BLR_def_property_ui_text(
      prop,
      "Continuous Grab",
      "Let the mouse wrap around the view boundaries so mouse movements are not limited by the "
      "screen size (used by transform, dragging of UI controls, etc.)");

  prop = BLR_def_property(srna, "use_drag_immediately", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_RELEASECONFIRM);
  BLR_def_property_ui_text(prop,
                           "Release Confirms",
                           "Moving things with a mouse drag confirms when releasing the button");

  prop = BLR_def_property(srna, "use_numeric_input_advanced", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_FLAG_NUMINPUT_ADVANCED);
  BLR_def_property_ui_text(prop,
                           "Default to Advanced Numeric Input",
                           "When entering numbers while transforming, "
                           "default to advanced mode for full math expression evaluation");

  /* View Navigation */
  prop = BLR_def_property(srna, "navigation_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "navigation_mode");
  BLR_def_property_enum_items(prop, rna_enum_navigation_mode_items);
  BLR_def_property_ui_text(prop, "View Navigation", "Which method to use for viewport navigation");

  prop = BLR_def_property(srna, "walk_navigation", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "walk_navigation");
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "WalkNavigation");
  BLR_def_property_ui_text(prop, "Walk Navigation", "Settings for walk navigation mode");

  prop = BLR_def_property(srna, "view_rotate_sensitivity_turntable", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_range(prop, DEG2RADF(0.001f), DEG2RADF(15.0f));
  BLR_def_property_ui_range(prop, DEG2RADF(0.001f), DEG2RADF(15.0f), 1.0f, 2);
  BLR_def_property_ui_text(prop,
                           "Orbit Sensitivity",
                           "Rotation amount per pixel to control how fast the viewport orbits");

  prop = BLR_def_property(srna, "view_rotate_sensitivity_trackball", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.1f, 10.0f);
  BLR_def_property_ui_range(prop, 0.1f, 2.0f, 0.01f, 2);
  BLR_def_property_ui_text(prop, "Orbit Sensitivity", "Scale trackball orbit sensitivity");

  /* Click-drag threshold for tablet & mouse. */
  prop = BLR_def_property(srna, "drag_threshold_mouse", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 1, 255);
  BLR_def_property_ui_text(prop,
                           "Mouse Drag Threshold",
                           "Number of pixels to drag before a drag event is triggered "
                           "for mouse/trackpad input "
                           "(otherwise click events are detected)");
  BLR_def_property_update(prop, 0, "rna_userdef_window_csd_params_update");

  prop = BLR_def_property(srna, "drag_threshold_tablet", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 1, 255);
  BLR_def_property_ui_text(prop,
                           "Tablet Drag Threshold",
                           "Number of pixels to drag before a drag event is triggered "
                           "for tablet input "
                           "(otherwise click events are detected)");

  prop = BLR_def_property(srna, "drag_threshold", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 1, 255);
  BLR_def_property_ui_text(prop,
                           "Drag Threshold",
                           "Number of pixels to drag before a drag event is triggered "
                           "for keyboard and other non mouse/tablet input "
                           "(otherwise click events are detected)");

  prop = BLR_def_property(srna, "move_threshold", PROP_INT, PROP_PIXEL);
  BLR_def_property_range(prop, 0, 255);
  BLR_def_property_ui_range(prop, 0, 10, 1, -1);
  BLR_def_property_ui_text(prop,
                           "Motion Threshold",
                           "Number of pixels to before the cursor is considered to have moved "
                           "(used for cycling selected items on successive clicks)");

  /* tablet pressure curve */
  prop = BLR_def_property(srna, "pressure_threshold_max", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_range(prop, 0.0f, 1.0f, 0.01f, 3);
  BLR_def_property_ui_text(
      prop, "Max Threshold", "Raw input pressure value that is interpreted as 100% by Blender");

  prop = BLR_def_property(srna, "pressure_softness", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, -FLT_MAX, FLT_MAX);
  BLR_def_property_ui_range(prop, -1.0f, 1.0f, 0.1f, 2);
  BLR_def_property_ui_text(
      prop, "Softness", "Adjusts softness of the low pressure response onset using a gamma curve");

  prop = BLR_def_property(srna, "tablet_api", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, tablet_api);
  BLR_def_property_ui_text(prop,
                           "Tablet API",
                           "Select the tablet API to use for pressure sensitivity (may require "
                           "restarting Blender for changes to take effect)");
  BLR_def_property_update(prop, 0, "rna_userdef_input_devices");

  prop = BLR_def_property(srna, "show_tablet_debug_values", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "tablet_flag", USER_TABLET_SHOW_DEBUG_VALUES);
  BLR_def_property_ui_text(
      prop, "Show Tablet Debug Values", "Show pressure values when using a paint operator");

  prop = BLR_def_property(srna, "xr_navigation", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "xr_navigation");
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "XrNavigation");
  BLR_def_property_ui_text(prop, "XR Navigation", "Settings for navigation in XR");

#  ifdef WITH_INPUT_NDOF
  /* 3D mouse settings */
  /* global options */
  prop = BLR_def_property(srna, "ndof_translation_sensitivity", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.01f, 40.0f);
  BLR_def_property_ui_text(
      prop, "Pan Sensitivity", "Overall sensitivity of the 3D Mouse for translation");

  prop = BLR_def_property(srna, "ndof_rotation_sensitivity", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.01f, 40.0f);
  BLR_def_property_ui_text(
      prop, "Orbit Sensitivity", "Overall sensitivity of the 3D Mouse for rotation");

  prop = BLR_def_property(srna, "ndof_deadzone", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(
      prop, "Deadzone", "Threshold of initial movement needed from the device's rest position");
  BLR_def_property_update(prop, 0, "rna_userdef_ndof_deadzone_update");

  prop = BLR_def_property(srna, "ndof_zoom_direction", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "ndof_flag");
  BLR_def_property_enum_items(prop, ndof_zoom_direction_items);
  BLR_def_property_ui_text(
      prop, "Zoom direction", "Which axis of the 3D Mouse cap zooms the view");

  /* 3D view */
  prop = BLR_def_property(srna, "ndof_show_guide_orbit_axis", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_SHOW_GUIDE_ORBIT_AXIS);

  /* TODO: update description when fly-mode visuals are in place
   * ("projected position in fly mode"). */
  BLR_def_property_ui_text(
      prop, "Show Orbit Axis Guide", "Display the center and axis during rotation");

  prop = BLR_def_property(srna, "ndof_show_guide_orbit_center", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_SHOW_GUIDE_ORBIT_CENTER);
  BLR_def_property_ui_text(
      prop, "Show Orbit Center Guide", "Display the orbit center during rotation");

  /* 3D view */
  prop = BLR_def_property(srna, "ndof_navigation_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, ndof_view_navigation_items);
  BLR_def_property_ui_text(prop, "NDOF View Navigate", "3D Mouse Navigation Mode");

  prop = BLR_def_property(srna, "ndof_lock_horizon", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_LOCK_HORIZON);
  BLR_def_property_ui_text(
      prop,
      "NDOF Lock Horizon",
      "Lock Horizon forces the horizon to be kept leveled as it currently is");

  prop = BLR_def_property(srna, "ndof_fly_speed_auto", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_FLY_SPEED_AUTO);
  BLR_def_property_ui_text(prop,
                           "Auto Fly Speed",
                           "Automatically adjusts fly navigation speed "
                           "based on the distance of objects near the center of the viewport, "
                           "making it easier to navigate complex scenes. "
                           "Speed is recalculated each time movement starts.");

  prop = BLR_def_property(srna, "ndof_orbit_center_auto", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_ORBIT_CENTER_AUTO);
  BLR_def_property_ui_text(prop,
                           "Auto",
                           "Auto sets the orbit center dynamically. "
                           "When the complete model is in view, the center of "
                           "volume of the whole model is used as the rotation point. "
                           "When you move closer, the orbit center will be set "
                           "on an object close to your center of the view.");

  prop = BLR_def_property(srna, "ndof_orbit_center_selected", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_ORBIT_CENTER_SELECTED);
  BLR_def_property_ui_text(prop,
                           "Selected Items",
                           "Selected Item forces the orbit center "
                           "to only take the currently selected objects into account.");

  /* 3D view: yaw */
  prop = BLR_def_property(srna, "ndof_rotx_invert_axis", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_ROTX_INVERT_AXIS);
  BLR_def_property_ui_text(prop, "Invert Pitch (X) Axis", "");

  /* 3D view: pitch */
  prop = BLR_def_property(srna, "ndof_roty_invert_axis", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_ROTY_INVERT_AXIS);
  BLR_def_property_ui_text(prop, "Invert Yaw (Y) Axis", "");

  /* 3D view: roll */
  prop = BLR_def_property(srna, "ndof_rotz_invert_axis", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_ROTZ_INVERT_AXIS);
  BLR_def_property_ui_text(prop, "Invert Roll (Z) Axis", "");

  /* 3D view: pan x */
  prop = BLR_def_property(srna, "ndof_panx_invert_axis", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_PANX_INVERT_AXIS);
  BLR_def_property_ui_text(prop, "Invert X Axis", "");

  /* 3D view: pan y */
  prop = BLR_def_property(srna, "ndof_pany_invert_axis", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_PANY_INVERT_AXIS);
  BLR_def_property_ui_text(prop, "Invert Y Axis", "");

  /* 3D view: pan z */
  prop = BLR_def_property(srna, "ndof_panz_invert_axis", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_PANZ_INVERT_AXIS);
  BLR_def_property_ui_text(prop, "Invert Z Axis", "");

  /* 3D view: fly */
  prop = BLR_def_property(srna, "ndof_fly_helicopter", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_FLY_HELICOPTER);
  BLR_def_property_ui_text(prop,
                           "Helicopter Mode",
                           "Device up/down directly controls the Z position of the 3D viewport");

  prop = BLR_def_property(srna, "ndof_lock_camera_pan_zoom", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "ndof_flag", NDOF_CAMERA_PAN_ZOOM);
  BLR_def_property_ui_text(
      prop,
      "Pan / Zoom Camera View",
      "Pan/zoom the camera view instead of leaving the camera view when orbiting");
#  endif /* WITH_INPUT_NDOF */

  prop = BLR_def_property(srna, "mouse_double_click_time", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "dbl_click_time");
  BLR_def_property_range(prop, 1, 1000);
  BLR_def_property_ui_text(prop, "Double Click Timeout", "Time/delay (in ms) for a double click");
  BLR_def_property_update(prop, 0, "rna_userdef_window_csd_params_update");

  prop = BLR_def_property(srna, "use_mouse_emulate_3_button", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_TWOBUTTONMOUSE);
  BLR_def_property_ui_text(
      prop, "Emulate 3 Button Mouse", "Emulate Middle Mouse with Alt+Left Mouse");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_userdef_keyconfig_reload_update");

  static const EnumPropertyItem mouse_emulate_3_button_modifier[] = {
      {USER_EMU_MMB_MOD_ALT, "ALT", 0, "Alt", ""},
      {USER_EMU_MMB_MOD_OSKEY, "OSKEY", 0, "OS-Key", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  prop = BLR_def_property(srna, "mouse_emulate_3_button_modifier", PROP_ENUM, PROP_NONE);
  /* Only needed because of WIN32 inability to support the option. */
  BLR_def_property_enum_funcs(
      prop, "rna_UserDef_mouse_emulate_3_button_modifier_get", nullptr, nullptr);
  BLR_def_property_enum_items(prop, mouse_emulate_3_button_modifier);
  BLR_def_property_ui_text(
      prop, "Emulate 3 Button Modifier", "Hold this modifier to emulate the middle mouse button");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_userdef_keyconfig_reload_update");

  prop = BLR_def_property(srna, "use_emulate_numpad", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_NONUMPAD);
  BLR_def_property_ui_text(
      prop, "Emulate Numpad", "Main 1 to 0 keys act as the numpad ones (useful for laptops)");

  prop = BLR_def_property(srna, "invert_zoom_wheel", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_WHEELZOOMDIR);
  BLR_def_property_ui_text(prop, "Wheel Invert Zoom", "Swap the Mouse Wheel zoom direction");

  static const EnumPropertyItem touchpad_scroll_direction_items[] = {
      {USER_TRACKPAD_SCROLL_DIR_TRADITIONAL,
       "TRADITIONAL",
       0,
       "Traditional",
       "Traditional scroll direction"},
      {USER_TRACKPAD_SCROLL_DIR_NATURAL, "NATURAL", 0, "Natural", "Natural scroll direction"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  prop = BLR_def_property(srna, "touchpad_scroll_direction", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "trackpad_scroll_direction");
  BLR_def_property_enum_items(prop, touchpad_scroll_direction_items);
  BLR_def_property_ui_text(prop, "Touchpad Scroll Direction", "Scroll direction (Wayland only)");
}

static void rna_def_userdef_keymap(BlenderRNA *brna)
{
  PropertyRNA *prop;

  StructRNA *srna = BLR_def_struct(brna, "PreferencesKeymap", nullptr);
  BLR_def_struct_sdna(srna, "UserDef");
  BLR_def_struct_nested(brna, srna, "Preferences");
  BLR_def_struct_ui_text(srna, "Keymap", "Shortcut setup for keyboards and other input devices");

  prop = BLR_def_property(srna, "show_ui_keyconfig", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(
      prop, nullptr, "space_data.flag", USER_SPACEDATA_INPUT_HIDE_UI_KEYCONFIG);
  BLR_def_property_ui_text(prop, "Show UI Key-Config", "");

  prop = BLR_def_property(srna, "active_keyconfig", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "keyconfigstr");
  BLR_def_property_ui_text(prop, "Key Config", "The name of the active key configuration");
}

static void rna_def_userdef_filepaths_asset_library(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  FunctionRNA *func;

  srna = BLR_def_struct(brna, "UserAssetLibrary", nullptr);
  BLR_def_struct_sdna(srna, "bUserAssetLibrary");
  BLR_def_struct_ui_text(
      srna, "Asset Library", "Settings to define a reusable library for Asset Browsers to use");
  BLR_def_struct_refine_func(srna, "rna_UserAssetLibrary_refine");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(
      prop, "Name", "Identifier (not necessarily unique) for the asset library");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_userdef_asset_library_name_set");
  BLR_def_struct_name_property(srna, prop);
  BLR_def_property_update(prop, 0, "rna_userdef_asset_libraries_update");

  prop = BLR_def_property(srna, "enabled", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", ASSET_LIBRARY_DISABLED);
  BLR_def_property_ui_text(prop, "Enabled", "Enable the asset library");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_userdef_asset_libraries_refresh");

  prop = BLR_def_property(srna, "remote_url", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "remote_url");
  BLR_def_property_string_funcs(
      prop, nullptr, nullptr, "rna_userdef_asset_library_remote_url_set");
  BLR_def_property_ui_text(prop, "URL", "Remote URL to the asset library");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_userdef_asset_library_remote_url_update");

  prop = BLR_def_property(srna, "import_method", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_asset_import_method_items);
  BLR_def_property_enum_funcs(
      prop, nullptr, nullptr, "rna_preference_asset_libray_import_method_itemf");
  BLR_def_property_enum_default_func(prop, "rna_preference_asset_libray_import_method_default");
  BLR_def_property_ui_text(
      prop,
      "Default Import Method",
      "Determine how the asset will be imported, unless overridden by the Asset Browser");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_userdef_asset_libraries_refresh");

  prop = BLR_def_property(srna, "use_relative_path", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", ASSET_LIBRARY_RELATIVE_PATH);
  BLR_def_property_ui_text(
      prop, "Relative Path", "Use relative path when linking assets from this asset library");
  BLR_def_property_update(prop, 0, "rna_userdef_asset_libraries_update");

  prop = BLR_def_property(srna, "use_remote_url", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", ASSET_LIBRARY_USE_REMOTE_URL);
  BLR_def_property_ui_text(prop, "Use Remote", "Synchronize the asset library with a remote URL");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "use_auth_token", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", ASSET_LIBRARY_USE_AUTH_TOKEN);
  BLR_def_property_ui_text(
      prop, "Requires Access Token", "Asset library requires an authentication token");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_userdef_asset_library_use_auth_token_update");

  prop = BLR_def_property(srna, "auth_token", PROP_STRING, PROP_PASSWORD);
  BLR_def_property_ui_text(
      prop,
      "Access Token",
      "Personal authentication token, may be required by some asset libraries");
  BLR_def_property_string_funcs(prop,
                                "rna_userdef_asset_library_auth_token_get",
                                "rna_userdef_asset_library_auth_token_length",
                                "rna_userdef_asset_library_auth_token_set");

  prop = BLR_def_property(srna, "is_project_defined", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", ASSET_LIBRARY_PROJECT_DEFINED);
  BLR_def_property_ui_text(
      prop, "Project Defined", "Signifies if the asset library is defined by a project");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "extension_id", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "extension_id");
  BLR_def_property_ui_text(
      prop,
      "Extension ID",
      "Identifier of the extension defining this asset library (repository module and package "
      "ID), empty for user defined libraries");
  BLR_def_property_update(prop, 0, "rna_userdef_asset_libraries_update");

  prop = BLR_def_property(srna, "uuid", PROP_STRING, PROP_NONE);
  BLR_def_property_string_funcs(prop,
                                "rna_userdef_asset_library_uuid_get",
                                "rna_userdef_asset_library_uuid_length",
                                nullptr);
  BLR_def_property_ui_text(prop, "UUID", "The unique identifier for the asset library");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "invalid_uuid", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "invalid_uuid");
  BLR_def_property_ui_text(
      prop,
      "Invalid UUID",
      "If the UUID is invalid for the asset, the invalid string will be available here.");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  func = BLR_def_function(srna, "is_available", "rna_userdef_asset_library_is_available");
  BLR_def_function_ui_description(func,
                                  "Check if this asset library can be used, this matches "
                                  "\"enabled\" except asset libraries defined by extensions also "
                                  "require their repository to be enabled");
  BLR_def_function_return(func, BLR_def_boolean(func, "result", false, "", ""));
}

static void rna_def_userdef_preferences_asset_library(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "PreferencesAssetLibrary", "UserAssetLibrary");
  BLR_def_struct_sdna(srna, "bUserAssetLibrary");
  BLR_def_struct_ui_text(srna,
                         "Preferences Asset Library",
                         "An asset library defined in the Preferences, available whatever project "
                         "or blend file is open");

  prop = BLR_def_property(srna, "path", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "dirpath");
  BLR_def_property_ui_text(
      prop, "Path", "Path to a directory with .blend files to use as an asset library");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_EDITOR_FILEBROWSER);
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_userdef_asset_library_path_set");
  BLR_def_property_editable_func(prop, "rna_userdef_asset_library_path_editable");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_userdef_asset_libraries_refresh");
}

static void rna_def_project_asset_library(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* Separate subclass than PreferencesAssetLibrary, to set PROP_VARIABLES_PROJECT on the path. */
  srna = BLR_def_struct(brna, "ProjectAssetLibrary", "UserAssetLibrary");
  BLR_def_struct_sdna(srna, "bUserAssetLibrary");
  BLR_def_struct_ui_text(srna,
                         "Project Asset Library",
                         "Settings to define a reusable library for Asset Browsers to use");

  prop = BLR_def_property(srna, "path", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "dirpath");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_TEMPLATES);
  BLR_def_property_path_template_type(prop, PROP_VARIABLES_PROJECT);
  BLR_def_property_ui_text(
      prop, "Path", "Path to a directory with .blend files to use as an asset library");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_EDITOR_FILEBROWSER);
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_userdef_asset_library_path_set");
  BLR_def_property_editable_func(prop, "rna_userdef_asset_library_path_editable");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_userdef_asset_libraries_refresh");
}

static void rna_def_userdef_filepaths_extension_repo(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "UserExtensionRepo", nullptr);
  BLR_def_struct_sdna(srna, "bUserExtensionRepo");
  BLR_def_struct_ui_text(
      srna, "Extension Repository", "Settings to define an extension repository");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop, "Name", "Unique repository name");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_userdef_extension_repo_name_set");
  BLR_def_struct_name_property(srna, prop);
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "module", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop, "Module", "Unique module identifier");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_userdef_extension_repo_module_set");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "custom_directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "custom_dirpath");
  BLR_def_property_ui_text(prop, "Custom Directory", "The local directory containing extensions");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_EDITOR_FILEBROWSER);
  BLR_def_property_string_funcs(
      prop, nullptr, nullptr, "rna_userdef_extension_repo_custom_directory_set");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_ui_text(prop, "Directory", "The local directory containing extensions");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_EDITOR_FILEBROWSER);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_string_funcs(prop,
                                "rna_userdef_extension_repo_directory_get",
                                "rna_userdef_extension_repo_directory_length",
                                nullptr);

  prop = BLR_def_property(srna, "remote_url", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "remote_url");
  BLR_def_property_ui_text(
      prop,
      "URL",
      "Remote URL to the extension repository, "
      "the file-system may be referenced using the file URI scheme: \"file://\"");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_EDITOR_FILEBROWSER);
  BLR_def_property_update(prop, 0, "rna_userdef_extension_sync_update");

  prop = BLR_def_property(srna, "access_token", PROP_STRING, PROP_PASSWORD);
  BLR_def_property_ui_text(
      prop, "Secret", "Personal access token, may be required by some repositories");
  BLR_def_property_string_funcs(prop,
                                "rna_userdef_extension_repo_access_token_get",
                                "rna_userdef_extension_repo_access_token_length",
                                "rna_userdef_extension_repo_access_token_set");
  BLR_def_property_update(prop, 0, "rna_userdef_extension_sync_update");

  prop = BLR_def_property(srna, "source", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_preferences_extension_repo_source_type_items);
  BLR_def_property_enum_funcs(prop, nullptr, "rna_userdef_extension_repo_source_set", nullptr);
  BLR_def_property_ui_text(
      prop,
      "Source",
      "Select if the repository is in a user managed or system provided directory");

  /* NOTE(@ideasman42): this is intended to be used by a package manger component
   * which is not yet integrated. */
  prop = BLR_def_property(srna, "use_cache", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_EXTENSION_REPO_FLAG_NO_CACHE);
  BLR_def_property_ui_text(prop,
                           "Clean Files After Install",
                           "Downloaded package files are deleted after installation");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "enabled", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", USER_EXTENSION_REPO_FLAG_DISABLED);
  BLR_def_property_ui_text(prop, "Enabled", "Enable the repository");
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_userdef_extension_repo_enabled_set");
  /* The asset libraries this repository defines become usable or unusable, see
   * #BLK_preferences_asset_library_is_available. */
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_userdef_asset_libraries_refresh");

  prop = BLR_def_property(srna, "use_sync_on_startup", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_EXTENSION_REPO_FLAG_SYNC_ON_STARTUP);
  BLR_def_property_ui_text(
      prop, "Check for Updates on Startup", "Allow Blender to check for updates upon launch");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "show_expanded", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(
      prop, nullptr, "flag", USER_EXTENSION_REPO_FLAG_ASSET_LIBRARIES_COLLAPSED);
  BLR_def_property_ui_text(
      prop, "Expanded", "Show the asset libraries of this repository in the preferences");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "use_access_token", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_EXTENSION_REPO_FLAG_USE_ACCESS_TOKEN);
  BLR_def_property_ui_text(prop, "Requires Access Token", "Repository requires an access token");
  BLR_def_property_update(prop, 0, "rna_userdef_extension_sync_update");

  prop = BLR_def_property(srna, "use_access_token_for_asset_libraries", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "flag", USER_EXTENSION_REPO_FLAG_USE_ACCESS_TOKEN_ASSET_LIBRARIES);
  BLR_def_property_ui_text(prop,
                           "Access Token for Asset Libraries",
                           "Asset libraries installed from this repository use its access token "
                           "(cached from the repository listing when syncing)");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "use_custom_directory", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "flag", USER_EXTENSION_REPO_FLAG_USE_CUSTOM_DIRECTORY);
  BLR_def_property_ui_text(prop,
                           "Custom Directory",
                           "Manually set the path for extensions to be stored. "
                           "When disabled a user's extensions directory is created.");
  BLR_def_property_boolean_funcs(
      prop, nullptr, "rna_userdef_extension_repo_use_custom_directory_set");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "use_remote_url", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_EXTENSION_REPO_FLAG_USE_REMOTE_URL);
  BLR_def_property_ui_text(prop, "Use Remote", "Synchronize the repository with a remote URL");
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_userdef_extension_repo_use_remote_url_set");
  BLR_def_property_update(prop, 0, "rna_userdef_update");
}

static void rna_def_userdef_script_directory(BlenderRNA *brna)
{
  StructRNA *srna = BLR_def_struct(brna, "ScriptDirectory", nullptr);
  BLR_def_struct_sdna(srna, "bUserScriptDirectory");
  BLR_def_struct_ui_text(srna, "Python Scripts Directory", "");

  PropertyRNA *prop;

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop, "Name", "Identifier for the Python scripts directory");
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_userdef_script_directory_name_set");
  BLR_def_struct_name_property(srna, prop);
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  /* NOTE(@ideasman42): Ideally, changing scripts directory would behave as if
   * Blender were launched with different script directories (instead of requiring a restart).
   * Editing could re-initialize Python's `sys.path`, however this isn't enough.
   *
   * - For adding new directories this would work for the most-part, duplicate modules between
   *   directories might cause Python's state on restart to differ however that could
   *   be considered a corner case as duplicate modules might cause bad/unexpected behavior anyway.
   * - Support for removing/changing directories is more involved as there might be modules
   *   loaded into memory which are no longer accessible.
   *
   * Properly supporting this would likely require unloading all Blender/Python modules,
   * then re-initializing Python's state. This is already supported with `SCRIPT_OT_reload`,
   * even then, there are cases that don't work well (especially if any Python operators are
   * running at the time this runs). So accept the limitation having to restart
   * before changes to script directories are taken into account. */

  prop = BLR_def_property(srna, "directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "dir_path");
  BLR_def_property_ui_text(
      prop,
      "Python Scripts Directory",
      "Alternate script path, matching the default layout with sub-directories: startup, add-ons, "
      "modules, and presets (requires restart)");
}

static void rna_def_userdef_script_directory_collection(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "ScriptDirectoryCollection");
  srna = BLR_def_struct(brna, "ScriptDirectoryCollection", nullptr);
  BLR_def_struct_ui_text(srna, "Python Scripts Directories", "");

  func = BLR_def_function(srna, "new", "rna_userdef_script_directory_new");
  BLR_def_function_flag(func, FUNC_NO_SELF);
  BLR_def_function_ui_description(func, "Add a new Python script directory");
  /* return type */
  parm = BLR_def_pointer(func, "script_directory", "ScriptDirectory", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_userdef_script_directory_remove");
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove a Python script directory");
  parm = BLR_def_pointer(func, "script_directory", "ScriptDirectory", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

static void rna_def_userdef_asset_library_collection(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;
  PropertyRNA *prop;

  BLR_def_property_srna(cprop, "AssetLibraryCollection");
  srna = BLR_def_struct(brna, "AssetLibraryCollection", nullptr);
  BLR_def_struct_ui_text(srna, "User Asset Libraries", "Collection of user asset libraries");

  prop = BLR_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "UserAssetLibrary");
  BLR_def_property_pointer_funcs(prop,
                                 "rna_AssetLibraryCollection_active_get",
                                 "rna_AssetLibraryCollection_active_set",
                                 nullptr,
                                 nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(
      prop, "Active Asset Library", "The asset library being edited in the Preferences UI");
  BLR_def_property_update(prop, 0, "rna_userdef_ui_update");

  func = BLR_def_function(srna, "new", "rna_userdef_asset_library_new");
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_USE_CONTEXT | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Add a new Asset Library");
  BLR_def_string(func, "name", nullptr, sizeof(bUserAssetLibrary::name), "Name", "");
  BLR_def_string(func, "directory", nullptr, sizeof(bUserAssetLibrary::dirpath), "Directory", "");
  BLR_def_string(func,
                 "remote_url",
                 nullptr,
                 sizeof(bUserAssetLibrary::remote_url),
                 "Remote URL",
                 "When set, add a remote asset library instead of a local directory");
  BLR_def_string(
      func,
      "extension_id",
      nullptr,
      sizeof(bUserAssetLibrary::extension_id),
      "Extension ID",
      "When set, the library is defined by this extension (repository module and package ID)");
  /* return type */
  parm = BLR_def_pointer(func, "library", "UserAssetLibrary", "", "Newly added asset library");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_userdef_asset_library_remove");
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_USE_CONTEXT | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove an Asset Library");
  parm = BLR_def_pointer(func, "library", "UserAssetLibrary", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

static void rna_def_userdef_extension_repos_collection(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "UserExtensionRepoCollection");
  srna = BLR_def_struct(brna, "UserExtensionRepoCollection", nullptr);
  BLR_def_struct_ui_text(
      srna, "User Extension Repositories", "Collection of user extension repositories");

  func = BLR_def_function(srna, "new", "rna_userdef_extension_repo_new");
  BLR_def_function_flag(func, FUNC_NO_SELF);
  BLR_def_function_ui_description(func, "Add a new repository");

  BLR_def_string(func, "name", nullptr, sizeof(bUserExtensionRepo::name), "Name", "");
  BLR_def_string(func, "module", nullptr, sizeof(bUserExtensionRepo::module), "Module", "");
  BLR_def_string(func,
                 "custom_directory",
                 nullptr,
                 sizeof(bUserExtensionRepo::custom_dirpath),
                 "Custom Directory",
                 "");
  BLR_def_string(
      func, "remote_url", nullptr, sizeof(bUserExtensionRepo::remote_url), "Remote URL", "");
  BLR_def_enum(func,
               "source",
               rna_enum_preferences_extension_repo_source_type_items,
               USER_EXTENSION_REPO_SOURCE_USER,
               "Source",
               "How the repository is managed");

  /* return type */
  parm = BLR_def_pointer(func, "repo", "UserExtensionRepo", "", "Newly added repository");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_userdef_extension_repo_remove");
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove repos");
  parm = BLR_def_pointer(func, "repo", "UserExtensionRepo", "", "Repository to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

static void rna_def_userdef_filepaths(BlenderRNA *brna)
{
  PropertyRNA *prop;
  StructRNA *srna;

  static const EnumPropertyItem anim_player_presets[] = {
      {0, "INTERNAL", 0, "Internal", "Built-in animation player"},
      {2, "DJV", 0, "DJV", "Open source frame player"},
      {3, "FRAMECYCLER", 0, "FrameCycler", "Frame player from IRIDAS"},
      {4, "RV", 0, "RV", "Frame player from Tweak Software"},
      {5, "MPLAYER", 0, "MPlayer", "Media player for video and PNG/JPEG/SGI image sequences"},
      {50, "CUSTOM", 0, "Custom", "Custom animation player executable path"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem preview_type_items[] = {
      {USER_FILE_PREVIEW_NONE, "NONE", 0, "None", "Do not create blend previews"},
      {USER_FILE_PREVIEW_AUTO, "AUTO", 0, "Auto", "Automatically select best preview type"},
      {USER_FILE_PREVIEW_SCREENSHOT, "SCREENSHOT", 0, "Screenshot", "Capture the entire window"},
      {USER_FILE_PREVIEW_CAMERA, "CAMERA", 0, "Camera View", "Workbench render of scene"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem save_modified_images_items[] = {
      {USER_SAVE_MODIFIED_IMAGES_ASK,
       "ASK",
       0,
       "Ask Every Time",
       "Show dialog to save modified images when saving the .blend file"},
      {USER_SAVE_MODIFIED_IMAGES_ALWAYS,
       "ALWAYS_SAVE",
       0,
       "Always Save",
       "Always save modified images when saving the .blend file"},
      {USER_SAVE_MODIFIED_IMAGES_NEVER,
       "NEVER_SAVE",
       0,
       "Never Save",
       "Never save modified images when saving the .blend file"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "PreferencesFilePaths", nullptr);
  BLR_def_struct_sdna(srna, "UserDef");
  BLR_def_struct_nested(brna, srna, "Preferences");
  BLR_def_struct_ui_text(srna, "File Paths", "Default paths for external files");

  prop = BLR_def_property(srna, "show_hidden_files_datablocks", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "uiflag", USER_HIDE_DOT);
  BLR_def_property_ui_text(prop,
                           "Show Hidden Files/Data-Blocks",
                           "Show files and data-blocks that are normally hidden");

  prop = BLR_def_property(srna, "use_filter_files", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "uiflag", USER_FILTERFILEEXTS);
  BLR_def_property_ui_text(prop, "Filter Files", "Enable filtering of files in the File Browser");

  prop = BLR_def_property(srna, "show_recent_locations", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "uiflag", USER_HIDE_RECENT);
  BLR_def_property_ui_text(
      prop, "Show Recent Locations", "Show Recent locations list in the File Browser");

  prop = BLR_def_property(srna, "show_system_bookmarks", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "uiflag", USER_HIDE_SYSTEM_BOOKMARKS);
  BLR_def_property_ui_text(
      prop, "Show System Locations", "Show System locations list in the File Browser");

  prop = BLR_def_property(srna, "use_relative_paths", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_RELPATHS);
  BLR_def_property_ui_text(
      prop,
      "Relative Paths",
      "Default relative path option for the file selector, when no path is defined yet");

  prop = BLR_def_property(srna, "use_file_compression", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_FILECOMPRESS);
  BLR_def_property_ui_text(
      prop, "Compress File", "Enable file compression when saving .blend files");

  prop = BLR_def_property(srna, "use_load_ui", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", USER_FILENOUI);
  BLR_def_property_ui_text(prop, "Load UI", "Load user interface setup when loading .blend files");
  BLR_def_property_update(prop, 0, "rna_userdef_load_ui_update");

  prop = BLR_def_property(srna, "use_scripts_auto_execute", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", USER_SCRIPT_AUTOEXEC_DISABLE);
  BLR_def_property_ui_text(prop,
                           "Auto Run Python Scripts",
                           "Allow any .blend file to run scripts automatically "
                           "(unsafe with blend files from an untrusted source)");
  BLR_def_property_update(prop, 0, "rna_userdef_script_autoexec_update");

  prop = BLR_def_property(srna, "use_tabs_as_spaces", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", USER_TXT_TABSTOSPACES_DISABLE);
  BLR_def_property_ui_text(
      prop,
      "Tabs as Spaces",
      "Automatically convert all new tabs into spaces for new and loaded text files");

  prop = BLR_def_property(srna, "use_extension_online_access_handled", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "extension_flag", USER_EXTENSION_FLAG_ONLINE_ACCESS_HANDLED);
  BLR_def_property_ui_text(
      prop,
      "Online Access",
      "The user has been shown the \"Online Access\" prompt and made a choice");

  /* Directories. */

  prop = BLR_def_property(srna, "font_directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "fontdir");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_ui_text(
      prop, "Fonts Directory", "The default directory to search for loading fonts");

  prop = BLR_def_property(srna, "texture_directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "textudir");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_ui_text(
      prop, "Textures Directory", "The default directory to search for textures");

  prop = BLR_def_property(srna, "render_output_directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "renderdir");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_ui_text(prop,
                           "Render Output Directory",
                           "The default directory for rendering output, for new scenes");

  rna_def_userdef_script_directory(brna);

  prop = BLR_def_property(srna, "script_directories", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "ScriptDirectory");
  BLR_def_property_ui_text(prop, "Python Scripts Directory", "");
  rna_def_userdef_script_directory_collection(brna, prop);

  prop = BLR_def_property(srna, "i18n_branches_directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "i18ndir");
  BLR_def_property_ui_text(
      prop,
      "Translation Branches Directory",
      "The path to the '/branches' directory of your local svn-translation copy, "
      "to allow translating from the UI");

  prop = BLR_def_property(srna, "sound_directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "sounddir");
  BLR_def_property_ui_text(prop, "Sounds Directory", "The default directory to search for sounds");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);

  prop = BLR_def_property(srna, "temporary_directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "tempdir");
  BLR_def_property_ui_text(prop,
                           "Temporary Directory",
                           "The directory for storing temporary save files. "
                           "The path must reference an existing directory or it will be ignored");
  BLR_def_property_update(prop, 0, "rna_userdef_temp_update");

  prop = BLR_def_property(srna, "render_cache_directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "render_cachedir");
  BLR_def_property_ui_text(prop, "Render Cache Path", "Where to cache raw render results");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);

  prop = BLR_def_property(srna, "texture_cache_directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "texture_cachedir");
  BLR_def_property_ui_text(
      prop,
      "Texture Cache Path",
      "The directory for storing tx files generated from image files, for more efficient "
      "rendering. Paths may be absolute, or relative to the image file. Leave blank to store "
      "tx files in the same directory as image files");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);

  prop = BLR_def_property(srna, "image_editor", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_string_sdna(prop, nullptr, "image_editor");
  BLR_def_property_ui_text(prop, "Image Editor", "Path to an image editor");

  prop = BLR_def_property(srna, "text_editor", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_string_sdna(prop, nullptr, "text_editor");
  BLR_def_property_ui_text(prop,
                           "Text Editor",
                           "Command to launch the text editor, "
                           "either a full path or a command in $PATH.\n"
                           "Use the internal editor when left blank");

  prop = BLR_def_property(srna, "text_editor_args", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "text_editor_args");
  BLR_def_property_ui_text(
      prop,
      "Text Editor Args",
      "Defines the specific format of the arguments with which the text editor opens files. "
      "The supported expansions are as follows:\n"
      "\n"
      "$filepath The absolute path of the file.\n"
      "$line The line to open at (Optional).\n"
      "$column The column to open from the beginning of the line (Optional).\n"
      "$line0 & column0 start at zero."
      "\n"
      "Example: -f $filepath -l $line -c $column");

  prop = BLR_def_property(srna, "animation_player", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_string_sdna(prop, nullptr, "anim_player");
  BLR_def_property_ui_text(
      prop, "Animation Player", "Path to a custom animation/frame sequence player");

  prop = BLR_def_property(srna, "animation_player_preset", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "anim_player_preset");
  BLR_def_property_enum_items(prop, anim_player_presets);
  BLR_def_property_ui_text(
      prop, "Animation Player Preset", "Preset configs for external animation players");

  /* Auto-save. */

  prop = BLR_def_property(srna, "save_version", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "versions");
  BLR_def_property_range(prop, 0, 32);
  BLR_def_property_ui_text(
      prop,
      "Save Versions",
      "The number of old versions to maintain in the current directory, when manually saving");

  prop = BLR_def_property(srna, "use_auto_save_temporary_files", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", USER_AUTOSAVE);
  BLR_def_property_ui_text(prop,
                           "Auto Save Temporary Files",
                           "Automatic saving of temporary files in temp directory, "
                           "uses process ID.\n"
                           "Warning: Sculpt and edit mode data won't be saved");
  BLR_def_property_update(prop, 0, "rna_userdef_autosave_update");

  prop = BLR_def_property(srna, "save_modified_images", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, save_modified_images_items);
  BLR_def_property_ui_text(prop,
                           "Save Modified Images",
                           "How modified images should be handled when saving the .blend file");

  prop = BLR_def_property(srna, "auto_save_time", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "savetime");
  BLR_def_property_range(prop, 1, 60);
  BLR_def_property_ui_text(
      prop, "Auto Save Time", "The time (in minutes) to wait between automatic temporary saves");
  BLR_def_property_update(prop, 0, "rna_userdef_autosave_update");

  prop = BLR_def_property(srna, "recent_files", PROP_INT, PROP_NONE);
  BLR_def_property_range(prop, 0, 1000);
  BLR_def_property_ui_text(
      prop, "Recent Files", "Maximum number of recently opened files to remember");

  prop = BLR_def_property(srna, "file_preview_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, preview_type_items);
  BLR_def_property_ui_text(prop, "File Preview Type", "What type of blend preview to create");

  rna_def_userdef_filepaths_asset_library(brna);
  rna_def_userdef_preferences_asset_library(brna);
  rna_def_project_asset_library(brna);

  prop = BLR_def_property(srna, "asset_libraries", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "UserAssetLibrary");
  BLR_def_property_ui_text(prop, "Asset Libraries", "");
  rna_def_userdef_asset_library_collection(brna, prop);

  prop = BLR_def_property(srna, "active_asset_library", PROP_INT, PROP_NONE);
  BLR_def_property_ui_text(prop,
                           "Active Asset Library",
                           "Index of the asset library being edited in the Preferences UI");
}

static void rna_def_userdef_asset_libraries(BlenderRNA *brna)
{
  StructRNA *srna = BLR_def_struct(brna, "PreferencesAssetLibraries", nullptr);
  BLR_def_struct_sdna(srna, "UserDef");
  BLR_def_struct_nested(brna, srna, "Preferences");
  BLR_def_struct_ui_text(srna, "Asset Libraries", "");

  PropertyRNA *prop;

  prop = BLR_def_property(srna, "use_online_essentials", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "asset_flag", USER_ASSETS_USE_ONLINE_ESSENTIALS);
  BLR_def_property_ui_text(
      prop,
      "Online Essentials",
      "Include remote assets in the Essentials asset library. Downloading requires Online Access "
      "to be enabled under System > Network in the Preferences");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_userdef_asset_libraries_use_online_essentials_update");
}

static void rna_def_userdef_extensions(BlenderRNA *brna)
{
  PropertyRNA *prop;
  StructRNA *srna;

  srna = BLR_def_struct(brna, "PreferencesExtensions", nullptr);
  BLR_def_struct_sdna(srna, "UserDef");
  BLR_def_struct_nested(brna, srna, "Preferences");
  BLR_def_struct_ui_text(srna, "Extensions", "Settings for extensions");

  prop = BLR_def_property(srna, "use_online_access_handled", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "extension_flag", USER_EXTENSION_FLAG_ONLINE_ACCESS_HANDLED);
  BLR_def_property_ui_text(
      prop,
      "Online Access",
      "The user has been shown the \"Online Access\" prompt and made a choice");

  rna_def_userdef_filepaths_extension_repo(brna);

  prop = BLR_def_property(srna, "repos", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "extension_repos", nullptr);
  BLR_def_property_struct_type(prop, "UserExtensionRepo");
  BLR_def_property_ui_text(prop, "Extension Repositories", "");
  rna_def_userdef_extension_repos_collection(brna, prop);

  prop = BLR_def_property(srna, "active_repo", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "active_extension_repo");
  BLR_def_property_ui_text(
      prop,
      "Active Extension Repository",
      "Index of the extensions repository being edited in the Preferences UI");

  /* Tag for UI-only update, meaning preferences will not be tagged as changed. */
  BLR_def_property_update(prop, 0, "rna_userdef_ui_update");
}

static void rna_def_userdef_apps(BlenderRNA *brna)
{
  PropertyRNA *prop;
  StructRNA *srna;

  srna = BLR_def_struct(brna, "PreferencesApps", nullptr);
  BLR_def_struct_sdna(srna, "UserDef");
  BLR_def_struct_nested(brna, srna, "Preferences");
  BLR_def_struct_ui_text(srna, "Apps", "Preferences that work only for apps");

  prop = BLR_def_property(srna, "show_corner_split", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "app_flag", USER_APP_LOCK_CORNER_SPLIT);
  BLR_def_property_ui_text(
      prop, "Corner Splitting", "Split and join editors by dragging from corners");
  BLR_def_property_update(prop, 0, "rna_userdef_screen_update");

  prop = BLR_def_property(srna, "show_edge_resize", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "app_flag", USER_APP_LOCK_EDGE_RESIZE);
  BLR_def_property_ui_text(prop, "Edge Resize", "Resize editors by dragging from the edges");
  BLR_def_property_update(prop, 0, "rna_userdef_screen_update");

  prop = BLR_def_property(srna, "show_regions_visibility_toggle", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "app_flag", USER_APP_HIDE_REGION_TOGGLE);
  BLR_def_property_ui_text(
      prop, "Regions Visibility Toggle", "Header and side bars visibility toggles");
  BLR_def_property_update(prop, 0, "rna_userdef_screen_update");
}

static void rna_def_userdef_experimental(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "PreferencesExperimental", nullptr);
  BLR_def_struct_sdna(srna, "UserDef_Experimental");
  BLR_def_struct_nested(brna, srna, "Preferences");
  BLR_def_struct_ui_text(srna, "Experimental", "Experimental features");

  prop = BLR_def_property(srna, "use_undo_legacy", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "use_undo_legacy", 1);
  BLR_def_property_ui_text(
      prop,
      "Undo Legacy",
      "Use legacy undo (slower than the new default one, but may be more stable in some cases)");

  prop = BLR_def_property(srna, "override_auto_resync", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "no_override_auto_resync", 1);
  BLR_def_property_ui_text(prop,
                           "No Override Auto Resync",
                           "Disable library overrides automatic resync detection and process on "
                           "file load (can be useful to help fixing broken files). Also see the "
                           "\"--disable-liboverride-auto-resync\" command line option");

  prop = BLR_def_property(srna, "use_new_curves_tools", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "use_new_curves_tools", 1);
  BLR_def_property_ui_text(
      prop, "New Curves Tools", "Enable additional features for the new curves data block");

  prop = BLR_def_property(srna, "use_cycles_debug", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "use_cycles_debug", 1);
  BLR_def_property_ui_text(prop, "Cycles Debug", "Enable Cycles debugging options for developers");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "use_eevee_debug", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "use_eevee_debug", 1);
  BLR_def_property_ui_text(prop, "EEVEE Debug", "Enable EEVEE debugging options for developers");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "use_3d_texture_paint", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "use_3d_texture_paint", 1);
  BLR_def_property_ui_text(prop, "3D Texture Paint", "Use experimental 3D texture painting");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_experimental_use_3d_texture_paint_update");

  prop = BLR_def_property(srna, "use_extended_asset_browser", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_ui_text(prop,
                           "Extended Asset Browser",
                           "Enable Asset Browser editor and operators to manage regular "
                           "data-blocks as assets, not just poses");
  BLR_def_property_update(prop, 0, "rna_userdef_ui_update");

  prop = BLR_def_property(srna, "show_asset_debug_info", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_ui_text(prop,
                           "Asset Debug Info",
                           "Enable some extra fields in the Asset Browser to aid in debugging");
  BLR_def_property_update(prop, 0, "rna_userdef_ui_update");

  prop = BLR_def_property(srna, "use_asset_indexing", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "no_asset_indexing", 1);
  BLR_def_property_ui_text(prop,
                           "No Asset Indexing",
                           "Disable the asset indexer, to force every asset library refresh to "
                           "completely reread assets from disk");
  BLR_def_property_update(prop, 0, "rna_userdef_ui_update");

  prop = BLR_def_property(srna, "use_viewport_debug", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "use_viewport_debug", 1);
  BLR_def_property_ui_text(prop,
                           "Viewport Debug",
                           "Enable viewport debugging options for developers in the overlays "
                           "pop-over");
  BLR_def_property_update(prop, 0, "rna_userdef_ui_update");

  prop = BLR_def_property(srna, "write_legacy_blend_file_format", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "write_legacy_blend_file_format", 1);
  BLR_def_property_ui_text(
      prop,
      "Write Legacy Blend File Format",
      "Use file format used before Blender 5.0. This format is more limited "
      "but it may have better compatibility with tools that don't support the new format yet");

  prop = BLR_def_property(srna, "no_data_block_packing", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "no_data_block_packing", 1);
  BLR_def_property_ui_text(
      prop, "No Data-Block Packing", "Fall-back to appending instead of packing data-blocks");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, 0, "rna_experimental_no_data_block_packing_update");

  prop = BLR_def_property(srna, "use_all_linked_data_direct", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_ui_text(
      prop,
      "All Linked Data Direct",
      "Forces all linked data to be considered as directly linked. Workaround for current "
      "issues/limitations in BAT (Blender studio pipeline tool)");

  prop = BLR_def_property(srna, "use_shader_node_previews", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_ui_text(
      prop, "Shader Node Previews", "Enables previews in the shader node editor");
  BLR_def_property_update(prop, 0, "rna_userdef_ui_update");

  prop = BLR_def_property(srna, "use_remote_asset_libraries", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(
      prop, "Remote Asset Libraries", "Enable asset libraries served over HTTP/HTTPS");

  prop = BLR_def_property(srna, "use_extensions_debug", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_ui_text(
      prop,
      "Extensions Debug",
      "Extra debugging information & developer support utilities for extensions");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "use_recompute_usercount_on_save_debug", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_ui_text(
      prop,
      "Recompute ID User Count On Save",
      "Recompute all ID user-counts before saving to a blend-file. "
      "Allows to work around invalid user-count handling in code "
      "that may lead to loss of data due to wrongly detected unused data-blocks");

  prop = BLR_def_property(srna, "use_paint_debug", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "use_paint_debug", 1);
  BLR_def_property_ui_text(
      prop, "Paint Debug", "Enable paint & sculpt debugging options for developers");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "use_video_decoding_debug", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "use_video_decoding_debug", 1);
  BLR_def_property_ui_text(
      prop, "Video Decoding Debug", "Enable video decoding debugging options for developers");
  BLR_def_property_update(prop, 0, "rna_userdef_update");
}

static void rna_def_userdef_addon_collection(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "Addons");
  srna = BLR_def_struct(brna, "Addons", nullptr);
  BLR_def_struct_ui_text(srna, "User Add-ons", "Collection of add-ons");

  func = BLR_def_function(srna, "new", "rna_userdef_addon_new");
  BLR_def_function_flag(func, FUNC_NO_SELF);
  BLR_def_function_ui_description(func, "Add a new add-on");
  /* return type */
  parm = BLR_def_pointer(func, "addon", "Addon", "", "Add-on data");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_userdef_addon_remove");
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove add-on");
  parm = BLR_def_pointer(func, "addon", "Addon", "", "Add-on to remove");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

static void rna_def_userdef_autoexec_path_collection(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "PathCompareCollection");
  srna = BLR_def_struct(brna, "PathCompareCollection", nullptr);
  BLR_def_struct_ui_text(srna, "Paths Compare", "Collection of paths");

  func = BLR_def_function(srna, "new", "rna_userdef_pathcompare_new");
  BLR_def_function_flag(func, FUNC_NO_SELF);
  BLR_def_function_ui_description(func, "Add a new path");
  /* return type */
  parm = BLR_def_pointer(func, "pathcmp", "PathCompare", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_userdef_pathcompare_remove");
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(func, "Remove path");
  parm = BLR_def_pointer(func, "pathcmp", "PathCompare", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
}

void BLR_def_userdef(BlenderRNA *brna)
{
  USERDEF_TAG_DIRTY_PROPERTY_UPDATE_ENABLE;

  StructRNA *srna;
  PropertyRNA *prop;

  rna_def_userdef_dothemes(brna);
  rna_def_userdef_solidlight(brna);
  rna_def_userdef_walk_navigation(brna);
  rna_def_userdef_xr_navigation(brna);

  srna = BLR_def_struct(brna, "Preferences", nullptr);
  BLR_def_struct_sdna(srna, "UserDef");
  BLR_def_struct_ui_text(srna, "Preferences", "Global preferences");

  prop = BLR_def_property(srna, "active_section", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "space_data.section_active");
  BLR_def_property_enum_items(prop, rna_enum_preference_section_items);
  BLR_def_property_enum_funcs(prop, nullptr, nullptr, "rna_UseDef_active_section_itemf");
  BLR_def_property_ui_text(prop, "Active Section", "Preferences");
  BLR_def_property_update(prop, 0, "rna_userdef_ui_update");

  /* don't expose this directly via the UI, modify via an operator */
  prop = BLR_def_property(srna, "app_template", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "app_template");
  BLR_def_property_ui_text(prop, "Application Template", "");

  prop = BLR_def_property(srna, "themes", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "themes", nullptr);
  BLR_def_property_struct_type(prop, "Theme");
  BLR_def_property_ui_text(prop, "Themes", "");

  prop = BLR_def_property(srna, "ui_styles", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "uistyles", nullptr);
  BLR_def_property_struct_type(prop, "ThemeStyle");
  BLR_def_property_ui_text(prop, "Styles", "");

  prop = BLR_def_property(srna, "addons", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "addons", nullptr);
  BLR_def_property_struct_type(prop, "Addon");
  BLR_def_property_ui_text(prop, "Add-on", "");
  rna_def_userdef_addon_collection(brna, prop);

  prop = BLR_def_property(srna, "autoexec_paths", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "autoexec_paths", nullptr);
  BLR_def_property_struct_type(prop, "PathCompare");
  BLR_def_property_ui_text(prop, "Auto-Execution Paths", "");
  rna_def_userdef_autoexec_path_collection(brna, prop);

  prop = BLR_def_property(srna, "use_recent_searches", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", USER_FLAG_RECENT_SEARCHES_DISABLE);
  BLR_def_property_ui_text(prop, "Recent Searches", "Sort the recently searched items at the top");

  prop = BLR_def_property(srna, "show_hidden_ids", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", USER_HIDE_DOT_DATABLOCK);
  BLR_def_property_ui_text(
      prop, "Show Hidden", "Show data-blocks with dot-prefixed names in search menus");

  /* nested structs */
  prop = BLR_def_property(srna, "view", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "PreferencesView");
  BLR_def_property_pointer_funcs(prop, "rna_UserDef_view_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "View & Controls", "Preferences related to viewing data");

  prop = BLR_def_property(srna, "edit", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "PreferencesEdit");
  BLR_def_property_pointer_funcs(prop, "rna_UserDef_edit_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Edit Methods", "Settings for interacting with Blender data");

  prop = BLR_def_property(srna, "inputs", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "PreferencesInput");
  BLR_def_property_pointer_funcs(prop, "rna_UserDef_input_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Inputs", "Settings for input devices");

  prop = BLR_def_property(srna, "keymap", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "PreferencesKeymap");
  BLR_def_property_pointer_funcs(prop, "rna_UserDef_keymap_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Keymap", "Shortcut setup for keyboards and other input devices");

  prop = BLR_def_property(srna, "filepaths", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "PreferencesFilePaths");
  BLR_def_property_pointer_funcs(prop, "rna_UserDef_filepaths_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "File Paths", "Default paths for external files");

  prop = BLR_def_property(srna, "asset_libraries", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "PreferencesAssetLibraries");
  BLR_def_property_pointer_funcs(
      prop, "rna_UserDef_asset_libraries_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(
      prop, "Asset Libraries", "Setup for custom and builtin asset libraries");

  prop = BLR_def_property(srna, "extensions", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "PreferencesExtensions");
  BLR_def_property_pointer_funcs(prop, "rna_UserDef_extensions_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Extensions", "Settings for extensions");

  prop = BLR_def_property(srna, "system", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "PreferencesSystem");
  BLR_def_property_pointer_funcs(prop, "rna_UserDef_system_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(
      prop, "System & OpenGL", "Graphics driver and operating system settings");

  prop = BLR_def_property(srna, "apps", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "PreferencesApps");
  BLR_def_property_pointer_funcs(prop, "rna_UserDef_apps_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Apps", "Preferences that work only for apps");

  prop = BLR_def_property(srna, "experimental", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "PreferencesExperimental");
  BLR_def_property_ui_text(
      prop,
      "Experimental",
      "Settings for features that are still early in their development stage");

  prop = BLR_def_int_vector(srna,
                            "version",
                            3,
                            nullptr,
                            0,
                            INT_MAX,
                            "Version",
                            "Version of Blender the userpref.blend was saved with",
                            0,
                            INT_MAX);
  BLR_def_property_int_funcs(prop, "rna_userdef_version_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_flag(prop, PROP_THICK_WRAP);

  /* StudioLight Collection */
  prop = BLR_def_property(srna, "studio_lights", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "StudioLight");
  BLR_def_property_srna(prop, "StudioLights");
  BLR_def_property_collection_funcs(prop,
                                    "rna_UserDef_studiolight_begin",
                                    "rna_iterator_listbase_next",
                                    "rna_iterator_listbase_end",
                                    "rna_iterator_listbase_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_def_property_ui_text(prop, "Studio Lights", "");

  /* Preferences Flags */
  prop = BLR_def_property(srna, "use_preferences_save", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "pref_flag", USER_PREF_FLAG_SAVE);
  BLR_def_property_ui_text(prop,
                           "Save on Exit",
                           "Save preferences on exit when modified "
                           "(unless factory settings have been loaded)");

  prop = BLR_def_property(srna, "use_project_auto_save", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "pref_flag", USER_PREF_FLAG_PROJECT_SAVE);
  BLR_def_property_ui_text(
      prop,
      "Auto-save Project",
      "Save projects automatically on exit and when saving or switching blend files");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "use_project_remember", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "pref_flag", USER_PREF_FLAG_PROJECT_REMEMBER);
  BLR_def_property_ui_text(
      prop,
      "Remember Last Project",
      "On startup, automatically re-open the project that was last open when Blender was closed");
  BLR_def_property_update(prop, 0, "rna_userdef_update");

  prop = BLR_def_property(srna, "is_dirty", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "runtime.is_dirty", 0);
  BLR_def_property_ui_text(prop, "Dirty", "Preferences have changed");
  BLR_def_property_update(prop, 0, "rna_userdef_ui_update");

  rna_def_userdef_view(brna);
  rna_def_userdef_edit(brna);
  rna_def_userdef_input(brna);
  rna_def_userdef_keymap(brna);
  rna_def_userdef_filepaths(brna);
  rna_def_userdef_asset_libraries(brna);
  rna_def_userdef_extensions(brna);
  rna_def_userdef_system(brna);
  rna_def_userdef_addon(brna);
  rna_def_userdef_addon_pref(brna);
  rna_def_userdef_studiolights(brna);
  rna_def_userdef_studiolight(brna);
  rna_def_userdef_pathcompare(brna);
  rna_def_userdef_apps(brna);
  rna_def_userdef_experimental(brna);

  USERDEF_TAG_DIRTY_PROPERTY_UPDATE_DISABLE;
}

}  // namespace blinder

#endif
