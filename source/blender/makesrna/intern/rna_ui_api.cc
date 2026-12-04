/* SPDX-FileCopyrightText: 2009 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "BLD_screen_types.h"

#include "UI_interface.hh"
#include "UI_interface_c.hh"
#include "UI_interface_layout.hh"
#include "UI_resources.hh"

#include "rna_internal.hh"

#define DEF_ICON(name) {ICON_##name, (#name), 0, (#name), ""},
#define DEF_ICON_VECTOR(name) {ICON_##name, (#name), 0, (#name), ""},
#define DEF_ICON_COLOR(name) {ICON_##name, (#name), 0, (#name), ""},
#define DEF_ICON_BLANK(name)

namespace blinder {

const EnumPropertyItem rna_enum_icon_items[] = {
#include "UI_icons.hh"

    {0, nullptr, 0, nullptr, nullptr},
};

static const EnumPropertyItem popup_draw_direction_items[] = {
    {int(ui::PopupAttachDirection::Vertical),
     "VERTICAL",
     0,
     "Vertical",
     "Draw popup panel above or below the button"},
    {int(ui::PopupAttachDirection::Horizontal),
     "HORIZONTAL",
     0,
     "Horizontal",
     "Draw popup panel to the side of the button"},
    {0, nullptr, 0, nullptr, nullptr},
};

static const EnumPropertyItem recent_files_filter_items[] = {
    {int(ui::RecentFilesFilter::All), "ALL", 0, "All", "All recent files"},
    {int(ui::RecentFilesFilter::Project),
     "PROJECT",
     0,
     "Project",
     "Recent files in the active project"},
    {int(ui::RecentFilesFilter::Other),
     "OTHER",
     0,
     "Other",
     "Recent files not in the active project"},
    {0, nullptr, 0, nullptr, nullptr},
};
}  // namespace blinder

enum class TextAlignAnchor : int {
  Left = 0,
  Right = 1,
};

#ifdef BLR_RUNTIME

#  include "BLDT_translation.hh"

#  include "BLD_asset_types.h"

#  include "BLK_report.hh"

#  include "ED_geometry.hh"
#  include "ED_node.hh"
#  include "ED_object.hh"

#  include "WM_api.hh"

namespace blinder {

using ui::Layout;

std::optional<StringRefNull> rna_translate_ui_text(
    const char *text, const char *text_ctxt, StructRNA *type, PropertyRNA *prop, bool translate)
{
  if (!text) {
    return std::nullopt;
  }
  /* Also return text if UI labels translation is disabled. */
  if (!text[0] || !translate || !BLDT_translate_iface()) {
    return text;
  }

  /* If a text_ctxt is specified, use it! */
  if (text_ctxt && text_ctxt[0]) {
    return BLDT_pgettext(text_ctxt, text);
  }

  /* Else, if an RNA type or property is specified, use its context. */
#  if 0
  /* XXX Disabled for now. Unfortunately, their is absolutely no way from py code to get the RNA
   *     struct corresponding to the 'data' (in functions like prop() & co),
   *     as this is pure runtime data. Hence, messages extraction script can't determine the
   *     correct context it should use for such 'text' messages...
   *     So for now, one have to explicitly specify the 'text_ctxt' when using prop() etc.
   *     functions, if default context is not suitable.
   */
  if (prop) {
    return BLDT_pgettext(BLR_property_translation_context(prop), text);
  }
#  else
  (void)prop;
#  endif
  if (type) {
    return BLDT_pgettext(BLR_struct_translation_context(type), text);
  }

  /* Else, default context! */
  return BLDT_pgettext(BLDT_I18NCONTEXT_DEFAULT, text);
}

static void rna_uiItemTextBox(Layout *layout,
                              bContext *C,
                              PointerRNA *ptr,
                              const char *propname,
                              const char *name,
                              const char *text_ctxt,
                              bool translate,
                              const int initial_visible_lines,
                              const char *placeholder)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.textbox(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }

  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, prop, translate);

  std::optional<StringRefNull> placeholder_opt = std::nullopt;
  if (placeholder) {
    placeholder_opt = rna_translate_ui_text(placeholder, text_ctxt, nullptr, prop, translate);
  }
  layout->textbox(C, ptr, propname, text, placeholder_opt, initial_visible_lines);
}

static void rna_uiItemTextBoxWithState(Layout *layout,
                                       PointerRNA *ptr,
                                       const char *propname,
                                       const char *name,
                                       const char *text_ctxt,
                                       bool translate,
                                       PointerRNA *state_ptr,
                                       const char *placeholder)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.textbox_with_state(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }

  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, prop, translate);

  std::optional<StringRefNull> placeholder_opt = std::nullopt;

  if (placeholder) {
    placeholder_opt = rna_translate_ui_text(placeholder, text_ctxt, nullptr, prop, translate);
  }

  layout->textbox_with_state(
      ptr, propname, state_ptr->data_as<TextboxState>(), text, placeholder_opt);
}

static void rna_uiItemR(Layout *layout,
                        PointerRNA *ptr,
                        const char *propname,
                        const char *name,
                        const char *text_ctxt,
                        bool translate,
                        int icon,
                        const char *placeholder,
                        bool expand,
                        bool slider,
                        int toggle,
                        bool icon_only,
                        bool event,
                        bool full_event,
                        bool emboss,
                        int index,
                        int icon_value,
                        bool invert_checkbox,
                        int align)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);
  ui::eUI_Item_Flag flag = UI_ITEM_NONE;

  if (!prop) {
    BLR_warning_bare(
        "UILayout.prop(): property not found: %s.%s", BLR_struct_identifier(ptr->type), propname);
    return;
  }

  if (icon_value && !icon) {
    icon = icon_value;
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, prop, translate);
  std::optional<StringRefNull> placeholder_str = rna_translate_ui_text(
      placeholder, text_ctxt, nullptr, prop, translate);

  if (slider) {
    flag |= ui::ITEM_R_SLIDER;
  }
  if (expand) {
    flag |= ui::ITEM_R_EXPAND;
  }

  if (toggle == 1) {
    flag |= ui::ITEM_R_TOGGLE;
  }
  else if (toggle == 0) {
    flag |= ui::ITEM_R_ICON_NEVER;
  }

  if (icon_only) {
    flag |= ui::ITEM_R_ICON_ONLY;
  }
  if (event) {
    flag |= ui::ITEM_R_EVENT;
  }
  if (full_event) {
    flag |= ui::ITEM_R_FULL_EVENT;
  }
  if (emboss == false) {
    flag |= ui::ITEM_R_NO_BG;
  }
  if (invert_checkbox) {
    flag |= ui::ITEM_R_CHECKBOX_INVERT;
  }
  if (align == int(TextAlignAnchor::Right)) {
    flag |= ui::ITEM_R_TEXT_RIGHT;
  }

  layout->prop(ptr, prop, index, 0, flag, text, icon, placeholder_str);
}

