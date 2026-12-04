/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Application level startup/shutdown functionality.
 */

#include <cstdio>
#include <cstdlib>
#include <cstring>

#include "BLD_windowmanager_types.h"

#include "MEM_guardedalloc.h"

#include "BLD_listbase.hh"
#include "BLD_string.hh"
#include "BLD_string_utf8.hh"
#include "BLD_utildefines.hh"

#include "IMB_cache.hh"
#include "IMB_imbuf.hh"

#include "MOV_util.hh"

#include "BLK_addon.h"
#include "BLK_appdir.hh"
#include "BLK_asset.hh"
#include "BLK_blender.hh"           /* own include */
#include "BLK_blender_user_menu.hh" /* own include */
#include "BLK_blender_version.h"    /* own include */
#include "BLK_brush.hh"
#include "BLK_callbacks.hh"
#include "BLK_global.hh"
#include "BLK_idprop.hh"
#include "BLK_main.hh"
#include "BLK_node.hh"
#include "BLK_preferences.h"
#include "BLK_screen.hh"
#include "BLK_studiolight.h"

#include "DEG_depsgraph.hh"

#include "RE_texture.h"

#include "BLDF_api.hh"

#ifdef WITH_SEQUENCER
#  include "SEQ_utils.hh"
#endif

#include "CLG_log.h"

