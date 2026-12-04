/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLD_screen_types.h"

#include "BLDT_translation.hh"

#include "BLK_file_handler.hh"
#include "BLK_preferences.h"
#include "BLK_screen.hh"

#include "BLR_define.hh"

#include "BLR_enum_types.hh"
#include "rna_internal.hh"

#include "UI_interface.hh"
#include "UI_interface_c.hh"
#include "UI_interface_layout.hh"

#include "WM_toolsystem.hh"
#include "WM_types.hh"

namespace blinder {

/* see WM_types.hh */
using wmOpCallContext = wm::OpCallContext;

/* clang-format off */
const EnumPropertyItem rna_enum_operator_context_items[] = {
    {int(wmOpCallContext::InvokeDefault), "INVOKE_DEFAULT", 0, "Invoke Default", ""},
    {int(wmOpCallContext::InvokeRegionWin), "INVOKE_REGION_WIN", 0, "Invoke Region Window", ""},
    {int(wmOpCallContext::InvokeRegionChannels), "INVOKE_REGION_CHANNELS", 0, "Invoke Region Channels", ""},
    {int(wmOpCallContext::InvokeRegionPreview), "INVOKE_REGION_PREVIEW", 0, "Invoke Region Preview", ""},
    {int(wmOpCallContext::InvokeArea), "INVOKE_AREA", 0, "Invoke Area", ""},
    {int(wmOpCallContext::InvokeScreen), "INVOKE_SCREEN", 0, "Invoke Screen", ""},
    {int(wmOpCallContext::ExecDefault), "EXEC_DEFAULT", 0, "Exec Default", ""},
    {int(wmOpCallContext::ExecRegionWin), "EXEC_REGION_WIN", 0, "Exec Region Window", ""},
    {int(wmOpCallContext::ExecRegionChannels), "EXEC_REGION_CHANNELS", 0, "Exec Region Channels", ""},
    {int(wmOpCallContext::ExecRegionPreview), "EXEC_REGION_PREVIEW", 0, "Exec Region Preview", ""},
    {int(wmOpCallContext::ExecArea), "EXEC_AREA", 0, "Exec Area", ""},
    {int(wmOpCallContext::ExecScreen), "EXEC_SCREEN", 0, "Exec Screen", ""},
    {0, nullptr, 0, nullptr, nullptr},
};
/* clang-format on */

const EnumPropertyItem rna_enum_uilist_layout_type_items[] = {
    {UILST_LAYOUT_DEFAULT, "DEFAULT", 0, "Default Layout", "Use the default, multi-rows layout"},
    {UILST_LAYOUT_COMPACT, "COMPACT", 0, "Compact Layout", "Use the compact, single-row layout"},
    {0, nullptr, 0, nullptr, nullptr},
};

}  // namespace blinder

#ifdef BLR_RUNTIME

#  include "MEM_guardedalloc.h"

#  include "BLD_space_types.h"

#  include "BLR_access.hh"

#  include "BLI_dynstr.hh"
#  include "BLI_listbase.hh"
#  include "BLI_string.hh"
#  include "BLI_string_utf8.hh"

#  include "BLK_context.hh"
#  include "BLK_main.hh"
#  include "BLK_report.hh"
#  include "BLK_screen.hh"


#  include "WM_api.hh"

