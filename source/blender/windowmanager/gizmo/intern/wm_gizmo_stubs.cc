/* SPDX-FileCopyrightText: 2026 Blinder Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 *
 * Headless no-op stubs for the interactive viewport gizmo runtime.
 */

#include "BLD_listBase.h"
#include "BLD_math_matrix_c.hh"
#include "BLD_string_ref.hh"
#include "BLD_utildefines.hh"

#include "WM_api.hh"
#include "WM_gizmo_api.hh"
#include "WM_gizmo_types.hh"
#include "wm_gizmo_intern.hh"
#include "wm_gizmo_wmapi.hh"

namespace blinder {

static wmGizmoMapType g_dummy_gizmomaptype = {};
static wmGizmoGroupType g_dummy_gizmogrouptype = {};
static wmGizmoGroupTypeRef g_dummy_gizmogrouptype_ref = {};
static ListBaseT<wmGizmoGroup> g_empty_gizmogroup_list = {nullptr, nullptr};

/* -------------------------------------------------------------------- */
/* #wmGizmo */

wmGizmo *WM_gizmo_new_ptr(const wmGizmoType * /*gzt*/,
                          wmGizmoGroup * /*gzgroup*/,
                          PointerRNA * /*properties*/)
{
  return nullptr;
}

wmGizmo *WM_gizmo_new(const StringRef /*idname*/,
                      wmGizmoGroup * /*gzgroup*/,
                      PointerRNA * /*properties*/)
{
  return nullptr;
}

void WM_gizmo_free(wmGizmo * /*gz*/) {}

void WM_gizmo_unlink(ListBaseT<wmGizmo> * /*gizmolist*/,
                     wmGizmoMap * /*gzmap*/,
                     wmGizmo * /*gz*/,
                     bContext * /*C*/)
{
}

wmGizmoOpElem *WM_gizmo_operator_get(wmGizmo * /*gz*/, int /*part_index*/)
{
  return nullptr;
}

PointerRNA *WM_gizmo_operator_set(wmGizmo * /*gz*/,
                                  int /*part_index*/,
                                  wmOperatorType * /*ot*/,
                                  IDProperty * /*properties*/)
{
  return nullptr;
}

wmOperatorStatus WM_gizmo_operator_invoke(bContext * /*C*/,
                                          wmGizmo * /*gz*/,
                                          wmGizmoOpElem * /*gzop*/,
                                          const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

void WM_gizmo_set_matrix_rotation_from_z_axis(wmGizmo * /*gz*/, const float /*z_axis*/[3]) {}

void WM_gizmo_set_matrix_rotation_from_yz_axis(wmGizmo * /*gz*/,
                                               const float /*y_axis*/[3],
                                               const float /*z_axis*/[3])
{
}

void WM_gizmo_set_matrix_location(wmGizmo * /*gz*/, const float /*origin*/[3]) {}

void WM_gizmo_set_matrix_offset_rotation_from_z_axis(wmGizmo * /*gz*/, const float /*z_axis*/[3])
{
}

void WM_gizmo_set_matrix_offset_rotation_from_yz_axis(wmGizmo * /*gz*/,
                                                      const float /*y_axis*/[3],
                                                      const float /*z_axis*/[3])
{
}

void WM_gizmo_set_matrix_offset_location(wmGizmo * /*gz*/, const float /*offset*/[3]) {}

void WM_gizmo_set_flag(wmGizmo * /*gz*/, const int /*flag*/, const bool /*enable*/) {}

void WM_gizmo_set_scale(wmGizmo * /*gz*/, const float /*scale*/) {}

void WM_gizmo_set_line_width(wmGizmo * /*gz*/, const float /*line_width*/) {}

void WM_gizmo_get_color(const wmGizmo * /*gz*/, float color[4])
{
  color[0] = color[1] = color[2] = color[3] = 0.0f;
}

void WM_gizmo_set_color(wmGizmo * /*gz*/, const float /*color*/[4]) {}

void WM_gizmo_get_color_highlight(const wmGizmo * /*gz*/, float color_hi[4])
{
  color_hi[0] = color_hi[1] = color_hi[2] = color_hi[3] = 0.0f;
}

void WM_gizmo_set_color_highlight(wmGizmo * /*gz*/, const float /*color_hi*/[4]) {}

void WM_gizmo_set_fn_custom_modal(wmGizmo * /*gz*/, wmGizmoFnModal /*fn*/) {}

bool WM_gizmo_select_unlink(wmGizmoMap * /*gzmap*/, wmGizmo * /*gz*/)
{
  return false;
}

bool WM_gizmo_select_set(wmGizmoMap * /*gzmap*/, wmGizmo * /*gz*/, bool /*select*/)
{
  return false;
}

bool WM_gizmo_highlight_set(wmGizmoMap * /*gzmap*/, wmGizmo * /*gz*/)
{
  return false;
}

void WM_gizmo_modal_set_from_setup(wmGizmoMap * /*gzmap*/,
                                   bContext * /*C*/,
                                   wmGizmo * /*gz*/,
                                   int /*part_index*/,
                                   const wmEvent * /*event*/)
{
}

void WM_gizmo_modal_set_while_modal(wmGizmoMap * /*gzmap*/,
                                    bContext * /*C*/,
                                    wmGizmo * /*gz*/,
                                    const wmEvent * /*event*/)
{
}

void WM_gizmo_calc_matrix_final_params(const wmGizmo * /*gz*/,
                                       const wmGizmoMatrixParams * /*params*/,
                                       float r_mat[4][4])
{
  unit_m4(r_mat);
}

void WM_gizmo_calc_matrix_final_no_offset(const wmGizmo * /*gz*/, float r_mat[4][4])
{
  unit_m4(r_mat);
}

void WM_gizmo_calc_matrix_final(const wmGizmo * /*gz*/, float r_mat[4][4])
{
  unit_m4(r_mat);
}

void WM_gizmo_properties_create_ptr(PointerRNA *ptr, wmGizmoType * /*gzt*/)
{
  if (ptr) {
    *ptr = {};
  }
}

void WM_gizmo_properties_create(PointerRNA *ptr, const StringRef /*gtstring*/)
{
  if (ptr) {
    *ptr = {};
  }
}

void WM_gizmo_properties_alloc(PointerRNA **ptr,
                               IDProperty ** /*properties*/,
                               const StringRef /*gtstring*/)
{
  if (ptr) {
    *ptr = nullptr;
  }
}

void WM_gizmo_properties_sanitize(PointerRNA * /*ptr*/, const bool /*no_context*/) {}

bool WM_gizmo_properties_default(PointerRNA * /*ptr*/, const bool /*do_update*/)
{
  return false;
}

void WM_gizmo_properties_reset(wmGizmo * /*gz*/) {}

void WM_gizmo_properties_clear(PointerRNA * /*ptr*/) {}

void WM_gizmo_properties_free(PointerRNA * /*ptr*/) {}

bool WM_gizmo_group_is_modal(const wmGizmoGroup * /*gzgroup*/)
{
  return false;
}

bool WM_gizmo_context_check_drawstep(const bContext * /*C*/, eWM_GizmoFlagMapDrawStep /*step*/)
{
  return false;
}

/* -------------------------------------------------------------------- */
/* #wmGizmoType */

const wmGizmoType *WM_gizmotype_find(const StringRef /*idname*/, bool /*quiet*/)
{
  return nullptr;
}

void WM_gizmotype_append(void (*/*gtfunc*/)(wmGizmoType *)) {}

void WM_gizmotype_append_ptr(void (*/*gtfunc*/)(wmGizmoType *, void *), void * /*userdata*/) {}

void WM_gizmotype_free_ptr(wmGizmoType * /*gzt*/) {}

void WM_gizmotype_remove_ptr(bContext * /*C*/, Main * /*bmain*/, wmGizmoType * /*gzt*/) {}

bool WM_gizmotype_remove(bContext * /*C*/, Main * /*bmain*/, const StringRef /*idname*/)
{
  return false;
}

void wm_gizmotype_free() {}

void wm_gizmotype_init() {}

/* -------------------------------------------------------------------- */
/* #wmGizmoGroup / #wmGizmoGroupType */

wmGizmoGroupType *WM_gizmogrouptype_find(const StringRef /*idname*/, bool /*quiet*/)
{
  return nullptr;
}

wmGizmoGroupType *WM_gizmogrouptype_append(void (*/*wtfunc*/)(wmGizmoGroupType *))
{
  g_dummy_gizmogrouptype = {};
  return &g_dummy_gizmogrouptype;
}

wmGizmoGroupType *WM_gizmogrouptype_append_ptr(void (*/*wtfunc*/)(wmGizmoGroupType *, void *),
                                               void * /*userdata*/)
{
  g_dummy_gizmogrouptype = {};
  return &g_dummy_gizmogrouptype;
}

wmGizmoGroupTypeRef *WM_gizmogrouptype_append_and_link(wmGizmoMapType * /*gzmap_type*/,
                                                       void (*/*wtfunc*/)(wmGizmoGroupType *))
{
  g_dummy_gizmogrouptype_ref = {};
  return &g_dummy_gizmogrouptype_ref;
}

void WM_gizmo_group_type_free_ptr(wmGizmoGroupType * /*gzgt*/) {}

bool WM_gizmo_group_type_free(const StringRef /*idname*/)
{
  return false;
}

void wm_gizmogrouptype_free() {}

void wm_gizmogrouptype_init() {}

void WM_gizmo_group_tag_remove(wmGizmoGroup * /*gzgroup*/) {}

int WM_gizmo_cmp_temp_fl(const void * /*gz_a_ptr*/, const void * /*gz_b_ptr*/)
{
  return 0;
}

int WM_gizmo_cmp_temp_fl_reverse(const void * /*gz_a_ptr*/, const void * /*gz_b_ptr*/)
{
  return 0;
}

void WM_gizmogroup_ensure_init(const bContext * /*C*/, wmGizmoGroup * /*gzgroup*/) {}

void WM_gizmo_group_remove_by_tool(bContext * /*C*/,
                                   Main * /*bmain*/,
                                   const wmGizmoGroupType * /*gzgt*/,
                                   const bToolRef * /*tref*/)
{
}

bool wm_gizmogroup_is_any_selected(const wmGizmoGroup * /*gzgroup*/)
{
  return false;
}

static wmOperatorStatus gizmo_stub_exec(bContext * /*C*/, wmOperator * /*op*/)
{
  return OPERATOR_CANCELLED;
}

void GIZMOGROUP_OT_gizmo_select(wmOperatorType *ot)
{
  ot->name = "Gizmo Select";
  ot->idname = "GIZMOGROUP_OT_gizmo_select";
  ot->exec = gizmo_stub_exec;
}

void GIZMOGROUP_OT_gizmo_tweak(wmOperatorType *ot)
{
  ot->name = "Gizmo Tweak";
  ot->idname = "GIZMOGROUP_OT_gizmo_tweak";
  ot->exec = gizmo_stub_exec;
}

wmKeyMap *WM_gizmogroup_setup_keymap_generic(const wmGizmoGroupType * /*gzgt*/, wmKeyConfig * /*kc*/)
{
  return nullptr;
}

wmKeyMap *WM_gizmogroup_setup_keymap_generic_drag(const wmGizmoGroupType * /*gzgt*/,
                                                  wmKeyConfig * /*kc*/)
{
  return nullptr;
}

wmKeyMap *WM_gizmogroup_setup_keymap_generic_maybe_drag(const wmGizmoGroupType * /*gzgt*/,
                                                        wmKeyConfig * /*kc*/)
{
  return nullptr;
}

wmKeyMap *WM_gizmogroup_setup_keymap_generic_select(const wmGizmoGroupType * /*gzgt*/,
                                                    wmKeyConfig * /*kc*/)
{
  return nullptr;
}

wmKeyMap *WM_gizmo_keymap_generic_with_keyconfig(wmKeyConfig * /*kc*/)
{
  return nullptr;
}

wmKeyMap *WM_gizmo_keymap_generic(wmWindowManager * /*wm*/)
{
  return nullptr;
}

wmKeyMap *WM_gizmo_keymap_generic_select_with_keyconfig(wmKeyConfig * /*kc*/)
{
  return nullptr;
}

wmKeyMap *WM_gizmo_keymap_generic_select(wmWindowManager * /*wm*/)
{
  return nullptr;
}

wmKeyMap *WM_gizmo_keymap_generic_drag_with_keyconfig(wmKeyConfig * /*kc*/)
{
  return nullptr;
}

wmKeyMap *WM_gizmo_keymap_generic_drag(wmWindowManager * /*wm*/)
{
  return nullptr;
}

wmKeyMap *WM_gizmo_keymap_generic_press_drag_with_keyconfig(wmKeyConfig * /*kc*/)
{
  return nullptr;
}

wmKeyMap *WM_gizmo_keymap_generic_press_drag(wmWindowManager * /*wm*/)
{
  return nullptr;
}

wmKeyMap *WM_gizmo_keymap_generic_maybe_drag_with_keyconfig(wmKeyConfig * /*kc*/)
{
  return nullptr;
}

wmKeyMap *WM_gizmo_keymap_generic_maybe_drag(wmWindowManager * /*wm*/)
{
  return nullptr;
}

wmGizmoGroupTypeRef *WM_gizmomaptype_group_find_ptr(wmGizmoMapType * /*gzmap_type*/,
                                                    const wmGizmoGroupType * /*gzgt*/)
{
  return nullptr;
}

wmGizmoGroupTypeRef *WM_gizmomaptype_group_find(wmGizmoMapType * /*gzmap_type*/,
                                                const StringRef /*idname*/)
{
  return nullptr;
}

wmGizmoGroupTypeRef *WM_gizmomaptype_group_link(wmGizmoMapType * /*gzmap_type*/,
                                                const StringRef /*idname*/)
{
  return nullptr;
}

wmGizmoGroupTypeRef *WM_gizmomaptype_group_link_ptr(wmGizmoMapType * /*gzmap_type*/,
                                                    wmGizmoGroupType * /*gzgt*/)
{
  return nullptr;
}

void WM_gizmomaptype_group_init_runtime_keymap(const Main * /*bmain*/, wmGizmoGroupType * /*gzgt*/)
{
}

void WM_gizmomaptype_group_init_runtime(const Main * /*bmain*/,
                                        wmGizmoMapType * /*gzmap_type*/,
                                        wmGizmoGroupType * /*gzgt*/)
{
}

wmGizmoGroup *WM_gizmomaptype_group_init_runtime_with_region(wmGizmoMapType * /*gzmap_type*/,
                                                             wmGizmoGroupType * /*gzgt*/,
                                                             ARegion * /*region*/)
{
  return nullptr;
}

void WM_gizmomaptype_group_free(wmGizmoGroupTypeRef * /*gzgt_ref*/) {}

void WM_gizmomaptype_group_unlink(bContext * /*C*/,
                                  Main * /*bmain*/,
                                  wmGizmoMapType * /*gzmap_type*/,
                                  const wmGizmoGroupType * /*gzgt*/)
{
}

void WM_gizmo_group_type_add_ptr_ex(wmGizmoGroupType * /*gzgt*/, wmGizmoMapType * /*gzmap_type*/)
{
}

void WM_gizmo_group_type_add_ptr(wmGizmoGroupType * /*gzgt*/) {}

void WM_gizmo_group_type_add(const StringRef /*idname*/) {}

bool WM_gizmo_group_type_ensure_ptr_ex(wmGizmoGroupType * /*gzgt*/,
                                       wmGizmoMapType * /*gzmap_type*/)
{
  return false;
}

bool WM_gizmo_group_type_ensure_ptr(wmGizmoGroupType * /*gzgt*/)
{
  return false;
}

bool WM_gizmo_group_type_ensure(const StringRef /*idname*/)
{
  return false;
}

void WM_gizmo_group_type_remove_ptr_ex(Main * /*bmain*/,
                                       wmGizmoGroupType * /*gzgt*/,
                                       wmGizmoMapType * /*gzmap_type*/)
{
}

void WM_gizmo_group_type_remove_ptr(Main * /*bmain*/, wmGizmoGroupType * /*gzgt*/) {}

void WM_gizmo_group_type_remove(Main * /*bmain*/, const StringRef /*idname*/) {}

void WM_gizmo_group_type_reinit_ptr_ex(Main * /*bmain*/,
                                       wmGizmoGroupType * /*gzgt*/,
                                       wmGizmoMapType * /*gzmap_type*/)
{
}

void WM_gizmo_group_type_reinit_ptr(Main * /*bmain*/, wmGizmoGroupType * /*gzgt*/) {}

void WM_gizmo_group_type_reinit(Main * /*bmain*/, const StringRef /*idname*/) {}

void WM_gizmo_group_type_unlink_delayed_ptr_ex(wmGizmoGroupType * /*gzgt*/,
                                               wmGizmoMapType * /*gzmap_type*/)
{
}

void WM_gizmo_group_type_unlink_delayed_ptr(wmGizmoGroupType * /*gzgt*/) {}

void WM_gizmo_group_type_unlink_delayed(const StringRef /*idname*/) {}

void WM_gizmo_group_unlink_delayed_ptr_from_space(wmGizmoGroupType * /*gzgt*/,
                                                  wmGizmoMapType * /*gzmap_type*/,
                                                  ScrArea * /*area*/)
{
}

bool WM_gizmo_group_type_poll(const bContext * /*C*/, const wmGizmoGroupType * /*gzgt*/)
{
  return false;
}

void WM_gizmo_group_refresh(const bContext * /*C*/, wmGizmoGroup * /*gzgroup*/) {}

/* -------------------------------------------------------------------- */
/* #wmGizmoMap */

wmGizmoMap *WM_gizmomap_new_from_type(const wmGizmoMapType_Params * /*gzmap_params*/)
{
  return nullptr;
}

void wm_gizmomap_remove(wmGizmoMap * /*gzmap*/) {}

void WM_gizmomap_reinit(wmGizmoMap * /*gzmap*/) {}

wmGizmoGroup *WM_gizmomap_group_find(wmGizmoMap * /*gzmap*/, const char * /*idname*/)
{
  return nullptr;
}

wmGizmoGroup *WM_gizmomap_group_find_ptr(wmGizmoMap * /*gzmap*/, const wmGizmoGroupType * /*gzgt*/)
{
  return nullptr;
}

const ListBaseT<wmGizmoGroup> *WM_gizmomap_group_list(wmGizmoMap * /*gzmap*/)
{
  return &g_empty_gizmogroup_list;
}

bool WM_gizmomap_is_any_selected(const wmGizmoMap * /*gzmap*/)
{
  return false;
}

wmGizmo *WM_gizmomap_get_modal(const wmGizmoMap * /*gzmap*/)
{
  return nullptr;
}

bool WM_gizmomap_minmax(const wmGizmoMap * /*gzmap*/,
                        bool /*use_hidden*/,
                        bool /*use_select*/,
                        float /*r_min*/[3],
                        float /*r_max*/[3])
{
  return false;
}

eWM_GizmoFlagMapDrawStep WM_gizmomap_drawstep_from_gizmo_group(const wmGizmoGroup * /*gzgroup*/)
{
  return WM_GIZMOMAP_DRAWSTEP_3D;
}

void WM_gizmomap_tag_refresh_drawstep(wmGizmoMap * /*gzmap*/,
                                      const eWM_GizmoFlagMapDrawStep /*drawstep*/)
{
}

void WM_gizmomap_tag_refresh(wmGizmoMap * /*gzmap*/) {}

bool WM_gizmomap_tag_delay_refresh_for_tweak_check(wmGizmoMap * /*gzmap*/)
{
  return false;
}

void WM_gizmomap_draw(wmGizmoMap * /*gzmap*/,
                      const bContext * /*C*/,
                      const eWM_GizmoFlagMapDrawStep /*drawstep*/)
{
}

bool wm_gizmomap_highlight_pending(const wmGizmoMap * /*gzmap*/)
{
  return false;
}

bool wm_gizmomap_highlight_handled(wmGizmoMap * /*gzmap*/)
{
  return false;
}

wmGizmo *wm_gizmomap_highlight_find(wmGizmoMap * /*gzmap*/,
                                    bContext * /*C*/,
                                    const wmEvent * /*event*/,
                                    int * /*r_part*/)
{
  return nullptr;
}

void WM_gizmomap_add_handlers(ARegion * /*region*/, wmGizmoMap * /*gzmap*/) {}

void wm_gizmomaps_handled_modal_update(bContext * /*C*/,
                                       wmEvent * /*event*/,
                                       wmEventHandler_Op * /*handler*/)
{
}

bool WM_gizmomap_select_all(bContext * /*C*/, wmGizmoMap * /*gzmap*/, const int /*action*/)
{
  return false;
}

void wm_gizmomap_handler_context_op(bContext * /*C*/, wmEventHandler_Op * /*handler*/) {}

void wm_gizmomap_handler_context_gizmo(bContext * /*C*/, wmEventHandler_Gizmo * /*handler*/) {}

bool WM_gizmomap_cursor_set(const wmGizmoMap * /*gzmap*/, wmWindow * /*win*/)
{
  return false;
}

bool wm_gizmomap_highlight_set(wmGizmoMap * /*gzmap*/,
                               const bContext * /*C*/,
                               wmGizmo * /*gz*/,
                               int /*part*/)
{
  return false;
}

wmGizmo *wm_gizmomap_highlight_get(wmGizmoMap * /*gzmap*/)
{
  return nullptr;
}

void wm_gizmomap_modal_set(wmGizmoMap * /*gzmap*/,
                           bContext * /*C*/,
                           wmGizmo * /*gz*/,
                           const wmEvent * /*event*/,
                           bool /*enable*/)
{
}

wmGizmo *wm_gizmomap_modal_get(wmGizmoMap * /*gzmap*/)
{
  return nullptr;
}

wmGizmo **wm_gizmomap_selected_get(wmGizmoMap * /*gzmap*/, int *r_selected_len)
{
  if (r_selected_len) {
    *r_selected_len = 0;
  }
  return nullptr;
}

ListBaseT<wmGizmoGroup> *wm_gizmomap_groups_get(wmGizmoMap * /*gzmap*/)
{
  return &g_empty_gizmogroup_list;
}

void WM_gizmomap_message_subscribe(const bContext * /*C*/,
                                   wmGizmoMap * /*gzmap*/,
                                   ARegion * /*region*/,
                                   wmMsgBus * /*mbus*/)
{
}

ARegion *WM_gizmomap_tooltip_init(bContext * /*C*/,
                                  ARegion * /*region*/,
                                  int * /*r_pass*/,
                                  double * /*pass_delay*/,
                                  bool * /*r_exit_on_event*/)
{
  return nullptr;
}

wmGizmoMapType *WM_gizmomaptype_find(const wmGizmoMapType_Params * /*gzmap_params*/)
{
  return nullptr;
}

wmGizmoMapType *WM_gizmomaptype_ensure(const wmGizmoMapType_Params * /*gzmap_params*/)
{
  return &g_dummy_gizmomaptype;
}

void wm_gizmomaptypes_free() {}

void wm_gizmos_keymap(wmKeyConfig * /*keyconf*/) {}

void WM_gizmoconfig_update_tag_group_type_init(wmGizmoMapType * /*gzmap_type*/,
                                               wmGizmoGroupType * /*gzgt*/)
{
}

void WM_gizmoconfig_update_tag_group_type_remove(wmGizmoMapType * /*gzmap_type*/,
                                                 wmGizmoGroupType * /*gzgt*/)
{
}

void WM_gizmoconfig_update_tag_group_remove(wmGizmoMap * /*gzmap*/) {}

void WM_gizmoconfig_update_tag_reinit_all() {}

void WM_gizmoconfig_update(Main * /*bmain*/) {}

void WM_reinit_gizmomap_all(Main * /*bmain*/) {}

/* -------------------------------------------------------------------- */
/* Target properties */

wmGizmoProperty *WM_gizmo_target_property_find(wmGizmo * /*gz*/, const char * /*idname*/)
{
  return nullptr;
}

void WM_gizmo_target_property_def_rna_ptr(wmGizmo * /*gz*/,
                                          const wmGizmoPropertyType * /*gz_prop_type*/,
                                          PointerRNA * /*ptr*/,
                                          PropertyRNA * /*prop*/,
                                          int /*index*/)
{
}

void WM_gizmo_target_property_def_rna(wmGizmo * /*gz*/,
                                      const char * /*idname*/,
                                      PointerRNA * /*ptr*/,
                                      const char * /*propname*/,
                                      int /*index*/)
{
}

void WM_gizmo_target_property_def_func_ptr(wmGizmo * /*gz*/,
                                           const wmGizmoPropertyType * /*gz_prop_type*/,
                                           const wmGizmoPropertyFnParams * /*params*/)
{
}

void WM_gizmo_target_property_def_func(wmGizmo * /*gz*/,
                                       const char * /*idname*/,
                                       const wmGizmoPropertyFnParams * /*params*/)
{
}

void WM_gizmo_target_property_clear_rna_ptr(wmGizmo * /*gz*/,
                                            const wmGizmoPropertyType * /*gz_prop_type*/)
{
}

void WM_gizmo_target_property_clear_rna(wmGizmo * /*gz*/, const char * /*idname*/) {}

bool WM_gizmo_target_property_is_valid_any(const wmGizmo * /*gz*/)
{
  return false;
}

bool WM_gizmo_target_property_is_valid(const wmGizmoProperty * /*gz_prop*/)
{
  return false;
}

float WM_gizmo_target_property_float_get(const wmGizmo * /*gz*/, wmGizmoProperty * /*gz_prop*/)
{
  return 0.0f;
}

void WM_gizmo_target_property_float_set(bContext * /*C*/,
                                        const wmGizmo * /*gz*/,
                                        wmGizmoProperty * /*gz_prop*/,
                                        const float /*value*/)
{
}

void WM_gizmo_target_property_float_get_array(const wmGizmo * /*gz*/,
                                              wmGizmoProperty * /*gz_prop*/,
                                              float * /*value*/)
{
}

void WM_gizmo_target_property_float_set_array(bContext * /*C*/,
                                              const wmGizmo * /*gz*/,
                                              wmGizmoProperty * /*gz_prop*/,
                                              const float * /*value*/)
{
}

bool WM_gizmo_target_property_float_range_get(const wmGizmo * /*gz*/,
                                              wmGizmoProperty * /*gz_prop*/,
                                              float /*range*/[2])
{
  return false;
}

int WM_gizmo_target_property_array_length(const wmGizmo * /*gz*/, wmGizmoProperty * /*gz_prop*/)
{
  return 0;
}

const wmGizmoPropertyType *WM_gizmotype_target_property_find(const wmGizmoType * /*gzt*/,
                                                             const char * /*idname*/)
{
  return nullptr;
}

void WM_gizmotype_target_property_def(wmGizmoType * /*gzt*/,
                                      const char * /*idname*/,
                                      int /*data_type*/,
                                      int /*array_length*/)
{
}

void WM_gizmo_do_msg_notify_tag_refresh(bContext * /*C*/,
                                        wmMsgSubscribeKey * /*msg_key*/,
                                        wmMsgSubscribeValue * /*msg_val*/)
{
}

void WM_gizmo_target_property_subscribe_all(wmGizmo * /*gz*/,
                                            wmMsgBus * /*mbus*/,
                                            ARegion * /*region*/)
{
}

void WM_gizmo_target_property_anim_autokey(bContext * /*C*/,
                                           const wmGizmo * /*gz*/,
                                           wmGizmoProperty * /*gz_prop*/)
{
}

}  // namespace blinder
