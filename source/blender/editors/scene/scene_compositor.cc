/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edscene
 */

#include "BLD_listbase.hh"
#include "BLD_string_utf8.hh"

#include "BLDT_translation.hh"

#include "BLD_ID.h"
#include "BLD_node_types.h"
#include "BLD_windowmanager_enums.h"
#include "BLD_windowmanager_types.h"

#include "BLR_access.hh"
#include "BLR_define.hh"
#include "BLR_enum_types.hh"
#include "BLR_prototypes.hh"
#include "BLR_types.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "BLK_asset.hh"
#include "BLK_compositor.hh"
#include "BLK_context.hh"
#include "BLK_idprop.hh"
#include "BLK_lib_id.hh"
#include "BLK_main.hh"
#include "BLK_main_invariants.hh"
#include "BLK_node.hh"
#include "BLK_report.hh"
#include "BLK_screen.hh"

#include "UI_interface.hh"
#include "UI_interface_layout.hh"

#include "AS_asset_catalog.hh"
#include "AS_asset_catalog_tree.hh"
#include "AS_asset_library.hh"
#include "AS_asset_representation.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_build.hh"

#include "NOD_composite.hh"
#include "NOD_defaults.hh"

#include "ED_object.hh"
#include "ED_scene.hh"

namespace blinder {

/* -------------------------------------------------------------------- */
/** \name Operator Utilities
 * \{ */

/* If the "name" property is not set, fill the name property with the name of the effect with a UI
 * panel below the mouse cursor, unless a specific effect is set with a context pointer. Used in
 * order to apply effect operators on hover over their panels. */
static wmOperatorStatus compositor_effect_invoke_properties_with_hover(bContext *C,
                                                                       wmOperator *op,
                                                                       const wmEvent *event)
{
  if (BLR_struct_property_is_set(op->ptr, "name")) {
    return OPERATOR_FINISHED;
  }

  /* Note that the context pointer is *not* the active effect, it is set in UI layouts, see the
   * panel_context_pointer_set calls in effect panel draw functions. */
  PointerRNA ctx_ptr = CTX_data_pointer_get_type(C, "effect", BLR_SceneCompositorEffect);
  if (ctx_ptr) {
    SceneCompositorEffect *effect = static_cast<SceneCompositorEffect *>(ctx_ptr.data);
    BLR_string_set(op->ptr, "name", effect->name);
    return OPERATOR_FINISHED;
  }

  PointerRNA *panel_ptr = ui::region_panel_custom_data_under_cursor(C, event);
  if (panel_ptr == nullptr || !*panel_ptr) {
    /* The operators using this function can typically be called from UIs that aren't related to
     * the effects UI at all. So include #OPERATOR_PASS_THROUGH to not block events from reaching
     * other operators/handlers. */
    return OPERATOR_PASS_THROUGH | OPERATOR_CANCELLED;
  }

  if (!BLR_struct_is_a(panel_ptr->type, BLR_SceneCompositorEffect)) {
    /* Work around multiple operators using the same shortcut. The operators for the other
     * stacks in the property editor use the same key, and will not run after these return
     * OPERATOR_CANCELLED. */
    return OPERATOR_PASS_THROUGH | OPERATOR_CANCELLED;
  }

  const SceneCompositorEffect *effect = static_cast<const SceneCompositorEffect *>(
      panel_ptr->data);
  BLR_string_set(op->ptr, "name", effect->name);
  return OPERATOR_FINISHED;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Add Effect Operator
 * \{ */

static wmOperatorStatus add_compositor_effect_exec(bContext *C, wmOperator * /*op*/)
{
  Scene *scene = CTX_data_scene(C);
  bke::compositor::new_effect(*scene, "Scene Effect");

  WM_event_add_notifier(C, NC_SCENE | ND_COMPO_RESULT, scene);

  return OPERATOR_FINISHED;
}

static void SCENE_OT_add_compositor_effect(wmOperatorType *ot)
{
  ot->name = "Add Scene Effect";
  ot->idname = "SCENE_OT_add_compositor_effect";
  ot->description = "Add a compositor effect to the scene";

  ot->exec = add_compositor_effect_exec;

  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Remove Effect Operator
 * \{ */

static wmOperatorStatus remove_compositor_effect_exec(bContext *C, wmOperator *op)
{
  Scene *scene = CTX_data_scene(C);

  const std::string name = BLR_string_get(op->ptr, "name");
  SceneCompositorEffect *effect = bke::compositor::get_effect(*scene, name);
  if (!effect) {
    BLK_reportf(op->reports, RPT_ERROR, "No effect '%s' in scene", name.c_str());
    return OPERATOR_CANCELLED;
  }

  bke::compositor::remove_effect(*scene, *effect);

  Main *bmain = CTX_data_main(C);
  DEG_relations_tag_update(bmain);
  DEG_id_tag_update(&scene->id, ID_RECALC_COMPOSITOR);
  WM_event_add_notifier(C, NC_SCENE | ND_COMPO_RESULT, scene);

  return OPERATOR_FINISHED;
}

static wmOperatorStatus remove_compositor_effect_invoke(bContext *C,
                                                        wmOperator *op,
                                                        const wmEvent *event)
{
  wmOperatorStatus status = compositor_effect_invoke_properties_with_hover(C, op, event);
  if (!(status & OPERATOR_CANCELLED)) {
    return remove_compositor_effect_exec(C, op);
  }
  return status;
}

static void SCENE_OT_remove_compositor_effect(wmOperatorType *ot)
{
  PropertyRNA *prop;

  ot->name = "Remove Scene Effect";
  ot->idname = "SCENE_OT_remove_compositor_effect";
  ot->description = "Remove a scene effect from the scene";

  ot->invoke = remove_compositor_effect_invoke;
  ot->exec = remove_compositor_effect_exec;

  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;

  prop = BLR_def_string(
      ot->srna, "name", "Name", MAX_NAME, "Name", "Name of the effect to remove");
  BLR_def_property_flag(prop, PROP_HIDDEN);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Duplicate Effect Operator
 * \{ */

static wmOperatorStatus duplicate_compositor_effect_exec(bContext *C, wmOperator *op)
{
  Scene *scene = CTX_data_scene(C);
  if (scene->compositor_effects.is_empty()) {
    BLK_report(op->reports, RPT_ERROR, "No effect to duplicate");
    return OPERATOR_CANCELLED;
  }

  std::string name = BLR_string_get(op->ptr, "name");
  SceneCompositorEffect *effect = name.empty() ? bke::compositor::get_active_effect(*scene) :
                                                 bke::compositor::get_effect(*scene, name);
  if (!effect) {
    if (name.empty()) {
      BLK_reportf(op->reports, RPT_ERROR, "No active effect in scene");
    }
    else {
      BLK_reportf(op->reports, RPT_ERROR, "No effect '%s' in scene", name.c_str());
    }
    return OPERATOR_CANCELLED;
  }

  bke::compositor::duplicate_effect(*scene, *effect);

  Main *bmain = CTX_data_main(C);
  DEG_relations_tag_update(bmain);
  DEG_id_tag_update(&scene->id, ID_RECALC_COMPOSITOR);
  WM_event_add_notifier(C, NC_SCENE | ND_COMPO_RESULT, scene);

  return OPERATOR_FINISHED;
}

static wmOperatorStatus duplicate_compositor_effect_invoke(bContext *C,
                                                           wmOperator *op,
                                                           const wmEvent *event)
{
  wmOperatorStatus status = compositor_effect_invoke_properties_with_hover(C, op, event);
  if (!(status & OPERATOR_CANCELLED)) {
    return duplicate_compositor_effect_exec(C, op);
  }
  return status;
}

static void SCENE_OT_duplicate_compositor_effect(wmOperatorType *ot)
{
  ot->name = "Duplicate Scene Effect";
  ot->idname = "SCENE_OT_duplicate_compositor_effect";
  ot->description = "Duplicate the active or the given scene effect";

  ot->invoke = duplicate_compositor_effect_invoke;
  ot->exec = duplicate_compositor_effect_exec;

  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;

  ot->prop = BLR_def_string(
      ot->srna,
      "name",
      nullptr,
      MAX_NAME,
      "Name",
      "Name of the effect to duplicate. If empty duplicate the active effect");
  BLR_def_property_flag(ot->prop, PROP_HIDDEN);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Move Effect to Index Operator
 * \{ */

static wmOperatorStatus move_compositor_effect_to_index_exec(bContext *C, wmOperator *op)
{
  Scene *scene = CTX_data_scene(C);
  const std::string name = BLR_string_get(op->ptr, "name");
  SceneCompositorEffect *effect = bke::compositor::get_effect(*scene, name);
  if (!effect) {
    BLK_reportf(op->reports, RPT_ERROR, "No effect '%s' in scene", name.c_str());
    return OPERATOR_CANCELLED;
  }

  const int current_index = BLD_findindex(&scene->compositor_effects, effect);
  const int new_index = BLR_int_get(op->ptr, "index");
  const bool successful = BLD_listbase_move_index(
      &scene->compositor_effects, current_index, new_index);
  if (!successful) {
    BLK_report(op->reports, RPT_ERROR, "Index is out of range");
    return OPERATOR_CANCELLED;
  }

  DEG_id_tag_update(&scene->id, ID_RECALC_COMPOSITOR);
  WM_event_add_notifier(C, NC_SCENE | ND_COMPO_RESULT, scene);

  return OPERATOR_FINISHED;
}

static wmOperatorStatus move_compositor_effect_to_index_invoke(bContext *C,
                                                               wmOperator *op,
                                                               const wmEvent * /*event*/)
{
  return move_compositor_effect_to_index_exec(C, op);
}

static void SCENE_OT_move_compositor_effect_to_index(wmOperatorType *ot)
{
  ot->name = "Move Active Scene Effect to Index";
  ot->description =
      "Change the scene effect's index in the stack so it evaluates after the set number of "
      "others";
  ot->idname = "SCENE_OT_move_compositor_effect_to_index";

  ot->invoke = move_compositor_effect_to_index_invoke;
  ot->exec = move_compositor_effect_to_index_exec;

  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO | OPTYPE_INTERNAL;

  PropertyRNA *prop;
  prop = BLR_def_string(ot->srna, "name", nullptr, MAX_NAME, "Name", "Name of the effect to edit");
  BLR_def_property_flag(prop, PROP_HIDDEN);
  BLR_def_int(
      ot->srna, "index", 0, 0, INT_MAX, "Index", "The index to move the effect to", 0, INT_MAX);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Set Active Effect Operator
 * \{ */

static wmOperatorStatus set_active_compositor_effect_exec(bContext *C, wmOperator *op)
{
  Scene *scene = CTX_data_scene(C);
  const std::string name = BLR_string_get(op->ptr, "name");
  SceneCompositorEffect *effect = bke::compositor::get_effect(*scene, name);
  if (!effect) {
    BLK_reportf(op->reports, RPT_ERROR, "No effect '%s' in scene", name.c_str());
    return OPERATOR_CANCELLED;
  }
  bke::compositor::set_active_effect(*scene, *effect);

  DEG_id_tag_update(&scene->id, ID_RECALC_COMPOSITOR);
  WM_event_add_notifier(C, NC_SCENE | ND_COMPO_RESULT, scene);

  return OPERATOR_FINISHED;
}

static wmOperatorStatus set_active_compositor_effect_invoke(bContext *C,
                                                            wmOperator *op,
                                                            const wmEvent *event)
{
  wmOperatorStatus status = compositor_effect_invoke_properties_with_hover(C, op, event);
  if (!(status & OPERATOR_CANCELLED)) {
    return set_active_compositor_effect_exec(C, op);
  }
  return status;
}

static void SCENE_OT_set_active_compositor_effect(wmOperatorType *ot)
{
  ot->name = "Set Active Scene Effect";
  ot->description = "Set the given scene effect as the active one";
  ot->idname = "SCENE_OT_set_active_compositor_effect";

  ot->invoke = set_active_compositor_effect_invoke;
  ot->exec = set_active_compositor_effect_exec;

  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO | OPTYPE_INTERNAL;

  ot->prop = BLR_def_string(
      ot->srna, "name", nullptr, MAX_NAME, "Name", "Name of the strip effect to edit");
  BLR_def_property_flag(ot->prop, PROP_HIDDEN);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name New Compositor Effect Node Group Operator
 * \{ */

static wmOperatorStatus new_compositor_effect_node_group_exec(bContext *C, wmOperator * /*op*/)
{
  Main *bmain = CTX_data_main(C);
  bNodeTree *node_group = bke::node_tree_add_tree(bmain, "Scene Compositor", "CompositorNodeTree");
  nodes::node_tree_composit_default_init(C, node_group);

  if (!node_group->compositor_node_asset_traits) {
    node_group->compositor_node_asset_traits = MEM_new<CompositorNodeAssetTraits>(__func__);
  }
  node_group->compositor_node_asset_traits->flag |= COMPOSIT_NODE_ASSET_SCENE_EFFECT;
  bke::node_update_asset_metadata(*node_group);

  Scene *scene = CTX_data_scene(C);

  SceneCompositorEffect *effect = nullptr;
  if (PointerRNA ctx_ptr = CTX_data_pointer_get_type(C, "effect", BLR_SceneCompositorEffect)) {
    effect = static_cast<SceneCompositorEffect *>(ctx_ptr.data);
  }
  else {
    effect = bke::compositor::get_active_effect(*scene);
  }
  if (!effect) {
    effect = &bke::compositor::new_effect(*scene, "Scene Effect");
  }

  if (effect->node_group) {
    id_us_min(&effect->node_group->id);
  }
  effect->node_group = node_group;

  DEG_relations_tag_update(bmain);
  DEG_id_tag_update(&scene->id, ID_RECALC_COMPOSITOR);
  WM_event_add_notifier(C, NC_SCENE | ND_COMPO_RESULT, scene);

  return OPERATOR_FINISHED;
}

static void SCENE_OT_new_compositor_effect_node_group(wmOperatorType *ot)
{
  ot->name = "New Scene Effect Node Group";
  ot->idname = "SCENE_OT_new_compositor_effect_node_group";
  ot->description = "Create a new compositor node group and assign it to the scene effect";

  ot->exec = new_compositor_effect_node_group_exec;

  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Duplicate Compositor Effect Node Group Operator
 * \{ */

static wmOperatorStatus duplicate_compositor_effect_node_group_exec(bContext *C, wmOperator *op)
{
  Scene *scene = CTX_data_scene(C);
  SceneCompositorEffect *effect = nullptr;
  if (PointerRNA ctx_ptr = CTX_data_pointer_get_type(C, "effect", BLR_SceneCompositorEffect)) {
    effect = static_cast<SceneCompositorEffect *>(ctx_ptr.data);
  }
  else {
    effect = bke::compositor::get_active_effect(*scene);
  }
  if (!effect) {
    BLK_report(op->reports, RPT_ERROR, "No active effect to duplicate");
    return OPERATOR_CANCELLED;
  }

  bNodeTree *original_node_group = effect->node_group;
  if (!original_node_group || ID_MISSING(original_node_group)) {
    BLK_report(op->reports, RPT_ERROR, "No node group to duplicate");
    return OPERATOR_CANCELLED;
  }

  Main *main = CTX_data_main(C);
  bNodeTree *node_tree = id_cast<bNodeTree *>(
      BLK_id_copy_ex(main, &original_node_group->id, nullptr, LIB_ID_COPY_ACTIONS));

  effect->flags |= SceneCompositorEffectFlags::ShowNodeGroupSelector;

  effect->node_group = node_tree;
  id_us_min(&original_node_group->id);

  Main *bmain = CTX_data_main(C);
  DEG_relations_tag_update(bmain);
  DEG_id_tag_update(&scene->id, ID_RECALC_COMPOSITOR);
  WM_event_add_notifier(C, NC_SCENE | ND_COMPO_RESULT, scene);

  return OPERATOR_FINISHED;
}

static void SCENE_OT_duplicate_compositor_effect_node_group(wmOperatorType *ot)
{
  ot->name = "Duplicate Scene Effect Node Group";
  ot->idname = "SCENE_OT_duplicate_compositor_effect_node_group";
  ot->description =
      "Duplicate the scene effect node group and assign the new node group to the effect";

  ot->exec = duplicate_compositor_effect_node_group_exec;

  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Add Compositor Effect Node Group Asset Operator
 * \{ */

static bNodeTree *get_asset_or_local_node_group(const bContext &C,
                                                PointerRNA &ptr,
                                                ReportList *reports)
{
  Main &bmain = *CTX_data_main(&C);
  if (bNodeTree *group = reinterpret_cast<bNodeTree *>(
          WM_operator_properties_id_lookup_from_name_or_session_uid(&bmain, &ptr, ID_NT)))
  {
    return group;
  }

  (void)C;
  (void)ptr;
  (void)reports;
  (void)bmain;
  return nullptr;
}

static bNodeTree *get_node_group(const bContext &C,
                                 PointerRNA &properties_ptr,
                                 ReportList *reports)
{
  bNodeTree *node_group = get_asset_or_local_node_group(C, properties_ptr, reports);
  if (!node_group || ID_MISSING(node_group)) {
    BLK_report(reports, RPT_ERROR, "Missing node group for asset");
    return nullptr;
  }
  if (node_group->type != NTREE_COMPOSIT) {
    if (reports) {
      BLK_report(reports, RPT_ERROR, "Asset is not a compositor node group");
    }
    return nullptr;
  }
  return node_group;
}

static wmOperatorStatus add_compositor_effect_node_group_asset_exec(bContext *C, wmOperator *op)
{
  Scene *scene = CTX_data_scene(C);
  bNodeTree *node_group = get_node_group(*C, *op->ptr, op->reports);
  if (!node_group) {
    return OPERATOR_CANCELLED;
  }

  SceneCompositorEffect &effect = bke::compositor::new_effect(*scene,
                                                              DATA_(node_group->id.name + 2));
  effect.node_group = node_group;
  id_us_plus(&node_group->id);
  effect.flags &= ~SceneCompositorEffectFlags::ShowNodeGroupSelector;

  Main &main = *CTX_data_main(C);
  bke::compositor::update_effect_node_group_interface(main, *scene, effect);

  Main *bmain = CTX_data_main(C);
  DEG_relations_tag_update(bmain);
  DEG_id_tag_update(&scene->id, ID_RECALC_COMPOSITOR);
  WM_event_add_notifier(C, NC_SCENE | ND_COMPO_RESULT, scene);

  return OPERATOR_FINISHED;
}

static std::string add_compositor_effect_node_group_asset_get_description(
    bContext * /*C*/, wmOperatorType * /*ot*/, PointerRNA * /*properties_ptr*/)
{
  return "";
}

static void SCENE_OT_add_compositor_effect_node_group_asset(wmOperatorType *ot)
{
  ot->name = "Add Scene Effect Node Group Asset";
  ot->description = "Add a scene effect with a node group asset";
  ot->idname = "SCENE_OT_add_compositor_effect_node_group_asset";

  ot->exec = add_compositor_effect_node_group_asset_exec;
  ot->get_description = add_compositor_effect_node_group_asset_get_description;

  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;

  WM_operator_properties_id_lookup(ot, false);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Root Asset Catalogs Menu
 * \{ */

static void compositor_asset_menu_draw(const bContext * /*C*/, Menu * /*menu*/) {}

static MenuType compositor_asset_menu(const char *idname)
{
  MenuType type{};
  STRNCPY_UTF8(type.idname, idname);
  type.draw = compositor_asset_menu_draw;
  return type;
}

static MenuType SCENE_MT_add_compositor_effect_root_catalogs()
{
  return compositor_asset_menu("SCENE_MT_add_compositor_effect_root_catalogs");
}

static MenuType SCENE_MT_add_compositor_effect_catalog_assets()
{
  return compositor_asset_menu("SCENE_MT_add_compositor_effect_catalog_assets");
}

static MenuType SCENE_MT_add_compositor_effect_unassigned_assets()
{
  return compositor_asset_menu("SCENE_MT_add_compositor_effect_unassigned_assets");
}

/* -------------------------------------------------------------------- */
/** \name Operator Registration
 * \{ */

void ED_operatortypes_scene_compositor()
{
  WM_operatortype_append(SCENE_OT_add_compositor_effect);
  WM_operatortype_append(SCENE_OT_remove_compositor_effect);
  WM_operatortype_append(SCENE_OT_duplicate_compositor_effect);
  WM_operatortype_append(SCENE_OT_move_compositor_effect_to_index);
  WM_operatortype_append(SCENE_OT_set_active_compositor_effect);
  WM_operatortype_append(SCENE_OT_new_compositor_effect_node_group);
  WM_operatortype_append(SCENE_OT_duplicate_compositor_effect_node_group);
  WM_operatortype_append(SCENE_OT_add_compositor_effect_node_group_asset);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Menu Registration
 * \{ */

void ED_menutypes_scene_compositor()
{
  WM_menutype_add(MEM_new<MenuType>(__func__, SCENE_MT_add_compositor_effect_root_catalogs()));
  WM_menutype_add(MEM_new<MenuType>(__func__, SCENE_MT_add_compositor_effect_catalog_assets()));
  WM_menutype_add(MEM_new<MenuType>(__func__, SCENE_MT_add_compositor_effect_unassigned_assets()));
}

/** \} */

}  // namespace blinder