namespace blinder {

using ui::Layout;

static ARegionType *region_type_find(ReportList *reports, int space_type, int region_type)
{
  SpaceType *st;
  ARegionType *art;

  st = BLK_spacetype_from_id(space_type);

  for (art = (st) ? st->regiontypes.first() : nullptr; art; art = art->next) {
    if (art->regionid == region_type) {
      break;
    }
  }

  /* region type not found? abort */
  if (art == nullptr) {
    BLK_report(reports, RPT_ERROR, "Region not found in space type");
    return nullptr;
  }

  return art;
}

/* Panel */

static bool panel_poll(const bContext *C, PanelType *pt)
{
  extern FunctionRNA *rna_Panel_poll_func;

  ParameterList list;
  FunctionRNA *func;
  void *ret;
  bool visible;

  PointerRNA ptr = BLR_pointer_create_discrete(nullptr, pt->rna_ext.srna, nullptr); /* dummy */
  func = rna_Panel_poll_func; /* BLR_struct_find_function(&ptr, "poll"); */

  BLR_parameter_list_create(&list, &ptr, func);
  BLR_parameter_set_lookup(&list, "context", &C);
  pt->rna_ext.call(const_cast<bContext *>(C), &ptr, func, &list);

  BLR_parameter_get_lookup(&list, "visible", &ret);
  visible = *static_cast<bool *>(ret);

  BLR_parameter_list_free(&list);

  return visible;
}

static void panel_draw(const bContext *C, Panel *panel)
{
  extern FunctionRNA *rna_Panel_draw_func;

  ParameterList list;
  FunctionRNA *func;

  PointerRNA ptr = BLR_pointer_create_discrete(
      &CTX_wm_screen(C)->id, panel->type->rna_ext.srna, panel);
  func = rna_Panel_draw_func; /* BLR_struct_find_function(&ptr, "draw"); */

  BLR_parameter_list_create(&list, &ptr, func);
  BLR_parameter_set_lookup(&list, "context", &C);
  panel->type->rna_ext.call(const_cast<bContext *>(C), &ptr, func, &list);

  BLR_parameter_list_free(&list);
}

static void panel_draw_header(const bContext *C, Panel *panel)
{
  extern FunctionRNA *rna_Panel_draw_header_func;

  ParameterList list;
  FunctionRNA *func;

  PointerRNA ptr = BLR_pointer_create_discrete(
      &CTX_wm_screen(C)->id, panel->type->rna_ext.srna, panel);
  func = rna_Panel_draw_header_func; /* BLR_struct_find_function(&ptr, "draw_header"); */

  BLR_parameter_list_create(&list, &ptr, func);
  BLR_parameter_set_lookup(&list, "context", &C);
  panel->type->rna_ext.call(const_cast<bContext *>(C), &ptr, func, &list);

  BLR_parameter_list_free(&list);
}

static void panel_draw_header_preset(const bContext *C, Panel *panel)
{
  extern FunctionRNA *rna_Panel_draw_header_preset_func;

  ParameterList list;
  FunctionRNA *func;

  PointerRNA ptr = BLR_pointer_create_discrete(
      &CTX_wm_screen(C)->id, panel->type->rna_ext.srna, panel);
  func = rna_Panel_draw_header_preset_func;

  BLR_parameter_list_create(&list, &ptr, func);
  BLR_parameter_set_lookup(&list, "context", &C);
  panel->type->rna_ext.call(const_cast<bContext *>(C), &ptr, func, &list);

  BLR_parameter_list_free(&list);
}

static void panel_type_clear_recursive(Panel *panel, const PanelType *type)
{
  if (panel->type == type) {
    panel->type = nullptr;
  }

  for (Panel &child_panel : panel->children) {
    panel_type_clear_recursive(&child_panel, type);
  }
}

static bool rna_Panel_unregister(Main *bmain, StructRNA *type)
{
  ARegionType *art;
  PanelType *pt = static_cast<PanelType *>(BLR_struct_blender_type_get(type));

  if (!pt) {
    return false;
  }
  if (!(art = region_type_find(nullptr, pt->space_type, pt->region_type))) {
    return false;
  }

  ui::refresh_for_srna_unregister(bmain, type);
  BLR_struct_free_extension(type, &pt->rna_ext);
  BLR_struct_free(&BLR_blender_rna_get(), type);

  if (pt->parent) {
    LinkData *link = static_cast<LinkData *>(
        BLI_findptr(&pt->parent->children, pt, offsetof(LinkData, data)));
    BLI_freelinkN(&pt->parent->children, link);
  }

  WM_paneltype_remove(pt);

  for (LinkData &link : pt->children) {
    PanelType *child_pt = static_cast<PanelType *>(link.data);
    child_pt->parent = nullptr;
  }

  for (bScreen &screen : bmain->screens) {
    for (ScrArea &area : screen.areabase) {
      for (SpaceLink &sl : area.spacedata) {
        ListBaseT<ARegion> *regionbase = (&sl == area.spacedata.first()) ? &area.regionbase :
                                                                           &sl.regionbase;
        for (ARegion &region : *regionbase) {
          for (Panel &panel : region.panels) {
            panel_type_clear_recursive(&panel, pt);
          }
          /* The unregistered panel might have had a template that added instanced panels,
           * so remove them just in case. They can be re-added on redraw anyway. */
          ui::panels_free_instanced(nullptr, &region);
        }
      }
    }
  }

  pt->children.free_no_destruct();
  BLI_freelinkN(&art->paneltypes, pt);

  /* update while blender is running */
  WM_main_add_notifier(NC_WINDOW, nullptr);
  return true;
}

static StructRNA *rna_Panel_register(Main *bmain,
                                     ReportList *reports,
                                     void *data,
                                     const char *identifier,
                                     StructValidateFunc validate,
                                     StructCallbackFunc call,
                                     StructFreeFunc free)
{
  const char *error_prefix = RPT_("Registering panel class:");
  ARegionType *art;
  PanelType *pt, *parent = nullptr, dummy_pt = {nullptr};
  Panel dummy_panel = {nullptr};
  bool have_function[4];
  size_t over_alloc = 0; /* Warning, if this becomes a mess, we better do another allocation. */
  char _panel_descr[BLR_DYN_DESCR_MAX];
  size_t description_size = 0;

  /* setup dummy panel & panel type to store static properties in */
  dummy_panel.type = &dummy_pt;
  _panel_descr[0] = '\0';
  dummy_panel.type->description = _panel_descr;
  PointerRNA dummy_panel_ptr = BLR_pointer_create_discrete(nullptr, BLR_Panel, &dummy_panel);

  /* We have to set default context! Else we get a void string... */
  STRNCPY(dummy_pt.translation_context, BLDT_I18NCONTEXT_DEFAULT_BPYRNA);

  /* validate the python class */
  if (validate(&dummy_panel_ptr, data, have_function) != 0) {
    return nullptr;
  }

  if (strlen(identifier) >= sizeof(dummy_pt.idname)) {
    BLK_reportf(reports,
                RPT_ERROR,
                "%s '%s' is too long, maximum length is %d",
                error_prefix,
                identifier,
                int(sizeof(dummy_pt.idname)));
    return nullptr;
  }

  if (!(art = region_type_find(reports, dummy_pt.space_type, dummy_pt.region_type))) {
    return nullptr;
  }

  if (BLK_regiontype_uses_categories(art)) {
    if (dummy_pt.category[0] == '\0') {
      /* Use a fallback, otherwise an empty value will draw the panel in every category. */
      STRNCPY(dummy_pt.category, PNL_CATEGORY_FALLBACK);
#  ifndef NDEBUG
      printf("%s '%s' misses category, please update the script\n", error_prefix, dummy_pt.idname);
#  endif
    }
  }
  else {
    if (dummy_pt.category[0] != '\0') {
      if ((1 << dummy_pt.space_type) & WM_TOOLSYSTEM_SPACE_MASK) {
        BLK_reportf(reports,
                    RPT_ERROR,
                    "%s '%s' has category '%s'",
                    error_prefix,
                    dummy_pt.idname,
                    dummy_pt.category);
        return nullptr;
      }
    }
  }

  /* check if we have registered this panel type before, and remove it */
  for (pt = art->paneltypes.first(); pt; pt = pt->next) {
    if (STREQ(pt->idname, dummy_pt.idname)) {
      PanelType *pt_next = pt->next;
      StructRNA *srna = pt->rna_ext.srna;
      if (srna) {
        BLK_reportf(reports,
                    RPT_INFO,
                    "%s '%s', bl_idname '%s' has been registered before, unregistering previous",
                    error_prefix,
                    identifier,
                    dummy_pt.idname);
        if (!rna_Panel_unregister(bmain, srna)) {
          BLK_reportf(reports,
                      RPT_ERROR,
                      "%s '%s', bl_idname '%s' could not be unregistered",
                      error_prefix,
                      identifier,
                      dummy_pt.idname);
        }
      }
      else {
        BLI_freelinkN(&art->paneltypes, pt);
      }

      /* The order of panel types will be altered on re-registration. */
      if (dummy_pt.parent_id[0] && (parent == nullptr)) {
        for (pt = pt_next; pt; pt = pt->next) {
          if (STREQ(pt->idname, dummy_pt.parent_id)) {
            parent = pt;
            break;
          }
        }
      }

      break;
    }

    if (dummy_pt.parent_id[0] && STREQ(pt->idname, dummy_pt.parent_id)) {
      parent = pt;
    }
  }

  if (!BLR_struct_available_or_report(reports, dummy_pt.idname)) {
    return nullptr;
  }
  if (!BLR_struct_bl_idname_ok_or_report(reports, dummy_pt.idname, "_PT_")) {
    return nullptr;
  }
  if (dummy_pt.parent_id[0] && !parent) {
    BLK_reportf(reports,
                RPT_ERROR,
                "%s parent '%s' for '%s' not found",
                error_prefix,
                dummy_pt.parent_id,
                dummy_pt.idname);
    return nullptr;
  }

  /* create a new panel type */
  if (_panel_descr[0]) {
    description_size = strlen(_panel_descr) + 1;
    over_alloc += description_size;
  }
  pt = static_cast<PanelType *>(
      MEM_new_zeroed(sizeof(PanelType) + over_alloc, "Python buttons panel"));
  memcpy(pt, &dummy_pt, sizeof(dummy_pt));

  if (_panel_descr[0]) {
    char *buf = reinterpret_cast<char *>(pt + 1);
    memcpy(buf, _panel_descr, description_size);
    pt->description = buf;
  }
  else {
    pt->description = nullptr;
  }

  pt->rna_ext.srna = BLR_def_struct_ptr(&BLR_blender_rna_get(), pt->idname, BLR_Panel);
  BLR_def_struct_translation_context(pt->rna_ext.srna, pt->translation_context);
  pt->rna_ext.data = data;
  pt->rna_ext.call = call;
  pt->rna_ext.free = free;
  BLR_struct_blender_type_set(pt->rna_ext.srna, pt);
  BLR_def_struct_flag(pt->rna_ext.srna, STRUCT_NO_IDPROPERTIES);

  pt->poll = (have_function[0]) ? panel_poll : nullptr;
  pt->draw = (have_function[1]) ? panel_draw : nullptr;
  pt->draw_header = (have_function[2]) ? panel_draw_header : nullptr;
  pt->draw_header_preset = (have_function[3]) ? panel_draw_header_preset : nullptr;

  /* Find position to insert panel based on order. */
  PanelType *pt_iter = art->paneltypes.last();

  for (; pt_iter; pt_iter = pt_iter->prev) {
    /* No header has priority. */
    if ((pt->flag & PANEL_TYPE_NO_HEADER) && !(pt_iter->flag & PANEL_TYPE_NO_HEADER)) {
      continue;
    }
    if (pt_iter->order <= pt->order) {
      break;
    }
  }

  /* Insert into list. */
  BLI_insertlinkafter(&art->paneltypes, pt_iter, pt);

  if (parent) {
    pt->parent = parent;
    LinkData *pt_child_iter = parent->children.last();
    for (; pt_child_iter; pt_child_iter = pt_child_iter->prev) {
      PanelType *pt_child = static_cast<PanelType *>(pt_child_iter->data);
      if (pt_child->order <= pt->order) {
        break;
      }
    }
    BLI_insertlinkafter(&parent->children, pt_child_iter, BLI_genericNodeN(pt));
  }

  {
    const char *owner_id = BLR_struct_state_owner_get();
    if (owner_id) {
      STRNCPY(pt->owner_id, owner_id);
    }
  }

  WM_paneltype_add(pt);

  /* update while blender is running */
  WM_main_add_notifier(NC_WINDOW, nullptr);

  return pt->rna_ext.srna;
}

static StructRNA *rna_Panel_refine(PointerRNA *ptr)
{
  Panel *panel = static_cast<Panel *>(ptr->data);
  return (panel->type && panel->type->rna_ext.srna) ? panel->type->rna_ext.srna : BLR_Panel;
}

static StructRNA *rna_Panel_custom_data_typef(PointerRNA *ptr)
{
  Panel *panel = static_cast<Panel *>(ptr->data);

  return ui::panel_custom_data_get(panel)->type;
}

static PointerRNA rna_Panel_custom_data_get(PointerRNA *ptr)
{
  Panel *panel = static_cast<Panel *>(ptr->data);

  /* Because the panel custom data is general we can't refine the pointer type here. */
  return *ui::panel_custom_data_get(panel);
}

/* UIList */
static int rna_UIList_filter_const_FILTER_ITEM_get(PointerRNA * /*ptr*/)
{
  return UILST_FLT_ITEM;
}

static int rna_UIList_item_never_show(PointerRNA * /*ptr*/)
{
  return UILST_FLT_ITEM_NEVER_SHOW;
}

static IDProperty **rna_UIList_idprops(PointerRNA *ptr)
{
  uiList *ui_list = static_cast<uiList *>(ptr->data);
  return &ui_list->properties;
}

static void rna_UIList_list_id_get(PointerRNA *ptr, char *value)
{
  uiList *ui_list = static_cast<uiList *>(ptr->data);
  if (!ui_list->type) {
    value[0] = '\0';
    return;
  }

  strcpy(value, WM_uilisttype_list_id_get(ui_list->type, ui_list));
}

static int rna_UIList_list_id_length(PointerRNA *ptr)
{
  uiList *ui_list = static_cast<uiList *>(ptr->data);
  if (!ui_list->type) {
    return 0;
  }

  return strlen(WM_uilisttype_list_id_get(ui_list->type, ui_list));
}

static void uilist_draw_item(uiList *ui_list,
                             const bContext *C,
                             Layout &layout,
                             PointerRNA *dataptr,
                             PointerRNA *itemptr,
                             int icon,
                             PointerRNA *active_dataptr,
                             const char *active_propname,
                             int index,
                             int flt_flag)
{
  extern FunctionRNA *rna_UIList_draw_item_func;

  ParameterList list;
  FunctionRNA *func;

  PointerRNA ul_ptr = BLR_pointer_create_discrete(
      &CTX_wm_screen(C)->id, ui_list->type->rna_ext.srna, ui_list);
  func = rna_UIList_draw_item_func; /* BLR_struct_find_function(&ul_ptr, "draw_item"); */

  BLR_parameter_list_create(&list, &ul_ptr, func);
  BLR_parameter_set_lookup(&list, "context", &C);
  Layout *layout_ptr = &layout;
  BLR_parameter_set_lookup(&list, "layout", &layout_ptr);
  BLR_parameter_set_lookup(&list, "data", dataptr);
  BLR_parameter_set_lookup(&list, "item", itemptr);
  BLR_parameter_set_lookup(&list, "icon", &icon);
  BLR_parameter_set_lookup(&list, "active_data", active_dataptr);
  BLR_parameter_set_lookup(&list, "active_property", &active_propname);
  BLR_parameter_set_lookup(&list, "index", &index);
  BLR_parameter_set_lookup(&list, "flt_flag", &flt_flag);
  ui_list->type->rna_ext.call(const_cast<bContext *>(C), &ul_ptr, func, &list);

  BLR_parameter_list_free(&list);
}

static void uilist_draw_filter(uiList *ui_list, const bContext *C, Layout &layout)
{
  extern FunctionRNA *rna_UIList_draw_filter_func;

  ParameterList list;
  FunctionRNA *func;

  PointerRNA ul_ptr = BLR_pointer_create_discrete(
      &CTX_wm_screen(C)->id, ui_list->type->rna_ext.srna, ui_list);
  func = rna_UIList_draw_filter_func; /* BLR_struct_find_function(&ul_ptr, "draw_filter"); */

  BLR_parameter_list_create(&list, &ul_ptr, func);
  BLR_parameter_set_lookup(&list, "context", &C);
  Layout *layout_ptr = &layout;
  BLR_parameter_set_lookup(&list, "layout", &layout_ptr);
  ui_list->type->rna_ext.call(const_cast<bContext *>(C), &ul_ptr, func, &list);

  BLR_parameter_list_free(&list);
}

static void uilist_filter_items(uiList *ui_list,
                                const bContext *C,
                                PointerRNA *dataptr,
                                const char *propname)
{
  extern FunctionRNA *rna_UIList_filter_items_func;

  ParameterList list;
  FunctionRNA *func;
  PropertyRNA *parm;

  uiListDyn *flt_data = ui_list->dyn_data;
  int *filter_flags, *filter_neworder;
  void *ret1, *ret2;
  int ret_len;
  int len = flt_data->items_len = BLR_collection_length(dataptr, propname);

  PointerRNA ul_ptr = BLR_pointer_create_discrete(
      &CTX_wm_screen(C)->id, ui_list->type->rna_ext.srna, ui_list);
  func = rna_UIList_filter_items_func; /* BLR_struct_find_function(&ul_ptr, "filter_items"); */

  BLR_parameter_list_create(&list, &ul_ptr, func);
  BLR_parameter_set_lookup(&list, "context", &C);
  BLR_parameter_set_lookup(&list, "data", dataptr);
  BLR_parameter_set_lookup(&list, "property", &propname);

  ui_list->type->rna_ext.call(const_cast<bContext *>(C), &ul_ptr, func, &list);

  parm = BLR_function_find_parameter(nullptr, func, "filter_flags");
  ret_len = BLR_parameter_dynamic_length_get(&list, parm);
  if (!ELEM(ret_len, len, 0)) {
    printf("%s: Error, py func returned %d items in %s, %d or none were expected.\n",
           __func__,
           BLR_parameter_dynamic_length_get(&list, parm),
           "filter_flags",
           len);
    /* NOTE: we cannot return here, we would let flt_data in inconsistent state... see #38356. */
    filter_flags = nullptr;
  }
  else {
    BLR_parameter_get(&list, parm, &ret1);
    filter_flags = static_cast<int *>(ret1);
  }

  parm = BLR_function_find_parameter(nullptr, func, "filter_neworder");
  ret_len = BLR_parameter_dynamic_length_get(&list, parm);
  if (!ELEM(ret_len, len, 0)) {
    printf("%s: Error, py func returned %d items in %s, %d or none were expected.\n",
           __func__,
           BLR_parameter_dynamic_length_get(&list, parm),
           "filter_neworder",
           len);
    /* NOTE: we cannot return here, we would let flt_data in inconsistent state... see #38356. */
    filter_neworder = nullptr;
  }
  else {
    BLR_parameter_get(&list, parm, &ret2);
    filter_neworder = static_cast<int *>(ret2);
  }

  /* We have to do some final checks and transforms... */
  {
    int i;
    if (filter_flags) {
      flt_data->items_filter_flags = MEM_new_array_uninitialized<int>(size_t(len), __func__);
      memcpy(flt_data->items_filter_flags, filter_flags, sizeof(int) * len);

      if (filter_neworder) {
        /* For sake of simplicity, py filtering is expected to filter all items,
         * but we actually only want reordering data for shown items!
         */
        int items_shown, shown_idx;
        int t_idx, t_ni, prev_ni;
        flt_data->items_shown = 0;
        for (i = 0, shown_idx = 0; i < len; i++) {
          if (ui::uilist_item_index_is_filtered_visible(ui_list, i)) {
            filter_neworder[shown_idx++] = filter_neworder[i];
          }
        }
        items_shown = flt_data->items_shown = shown_idx;
        flt_data->items_filter_neworder = MEM_new_array_uninitialized<int>(size_t(items_shown),
                                                                           __func__);
        /* And now, bring back new indices into the [0, items_shown) range!
         * XXX This is O(N^2). :/
         */
        for (shown_idx = 0, prev_ni = -1; shown_idx < items_shown; shown_idx++) {
          for (i = 0, t_ni = len, t_idx = -1; i < items_shown; i++) {
            int ni = filter_neworder[i];
            if (ni > prev_ni && ni < t_ni) {
              t_idx = i;
              t_ni = ni;
            }
          }
          if (t_idx >= 0) {
            prev_ni = t_ni;
            flt_data->items_filter_neworder[t_idx] = shown_idx;
          }
        }
      }
      else {
        /* we still have to set flt_data->items_shown... */
        flt_data->items_shown = 0;
        for (i = 0; i < len; i++) {
          if (ui::uilist_item_index_is_filtered_visible(ui_list, i)) {
            flt_data->items_shown++;
          }
        }
      }
    }
    else {
      flt_data->items_shown = len;

      if (filter_neworder) {
        flt_data->items_filter_neworder = MEM_new_array_uninitialized<int>(size_t(len), __func__);
        memcpy(flt_data->items_filter_neworder, filter_neworder, sizeof(int) * len);
      }
    }
  }

  BLR_parameter_list_free(&list);
}

static bool rna_UIList_unregister(Main *bmain, StructRNA *type)
{
  uiListType *ult = static_cast<uiListType *>(BLR_struct_blender_type_get(type));

  if (!ult) {
    return false;
  }
  ui::refresh_for_srna_unregister(bmain, type);
  BLR_struct_free_extension(type, &ult->rna_ext);
  BLR_struct_free(&BLR_blender_rna_get(), type);

  WM_uilisttype_remove_ptr(bmain, ult);

  /* update while blender is running */
  WM_main_add_notifier(NC_WINDOW, nullptr);
  return true;
}

static StructRNA *rna_UIList_register(Main *bmain,
                                      ReportList *reports,
                                      void *data,
                                      const char *identifier,
                                      StructValidateFunc validate,
                                      StructCallbackFunc call,
                                      StructFreeFunc free)
{
  const char *error_prefix = "Registering uilist class:";
  uiListType *ult, dummy_ult = {nullptr};
  uiList dummy_uilist = {nullptr};
  bool have_function[3];

  /* setup dummy menu & menu type to store static properties in */
  dummy_uilist.type = &dummy_ult;
  PointerRNA dummy_ul_ptr = BLR_pointer_create_discrete(nullptr, BLR_UIList, &dummy_uilist);

  /* validate the python class */
  if (validate(&dummy_ul_ptr, data, have_function) != 0) {
    return nullptr;
  }

  if (strlen(identifier) >= sizeof(dummy_ult.idname)) {
    BLK_reportf(reports,
                RPT_ERROR,
                "%s '%s' is too long, maximum length is %d",
                error_prefix,
                identifier,
                int(sizeof(dummy_ult.idname)));
    return nullptr;
  }

  /* Check if we have registered this UI-list type before, and remove it. */
  ult = WM_uilisttype_find(dummy_ult.idname, true);
  if (ult) {
    BLK_reportf(reports,
                RPT_INFO,
                "%s '%s', bl_idname '%s' has been registered before, unregistering previous",
                error_prefix,
                identifier,
                dummy_ult.idname);

    StructRNA *srna = ult->rna_ext.srna;
    if (!(srna && rna_UIList_unregister(bmain, srna))) {
      BLK_reportf(reports,
                  RPT_ERROR,
                  "%s '%s', bl_idname '%s' %s",
                  error_prefix,
                  identifier,
                  dummy_ult.idname,
                  srna ? "is built-in" : "could not be unregistered");
      return nullptr;
    }
  }
  if (!BLR_struct_available_or_report(reports, dummy_ult.idname)) {
    return nullptr;
  }
  if (!BLR_struct_bl_idname_ok_or_report(reports, dummy_ult.idname, "_UL_")) {
    return nullptr;
  }

  /* create a new menu type */
  ult = MEM_new_zeroed<uiListType>("python uilist");
  memcpy(ult, &dummy_ult, sizeof(dummy_ult));

  ult->rna_ext.srna = BLR_def_struct_ptr(&BLR_blender_rna_get(), ult->idname, BLR_UIList);
  ult->rna_ext.data = data;
  ult->rna_ext.call = call;
  ult->rna_ext.free = free;
  BLR_struct_blender_type_set(ult->rna_ext.srna, ult);

  ult->draw_item = (have_function[0]) ? uilist_draw_item : nullptr;
  ult->draw_filter = (have_function[1]) ? uilist_draw_filter : nullptr;
  ult->filter_items = (have_function[2]) ? uilist_filter_items : nullptr;

  WM_uilisttype_add(ult);

  /* update while blender is running */
  WM_main_add_notifier(NC_WINDOW, nullptr);

  return ult->rna_ext.srna;
}

static StructRNA *rna_UIList_refine(PointerRNA *ptr)
{
  uiList *ui_list = static_cast<uiList *>(ptr->data);
  return (ui_list->type && ui_list->type->rna_ext.srna) ? ui_list->type->rna_ext.srna : BLR_UIList;
}

/* Header */

static void header_draw(const bContext *C, Header *hdr)
{
  extern FunctionRNA *rna_Header_draw_func;

  ParameterList list;
  FunctionRNA *func;

  PointerRNA htr = BLR_pointer_create_discrete(
      &CTX_wm_screen(C)->id, hdr->type->rna_ext.srna, hdr);
  func = rna_Header_draw_func; /* BLR_struct_find_function(&htr, "draw"); */

  BLR_parameter_list_create(&list, &htr, func);
  BLR_parameter_set_lookup(&list, "context", &C);
  hdr->type->rna_ext.call(const_cast<bContext *>(C), &htr, func, &list);

  BLR_parameter_list_free(&list);
}

static bool rna_Header_unregister(Main *bmain, StructRNA *type)
{
  ARegionType *art;
  HeaderType *ht = static_cast<HeaderType *>(BLR_struct_blender_type_get(type));

  if (!ht) {
    return false;
  }

  if (!(art = region_type_find(nullptr, ht->space_type, ht->region_type))) {
    return false;
  }

  ui::refresh_for_srna_unregister(bmain, type);
  BLR_struct_free_extension(type, &ht->rna_ext);
  BLR_struct_free(&BLR_blender_rna_get(), type);

  BLI_freelinkN(&art->headertypes, ht);

  /* update while blender is running */
  WM_main_add_notifier(NC_WINDOW, nullptr);
  return true;
}

static StructRNA *rna_Header_register(Main *bmain,
                                      ReportList *reports,
                                      void *data,
                                      const char *identifier,
                                      StructValidateFunc validate,
                                      StructCallbackFunc call,
                                      StructFreeFunc free)
{
  const char *error_prefix = "Registering header class:";
  ARegionType *art;
  HeaderType *ht, dummy_ht = {nullptr};
  Header dummy_header = {nullptr};
  bool have_function[1];

  /* setup dummy header & header type to store static properties in */
  dummy_header.type = &dummy_ht;
  dummy_ht.region_type = RGN_TYPE_HEADER; /* RGN_TYPE_HEADER by default, may be overridden */
  PointerRNA dummy_header_ptr = BLR_pointer_create_discrete(nullptr, BLR_Header, &dummy_header);

  /* validate the python class */
  if (validate(&dummy_header_ptr, data, have_function) != 0) {
    return nullptr;
  }

  if (strlen(identifier) >= sizeof(dummy_ht.idname)) {
    BLK_reportf(reports,
                RPT_ERROR,
                "%s '%s' is too long, maximum length is %d",
                error_prefix,
                identifier,
                int(sizeof(dummy_ht.idname)));
    return nullptr;
  }

  if (!(art = region_type_find(reports, dummy_ht.space_type, dummy_ht.region_type))) {
    return nullptr;
  }

  /* check if we have registered this header type before, and remove it */
  ht = static_cast<HeaderType *>(
      BLI_findstring(&art->headertypes, dummy_ht.idname, offsetof(HeaderType, idname)));
  if (ht) {
    BLK_reportf(reports,
                RPT_INFO,
                "%s '%s', bl_idname '%s' has been registered before, unregistering previous",
                error_prefix,
                identifier,
                dummy_ht.idname);

    StructRNA *srna = ht->rna_ext.srna;
    if (!(srna && rna_Header_unregister(bmain, srna))) {
      BLK_reportf(reports,
                  RPT_ERROR,
                  "%s '%s', bl_idname '%s' %s",
                  error_prefix,
                  identifier,
                  dummy_ht.idname,
                  srna ? "is built-in" : "could not be unregistered");
      return nullptr;
    }
  }

  if (!BLR_struct_available_or_report(reports, dummy_ht.idname)) {
    return nullptr;
  }
  if (!BLR_struct_bl_idname_ok_or_report(reports, dummy_ht.idname, "_HT_")) {
    return nullptr;
  }

  /* create a new header type */
  ht = MEM_new_zeroed<HeaderType>(__func__);
  memcpy(ht, &dummy_ht, sizeof(dummy_ht));

  ht->rna_ext.srna = BLR_def_struct_ptr(&BLR_blender_rna_get(), ht->idname, BLR_Header);
  ht->rna_ext.data = data;
  ht->rna_ext.call = call;
  ht->rna_ext.free = free;
  BLR_struct_blender_type_set(ht->rna_ext.srna, ht);

  ht->draw = (have_function[0]) ? header_draw : nullptr;

  BLI_addtail(&art->headertypes, ht);

  /* update while blender is running */
  WM_main_add_notifier(NC_WINDOW, nullptr);

  return ht->rna_ext.srna;
}

static StructRNA *rna_Header_refine(PointerRNA *htr)
{
  Header *hdr = static_cast<Header *>(htr->data);
  return (hdr->type && hdr->type->rna_ext.srna) ? hdr->type->rna_ext.srna : BLR_Header;
}

/* Menu */

static bool menu_poll(const bContext *C, MenuType *pt)
{
  extern FunctionRNA *rna_Menu_poll_func;

  ParameterList list;
  FunctionRNA *func;
  void *ret;
  bool visible;

  PointerRNA ptr = BLR_pointer_create_discrete(nullptr, pt->rna_ext.srna, nullptr); /* dummy */
  func = rna_Menu_poll_func; /* BLR_struct_find_function(&ptr, "poll"); */

  BLR_parameter_list_create(&list, &ptr, func);
  BLR_parameter_set_lookup(&list, "context", &C);
  pt->rna_ext.call(const_cast<bContext *>(C), &ptr, func, &list);

  BLR_parameter_get_lookup(&list, "visible", &ret);
  visible = *static_cast<bool *>(ret);

  BLR_parameter_list_free(&list);

  return visible;
}

static void menu_draw(const bContext *C, Menu *menu)
{
  extern FunctionRNA *rna_Menu_draw_func;

  ParameterList list;
  FunctionRNA *func;

  PointerRNA mtr = BLR_pointer_create_discrete(
      &CTX_wm_screen(C)->id, menu->type->rna_ext.srna, menu);
  func = rna_Menu_draw_func; /* BLR_struct_find_function(&mtr, "draw"); */

  BLR_parameter_list_create(&list, &mtr, func);
  BLR_parameter_set_lookup(&list, "context", &C);
  menu->type->rna_ext.call(const_cast<bContext *>(C), &mtr, func, &list);

  BLR_parameter_list_free(&list);
}

static bool rna_Menu_unregister(Main *bmain, StructRNA *type)
{
  MenuType *mt = static_cast<MenuType *>(BLR_struct_blender_type_get(type));

  if (!mt) {
    return false;
  }

  ui::refresh_for_srna_unregister(bmain, type);
  BLR_struct_free_extension(type, &mt->rna_ext);
  BLR_struct_free(&BLR_blender_rna_get(), type);

  WM_menutype_freelink(mt);

  /* update while blender is running */
  WM_main_add_notifier(NC_WINDOW, nullptr);
  return true;
}

static StructRNA *rna_Menu_register(Main *bmain,
                                    ReportList *reports,
                                    void *data,
                                    const char *identifier,
                                    StructValidateFunc validate,
                                    StructCallbackFunc call,
                                    StructFreeFunc free)
{
  const char *error_prefix = "Registering menu class:";
  MenuType *mt, dummy_mt = {nullptr};
  Menu dummy_menu = {nullptr};
  bool have_function[2];
  size_t over_alloc = 0; /* Warning, if this becomes a mess, we better do another allocation. */
  size_t description_size = 0;
  char _menu_descr[BLR_DYN_DESCR_MAX];

  /* setup dummy menu & menu type to store static properties in */
  dummy_menu.type = &dummy_mt;
  _menu_descr[0] = '\0';
  dummy_menu.type->description = _menu_descr;
  PointerRNA dummy_menu_ptr = BLR_pointer_create_discrete(nullptr, BLR_Menu, &dummy_menu);

  /* We have to set default context! Else we get a void string... */
  STRNCPY(dummy_mt.translation_context, BLDT_I18NCONTEXT_DEFAULT_BPYRNA);

  /* validate the python class */
  if (validate(&dummy_menu_ptr, data, have_function) != 0) {
    return nullptr;
  }

  if (strlen(identifier) >= sizeof(dummy_mt.idname)) {
    BLK_reportf(reports,
                RPT_ERROR,
                "%s '%s' is too long, maximum length is %d",
                error_prefix,
                identifier,
                int(sizeof(dummy_mt.idname)));
    return nullptr;
  }

  /* check if we have registered this menu type before, and remove it */
  mt = WM_menutype_find(dummy_mt.idname, true);
  if (mt) {
    BLK_reportf(reports,
                RPT_INFO,
                "%s '%s', bl_idname '%s' has been registered before, unregistering previous",
                error_prefix,
                identifier,
                dummy_mt.idname);

    StructRNA *srna = mt->rna_ext.srna;
    if (!(srna && rna_Menu_unregister(bmain, srna))) {
      BLK_reportf(reports,
                  RPT_ERROR,
                  "%s '%s', bl_idname '%s' %s",
                  error_prefix,
                  identifier,
                  dummy_mt.idname,
                  srna ? "is built-in" : "could not be unregistered");
      return nullptr;
    }
  }
  if (!BLR_struct_available_or_report(reports, dummy_mt.idname)) {
    return nullptr;
  }
  if (!BLR_struct_bl_idname_ok_or_report(reports, dummy_mt.idname, "_MT_")) {
    return nullptr;
  }

  /* create a new menu type */
  if (_menu_descr[0]) {
    description_size = strlen(_menu_descr) + 1;
    over_alloc += description_size;
  }

  mt = static_cast<MenuType *>(
      MEM_new_zeroed(sizeof(MenuType) + over_alloc, "Python buttons menu"));
  memcpy(mt, &dummy_mt, sizeof(dummy_mt));

  if (_menu_descr[0]) {
    char *buf = reinterpret_cast<char *>(mt + 1);
    memcpy(buf, _menu_descr, description_size);
    mt->description = buf;
  }
  else {
    mt->description = nullptr;
  }

  mt->rna_ext.srna = BLR_def_struct_ptr(&BLR_blender_rna_get(), mt->idname, BLR_Menu);
  BLR_def_struct_translation_context(mt->rna_ext.srna, mt->translation_context);
  mt->rna_ext.data = data;
  mt->rna_ext.call = call;
  mt->rna_ext.free = free;
  BLR_struct_blender_type_set(mt->rna_ext.srna, mt);
  BLR_def_struct_flag(mt->rna_ext.srna, STRUCT_NO_IDPROPERTIES);

  mt->poll = (have_function[0]) ? menu_poll : nullptr;
  mt->draw = (have_function[1]) ? menu_draw : nullptr;

  {
    const char *owner_id = BLR_struct_state_owner_get();
    if (owner_id) {
      STRNCPY(mt->owner_id, owner_id);
    }
  }

  WM_menutype_add(mt);

  /* update while blender is running */
  WM_main_add_notifier(NC_WINDOW, nullptr);

  return mt->rna_ext.srna;
}

static StructRNA *rna_Menu_refine(PointerRNA *mtr)
{
  Menu *menu = static_cast<Menu *>(mtr->data);
  return (menu->type && menu->type->rna_ext.srna) ? menu->type->rna_ext.srna : BLR_Menu;
}

/* Asset Shelf */

static bool rna_AssetShelf_unregister(Main *bmain, StructRNA *type)
{
  AssetShelfType *shelf_type = static_cast<AssetShelfType *>(BLR_struct_blender_type_get(type));

  if (!shelf_type) {
    return false;
  }


  ui::refresh_for_srna_unregister(bmain, type);
  BLR_struct_free_extension(type, &shelf_type->rna_ext);
  BLR_struct_free(&BLR_blender_rna_get(), type);

  MEM_delete(shelf_type);

  /* update while blender is running */
  WM_main_add_notifier(NC_WINDOW, nullptr);

  return true;
}

static StructRNA *rna_AssetShelf_register(Main *bmain,
                                          ReportList *reports,
                                          void *data,
                                          const char *identifier,
                                          StructValidateFunc validate,
                                          StructCallbackFunc call,
                                          StructFreeFunc free)
{
  (void)bmain;
  (void)reports;
  (void)data;
  (void)identifier;
  (void)validate;
  (void)call;
  (void)free;
  return nullptr;
}

static void rna_AssetShelf_activate_operator_get(PointerRNA *ptr, char *value)
{
  AssetShelf *shelf = static_cast<AssetShelf *>(ptr->data);
  strcpy(value, shelf->type->activate_operator.c_str());
}

static int rna_AssetShelf_activate_operator_length(PointerRNA *ptr)
{
  AssetShelf *shelf = static_cast<AssetShelf *>(ptr->data);
  return shelf->type->activate_operator.size();
}

static void rna_AssetShelf_activate_operator_set(PointerRNA *ptr, const char *value)
{
  AssetShelf *shelf = static_cast<AssetShelf *>(ptr->data);
  shelf->type->activate_operator = value;
}

static void rna_AssetShelf_drag_operator_get(PointerRNA *ptr, char *value)
{
  AssetShelf *shelf = static_cast<AssetShelf *>(ptr->data);
  strcpy(value, shelf->type->drag_operator.c_str());
}

static int rna_AssetShelf_drag_operator_length(PointerRNA *ptr)
{
  AssetShelf *shelf = static_cast<AssetShelf *>(ptr->data);
  return shelf->type->drag_operator.size();
}

static void rna_AssetShelf_drag_operator_set(PointerRNA *ptr, const char *value)
{
  AssetShelf *shelf = static_cast<AssetShelf *>(ptr->data);
  shelf->type->drag_operator = value;
}

static StructRNA *rna_AssetShelf_refine(PointerRNA *shelf_ptr)
{
  AssetShelf *shelf = static_cast<AssetShelf *>(shelf_ptr->data);
  return (shelf->type && shelf->type->rna_ext.srna) ? shelf->type->rna_ext.srna : BLR_AssetShelf;
}

static int rna_AssetShelf_asset_library_get(PointerRNA *ptr)
{
  AssetShelf *shelf = static_cast<AssetShelf *>(ptr->data);
  return BLK_asset_library_reference_to_enum_value(&shelf->settings.asset_library_reference);
}

static void rna_AssetShelf_asset_library_set(PointerRNA *ptr, int value)
{
  AssetShelf *shelf = static_cast<AssetShelf *>(ptr->data);
  BLK_asset_library_reference_from_enum_value(value, &shelf->settings.asset_library_reference);
}

static int rna_AssetShelf_preview_size_default(PointerRNA *ptr, PropertyRNA * /*prop*/)
{
  AssetShelf *shelf = static_cast<AssetShelf *>(ptr->data);
  if (shelf->type && shelf->type->default_preview_size) {
    return shelf->type->default_preview_size;
  }
  return ASSET_SHELF_PREVIEW_SIZE_DEFAULT;
}

static void rna_Panel_bl_description_set(PointerRNA *ptr, const char *value)
{
  Panel *data = static_cast<Panel *>(ptr->data);
  char *str = const_cast<char *>(data->type->description);
  if (!str[0]) {
    BLI_strncpy_utf8(str, value, BLR_DYN_DESCR_MAX);
  }
  else {
    BLI_assert_msg(0, "setting the bl_description on a non-builtin panel");
  }
}

static void rna_Menu_bl_description_set(PointerRNA *ptr, const char *value)
{
  Menu *data = static_cast<Menu *>(ptr->data);
  char *str = const_cast<char *>(data->type->description);
  if (!str[0]) {
    BLI_strncpy_utf8(str, value, BLR_DYN_DESCR_MAX);
  }
  else {
    BLI_assert_msg(0, "setting the bl_description on a non-builtin menu");
  }
}

/* UILayout */

static bool rna_UILayout_active_get(PointerRNA *ptr)
{
  return ptr->data_as<const Layout>()->active();
}

static void rna_UILayout_active_set(PointerRNA *ptr, bool value)
{
  ptr->data_as<Layout>()->active_set(value);
}

static bool rna_UILayout_active_default_get(PointerRNA *ptr)
{
  return ptr->data_as<const Layout>()->active_default();
}

static void rna_UILayout_active_default_set(PointerRNA *ptr, bool value)
{
  ptr->data_as<Layout>()->active_default_set(value);
}

static bool rna_UILayout_activate_init_get(PointerRNA *ptr)
{
  return ptr->data_as<const Layout>()->activate_init();
}

static void rna_UILayout_activate_init_set(PointerRNA *ptr, bool value)
{
  ptr->data_as<Layout>()->activate_init_set(value);
}

static bool rna_UILayout_alert_get(PointerRNA *ptr)
{
  return ptr->data_as<const Layout>()->red_alert();
}

static void rna_UILayout_alert_set(PointerRNA *ptr, bool value)
{
  ptr->data_as<Layout>()->red_alert_set(value);
}

static void rna_UILayout_op_context_set(PointerRNA *ptr, int value)
{
  ptr->data_as<Layout>()->operator_context_set(wm::OpCallContext(value));
}

static int rna_UILayout_op_context_get(PointerRNA *ptr)
{
  return int(ptr->data_as<const Layout>()->operator_context());
}

static bool rna_UILayout_enabled_get(PointerRNA *ptr)
{
  return ptr->data_as<const Layout>()->enabled();
}

static void rna_UILayout_enabled_set(PointerRNA *ptr, bool value)
{
  ptr->data_as<Layout>()->enabled_set(value);
}

#  if 0
static int rna_UILayout_red_alert_get(PointerRNA *ptr)
{
  return ptr->data_as<const Layout>()->red_alert();
}

static void rna_UILayout_red_alert_set(PointerRNA *ptr, bool value)
{
  ptr->data_as<Layout>()->red_alert_set(value);
}
#  endif

static int rna_UILayout_alignment_get(PointerRNA *ptr)
{
  return int(ptr->data_as<const Layout>()->alignment());
}

static void rna_UILayout_alignment_set(PointerRNA *ptr, int value)
{
  ptr->data_as<Layout>()->alignment_set(ui::LayoutAlign(value));
}

static int rna_UILayout_direction_get(PointerRNA *ptr)
{
  return int(ptr->data_as<const Layout>()->local_direction());
}

static float rna_UILayout_scale_x_get(PointerRNA *ptr)
{
  return ptr->data_as<const Layout>()->scale_x();
}

static void rna_UILayout_scale_x_set(PointerRNA *ptr, float value)
{
  ptr->data_as<Layout>()->scale_x_set(value);
}

static float rna_UILayout_scale_y_get(PointerRNA *ptr)
{
  return ptr->data_as<const Layout>()->scale_y();
}

static void rna_UILayout_scale_y_set(PointerRNA *ptr, float value)
{
  ptr->data_as<Layout>()->scale_y_set(value);
}

static float rna_UILayout_units_x_get(PointerRNA *ptr)
{
  return ptr->data_as<const Layout>()->ui_units_x();
}

static void rna_UILayout_units_x_set(PointerRNA *ptr, float value)
{
  ptr->data_as<Layout>()->ui_units_x_set(value);
}

static float rna_UILayout_units_y_get(PointerRNA *ptr)
{
  return ptr->data_as<const Layout>()->ui_units_y();
}

static float rna_UIlayout_property_split_factor_get(PointerRNA * /*ptr*/)
{
  return Layout::PROPERTY_SPLIT_FACTOR;
}

static void rna_UILayout_units_y_set(PointerRNA *ptr, float value)
{
  ptr->data_as<Layout>()->ui_units_y_set(value);
}

static int rna_UILayout_emboss_get(PointerRNA *ptr)
{
  return int(ptr->data_as<const Layout>()->emboss());
}

static void rna_UILayout_emboss_set(PointerRNA *ptr, int value)
{
  ptr->data_as<Layout>()->emboss_set(ui::EmbossType(value));
}

static bool rna_UILayout_property_split_get(PointerRNA *ptr)
{
  return ptr->data_as<const Layout>()->use_property_split();
}

static void rna_UILayout_property_split_set(PointerRNA *ptr, bool value)
{
  ptr->data_as<Layout>()->use_property_split_set(value);
}

static bool rna_UILayout_property_decorate_get(PointerRNA *ptr)
{
  return ptr->data_as<const Layout>()->use_property_decorate();
}

static void rna_UILayout_property_decorate_set(PointerRNA *ptr, bool value)
{
  ptr->data_as<Layout>()->use_property_decorate_set(value);
}

/* File Handler */

static bool file_handler_poll_drop(const bContext *C, bke::FileHandlerType *file_handler_type)
{
  extern FunctionRNA *rna_FileHandler_poll_drop_func;

  PointerRNA ptr = BLR_pointer_create_discrete(
      nullptr, file_handler_type->rna_ext.srna, nullptr); /* dummy */
  FunctionRNA *func = rna_FileHandler_poll_drop_func;

  ParameterList list;
  BLR_parameter_list_create(&list, &ptr, func);
  BLR_parameter_set_lookup(&list, "context", &C);
  file_handler_type->rna_ext.call(const_cast<bContext *>(C), &ptr, func, &list);

  void *ret;
  BLR_parameter_get_lookup(&list, "is_usable", &ret);
  /* Get the value before freeing. */
  const bool is_usable = *static_cast<bool *>(ret);

  BLR_parameter_list_free(&list);

  return is_usable;
}

static bool rna_FileHandler_unregister(Main * /*bmain*/, StructRNA *type)
{
  bke::FileHandlerType *file_handler_type = static_cast<bke::FileHandlerType *>(
      BLR_struct_blender_type_get(type));

  if (!file_handler_type) {
    return false;
  }

  BLR_struct_free_extension(type, &file_handler_type->rna_ext);
  BLR_struct_free(&BLR_blender_rna_get(), type);

  bke::file_handler_remove(file_handler_type);

  return true;
}

static StructRNA *rna_FileHandler_register(Main *bmain,
                                           ReportList *reports,
                                           void *data,
                                           const char *identifier,
                                           StructValidateFunc validate,
                                           StructCallbackFunc call,
                                           StructFreeFunc free)
{
  bke::FileHandlerType dummy_file_handler_type{};
  FileHandler dummy_file_handler{};

  dummy_file_handler.type = &dummy_file_handler_type;

  /* Setup dummy file handler type to store static properties in. */
  PointerRNA dummy_file_handler_ptr = BLR_pointer_create_discrete(
      nullptr, BLR_FileHandler, &dummy_file_handler);

  bool have_function[1];

  /* Validate the python class. */
  if (validate(&dummy_file_handler_ptr, data, have_function) != 0) {
    return nullptr;
  }

  if (strlen(identifier) >= sizeof(dummy_file_handler_type.idname)) {
    BLK_reportf(reports,
                RPT_ERROR,
                "Registering file handler class: '%s' is too long, maximum length is %d",
                identifier,
                int(sizeof(dummy_file_handler_type.idname)));
    return nullptr;
  }

  /* Check if there is a file handler registered with the same `idname`, and remove it. */
  auto registered_file_handler = bke::file_handler_find(dummy_file_handler_type.idname);
  if (registered_file_handler) {
    rna_FileHandler_unregister(bmain, registered_file_handler->rna_ext.srna);
  }

  if (!BLR_struct_available_or_report(reports, dummy_file_handler_type.idname)) {
    return nullptr;
  }
  if (!BLR_struct_bl_idname_ok_or_report(reports, dummy_file_handler_type.idname, "_FH_")) {
    return nullptr;
  }

  /* Create the new file handler type. */
  auto file_handler_type = std::make_unique<bke::FileHandlerType>();
  *file_handler_type = dummy_file_handler_type;

  file_handler_type->rna_ext.srna = BLR_def_struct_ptr(
      &BLR_blender_rna_get(), file_handler_type->idname, BLR_FileHandler);
  file_handler_type->rna_ext.data = data;
  file_handler_type->rna_ext.call = call;
  file_handler_type->rna_ext.free = free;
  BLR_struct_blender_type_set(file_handler_type->rna_ext.srna, file_handler_type.get());

  file_handler_type->poll_drop = have_function[0] ? file_handler_poll_drop : nullptr;

  auto srna = file_handler_type->rna_ext.srna;
  bke::file_handler_add(std::move(file_handler_type));

  return srna;
}

static StructRNA *rna_FileHandler_refine(PointerRNA *file_handler_ptr)
{
  FileHandler *file_handler = static_cast<FileHandler *>(file_handler_ptr->data);
  return (file_handler->type && file_handler->type->rna_ext.srna) ?
             file_handler->type->rna_ext.srna :
             BLR_FileHandler;
}

static void rna_FileHandler_label_with_extensions(const char *idname, char *result)
{
  const bke::FileHandlerType *file_handler = bke::file_handler_find(idname);
  BLI_strncpy(result,
              file_handler ? file_handler->label_with_extensions().c_str() : "",
              FH_MAX_FILE_EXTENSIONS_STR + OP_MAX_TYPENAME + 3);
}

}  // namespace blinder

