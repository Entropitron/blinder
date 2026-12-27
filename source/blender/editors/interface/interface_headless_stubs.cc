/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edinterface
 *
 * Minimal headless stubs for desktop UI widget/panel/region/template/layout/view2d symbols
 * referenced by remaining editors, RNA, and windowmanager in Blinder headless builds.
 */

#include <memory>
#include <optional>
#include <string>

#include "MEM_guardedalloc.h"

#include "BLD_listBase.h"
#include "BLD_screen_types.h"
#include "BLD_space_types.h"
#include "BLD_userdef_types.h"
#include "BLD_view2d_types.h"

#include "BLD_span.hh"
#include "BLD_string_ref.hh"

#include "BLK_context.hh"
#include "BLK_report.hh"
#include "BLK_screen.hh"

#include "NOD_eval_log.hh"

#include "BLR_access.hh"
#include "BLR_types.hh"

#include "WM_api.hh"
#include "WM_message.hh"
#include "WM_types.hh"

#include "UI_abstract_view.hh"
#include "UI_interface.hh"
#include "UI_interface_c.hh"
#include "UI_interface_icons.hh"
#include "UI_interface_layout.hh"
#include "UI_interface_types.hh"
#include "UI_resources.hh"
#include "UI_string_search.hh"
#include "UI_tree_view.hh"
#include "UI_view2d.hh"

#include "ED_screen.hh"

#include "interface_intern.hh"

