/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include "BLD_layer_types.h"

#include "ED_object.hh"
#include "ED_render.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "BLR_define.hh"

#include "rna_internal.hh"

#ifdef BLR_RUNTIME

#  ifdef WITH_PYTHON
#    include "BPY_extern.hh"
#  endif

#  include "BLD_collection_types.h"
#  include "BLD_object_types.h"

#  include "BLR_access.hh"

#  include "BLK_context.hh"
#  include "BLK_global.hh"
#  include "BLK_idprop.hh"
#  include "BLK_layer.hh"
#  include "BLK_main.hh"
#  include "BLK_mesh.hh"
#  include "BLK_node.hh"
#  include "BLK_node_tree_update.hh"
#  include "BLK_scene.hh"

#  include "NOD_composite.hh"

#  include "BLI_listbase.hh"
#  include "BLI_string.hh"

#  include "DEG_depsgraph_build.hh"
#  include "DEG_depsgraph_query.hh"

#  include "RE_engine.h"

/***********************************/

namespace blinder {

static PointerRNA rna_ViewLayer_active_layer_collection_get(PointerRNA *ptr)
{
  const Scene *scene = id_cast<const Scene *>(ptr->owner_id);
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BLK_view_layer_synced_ensure(*G_MAIN, scene, view_layer);
  LayerCollection *lc = BLK_view_layer_active_collection_get(view_layer);
  return BLR_pointer_create_with_parent(*ptr, BLR_LayerCollection, lc);
}

static void rna_ViewLayer_active_layer_collection_set(PointerRNA *ptr,
                                                      PointerRNA value,
                                                      ReportList * /*reports*/)
{
  const Scene *scene = id_cast<const Scene *>(ptr->owner_id);
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  LayerCollection *lc = static_cast<LayerCollection *>(value.data);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BLK_view_layer_synced_ensure(*G_MAIN, scene, view_layer);
  const int index = BLK_layer_collection_findindex(view_layer, lc);
  if (index != -1) {
    BLK_layer_collection_activate(view_layer, lc);
  }
}

static PointerRNA rna_LayerObjects_active_object_get(PointerRNA *ptr)
{
  const Scene *scene = id_cast<Scene *>(ptr->owner_id);
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BLK_view_layer_synced_ensure(*G_MAIN, scene, view_layer);
  return BLR_id_pointer_create(
      reinterpret_cast<ID *>(BLK_view_layer_active_object_get(view_layer)));
}

static void rna_LayerObjects_active_object_set(PointerRNA *ptr,
                                               PointerRNA value,
                                               ReportList *reports)
{
  const Scene *scene = id_cast<Scene *>(ptr->owner_id);
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  if (value) {
    Object *ob = static_cast<Object *>(value.data);
    /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
     * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
    BLK_view_layer_synced_ensure(*G_MAIN, scene, view_layer);
    Base *basact_test = BLK_view_layer_base_find(view_layer, ob);
    if (basact_test != nullptr) {
      view_layer->basact = basact_test;
    }
    else {
      BLK_reportf(reports,
                  RPT_ERROR,
                  "ViewLayer '%s' does not contain object '%s'",
                  view_layer->name,
                  ob->id.name + 2);
    }
  }
  else {
    view_layer->basact = nullptr;
  }
}

size_t rna_ViewLayer_path_buffer_get(const ViewLayer *view_layer,
                                     char *r_rna_path,
                                     const size_t r_rna_path_maxncpy)
{
  char name_esc[sizeof(view_layer->name) * 2];
  BLI_str_escape(name_esc, view_layer->name, sizeof(name_esc));

  return BLI_snprintf_rlen(r_rna_path, r_rna_path_maxncpy, "view_layers[\"%s\"]", name_esc);
}

static std::optional<std::string> rna_ViewLayer_path(const PointerRNA *ptr)
{
  const ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  char rna_path[sizeof(view_layer->name) * 3];
  rna_ViewLayer_path_buffer_get(view_layer, rna_path, sizeof(rna_path));
  return rna_path;
}

static IDProperty **rna_ViewLayer_idprops(PointerRNA *ptr)
{
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  return &view_layer->id_properties;
}

static IDProperty **rna_ViewLayer_system_idprops(PointerRNA *ptr)
{
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  return &view_layer->system_properties;
}

static bool rna_LayerCollection_visible_get(LayerCollection *layer_collection, bContext *C)
{
  View3D *v3d = CTX_wm_view3d(C);

  if ((v3d == nullptr) || ((v3d->flag & V3D_LOCAL_COLLECTIONS) == 0)) {
    return (layer_collection->runtime_flag & LAYER_COLLECTION_VISIBLE_VIEW_LAYER) != 0;
  }

  if (v3d->local_collections_uid & layer_collection->local_collections_bits) {
    return (layer_collection->runtime_flag & LAYER_COLLECTION_HIDE_VIEWPORT) == 0;
  }

  return false;
}

static void rna_ViewLayer_update_render_passes(ID *id, Main *bmain)
{
  Scene *scene = id_cast<Scene *>(id);
  BLK_ntree_update_tag_id_changed(bmain, &scene->id);
  BLK_ntree_update(*bmain);

  RenderEngineType *engine_type = RE_engines_find(scene->r.engine);
  if (engine_type && engine_type->update_render_passes) {
    RenderEngine *engine = RE_engine_create(engine_type);
    if (engine) {
      for (ViewLayer &view_layer : scene->view_layers) {
        BLK_view_layer_verify_aov(engine, scene, &view_layer);
      }
    }
    RE_engine_free(engine);
    engine = nullptr;
  }
}

static PointerRNA rna_ViewLayer_objects_get(CollectionPropertyIterator *iter)
{
  ListBaseIterator *internal = &iter->internal.listbase;

  /* we are actually iterating a ObjectBase list */
  Base *base = reinterpret_cast<Base *>(internal->link);
  return BLR_id_pointer_create(reinterpret_cast<ID *>(base->object));
}

static bool rna_ViewLayer_objects_selected_skip(CollectionPropertyIterator *iter, void * /*data*/)
{
  ListBaseIterator *internal = &iter->internal.listbase;
  Base *base = reinterpret_cast<Base *>(internal->link);

  if ((base->flag & BASE_SELECTED) != 0) {
    return false;
  }

  return true;
};

static PointerRNA rna_ViewLayer_depsgraph_get(PointerRNA *ptr)
{
  ID *id = ptr->owner_id;
  if (GS(id->name) == ID_SCE) {
    Scene *scene = id_cast<Scene *>(id);
    ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
    Depsgraph *depsgraph = BLK_scene_get_depsgraph(scene, view_layer);
    return BLR_pointer_create_with_parent(*ptr, BLR_Depsgraph, depsgraph);
  }
  return {};
}

static void rna_ViewLayer_remove_aov(ViewLayer *view_layer, ReportList *reports, ViewLayerAOV *aov)
{
  if (BLI_findindex(&view_layer->aovs, aov) == -1) {
    BLK_reportf(reports, RPT_ERROR, "AOV not found in view-layer '%s'", view_layer->name);
    return;
  }
  BLK_view_layer_remove_aov(view_layer, aov);
}

static void rna_LayerObjects_selected_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  ViewLayer *view_layer = static_cast<ViewLayer *>(ptr->data);
  rna_iterator_listbase_begin(
      iter, ptr, BLK_view_layer_object_bases_get(view_layer), rna_ViewLayer_objects_selected_skip);
}