#else /* BLR_RUNTIME */

namespace blinder {

static void rna_def_ui_layout(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem alignment_items[] = {
      {int(ui::LayoutAlign::Expand), "EXPAND", 0, "Expand", ""},
      {int(ui::LayoutAlign::Left), "LEFT", 0, "Left", ""},
      {int(ui::LayoutAlign::Center), "CENTER", 0, "Center", ""},
      {int(ui::LayoutAlign::Right), "RIGHT", 0, "Right", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem direction_items[] = {
      {int(ui::LayoutDirection::Horizontal), "HORIZONTAL", 0, "Horizontal", ""},
      {int(ui::LayoutDirection::Vertical), "VERTICAL", 0, "Vertical", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem emboss_items[] = {
      {int(ui::EmbossType::Emboss), "NORMAL", 0, "Regular", "Draw standard button emboss style"},
      {int(ui::EmbossType::None), "NONE", 0, "None", "Draw only text and icons"},
      {int(ui::EmbossType::Pulldown),
       "PULLDOWN_MENU",
       0,
       "Pull-down Menu",
       "Draw pull-down menu style"},
      {int(ui::EmbossType::PieMenu), "PIE_MENU", 0, "Pie Menu", "Draw radial menu style"},
      {int(ui::EmbossType::NoneOrStatus),
       "NONE_OR_STATUS",
       0,
       "None or Status",
       "Draw with no emboss unless the button has a coloring status like an animation state"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  /* layout */

  srna = BLR_def_struct(brna, "UILayout", nullptr);
  BLR_def_struct_sdna(srna, "ui::Layout");
  BLR_def_struct_ui_text(srna, "UI Layout", "User interface layout in a panel or header");

  prop = BLR_def_property(srna, "active", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(prop, "rna_UILayout_active_get", "rna_UILayout_active_set");
  BLR_def_property_ui_text(prop,
                           "Active",
                           "When false, all items within this layout are grayed out. Values can "
                           "still be changed and interactions are allowed");

  prop = BLR_def_property(srna, "active_default", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(
      prop, "rna_UILayout_active_default_get", "rna_UILayout_active_default_set");
  BLR_def_property_ui_text(
      prop,
      "Active Default",
      "When true, an operator button defined after this will be activated when pressing return"
      "(use with popup dialogs)");

  prop = BLR_def_property(srna, "activate_init", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(
      prop, "rna_UILayout_activate_init_get", "rna_UILayout_activate_init_set");
  BLR_def_property_ui_text(
      prop,
      "Activate on Init",
      "When true, buttons defined in popups will be activated on first display "
      "(use so you can type into a field without having to click on it first)");

  prop = BLR_def_property(srna, "operator_context", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_operator_context_items);
  BLR_def_property_enum_funcs(
      prop, "rna_UILayout_op_context_get", "rna_UILayout_op_context_set", nullptr);
  BLR_def_property_ui_text(prop,
                           "Operator Context",
                           "Typically set to 'INVOKE_REGION_WIN', except some cases "
                           "in :class:`blinder.types.Menu` when it's set to 'EXEC_REGION_WIN'.");

  prop = BLR_def_property(srna, "enabled", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(prop, "rna_UILayout_enabled_get", "rna_UILayout_enabled_set");
  BLR_def_property_ui_text(prop,
                           "Enabled",
                           "When false, all items within this layout are grayed out. Values "
                           "cannot be changed and interactions are disabled");

  prop = BLR_def_property(srna, "alert", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(prop, "rna_UILayout_alert_get", "rna_UILayout_alert_set");

  prop = BLR_def_property(srna, "alignment", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, alignment_items);
  BLR_def_property_enum_funcs(
      prop, "rna_UILayout_alignment_get", "rna_UILayout_alignment_set", nullptr);

  prop = BLR_def_property(srna, "direction", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, direction_items);
  BLR_def_property_enum_funcs(prop, "rna_UILayout_direction_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "scale_x", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_funcs(
      prop, "rna_UILayout_scale_x_get", "rna_UILayout_scale_x_set", nullptr);
  BLR_def_property_ui_text(
      prop, "Scale X", "Scale factor along the X for items in this (sub)layout");

  prop = BLR_def_property(srna, "scale_y", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_funcs(
      prop, "rna_UILayout_scale_y_get", "rna_UILayout_scale_y_set", nullptr);
  BLR_def_property_ui_text(
      prop, "Scale Y", "Scale factor along the Y for items in this (sub)layout");

  prop = BLR_def_property(srna, "ui_units_x", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_funcs(
      prop, "rna_UILayout_units_x_get", "rna_UILayout_units_x_set", nullptr);
  BLR_def_property_ui_text(
      prop, "Units X", "Fixed size along the X for items in this (sub)layout");

  prop = BLR_def_property(srna, "ui_units_y", PROP_FLOAT, PROP_UNSIGNED);
  BLR_def_property_float_funcs(
      prop, "rna_UILayout_units_y_get", "rna_UILayout_units_y_set", nullptr);
  BLR_def_property_ui_text(
      prop, "Units Y", "Fixed size along the Y for items in this (sub)layout");
  BLR_api_ui_layout(srna);

  prop = BLR_def_property(srna, "emboss", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, emboss_items);
  BLR_def_property_enum_funcs(prop, "rna_UILayout_emboss_get", "rna_UILayout_emboss_set", nullptr);

  prop = BLR_def_property(srna, "use_property_split", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(
      prop, "rna_UILayout_property_split_get", "rna_UILayout_property_split_set");

  prop = BLR_def_float(srna,
                       "property_split_factor",
                       ui::Layout::PROPERTY_SPLIT_FACTOR,
                       ui::Layout::PROPERTY_SPLIT_FACTOR,
                       ui::Layout::PROPERTY_SPLIT_FACTOR,
                       "Property Split Factor",
                       "Factor used by the layout system when property split is enabled",
                       ui::Layout::PROPERTY_SPLIT_FACTOR,
                       ui::Layout::PROPERTY_SPLIT_FACTOR);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_float_funcs(prop, "rna_UIlayout_property_split_factor_get", nullptr, nullptr);

  prop = BLR_def_property(srna, "use_property_decorate", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_funcs(
      prop, "rna_UILayout_property_decorate_get", "rna_UILayout_property_decorate_set");
}

static void rna_def_panel(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  PropertyRNA *parm;
  FunctionRNA *func;

  static const EnumPropertyItem panel_flag_items[] = {
      {PANEL_TYPE_DEFAULT_CLOSED,
       "DEFAULT_CLOSED",
       0,
       "Default Closed",
       "Defines if the panel has to be open or collapsed at the time of its creation"},
      {PANEL_TYPE_NO_HEADER,
       "HIDE_HEADER",
       0,
       "Hide Header",
       "If set to False, the panel shows a header, which contains a clickable "
       "arrow to collapse the panel and the label (see bl_label)"},
      {PANEL_TYPE_INSTANCED,
       "INSTANCED",
       0,
       "Instanced Panel",
       "Multiple panels with this type can be used as part of a list depending on data external "
       "to the UI. Used to create panels for the modifiers and other stacks."},
      {PANEL_TYPE_HEADER_EXPAND,
       "HEADER_LAYOUT_EXPAND",
       0,
       "Expand Header Layout",
       "Allow buttons in the header to stretch and shrink to fill the entire layout width"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "Panel", nullptr);
  BLR_def_struct_ui_text(srna, "Panel", "Panel containing UI elements");
  BLR_def_struct_sdna(srna, "Panel");
  BLR_def_struct_refine_func(srna, "rna_Panel_refine");
  BLR_def_struct_register_funcs(srna, "rna_Panel_register", "rna_Panel_unregister", nullptr);
  BLR_def_struct_translation_context(srna, BLDT_I18NCONTEXT_DEFAULT_BPYRNA);
  BLR_def_struct_flag(srna, STRUCT_PUBLIC_NAMESPACE_INHERIT);

  /* poll */
  func = BLR_def_function(srna, "poll", nullptr);
  BLR_def_function_ui_description(
      func, "If this method returns a non-null output, then the panel can be drawn");
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_REGISTER_OPTIONAL);
  BLR_def_function_return(func, BLR_def_boolean(func, "visible", false, "", ""));
  parm = BLR_def_pointer(func, "context", "Context", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);

  /* draw */
  func = BLR_def_function(srna, "draw", nullptr);
  BLR_def_function_ui_description(func, "Draw UI elements into the panel UI layout");
  BLR_def_function_flag(func, FUNC_REGISTER);
  parm = BLR_def_pointer(func, "context", "Context", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);

  func = BLR_def_function(srna, "draw_header", nullptr);
  BLR_def_function_ui_description(func, "Draw UI elements into the panel's header UI layout");
  BLR_def_function_flag(func, FUNC_REGISTER_OPTIONAL);
  parm = BLR_def_pointer(func, "context", "Context", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);

  func = BLR_def_function(srna, "draw_header_preset", nullptr);
  BLR_def_function_ui_description(func, "Draw UI elements for presets in the panel's header");
  BLR_def_function_flag(func, FUNC_REGISTER_OPTIONAL);
  parm = BLR_def_pointer(func, "context", "Context", "", "");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);

  prop = BLR_def_property(srna, "layout", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "UILayout");
  BLR_def_property_ui_text(prop, "Layout", "Defines the structure of the panel in the UI");

  prop = BLR_def_property(srna, "text", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "drawname");
  BLR_def_property_ui_text(prop, "Text", "Override for the panel label in the UI");

  prop = BLR_def_property(srna, "custom_data", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "Constraint");
  BLR_def_property_pointer_sdna(prop, nullptr, "runtime.custom_data_ptr");
  BLR_def_property_pointer_funcs(
      prop, "rna_Panel_custom_data_get", nullptr, "rna_Panel_custom_data_typef", nullptr);
  BLR_def_property_ui_text(prop, "Custom Data", "Panel data");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  /* registration */
  prop = BLR_def_property(srna, "bl_idname", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->idname");
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(prop,
                           "ID Name",
                           "If this is set, the panel gets a custom ID, otherwise it takes the "
                           "name of the class used to define the panel. For example, if the "
                           "class name is \"OBJECT_PT_hello\", and bl_idname is not set by the "
                           "script, then bl_idname = \"OBJECT_PT_hello\".");

  prop = BLR_def_property(srna, "bl_label", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->label");
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(prop,
                           "Label",
                           "The panel label, shows up in the panel header at the right of the "
                           "triangle used to collapse the panel");

  prop = BLR_def_property(srna, "bl_translation_context", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->translation_context");
  BLR_def_property_string_default(prop, BLDT_I18NCONTEXT_DEFAULT_BPYRNA);
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(prop,
                           "",
                           "Specific translation context, only define when the label needs to be "
                           "disambiguated from others using the exact same label");

  BLR_define_verify_sdna(true);

  prop = BLR_def_property(srna, "bl_description", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->description");
  BLR_def_property_string_maxlength(prop, BLR_DYN_DESCR_MAX); /* else it uses the pointer size! */
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_Panel_bl_description_set");
  // BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_clear_flag(prop, PROP_NEVER_NULL); /* check for nullptr */
  BLR_def_property_ui_text(prop, "", "The panel tooltip");

  prop = BLR_def_property(srna, "bl_category", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->category");
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(
      prop, "", "The category (tab) in which the panel will be displayed, when applicable");

  prop = BLR_def_property(srna, "bl_icon", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "type->icon");
  BLR_def_property_enum_items(prop, rna_enum_icon_items);
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(prop, "Icon", "Icon override for the panel category tab");

  prop = BLR_def_property(srna, "bl_icon_value", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "type->icon");
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(prop, "Icon Value", "Icon value override for the panel category tab");

  prop = BLR_def_property(srna, "bl_owner_id", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->owner_id");
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(prop, "", "The ID owning the data displayed in the panel, if any");

  prop = BLR_def_property(srna, "bl_space_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "type->space_type");
  BLR_def_property_enum_items(prop, rna_enum_space_type_items);
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(prop, "Space Type", "The space where the panel is going to be used in");

  prop = BLR_def_property(srna, "bl_region_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "type->region_type");
  BLR_def_property_enum_items(prop, rna_enum_region_type_items);
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(
      prop, "Region Type", "The region where the panel is going to be used in");

  prop = BLR_def_property(srna, "bl_context", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->context");
  BLR_def_property_flag(
      prop, PROP_REGISTER_OPTIONAL); /* Only used in Properties Editor and 3D View - Thomas */
  BLR_def_property_ui_text(prop,
                           "Context",
                           "The context in which the panel belongs to. (TODO: explain the "
                           "possible combinations bl_context/bl_region_type/bl_space_type)");

  prop = BLR_def_property(srna, "bl_options", PROP_ENUM, PROP_NONE);
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL | PROP_ENUM_FLAG);
  BLR_def_property_enum_sdna(prop, nullptr, "type->flag");
  BLR_def_property_enum_items(prop, panel_flag_items);
  BLR_def_property_ui_text(prop, "Options", "Options for this panel type");

  prop = BLR_def_property(srna, "bl_parent_id", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->parent_id");
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(
      prop, "Parent ID Name", "If this is set, the panel becomes a sub-panel");

  prop = BLR_def_property(srna, "bl_ui_units_x", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "type->ui_units_x");
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(prop, "Units X", "When set, defines popup panel width");

  prop = BLR_def_property(srna, "bl_order", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "type->order");
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(
      prop,
      "Order",
      "Panels with lower numbers are default ordered before panels with higher numbers");

  prop = BLR_def_property(srna, "use_pin", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", PNL_PIN);
  BLR_def_property_ui_text(prop, "Pin Panel", "Show the panel on all tabs");
  /* XXX, should only tag region for redraw */
  BLR_def_property_update(prop, NC_WINDOW, nullptr);

  prop = BLR_def_property(srna, "is_popover", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", PNL_POPOVER);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Popover", "");
}

static void rna_def_uilist(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  PropertyRNA *parm;
  FunctionRNA *func;

  srna = BLR_def_struct(brna, "UIList", nullptr);
  BLR_def_struct_ui_text(srna, "UIList", "UI list containing the elements of a collection");
  BLR_def_struct_sdna(srna, "uiList");
  BLR_def_struct_refine_func(srna, "rna_UIList_refine");
  BLR_def_struct_register_funcs(srna, "rna_UIList_register", "rna_UIList_unregister", nullptr);
  BLR_def_struct_system_idprops_func(srna, "rna_UIList_idprops");
  BLR_def_struct_flag(srna, STRUCT_NO_DATABLOCK_IDPROPERTIES | STRUCT_PUBLIC_NAMESPACE_INHERIT);

  /* Registration */
  prop = BLR_def_property(srna, "bl_idname", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->idname");
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(prop,
                           "ID Name",
                           "If this is set, the uilist gets a custom ID, otherwise it takes the "
                           "name of the class used to define the uilist (for example, if the "
                           "class name is \"OBJECT_UL_vgroups\", and bl_idname is not set by the "
                           "script, then bl_idname = \"OBJECT_UL_vgroups\")");

  /* Data */
  /* Note that this is the "non-full" list-ID as obtained through #WM_uilisttype_list_id_get(),
   * which differs from the (internal) `uiList.list_id`. */
  prop = BLR_def_property(srna, "list_id", PROP_STRING, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_string_funcs(
      prop, "rna_UIList_list_id_get", "rna_UIList_list_id_length", nullptr);
  BLR_def_property_ui_text(prop,
                           "List Name",
                           "Identifier of the list, if any was passed to the \"list_id\" "
                           "parameter of \"template_list()\"");

  prop = BLR_def_property(srna, "layout_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, rna_enum_uilist_layout_type_items);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  /* Filter options */
  prop = BLR_def_property(srna, "use_filter_show", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "filter_flag", UILST_FLT_SHOW);
  BLR_def_property_ui_text(prop, "Show Filter", "Show filtering options");

  prop = BLR_def_property(srna, "filter_name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "filter_byname");
  BLR_def_property_flag(prop, PROP_TEXTEDIT_UPDATE);
  BLR_def_property_ui_text(
      prop, "Filter by Name", "Only show items matching this name (use '*' as wildcard)");

  prop = BLR_def_property(srna, "use_filter_invert", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "filter_flag", UILST_FLT_EXCLUDE);
  BLR_def_property_ui_text(prop, "Invert", "Invert filtering (show hidden items, and vice versa)");

  /* WARNING: This is sort of an abuse, sort-by-alpha is actually a value,
   * should even be an enum in full logic (of two values, sort by index and sort by name).
   * But for default UIList, it's nicer (better UI-wise) to show this as a boolean bit-flag option,
   * avoids having to define custom setters/getters using UILST_FLT_SORT_MASK to mask out
   * actual bitflags on same var, etc.
   */
  prop = BLR_def_property(srna, "use_filter_sort_alpha", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "filter_sort_flag", UILST_FLT_SORT_ALPHA);
  BLR_def_property_ui_icon(prop, ICON_SORTALPHA, 0);
  BLR_def_property_ui_text(prop, "Sort by Name", "Sort items by their name");

  prop = BLR_def_property(srna, "use_filter_sort_reverse", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "filter_sort_flag", UILST_FLT_SORT_REVERSE);
  BLR_def_property_ui_text(prop, "Reverse", "Reverse the order of shown items");

  prop = BLR_def_property(srna, "use_filter_sort_lock", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "filter_sort_flag", UILST_FLT_SORT_LOCK);
  BLR_def_property_ui_text(
      prop, "Lock Order", "Lock the order of shown items (user cannot change it)");

  /* draw_item */
  func = BLR_def_function(srna, "draw_item", nullptr);
  BLR_def_function_ui_description(
      func,
      "Draw an item in the list (NOTE: when you define your own draw_item "
      "function, you may want to check given 'item' is of the right type...)");
  BLR_def_function_flag(func, FUNC_REGISTER_OPTIONAL);
  parm = BLR_def_pointer(func, "context", "Context", "", "The context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "layout", "UILayout", "", "Layout to draw the item");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);
  parm = BLR_def_pointer(
      func, "data", "AnyType", "", "Data from which to take Collection property");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_pointer(func, "item", "AnyType", "", "Item of the collection property");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_int(
      func, "icon", 0, 0, INT_MAX, "", "Icon of the item in the collection", 0, INT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func,
                         "active_data",
                         "AnyType",
                         "",
                         "Data from which to take property for the active element");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(func,
                        "active_property",
                        nullptr,
                        0,
                        "",
                        "Identifier of property in active_data, for the active element");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_PYFUNC_REGISTER_OPTIONAL);
  parm = BLR_def_int(
      func, "index", 0, 0, INT_MAX, "", "Index of the item in the collection", 0, INT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_property(func, "flt_flag", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_ui_text(parm, "", "The filter-flag result for this item");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  /* draw_filter */
  func = BLR_def_function(srna, "draw_filter", nullptr);
  BLR_def_function_ui_description(func, "Draw filtering options");
  BLR_def_function_flag(func, FUNC_REGISTER_OPTIONAL);
  parm = BLR_def_pointer(func, "context", "Context", "", "The context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "layout", "UILayout", "", "Layout to draw the item");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED);

  /* filter */
  func = BLR_def_function(srna, "filter_items", nullptr);
  BLR_def_function_ui_description(
      func,
      "Filter and/or re-order items of the collection (output filter results in "
      "filter_flags, and reorder results in filter_neworder arrays)");
  BLR_def_function_flag(func, FUNC_REGISTER_OPTIONAL);
  parm = BLR_def_pointer(func, "context", "Context", "", "The context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(
      func, "data", "AnyType", "", "Data from which to take Collection property");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED | PARM_RNAPTR);
  parm = BLR_def_string(
      func, "property", nullptr, 0, "", "Identifier of property in data, for the collection");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  prop = BLR_def_property(func, "filter_flags", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_flag(prop, PROP_DYNAMIC);
  BLR_def_property_array(prop, 1); /* XXX Dummy value, default 0 does not work */
  BLR_def_property_ui_text(prop,
                           "",
                           "An array of filter flags, one for each item in the collection (NOTE: "
                           "The upper 16 bits, including FILTER_ITEM, are reserved, only use the "
                           "lower 16 bits for custom usages)");
  BLR_def_function_output(func, prop);
  prop = BLR_def_property(func, "filter_neworder", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_flag(prop, PROP_DYNAMIC);
  BLR_def_property_array(prop, 1); /* XXX Dummy value, default 0 does not work */
  BLR_def_property_ui_text(
      prop,
      "",
      "An array of indices, one for each item in the collection, mapping the org "
      "index to the new one");
  BLR_def_function_output(func, prop);

  /* "Constants"! */
  BLR_define_verify_sdna(false); /* not in sdna */

  prop = BLR_def_property(srna, "bitflag_filter_item", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_ui_text(
      prop,
      "FILTER_ITEM",
      "The value of the reserved bitflag 'FILTER_ITEM' (in filter_flags values)");
  BLR_def_property_int_funcs(prop, "rna_UIList_filter_const_FILTER_ITEM_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "bitflag_item_never_show", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_ui_text(prop, "ITEM_NEVER_SHOW", "Skip the item from displaying in the list");
  BLR_def_property_int_funcs(prop, "rna_UIList_item_never_show", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
}

static void rna_def_header(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  PropertyRNA *parm;
  FunctionRNA *func;

  srna = BLR_def_struct(brna, "Header", nullptr);
  BLR_def_struct_ui_text(srna, "Header", "Editor header containing UI elements");
  BLR_def_struct_sdna(srna, "Header");
  BLR_def_struct_refine_func(srna, "rna_Header_refine");
  BLR_def_struct_register_funcs(srna, "rna_Header_register", "rna_Header_unregister", nullptr);
  BLR_def_struct_flag(srna, STRUCT_PUBLIC_NAMESPACE_INHERIT);

  /* draw */
  func = BLR_def_function(srna, "draw", nullptr);
  BLR_def_function_ui_description(func, "Draw UI elements into the header UI layout");
  BLR_def_function_flag(func, FUNC_REGISTER);
  parm = BLR_def_pointer(func, "context", "Context", "", "The context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  BLR_define_verify_sdna(false); /* not in sdna */

  prop = BLR_def_property(srna, "layout", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "layout");
  BLR_def_property_struct_type(prop, "UILayout");
  BLR_def_property_ui_text(prop, "Layout", "Structure of the header in the UI");

  /* registration */
  prop = BLR_def_property(srna, "bl_idname", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->idname");
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(prop,
                           "ID Name",
                           "If this is set, the header gets a custom ID, otherwise it takes the "
                           "name of the class used to define the header; for example, if the "
                           "class name is \"OBJECT_HT_hello\", and bl_idname is not set by the "
                           "script, then bl_idname = \"OBJECT_HT_hello\"");

  prop = BLR_def_property(srna, "bl_space_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "type->space_type");
  BLR_def_property_enum_items(prop, rna_enum_space_type_items);
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(
      prop, "Space Type", "The space where the header is going to be used in");

  prop = BLR_def_property(srna, "bl_region_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "type->region_type");
  BLR_def_property_enum_default(prop, RGN_TYPE_HEADER);
  BLR_def_property_enum_items(prop, rna_enum_region_type_items);
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(prop,
                           "Region Type",
                           "The region where the header is going to be used in "
                           "(defaults to header region)");

  BLR_define_verify_sdna(true);
}

static void rna_def_menu(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  PropertyRNA *parm;
  FunctionRNA *func;

  static const EnumPropertyItem menu_flag_items[] = {
      {int(MenuTypeFlag::SearchOnKeyPress),
       "SEARCH_ON_KEY_PRESS",
       0,
       "Search on Key Press",
       "Open a menu search when a key pressed while the menu is open"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "Menu", nullptr);
  BLR_def_struct_ui_text(srna, "Menu", "Editor menu containing buttons");
  BLR_def_struct_sdna(srna, "Menu");
  BLR_def_struct_refine_func(srna, "rna_Menu_refine");
  BLR_def_struct_register_funcs(srna, "rna_Menu_register", "rna_Menu_unregister", nullptr);
  BLR_def_struct_translation_context(srna, BLDT_I18NCONTEXT_DEFAULT_BPYRNA);
  BLR_def_struct_flag(srna, STRUCT_PUBLIC_NAMESPACE_INHERIT);

  /* poll */
  func = BLR_def_function(srna, "poll", nullptr);
  BLR_def_function_ui_description(
      func, "If this method returns a non-null output, then the menu can be drawn");
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_REGISTER_OPTIONAL);
  BLR_def_function_return(func, BLR_def_boolean(func, "visible", false, "", ""));
  parm = BLR_def_pointer(func, "context", "Context", "", "The context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  /* draw */
  func = BLR_def_function(srna, "draw", nullptr);
  BLR_def_function_ui_description(func, "Draw UI elements into the menu UI layout");
  BLR_def_function_flag(func, FUNC_REGISTER);
  parm = BLR_def_pointer(func, "context", "Context", "", "The context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  BLR_define_verify_sdna(false); /* not in sdna */

  prop = BLR_def_property(srna, "layout", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "layout");
  BLR_def_property_struct_type(prop, "UILayout");
  BLR_def_property_ui_text(prop, "Layout", "Defines the structure of the menu in the UI");

  /* registration */
  prop = BLR_def_property(srna, "bl_idname", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->idname");
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(prop,
                           "ID Name",
                           "If this is set, the menu gets a custom ID, otherwise it takes the "
                           "name of the class used to define the menu (for example, if the "
                           "class name is \"OBJECT_MT_hello\", and bl_idname is not set by the "
                           "script, then bl_idname = \"OBJECT_MT_hello\")");

  prop = BLR_def_property(srna, "bl_label", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->label");
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(prop, "Label", "The menu label");

  prop = BLR_def_property(srna, "bl_translation_context", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->translation_context");
  BLR_def_property_string_default(prop, BLDT_I18NCONTEXT_DEFAULT_BPYRNA);
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);

  prop = BLR_def_property(srna, "bl_description", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->description");
  BLR_def_property_string_maxlength(prop, BLR_DYN_DESCR_MAX); /* else it uses the pointer size! */
  BLR_def_property_string_funcs(prop, nullptr, nullptr, "rna_Menu_bl_description_set");
  // BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_clear_flag(prop, PROP_NEVER_NULL); /* check for nullptr */

  prop = BLR_def_property(srna, "bl_owner_id", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->owner_id");
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);

  prop = BLR_def_property(srna, "bl_options", PROP_ENUM, PROP_NONE);
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL | PROP_ENUM_FLAG);
  BLR_def_property_enum_sdna(prop, nullptr, "type->flag");
  BLR_def_property_enum_items(prop, menu_flag_items);
  BLR_def_property_ui_text(prop, "Options", "Options for this menu type");

  BLR_define_verify_sdna(true);
}

static void rna_def_asset_shelf(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem asset_shelf_flag_items[] = {
      {ASSET_SHELF_TYPE_FLAG_NO_ASSET_DRAG,
       "NO_ASSET_DRAG",
       0,
       "No Asset Dragging",
       "Disable the default asset dragging on drag events. Useful for implementing custom "
       "dragging via custom key-map items."},
      {ASSET_SHELF_TYPE_FLAG_DEFAULT_VISIBLE,
       "DEFAULT_VISIBLE",
       0,
       "Visible by Default",
       "Unhide the asset shelf when it's available for the first time, otherwise it will be "
       "hidden"},
      {ASSET_SHELF_TYPE_FLAG_STORE_CATALOGS_IN_PREFS,
       "STORE_ENABLED_CATALOGS_IN_PREFERENCES",
       0,
       "Store Enabled Catalogs in Preferences",
       "Store the shelf's enabled catalogs in the preferences rather than the local asset shelf "
       "settings"},
      {ASSET_SHELF_TYPE_FLAG_ACTIVATE_FOR_CONTEXT_MENU,
       "ACTIVATE_FOR_CONTEXT_MENU",
       0,
       "",
       "When spawning a context menu for an asset, activate the asset and call "
       "`bl_activate_operator` if present, rather than just highlighting the asset"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "AssetShelf", nullptr);
  BLR_def_struct_ui_text(srna, "Asset Shelf", "Regions for quick access to assets");
  BLR_def_struct_refine_func(srna, "rna_AssetShelf_refine");
  BLR_def_struct_register_funcs(
      srna, "rna_AssetShelf_register", "rna_AssetShelf_unregister", nullptr);
  BLR_def_struct_translation_context(srna, BLDT_I18NCONTEXT_DEFAULT_BPYRNA);
  BLR_def_struct_flag(srna, STRUCT_PUBLIC_NAMESPACE_INHERIT);

  /* registration */

  prop = BLR_def_property(srna, "bl_idname", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->idname");
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(prop,
                           "ID Name",
                           "If this is set, the asset gets a custom ID, otherwise it takes the "
                           "name of the class used to define the asset (for example, if the "
                           "class name is \"OBJECT_AST_hello\", and bl_idname is not set by the "
                           "script, then bl_idname = \"OBJECT_AST_hello\")");

  prop = BLR_def_property(srna, "bl_space_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "type->space_type");
  BLR_def_property_enum_items(prop, rna_enum_space_type_items);
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(prop,
                           "Space Type",
                           "The space where the asset shelf will show up in. Ignored for popup "
                           "asset shelves which can be displayed in any space.");

  prop = BLR_def_property(srna, "bl_options", PROP_ENUM, PROP_NONE);
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL | PROP_ENUM_FLAG);
  BLR_def_property_enum_sdna(prop, nullptr, "type->flag");
  BLR_def_property_enum_items(prop, asset_shelf_flag_items);
  BLR_def_property_ui_text(prop, "Options", "Options for this asset shelf type");

  prop = BLR_def_property(srna, "bl_activate_operator", PROP_STRING, PROP_NONE);
  BLR_def_property_string_funcs(prop,
                                "rna_AssetShelf_activate_operator_get",
                                "rna_AssetShelf_activate_operator_length",
                                "rna_AssetShelf_activate_operator_set");
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(
      prop,
      "Activate Operator",
      "Operator to call when activating an item with asset reference properties");

  prop = BLR_def_property(srna, "bl_drag_operator", PROP_STRING, PROP_NONE);
  BLR_def_property_string_funcs(prop,
                                "rna_AssetShelf_drag_operator_get",
                                "rna_AssetShelf_drag_operator_length",
                                "rna_AssetShelf_drag_operator_set");
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(
      prop,
      "Drag Operator",
      "Operator to call when dragging an item with asset reference properties");

  prop = BLR_def_property(srna, "bl_default_preview_size", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "type->default_preview_size");
  BLR_def_property_range(prop, 32, 256);
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(
      prop, "Default Preview Size", "Default size of the asset preview thumbnails in pixels");

  for (uint i = 0; rna_enum_id_type_filter_items[i].identifier; i++) {
    const IDFilterEnumPropertyItem *item = &rna_enum_id_type_filter_items[i];

    PropertyRNA *prop = BLR_def_property(srna, item->identifier, PROP_BOOLEAN, PROP_NONE);
    BLR_def_property_boolean_sdna(prop, nullptr, "type->id_types_prefilter", item->flag);
    BLR_def_property_ui_text(prop, item->name, item->description);
    BLR_def_property_ui_icon(prop, item->icon, 0);
    BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  }

  PropertyRNA *parm;
  FunctionRNA *func;

  func = BLR_def_function(srna, "poll", nullptr);
  BLR_def_function_ui_description(
      func, "If this method returns a non-null output, the asset shelf will be visible");
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_REGISTER_OPTIONAL);
  BLR_def_function_return(func, BLR_def_boolean(func, "visible", false, "", ""));
  parm = BLR_def_pointer(func, "context", "Context", "", "The context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "asset_poll", nullptr);
  BLR_def_function_ui_description(
      func,
      "Determine if an asset should be visible in the asset shelf. If this method returns a "
      "non-null output, the asset will be visible.");
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_REGISTER_OPTIONAL);
  BLR_def_function_return(func, BLR_def_boolean(func, "visible", false, "", ""));
  parm = BLR_def_pointer(
      func, "asset", "AssetRepresentation", "", "The asset to test for visibility");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "get_active_asset", nullptr);
  BLR_def_function_ui_description(
      func,
      "Return a reference to the asset that should be highlighted as active in the asset shelf");
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_REGISTER_OPTIONAL);
  /* return type */
  parm = BLR_def_pointer(func,
                         "asset_reference",
                         "AssetWeakReference",
                         "",
                         "The weak reference to the asset to be highlighted as active, or None");
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "draw_context_menu", nullptr);
  BLR_def_function_ui_description(
      func, "Draw UI elements into the context menu UI layout displayed on right click");
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_REGISTER_OPTIONAL);
  parm = BLR_def_pointer(func, "context", "Context", "", "The context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "asset", "AssetRepresentation", "", "The active asset");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_pointer(func, "layout", "UILayout", "", "The layout to draw into");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  prop = rna_def_asset_library_ui_reference_common(
      srna, "rna_AssetShelf_asset_library_get", "rna_AssetShelf_asset_library_set");
  BLR_def_property_ui_text(
      prop, "Asset Library", "Choose the asset library to display assets from");
  BLR_def_property_update(prop, NC_SPACE | ND_REGIONS_ASSET_SHELF, nullptr);

  prop = BLR_def_property(srna, "show_names", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "settings.display_flag", ASSETSHELF_SHOW_NAMES);
  BLR_def_property_ui_text(prop,
                           "Show Names",
                           "Show the asset name together with the preview. Otherwise only the "
                           "preview will be visible.");
  BLR_def_property_update(prop, NC_SPACE | ND_REGIONS_ASSET_SHELF, nullptr);

  prop = BLR_def_property(srna, "preview_size", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "settings.preview_size");
  BLR_def_property_range(prop, 24, 256);
  BLR_def_property_int_default_func(prop, "rna_AssetShelf_preview_size_default");
  BLR_def_property_ui_text(prop, "Preview Size", "Size of the asset preview thumbnails in pixels");
  BLR_def_property_update(prop, NC_SPACE | ND_REGIONS_ASSET_SHELF, nullptr);

  prop = BLR_def_property(srna, "search_filter", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "settings.search_string");
  BLR_def_property_ui_text(prop, "Display Filter", "Filter assets by name");
  BLR_def_property_flag(prop, PROP_TEXTEDIT_UPDATE);
  BLR_def_property_update(prop, NC_SPACE | ND_REGIONS_ASSET_SHELF, nullptr);
}

static void rna_def_file_handler(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "FileHandler", nullptr);
  BLR_def_struct_ui_text(srna,
                         "File Handler Type",
                         "Extends functionality to operators that manages files, such as adding "
                         "drag and drop support");
  BLR_def_struct_refine_func(srna, "rna_FileHandler_refine");
  BLR_def_struct_register_funcs(
      srna, "rna_FileHandler_register", "rna_FileHandler_unregister", nullptr);

  BLR_def_struct_translation_context(srna, BLDT_I18NCONTEXT_DEFAULT_BPYRNA);
  BLR_def_struct_flag(srna, STRUCT_PUBLIC_NAMESPACE_INHERIT);

  /* registration */

  prop = BLR_def_property(srna, "bl_idname", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->idname");
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(
      prop,
      "ID Name",
      "If this is set, the file handler gets a custom ID, otherwise it takes the "
      "name of the class used to define the file handler (for example, if the "
      "class name is \"OBJECT_FH_hello\", and bl_idname is not set by the "
      "script, then bl_idname = \"OBJECT_FH_hello\")");

  prop = BLR_def_property(srna, "bl_import_operator", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->import_operator");
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(
      prop,
      "Operator",
      "Operator that can handle import for files with the extensions given in bl_file_extensions");
  prop = BLR_def_property(srna, "bl_export_operator", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->export_operator");
  BLR_def_property_flag(prop, PROP_REGISTER_OPTIONAL);
  BLR_def_property_ui_text(
      prop,
      "Operator",
      "Operator that can handle export for files with the extensions given in bl_file_extensions");

  prop = BLR_def_property(srna, "bl_label", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->label");
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(prop, "Label", "The file handler label");

  prop = BLR_def_property(srna, "bl_file_extensions", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "type->file_extensions_str");
  BLR_def_property_flag(prop, PROP_REGISTER);
  BLR_def_property_ui_text(
      prop,
      "File Extensions",
      "Formatted string of file extensions supported by the file handler, each extension should "
      "start with a \".\" and be separated by \";\"."
      "\nFor Example: ``\".blend;.ble\"``");

  PropertyRNA *parm;
  FunctionRNA *func;

  func = BLR_def_function(srna, "poll_drop", nullptr);
  BLR_def_function_ui_description(
      func,
      "If this method returns True, can be used to handle the drop of a drag-and-drop action");
  BLR_def_function_flag(func, FUNC_NO_SELF | FUNC_REGISTER_OPTIONAL);
  BLR_def_function_return(func, BLR_def_boolean(func, "is_usable", false, "", ""));
  parm = BLR_def_pointer(func, "context", "Context", "", "The context");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);

  func = BLR_def_function(srna, "label_with_extensions", "rna_FileHandler_label_with_extensions");
  BLR_def_function_ui_description(
      func, "Return the label of the file handler with the given ID, with its file extensions");
  BLR_def_function_flag(func, FUNC_NO_SELF);
  parm = BLR_def_string(func, "idname", nullptr, sizeof(bke::FileHandlerType::idname), "", "");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_string(
      func, "result", nullptr, FH_MAX_FILE_EXTENSIONS_STR + OP_MAX_TYPENAME + 3, "result", "");
  BLR_def_parameter_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));
  BLR_def_function_output(func, parm);
}

static void rna_def_layout_panel_state(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "LayoutPanelState", nullptr);

  prop = BLR_def_property(srna, "is_open", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LAYOUT_PANEL_STATE_FLAG_OPEN);
  BLR_def_property_ui_text(prop, "Is Open", "");
}

static void rna_def_ui_textbox_state(BlenderRNA *brna)
{
  StructRNA *srna = BLR_def_struct(brna, "TextboxState", nullptr);
  BLR_def_struct_sdna(srna, "TextboxState");
  PropertyRNA *prop;
  prop = BLR_def_property(srna, "visible_lines", PROP_INT, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  prop = BLR_def_property(srna, "scroll", PROP_INT, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
}

void BLR_def_ui(BlenderRNA *brna)
{
  rna_def_ui_layout(brna);
  rna_def_panel(brna);
  rna_def_uilist(brna);
  rna_def_header(brna);
  rna_def_menu(brna);
  rna_def_asset_shelf(brna);
  rna_def_file_handler(brna);
  rna_def_layout_panel_state(brna);
  rna_def_ui_textbox_state(brna);
}

}  // namespace blinder

#endif /* BLR_RUNTIME */