static void rna_uiItemR_with_popover(Layout *layout,
                                     PointerRNA *ptr,
                                     const char *propname,
                                     const char *name,
                                     const char *text_ctxt,
                                     bool translate,
                                     int icon,
                                     bool icon_only,
                                     const char *panel_type)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.prop_with_popover(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }
  if ((BLR_property_type(prop) != PROP_ENUM) &&
      !ELEM(BLR_property_subtype(prop), PROP_COLOR, PROP_COLOR_GAMMA))
  {
    BLR_warning_bare("UILayout.prop_with_popover(): property is not an enum or color: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }
  ui::eUI_Item_Flag flag = UI_ITEM_NONE;
  if (icon_only) {
    flag |= ui::ITEM_R_ICON_ONLY;
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, prop, translate);
  layout->prop_with_popover(ptr, prop, -1, 0, flag, text, icon, panel_type);
}

static void rna_uiItemR_with_menu(Layout *layout,
                                  PointerRNA *ptr,
                                  const char *propname,
                                  const char *name,
                                  const char *text_ctxt,
                                  bool translate,
                                  int icon,
                                  bool icon_only,
                                  const char *menu_type)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.prop_with_menu(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }
  if (BLR_property_type(prop) != PROP_ENUM) {
    BLR_warning_bare("UILayout.prop_with_menu(): property is not an enum: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }
  ui::eUI_Item_Flag flag = UI_ITEM_NONE;
  if (icon_only) {
    flag |= ui::ITEM_R_ICON_ONLY;
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, prop, translate);
  layout->prop_with_menu(ptr, prop, -1, 0, flag, text, icon, menu_type);
}

static void rna_uiItemMenuEnumR(Layout *layout,
                                PointerRNA *ptr,
                                const char *propname,
                                const char *name,
                                const char *text_ctxt,
                                bool translate,
                                int icon)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.prop_menu_enum(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, prop, translate);
  layout->prop_menu_enum(ptr, prop, text, icon);
}

static void rna_uiItemTabsEnumR(Layout *layout,
                                bContext *C,
                                PointerRNA *ptr,
                                const char *propname,
                                PointerRNA *ptr_highlight,
                                const char *propname_highlight,
                                bool icon_only,
                                int expand_as)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.prop_tabs_enum(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }
  if (BLR_property_type(prop) != PROP_ENUM) {
    BLR_warning_bare("UILayout.prop_tabs_enum(): property is not an enum: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }

  /* Get the highlight property used to gray out some of the tabs. */
  PropertyRNA *prop_highlight = nullptr;
  if (*ptr_highlight) {
    prop_highlight = BLR_struct_find_property(ptr_highlight, propname_highlight);
    if (!prop_highlight) {
      BLR_warning_bare("UILayout.prop_tabs_enum(): property not found: %s.%s",
                       BLR_struct_identifier(ptr_highlight->type),
                       propname_highlight);
      return;
    }
    if (BLR_property_type(prop_highlight) != PROP_BOOLEAN) {
      BLR_warning_bare("UILayout.prop_tabs_enum(): property is not a boolean: %s.%s",
                       BLR_struct_identifier(ptr_highlight->type),
                       propname_highlight);
      return;
    }
    if (!BLR_property_array_check(prop_highlight)) {
      BLR_warning_bare("UILayout.prop_tabs_enum(): property is not an array: %s.%s",
                       BLR_struct_identifier(ptr_highlight->type),
                       propname_highlight);
      return;
    }
  }

  layout->prop_tabs_enum(
      C, ptr, prop, ptr_highlight, prop_highlight, icon_only, ui::EnumTabExpand(expand_as));
}

static void rna_uiItemEnumR_string(Layout *layout,
                                   PointerRNA *ptr,
                                   const char *propname,
                                   const char *value,
                                   const char *name,
                                   const char *text_ctxt,
                                   bool translate,
                                   int icon)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.prop_enum(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, prop, translate);

  layout->prop_enum(ptr, prop, value, text, icon);
}

static void rna_uiItemsEnumR(Layout *layout, PointerRNA *ptr, const char *propname)
{
  layout->props_enum(ptr, propname);
}

static void rna_uiItemPointerR(Layout *layout,
                               PointerRNA *ptr,
                               const char *propname,
                               PointerRNA *searchptr,
                               const char *searchpropname,
                               const char *name,
                               const char *text_ctxt,
                               bool translate,
                               int icon,
                               const bool results_are_suggestions,
                               const char *item_searchpropname)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);
  if (!prop) {
    BLR_warning_bare("UILayout.prop_search(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }
  PropertyRNA *searchprop = BLR_struct_find_property(searchptr, searchpropname);
  if (!searchprop) {
    BLR_warning_bare("UILayout.prop_search(): property not found: %s.%s",
                     BLR_struct_identifier(searchptr->type),
                     searchpropname);
    return;
  }

  PropertyRNA *item_searchprop = nullptr;
  if (item_searchpropname && item_searchpropname[0]) {
    StructRNA *collection_item_type = BLR_property_pointer_type(searchptr, searchprop);
    item_searchprop = BLR_struct_type_find_property(collection_item_type, item_searchpropname);
    if (!item_searchprop) {
      BLR_warning_bare("UILayout.prop_search(): Collection items search property not found: %s.%s",
                       BLR_struct_identifier(collection_item_type),
                       item_searchpropname);
    }
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, prop, translate);

  layout->prop_search(
      ptr, prop, searchptr, searchprop, item_searchprop, text, icon, results_are_suggestions);
}

void rna_uiLayoutDecorator(Layout *layout, PointerRNA *ptr, const char *propname, int index)
{
  layout->decorator(ptr, propname, index);
}

static PointerRNA rna_uiItemO(Layout *layout,
                              const char *opname,
                              const char *name,
                              const char *text_ctxt,
                              bool translate,
                              int icon,
                              bool emboss,
                              bool depress,
                              int icon_value,
                              const float search_weight)
{
  wmOperatorType *ot;

  ot = WM_operatortype_find(opname, false); /* print error next */
  if (!ot || !ot->srna) {
    BLR_warning_bare(
        "UILayout.operator(): %s '%s'", ot ? "operator missing srna" : "unknown operator", opname);
    return {};
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, ot->srna, nullptr, translate);

  if (icon_value && !icon) {
    icon = icon_value;
  }
  ui::eUI_Item_Flag flag = UI_ITEM_NONE;
  if (emboss == false) {
    flag |= ui::ITEM_R_NO_BG;
  }
  if (depress) {
    flag |= ui::ITEM_O_DEPRESS;
  }

  const float prev_weight = layout->search_weight();
  layout->search_weight_set(search_weight);

  PointerRNA opptr = layout->op(ot, text, icon, layout->operator_context(), flag);

  layout->search_weight_set(prev_weight);
  return opptr;
}

static PointerRNA rna_uiItemOMenuHold(Layout *layout,
                                      const char *opname,
                                      const char *name,
                                      const char *text_ctxt,
                                      bool translate,
                                      int icon,
                                      bool emboss,
                                      bool depress,
                                      int icon_value,
                                      const char *menu)
{
  wmOperatorType *ot = WM_operatortype_find(opname, false); /* print error next */
  if (!ot || !ot->srna) {
    BLR_warning_bare("UILayout.operator_menu_hold(): %s '%s'",
                     ot ? "operator missing srna" : "unknown operator",
                     opname);
    return {};
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, ot->srna, nullptr, translate);
  if (icon_value && !icon) {
    icon = icon_value;
  }
  ui::eUI_Item_Flag flag = UI_ITEM_NONE;
  if (emboss == false) {
    flag |= ui::ITEM_R_NO_BG;
  }
  if (depress) {
    flag |= ui::ITEM_O_DEPRESS;
  }

  return layout->op_menu_hold(ot, text, icon, layout->operator_context(), flag, menu);
}

static void rna_uiItemsEnumO(Layout *layout,
                             const char *opname,
                             const char *propname,
                             const bool icon_only)
{
  ui::eUI_Item_Flag flag = icon_only ? ui::ITEM_R_ICON_ONLY : UI_ITEM_NONE;
  layout->op_enum(opname, propname, nullptr, layout->operator_context(), flag);
}

static PointerRNA rna_uiItemMenuEnumO(Layout *layout,
                                      bContext *C,
                                      const char *opname,
                                      const char *propname,
                                      const char *name,
                                      const char *text_ctxt,
                                      bool translate,
                                      int icon)
{
  wmOperatorType *ot = WM_operatortype_find(opname, false); /* print error next */

  if (!ot || !ot->srna) {
    BLR_warning_bare("UILayout.operator_menu_enum(): %s '%s'",
                     ot ? "operator missing srna" : "unknown operator",
                     opname);
    return {};
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, ot->srna, nullptr, translate);

  return layout->op_menu_enum(C, ot, propname, text, icon);
}

static void rna_uiItemL(Layout *layout,
                        const char *name,
                        const char *text_ctxt,
                        bool translate,
                        int icon,
                        int icon_value)
{
  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, nullptr, translate);

  if (icon_value && !icon) {
    icon = icon_value;
  }

  layout->label(text.value_or(""), icon);
}

static void rna_layout_label_multiline(Layout *layout,
                                       const char *name,
                                       const char *text_ctxt,
                                       bool translate,
                                       int icon,
                                       int icon_value,
                                       int alignment,
                                       int max_lines)
{
  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, nullptr, translate);
  if (icon_value && !icon) {
    icon = icon_value;
  }
  layout->label_multiline(text.value_or(""), icon, ui::FontStyleAlign(alignment), max_lines);
}

static void rna_layout_label_markdown(Layout *layout,
                                      const char *name,
                                      const char *text_ctxt,
                                      bool translate)
{
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, nullptr, translate);
  layout->label_markdown(text.value_or(""));
}

static void rna_layout_link(Layout *layout,
                            const char *url,
                            const char *name,
                            const char *text_ctxt,
                            bool translate,
                            int icon,
                            int icon_value)
{
  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, nullptr, translate);

  if (icon_value && !icon) {
    icon = icon_value;
  }

  layout->link(url, text.value_or(""), icon);
}

static void rna_uiItemM(Layout *layout,
                        const char *menuname,
                        const char *name,
                        const char *text_ctxt,
                        bool translate,
                        int icon,
                        int icon_value)
{
  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, nullptr, translate);

  if (icon_value && !icon) {
    icon = icon_value;
  }

  layout->menu(menuname, text, icon);
}

static void rna_uiItemM_contents(Layout *layout, const char *menuname)
{
  layout->menu_contents(menuname);
}

static void rna_uiItemPopoverPanel(Layout *layout,
                                   bContext *C,
                                   const char *panel_type,
                                   const char *name,
                                   const char *text_ctxt,
                                   bool translate,
                                   int icon,
                                   int icon_value,
                                   int direction = int(ui::PopupAttachDirection::Vertical))
{
  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, nullptr, translate);

  if (icon_value && !icon) {
    icon = icon_value;
  }

  layout->popover(C, panel_type, text, icon, ui::PopupAttachDirection(direction));
}

static void rna_uiItemPopoverPanelFromGroup(Layout *layout,
                                            bContext *C,
                                            int space_id,
                                            int region_id,
                                            const char *context,
                                            const char *category)
{
  layout->popover_group(C, space_id, region_id, context, category);
}

static void rna_uiItemProgress(Layout *layout,
                               const char *text,
                               const char *text_ctxt,
                               bool translate,
                               float factor,
                               int progress_type)
{
  if (translate && BLDT_translate_iface()) {
    text = BLDT_pgettext((text_ctxt && text_ctxt[0]) ? text_ctxt : BLDT_I18NCONTEXT_DEFAULT, text);
  }

  layout->progress_indicator(text, factor, ui::ButProgressType(progress_type));
}

static void rna_uiItemSeparator(Layout *layout, float factor, int type)
{
  layout->separator(factor, ui::LayoutSeparatorType(type));
}

static void rna_uiLayoutContextPointerSet(Layout *layout, const char *name, PointerRNA *ptr)
{
  layout->context_ptr_set(name, ptr);
}

static void rna_uiLayoutContextStringSet(Layout *layout, const char *name, const char *value)
{
  layout->context_string_set(name, value);
}

static void rna_uiLayoutSeparatorSpacer(Layout *layout)
{
  layout->separator_spacer();
}

static void rna_uiTemplateID(Layout *layout,
                             bContext *C,
                             PointerRNA *ptr,
                             const char *propname,
                             const char *newop,
                             const char *openop,
                             const char *unlinkop,
                             int filter,
                             const bool live_icon,
                             const char *name,
                             const char *text_ctxt,
                             bool translate)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.template_ID(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, prop, translate);

  template_id(layout, C, ptr, propname, newop, openop, unlinkop, filter, live_icon, text);
}

static void rna_ui_template_ID_session_uid(
    Layout *layout, bContext *C, PointerRNA *ptr, const char *propname, int idcode)
{
  template_ID_session_uid(*layout, C, ptr, propname, idcode);
}

static void rna_uiTemplateAnyID(Layout *layout,
                                PointerRNA *ptr,
                                const char *propname,
                                const char *proptypename,
                                const char *name,
                                const char *text_ctxt,
                                bool translate)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.template_any_ID(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, prop, translate);

  /* XXX This will search property again :( */
  template_any_id(layout, ptr, propname, proptypename, text);
}

static void rna_uiTemplateAction(Layout *layout,
                                 bContext *C,
                                 ID *id,
                                 const char *newop,
                                 const char *unlinkop,
                                 const char *name,
                                 const char *text_ctxt,
                                 const bool translate)
{
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, nullptr, translate);
  template_action(layout, C, id, newop, unlinkop, text);
}

static void rna_uiTemplateSearch(Layout *layout,
                                 const bContext *C,
                                 PointerRNA *ptr,
                                 const char *propname,
                                 PointerRNA *searchptr,
                                 const char *searchpropname,
                                 const char *newop,
                                 const char *unlinkop,
                                 const char *name,
                                 const char *text_ctxt,
                                 bool translate)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.template_search(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, prop, translate);

  template_search(layout, C, ptr, propname, searchptr, searchpropname, newop, unlinkop, text);
}

static void rna_uiTemplateSearchPreview(Layout *layout,
                                        bContext *C,
                                        PointerRNA *ptr,
                                        const char *propname,
                                        PointerRNA *searchptr,
                                        const char *searchpropname,
                                        const char *newop,
                                        const char *unlinkop,
                                        const char *name,
                                        const char *text_ctxt,
                                        bool translate,
                                        const int rows,
                                        const int cols)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.template_search_preview(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, prop, translate);

  template_search_preview(
      layout, C, ptr, propname, searchptr, searchpropname, newop, unlinkop, rows, cols, text);
}

static void rna_uiTemplateFilePath(Layout *layout,
                                   const bContext *C,
                                   PointerRNA *ptr,
                                   const char *propname,
                                   const char *pathselect_op,
                                   const char *filter_glob,
                                   const char *text,
                                   const char *text_ctxt,
                                   bool translate,
                                   const char *placeholder,
                                   const bool split_name)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.template_filepath(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text_final = rna_translate_ui_text(
      text, text_ctxt, nullptr, prop, translate);
  std::optional<StringRefNull> placeholder_final = std::nullopt;
  if (placeholder) {
    placeholder_final = rna_translate_ui_text(placeholder, text_ctxt, nullptr, prop, translate);
  }

  template_filepath(layout,
                    C,
                    ptr,
                    propname,
                    pathselect_op,
                    filter_glob,
                    text_final,
                    placeholder_final,
                    split_name);
}