namespace blinder::ui {

void block_align_begin(Block *)
{
}

void block_align_end(Block *)
{
}

Block * block_begin(const bContext *, ARegion *, std::string, EmbossType)
{
  return nullptr;
}

void block_bounds_set_centered(Block *, int)
{
}

void block_bounds_set_normal(Block *, int)
{
}

void block_bounds_set_popup(Block *, int, const int[2])
{
}

void block_draw(const bContext *, Block *)
{
}

EmbossType block_emboss_get(Block *)
{
  return {};
}

void block_emboss_set(Block *, EmbossType)
{
}

void block_end(const bContext *, Block *, bool)
{
}

void block_flag_disable(Block *, int)
{
}

void block_flag_enable(Block *, int)
{
}

void block_func_handle_set(Block *, BlockHandleFunc, void *)
{
}

void block_func_set(Block *, ButtonHandleFunc, void *, void *)
{
}

void block_listen(const Block *, const wmRegionListenerParams *)
{
}

void block_lock_clear(Block *)
{
}

void block_lock_set(Block *, bool, const char *)
{
}

void block_set_search_only(Block *, bool)
{
}

void block_theme_style_set(Block *, char)
{
}

void block_to_window_rctf(const ARegion *, const Block *, rctf *, const rctf *)
{
}

void block_translate(Block *, float, float)
{
}

void blocklist_draw(const bContext *, const ListBaseT<Block> *)
{
}

void blocklist_free(const bContext *, ARegion *)
{
}

void blocklist_free_inactive(const bContext *, ARegion *)
{
}

void blocklist_update_view_for_buttons(const bContext *, const ListBaseT<Block> *)
{
}

void blocklist_update_window_matrix(const bContext *, const ListBaseT<Block> *)
{
}

bool button_active_only(const bContext *, ARegion *, Block *, Button *)
{
  return false;
}

const bContextStore * button_context_get(const Button *)
{
  return nullptr;
}

void button_disable(Button *, const char *)
{
}

void button_drawflag_disable(Button *, int)
{
}

PointerRNA * button_extra_operator_icon_add(Button *, const StringRefNull, wm::OpCallContext, int)
{
  return nullptr;
}

void button_flag_disable(Button *, int64_t)
{
}

void button_flag_enable(Button *, int64_t)
{
}

void button_focus_on_enter_event(wmWindow *, Button *)
{
}

void button_func_pushed_state_set(Button *, std::function<bool(const Button &)>)
{
}

void button_func_search_set(Button *, ButtonSearchCreateFn, ButtonSearchUpdateFn, void *, const bool, FreeArgFunc, ButtonHandleFunc, void *)
{
}

void button_func_search_set_results_are_suggestions(Button *, const bool)
{
}

void button_func_search_set_sep_string(Button *, const char *)
{
}

void button_func_set(Button *, std::function<void(bContext &)>)
{
}

void button_func_set(Button *, ButtonHandleFunc, void *, void *)
{
}

void button_func_tooltip_set(Button *, ButtonToolTipFunc, void *, FreeArgFunc)
{
}

void button_number_precision_set(Button *, float)
{
}

void button_number_step_size_set(Button *, float)
{
}

void button_placeholder_set(Button *, const StringRef)
{
}

void button_to_pixelrect(rcti *, const ARegion *, const Block *, const Button *)
{
}

void def_but_icon(Button *, const int, const int64_t)
{
}

void exit()
{
  resources_free();
}

void init()
{
  resources_init();
}

void init_userdef()
{
  style_init();
}

void interface_tag_script_reload()
{
}

void region_message_subscribe(ARegion *, wmMsgBus *)
{
}

void reinit_font()
{
  style_init();
}

void text_button_func_rename_set(Button *, std::function<void(bContext &C, StringRefNull oldname)>)
{
}

Button * uiDefBut(Block *, ButtonTypeWithPointerType, const StringRef, int, int, short, short, void *, float, float, const std::optional<StringRef>)
{
  return nullptr;
}

Button * uiDefButR(Block *, ButtonType, const std::optional<StringRef>, int, int, short, short, PointerRNA *, const StringRefNull, int, float, float, const std::optional<StringRef>)
{
  return nullptr;
}

Button * uiDefIconBut(Block *, ButtonTypeWithPointerType, int, int, int, short, short, void *, float, float, const std::optional<StringRef>)
{
  return nullptr;
}

Button * uiDefIconButR_prop(Block *, ButtonType, int, int, int, short, short, PointerRNA *, PropertyRNA *, int, float, float, const std::optional<StringRef>)
{
  return nullptr;
}

Button * uiDefIconTextBut(Block *, ButtonTypeWithPointerType, int, const StringRef, int, int, short, short, void *, const std::optional<StringRef>)
{
  return nullptr;
}

Button * uiDefIconTextButR(Block *, ButtonType, int, const std::optional<StringRefNull>, int, int, short, short, PointerRNA *, StringRefNull, int, const std::optional<StringRef>)
{
  return nullptr;
}

Button * uiDefSearchBut(Block *, void *, int, int, int, int, short, short, const std::optional<StringRef>)
{
  return nullptr;
}

Button * uiDefSearchButO_ptr(Block *, wmOperatorType *, IDProperty *, void *, int, int, int, int, short, short, const std::optional<StringRef>)
{
  return nullptr;
}

void update_text_styles()
{
}

void region_button_sections_draw(const ARegion *, const int, const ButtonSectionsAlign)
{
}

bool region_button_sections_is_inside_x(const ARegion *, const int)
{
  return false;
}

void draw_roundbox_3fv_alpha(const rctf *, bool, float, const float[3], float)
{
}

void draw_roundbox_3ub_alpha(const rctf *, bool, float, const uchar[3], uchar)
{
}

void draw_roundbox_4fv(const rctf *, bool, float, const float[4])
{
}

void draw_roundbox_4fv_ex(const rctf *, const float[4], const float[4], float, const float[4], float, float)
{
}

void draw_roundbox_aa(const rctf *, bool, float, const float[4])
{
}

void draw_roundbox_corner_set(int)
{
}

void draw_safe_areas(uint, const rctf *, const float[2], const float[2])
{
}

void dropboxes_ui()
{
}

void UI_region_free_active_but_all(bContext *, ARegion *)
{
}

void UI_screen_free_active_but_highlight(const bContext *, bScreen *)
{
}

Button * context_active_but_prop_get(const bContext *, PointerRNA *, PropertyRNA **, int *)
{
  return nullptr;
}

wmOperator * context_active_operator_get(const bContext *)
{
  return nullptr;
}

void popup_handlers_remove_all(bContext *, ListBaseT<wmEventHandler> *)
{
}

void popup_menu_retval_set(const Block *, const int, const bool)
{
}

void refresh_for_srna_unregister(Main *, StructRNA *)
{
}

Button * region_active_but_get(const ARegion *)
{
  return nullptr;
}

Block * region_block_find_mouse_over(const ARegion *, const int[2], bool)
{
  return nullptr;
}

Button * region_but_find_rect_over(const ARegion *, const rcti *)
{
  return nullptr;
}

void region_handlers_add(ListBaseT<wmEventHandler> *)
{
}

bool textbutton_activate_rna(const bContext *, ARegion *, const void *, const char *)
{
  return false;
}

bool textbutton_activate_rna(const bContext *, ARegion *, const void *, const char *, Block &)
{
  return false;
}

std::optional<int2> try_activate_rna_button(bContext *, ARegion *, ActivationButtonState, PointerRNA *, PropertyRNA *, bool, int)
{
  return {};
}

void icon_draw_rect_input(const float, const float, const int, const int, const int, const float, const float, const bool)
{
}

void Item::fixed_size_set(bool)
{
}

Layout & Layout::absolute(bool)
{
  return *this;
}

Block * Layout::block() const
{
  return nullptr;
}

Layout & Layout::box()
{
  return *this;
}

Layout & Layout::column(bool)
{
  return *this;
}

Layout & Layout::column(bool, const StringRef)
{
  return *this;
}

Layout & Layout::column_flow(int, bool)
{
  return *this;
}

const PointerRNA * Layout::context_ptr_get(const StringRef, const StructRNA *) const
{
  return nullptr;
}

void Layout::context_ptr_set(StringRef, const PointerRNA *)
{
}

void Layout::context_string_set(StringRef, StringRef)
{
}

void Layout::decorator(PointerRNA *, const std::optional<StringRefNull>, int)
{
}

EmbossType Layout::emboss() const
{
  return {};
}

void Layout::emboss_set(EmbossType)
{
}

Layout & Layout::grid_flow(bool, int, bool, bool, bool)
{
  return *this;
}

void Layout::label(const StringRef, int)
{
}

void Layout::label_markdown(const StringRef)
{
}

void Layout::label_multiline(StringRefNull, int, FontStyleAlign, int)
{
}

void Layout::link(const StringRef, const StringRef, int)
{
}

LayoutDirection Layout::local_direction() const
{
  return {};
}

void Layout::menu(MenuType *, const std::optional<StringRef>, int)
{
}

void Layout::menu(const StringRef, const std::optional<StringRef>, int)
{
}

void Layout::menu_contents(const StringRef)
{
}

void Layout::menu_fn(const StringRefNull, int, MenuCreateFunc, void *)
{
}

void Layout::menu_fn_argN_free(const StringRefNull, int, MenuCreateFunc, void *)
{
}

Layout & Layout::menu_pie()
{
  return *this;
}

PointerRNA Layout::op(const StringRefNull, const std::optional<StringRef>, int)
{
  return {};
}

PointerRNA Layout::op(const StringRefNull, const std::optional<StringRef>, int, wm::OpCallContext, const eUI_Item_Flag)
{
  return {};
}

PointerRNA Layout::op(wmOperatorType *, const std::optional<StringRef>, int)
{
  return {};
}

PointerRNA Layout::op(wmOperatorType *, std::optional<StringRef>, const int, const wm::OpCallContext, const eUI_Item_Flag)
{
  return {};
}

void Layout::op_enum(const StringRefNull, const StringRefNull)
{
}

void Layout::op_enum(const StringRefNull, const StringRefNull, IDProperty *, wm::OpCallContext, eUI_Item_Flag, const int)
{
}

PointerRNA Layout::op_menu_enum(const bContext *, wmOperatorType *, const StringRefNull, std::optional<StringRefNull>, int)
{
  return {};
}

PointerRNA Layout::op_menu_hold(wmOperatorType *, std::optional<StringRef>, int, const wm::OpCallContext, const eUI_Item_Flag, const char *)
{
  return {};
}

wm::OpCallContext Layout::operator_context() const
{
  return {};
}

void Layout::operator_context_set(wm::OpCallContext)
{
}

Layout & Layout::overlap()
{
  return *this;
}

PanelLayout Layout::panel(const bContext *, const StringRef, const bool)
{
  return PanelLayout{nullptr, nullptr};
}

Layout * Layout::panel(const bContext *, const StringRef, const bool, const StringRef)
{
  return nullptr;
}

PanelLayout Layout::panel_prop(const bContext *, PointerRNA *, const StringRefNull)
{
  return PanelLayout{nullptr, nullptr};
}

Layout * Layout::panel_prop(const bContext *, PointerRNA *, const StringRefNull, const StringRef)
{
  return nullptr;
}

PanelLayout Layout::panel_prop_with_bool_header(const bContext *, PointerRNA *, const StringRefNull, PointerRNA *, const StringRefNull, const std::optional<StringRef>)
{
  return PanelLayout{nullptr, nullptr};
}

void Layout::popover(const bContext *, const StringRef, std::optional<StringRef>, int, PopupAttachDirection)
{
}

void Layout::popover_group(bContext *, int, int, const char *, const char *)
{
}

void Layout::progress_indicator(const char *, const float, const ButProgressType)
{
}

void Layout::prop(PointerRNA *, PropertyRNA *, int, int, eUI_Item_Flag, const std::optional<StringRef>, int, const std::optional<StringRef>)
{
}

void Layout::prop(PointerRNA *, const StringRefNull, const eUI_Item_Flag, const std::optional<StringRef>, int)
{
}

void Layout::prop_enum(PointerRNA *, PropertyRNA *, int, const std::optional<StringRefNull>, int)
{
}

void Layout::prop_menu_enum(PointerRNA *, PropertyRNA *, const std::optional<StringRefNull>, int)
{
}

void Layout::prop_search(PointerRNA *, PropertyRNA *, PointerRNA *, PropertyRNA *, PropertyRNA *, const std::optional<StringRefNull>, int, bool)
{
}

void Layout::prop_search(PointerRNA *, const StringRefNull, PointerRNA *, const StringRefNull, const std::optional<StringRefNull>, int)
{
}

void Layout::prop_tabs_enum(bContext *, PointerRNA *, PropertyRNA *, PointerRNA *, PropertyRNA *, bool, EnumTabExpand)
{
}

void Layout::prop_with_menu(PointerRNA *, PropertyRNA *, int, int, const eUI_Item_Flag, const std::optional<StringRefNull>, int, const char *)
{
}

void Layout::prop_with_menu(PointerRNA *, const StringRefNull, const eUI_Item_Flag, const std::optional<StringRefNull>, int, const char *)
{
}

void Layout::prop_with_popover(PointerRNA *, PropertyRNA *, int, int, const eUI_Item_Flag, const std::optional<StringRefNull>, int, const char *)
{
}

void Layout::props_enum(PointerRNA *, const StringRefNull)
{
}

Panel * Layout::root_panel() const
{
  return nullptr;
}

Layout & Layout::row(bool)
{
  return *this;
}

Layout & Layout::row(bool, const StringRef)
{
  return *this;
}

void Layout::separator(float, const LayoutSeparatorType)
{
}

void Layout::separator_spacer()
{
}

Layout & Layout::split(float, bool)
{
  return *this;
}

void Layout::textbox(const bContext *, PointerRNA *, StringRefNull, std::optional<StringRefNull>, std::optional<StringRefNull>, const int)
{
}

void Layout::textbox_with_state(PointerRNA *, StringRefNull, TextboxState *, std::optional<StringRefNull>, std::optional<StringRefNull>)
{
}

bool Layout::use_property_decorate() const
{
  return false;
}

void Layout::use_property_decorate_set(bool)
{
}

bool Layout::use_property_split() const
{
  return false;
}

void Layout::use_property_split_set(bool)
{
}

bool block_apply_search_filter(Block *, const char *)
{
  return false;
}

Item::Item(ItemType type) : type_(type) {}

Layout::Layout(ItemType type, LayoutRoot *root) : Item(type), root_(root) {}

void Layout::estimate_impl() {}
void Layout::resolve_impl() {}
void Layout::resolve_dynamic_height() {}

void Layout::prop_enum(PointerRNA *,
                       PropertyRNA *,
                       const char *,
                       std::optional<StringRefNull>,
                       int)
{
}

std::optional<DropLocation> DropTargetInterface::choose_drop_location(const ARegion &,
                                                                      const wmEvent &) const
{
  return std::nullopt;
}

AbstractTreeView *block_add_view(Block &, StringRef, std::unique_ptr<AbstractTreeView>)
{
  return nullptr;
}

static Layout &dummy_layout()
{
  static Layout layout(ItemType{}, nullptr);
  return layout;
}

Layout & block_layout(Block *, LayoutDirection, LayoutType, int, int, int, int, int, const uiStyle *)
{
  return dummy_layout();
}

void block_layout_free(Block *)
{
}

int2 block_layout_resolve(Block *)
{
  return {};
}

void block_layout_set_current(Block *, Layout *)
{
}

std::string layout_introspect(Layout *)
{
  return {};
}

void layout_list_set_labels_active(Layout *)
{
}

void menutype_draw(bContext *, MenuType *, Layout *)
{
}

Button * uiItemL_ex(Layout *, const StringRef, int, const bool, const bool)
{
  return nullptr;
}

Layout * uiItemsAlertBox(Block *, const uiStyle *, const int, const AlertIcon, const int)
{
  return nullptr;
}

Layout * uiItemsAlertBox(Block *, const int, const AlertIcon)
{
  return nullptr;
}

bool uiLayoutEndsWithPanelHeader(const Layout &)
{
  return false;
}

void uiLayoutListItemAddPadding(Layout *)
{
}

int uiLayoutListItemPaddingWidth()
{
  return {};
}

void uiLayoutSetTooltipFunc(Layout *, ButtonToolTipFunc, void *, CopyArgFunc, FreeArgFunc)
{
}

void drop_color_copy(bContext *, wmDrag *, wmDropBox *)
{
}

bool drop_color_poll(bContext *, wmDrag *, const wmEvent *)
{
  return false;
}

void keymap_ui(wmKeyConfig *)
{
}

void operatortypes_ui()
{
}

void list_panel_unique_str(Panel *, char *)
{
}

Panel * panel_begin(ARegion *, ListBaseT<Panel> *, Block *, PanelType *, Panel *, bool *)
{
  return nullptr;
}

const char * panel_category_active_get(ARegion *, bool)
{
  return nullptr;
}

void panel_category_active_set(ARegion *, const char *)
{
}

void panel_category_add(ARegion *, const char *, int)
{
}

void panel_category_clear_all(ARegion *)
{
}

PanelCategoryDyn * panel_category_find(const ARegion *, const char *)
{
  return nullptr;
}

void panel_category_index_active_set(ARegion *, const int)
{
}

int panel_category_index_find(ARegion *, const char *)
{
  return {};
}

bool panel_category_is_visible(const ARegion *)
{
  return false;
}

void panel_category_show_tab(const bContext &, ARegion *, StringRef)
{
}

void panel_category_tabs_draw_all(const bContext *, ARegion *, const char *)
{
}

bool panel_category_tabs_is_visible(const ARegion *)
{
  return false;
}

void panel_context_pointer_set(Panel *, const char *, PointerRNA *)
{
}

PointerRNA * panel_custom_data_get(const Panel *)
{
  return nullptr;
}

void panel_end(Panel *, int, int)
{
}

Panel * panel_find_by_type(ListBaseT<Panel> *, const PanelType *)
{
  return nullptr;
}

void panel_header_buttons_begin(Panel *)
{
}

void panel_header_buttons_end(Panel *)
{
}

bool panel_is_active(const Panel *)
{
  return false;
}

bool panel_is_closed(const Panel *)
{
  return false;
}

bool panel_is_dragging(const Panel *)
{
  return false;
}

void panel_label_offset(const Block *, int *, int *)
{
}

bool panel_matches_search_filter(const Panel *)
{
  return false;
}

bool panel_should_show_background(const ARegion *, const PanelType *)
{
  return false;
}

int panel_size_y(const Panel *)
{
  return {};
}

void panel_stop_animation(const bContext *, Panel *)
{
}

void panels_begin(const bContext *, ARegion *)
{
}

void panels_do_after_block_layout_fns(const bContext *, ARegion *)
{
}

void panels_draw(const bContext *, ARegion *)
{
}

void panels_end(const bContext *, ARegion *, int *, int *)
{
}

void panels_free_instanced(const bContext *, ARegion *)
{
}

PointerRNA * region_panel_custom_data_under_cursor(const bContext *, const wmEvent *)
{
  return nullptr;
}

bool region_panels_fits_only_categories(const ARegion *)
{
  return false;
}

bool block_has_active_default_button(const Block *)
{
  return false;
}

uiList * uilist_find_mouse_over(const ARegion *, const wmEvent *)
{
  return nullptr;
}

ARegionType * ED_area_type_hud(int)
{
  ARegionType *art = MEM_new_zeroed<ARegionType>("spacetype hud region");
  art->regionid = RGN_TYPE_HUD;
  return art;
}

void ED_area_type_hud_clear(wmWindowManager *, ScrArea *)
{
}

void ED_area_type_hud_ensure(bContext *, ScrArea *)
{
}

ARegion * ED_area_type_hud_redo_region_find(const ScrArea *, const ARegion *)
{
  return nullptr;
}

PieMenu * pie_menu_begin(bContext *, const char *, int, const wmEvent *)
{
  return nullptr;
}

void pie_menu_end(bContext *, PieMenu *)
{
}

wmOperatorStatus pie_menu_invoke(bContext *, const char *, const wmEvent *)
{
  return {};
}

Layout * pie_menu_layout(PieMenu *)
{
  return nullptr;
}

void popup_block_close(bContext *, wmWindow *, Block *)
{
}

void popup_block_ex(bContext *, BlockCreateFunc, BlockHandleFunc, BlockCancelFunc, void *, wmOperator *)
{
}

void popup_block_invoke(bContext *, BlockCreateFunc, void *, FreeArgFunc, StructRNA *)
{
}

void popup_block_invoke_ex(bContext *, BlockCreateFunc, void *, FreeArgFunc, const bool, StructRNA *)
{
}

bool popup_block_name_exists(const bScreen *, const StringRef)
{
  return false;
}

bool popup_block_template_confirm_is_supported(const Block *)
{
  return false;
}

void popup_block_template_confirm_op(Layout *, wmOperatorType *, const std::optional<StringRef>, const std::optional<StringRef>, const int, bool, PointerRNA *)
{
}

PopupMenu * popup_menu_begin(bContext *, const char *, int)
{
  return nullptr;
}

void popup_menu_end(bContext *, PopupMenu *)
{
}

wmOperatorStatus popup_menu_invoke(bContext *, const char *, ReportList *)
{
  return {};
}

Layout * popup_menu_layout(PopupMenu *)
{
  return nullptr;
}

void popup_menu_reports(bContext *, ReportList *)
{
}

Popover * popover_begin(bContext *, int, bool, bool)
{
  return nullptr;
}

void popover_end(bContext *, Popover *, wmKeyMap *)
{
}

Layout * popover_layout(Popover *)
{
  return nullptr;
}

wmOperatorStatus popover_panel_invoke(bContext *, const char *, bool, bool, ReportList *)
{
  return {};
}

void alert(bContext *, const StringRef, const StringRef, const AlertIcon, const bool)
{
}

void popup_dummy_panel_set(ARegion *, Block *, StringRef)
{
}

int searchbox_size_x()
{
  return {};
}

int searchbox_size_y()
{
  return {};
}

bool asset_shelf_popover_invoke(bContext &, StringRef, ReportList &)
{
  return false;
}

void template_asset_shelf_popover(Layout &, const bContext &, const StringRefNull, const StringRef, const int)
{
}

void attribute_search_add_items(StringRef, const bool, Span<const nodes::eval_log::GeometryAttributeInfo *>, SearchItems *, const bool)
{
}

void template_bone_collection_tree(Layout *, bContext *)
{
}

void template_cache_file(Layout *, const bContext *, PointerRNA *, const StringRefNull)
{
}

bool template_cache_file_pointer(PointerRNA *, const StringRefNull, PointerRNA *)
{
  return false;
}

void template_cache_file_time_settings(Layout *, PointerRNA *)
{
}

void template_cache_file_velocity(Layout *, PointerRNA *)
{
}

void template_uilist_flags(Layout *, const bContext *, PointerRNA *)
{
}

void template_colormanaged_view_settings(Layout *, bContext *, PointerRNA *, const StringRefNull)
{
}

void template_colorspace_settings(Layout *, PointerRNA *, const StringRefNull)
{
}

void template_color_picker(Layout *, PointerRNA *, const StringRefNull, bool, bool, bool, bool)
{
}

void template_crypto_picker(Layout *, PointerRNA *, const StringRefNull, int)
{
}

void template_palette(Layout *, PointerRNA *, const StringRefNull)
{
}

void template_color_ramp(Layout *, PointerRNA *, const StringRefNull, bool)
{
}

void template_component_menu(Layout *, PointerRNA *, const StringRefNull, const StringRef)
{
}

void template_constraint_header(Layout *, PointerRNA *)
{
}

void template_constraints(Layout *, bContext *, bool)
{
}

void template_curve_mapping(Layout *, PointerRNA *, const StringRefNull, int, bool, bool, bool, bool, bool)
{
}

void template_curve_profile(Layout *, PointerRNA *, const StringRefNull)
{
}

bool template_event_from_keymap_item(Layout *, const StringRefNull, const wmKeyMapItem *, bool)
{
  return false;
}

int template_status_bar_modal_item(Layout *, wmOperator *, const wmKeyMap *, const EnumPropertyItem *)
{
  return {};
}

void template_filepath(Layout *, const bContext *, PointerRNA *, const StringRefNull, const char *, const char *, const std::optional<StringRef>, const std::optional<StringRef>, const bool)
{
}

void grease_pencil_layer_search_add_items(const StringRef, const Span<const std::string *>, SearchItems &, const bool)
{
}

void template_icon(Layout *, int, float)
{
}

void template_icon_view(Layout *, PointerRNA *, const StringRefNull, bool, float, float)
{
}

ID * context_active_but_get_tab_ID(bContext *)
{
  return nullptr;
}

void context_active_but_prop_get_templateID(const bContext *, PointerRNA *, PropertyRNA **)
{
}

void template_ID_session_uid(Layout &, bContext *, PointerRNA *, const StringRefNull, short)
{
}

void template_action(Layout *, const bContext *, ID *, const char *, const char *, const std::optional<StringRef>)
{
}

void template_any_id(Layout *, PointerRNA *, const StringRefNull, const StringRefNull, const std::optional<StringRef>)
{
}

void template_greasepencil_color_preview(Layout *, bContext *, PointerRNA *, const StringRefNull, int, int, float, int)
{
}

void template_id(Layout *, const bContext *, PointerRNA *, const StringRefNull, const char *, const char *, const char *, int, const bool, const std::optional<StringRef>)
{
}

void template_id_preview(Layout *, bContext *, PointerRNA *, const StringRefNull, const char *, const char *, const char *, int, int, int, const bool)
{
}

void template_id_tabs(Layout *, bContext *, PointerRNA *, const StringRefNull, const char *, const char *, int)
{
}

void uiTemplateKeymapItemProperties(Layout *, PointerRNA *)
{
}

void template_layers(Layout *, PointerRNA *, const StringRefNull, PointerRNA *, const char *, int)
{
}

void template_light_linking_collection(Layout *, bContext *, Layout *, PointerRNA *, const StringRefNull)
{
}

void template_uilist(Layout *, const bContext *, const char *, const char *, PointerRNA *, const StringRefNull, PointerRNA *, const StringRefNull, const char *, int, int, int, enum TemplateListFlags)
{
}

bool uilist_item_index_is_filtered_visible(const uiList *, const int)
{
  return false;
}

void uilisttypes_ui()
{
}

void template_matrix(Layout *, PointerRNA *, const StringRefNull)
{
}

void template_modifiers(Layout *, bContext *)
{
}

void template_node_inputs(Layout *, bContext *, PointerRNA *)
{
}

void template_tree_interface(Layout *, const bContext *, PointerRNA *)
{
}

void template_collection_importer(Layout *, bContext *)
{
}

void uiTemplateOperatorPropertyButs(const bContext *, Layout *, wmOperator *, eButLabelAlign, short)
{
}

void template_preview(Layout *, bContext *, ID *, bool, ID *, MTex *, const char *)
{
}

void template_project_asset_libraries_tree(Layout *, bContext *)
{
}

void template_project_splash(Layout *, bContext *)
{
}

int template_recent_files(Layout *, int, const RecentFilesFilter, const float)
{
  return {};
}

int template_recent_projects(Layout *, int)
{
  return {};
}

void template_running_jobs(Layout *, bContext *)
{
}

void template_scene_compositor_effects(Layout *, bContext *)
{
}

void template_histogram(Layout *, PointerRNA *, const StringRefNull)
{
}

void template_vectorscope(Layout *, PointerRNA *, const StringRefNull)
{
}

void template_waveform(Layout *, PointerRNA *, const StringRefNull)
{
}

void template_search(Layout *, const bContext *, PointerRNA *, const StringRefNull, PointerRNA *, const char *, const char *, const char *, const std::optional<StringRef>)
{
}

void template_search_preview(Layout *, bContext *, PointerRNA *, const StringRefNull, PointerRNA *, const char *, const char *, const char *, const int, const int, const std::optional<StringRef>)
{
}

void button_func_menu_search(Button *, const char *)
{
}

void uiTemplateMenuSearch(Layout *)
{
}

void button_func_operator_search(Button *)
{
}

void uiTemplateOperatorSearch(Layout *)
{
}

void uiTemplateInputStatus(Layout *, bContext *)
{
}

void uiTemplateReportsBanner(Layout *, bContext *)
{
}

void uiTemplateStatusInfo(Layout *, bContext *)
{
}

void template_strip_modifiers(Layout *, bContext *)
{
}

void template_file_select_path(Layout *, bContext *, FileSelectParams *)
{
}

void template_header(Layout *, bContext *)
{
}

void template_node_socket(Layout *, bContext *, const float[4])
{
}

void template_path_builder(Layout *, PointerRNA *, const StringRefNull, PointerRNA *, const std::optional<StringRefNull>)
{
}

void invalidate_text_wrap_cache(const ARegion &)
{
}

std::optional<std::string> button_online_manual_id_from_active(const bContext *)
{
  return {};
}

int calc_float_precision(int prec, double /*value*/)
{
  return prec;
}

int icon_from_id(const ID *)
{
  return {};
}

AutoPropButsReturn uiDefAutoButsRNA(Layout *, PointerRNA *, bool (*)(PointerRNA *ptr, PropertyRNA *prop, void *user_data), void *, PropertyRNA *, const eButLabelAlign, const bool)
{
  return {};
}

AbstractGridView * block_add_view(Block &, StringRef, std::unique_ptr<AbstractGridView>)
{
  return nullptr;
}

AbstractView * block_view_find_matching_in_old_block(const Block &, const AbstractView &)
{
  return nullptr;
}

void block_view_persistent_state_restore(const ARegion &, const Block &, AbstractView &)
{
}

AbstractViewItem * region_views_find_item_at(const ARegion &, const int[2])
{
  return nullptr;
}

void draw_widget_scroll(uiWidgetColors *, const rcti *, const rcti *, int)
{
}

Vector<StringRef> text_clip_multiline_middle(const uiFontStyle *, const char *, char *, const size_t, const float, const int)
{
  return {};
}

void widgetbase_draw_cache_flush()
{
}

float view2d_grid_resolution_x(const View2D *, const Scene *, const bool)
{
  return {};
}

float view2d_grid_resolution_y__values(const View2D *, const int)
{
  return {};
}

void view2d_edge_pan_apply(bContext *, View2DEdgePanData *, const int[2])
{
}

void view2d_edge_pan_apply_event(bContext *, View2DEdgePanData *, const wmEvent *)
{
}

void view2d_edge_pan_cancel(bContext *, View2DEdgePanData *)
{
}

void view2d_edge_pan_init(bContext *, View2DEdgePanData *, float, float, float, float, float, float)
{
}

bool view2d_edge_pan_poll(bContext *)
{
  return false;
}

void ED_keymap_view2d(wmKeyConfig *)
{
}

void ED_operatortypes_view2d()
{
}

ARegion *tooltip_create_from_gizmo(bContext *, wmGizmo *)
{
  return nullptr;
}

void template_collection_exporters(Layout *, bContext *)
{
}

namespace string_search {

void read_recent_searches_file()
{
}

void write_recent_searches_file()
{
}

}  // namespace string_search

}  // namespace blinder::ui
