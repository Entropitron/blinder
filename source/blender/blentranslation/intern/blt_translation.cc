/* SPDX-FileCopyrightText: 2011 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup blt
 *
 * Manages translation files and provides translation functions.
 * (which are optional and can be disabled as a preference).
 */

#include <cstdlib>
#include <cstring>
#include <optional>

#include "BLDT_translation.hh"

#include "BLD_userdef_types.h" /* For user settings. */

#ifdef WITH_PYTHON
#  include "BPY_extern.hh"
#endif


namespace blinder {

bool BLDT_is_default_context(const StringRef msgctxt)
{
  /* We use the "short" test, a more complete one could be:
   * return (!msgctxt || !msgctxt[0] || STREQ(msgctxt, BLDT_I18NCONTEXT_DEFAULT_BPYRNA))
   */
  /* NOTE: trying without the void string check for now, it *should* not be necessary... */
  return (msgctxt.is_empty() || msgctxt[0] == BLDT_I18NCONTEXT_DEFAULT_BPYRNA[0]);
}

static std::optional<StringRefNull> pgettext(StringRef msgctxt, const StringRef msgid)
{
  UNUSED_VARS(msgctxt, msgid);
  return std::nullopt;
}

const char *BLDT_pgettext(const char *msgctxt, const char *msgid)
{
  const std::optional<StringRefNull> translation = pgettext(msgctxt, msgid);
  if (!translation) {
    return msgid;
  }
  return translation->c_str();
}

StringRef BLDT_pgettext(StringRef msgctxt, StringRef msgid)
{
  const std::optional<StringRefNull> translation = pgettext(msgctxt, msgid);
  if (!translation) {
    return msgid;
  }
  return *translation;
}

bool BLDT_translate()
{
  return false;
}

bool BLDT_translate_iface()
{
  return false;
}

bool BLDT_translate_tooltips()
{
  return false;
}

bool BLDT_translate_reports()
{
  return false;
}

bool BLDT_translate_new_dataname()
{
  return false;
}

template<typename StringT> StringT translate_do(StringT msgctxt, StringT msgid)
{
  (void)msgctxt;
  return msgid;
}

const char *BLDT_translate_do(const char *msgctxt, const char *msgid)
{
  return translate_do(msgctxt, msgid);
}

StringRef BLDT_translate_do(StringRef msgctxt, StringRef msgid)
{
  return translate_do(msgctxt, msgid);
}

template<typename StringT> StringT translate_do_iface(StringT msgctxt, StringT msgid)
{
  (void)msgctxt;
  return msgid;
}

const char *BLDT_translate_do_iface(const char *msgctxt, const char *msgid)
{
  return translate_do_iface(msgctxt, msgid);
}

StringRef BLDT_translate_do_iface(StringRef msgctxt, StringRef msgid)
{
  return translate_do_iface(msgctxt, msgid);
}

template<typename StringT> StringT translate_do_tooltip(StringT msgctxt, StringT msgid)
{
  (void)msgctxt;
  return msgid;
}

const char *BLDT_translate_do_tooltip(const char *msgctxt, const char *msgid)
{
  return translate_do_tooltip(msgctxt, msgid);
}

StringRef BLDT_translate_do_tooltip(StringRef msgctxt, StringRef msgid)
{
  return translate_do_tooltip(msgctxt, msgid);
}

template<typename StringT> StringT translate_do_report(StringT msgctxt, StringT msgid)
{
  (void)msgctxt;
  return msgid;
}

const char *BLDT_translate_do_report(const char *msgctxt, const char *msgid)
{
  return translate_do_report(msgctxt, msgid);
}

StringRef BLDT_translate_do_report(StringRef msgctxt, StringRef msgid)
{
  return translate_do_report(msgctxt, msgid);
}

template<typename StringT> StringT translate_do_new_dataname(StringT msgctxt, StringT msgid)
{
  (void)msgctxt;
  return msgid;
}

const char *BLDT_translate_do_new_dataname(const char *msgctxt, const char *msgid)
{
  return translate_do_new_dataname(msgctxt, msgid);
}

StringRef BLDT_translate_do_new_dataname(StringRef msgctxt, StringRef msgid)
{
  return translate_do_new_dataname(msgctxt, msgid);
}

}  // namespace blinder