void rna_template_list(Layout *layout,
                       bContext *C,
                       const char *listtype_name,
                       const char *list_id,
                       PointerRNA *dataptr,
                       const char *propname,
                       PointerRNA *active_dataptr,
                       const char *active_propname,
                       const char *item_dyntip_propname,
                       const int rows,
                       const int maxrows,
                       const int layout_type,
                       const int /*columns*/,
                       const bool sort_reverse,
                       const bool sort_lock)
{
  ui::TemplateListFlags flags = ui::TEMPLATE_LIST_FLAG_NONE;
  if (sort_reverse) {
    flags |= ui::TEMPLATE_LIST_SORT_REVERSE;
  }
  if (sort_lock) {
    flags |= ui::TEMPLATE_LIST_SORT_LOCK;
  }

  ui::template_uilist(layout,
                      C,
                      listtype_name,
                      list_id,
                      dataptr,
                      propname,
                      active_dataptr,
                      active_propname,
                      item_dyntip_propname,
                      rows,
                      maxrows,
                      layout_type,
                      flags);
}

static void rna_template_cache_file(Layout *layout,
                                    bContext *C,
                                    PointerRNA *ptr,
                                    const char *propname)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.template_cache_file(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }

  ui::template_cache_file(layout, C, ptr, propname);
}

static void rna_template_cache_file_velocity(Layout *layout, PointerRNA *ptr, const char *propname)
{
  PointerRNA fileptr;
  if (!ui::template_cache_file_pointer(ptr, propname, &fileptr)) {
    return;
  }

  ui::template_cache_file_velocity(layout, &fileptr);
}

static void rna_template_cache_file_time_settings(Layout *layout,
                                                  PointerRNA *ptr,
                                                  const char *propname)
{
  PointerRNA fileptr;
  if (!ui::template_cache_file_pointer(ptr, propname, &fileptr)) {
    return;
  }

  ui::template_cache_file_time_settings(layout, &fileptr);
}

static void rna_template_uilist_flags(Layout *layout,
                                      bContext *C,
                                      PointerRNA *ptr,
                                      const char *propname)
{
  PointerRNA fileptr;
  if (!ui::template_cache_file_pointer(ptr, propname, &fileptr)) {
    return;
  }

  ui::template_uilist_flags(layout, C, &fileptr);
}

static void rna_uiTemplatePathBuilder(Layout *layout,
                                      PointerRNA *ptr,
                                      const char *propname,
                                      PointerRNA *root_ptr,
                                      const char *name,
                                      const char *text_ctxt,
                                      bool translate)
{
  PropertyRNA *prop = BLR_struct_find_property(ptr, propname);

  if (!prop) {
    BLR_warning_bare("UILayout.template_path_builder(): property not found: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return;
  }

  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, prop, translate);

  /* XXX This will search property again :( */
  ui::template_path_builder(layout, ptr, propname, root_ptr, text);
}

static void rna_template_event_from_keymap_item(
    Layout *layout, wmKeyMapItem *kmi, const char *name, const char *text_ctxt, bool translate)
{
  /* Get translated name (label). */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      name, text_ctxt, nullptr, nullptr, translate);
  ui::template_event_from_keymap_item(layout, text.value_or(""), kmi, true);
}

static Layout *rna_uiLayoutBox(Layout *layout)
{
  return &layout->box();
}

static Layout *rna_uiLayoutSplit(Layout *layout, float factor, bool align)
{
  return &layout->split(factor, align);
}

static Layout *rna_uiLayoutRowWithHeading(
    Layout *layout, bool align, const char *heading, const char *heading_ctxt, bool translate)
{
  /* Get translated heading. */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      heading, heading_ctxt, nullptr, nullptr, translate);
  return &layout->row(align, text.value_or(""));
}

static Layout *rna_uiLayoutColumnWithHeading(
    Layout *layout, bool align, const char *heading, const char *heading_ctxt, bool translate)
{
  /* Get translated heading. */
  std::optional<StringRefNull> text = rna_translate_ui_text(
      heading, heading_ctxt, nullptr, nullptr, translate);
  return &layout->column(align, text.value_or(""));
}

static Layout *rna_uiLayoutColumnFlow(Layout *layout, int number, bool align)
{
  return &layout->column_flow(number, align);
}

static Layout *rna_uiLayoutGridFlow(
    Layout *layout, bool row_major, int columns_len, bool even_columns, bool even_rows, bool align)
{
  return &layout->grid_flow(row_major, columns_len, even_columns, even_rows, align);
}

static Layout *rna_uiLayoutMenuPie(Layout *layout)
{
  return &layout->menu_pie();
}

void rna_uiLayoutPanelProp(Layout *layout,
                           bContext *C,
                           ReportList *reports,
                           PointerRNA *data,
                           const char *property,
                           Layout **r_layout_header,
                           Layout **r_layout_body)
{
  Panel *panel = layout->root_panel();
  if (panel == nullptr) {
    BLK_reportf(reports, RPT_ERROR, "Layout panels can not be used in this context");
    *r_layout_header = nullptr;
    *r_layout_body = nullptr;
    return;
  }

  ui::PanelLayout panel_layout = layout->panel_prop(C, data, property);
  *r_layout_header = panel_layout.header;
  *r_layout_body = panel_layout.body;
}

void rna_uiLayoutPanel(Layout *layout,
                       bContext *C,
                       ReportList *reports,
                       const char *idname,
                       const bool default_closed,
                       Layout **r_layout_header,
                       Layout **r_layout_body)
{
  Panel *panel = layout->root_panel();
  if (panel == nullptr) {
    BLK_reportf(reports, RPT_ERROR, "Layout panels can not be used in this context");
    *r_layout_header = nullptr;
    *r_layout_body = nullptr;
    return;
  }
  ui::PanelLayout panel_layout = layout->panel(C, idname, default_closed);
  *r_layout_header = panel_layout.header;
  *r_layout_body = panel_layout.body;
}

static void rna_uiLayout_template_node_operator_registration_errors(Layout *layout,
                                                                    const char *idname)
{
  if (!idname) {
    return;
  }
  ed::geometry::ui_template_node_operator_registration_errors(*layout, idname);
}

static void rna_uiLayout_template_node_asset_menu_items(Layout *layout,
                                                        bContext *C,
                                                        const char *catalog_path,
                                                        const int operator_type)
{
  ed::space_node::ui_template_node_asset_menu_items(
      *layout, *C, StringRef(catalog_path), ui::NodeAssetMenuOperatorType(operator_type));
}

static void rna_uiLayout_template_node_operator_asset_menu_items(Layout *layout,
                                                                 bContext *C,
                                                                 const char *catalog_path)
{
  ed::geometry::ui_template_node_operator_asset_menu_items(*layout, *C, StringRef(catalog_path));
}

static void rna_uiLayout_template_modifier_asset_menu_items(Layout *layout,
                                                            bContext *C,
                                                            const char *catalog_path,
                                                            const bool skip_essentials)
{
  ed::object::ui_template_modifier_asset_menu_items(
      *C, *layout, StringRef(catalog_path), skip_essentials);
}

static void rna_uiLayout_template_node_operator_root_items(Layout *layout, bContext *C)
{
  ed::geometry::ui_template_node_operator_asset_root_items(*layout, *C);
}

static int rna_ui_get_rnaptr_icon(bContext *C, PointerRNA *ptr_icon)
{
  return ui::icon_from_rnaptr(C, ptr_icon, BLR_struct_ui_icon(ptr_icon->type), false);
}