static void rna_ViewLayer_update_tagged(ID *id_ptr,
                                        ViewLayer *view_layer,
                                        Main *bmain,
                                        ReportList *reports)
{
  Scene *scene = id_cast<Scene *>(id_ptr);
  Depsgraph *depsgraph = BLK_scene_ensure_depsgraph(bmain, scene, view_layer);

  if (DEG_is_evaluating(depsgraph)) {
    BLK_report(reports, RPT_ERROR, "Dependency graph update requested during evaluation");
    return;
  }

#  ifdef WITH_PYTHON
  /* Allow drivers to be evaluated */
  BLPy_BEGIN_ALLOW_THREADS;
#  endif

  /* NOTE: This is similar to CTX_data_depsgraph_pointer(). Ideally such access would be
   * de-duplicated across all possible cases, but for now this is safest and easiest way to go.
   *
   * The reason for this is that it's possible to have Python operator which asks view layer to
   * be updated. After re-do of such operator view layer's dependency graph will not be marked
   * as active. */
  DEG_make_active(depsgraph);
  BLK_scene_graph_update_tagged(depsgraph, bmain);

#  ifdef WITH_PYTHON
  BLPy_END_ALLOW_THREADS;
#  endif
}

static void rna_ObjectBase_select_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Base *base = static_cast<Base *>(ptr->data);
  short mode = (base->flag & BASE_SELECTED) ? ed::object::BA_SELECT : ed::object::BA_DESELECT;
  ed::object::base_select(base, ed::object::eObjectSelect_Mode(mode));
}

