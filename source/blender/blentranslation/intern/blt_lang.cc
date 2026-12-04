/* SPDX-FileCopyrightText: 2008 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup blt
 *
 * Main internationalization functions to set the locale and query available languages.
 */

#include <cstdlib>
#include <cstring>
#include <string>

#ifndef _WIN32
#  include <clocale>
#endif

#include "BLR_types.hh"

#include "BLDT_lang.hh" /* own include */
#include "BLDT_translation.hh"

#include "BLD_path_utils.hh"
#include "BLD_string.hh"
#include "BLD_utildefines.hh"

#include "BLK_appdir.hh"

#include "BLD_userdef_types.h"

#include "MEM_guardedalloc.h"

#include "CLG_log.h"

#ifdef WITH_INTERNATIONAL
#  include "BLD_fileops.hh"
#  include "BLD_linklist.hh"
#  include "messages.hh"
#endif

namespace blinder {

static CLG_LogRef LOG = {"translation"};

#ifdef WITH_INTERNATIONAL

/* Locale options. */
static const char **locales = nullptr;
static int num_locales = 0;
static EnumPropertyItem *locales_menu = nullptr;
static int num_locales_menu = 0;

static void free_locales()
{
  if (locales_menu) {
    int idx = num_locales_menu - 1; /* Last item does not need to be freed! */
    while (idx--) {
      MEM_delete(locales_menu[idx].identifier); /* Also frees locales's relevant value! */
      MEM_delete(locales_menu[idx].name);
      MEM_delete(locales_menu[idx].description);
    }
  }
  MEM_SAFE_DELETE(locales_menu);
  /* Allocated strings in #locales are shared with #locales_menu[idx].identifier, which are already
   * freed above, or are static strings. */
  MEM_SAFE_DELETE(locales);
  num_locales = num_locales_menu = 0;
}

static void fill_locales()
{
  std::optional<std::string> languages_path = BLK_appdir_folder_id(BLENDER_DATAFILES, "locale");
  if (!languages_path.has_value()) {
    CLOG_WARN(&LOG, "'locale' data path for translations not found");
    return;
  }

  free_locales();

  char languages[FILE_MAX];
  BLD_path_join(languages, FILE_MAX, languages_path->c_str(), "languages");

  LinkNode *lines = BLD_file_read_as_lines(languages);
  LinkNode *line = lines;
  int idx = 0;

  /* This whole "parsing" code is a bit weak, in that it expects strictly formatted input file...
   * Should not be a problem, though, as this file is script-generated! */

  /* First loop to find highest locale ID */
  while (line) {
    int t;
    char *str = (char *)line->link;
    if (ELEM(str[0], '#', '\0')) {
      line = line->next;
      continue; /* Comment or void... */
    }
    t = atoi(str);
    if (t >= num_locales) {
      num_locales = t + 1;
    }
    num_locales_menu++;
    line = line->next;
  }
  num_locales_menu++; /* The "closing" void item... */

  /* And now, build locales and locale_menu! */
  locales_menu = MEM_new_array_zeroed<EnumPropertyItem>(num_locales_menu, __func__);
  line = lines;
  /* Do not allocate locales with zero-sized mem,
   * as LOCALE macro uses nullptr locales as invalid marker! */
  if (num_locales > 0) {
    locales = MEM_new_array_zeroed<const char *>(num_locales, __func__);
    while (line) {
      const char *loc, *desc, *sep1, *sep2, *sep3;

      char *str = (char *)line->link;
      if (ELEM(str[0], '#', '\0')) {
        line = line->next;
        continue;
      }

      const int id = atoi(str);
      sep1 = strchr(str, ':');
      if (sep1) {
        sep1++;
        sep2 = strchr(sep1, ':');
        if (sep2) {
          locales_menu[idx].value = id;
          locales_menu[idx].icon = 0;
          locales_menu[idx].name = BLD_strdupn(sep1, sep2 - sep1);

          sep2++;
          sep3 = strchr(sep2, ':');

          if (sep3) {
            locales_menu[idx].identifier = loc = BLD_strdupn(sep2, sep3 - sep2);

            sep3++;
            desc = BLD_sprintfN("Locale code: %s. Translation progress: %s", loc, sep3);
          }
          else {
            locales_menu[idx].identifier = loc = BLD_strdup(sep2);
            desc = BLD_strdup(sep2);
          }

          if (id == 0) {
            /* The DEFAULT/Automatic item... */
            if (loc[0] != '\0') {
              MEM_delete(desc); /* Not used here. */
              locales[id] = "";
              /* Keep this tip in sync with the one in rna_userdef
               * (rna_enum_language_default_items). */
              locales_menu[idx].description = BLD_strdup(
                  "Automatically choose the system-defined language if available, or fall-back to "
                  "English (US)");
            }
            /* Menu "label", not to be stored in locales!
             * NOTE: Not used since Blender 4.5. */
            else {
              locales_menu[idx].description = desc;
            }
          }
          else {
            locales[id] = loc;
            locales_menu[idx].description = desc;
          }
          idx++;
        }
      }

      line = line->next;
    }
  }

  /* Add closing item to menu! */
  locales_menu[idx].identifier = nullptr;
  locales_menu[idx].value = locales_menu[idx].icon = 0;
  locales_menu[idx].name = locales_menu[idx].description = "";

  BLD_file_free_lines(lines);
}
#endif /* WITH_INTERNATIONAL */

const EnumPropertyItem *BLDT_lang_RNA_enum_properties()
{
#ifdef WITH_INTERNATIONAL
  return locales_menu;
#else
  return nullptr;
#endif
}

void BLDT_lang_init()
{
/* Make sure LANG is correct and wouldn't cause #std::runtime_error. */
#ifndef _WIN32
  /* TODO(sergey): This code only ensures LANG is set properly, so later when
   * Cycles will try to use file system API from boost there will be no runtime
   * exception generated by #std::locale() which _requires_ having proper LANG
   * set in the environment.
   *
   * Ideally we also need to ensure LC_ALL, LC_MESSAGES and others are also
   * set to a proper value, but currently it's not a huge deal and doesn't
   * cause any headache.
   *
   * Would also be good to find nicer way to check if LANG is correct.
   */
  const char *lang = BLD_getenv("LANG");
  if (lang != nullptr) {
    char *old_locale = setlocale(LC_ALL, nullptr);
    /* Make a copy so subsequent #setlocale() doesn't interfere. */
    old_locale = BLD_strdup(old_locale);
    if (setlocale(LC_ALL, lang) == nullptr) {
      setenv("LANG", "C", 1);
      CLOG_WARN(&LOG, "Falling back to standard locale (\"C\")");
    }
    setlocale(LC_ALL, old_locale);
    MEM_delete(old_locale);
  }
#endif

#ifdef WITH_INTERNATIONAL
  fill_locales();
#endif
}

void BLDT_lang_free()
{
#ifdef WITH_INTERNATIONAL
  locale::free();
  free_locales();
#endif
}

#ifdef WITH_INTERNATIONAL
static uint lang_from_userdef()
{
  const uint language = uint(U.language);
  if ((language >= ULANGUAGE_AUTO) && (language < num_locales)) {
    return language;
  }
  return uint(ULANGUAGE_ENGLISH);
}
#endif

#ifdef WITH_INTERNATIONAL
#  define ULANGUAGE lang_from_userdef()
#  define LOCALE(_id) (locales ? locales[(_id)] : "")
#endif

void BLDT_lang_set(const char *str)
{
#ifdef WITH_INTERNATIONAL
  int ulang = ULANGUAGE;
  std::string locale_name = str ? str : LOCALE(ulang);

  /* #locale assumes UTF8, no need to put it in the name. */
  const std::optional<std::string> messagepath = BLK_appdir_folder_id(BLENDER_DATAFILES, "locale");
  locale::init(locale_name, {TEXT_DOMAIN_NAME}, {messagepath.value_or("")});

#else
  (void)str;
#endif
}

const char *BLDT_lang_get()
{
#ifdef WITH_INTERNATIONAL
  if (BLDT_translate()) {
    const char *locale = LOCALE(ULANGUAGE);
    if (locale[0] == '\0') {
      /* Default locale, we have to find which one we are actually using! */
      locale = locale::full_name();
    }
    return locale;
  }
  return "en_US"; /* Kind of default locale in Blender when no translation enabled. */
#else
  return "";
#endif
}

#undef LOCALE
#undef ULANGUAGE

void BLDT_lang_locale_explode(const char *locale,
                             char **language,
                             char **country,
                             char **variant,
                             char **language_country,
                             char **language_variant)
{
  const char *m1, *m2;
  char *_t = nullptr;

  m1 = strchr(locale, '_');
  m2 = strchr(locale, '@');

  if (language || language_variant) {
    if (m1 || m2) {
      _t = m1 ? BLD_strdupn(locale, m1 - locale) : BLD_strdupn(locale, m2 - locale);
      if (language) {
        *language = _t;
      }
    }
    else if (language) {
      *language = BLD_strdup(locale);
    }
  }
  if (country) {
    if (m1) {
      *country = m2 ? BLD_strdupn(m1 + 1, m2 - (m1 + 1)) : BLD_strdup(m1 + 1);
    }
    else {
      *country = nullptr;
    }
  }
  if (variant) {
    if (m2) {
      *variant = BLD_strdup(m2 + 1);
    }
    else {
      *variant = nullptr;
    }
  }
  if (language_country) {
    if (m1) {
      *language_country = m2 ? BLD_strdupn(locale, m2 - locale) : BLD_strdup(locale);
    }
    else {
      *language_country = nullptr;
    }
  }
  if (language_variant) {
    if (m2) {
      *language_variant = m1 ? BLD_strdupcat(_t, m2) : BLD_strdup(locale);
    }
    else {
      *language_variant = nullptr;
    }
  }
  if (_t && !language) {
    MEM_delete(_t);
  }
}

}  // namespace blinder