static const char *rna_ui_get_enum_name(bContext *C,
                                        PointerRNA *ptr,
                                        const char *propname,
                                        const char *identifier)
{
  PropertyRNA *prop = nullptr;
  const EnumPropertyItem *items = nullptr;
  bool free;
  const char *name = "";

  prop = BLR_struct_find_property(ptr, propname);
  if (!prop || (BLR_property_type(prop) != PROP_ENUM)) {
    BLR_warning_bare("UILayout.enum_item_name(): Property not found or not an enum: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return name;
  }

  BLR_property_enum_items_gettexted(C, ptr, prop, &items, nullptr, &free);

  if (items) {
    const int index = BLR_enum_from_identifier(items, identifier);
    if (index != -1) {
      name = items[index].name;
    }
    if (free) {
      MEM_delete(items);
    }
  }

  return name;
}

static const char *rna_ui_get_enum_description(bContext *C,
                                               PointerRNA *ptr,
                                               const char *propname,
                                               const char *identifier)
{
  PropertyRNA *prop = nullptr;
  const EnumPropertyItem *items = nullptr;
  bool free;
  const char *desc = "";

  prop = BLR_struct_find_property(ptr, propname);
  if (!prop || (BLR_property_type(prop) != PROP_ENUM)) {
    BLR_warning_bare("UILayout.enum_item_description(): Property not found or not an enum: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return desc;
  }

  BLR_property_enum_items_gettexted(C, ptr, prop, &items, nullptr, &free);

  if (items) {
    const int index = BLR_enum_from_identifier(items, identifier);
    if (index != -1) {
      desc = items[index].description;
    }
    if (free) {
      MEM_delete(items);
    }
  }

  return desc;
}

static int rna_ui_get_enum_icon(bContext *C,
                                PointerRNA *ptr,
                                const char *propname,
                                const char *identifier)
{
  PropertyRNA *prop = nullptr;
  const EnumPropertyItem *items = nullptr;
  bool free;
  int icon = ICON_NONE;

  prop = BLR_struct_find_property(ptr, propname);
  if (!prop || (BLR_property_type(prop) != PROP_ENUM)) {
    BLR_warning_bare("UILayout.enum_item_icon(): Property not found or not an enum: %s.%s",
                     BLR_struct_identifier(ptr->type),
                     propname);
    return icon;
  }

  BLR_property_enum_items(C, ptr, prop, &items, nullptr, &free);

  if (items) {
    const int index = BLR_enum_from_identifier(items, identifier);
    if (index != -1) {
      icon = items[index].icon;
    }
    if (free) {
      MEM_delete(items);
    }
  }

  return icon;
}

void rna_uiTemplateAssetShelfPopover(Layout *layout,
                                     bContext *C,
                                     const char *asset_shelf_id,
                                     const char *name,
                                     BIFIconID icon,
                                     int icon_value)
{
  if (icon_value && !icon) {
    icon = icon_value;
  }

  ui::template_asset_shelf_popover(*layout, *C, asset_shelf_id, name ? name : "", icon);
}

PointerRNA rna_uiTemplatePopupConfirm(Layout *layout,
                                      ReportList *reports,
                                      const char *opname,
                                      const char *text,
                                      const char *text_ctxt,
                                      bool translate,
                                      int icon,
                                      const char *cancel_text,
                                      bool cancel_default)
{
  PointerRNA opptr = {};

  /* This allows overriding buttons in `WM_operator_props_dialog_popup` and other popups. */
  wmOperatorType *ot = nullptr;
  if (opname[0]) {
    /* Confirming is optional. */
    ot = WM_operatortype_find(opname, false); /* print error next */
  }
  else {
    text = "";
  }

  if (opname[0] ? (!ot || !ot->srna) : false) {
    BLR_warning_bare("UILayout.template_popup_confirm(): %s '%s'",
                     ot ? "operator missing srna" : "unknown operator",
                     opname);
  }
  else if (!popup_block_template_confirm_is_supported(layout->block())) {
    BLK_reportf(reports, RPT_ERROR, "template_popup_confirm used outside of a popup");
  }
  else {
    std::optional<StringRefNull> text_str = rna_translate_ui_text(
        text, text_ctxt, nullptr, nullptr, translate);
    std::optional<StringRefNull> cancel_text_str = cancel_text ? std::make_optional<StringRefNull>(
                                                                     cancel_text) :
                                                                 std::nullopt;
    if (cancel_text_str && !cancel_text_str->is_empty()) {
      cancel_text_str = rna_translate_ui_text(cancel_text, text_ctxt, nullptr, nullptr, translate);
    }

    popup_block_template_confirm_op(
        layout, ot, text_str, cancel_text_str, icon, cancel_default, &opptr);
  }
  return opptr;
}

static int rna_uiTemplateRecentFiles(ui::Layout *layout,
                                     const int rows,
                                     const int filter,
                                     const float project_ratio)
{
  return ui::template_recent_files(layout, rows, ui::RecentFilesFilter(filter), project_ratio);
}

}  // namespace blinder

#else

namespace blinder {

static void api_ui_item_common_heading(FunctionRNA *func)
{
  BLR_def_string(func,
                 "heading",
                 nullptr,
                 UI_MAX_NAME_STR,
                 "Heading",
                 "Label to insert into the layout for this sub-layout");
  BLR_def_string(func,
                 "heading_ctxt",
                 nullptr,
                 0,
                 "",
                 "Override automatic translation context of the given heading");
  BLR_def_boolean(
      func, "translate", true, "", "Translate the given heading, when UI translation is enabled");
}

void api_ui_item_common_translation(FunctionRNA *func)
{
  PropertyRNA *prop = BLR_def_string(func,
                                     "text_ctxt",
                                     nullptr,
                                     0,
                                     "",
                                     "Override automatic translation context of the given text");
  BLR_def_property_clear_flag(prop, PROP_NEVER_NULL);
  BLR_def_boolean(
      func, "translate", true, "", "Translate the given text, when UI translation is enabled");
}

static void api_ui_item_common_text(FunctionRNA *func)
{
  PropertyRNA *prop;

  prop = BLR_def_string(func, "text", nullptr, 0, "", "Override automatic text of the item");
  BLR_def_property_clear_flag(prop, PROP_NEVER_NULL);
  api_ui_item_common_translation(func);
}

static void api_ui_item_common(FunctionRNA *func)
{
  PropertyRNA *prop;

  api_ui_item_common_text(func);

  prop = BLR_def_property(func, "icon", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_icon_items);
  BLR_def_property_ui_text(prop, "Icon", "Override automatic icon of the item");
}

static void api_ui_item_op(FunctionRNA *func)
{
  PropertyRNA *parm;
  parm = BLR_def_string(func, "operator", nullptr, 0, "", "Identifier of the operator");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

static void api_ui_item_op_common(FunctionRNA *func)
{
  api_ui_item_op(func);
  api_ui_item_common(func);
}

static void api_ui_item_rna_common(FunctionRNA *func)
{
  PropertyRNA *parm;

  parm = BLR_def_pointer(func, "data", "AnyType", "", "Data from which to take property");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(func, "property", nullptr, 0, "", "Identifier of property in data");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
}

void BLR_api_ui_layout(StructRNA *srna)
{
  FunctionRNA *func;
  PropertyRNA *parm;

  static const EnumPropertyItem curve_type_items[] = {
      {0, "NONE", 0, "None", ""},
      {'v', "VECTOR", 0, "Vector", ""},
      {'c', "COLOR", 0, "Color", ""},
      {'h', "HUE", 0, "Hue", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem id_template_filter_items[] = {
      {ui::TEMPLATE_ID_FILTER_ALL, "ALL", 0, "All", ""},
      {ui::TEMPLATE_ID_FILTER_AVAILABLE, "AVAILABLE", 0, "Available", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem progress_type_items[] = {
      {int(ui::ButProgressType::Bar), "BAR", 0, "Bar", ""},
      {int(ui::ButProgressType::Ring), "RING", 0, "Ring", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem rna_enum_separator_type_items[] = {
      {int(ui::LayoutSeparatorType::Auto),
       "AUTO",
       0,
       "Auto",
       "Best guess at what type of separator is needed."},
      {int(ui::LayoutSeparatorType::Space),
       "SPACE",
       0,
       "Empty space",
       "Horizontal or Vertical empty space, depending on layout direction."},
      {int(ui::LayoutSeparatorType::Line),
       "LINE",
       0,
       "Line",
       "Horizontal or Vertical line, depending on layout direction."},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem rna_enum_template_node_operator_type[] = {
      {int(ui::NodeAssetMenuOperatorType::Add),
       "ADD",
       0,
       "Add Node",
       "Add a node to the active tree."},
      {int(ui::NodeAssetMenuOperatorType::Swap),
       "SWAP",
       0,
       "Swap Node",
       "Replace the selected nodes with the specified type."},
      {0, nullptr, 0, nullptr, nullptr},
  };
  static const EnumPropertyItem rna_enum_text_align[] = {
      {int(ui::UI_STYLE_TEXT_LEFT), "LEFT", 0, "LEFT", ""},
      {int(ui::UI_STYLE_TEXT_RIGHT), "RIGHT", 0, "RIGHT", ""},
      {int(ui::UI_STYLE_TEXT_CENTER), "CENTER", 0, "CENTER", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const float node_socket_color_default[] = {0.0f, 0.0f, 0.0f, 1.0f};

  /* simple layout specifiers */
  func = BLR_def_function(srna, "row", "rna_uiLayoutRowWithHeading");
  parm = BLR_def_pointer(func, "layout", "UILayout", "", "Sub-layout to put items in");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);
  BLR_def_function_ui_description(
      func,
      "Sub-layout. Items placed in this sublayout are placed next to each other "
      "in a row.");
  BLR_def_boolean(func, "align", false, "", "Align buttons to each other");
  api_ui_item_common_heading(func);

  func = BLR_def_function(srna, "column", "rna_uiLayoutColumnWithHeading");
  parm = BLR_def_pointer(func, "layout", "UILayout", "", "Sub-layout to put items in");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);
  BLR_def_function_ui_description(
      func,
      "Sub-layout. Items placed in this sublayout are placed under each other "
      "in a column.");
  BLR_def_boolean(func, "align", false, "", "Align buttons to each other");
  api_ui_item_common_heading(func);

  func = BLR_def_function(srna, "panel", "rna_uiLayoutPanel");
  BLR_def_function_ui_description(
      func,
      "Creates a collapsible panel. Whether it is open or closed is stored in the region using "
      "the given idname. This can only be used when the panel has the full width of the panel "
      "region available to it. So it can't be used in e.g. in a box or columns.");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT | FUNC_USE_REPORTS);
  parm = BLR_def_string(func, "idname", nullptr, 0, "", "Identifier of the panel");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  BLR_def_boolean(func,
                  "default_closed",
                  false,
                  "Open by Default",
                  "When true, the panel will be open the first time it is shown");
  parm = BLR_def_pointer(func, "layout_header", "UILayout", "", "Sub-layout to put items in");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_output(func, parm);
  parm = BLR_def_pointer(func,
                         "layout_body",
                         "UILayout",
                         "",
                         "Sub-layout to put items in. Will be none if the panel is collapsed.");
  BLR_def_function_output(func, parm);

  func = BLR_def_function(srna, "panel_prop", "rna_uiLayoutPanelProp");
  BLR_def_function_ui_description(
      func,
      "Similar to ``.panel(...)`` but instead of storing whether it is open or closed in the "
      "region, it is stored in the provided boolean property. This should be used when multiple "
      "instances of the same panel can exist. For example one for every item in a collection "
      "property or list. This can only be used when the panel has the full width of the panel "
      "region available to it. So it can't be used in e.g. in a box or columns.");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT | FUNC_USE_REPORTS);
  parm = BLR_def_pointer(
      func, "data", "AnyType", "", "Data from which to take the open-state property");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(
      func,
      "property",
      nullptr,
      0,
      "",
      "Identifier of the boolean property that determines whether the panel is open or closed");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(
      func,
      "layout_header",
      "UILayout",
      "",
      "Sub-layout to put items in. Will be none if the property does not exists.");
  BLR_def_function_output(func, parm);
  parm = BLR_def_pointer(func,
                         "layout_body",
                         "UILayout",
                         "",
                         "Sub-layout to put items in. Will be none if the panel is collapsed.");
  BLR_def_function_output(func, parm);

  func = BLR_def_function(srna, "column_flow", "rna_uiLayoutColumnFlow");
  BLR_def_int(func, "columns", 0, 0, INT_MAX, "", "Number of columns, 0 is automatic", 0, INT_MAX);
  parm = BLR_def_pointer(func, "layout", "UILayout", "", "Sub-layout to put items in");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);
  BLR_def_boolean(func, "align", false, "", "Align buttons to each other");

  func = BLR_def_function(srna, "grid_flow", "rna_uiLayoutGridFlow");
  BLR_def_boolean(func, "row_major", false, "", "Fill row by row, instead of column by column");
  BLR_def_int(
      func,
      "columns",
      0,
      INT_MIN,
      INT_MAX,
      "",
      "Number of columns, positive are absolute fixed numbers, 0 is automatic, negative are "
      "automatic multiple numbers along major axis (e.g. -2 will only produce 2, 4, 6 etc. "
      "columns for row major layout, and 2, 4, 6 etc. rows for column major layout).",
      INT_MIN,
      INT_MAX);
  BLR_def_boolean(func, "even_columns", false, "", "All columns will have the same width");
  BLR_def_boolean(func, "even_rows", false, "", "All rows will have the same height");
  BLR_def_boolean(func, "align", false, "", "Align buttons to each other");
  parm = BLR_def_pointer(func, "layout", "UILayout", "", "Sub-layout to put items in");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  /* box layout */
  func = BLR_def_function(srna, "box", "rna_uiLayoutBox");
  parm = BLR_def_pointer(func, "layout", "UILayout", "", "Sub-layout to put items in");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);
  BLR_def_function_ui_description(func,
                                  "Sublayout (items placed in this sublayout are placed "
                                  "under each other in a column and are surrounded by a box)");

  /* split layout */
  func = BLR_def_function(srna, "split", "rna_uiLayoutSplit");
  parm = BLR_def_pointer(func, "layout", "UILayout", "", "Sub-layout to put items in");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);
  BLR_def_float(func,
                "factor",
                0.0f,
                0.0f,
                1.0f,
                "Percentage",
                "Percentage of width to split at (leave unset for automatic calculation)",
                0.0f,
                1.0f);
  BLR_def_boolean(func, "align", false, "", "Align buttons to each other");

  /* radial/pie layout */
  func = BLR_def_function(srna, "menu_pie", "rna_uiLayoutMenuPie");
  parm = BLR_def_pointer(func, "layout", "UILayout", "", "Sub-layout to put items in");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);
  BLR_def_function_ui_description(func,
                                  "Sublayout. Items placed in this sublayout are placed "
                                  "in a radial fashion around the menu center).");

  /* Icon of a rna pointer */
  func = BLR_def_function(srna, "icon", "rna_ui_get_rnaptr_icon");
  parm = BLR_def_int(func, "icon_value", ICON_NONE, 0, INT_MAX, "", "Icon identifier", 0, INT_MAX);
  BLR_def_function_return(func, parm);
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_USE_CONTEXT);
  parm = BLR_def_pointer(func, "data", "AnyType", "", "Data from which to take the icon");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_function_ui_description(func,
                                  "Return the custom icon for this data, "
                                  "use it e.g. to get materials or texture icons.");

  /* UI name, description and icon of an enum item */
  func = BLR_def_function(srna, "enum_item_name", "rna_ui_get_enum_name");
  parm = BLR_def_string(func, "name", nullptr, 0, "", "UI name of the enum item");
  BLR_def_function_return(func, parm);
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  parm = BLR_def_string(func, "identifier", nullptr, 0, "", "Identifier of the enum item");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_function_ui_description(func, "Return the UI name for this enum item");

  func = BLR_def_function(srna, "enum_item_description", "rna_ui_get_enum_description");
  parm = BLR_def_string(func, "description", nullptr, 0, "", "UI description of the enum item");
  BLR_def_function_return(func, parm);
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  parm = BLR_def_string(func, "identifier", nullptr, 0, "", "Identifier of the enum item");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_function_ui_description(func, "Return the UI description for this enum item");

  func = BLR_def_function(srna, "enum_item_icon", "rna_ui_get_enum_icon");
  parm = BLR_def_int(func, "icon_value", ICON_NONE, 0, INT_MAX, "", "Icon identifier", 0, INT_MAX);
  BLR_def_function_return(func, parm);
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  parm = BLR_def_string(func, "identifier", nullptr, 0, "", "Identifier of the enum item");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_function_ui_description(func, "Return the icon for this enum item");

  /* items */
  func = BLR_def_function(srna, "textbox", "rna_uiItemTextBox");
  BLR_def_function_ui_description(func,
                                  "Exposes an RNA string property in the layout using a text-box "
                                  "widget with multi-line support. Text-box state will be stored "
                                  "in the current context region.");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  api_ui_item_common_text(func);
  parm = BLR_def_int(
      func, "initial_visible_lines", 3, 1, INT_MAX, "Initial Visible Lines", "", 1, INT_MAX);
  parm = BLR_def_string(
      func, "placeholder", nullptr, 0, "", "Hint describing the expected value when empty");
  BLR_def_property_clear_flag(parm, PROP_NEVER_NULL);

  func = BLR_def_function(srna, "textbox_with_state", "rna_uiItemTextBoxWithState");
  BLR_def_function_ui_description(func,
                                  "Exposes an RNA string property in the layout using a text-box "
                                  "widget with multi-line support");
  api_ui_item_rna_common(func);
  api_ui_item_common_text(func);
  parm = BLR_def_pointer(func,
                         "textbox_state",
                         "TextboxState",
                         "",
                         "Pointer to a pre-allocated text-box state storage (builtin)");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_RNAPTR | PARM_REQUIRED);
  parm = BLR_def_string(
      func, "placeholder", nullptr, 0, "", "Hint describing the expected value when empty");
  BLR_def_property_clear_flag(parm, PROP_NEVER_NULL);

  func = BLR_def_function(srna, "prop", "rna_uiItemR");
  BLR_def_function_ui_description(func,
                                  "Item. Exposes an RNA item and places it into the layout.");
  api_ui_item_rna_common(func);
  api_ui_item_common(func);
  PropertyRNA *prop = BLR_def_string(
      func, "placeholder", nullptr, 0, "", "Hint describing the expected value when empty");
  BLR_def_property_clear_flag(prop, PROP_NEVER_NULL);
  BLR_def_boolean(func, "expand", false, "", "Expand button to show more detail");
  BLR_def_boolean(func, "slider", false, "", "Use slider widget for numeric values");
  BLR_def_int(func,
              "toggle",
              -1,
              -1,
              1,
              "",
              "Use toggle widget for boolean values, "
              "or a checkbox when disabled "
              "(the default is -1 which uses toggle only when an icon is displayed)",
              -1,
              1);
  BLR_def_boolean(func, "icon_only", false, "", "Draw only icons in buttons, no text");
  BLR_def_boolean(func, "event", false, "", "Use button to input key events");
  BLR_def_boolean(
      func, "full_event", false, "", "Use button to input full events including modifiers");
  BLR_def_boolean(func,
                  "emboss",
                  true,
                  "",
                  "Draw the button itself, not just the icon/text. When false, corresponds to the "
                  "'NONE_OR_STATUS' layout emboss type.");
  BLR_def_int(func,
              "index",
              /* BLR_NO_INDEX == -1 */
              -1,
              -2,
              INT_MAX,
              "",
              "The index of this button, when set a single member of an array can be accessed, "
              "when set to -1 all array members are used",
              -2,
              INT_MAX);
  parm = BLR_def_property(func, "icon_value", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_ui_text(parm, "Icon Value", "Override automatic icon of the item");
  BLR_def_boolean(func, "invert_checkbox", false, "", "Draw checkbox value inverted");
  static const EnumPropertyItem rna_enum_prop_align[] = {
      {int(TextAlignAnchor::Left), "LEFT", 0, "", ""},
      {int(TextAlignAnchor::Right), "RIGHT", 0, "", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };
  parm = BLR_def_enum(func, "text_align", rna_enum_prop_align, 0, "", "Text alignment");

  func = BLR_def_function(srna, "props_enum", "rna_uiItemsEnumR");
  api_ui_item_rna_common(func);

  func = BLR_def_function(srna, "prop_menu_enum", "rna_uiItemMenuEnumR");
  api_ui_item_rna_common(func);
  api_ui_item_common(func);

  func = BLR_def_function(srna, "prop_with_popover", "rna_uiItemR_with_popover");
  api_ui_item_rna_common(func);
  api_ui_item_common(func);
  BLR_def_boolean(func, "icon_only", false, "", "Draw only icons in tabs, no text");
  parm = BLR_def_string(func, "panel", nullptr, 0, "", "Identifier of the panel");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "prop_with_menu", "rna_uiItemR_with_menu");
  api_ui_item_rna_common(func);
  api_ui_item_common(func);
  BLR_def_boolean(func, "icon_only", false, "", "Draw only icons in tabs, no text");
  parm = BLR_def_string(func, "menu", nullptr, 0, "", "Identifier of the menu");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "prop_tabs_enum", "rna_uiItemTabsEnumR");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  parm = BLR_def_pointer(
      func, "data_highlight", "AnyType", "", "Data from which to take highlight property");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_RNAPTR);
  parm = BLR_def_string(
      func, "property_highlight", nullptr, 0, "", "Identifier of highlight property in data");
  BLR_def_boolean(func, "icon_only", false, "", "Draw only icons in tabs, no text");

  static const EnumPropertyItem rna_enum_prop_tabs_enum_expand_as[] = {
      {int(ui::EnumTabExpand::Default), "DEFAULT", 0, "", ""},
      {int(ui::EnumTabExpand::Row), "ROW", 0, "", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };
  parm = BLR_def_enum(func,
                      "expand_as",
                      rna_enum_prop_tabs_enum_expand_as,
                      int(ui::EnumTabExpand::Default),
                      "",
                      "");

  func = BLR_def_function(srna, "prop_enum", "rna_uiItemEnumR_string");
  api_ui_item_rna_common(func);
  parm = BLR_def_string(func, "value", nullptr, 0, "", "Enum property value");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  api_ui_item_common(func);

  func = BLR_def_function(srna, "prop_search", "rna_uiItemPointerR");
  api_ui_item_rna_common(func);
  parm = BLR_def_pointer(
      func, "search_data", "AnyType", "", "Data from which to take collection to search in");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(
      func, "search_property", nullptr, 0, "", "Identifier of search collection property");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  api_ui_item_common(func);
  BLR_def_boolean(
      func, "results_are_suggestions", false, "", "Accept inputs that do not match any item");
  parm = BLR_def_string(func,
                        "item_search_property",
                        nullptr,
                        0,
                        "",
                        "Identifier of the string property in each collection's items to use for "
                        "searching (defaults to the items' type 'name property')");

  func = BLR_def_function(srna, "prop_decorator", "rna_uiLayoutDecorator");
  api_ui_item_rna_common(func);
  BLR_def_int(func,
              "index",
              /* BLR_NO_INDEX == -1 */
              -1,
              -2,
              INT_MAX,
              "",
              "The index of this button, when set a single member of an array can be accessed, "
              "when set to -1 all array members are used",
              -2,
              INT_MAX);

  for (int is_menu_hold = 0; is_menu_hold < 2; is_menu_hold++) {
    func = (is_menu_hold) ? BLR_def_function(srna, "operator_menu_hold", "rna_uiItemOMenuHold") :
                            BLR_def_function(srna, "operator", "rna_uiItemO");
    api_ui_item_op_common(func);
    BLR_def_boolean(func, "emboss", true, "", "Draw the button itself, not just the icon/text");
    BLR_def_boolean(func, "depress", false, "", "Draw pressed in");
    parm = BLR_def_property(func, "icon_value", PROP_INT, PROP_UNSIGNED);
    BLR_def_property_ui_text(parm, "Icon Value", "Override automatic icon of the item");
    if (is_menu_hold) {
      parm = BLR_def_string(func, "menu", nullptr, 0, "", "Identifier of the menu");
      BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
    }
    else {
      BLR_def_float(func,
                    "search_weight",
                    0.0f,
                    -FLT_MAX,
                    FLT_MAX,
                    "Search Weight",
                    "Influences the sorting when using menu-search",
                    -FLT_MAX,
                    FLT_MAX);
    }
    parm = BLR_def_pointer(
        func, "properties", "OperatorProperties", "", "Operator properties to fill in");
    BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);
    BLR_def_function_return(func, parm);
    BLR_def_function_ui_description(func,
                                    "Item. Places a button into the layout to call an Operator.");
  }

  func = BLR_def_function(srna, "operator_enum", "rna_uiItemsEnumO");
  parm = BLR_def_string(func, "operator", nullptr, 0, "", "Identifier of the operator");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_string(func, "property", nullptr, 0, "", "Identifier of property in operator");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_boolean(func, "icon_only", false, "", "Draw only icons in buttons, no text");

  func = BLR_def_function(srna, "operator_menu_enum", "rna_uiItemMenuEnumO");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  /* Can't use #api_ui_item_op_common because property must come right after. */
  api_ui_item_op(func);
  parm = BLR_def_string(func, "property", nullptr, 0, "", "Identifier of property in operator");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  api_ui_item_common(func);
  parm = BLR_def_pointer(
      func, "properties", "OperatorProperties", "", "Operator properties to fill in");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "label", "rna_uiItemL");
  BLR_def_function_ui_description(func, "Item. Displays text and/or icon in the layout.");
  api_ui_item_common(func);
  parm = BLR_def_property(func, "icon_value", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_ui_text(parm, "Icon Value", "Override automatic icon of the item");

  func = BLR_def_function(srna, "label_multiline", "rna_layout_label_multiline");
  BLR_def_function_ui_description(func, "Displays multiline text in the layout.");
  api_ui_item_common(func);
  parm = BLR_def_property(func, "icon_value", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_ui_text(parm, "Icon Value", "Override automatic icon of the item");
  parm = BLR_def_enum(func, "alignment", rna_enum_text_align, 0, "", "");
  parm = BLR_def_property(func, "max_lines", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_range(parm, 0, INT_MAX);
  BLR_def_property_ui_text(parm, "", "Maximum number of lines to display, 0 means all");

  func = BLR_def_function(srna, "label_markdown", "rna_layout_label_markdown");
  BLR_def_function_ui_description(
      func,
      "Displays markdown-formatted text in the layout. Only a subset of markdown is supported "
      "including headers, lists, bold/italic/code text, links, quotes, horizontal rules.");
  api_ui_item_common_text(func);

  func = BLR_def_function(srna, "link", "rna_layout_link");
  BLR_def_function_ui_description(func, "Item. Displays a url that can be clicked in the layout.");
  prop = BLR_def_string(func, "url", nullptr, 0, "", "");
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  prop = BLR_def_string(func, "text", nullptr, 0, "", "Override automatic text of the item");
  BLR_def_property_clear_flag(prop, PROP_NEVER_NULL);
  api_ui_item_common_translation(func);
  prop = BLR_def_property(func, "icon", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_icon_items);
  BLR_def_property_ui_text(prop, "Icon", "Override automatic icon of the item");
  parm = BLR_def_property(func, "icon_value", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_ui_text(parm, "Icon Value", "Override automatic icon of the item");

  func = BLR_def_function(srna, "menu", "rna_uiItemM");
  parm = BLR_def_string(func, "menu", nullptr, 0, "", "Identifier of the menu");
  api_ui_item_common(func);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_property(func, "icon_value", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_ui_text(parm, "Icon Value", "Override automatic icon of the item");

  func = BLR_def_function(srna, "menu_contents", "rna_uiItemM_contents");
  parm = BLR_def_string(func, "menu", nullptr, 0, "", "Identifier of the menu");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "popover", "rna_uiItemPopoverPanel");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_string(func, "panel", nullptr, 0, "", "Identifier of the panel");
  api_ui_item_common(func);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_property(func, "icon_value", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_ui_text(parm, "Icon Value", "Override automatic icon of the item");
  parm = BLR_def_enum(
      func,
      "direction",
      popup_draw_direction_items,
      0,
      "Popup Direction",
      "The direction in which the popup panel is drawn relative to button position");

  func = BLR_def_function(srna, "popover_group", "rna_uiItemPopoverPanelFromGroup");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_enum(func, "space_type", rna_enum_space_type_items, 0, "Space Type", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_enum(
      func, "region_type", rna_enum_region_type_items, RGN_TYPE_WINDOW, "Region Type", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_string(func, "context", nullptr, 0, "", "panel type context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_string(func, "category", nullptr, 0, "", "panel type category");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "separator", "rna_uiItemSeparator");
  BLR_def_function_ui_description(func,
                                  "Item. Inserts empty space into the layout between items.");
  BLR_def_float(func,
                "factor",
                1.0f,
                0.0f,
                FLT_MAX,
                "Percentage",
                "Percentage of width to space (leave unset for default space)",
                0.0f,
                FLT_MAX);
  BLR_def_enum(func,
               "type",
               rna_enum_separator_type_items,
               int(ui::LayoutSeparatorType::Auto),
               "Type",
               "The type of the separator");

  func = BLR_def_function(srna, "separator_spacer", "rna_uiLayoutSeparatorSpacer");
  BLR_def_function_ui_description(
      func, "Item. Inserts horizontal spacing empty space into the layout between items.");

  func = BLR_def_function(srna, "progress", "rna_uiItemProgress");
  BLR_def_function_ui_description(func, "Progress indicator");
  api_ui_item_common_text(func);
  BLR_def_float(func,
                "factor",
                0.0f,
                0.0f,
                1.0f,
                "Factor",
                "Amount of progress from 0.0f to 1.0f",
                0.0f,
                1.0f);
  BLR_def_enum(func,
               "type",
               progress_type_items,
               int(ui::ButProgressType::Bar),
               "Type",
               "The type of progress indicator");

  /* context */
  func = BLR_def_function(srna, "context_pointer_set", "rna_uiLayoutContextPointerSet");
  parm = BLR_def_string(func, "name", nullptr, 0, "Name", "Name of entry in the context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "data", "AnyType", "", "Pointer to put in context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);

  func = BLR_def_function(srna, "context_string_set", "rna_uiLayoutContextStringSet");
  parm = BLR_def_string(func, "name", nullptr, 0, "Name", "Name of entry in the context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_string(func, "value", nullptr, 0, "Value", "String to put in context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);

  /* templates */
  func = BLR_def_function(srna, "template_header", "template_header");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func, "Inserts common Space header UI (editor type selector)");

  func = BLR_def_function(srna, "template_ID", "rna_uiTemplateID");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  BLR_def_string(func, "new", nullptr, 0, "", "Operator identifier to create a new ID block");
  BLR_def_string(func,
                 "open",
                 nullptr,
                 0,
                 "",
                 "Operator identifier to open a file for creating a new ID block");
  BLR_def_string(func, "unlink", nullptr, 0, "", "Operator identifier to unlink the ID block");
  BLR_def_enum(func,
               "filter",
               id_template_filter_items,
               ui::TEMPLATE_ID_FILTER_ALL,
               "",
               "Optionally limit the items which can be selected");
  BLR_def_boolean(func, "live_icon", false, "", "Show preview instead of fixed icon");
  api_ui_item_common_text(func);

  func = BLR_def_function(srna, "template_ID_session_uid", "rna_ui_template_ID_session_uid");
  BLR_def_function_ui_description(func,
                                  "Template ID search menu button for session_uid Int properties");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  parm = BLR_def_enum(
      func, "id_type", rna_enum_id_type_items, 0, "", "Type of ID to display in the search list");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);

  func = BLR_def_function(srna, "template_ID_preview", "template_id_preview");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  BLR_def_string(func, "new", nullptr, 0, "", "Operator identifier to create a new ID block");
  BLR_def_string(func,
                 "open",
                 nullptr,
                 0,
                 "",
                 "Operator identifier to open a file for creating a new ID block");
  BLR_def_string(func, "unlink", nullptr, 0, "", "Operator identifier to unlink the ID block");
  BLR_def_int(
      func, "rows", 0, 0, INT_MAX, "Number of thumbnail preview rows to display", "", 0, INT_MAX);
  BLR_def_int(func,
              "cols",
              0,
              0,
              INT_MAX,
              "Number of thumbnail preview columns to display",
              "",
              0,
              INT_MAX);
  BLR_def_enum(func,
               "filter",
               id_template_filter_items,
               ui::TEMPLATE_ID_FILTER_ALL,
               "",
               "Optionally limit the items which can be selected");
  BLR_def_boolean(func, "hide_buttons", false, "", "Show only list, no buttons");

  func = BLR_def_function(srna, "template_matrix", "template_matrix");
  BLR_def_function_ui_description(
      func,
      "Insert a readonly Matrix UI. "
      "The UI displays the matrix components - translation, rotation and scale. "
      "The **property** argument must be the identifier of an existing 4x4 float vector "
      "property of subtype 'MATRIX'.");
  api_ui_item_rna_common(func);

  func = BLR_def_function(srna, "template_any_ID", "rna_uiTemplateAnyID");
  parm = BLR_def_pointer(func, "data", "AnyType", "", "Data from which to take property");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(func, "property", nullptr, 0, "", "Identifier of property in data");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_string(func,
                        "type_property",
                        nullptr,
                        0,
                        "",
                        "Identifier of property in data giving the type of the ID-blocks to use");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  api_ui_item_common_text(func);

  func = BLR_def_function(srna, "template_ID_tabs", "template_id_tabs");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  BLR_def_string(func, "new", nullptr, 0, "", "Operator identifier to create a new ID block");
  BLR_def_string(func, "menu", nullptr, 0, "", "Context menu identifier");
  BLR_def_enum(func,
               "filter",
               id_template_filter_items,
               ui::TEMPLATE_ID_FILTER_ALL,
               "",
               "Optionally limit the items which can be selected");

  func = BLR_def_function(srna, "template_action", "rna_uiTemplateAction");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_pointer(func, "id", "ID", "", "The data-block for which to select an Action");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  BLR_def_string(func, "new", nullptr, 0, "", "Operator identifier to create a new ID block");
  BLR_def_string(func, "unlink", nullptr, 0, "", "Operator identifier to unlink the ID block");
  api_ui_item_common_text(func);

  func = BLR_def_function(srna, "template_search", "rna_uiTemplateSearch");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  parm = BLR_def_pointer(
      func, "search_data", "AnyType", "", "Data from which to take collection to search in");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(
      func, "search_property", nullptr, 0, "", "Identifier of search collection property");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_string(
      func, "new", nullptr, 0, "", "Operator identifier to create a new item for the collection");
  BLR_def_string(func,
                 "unlink",
                 nullptr,
                 0,
                 "",
                 "Operator identifier to unlink or delete the active "
                 "item from the collection");
  api_ui_item_common_text(func);

  func = BLR_def_function(srna, "template_search_preview", "rna_uiTemplateSearchPreview");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  parm = BLR_def_pointer(
      func, "search_data", "AnyType", "", "Data from which to take collection to search in");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(
      func, "search_property", nullptr, 0, "", "Identifier of search collection property");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_string(
      func, "new", nullptr, 0, "", "Operator identifier to create a new item for the collection");
  BLR_def_string(func,
                 "unlink",
                 nullptr,
                 0,
                 "",
                 "Operator identifier to unlink or delete the active "
                 "item from the collection");
  api_ui_item_common_text(func);
  BLR_def_int(
      func, "rows", 0, 0, INT_MAX, "Number of thumbnail preview rows to display", "", 0, INT_MAX);
  BLR_def_int(func,
              "cols",
              0,
              0,
              INT_MAX,
              "Number of thumbnail preview columns to display",
              "",
              0,
              INT_MAX);

  func = BLR_def_function(srna, "template_filepath", "rna_uiTemplateFilePath");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func,
                                  "Define a file or directory path text widget, with a button to "
                                  "its right to open a filebrowser. Only for String properties "
                                  "with a Filepath or Dirpath subtype.");
  api_ui_item_rna_common(func);
  prop = BLR_def_string(func,
                        "open",
                        nullptr,
                        0,
                        "",
                        "Operator identifier to select a filepath (if unset, the relevant generic "
                        "path selection operator is used)");
  BLR_def_property_clear_flag(prop, PROP_NEVER_NULL);
  prop = BLR_def_string(func,
                        "filter_glob",
                        nullptr,
                        0,
                        "",
                        "If set, controls which file extensions are shown in the filebrowser, for "
                        "Filepath properties only (e.g. '*.glb;*.gltf')");
  BLR_def_property_clear_flag(prop, PROP_NEVER_NULL);
  api_ui_item_common_text(func);
  prop = BLR_def_string(func,
                        "placeholder",
                        nullptr,
                        0,
                        "",
                        "Placeholder text to display in the text widget when no path is set");
  BLR_def_property_clear_flag(prop, PROP_NEVER_NULL);
  BLR_def_boolean(func,
                  "split_name",
                  false,
                  "",
                  "Edit the parent directory and the file or directory name in separate text "
                  "widgets");

  func = BLR_def_function(srna, "template_path_builder", "rna_uiTemplatePathBuilder");
  parm = BLR_def_pointer(func, "data", "AnyType", "", "Data from which to take property");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(func, "property", nullptr, 0, "", "Identifier of property in data");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "root", "ID", "", "ID-block from which path is evaluated from");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);
  api_ui_item_common_text(func);

  func = BLR_def_function(srna, "template_modifiers", "template_modifiers");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func, "Generates the UI layout for the modifier stack");

  func = BLR_def_function(srna, "template_strip_modifiers", "template_strip_modifiers");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func, "Generates the UI layout for the strip modifier stack");

  func = BLR_def_function(
      srna, "template_scene_compositor_effects", "template_scene_compositor_effects");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(
      func, "Generates the UI layout for the scene compositor effects stack");

  func = BLR_def_function(srna, "template_collection_importer", "template_collection_importer");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func, "Generates the UI layout for the collection importer");

  func = BLR_def_function(srna, "template_collection_exporters", "template_collection_exporters");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func, "Generates the UI layout for collection exporters");

  func = BLR_def_function(srna, "template_constraints", "template_constraints");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func, "Generates the panels for the constraint stack");
  BLR_def_boolean(func,
                  "use_bone_constraints",
                  true,
                  "",
                  "Add panels for bone constraints instead of object constraints");

  func = BLR_def_function(srna, "template_shaderfx", "template_shader_fx");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func, "Generates the panels for the shader effect stack");

  func = BLR_def_function(
      srna, "template_greasepencil_color", "template_greasepencil_color_preview");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  BLR_def_int(
      func, "rows", 0, 0, INT_MAX, "Number of thumbnail preview rows to display", "", 0, INT_MAX);
  BLR_def_int(func,
              "cols",
              0,
              0,
              INT_MAX,
              "Number of thumbnail preview columns to display",
              "",
              0,
              INT_MAX);
  BLR_def_float(func, "scale", 1.0f, 0.1f, 1.5f, "Scale of the image thumbnails", "", 0.5f, 1.0f);
  BLR_def_enum(func,
               "filter",
               id_template_filter_items,
               ui::TEMPLATE_ID_FILTER_ALL,
               "",
               "Optionally limit the items which can be selected");

  func = BLR_def_function(srna, "template_constraint_header", "template_constraint_header");
  BLR_def_function_ui_description(func, "Generates the header for constraint panels");
  parm = BLR_def_pointer(func, "data", "Constraint", "", "Constraint data");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);

  func = BLR_def_function(srna, "template_preview", "template_preview");
  BLR_def_function_ui_description(
      func, "Item. A preview window for materials, textures, lights or worlds.");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_pointer(func, "id", "ID", "", "ID data-block");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_boolean(func, "show_buttons", true, "", "Show preview buttons?");
  BLR_def_pointer(func, "parent", "ID", "", "ID data-block");
  BLR_def_pointer(func, "slot", "TextureSlot", "", "Texture slot");
  BLR_def_string(
      func,
      "preview_id",
      nullptr,
      0,
      "",
      "Identifier of this preview widget, if not set the ID type will be used "
      "(i.e. all previews of materials without explicit ID will have the same size...).");

  func = BLR_def_function(srna, "template_curve_mapping", "template_curve_mapping");
  BLR_def_function_ui_description(
      func, "Item. A curve mapping widget used for e.g falloff curves for lights.");
  api_ui_item_rna_common(func);
  BLR_def_enum(func, "type", curve_type_items, 0, "Type", "Type of curves to display");
  BLR_def_boolean(func, "levels", false, "", "Show black/white levels");
  BLR_def_boolean(func, "brush", false, "", "Show brush options");
  BLR_def_boolean(func, "use_negative_slope", false, "", "Use a negative slope by default");
  BLR_def_boolean(func, "show_tone", false, "", "Show tone options");
  BLR_def_boolean(func, "show_presets", false, "", "Show preset options");

  func = BLR_def_function(srna, "template_curveprofile", "template_curve_profile");
  BLR_def_function_ui_description(func, "A profile path editor used for custom profiles");
  api_ui_item_rna_common(func);

  func = BLR_def_function(srna, "template_color_ramp", "template_color_ramp");
  BLR_def_function_ui_description(func, "Item. A color ramp widget.");
  api_ui_item_rna_common(func);
  BLR_def_boolean(func, "expand", false, "", "Expand button to show more detail");

  func = BLR_def_function(srna, "template_icon", "template_icon");
  BLR_def_function_ui_description(func, "Display a large icon");
  parm = BLR_def_int(func, "icon_value", 0, 0, INT_MAX, "Icon to display", "", 0, INT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_float(func,
                "scale",
                1.0f,
                1.0f,
                100.0f,
                "Scale",
                "Scale the icon size (by the button size)",
                1.0f,
                100.0f);

  func = BLR_def_function(srna, "template_icon_view", "template_icon_view");
  BLR_def_function_ui_description(func, "Enum. Large widget showing Icon previews.");
  api_ui_item_rna_common(func);
  BLR_def_boolean(func, "show_labels", false, "", "Show enum label in preview buttons");
  BLR_def_float(func,
                "scale",
                6.0f,
                1.0f,
                100.0f,
                "UI Units",
                "Scale the button icon size (by the button size)",
                1.0f,
                100.0f);
  BLR_def_float(func,
                "scale_popup",
                5.0f,
                1.0f,
                100.0f,
                "Scale",
                "Scale the popup icon size (by the button size)",
                1.0f,
                100.0f);

  func = BLR_def_function(srna, "template_histogram", "template_histogram");
  BLR_def_function_ui_description(func, "Item. A histogram widget to analyze image data.");
  api_ui_item_rna_common(func);

  func = BLR_def_function(srna, "template_waveform", "template_waveform");
  BLR_def_function_ui_description(func, "Item. A waveform widget to analyze image data.");
  api_ui_item_rna_common(func);

  func = BLR_def_function(srna, "template_vectorscope", "template_vectorscope");
  BLR_def_function_ui_description(func, "Item. A vectorscope widget to analyze image data.");
  api_ui_item_rna_common(func);

  func = BLR_def_function(srna, "template_layers", "template_layers");
  api_ui_item_rna_common(func);
  parm = BLR_def_pointer(
      func, "used_layers_data", "AnyType", "", "Data from which to take property");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(
      func, "used_layers_property", nullptr, 0, "", "Identifier of property in data");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_int(func, "active_layer", 0, 0, INT_MAX, "Active Layer", "", 0, INT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "template_color_picker", "template_color_picker");
  BLR_def_function_ui_description(func, "Item. A color wheel widget to pick colors.");
  api_ui_item_rna_common(func);
  BLR_def_boolean(
      func, "value_slider", false, "", "Display the value slider to the right of the color wheel");
  BLR_def_boolean(func,
                  "lock",
                  false,
                  "",
                  "Lock the color wheel display to value 1.0 regardless of actual color");
  BLR_def_boolean(
      func, "lock_luminosity", false, "", "Keep the color at its original vector length");
  BLR_def_boolean(func, "cubic", false, "", "Cubic saturation for picking values close to white");

  func = BLR_def_function(srna, "template_palette", "template_palette");
  BLR_def_function_ui_description(func, "Item. A palette used to pick colors.");
  api_ui_item_rna_common(func);

  func = BLR_def_function(srna, "template_image_layers", "uiTemplateImageLayers");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_pointer(func, "image", "Image", "", "Image data-block to display layers for");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "image_user", "ImageUser", "", "Image user reading from the image");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "template_image", "uiTemplateImage");
  BLR_def_function_ui_description(
      func, "Item(s). User interface for selecting images and their source paths.");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  parm = BLR_def_pointer(func, "image_user", "ImageUser", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_boolean(func, "compact", false, "", "Use more compact layout");
  BLR_def_boolean(func, "multiview", false, "", "Expose Multi-View options");

  func = BLR_def_function(srna, "template_image_settings", "uiTemplateImageSettings");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func, "User interface for setting image format options");
  parm = BLR_def_pointer(func, "image_settings", "ImageFormatSettings", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_boolean(func, "color_management", false, "", "Show color management settings");

  func = BLR_def_function(srna, "template_image_stereo_3d", "uiTemplateImageStereo3d");
  BLR_def_function_ui_description(func, "User interface for setting image stereo 3d options");
  parm = BLR_def_pointer(func, "stereo_3d_format", "Stereo3dFormat", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);

  func = BLR_def_function(srna, "template_image_views", "uiTemplateImageViews");
  BLR_def_function_ui_description(func, "User interface for setting image views output options");
  parm = BLR_def_pointer(func, "image_settings", "ImageFormatSettings", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);

  func = BLR_def_function(srna, "template_movieclip", "uiTemplateMovieClip");
  BLR_def_function_ui_description(
      func, "Item(s). User interface for selecting movie clips and their source paths.");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
  BLR_def_boolean(func, "compact", false, "", "Use more compact layout");

  func = BLR_def_function(srna, "template_track", "uiTemplateTrack");
  BLR_def_function_ui_description(func, "Item. A movie-track widget to preview tracking image.");
  api_ui_item_rna_common(func);

  func = BLR_def_function(srna, "template_marker", "uiTemplateMarker");
  BLR_def_function_ui_description(func, "Item. A widget to control single marker settings.");
  api_ui_item_rna_common(func);
  parm = BLR_def_pointer(func, "clip_user", "MovieClipUser", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_pointer(func, "track", "MovieTrackingTrack", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_boolean(func, "compact", false, "", "Use more compact layout");

  func = BLR_def_function(
      srna, "template_movieclip_information", "uiTemplateMovieclipInformation");
  BLR_def_function_ui_description(func, "Item. Movie clip information data.");
  api_ui_item_rna_common(func);
  parm = BLR_def_pointer(func, "clip_user", "MovieClipUser", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);

  func = BLR_def_function(srna, "template_list", "rna_template_list");
  BLR_def_function_ui_description(func, "Item. A list widget to display data, e.g. vertexgroups.");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_string(
      func, "listtype_name", nullptr, 0, "", "Identifier of the list type to use");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_string(
      func,
      "list_id",
      nullptr,
      0,
      "",
      "Identifier of this list widget. Necessary to tell apart different list widgets. Mandatory "
      "when using default \"" UI_UL_DEFAULT_CLASS_NAME
      "\" class. "
      "If this not an empty string, the uilist gets a custom ID, otherwise it takes the "
      "name of the class used to define the uilist (for example, if the "
      "class name is \"OBJECT_UL_vgroups\", and list_id is not set by the "
      "script, then bl_idname = \"OBJECT_UL_vgroups\")");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(
      func, "dataptr", "AnyType", "", "Data from which to take the Collection property");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(
      func, "propname", nullptr, 0, "", "Identifier of the Collection property in data");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func,
                         "active_dataptr",
                         "AnyType",
                         "",
                         "Data from which to take the integer property, index of the active item");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(
      func,
      "active_propname",
      nullptr,
      0,
      "",
      "Identifier of the integer property in active_data, index of the active item");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_string(func,
                 "item_dyntip_propname",
                 nullptr,
                 0,
                 "",
                 "Identifier of a string property in items, to use as tooltip content");
  BLR_def_int(func,
              "rows",
              5,
              0,
              INT_MAX,
              "",
              "Default and minimum number of rows to display",
              0,
              INT_MAX);
  BLR_def_int(
      func, "maxrows", 5, 0, INT_MAX, "", "Default maximum number of rows to display", 0, INT_MAX);
  BLR_def_enum(func,
               "type",
               rna_enum_uilist_layout_type_items,
               UILST_LAYOUT_DEFAULT,
               "Type",
               "Type of layout to use");
  parm = BLR_def_int(func,
                     "columns",
                     9,
                     0,
                     INT_MAX,
                     "",
                     "Number of items to display per row, for GRID layout",
                     0,
                     INT_MAX);
  BLR_def_property_deprecated(parm,
                              "Unused but kept for compatibility reasons. Setting the parameter "
                              "has no effect, there will always be a single column.",
                              501,
                              600);
  BLR_def_boolean(func, "sort_reverse", false, "", "Display items in reverse order by default");
  BLR_def_boolean(func, "sort_lock", false, "", "Lock display order to default value");

  func = BLR_def_function(srna, "template_running_jobs", "template_running_jobs");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);

  BLR_def_function(srna, "template_operator_search", "uiTemplateOperatorSearch");
  BLR_def_function(srna, "template_menu_search", "uiTemplateMenuSearch");

  func = BLR_def_function(srna, "template_header_3D_mode", "template_header3D_mode");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(func, "");

  func = BLR_def_function(srna, "template_edit_mode_selection", "uiTemplateEditModeSelection");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(
      func, "Inserts common 3DView Edit modes header UI (selector for selection mode)");

  func = BLR_def_function(srna, "template_reports_banner", "uiTemplateReportsBanner");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);

  func = BLR_def_function(srna, "template_input_status", "uiTemplateInputStatus");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);

  func = BLR_def_function(srna, "template_status_info", "uiTemplateStatusInfo");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);

  func = BLR_def_function(srna, "template_node_link", "uiTemplateNodeLink");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_pointer(func, "ntree", "NodeTree", "", "Node tree containing the node");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "node", "Node", "", "Node owning the socket");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "socket", "NodeSocket", "", "Socket to display the link for");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "template_node_view", "uiTemplateNodeView");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_pointer(func, "ntree", "NodeTree", "", "Node tree containing the node");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "node", "Node", "", "Node to display");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "socket", "NodeSocket", "", "Socket to display");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna,
                          "template_node_operator_registration_errors",
                          "rna_uiLayout_template_node_operator_registration_errors");
  parm = BLR_def_string(func, "idname", nullptr, 0, "", "");

  func = BLR_def_function(
      srna, "template_node_asset_menu_items", "rna_uiLayout_template_node_asset_menu_items");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_string(func, "catalog_path", nullptr, 0, "", "");
  parm = BLR_def_enum(func,
                      "operator",
                      rna_enum_template_node_operator_type,
                      int(ui::NodeAssetMenuOperatorType::Add),
                      "Operator",
                      "The operator the asset menu will use");

  func = BLR_def_function(srna,
                          "template_modifier_asset_menu_items",
                          "rna_uiLayout_template_modifier_asset_menu_items");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_string(func, "catalog_path", nullptr, 0, "", "");
  parm = BLR_def_boolean(func, "skip_essentials", false, "", "");

  func = BLR_def_function(srna,
                          "template_node_operator_asset_menu_items",
                          "rna_uiLayout_template_node_operator_asset_menu_items");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_string(func, "catalog_path", nullptr, 0, "", "");

  func = BLR_def_function(srna,
                          "template_node_operator_asset_root_items",
                          "rna_uiLayout_template_node_operator_root_items");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);

  func = BLR_def_function(srna, "template_texture_user", "uiTemplateTextureUser");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);

  func = BLR_def_function(
      srna, "template_keymap_item_properties", "uiTemplateKeymapItemProperties");
  parm = BLR_def_pointer(func, "item", "KeyMapItem", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);

  func = BLR_def_function(srna, "template_component_menu", "template_component_menu");
  BLR_def_function_ui_description(func, "Item. Display expanded property in a popup menu");
  parm = BLR_def_pointer(func, "data", "AnyType", "", "Data from which to take property");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(func, "property", nullptr, 0, "", "Identifier of property in data");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_string(func, "name", nullptr, 0, "", "");

  /* color management templates */
  func = BLR_def_function(srna, "template_colorspace_settings", "template_colorspace_settings");
  BLR_def_function_ui_description(func, "Item. A widget to control input color space settings.");
  api_ui_item_rna_common(func);

  func = BLR_def_function(
      srna, "template_colormanaged_view_settings", "template_colormanaged_view_settings");
  BLR_def_function_ui_description(func, "Item. A widget to control color managed view settings.");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);