static void rna_ObjectBase_hide_viewport_update(bContext *C, PointerRNA * /*ptr*/)
{
  Scene *scene = CTX_data_scene(C);
  ViewLayer *view_layer = CTX_data_view_layer(C);
  BLK_view_layer_need_resync_tag(view_layer);
  DEG_id_tag_update(&scene->id, ID_RECALC_BASE_FLAGS);
  WM_event_add_notifier(C, NC_SCENE | ND_OB_SELECT, scene);
}

static void rna_LayerCollection_name_get(PointerRNA *ptr, char *value)
{
  ID *id = id_cast<ID *>((static_cast<LayerCollection *>(ptr->data))->collection);
  strcpy(value, id->name + 2);
}

int rna_LayerCollection_name_length(PointerRNA *ptr)
{
  ID *id = id_cast<ID *>((static_cast<LayerCollection *>(ptr->data))->collection);
  return strlen(id->name + 2);
}

static void rna_LayerCollection_flag_set(PointerRNA *ptr,
                                         const bool value,
                                         const eLayerCollection_Flag flag)
{
  LayerCollection *layer_collection = static_cast<LayerCollection *>(ptr->data);
  Collection *collection = layer_collection->collection;

  if (collection->flag & COLLECTION_IS_MASTER) {
    return;
  }

  if (value) {
    layer_collection->flag |= flag;
  }
  else {
    layer_collection->flag &= ~flag;
  }
}

static void rna_LayerCollection_exclude_set(PointerRNA *ptr, bool value)
{
  rna_LayerCollection_flag_set(ptr, value, LAYER_COLLECTION_EXCLUDE);
}

static void rna_LayerCollection_holdout_set(PointerRNA *ptr, bool value)
{
  rna_LayerCollection_flag_set(ptr, value, LAYER_COLLECTION_HOLDOUT);
}

static void rna_LayerCollection_indirect_only_set(PointerRNA *ptr, bool value)
{
  rna_LayerCollection_flag_set(ptr, value, LAYER_COLLECTION_INDIRECT_ONLY);
}

static void rna_LayerCollection_hide_viewport_set(PointerRNA *ptr, bool value)
{
  rna_LayerCollection_flag_set(ptr, value, LAYER_COLLECTION_HIDE);
}

