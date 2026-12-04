/* SPDX-FileCopyrightText: 2011 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup blt
 */

#pragma once

#include "BLD_string_ref.hh"

#define TEXT_DOMAIN_NAME "blender"

namespace blinder {

bool BLDT_is_default_context(StringRef msgctxt);
const char *BLDT_pgettext(const char *msgctxt, const char *msgid);
StringRef BLDT_pgettext(StringRef msgctxt, StringRef msgid);

/* Translation */
/* - iface includes buttons in the user interface: short labels displayed in windows, panels,
 * menus.
 * - tooltips only include the popup tooltips when hovering a button.
 * - report is for longer, additional information displayed in the UI, such as error messages.
 * - new_dataname is the actual user-created data such as objects, meshes, etc. */
bool BLDT_translate();
bool BLDT_translate_iface();
bool BLDT_translate_tooltips();
bool BLDT_translate_reports();
bool BLDT_translate_new_dataname();
const char *BLDT_translate_do(const char *msgctxt, const char *msgid);
StringRef BLDT_translate_do(StringRef msgctxt, StringRef msgid);
const char *BLDT_translate_do_iface(const char *msgctxt, const char *msgid);
StringRef BLDT_translate_do_iface(StringRef msgctxt, StringRef msgid);
const char *BLDT_translate_do_tooltip(const char *msgctxt, const char *msgid);
StringRef BLDT_translate_do_tooltip(StringRef msgctxt, StringRef msgid);
const char *BLDT_translate_do_report(const char *msgctxt, const char *msgid);
StringRef BLDT_translate_do_report(StringRef msgctxt, StringRef msgid);
const char *BLDT_translate_do_new_dataname(const char *msgctxt, const char *msgid);
StringRef BLDT_translate_do_new_dataname(StringRef msgctxt, StringRef msgid);

/* The "translation-marker" macro. */
#define N_(msgid) msgid
#define CTX_N_(context, msgid) msgid

/* These macros should be used everywhere in UI code. */
// #define _(msgid) BLDT_gettext(msgid)
#define IFACE_(msgid) BLDT_translate_do_iface(NULL, msgid)
#define TIP_(msgid) BLDT_translate_do_tooltip(NULL, msgid)
#define RPT_(msgid) BLDT_translate_do_report(NULL, msgid)
#define DATA_(msgid) BLDT_translate_do_new_dataname(NULL, msgid)
#define CTX_IFACE_(context, msgid) BLDT_translate_do_iface(context, msgid)
#define CTX_TIP_(context, msgid) BLDT_translate_do_tooltip(context, msgid)
#define CTX_RPT_(context, msgid) BLDT_translate_do_report(context, msgid)
#define CTX_DATA_(context, msgid) BLDT_translate_do_new_dataname(context, msgid)

/* Helper macro, when we want to define a same msgid for multiple msgctxt...
 * Does nothing in C, but is "parsed" by our i18n py tools.
 * XXX Currently limited to at most 16 contexts at once
 *     (but you can call it several times with the same msgid, should you need more contexts!).
 */
#define BLDT_I18N_MSGID_MULTI_CTXT(msgid, ...)

/******************************************************************************
 * All i18n contexts must be defined here.
 * This is a nice way to be sure not to use a context twice for different
 * things, and limit the number of existing contexts!
 * WARNING! Contexts should not be longer than BLK_ST_MAXNAME - 1!
 */

/* Default, void context.
 * WARNING! The "" context is not the same as no (NULL) context at mo/boost::locale level!
 * NOTE: We translate BLDT_I18NCONTEXT_DEFAULT as BLDT_I18NCONTEXT_DEFAULT_BPY in Python,
 *       as we can't use "natural" None value in rna string properties... :/
 *       The void string "" is also interpreted as BLDT_I18NCONTEXT_DEFAULT.
 *       For performance reason, we only use the first char to detect this context,
 *       so other contexts should never start with the same char!
 */
#define BLDT_I18NCONTEXT_DEFAULT NULL
#define BLDT_I18NCONTEXT_DEFAULT_BPYRNA "*"

/* Default context for operator names/labels. */
#define BLDT_I18NCONTEXT_OPERATOR_DEFAULT "Operator"

/* Context for events/keymaps (necessary, since those often use one or two letters,
 * easy to get collisions with other areas...). */
#define BLDT_I18NCONTEXT_UI_EVENTS "UI_Events_KeyMaps"

/* Mark the msgid applies to several elements
 * (needed in some cases, as English adjectives have no plural mark :( ). */
#define BLDT_I18NCONTEXT_PLURAL "Plural"

/* Some words can be either countable or uncountable in English, but translate to different words
 * in other languages. An example is "Amount", which can refer to "a number of things", countable,
 * or "a quantity or volume", uncountable. */
#define BLDT_I18NCONTEXT_COUNTABLE "Countable"

/* Special cases when translation cannot be avoided, for example in an interface where some props
 * are built-in (translatable) and others are user-defined (non-translatable), but we don't know
 * which ones in advance.
 * It allows specifying explicitly that translation should not occur for user data when building
 * the UI. */
#define BLDT_I18NCONTEXT_NO_TRANSLATION "Do not translate"

/* ID-types contexts. */
/* WARNING! Keep it in sync with ID-types in `blenkernel/intern/idtype.cc`. */
#define BLDT_I18NCONTEXT_ID_ACTION "Action"
#define BLDT_I18NCONTEXT_ID_ANIMATION "Animation"
#define BLDT_I18NCONTEXT_ID_ARMATURE "Armature"
#define BLDT_I18NCONTEXT_ID_BRUSH "Brush"
#define BLDT_I18NCONTEXT_ID_CACHEFILE "CacheFile"
#define BLDT_I18NCONTEXT_ID_CAMERA "Camera"
#define BLDT_I18NCONTEXT_ID_COLLECTION "Collection"
#define BLDT_I18NCONTEXT_ID_CURVES "Curves"
#define BLDT_I18NCONTEXT_ID_CURVE_LEGACY "Curve"
#define BLDT_I18NCONTEXT_ID_FREESTYLELINESTYLE "FreestyleLineStyle"
#define BLDT_I18NCONTEXT_ID_GPENCIL "GPencil"
#define BLDT_I18NCONTEXT_ID_ID "ID"
#define BLDT_I18NCONTEXT_ID_IMAGE "Image"
// #define BLDT_I18NCONTEXT_ID_IPO "Ipo" /* DEPRECATED */
#define BLDT_I18NCONTEXT_ID_LATTICE "Lattice"
#define BLDT_I18NCONTEXT_ID_LIBRARY "Library"
#define BLDT_I18NCONTEXT_ID_LIGHT "Light"
#define BLDT_I18NCONTEXT_ID_LIGHTPROBE "LightProbe"
#define BLDT_I18NCONTEXT_ID_MASK "Mask"
#define BLDT_I18NCONTEXT_ID_MATERIAL "Material"
#define BLDT_I18NCONTEXT_ID_MESH "Mesh"
#define BLDT_I18NCONTEXT_ID_METABALL "Metaball"
#define BLDT_I18NCONTEXT_ID_MOVIECLIP "MovieClip"
#define BLDT_I18NCONTEXT_ID_NODETREE "NodeTree"
#define BLDT_I18NCONTEXT_ID_OBJECT "Object"
#define BLDT_I18NCONTEXT_ID_PAINTCURVE "PaintCurve"
#define BLDT_I18NCONTEXT_ID_PALETTE "Palette"
#define BLDT_I18NCONTEXT_ID_PARTICLESETTINGS "ParticleSettings"
#define BLDT_I18NCONTEXT_ID_POINTCLOUD "PointCloud"
#define BLDT_I18NCONTEXT_ID_SCENE "Scene"
#define BLDT_I18NCONTEXT_ID_SCREEN "Screen"
#define BLDT_I18NCONTEXT_ID_SEQUENCE "Sequence"
#define BLDT_I18NCONTEXT_ID_SHAPEKEY "Key"
#define BLDT_I18NCONTEXT_ID_SIMULATION "Simulation"
#define BLDT_I18NCONTEXT_ID_SOUND "Sound"
#define BLDT_I18NCONTEXT_ID_SPEAKER "Speaker"
#define BLDT_I18NCONTEXT_ID_TEXT "Text"
#define BLDT_I18NCONTEXT_ID_TEXTURE "Texture"
#define BLDT_I18NCONTEXT_ID_VFONT "VFont"
#define BLDT_I18NCONTEXT_ID_VOLUME "Volume"
#define BLDT_I18NCONTEXT_ID_WINDOWMANAGER "WindowManager"
#define BLDT_I18NCONTEXT_ID_WORKSPACE "WorkSpace"
#define BLDT_I18NCONTEXT_ID_WORLD "World"

/* Editors-types contexts. */
#define BLDT_I18NCONTEXT_EDITOR_FILEBROWSER "File browser"
#define BLDT_I18NCONTEXT_EDITOR_PREFERENCES "Preferences"
#define BLDT_I18NCONTEXT_EDITOR_PYTHON_CONSOLE "Python console"
#define BLDT_I18NCONTEXT_EDITOR_VIEW3D "View3D"

/* Generic contexts. */
#define BLDT_I18NCONTEXT_AMOUNT "Amount"
#define BLDT_I18NCONTEXT_COLOR "Color"
#define BLDT_I18NCONTEXT_COLOR_MANAGEMENT "Color Management"
#define BLDT_I18NCONTEXT_CONSTRAINT "Constraint"
#define BLDT_I18NCONTEXT_MODIFIER "Modifier"
#define BLDT_I18NCONTEXT_NAVIGATION "Navigation"
#define BLDT_I18NCONTEXT_RENDER_LAYER "Render Layer"
#define BLDT_I18NCONTEXT_TIME "Time"
#define BLDT_I18NCONTEXT_UNIT "Unit"

/* Helper for blinder.app.i18n object... */
struct BLDT_i18n_contexts_descriptor {
  const char *c_id;
  const char *py_id;
  const char *value;
};

#define BLDT_I18NCONTEXTS_ITEM(ctxt_id, py_id) {#ctxt_id, py_id, ctxt_id}

#define BLDT_I18NCONTEXTS_DESC \
  { \
    BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_DEFAULT, "default_real"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_DEFAULT_BPYRNA, "default"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_OPERATOR_DEFAULT, "operator_default"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_UI_EVENTS, "ui_events_keymaps"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_PLURAL, "plural"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_COUNTABLE, "countable"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_ACTION, "id_action"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_ARMATURE, "id_armature"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_NO_TRANSLATION, "no_translation"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_BRUSH, "id_brush"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_CACHEFILE, "id_cachefile"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_CAMERA, "id_camera"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_COLLECTION, "id_collection"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_CURVES, "id_curves"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_CURVE_LEGACY, "id_curve"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_FREESTYLELINESTYLE, "id_fs_linestyle"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_GPENCIL, "id_gpencil"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_ID, "id_id"), \
        BLDT_I18NCONTEXTS_ITEM( \
            BLDT_I18NCONTEXT_ID_IMAGE, \
            "id_image"), /* BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_IPO, "id_ipo"), */ \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_LATTICE, "id_lattice"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_LIBRARY, "id_library"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_LIGHT, "id_light"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_LIGHTPROBE, "id_lightprobe"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_MASK, "id_mask"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_MATERIAL, "id_material"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_MESH, "id_mesh"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_METABALL, "id_metaball"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_MOVIECLIP, "id_movieclip"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_NODETREE, "id_nodetree"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_OBJECT, "id_object"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_PAINTCURVE, "id_paintcurve"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_PALETTE, "id_palette"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_PARTICLESETTINGS, "id_particlesettings"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_POINTCLOUD, "id_pointcloud"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_SCENE, "id_scene"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_SCREEN, "id_screen"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_SEQUENCE, "id_sequence"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_SHAPEKEY, "id_shapekey"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_SIMULATION, "id_simulation"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_SOUND, "id_sound"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_SPEAKER, "id_speaker"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_TEXT, "id_text"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_TEXTURE, "id_texture"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_VFONT, "id_vfont"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_VOLUME, "id_volume"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_WINDOWMANAGER, "id_windowmanager"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_WORKSPACE, "id_workspace"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_ID_WORLD, "id_world"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_EDITOR_FILEBROWSER, "editor_filebrowser"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_EDITOR_PYTHON_CONSOLE, "editor_python_console"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_EDITOR_PREFERENCES, "editor_preferences"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_EDITOR_VIEW3D, "editor_view3d"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_AMOUNT, "amount"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_COLOR, "color"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_COLOR_MANAGEMENT, "color_management"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_CONSTRAINT, "constraint"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_MODIFIER, "modifier"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_NAVIGATION, "navigation"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_RENDER_LAYER, "render_layer"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_TIME, "time"), \
        BLDT_I18NCONTEXTS_ITEM(BLDT_I18NCONTEXT_UNIT, "unit"), \
    { \
      NULL, NULL, NULL \
    } \
  }

}  // namespace blinder