#  if 0
  BLR_def_boolean(func,
                  "show_global_settings",
                  false,
                  "",
                  "Show widgets to control global color management settings");
#  endif

  /* node socket icon */
  func = BLR_def_function(srna, "template_node_socket", "template_node_socket");
  BLR_def_function_ui_description(func, "Node Socket Icon");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_float_array(
      func, "color", 4, node_socket_color_default, 0.0f, 1.0f, "Color", "", 0.0f, 1.0f);

  func = BLR_def_function(srna, "template_cache_file", "rna_template_cache_file");
  BLR_def_function_ui_description(
      func, "Item(s). User interface for selecting cache files and their source paths");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);

  func = BLR_def_function(
      srna, "template_cache_file_velocity", "rna_template_cache_file_velocity");
  BLR_def_function_ui_description(func, "Show cache files velocity properties");
  api_ui_item_rna_common(func);

  func = BLR_def_function(
      srna, "template_cache_file_time_settings", "rna_template_cache_file_time_settings");
  BLR_def_function_ui_description(func, "Show cache files time settings");
  api_ui_item_rna_common(func);

  func = BLR_def_function(srna, "template_cache_file_layers", "rna_template_uilist_flags");
  BLR_def_function_ui_description(func, "Show cache files override layers properties");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  api_ui_item_rna_common(func);

  func = BLR_def_function(srna, "template_recent_files", "rna_uiTemplateRecentFiles");
  BLR_def_function_ui_description(
      func, "Show list of recently saved .blend files, with active project files first");
  BLR_def_int(func, "rows", 6, 1, INT_MAX, "", "Maximum number of items to show", 1, INT_MAX);
  BLR_def_enum(func,
               "filter",
               recent_files_filter_items,
               int(ui::RecentFilesFilter::All),
               "",
               "Files to show, with rows distributed as if showing all files");
  BLR_def_float_factor(func,
                       "project_ratio",
                       0.5f,
                       0.0f,
                       1.0f,
                       "",
                       "Ratio of rows reserved for project files, relative to other recent files",
                       0.0f,
                       1.0f);
  parm = BLR_def_int(func, "found", 0, 0, INT_MAX, "", "Number of items drawn", 0, INT_MAX);
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "template_recent_projects", "template_recent_projects");
  BLR_def_function_ui_description(func, "Show list of recently opened projects");
  BLR_def_int(func, "rows", 6, 1, INT_MAX, "", "Maximum number of items to show", 1, INT_MAX);
  parm = BLR_def_int(func, "found", 0, 0, INT_MAX, "", "Number of items drawn", 0, INT_MAX);
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "template_project_splash", "template_project_splash");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_ui_description(
      func, "Show the splash artwork of the active project, with buttons to set and clear it");

  func = BLR_def_function(srna, "template_file_select_path", "template_file_select_path");
  BLR_def_function_ui_description(func,
                                  "Item. A text button to set the active file browser path.");
  parm = BLR_def_pointer(
      func, "params", "FileSelectParams", "", "File browser parameters whose path is edited");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);

  func = BLR_def_function(
      srna, "template_event_from_keymap_item", "rna_template_event_from_keymap_item");
  BLR_def_function_ui_description(func, "Display keymap item as icons/text");
  parm = BLR_def_property(func, "item", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(parm, "KeyMapItem");
  BLR_def_property_ui_text(parm, "Item", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  api_ui_item_common_text(func);

  func = BLR_def_function(
      srna, "template_light_linking_collection", "template_light_linking_collection");
  BLR_def_function_ui_description(func,
                                  "Visualization of a content of a light linking collection");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_pointer(func,
                         "context_layout",
                         "UILayout",
                         "",
                         "Layout to set active list element as context properties");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  api_ui_item_rna_common(func);

  func = BLR_def_function(srna, "template_bone_collection_tree", "template_bone_collection_tree");
  BLR_def_function_ui_description(func, "Show bone collections tree");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);

  func = BLR_def_function(
      srna, "template_project_asset_libraries_tree", "template_project_asset_libraries_tree");
  BLR_def_function_ui_description(func, "Show current project's asset library tree");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);