static void rna_LayerCollection_exclude_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  ViewLayer *view_layer = BLK_view_layer_find_from_collection(scene, lc);

  /* Set/Unset it recursively to match the behavior of excluding via the menu or shortcuts. */
  const bool exclude = (lc->flag & LAYER_COLLECTION_EXCLUDE) != 0;
  BLK_layer_collection_set_flag(lc, LAYER_COLLECTION_EXCLUDE, exclude);

  BLK_view_layer_need_resync_tag(view_layer);

  DEG_id_tag_update(&scene->id, ID_RECALC_BASE_FLAGS);
  if (!exclude) {
    /* We need to update animation of objects added back to the scene through enabling this view
     * layer. */
    FOREACH_OBJECT_BEGIN (bmain, scene, view_layer, ob) {
      DEG_id_tag_update(&ob->id, ID_RECALC_ANIMATION);
    }
    FOREACH_OBJECT_END;
  }

  DEG_relations_tag_update(bmain);
  WM_main_add_notifier(NC_SCENE | ND_LAYER_CONTENT, nullptr);
  if (exclude) {
    ed::object::base_active_refresh(bmain, scene, view_layer);
  }
}

static void rna_LayerCollection_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  ViewLayer *view_layer = BLK_view_layer_find_from_collection(scene, lc);

  BLK_view_layer_need_resync_tag(view_layer);

  DEG_id_tag_update(&scene->id, ID_RECALC_BASE_FLAGS);

  WM_main_add_notifier(NC_SCENE | ND_LAYER_CONTENT, nullptr);
  WM_main_add_notifier(NC_IMAGE | ND_LAYER_CONTENT, nullptr);
}

static bool rna_LayerCollection_has_objects(LayerCollection *lc)
{
  return (lc->runtime_flag & LAYER_COLLECTION_HAS_OBJECTS) != 0;
}

static bool rna_LayerCollection_has_selected_objects(LayerCollection *lc,
                                                     Main *bmain,
                                                     ViewLayer *view_layer)
{
  for (Scene &scene : bmain->scenes) {
    for (ViewLayer &scene_view_layer : scene.view_layers) {
      if (&scene_view_layer == view_layer) {
        return BLK_layer_collection_has_selected_objects(*bmain, &scene, view_layer, lc);
      }
    }
  }
  return false;
}

void rna_LayerCollection_children_begin(CollectionPropertyIterator *iter, PointerRNA *ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  ViewLayer *view_layer = BLK_view_layer_find_from_collection(scene, lc);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BLK_view_layer_synced_ensure(*G_MAIN, scene, view_layer);

  rna_iterator_listbase_begin(iter, ptr, &lc->layer_collections, nullptr);
}

static bool rna_LayerCollection_children_lookupint(PointerRNA *ptr, int key, PointerRNA *r_ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  /* TODO: replace by using RNA ancestors. */
  ViewLayer *view_layer = BLK_view_layer_find_from_collection(scene, lc);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BLK_view_layer_synced_ensure(*G_MAIN, scene, view_layer);

  LayerCollection *child = static_cast<LayerCollection *>(
      BLI_findlink(&lc->layer_collections, key));
  if (!child) {
    return false;
  }
  rna_pointer_create_with_ancestors(*ptr, BLR_LayerCollection, child, *r_ptr);
  return true;
}