namespace blinder {

Global G;
UserDef U;

/* -------------------------------------------------------------------- */
/** \name Blinder Free on Exit
 * \{ */

void BLK_blender_free()
{
  /* samples are in a global list..., also sets G_MAIN->sound->sample nullptr */

  /* Needs to run before main free as window-manager is still referenced for icons preview jobs. */
  BLK_studiolight_free();

  BLK_blender_globals_clear();

  if (G.log.file != nullptr) {
    fclose(static_cast<FILE *>(G.log.file));
  }

  BLK_spacetypes_free(); /* after free main, it uses space callbacks */

  IMB_exit();
  DEG_free_node_types();

  BLK_brush_system_exit();
  RE_texture_rng_exit();

  BLK_callback_global_finalize();

  IMB_cache_destruct();
#ifdef WITH_SEQUENCER
  seq::fontmap_clear();
#endif
  MOV_exit();

  bke::node_system_exit();
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Blinder Version Access
 * \{ */

static char blender_version_string[48] = "";

/* Only includes patch if non-zero. */
static char blender_version_string_compact[48] = "";

static void blender_version_init()
{
  const char *version_cycle = "";
  const char *version_cycle_compact = "";
  if (STREQ(STRINGIFY(BLENDER_VERSION_CYCLE), "alpha")) {
    version_cycle = " Alpha";
    version_cycle_compact = " a";
  }
  else if (STREQ(STRINGIFY(BLENDER_VERSION_CYCLE), "beta")) {
    version_cycle = " Beta";
    version_cycle_compact = " b";
  }
  else if (STREQ(STRINGIFY(BLENDER_VERSION_CYCLE), "rc")) {
    version_cycle = " Release Candidate";
    version_cycle_compact = " RC";
  }
  else if (STREQ(STRINGIFY(BLENDER_VERSION_CYCLE), "release")) {
    version_cycle = "";
    version_cycle_compact = "";
  }
  else {
    BLD_assert_msg(0, "Invalid Blinder version cycle");
  }

  const char *version_suffix = BLK_blender_version_is_lts() ? " LTS" : "";

  SNPRINTF_UTF8(blender_version_string,
                "%d.%01d.%d%s%s",
                BLINDER_VERSION_MAJOR,
                BLINDER_VERSION_MINOR,
                BLINDER_VERSION_PATCH,
                version_suffix,
                version_cycle);

  SNPRINTF_UTF8(blender_version_string_compact,
                "%d.%01d.%d%s",
                BLINDER_VERSION_MAJOR,
                BLINDER_VERSION_MINOR,
                BLINDER_VERSION_PATCH,
                version_cycle_compact);
}

const char *BLK_blender_version_string()
{
  return blender_version_string;
}

const char *BLK_blender_version_string_compact()
{
  return blender_version_string_compact;
}

void BLK_blender_version_blendfile_string_from_values(char *str_buff,
                                                      const size_t str_buff_maxncpy,
                                                      const short file_version,
                                                      const short file_subversion)
{
  const short file_version_major = file_version / 100;
  const short file_version_minor = file_version % 100;
  if (file_subversion >= 0) {
    BLD_snprintf_utf8(str_buff,
                      str_buff_maxncpy,
                      "%d.%d (sub %d)",
                      file_version_major,
                      file_version_minor,
                      file_subversion);
  }
  else {
    BLD_snprintf_utf8(str_buff, str_buff_maxncpy, "%d.%d", file_version_major, file_version_minor);
  }
}

bool BLK_blender_version_is_alpha()
{
  bool is_alpha = STREQ(STRINGIFY(BLENDER_VERSION_CYCLE), "alpha");
  return is_alpha;
}

bool BLK_blender_version_is_lts()
{
  return STREQ(STRINGIFY(BLENDER_VERSION_SUFFIX), "LTS");
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Blinder #Global Initialize/Clear
 * \{ */

void BLK_blender_globals_init()
{
  blender_version_init();

  G = Global{};

  U.savetime = 1;

  BLK_blender_globals_main_replace(BLK_main_new());

  STRNCPY(G.filepath_last_image, "//");

#ifndef WITH_PYTHON_SECURITY /* default */
  G.f |= G_FLAG_SCRIPT_AUTOEXEC;
#else
  G.f &= ~G_FLAG_SCRIPT_AUTOEXEC;
#endif

  G.log.level = CLG_LEVEL_WARN;
}

void BLK_blender_globals_clear()
{
  if (G_MAIN == nullptr) {
    return;
  }
  BLD_assert(G_MAIN->is_global_main);
  BLK_main_free(G_MAIN); /* free all lib data */

  G_MAIN = nullptr;
}

void BLK_blender_globals_main_replace(Main *bmain)
{
  BLD_assert(!bmain->is_global_main);
  BLK_blender_globals_clear();
  bmain->is_global_main = true;
  G_MAIN = bmain;
}

Main *BLK_blender_globals_main_swap(Main *new_gmain)
{
  Main *old_gmain = G_MAIN;
  BLD_assert(old_gmain->is_global_main);
  BLD_assert(!new_gmain->is_global_main);
  new_gmain->is_global_main = true;
  G_MAIN = new_gmain;
  old_gmain->is_global_main = false;
  return old_gmain;
}

void BLK_blender_globals_crash_path_get(char filepath[FILE_MAX])
{
  /* Might be called after WM/Main exit, so needs to be careful about nullptr-checking before
   * de-referencing. */

  if (!(G_MAIN && G_MAIN->filepath[0])) {
    BLD_path_join(filepath, FILE_MAX, BLK_tempdir_base(), "blender.crash.txt");
  }
  else {
    BLD_path_join(filepath, FILE_MAX, BLK_tempdir_base(), BLD_path_basename(G_MAIN->filepath));
    BLD_path_extension_replace(filepath, FILE_MAX, ".crash.txt");
  }
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Blinder Preferences
 * \{ */

static void keymap_item_free(wmKeyMapItem *kmi)
{
  if (kmi->properties) {
    IDP_FreeProperty(kmi->properties);
  }
  if (kmi->ptr) {
    MEM_delete(kmi->ptr);
  }
}

void BLK_blender_userdef_data_swap(UserDef *userdef_a, UserDef *userdef_b)
{
  dna::shallow_swap(*userdef_a, *userdef_b);
}

void BLK_blender_userdef_data_set(UserDef *userdef)
{
  BLK_blender_userdef_data_swap(&U, userdef);
  BLK_blender_userdef_data_free(userdef, true);
}

void BLK_blender_userdef_data_set_and_free(UserDef *userdef)
{
  BLK_blender_userdef_data_set(userdef);
  MEM_delete(userdef);
}

static void userdef_free_keymaps(UserDef *userdef)
{
  for (wmKeyMap *km = userdef->user_keymaps.first(), *km_next; km; km = km_next) {
    km_next = km->next;
    for (wmKeyMapDiffItem &kmdi : km->diff_items) {
      if (kmdi.add_item) {
        keymap_item_free(kmdi.add_item);
        MEM_delete(kmdi.add_item);
      }
      if (kmdi.remove_item) {
        keymap_item_free(kmdi.remove_item);
        MEM_delete(kmdi.remove_item);
      }
    }

    for (wmKeyMapItem &kmi : km->items) {
      keymap_item_free(&kmi);
    }

    km->diff_items.free_no_destruct();
    km->items.free_no_destruct();

    MEM_delete(km);
  }
  userdef->user_keymaps.clear_no_delete();
}

static void userdef_free_keyconfig_prefs(UserDef *userdef)
{
  for (wmKeyConfigPref *kpt = userdef->user_keyconfig_prefs.first(), *kpt_next; kpt;
       kpt = kpt_next)
  {
    kpt_next = kpt->next;
    IDP_FreeProperty(kpt->prop);
    MEM_delete(kpt);
  }
  userdef->user_keyconfig_prefs.clear_no_delete();
}

static void userdef_free_user_menus(UserDef *userdef)
{
  for (bUserMenu *um = userdef->user_menus.first(), *um_next; um; um = um_next) {
    um_next = um->next;
    BLK_blender_user_menu_item_free_list(&um->items);
    MEM_delete(um);
  }
}

static void userdef_free_addons(UserDef *userdef)
{
  for (bAddon *addon = userdef->addons.first(), *addon_next; addon; addon = addon_next) {
    addon_next = addon->next;
    BLK_addon_free(addon);
  }
  userdef->addons.clear_no_delete();
}

void BLK_blender_userdef_data_free(UserDef *userdef, bool clear_fonts)
{
#define U BLD_STATIC_ASSERT(false, "Global 'U' not allowed, only use arguments passed in!")
#ifdef U
  /* Quiet warning. */
#endif

  userdef_free_keymaps(userdef);
  userdef_free_keyconfig_prefs(userdef);
  userdef_free_user_menus(userdef);
  userdef_free_addons(userdef);

  if (clear_fonts) {
    for (uiFont &font : userdef->uifonts) {
      BLDF_unload_id(font.blf_id);
    }
    BLDF_default_set(-1);
  }

  userdef->autoexec_paths.free_no_destruct();
  userdef->script_directories.free_no_destruct();

  for (bUserAssetLibrary &library_ref : userdef->asset_libraries.items_mutable()) {
    BLK_preferences_asset_library_remove(userdef, &library_ref);
  }

  for (bUserExtensionRepo &repo_ref : userdef->extension_repos.items_mutable()) {
    MEM_SAFE_DELETE(repo_ref.access_token);
    MEM_delete(&repo_ref);
  }
  userdef->extension_repos.clear_no_delete();

  for (bUserAssetShelfSettings &settings : userdef->asset_shelves_settings.items_mutable()) {
    BLK_asset_catalog_path_list_free(settings.enabled_catalog_paths);
    MEM_delete(&settings);
  }
  userdef->asset_shelves_settings.clear_no_delete();

  userdef->uistyles.free_no_destruct();
  userdef->uifonts.free_no_destruct();
  userdef->themes.free_no_destruct();

#undef U
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Blinder Preferences (Application Templates)
 * \{ */

void BLK_blender_userdef_app_template_data_swap(UserDef *userdef_a, UserDef *userdef_b)
{
  /* TODO:
   * - various minor settings (add as needed).
   */

#define VALUE_SWAP(id) \
  { \
    std::swap(userdef_a->id, userdef_b->id); \
  }

#define DATA_SWAP(id) \
  { \
    UserDef userdef_tmp; \
    memcpy(&(userdef_tmp.id), &(userdef_a->id), sizeof(userdef_tmp.id)); \
    memcpy(&(userdef_a->id), &(userdef_b->id), sizeof(userdef_tmp.id)); \
    memcpy(&(userdef_b->id), &(userdef_tmp.id), sizeof(userdef_tmp.id)); \
  } \
  ((void)0)

#define FLAG_SWAP(id, ty, flags) \
  { \
    CHECK_TYPE(&(userdef_a->id), ty *); \
    const ty f = flags; \
    const ty a = userdef_a->id; \
    const ty b = userdef_b->id; \
    userdef_a->id = (userdef_a->id & ~f) | (b & f); \
    userdef_b->id = (userdef_b->id & ~f) | (a & f); \
  } \
  ((void)0)

  VALUE_SWAP(uistyles);
  VALUE_SWAP(uifonts);
  VALUE_SWAP(themes);
  VALUE_SWAP(addons);
  VALUE_SWAP(user_keymaps);
  VALUE_SWAP(user_keyconfig_prefs);

  DATA_SWAP(font_path_ui);
  DATA_SWAP(font_path_ui_mono);
  DATA_SWAP(keyconfigstr);

  DATA_SWAP(gizmo_flag);
  DATA_SWAP(app_flag);

  /* We could add others. */
  FLAG_SWAP(uiflag,
            eUserpref_UI_Flag,
            USER_SAVE_PROMPT | USER_SPLASH_DISABLE | USER_SHOW_GIZMO_NAVIGATE);

  DATA_SWAP(ui_scale);

#undef VALUE_SWAP
#undef DATA_SWAP
#undef FLAG_SWAP
}

void BLK_blender_userdef_app_template_data_set(UserDef *userdef)
{
  BLK_blender_userdef_app_template_data_swap(&U, userdef);
  BLK_blender_userdef_data_free(userdef, true);
}

void BLK_blender_userdef_app_template_data_set_and_free(UserDef *userdef)
{
  BLK_blender_userdef_app_template_data_set(userdef);
  MEM_delete(userdef);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Blinder's AtExit
 *
 * \note Don't use MEM_new_uninitialized so functions can be registered at any time.
 * \{ */

static struct AtExitData {
  AtExitData *next;

  void (*func)(void *user_data);
  void *user_data;
} *g_atexit = nullptr;

void BLK_blender_atexit_register(void (*func)(void *user_data), void *user_data)
{
  AtExitData *ae = static_cast<AtExitData *>(malloc(sizeof(*ae)));
  ae->next = g_atexit;
  ae->func = func;
  ae->user_data = user_data;
  g_atexit = ae;
}

void BLK_blender_atexit_unregister(void (*func)(void *user_data), const void *user_data)
{
  AtExitData *ae = g_atexit;
  AtExitData **ae_p = &g_atexit;

  while (ae) {
    if ((ae->func == func) && (ae->user_data == user_data)) {
      *ae_p = ae->next;
      free(ae);
      return;
    }
    ae_p = &ae->next;
    ae = ae->next;
  }
}

void BLK_blender_atexit()
{
  AtExitData *ae = g_atexit, *ae_next;
  while (ae) {
    ae_next = ae->next;

    ae->func(ae->user_data);

    free(ae);
    ae = ae_next;
  }
  g_atexit = nullptr;
}

/** \} */

}  // namespace blinder