#ifdef WITH_GREASE_PENCIL_EDITOR
  func = BLR_def_function(
      srna, "template_grease_pencil_layer_tree", "template_grease_pencil_layer_tree");
  BLR_def_function_ui_description(func, "View of the active Grease Pencil layer tree");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
#endif

  func = BLR_def_function(srna, "template_node_tree_interface", "template_tree_interface");
  BLR_def_function_ui_description(func, "Show a node tree interface");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_pointer(func,
                         "interface",
                         "NodeTreeInterface",
                         "Node Tree Interface",
                         "Interface of a node tree to display");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);

  func = BLR_def_function(srna, "template_node_inputs", "template_node_inputs");
  BLR_def_function_ui_description(func, "Show a node settings and input socket values");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_pointer(func, "node", "Node", "Node", "Display inputs of this node");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);

#ifdef WITH_SEQUENCER
  func = BLR_def_function(
      srna, "template_compositor_strip_inputs", "template_compositor_strip_inputs");
  BLR_def_function_ui_description(
      func, "Show the compositor node group input values for a compositor effect strip");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_pointer(func, "strip", "Strip", "Strip", "Compositor effect strip");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
#endif

  func = BLR_def_function(srna, "template_asset_shelf_popover", "rna_uiTemplateAssetShelfPopover");
  BLR_def_function_ui_description(func, "Create a button to open an asset shelf in a popover");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  parm = BLR_def_string(func,
                        "asset_shelf",
                        nullptr,
                        0,
                        "",
                        "Identifier of the asset shelf to display (``bl_idname``)");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_string(
      func, "name", nullptr, 0, "", "Optional name to indicate the active asset");
  BLR_def_property_clear_flag(parm, PROP_NEVER_NULL);
  parm = BLR_def_property(func, "icon", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(parm, rna_enum_icon_items);
  BLR_def_property_ui_text(parm, "Icon", "Override automatic icon of the item");
  parm = BLR_def_property(func, "icon_value", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_ui_text(parm, "Icon Value", "Override automatic icon of the item");

  /* A version of `operator` that defines a [Cancel, Confirm] pair of buttons. */
  func = BLR_def_function(srna, "template_popup_confirm", "rna_uiTemplatePopupConfirm");
  api_ui_item_op_common(func);
  parm = BLR_def_string(func,
                        "cancel_text",
                        nullptr,
                        0,
                        "",
                        "Optional text to use for the cancel, not shown when an empty string");
  BLR_def_boolean(func, "cancel_default", false, "", "Cancel button by default");
  BLR_def_function_ui_description(
      func, "Add confirm & cancel buttons into a popup which will close the popup when pressed");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);

  parm = BLR_def_pointer(
      func, "properties", "OperatorProperties", "", "Operator properties to fill in");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "template_shape_key_tree", "ed::object::shapekey::template_tree");
  BLR_def_function_ui_description(func, "Shape Key tree view");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
}

}  // namespace blinder

#endif