static bool rna_LayerCollection_children_lookupstring(PointerRNA *ptr,
                                                      const char *key,
                                                      PointerRNA *r_ptr)
{
  Scene *scene = id_cast<Scene *>(ptr->owner_id);
  LayerCollection *lc = static_cast<LayerCollection *>(ptr->data);
  /* TODO: replace by using RNA ancestors. */
  ViewLayer *view_layer = BLK_view_layer_find_from_collection(scene, lc);
  /* FIXME Using G_MAIN is very weak here, and may cause random issues when handling data not in
   * the G_MAIN, though in practice this is _probably_ not a very likely issue for now. */
  BLK_view_layer_synced_ensure(*G_MAIN, scene, view_layer);

  for (LayerCollection &child : lc->layer_collections) {
    if (STREQ(child.collection->id.name + 2, key)) {
      rna_pointer_create_with_ancestors(*ptr, BLR_LayerCollection, &child, *r_ptr);
      return true;
    }
  }
  return false;
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_layer_collection(BlenderRNA *brna)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "LayerCollection", nullptr);
  BLR_def_struct_ui_text(srna, "Layer Collection", "Layer collection");
  BLR_def_struct_ui_icon(srna, ICON_OUTLINER_COLLECTION);

  prop = BLR_def_property(srna, "collection", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  BLR_def_property_struct_type(prop, "Collection");
  BLR_def_property_ui_text(prop, "Collection", "Collection this layer collection is wrapping");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "collection->id.name");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE | PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "Name", "Name of this layer collection (same as its collection one)");
  BLR_def_property_string_funcs(
      prop, "rna_LayerCollection_name_get", "rna_LayerCollection_name_length", nullptr);
  BLR_def_struct_name_property(srna, prop);

  prop = BLR_def_property(srna, "children", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "layer_collections", nullptr);
  BLR_def_property_struct_type(prop, "LayerCollection");
  BLR_def_property_ui_text(prop, "Children", "Layer collection children");
  BLR_def_property_collection_funcs(prop,
                                    "rna_LayerCollection_children_begin",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    "rna_LayerCollection_children_lookupint",
                                    "rna_LayerCollection_children_lookupstring",
                                    nullptr);

  /* Restriction flags. */
  prop = BLR_def_property(srna, "exclude", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LAYER_COLLECTION_EXCLUDE);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_LayerCollection_exclude_set");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Exclude from View Layer", "Exclude from view layer");
  BLR_def_property_ui_icon(prop, ICON_CHECKBOX_HLT, -1);
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER, "rna_LayerCollection_exclude_update");

  prop = BLR_def_property(srna, "holdout", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LAYER_COLLECTION_HOLDOUT);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_LayerCollection_holdout_set");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_icon(prop, ICON_HOLDOUT_OFF, 1);
  BLR_def_property_ui_text(prop, "Holdout", "Mask out objects in collection from view layer");
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER, "rna_LayerCollection_update");

  prop = BLR_def_property(srna, "indirect_only", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LAYER_COLLECTION_INDIRECT_ONLY);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_LayerCollection_indirect_only_set");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_icon(prop, ICON_INDIRECT_ONLY_OFF, 1);
  BLR_def_property_ui_text(
      prop,
      "Indirect Only",
      "Objects in collection only contribute indirectly (through shadows and reflections) "
      "in the view layer");
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER, "rna_LayerCollection_update");

  prop = BLR_def_property(srna, "hide_viewport", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", LAYER_COLLECTION_HIDE);
  BLR_def_property_boolean_funcs(prop, nullptr, "rna_LayerCollection_hide_viewport_set");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_icon(prop, ICON_HIDE_OFF, -1);
  BLR_def_property_ui_text(prop, "Hide in Viewport", "Temporarily hide in viewport");
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER_CONTENT, "rna_LayerCollection_update");

  func = BLR_def_function(srna, "visible_get", "rna_LayerCollection_visible_get");
  BLR_def_function_ui_description(func,
                                  "Whether this collection is visible, take into account the "
                                  "collection parent and the viewport");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT);
  BLR_def_function_return(func, BLR_def_boolean(func, "result", false, "", ""));

  /* Run-time flags. */
  prop = BLR_def_property(srna, "is_visible", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "runtime_flag", LAYER_COLLECTION_VISIBLE_VIEW_LAYER);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop,
                           "Visible",
                           "Whether this collection is visible for the view layer, take into "
                           "account the collection parent");

  func = BLR_def_function(srna, "has_objects", "rna_LayerCollection_has_objects");
  BLR_def_function_ui_description(func, "");
  BLR_def_function_return(func, BLR_def_boolean(func, "result", false, "", ""));

  func = BLR_def_function(
      srna, "has_selected_objects", "rna_LayerCollection_has_selected_objects");
  BLR_def_function_flag(func, FUNC_USE_MAIN);
  BLR_def_function_ui_description(func, "");
  prop = BLR_def_pointer(
      func, "view_layer", "ViewLayer", "", "View layer the layer collection belongs to");
  BLR_def_parameter_flags(prop, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_function_return(func, BLR_def_boolean(func, "result", false, "", ""));
}

static void rna_def_layer_objects(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  PropertyRNA *prop;

  BLR_def_property_srna(cprop, "LayerObjects");
  srna = BLR_def_struct(brna, "LayerObjects", nullptr);
  BLR_def_struct_sdna(srna, "ViewLayer");
  BLR_def_struct_ui_text(srna, "Layer Objects", "Collections of objects");

  prop = BLR_def_property(srna, "active", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "Object");
  BLR_def_property_pointer_funcs(prop,
                                 "rna_LayerObjects_active_object_get",
                                 "rna_LayerObjects_active_object_set",
                                 nullptr,
                                 nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_NEVER_UNLINK);
  BLR_def_property_ui_text(prop, "Active Object", "Active object for this layer");
  /* Could call: `ed::object::base_activate(C, view_layer->basact);`
   * but would be a bad level call and it seems the notifier is enough */
  BLR_def_property_update(prop, NC_SCENE | ND_OB_ACTIVE, nullptr);

  prop = BLR_def_property(srna, "selected", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "object_bases", nullptr);
  BLR_def_property_struct_type(prop, "Object");
  BLR_def_property_collection_funcs(prop,
                                    "rna_LayerObjects_selected_begin",
                                    "rna_iterator_listbase_next",
                                    "rna_iterator_listbase_end",
                                    "rna_ViewLayer_objects_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_def_property_ui_text(prop, "Selected Objects", "All the selected objects of this layer");
}

static void rna_def_object_base(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ObjectBase", nullptr);
  BLR_def_struct_sdna(srna, "Base");
  BLR_def_struct_ui_text(
      srna,
      "Object Base",
      "An object instance in a View Layer (currently never exposed in Python API)");
  BLR_def_struct_ui_icon(srna, ICON_OBJECT_DATA);

  prop = BLR_def_property(srna, "object", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "object");
  BLR_def_property_ui_text(prop, "Object", "Object this base links to");

  prop = BLR_def_property(srna, "select", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", BASE_SELECTED);
  BLR_def_property_ui_text(prop, "Select", "Object base selection state");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_ObjectBase_select_update");

  prop = BLR_def_property(srna, "hide_viewport", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", BASE_HIDDEN);
  BLR_def_property_flag(prop, PROP_LIB_EXCEPTION);
  BLR_def_property_flag(prop, PROP_NO_DEG_UPDATE); /* The update callback does tagging. */
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_icon(prop, ICON_HIDE_OFF, -1);
  BLR_def_property_ui_text(prop, "Hide in Viewport", "Temporarily hide in viewport");
  BLR_def_property_flag(prop, PROP_CONTEXT_UPDATE);
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_ObjectBase_hide_viewport_update");
}

void BLR_def_view_layer(BlenderRNA *brna)
{
  FunctionRNA *func;
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "ViewLayer", nullptr);
  BLR_def_struct_ui_text(srna, "View Layer", "View layer");
  BLR_def_struct_ui_icon(srna, ICON_RENDER_RESULT);
  BLR_def_struct_path_func(srna, "rna_ViewLayer_path");
  BLR_def_struct_idprops_func(srna, "rna_ViewLayer_idprops");
  BLR_def_struct_system_idprops_func(srna, "rna_ViewLayer_system_idprops");

  rna_def_view_layer_common(brna, srna, true);

  func = BLR_def_function(srna, "update_render_passes", "rna_ViewLayer_update_render_passes");
  BLR_def_function_ui_description(func,
                                  "Requery the enabled render passes from the render engine");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_MAIN | FUNC_NO_SELF);

  prop = BLR_def_property(srna, "layer_collection", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "LayerCollection");
  BLR_def_property_pointer_sdna(prop, nullptr, "layer_collections.first_");
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_ui_text(
      prop,
      "Layer Collection",
      "Root of collections hierarchy of this view layer, "
      "its 'collection' pointer property is the same as the scene's master collection");

  prop = BLR_def_property(srna, "active_layer_collection", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "LayerCollection");
  BLR_def_property_pointer_funcs(prop,
                                 "rna_ViewLayer_active_layer_collection_get",
                                 "rna_ViewLayer_active_layer_collection_set",
                                 nullptr,
                                 nullptr);
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_NEVER_NULL);
  BLR_def_property_ui_text(
      prop, "Active Layer Collection", "Active layer collection in this view layer's hierarchy");
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER, nullptr);

  prop = BLR_def_property(srna, "objects", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "object_bases", nullptr);
  BLR_def_property_struct_type(prop, "Object");
  BLR_def_property_collection_funcs(prop,
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    "rna_ViewLayer_objects_get",
                                    nullptr,
                                    nullptr,
                                    nullptr,
                                    nullptr);
  BLR_def_property_ui_text(prop, "Objects", "All the objects in this layer");
  rna_def_layer_objects(brna, prop);

  /* layer options */
  prop = BLR_def_property(srna, "use", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", VIEW_LAYER_RENDER);
  BLR_def_property_ui_text(prop, "Enabled", "Enable or disable rendering of this View Layer");
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER, nullptr);

  /* Cached flag indicating if any Collection in this ViewLayer has an Exporter set. */
  prop = BLR_def_property(srna, "has_export_collections", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", VIEW_LAYER_HAS_EXPORT_COLLECTIONS);
  BLR_def_property_ui_text(prop,
                           "Has export collections",
                           "At least one Collection in this View Layer has an exporter");

  prop = BLR_def_property(srna, "use_freestyle", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", VIEW_LAYER_FREESTYLE);
  BLR_def_property_ui_text(prop, "Freestyle", "Render stylized strokes in this Layer");
  BLR_def_property_update(prop, NC_SCENE | ND_LAYER, nullptr);

  /* Freestyle */
  rna_def_freestyle_settings(brna);

  prop = BLR_def_property(srna, "freestyle_settings", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "freestyle_config");
  BLR_def_property_struct_type(prop, "FreestyleSettings");
  BLR_def_property_ui_text(prop, "Freestyle Settings", "");

  /* Grease Pencil */
  prop = BLR_def_property(srna, "use_pass_grease_pencil", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "grease_pencil_flags", GREASE_PENCIL_AS_SEPARATE_PASS);
  BLR_def_property_ui_text(
      prop, "Grease Pencil", "Deliver Grease Pencil render result in a separate pass");
  BLR_def_property_update(prop, NC_SCENE | ND_RENDER_OPTIONS, "rna_ViewLayer_pass_update");

  /* debug update routine */
  func = BLR_def_function(srna, "update", "rna_ViewLayer_update_tagged");
  BLR_def_function_flag(func, FUNC_USE_SELF_ID | FUNC_USE_MAIN | FUNC_USE_REPORTS);
  BLR_def_function_ui_description(
      func, "Update data tagged to be updated from previous access to data or operators");

  /* Dependency Graph */
  prop = BLR_def_property(srna, "depsgraph", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "Depsgraph");
  BLR_def_property_flag_hide_from_ui_workaround(prop);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_NO_COMPARISON);
  BLR_def_property_ui_text(prop, "Dependency Graph", "Dependencies in the scene data");
  BLR_def_property_pointer_funcs(prop, "rna_ViewLayer_depsgraph_get", nullptr, nullptr, nullptr);

  /* Nested Data. */
  /* *** Non-Animated *** */
  BLR_define_animate_sdna(false);
  rna_def_layer_collection(brna);
  rna_def_object_base(brna);
  BLR_define_animate_sdna(true);
  /* *** Animated *** */
}

}  // namespace blinder

#endif
