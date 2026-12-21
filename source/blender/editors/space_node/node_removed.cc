/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup spnode
 *
 * The node editor was removed. Screens can still store the space, and geometry
 * nodes, shader nodes, the compositor, and RNA still call the tree-path,
 * compute-context, and socket helpers that used to live in the editor.
 */

#include <algorithm>
#include <optional>

#include "MEM_guardedalloc.h"

#include "BLD_ID.h"
#include "BLD_gpencil_legacy_types.h"
#include "BLD_modifier_types.h"
#include "BLD_node_types.h"
#include "BLD_object_types.h"
#include "BLD_screen_types.h"
#include "BLD_space_enums.h"
#include "BLD_space_types.h"
#include "BLD_userdef_types.h"
#include "BLD_windowmanager_types.h"

#include "BLD_bounds.hh"
#include "BLD_listbase.hh"
#include "BLD_map.hh"
#include "BLD_math_vector_c.hh"
#include "BLD_string.hh"
#include "BLD_string_ref.hh"
#include "BLD_string_utf8.hh"
#include "BLD_vector.hh"

#include "BLK_annotations.h"
#include "BLK_compositor.hh"
#include "BLK_compute_context_cache.hh"
#include "BLK_compute_contexts.hh"
#include "BLK_context.hh"
#include "BLK_global.hh"
#include "BLK_lib_id.hh"
#include "BLK_lib_query.hh"
#include "BLK_lib_remap.hh"
#include "BLK_node.hh"
#include "BLK_node_legacy_types.hh"
#include "BLK_node_runtime.hh"
#include "BLK_node_tree_update.hh"
#include "BLK_node_tree_zones.hh"
#include "BLK_screen.hh"

#include "BLDT_translation.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"

#include "ED_node.hh"
#include "ED_screen.hh"
#include "ED_space_api.hh"

#include "UI_interface.hh"
#include "UI_interface_c.hh"
#include "UI_interface_layout.hh"
#include "UI_resources.hh"
#include "UI_view2d.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "BLO_read_write.hh"

#include "BLR_access.hh"
#include "BLR_define.hh"
#include "BLR_enum_types.hh"
#include "BLR_prototypes.hh"

#include "NOD_composite.hh"
#include "NOD_geometry.hh"
#include "NOD_node_declaration.hh"
#include "NOD_shader.h"
#include "NOD_trace_values.hh"

extern "C" {
const char *node_context_dir[] = {
    "selected_nodes", "active_node", "light", "material", "world", nullptr};
}

namespace blinder {

void uiTemplateNodeLink(ui::Layout *layout,
                        bContext * /*C*/,
                        bNodeTree * /*ntree*/,
                        bNode * /*node*/,
                        bNodeSocket *input)
{
  if (input) {
    layout->active_set(!input->is_inactive());
  }
}

void uiTemplateNodeView(ui::Layout * /*layout*/,
                        bContext * /*C*/,
                        bNodeTree * /*ntree*/,
                        bNode * /*node*/,
                        bNodeSocket * /*input*/)
{
}

}  // namespace blinder

namespace blinder::ed::space_node {

struct SpaceNode_Runtime {
  float2 cursor = float2(0.0f);
  Map<int, bool> node_can_sync_states;
};

}  // namespace blinder::ed::space_node

namespace blinder {

static void ensure_runtime(SpaceNode *snode)
{
  if (snode->runtime == nullptr) {
    snode->runtime = MEM_new<ed::space_node::SpaceNode_Runtime>(__func__);
  }
}

void ED_node_cursor_location_get(const SpaceNode *snode, float value[2])
{
  if (snode->runtime == nullptr) {
    value[0] = 0.0f;
    value[1] = 0.0f;
    return;
  }
  copy_v2_v2(value, snode->runtime->cursor);
}

void ED_node_cursor_location_set(SpaceNode *snode, const float value[2])
{
  ensure_runtime(snode);
  copy_v2_v2(snode->runtime->cursor, value);
}

int ED_node_tree_path_length(SpaceNode *snode)
{
  int length = 0;
  for (const auto [i, path] : snode->treepath.enumerate()) {
    length += strlen(path.display_name);
    if (i > 0) {
      length += 1;
    }
  }
  return length;
}

void ED_node_tree_path_get(SpaceNode *snode, char *value)
{
  for (const auto [i, path] : snode->treepath.enumerate()) {
    const int len = strlen(path.display_name);
    if (i != 0) {
      *value++ = '/';
    }
    memcpy(value, path.display_name, len);
    value += len;
  }
  *value = '\0';
}

void ED_node_set_active_viewer_key(SpaceNode *snode)
{
  bNodeTreePath *path = snode->treepath.last();
  if (snode->nodetree && path) {
    if (snode->nodetree->active_viewer_key.value != path->parent_key.value &&
        snode->nodetree->type == NTREE_COMPOSIT)
    {
      DEG_id_tag_update(&snode->nodetree->id, ID_RECALC_NTREE_OUTPUT);
      WM_main_add_notifier(NC_NODE, nullptr);
    }
    snode->nodetree->active_viewer_key = path->parent_key;
  }
}

void ED_node_tree_start(ARegion *region, SpaceNode *snode, bNodeTree *ntree, ID *id, ID *from)
{
  ensure_runtime(snode);
  for (bNodeTreePath &path : snode->treepath.items_mutable()) {
    MEM_delete(&path);
  }
  snode->treepath.clear_no_delete();

  if (ntree) {
    bNodeTreePath *path = MEM_new<bNodeTreePath>("node tree path");
    path->nodetree = ntree;
    path->parent_key = bke::NODE_INSTANCE_KEY_BASE;
    copy_v2_v2(path->view_center, ntree->view_center);
    path->view_width = ntree->view_width;
    if (region) {
      if (ntree->view_width != 0.0f) {
        ui::view2d_size_x_set(&region->v2d, ntree->view_width);
      }
      ui::view2d_center_set(&region->v2d, ntree->view_center[0], ntree->view_center[1]);
    }
    if (id) {
      STRNCPY_UTF8(path->display_name, id->name + 2);
    }
    BLD_addtail(&snode->treepath, path);
    if (ntree->type != NTREE_GEOMETRY) {
      id_us_ensure_real(&ntree->id);
    }
  }

  snode->nodetree = snode->edittree = ntree;
  snode->id = id;
  snode->from = from;
  ED_node_set_active_viewer_key(snode);
  snode->runtime->node_can_sync_states.clear();
  WM_main_add_notifier(NC_SCENE | ND_NODES, nullptr);
}

void ED_node_tree_push(ARegion *region, SpaceNode *snode, bNodeTree *ntree, bNode *gnode)
{
  ensure_runtime(snode);
  bNodeTreePath *path = MEM_new<bNodeTreePath>("node tree path");
  bNodeTreePath *prev_path = snode->treepath.last();
  path->nodetree = ntree;
  if (gnode) {
    if (prev_path) {
      path->parent_key = bke::node_instance_key(prev_path->parent_key, prev_path->nodetree, gnode);
    }
    else {
      path->parent_key = bke::NODE_INSTANCE_KEY_BASE;
    }
    STRNCPY_UTF8(path->node_name, gnode->name);
    STRNCPY_UTF8(path->display_name, gnode->name);
  }
  else {
    path->parent_key = bke::NODE_INSTANCE_KEY_BASE;
  }
  copy_v2_v2(path->view_center, ntree->view_center);
  path->view_width = ntree->view_width;
  if (region) {
    if (ntree->view_width != 0.0f) {
      ui::view2d_size_x_set(&region->v2d, ntree->view_width);
    }
    ui::view2d_center_set(&region->v2d, ntree->view_center[0], ntree->view_center[1]);
  }
  BLD_addtail(&snode->treepath, path);
  id_us_ensure_real(&ntree->id);
  snode->edittree = ntree;
  ED_node_set_active_viewer_key(snode);
  snode->runtime->node_can_sync_states.clear();
  WM_main_add_notifier(NC_SCENE | ND_NODES, nullptr);
}

void ED_node_tree_pop(ARegion *region, SpaceNode *snode)
{
  bNodeTreePath *path = snode->treepath.last();
  if (path == snode->treepath.first_) {
    return;
  }
  BLD_remlink(&snode->treepath, path);
  MEM_delete(path);
  path = snode->treepath.last();
  snode->edittree = path->nodetree;
  if (region) {
    if (path->view_width != 0.0f) {
      ui::view2d_size_x_set(&region->v2d, path->view_width);
    }
    ui::view2d_center_set(&region->v2d, path->view_center[0], path->view_center[1]);
  }
  ED_node_set_active_viewer_key(snode);
  if (snode->runtime) {
    snode->runtime->node_can_sync_states.clear();
  }
  WM_main_add_notifier(NC_SCENE | ND_NODES, nullptr);
}

int ED_node_tree_depth(SpaceNode *snode)
{
  return snode->treepath.count();
}

bNodeTree *ED_node_tree_get(SpaceNode *snode, int level)
{
  int i = 0;
  for (bNodeTreePath *path = snode->treepath.last(); path; path = path->prev, i++) {
    if (i == level) {
      return path->nodetree;
    }
  }
  return nullptr;
}

void ED_node_set_tree_type(SpaceNode *snode, bke::bNodeTreeType *typeinfo)
{
  if (typeinfo) {
    STRNCPY_UTF8(snode->tree_idname, typeinfo->idname.c_str());
  }
  else {
    snode->tree_idname[0] = '\0';
  }
  snode->node_tree_sub_type = 0;
  snode->selected_node_group = nullptr;
}

bool ED_node_is_compositor(const SpaceNode *snode)
{
  return snode->tree_idname == ntreeType_Composite->idname;
}

bool ED_node_is_shader(SpaceNode *snode)
{
  return snode->tree_idname == ntreeType_Shader->idname;
}

bool ED_node_is_texture(SpaceNode * /*snode*/)
{
  return false;
}

bool ED_node_is_geometry(const SpaceNode *snode)
{
  return snode->tree_idname == ntreeType_Geometry->idname;
}

bool ED_node_supports_preview(SpaceNode *snode)
{
  return ED_node_is_compositor(snode) ||
         (USER_EXPERIMENTAL_TEST(&U, use_shader_node_previews) && ED_node_is_shader(snode));
}

void ED_node_texture_default(const bContext * /*C*/, Tex * /*tex*/) {}

void ED_node_post_apply_transform(bContext * /*C*/, bNodeTree * /*ntree*/) {}

void ED_node_set_active(Main * /*bmain*/,
                        SpaceNode * /*snode*/,
                        bNodeTree *ntree,
                        bNode *node,
                        bool *r_active_texture_changed)
{
  if (r_active_texture_changed) {
    *r_active_texture_changed = false;
  }
  if (ntree && node) {
    bke::node_set_active(*ntree, *node);
  }
}

void ED_operatormacros_node() {}

bool ED_space_node_get_position(
    Main * /*bmain*/, SpaceNode * /*snode*/, ARegion * /*region*/, const int /*mval*/[2], float /*fpos*/[2])
{
  return false;
}

bool ED_space_node_color_sample(
    Main * /*bmain*/, SpaceNode * /*snode*/, ARegion * /*region*/, const int /*mval*/[2], float /*r_col*/[3])
{
  return false;
}

void ED_node_sample_set(const float /*col*/[4]) {}

static const float std_node_socket_colors[][4] = {
    {0.63f, 0.63f, 0.63f, 1.0f},
    {0.39f, 0.39f, 0.78f, 1.0f},
    {0.78f, 0.78f, 0.16f, 1.0f},
    {0.39f, 0.78f, 0.39f, 1.0f},
    {0.80f, 0.65f, 0.84f, 1.0f},
    {0.0f, 0.0f, 0.0f, 0.0f},
    {0.35f, 0.55f, 0.36f, 1.0f},
    {0.44f, 0.70f, 1.00f, 1.0f},
    {0.93f, 0.62f, 0.36f, 1.0f},
    {0.39f, 0.22f, 0.39f, 1.0f},
    {0.00f, 0.84f, 0.64f, 1.0f},
    {0.96f, 0.96f, 0.96f, 1.0f},
    {0.62f, 0.31f, 0.64f, 1.0f},
    {0.92f, 0.46f, 0.51f, 1.0f},
    {0.65f, 0.39f, 0.78f, 1.0f},
    {0.40f, 0.40f, 0.40f, 1.0f},
    {0.72f, 0.20f, 0.52f, 1.0f},
    {0.30f, 0.50f, 0.50f, 1.0f},
    {0.49f, 0.49f, 0.23f, 1.0f},
    {0.39f, 0.34f, 0.26f, 1.0f},
    {0.0f, 0.0f, 0.0f, 1.0f},
    {0.0f, 0.0f, 0.0f, 1.0f},
    {0.0f, 0.0f, 0.0f, 1.0f},
    {0.39f, 0.34f, 0.26f, 1.0f},
    {0.36f, 0.47f, 0.61f, 1.0f},
};

static void socket_color_for_type(const int socket_type, float *r_color)
{
  if (socket_type < 0 || socket_type >= int(std::size(std_node_socket_colors))) {
    r_color[0] = 0.0f;
    r_color[1] = 0.0f;
    r_color[2] = 0.0f;
    r_color[3] = 1.0f;
    return;
  }
  copy_v4_v4(r_color, std_node_socket_colors[socket_type]);
}

static void std_node_socket_draw(bContext * /*C*/,
                                 ui::Layout *layout,
                                 PointerRNA *ptr,
                                 PointerRNA * /*node_ptr*/,
                                 StringRef label)
{
  bNodeSocket *sock = static_cast<bNodeSocket *>(ptr->data);
  if (sock->is_inactive()) {
    layout->active_set(false);
  }
  if ((sock->in_out == SOCK_OUT) || (sock->flag & SOCK_HIDE_VALUE) || sock->is_logically_linked()) {
    layout->label(label, ICON_NONE);
    return;
  }
  switch (sock->typeinfo->type) {
    case SOCK_FLOAT:
    case SOCK_INT:
    case SOCK_BOOLEAN:
    case SOCK_VECTOR:
    case SOCK_RGBA:
    case SOCK_STRING:
    case SOCK_ROTATION:
    case SOCK_INT_VECTOR:
    case SOCK_MENU:
      layout->prop(ptr, "default_value", ui::ITEM_R_SPLIT_EMPTY_NAME, label, ICON_NONE);
      break;
    default:
      layout->label(label, ICON_NONE);
      break;
  }
}

static void std_node_socket_draw_color(bContext * /*C*/,
                                       PointerRNA *ptr,
                                       PointerRNA * /*node_ptr*/,
                                       float *r_color)
{
  const bNodeSocket *sock = static_cast<const bNodeSocket *>(ptr->data);
  socket_color_for_type(sock->typeinfo ? sock->typeinfo->type : -1, r_color);
}

static void std_node_socket_draw_color_simple(const bke::bNodeSocketType *type, float *r_color)
{
  socket_color_for_type(type ? type->type : -1, r_color);
}

static void std_node_socket_interface_draw(ID *id,
                                           bNodeTreeInterfaceSocket *interface_socket,
                                           bContext * /*C*/,
                                           ui::Layout *layout)
{
  PointerRNA ptr = BLR_pointer_create_discrete(id, BLR_NodeTreeInterfaceSocket, interface_socket);
  const bke::bNodeSocketType *typeinfo = interface_socket->socket_typeinfo();
  if (typeinfo && ELEM(typeinfo->type,
                       SOCK_FLOAT,
                       SOCK_INT,
                       SOCK_BOOLEAN,
                       SOCK_VECTOR,
                       SOCK_RGBA,
                       SOCK_STRING,
                       SOCK_ROTATION,
                       SOCK_INT_VECTOR,
                       SOCK_MENU))
  {
    layout->prop(&ptr, "default_value", ui::ITEM_R_SPLIT_EMPTY_NAME, IFACE_("Default"), ICON_NONE);
  }
}

static void node_socket_undefined_draw(bContext * /*C*/,
                                       ui::Layout *layout,
                                       PointerRNA * /*ptr*/,
                                       PointerRNA * /*node_ptr*/,
                                       StringRef /*text*/)
{
  layout->label(IFACE_("Undefined Socket Type"), ICON_STATUS_ERROR);
}

static void node_socket_undefined_draw_color(bContext * /*C*/,
                                             PointerRNA * /*ptr*/,
                                             PointerRNA * /*node_ptr*/,
                                             float *r_color)
{
  r_color[0] = 1.0f;
  r_color[1] = 0.0f;
  r_color[2] = 0.0f;
  r_color[3] = 1.0f;
}

static void node_socket_undefined_draw_color_simple(const bke::bNodeSocketType * /*type*/,
                                                    float *r_color)
{
  r_color[0] = 1.0f;
  r_color[1] = 0.0f;
  r_color[2] = 0.0f;
  r_color[3] = 1.0f;
}

static void node_socket_undefined_interface_draw(ID * /*id*/,
                                                 bNodeTreeInterfaceSocket * /*interface_socket*/,
                                                 bContext * /*C*/,
                                                 ui::Layout *layout)
{
  layout->label(IFACE_("Undefined Socket Type"), ICON_STATUS_ERROR);
}

static void node_socket_virtual_draw_color(bContext * /*C*/,
                                           PointerRNA * /*ptr*/,
                                           PointerRNA * /*node_ptr*/,
                                           float *r_color)
{
  r_color[0] = 0.2f;
  r_color[1] = 0.2f;
  r_color[2] = 0.2f;
  r_color[3] = 1.0f;
}

static void node_socket_virtual_draw_color_simple(const bke::bNodeSocketType * /*type*/,
                                                  float *r_color)
{
  r_color[0] = 0.2f;
  r_color[1] = 0.2f;
  r_color[2] = 0.2f;
  r_color[3] = 1.0f;
}

static void node_socket_button_label(bContext * /*C*/,
                                     ui::Layout *layout,
                                     PointerRNA * /*ptr*/,
                                     PointerRNA * /*node_ptr*/,
                                     StringRef text)
{
  layout->label(text, ICON_NONE);
}

void ED_node_init_butfuncs()
{
  bke::NodeTypeUndefined.draw_buttons = nullptr;
  bke::NodeTypeUndefined.draw_buttons_ex = nullptr;
  bke::NodeSocketTypeUndefined.draw = node_socket_undefined_draw;
  bke::NodeSocketTypeUndefined.draw_color = node_socket_undefined_draw_color;
  bke::NodeSocketTypeUndefined.draw_color_simple = node_socket_undefined_draw_color_simple;
  bke::NodeSocketTypeUndefined.interface_draw = node_socket_undefined_interface_draw;
}

void ED_init_custom_node_type(bke::bNodeType * /*ntype*/) {}

void ED_init_custom_node_socket_type(bke::bNodeSocketType *stype)
{
  stype->draw = node_socket_button_label;
}

void ED_init_standard_node_socket_type(bke::bNodeSocketType *stype)
{
  stype->draw = std_node_socket_draw;
  stype->draw_color = std_node_socket_draw_color;
  stype->draw_color_simple = std_node_socket_draw_color_simple;
  stype->interface_draw = std_node_socket_interface_draw;
}

void ED_init_node_socket_type_virtual(bke::bNodeSocketType *stype)
{
  stype->draw = std_node_socket_draw;
  stype->draw_color = node_socket_virtual_draw_color;
  stype->draw_color_simple = node_socket_virtual_draw_color_simple;
}

void ED_node_type_draw_color(const char *idname, float *r_color)
{
  const bke::bNodeSocketType *typeinfo = bke::node_socket_type_find(idname);
  if (!typeinfo || typeinfo->type == SOCK_CUSTOM) {
    r_color[0] = 0.0f;
    r_color[1] = 0.0f;
    r_color[2] = 0.0f;
    r_color[3] = 0.0f;
    return;
  }
  socket_color_for_type(typeinfo->type, r_color);
}

namespace ed::space_node {

void tree_update(const bContext *C)
{
  SpaceNode *snode = CTX_wm_space_node(C);
  if (snode) {
    snode_set_context(*C);
    if (snode->nodetree) {
      id_us_ensure_real(&snode->nodetree->id);
    }
  }
}

float grid_size_get()
{
  return NODE_GRID_STEP_SIZE;
}

float nearest_node_grid_coord(float co)
{
  const float grid = grid_size_get();
  return grid * roundf(co / grid);
}

void snode_set_context(const bContext &C)
{
  SpaceNode *snode = CTX_wm_space_node(&C);
  if (snode == nullptr) {
    return;
  }
  bke::bNodeTreeType *treetype = bke::node_tree_type_find(snode->tree_idname);
  bNodeTree *ntree = snode->nodetree;
  ID *id = snode->id;
  ID *from = snode->from;

  if (!treetype || (treetype->poll && !treetype->poll(&C, treetype))) {
    return;
  }

  if (snode->nodetree && !STREQ(snode->nodetree->idname, snode->tree_idname)) {
    ntree = nullptr;
    id = nullptr;
    from = nullptr;
  }

  if (!(snode->flag & SNODE_PIN) || ntree == nullptr) {
    if (treetype->get_from_context) {
      ntree = nullptr;
      id = nullptr;
      from = nullptr;
      treetype->get_from_context(&C, treetype, &ntree, &id, &from);
    }
  }

  if (snode->nodetree != ntree || snode->id != id || snode->from != from ||
      (snode->treepath.last() == nullptr && ntree))
  {
    ScrArea *area = CTX_wm_area(&C);
    ARegion *region = BLK_area_find_region_type(area, RGN_TYPE_WINDOW);
    ED_node_tree_start(region, snode, ntree, id, from);
  }
}

VectorSet<bNode *> get_selected_nodes(bNodeTree &node_tree)
{
  VectorSet<bNode *> nodes;
  for (bNode *node : node_tree.all_nodes()) {
    if (node->flag & NODE_SELECT) {
      nodes.add(node);
    }
  }
  return nodes;
}

void node_insert_on_link_flags_set(SpaceNode & /*snode*/,
                                   const ARegion & /*region*/,
                                   bool /*attach_enabled*/,
                                   bool /*is_new_node*/)
{
}

void node_insert_on_frame_flag_set(SpaceNode & /*snode*/, ARegion & /*region*/, const int2 & /*cursor*/)
{
}

void node_insert_on_frame_flag_clear(SpaceNode & /*snode*/) {}

void node_insert_on_link_flags(Main & /*bmain*/, SpaceNode & /*snode*/, bool /*is_new_node*/) {}

void node_insert_on_link_flags_clear(bNodeTree & /*node_tree*/) {}

void node_socket_draw(bNodeSocket * /*sock*/,
                      const rcti * /*rect*/,
                      const float /*color*/[4],
                      float /*scale*/)
{
}

void node_draw_nodesocket(const rctf * /*rect*/,
                          const float /*color_inner*/[4],
                          const float /*color_outline*/[4],
                          float /*outline_thickness*/,
                          int /*shape*/,
                          float /*aspect*/)
{
}

void std_node_socket_colors_get(int socket_type, float *r_color)
{
  socket_color_for_type(socket_type, r_color);
}

std::optional<nodes::FoundNestedNodeID> find_nested_node_id_in_root(
    const bNodeTree &root_tree, const ComputeContext *compute_context, const int node_id)
{
  nodes::FoundNestedNodeID found;
  Vector<int> node_ids;
  for (const ComputeContext *context = compute_context; context != nullptr;
       context = context->parent())
  {
    if (const auto *node_context = dynamic_cast<const bke::GroupNodeComputeContext *>(context)) {
      node_ids.append(node_context->node_id());
    }
    else if (dynamic_cast<const bke::RepeatZoneComputeContext *>(context) != nullptr) {
      found.is_in_loop = true;
    }
    else if (dynamic_cast<const bke::SimulationZoneComputeContext *>(context) != nullptr) {
      found.is_in_simulation = true;
    }
    else if (dynamic_cast<const bke::ForeachGeometryElementZoneComputeContext *>(context) !=
             nullptr)
    {
      found.is_in_loop = true;
    }
    else if (dynamic_cast<const bke::EvaluateClosureComputeContext *>(context) != nullptr) {
      found.is_in_closure = true;
    }
  }
  std::reverse(node_ids.begin(), node_ids.end());
  node_ids.append(node_id);
  const bNestedNodeRef *nested_node_ref = root_tree.nested_node_ref_from_node_id_path(node_ids);
  if (nested_node_ref == nullptr) {
    return std::nullopt;
  }
  found.id = nested_node_ref->id;
  return found;
}

Object *get_space_editor_object(const bContext *C)
{
  SpaceNode *snode = CTX_wm_space_node(C);
  if (snode && snode->from && snode->from->id_type() == ID_OB) {
    return id_cast<Object *>(snode->from);
  }
  return static_cast<Object *>(CTX_data_pointer_get(C, "object").data);
}

std::optional<ObjectAndModifier> get_geometry_nodes_modifier_for_node_editor(const SpaceNode &snode)
{
  if (snode.node_tree_sub_type != SNODE_GEOMETRY_MODIFIER) {
    return std::nullopt;
  }
  if (snode.id == nullptr || GS(snode.id->name) != ID_OB) {
    return std::nullopt;
  }
  const Object *object = reinterpret_cast<Object *>(snode.id);
  const NodesModifierData *used_modifier = nullptr;
  if (snode.flag & SNODE_PIN) {
    for (const ModifierData &md : object->modifiers) {
      if (md.type == eModifierType_Nodes) {
        const NodesModifierData *nmd = reinterpret_cast<const NodesModifierData *>(&md);
        if (nmd->node_group == snode.nodetree) {
          used_modifier = nmd;
          break;
        }
      }
    }
  }
  else {
    for (const ModifierData &md : object->modifiers) {
      if (md.type == eModifierType_Nodes) {
        const NodesModifierData *nmd = reinterpret_cast<const NodesModifierData *>(&md);
        if (nmd->node_group == snode.nodetree && (md.flag & eModifierFlag_Active)) {
          used_modifier = nmd;
          break;
        }
      }
    }
  }
  if (used_modifier == nullptr) {
    return std::nullopt;
  }
  return ObjectAndModifier{object, used_modifier};
}

bool node_editor_is_for_geometry_nodes_modifier(const SpaceNode &snode,
                                                const Object &object,
                                                const NodesModifierData &nmd)
{
  const std::optional<ObjectAndModifier> object_and_modifier =
      get_geometry_nodes_modifier_for_node_editor(snode);
  if (!object_and_modifier) {
    return false;
  }
  const Object *object_orig = DEG_is_original(&object) ? &object : DEG_get_original(&object);
  if (object_and_modifier->object != object_orig) {
    return false;
  }
  return object_and_modifier->nmd->modifier.persistent_uid == nmd.modifier.persistent_uid;
}

struct SceneAndCompositorEffect {
  const Scene *scene = nullptr;
  const SceneCompositorEffect *effect = nullptr;
};

static std::optional<SceneAndCompositorEffect> get_scene_compositor_effect_for_node_editor(
    const SpaceNode &space_node)
{
  if (space_node.node_tree_sub_type != SNODE_COMPOSITOR_SCENE) {
    return std::nullopt;
  }
  if (!space_node.id || GS(space_node.id->name) != ID_SCE) {
    return std::nullopt;
  }
  const Scene *scene = id_cast<Scene *>(space_node.id);
  if (space_node.flag & SNODE_PIN) {
    for (const SceneCompositorEffect &effect : scene->compositor_effects) {
      if (effect.node_group == space_node.nodetree) {
        return SceneAndCompositorEffect{scene, &effect};
      }
    }
    return std::nullopt;
  }
  const SceneCompositorEffect *active_effect = bke::compositor::get_active_effect(*scene);
  if (!active_effect) {
    return std::nullopt;
  }
  return SceneAndCompositorEffect{scene, active_effect};
}

const ComputeContext *compute_context_for_zone(const bke::bNodeTreeZone &zone,
                                               bke::ComputeContextCache &compute_context_cache,
                                               const ComputeContext *parent_compute_context)
{
  const bNode *output_node_ptr = zone.output_node();
  if (!output_node_ptr) {
    return nullptr;
  }
  const bNode &output_node = *output_node_ptr;
  switch (output_node.type_legacy) {
    case GEO_NODE_SIMULATION_OUTPUT: {
      return &compute_context_cache.for_simulation_zone(parent_compute_context, output_node);
    }
    case GEO_NODE_REPEAT_OUTPUT: {
      const auto &storage = *static_cast<const NodeGeometryRepeatOutput *>(output_node.storage);
      return &compute_context_cache.for_repeat_zone(
          parent_compute_context, output_node, storage.inspection_index);
    }
    case GEO_NODE_FOREACH_GEOMETRY_ELEMENT_OUTPUT: {
      const auto &storage = *static_cast<const NodeGeometryForeachGeometryElementOutput *>(
          output_node.storage);
      return &compute_context_cache.for_foreach_geometry_element_zone(
          parent_compute_context, output_node, storage.inspection_index);
    }
    case NODE_CLOSURE_OUTPUT: {
      nodes::ClosureSourceLocation source_location{};
      const bNodeTree &tree = output_node.owner_tree();
      source_location.tree = &tree;
      source_location.closure_output_node_id = output_node.identifier;
      source_location.compute_context_hash = parent_compute_context ?
                                                 parent_compute_context->hash() :
                                                 ComputeContextHash{};
      source_location.compute_context = parent_compute_context;
      return nodes::compute_context_for_closure_evaluation(parent_compute_context,
                                                           output_node.output_socket(0),
                                                           compute_context_cache,
                                                           source_location);
    }
  }
  return nullptr;
}

const ComputeContext *compute_context_for_zones(const Span<const bke::bNodeTreeZone *> zones,
                                                bke::ComputeContextCache &compute_context_cache,
                                                const ComputeContext *parent_compute_context)
{
  const ComputeContext *current = parent_compute_context;
  for (const bke::bNodeTreeZone *zone : zones) {
    current = compute_context_for_zone(*zone, compute_context_cache, current);
    if (!current) {
      return nullptr;
    }
  }
  return current;
}

static std::optional<const ComputeContext *> compute_context_for_tree_path(
    const SpaceNode &snode,
    bke::ComputeContextCache &compute_context_cache,
    const ComputeContext *parent_compute_context)
{
  const ComputeContext *current = parent_compute_context;
  Vector<const bNodeTreePath *> tree_path;
  for (const bNodeTreePath &item : snode.treepath) {
    tree_path.append(&item);
  }
  if (tree_path.is_empty()) {
    return current;
  }

  for (const int i : tree_path.index_range().drop_back(1)) {
    bNodeTree *tree = tree_path[i]->nodetree;
    const char *group_node_name = tree_path[i + 1]->node_name;
    const bNode *group_node = bke::node_find_node_by_name(*tree, group_node_name);
    if (group_node == nullptr) {
      return std::nullopt;
    }
    const bke::bNodeTreeZones *tree_zones = tree->zones();
    if (tree_zones == nullptr) {
      return std::nullopt;
    }
    const Vector<const bke::bNodeTreeZone *> zone_stack = tree_zones->get_zones_to_enter_from_root(
        tree_zones->get_zone_by_node(group_node->identifier));
    current = compute_context_for_zones(zone_stack, compute_context_cache, current);
    if (!current) {
      return std::nullopt;
    }
    current = &compute_context_cache.for_group_node(current, group_node->identifier, tree);
  }
  return current;
}

static const ComputeContext *get_node_editor_root_compute_context(
    const SpaceNode &snode, bke::ComputeContextCache &compute_context_cache)
{
  if (snode.nodetree->type == NTREE_GEOMETRY) {
    switch (SpaceNodeGeometryNodesType(snode.node_tree_sub_type)) {
      case SNODE_GEOMETRY_MODIFIER: {
        std::optional<ObjectAndModifier> object_and_modifier =
            get_geometry_nodes_modifier_for_node_editor(snode);
        if (!object_and_modifier) {
          return nullptr;
        }
        const bke::DataBlockComputeContext &object_context = compute_context_cache.for_data_block(
            nullptr, object_and_modifier->object->id);
        return &compute_context_cache.for_geometry_nodes_modifier(&object_context,
                                                                  *object_and_modifier->nmd);
      }
      case SNODE_GEOMETRY_TOOL: {
        return &compute_context_cache.for_operator(nullptr);
      }
    }
    return nullptr;
  }
  if (snode.nodetree->type == NTREE_COMPOSIT) {
    switch (SpaceNodeCompositorNodesType(snode.node_tree_sub_type)) {
      case SNODE_COMPOSITOR_SCENE: {
        std::optional<SceneAndCompositorEffect> scene_and_effect =
            get_scene_compositor_effect_for_node_editor(snode);
        if (!scene_and_effect) {
          return nullptr;
        }
        const bke::DataBlockComputeContext &scene_context = compute_context_cache.for_data_block(
            nullptr, scene_and_effect->scene->id);
        return &compute_context_cache.for_scene_compositor_effect(&scene_context,
                                                                  *scene_and_effect->effect);
      }
      case SNODE_COMPOSITOR_SEQUENCER: {
        return nullptr;
      }
    }
    return nullptr;
  }
  if (snode.nodetree->type == NTREE_SHADER) {
    return &compute_context_cache.for_shader(nullptr, snode.nodetree);
  }
  return nullptr;
}

const ComputeContext *compute_context_for_edittree(const SpaceNode &snode,
                                                   bke::ComputeContextCache &compute_context_cache)
{
  if (!snode.edittree) {
    return nullptr;
  }
  if (!ELEM(snode.edittree->type, NTREE_GEOMETRY, NTREE_SHADER, NTREE_COMPOSIT)) {
    return nullptr;
  }
  const ComputeContext *root_context = get_node_editor_root_compute_context(snode,
                                                                            compute_context_cache);
  if (!root_context) {
    return nullptr;
  }
  return compute_context_for_tree_path(snode, compute_context_cache, root_context).value_or(nullptr);
}

const ComputeContext *compute_context_for_edittree_socket(
    const SpaceNode &snode,
    bke::ComputeContextCache &compute_context_cache,
    const bNodeSocket &socket)
{
  const ComputeContext *context = compute_context_for_edittree(snode, compute_context_cache);
  if (!context) {
    return nullptr;
  }
  const bke::bNodeTreeZones *zones = snode.edittree->zones();
  if (!zones) {
    return nullptr;
  }
  const bke::bNodeTreeZone *zone = zones->get_zone_by_socket(socket);
  const Vector<const bke::bNodeTreeZone *> zone_stack = zones->get_zones_to_enter_from_root(zone);
  return compute_context_for_zones(zone_stack, compute_context_cache, context);
}

const ComputeContext *compute_context_for_edittree_node(
    const SpaceNode &snode, bke::ComputeContextCache &compute_context_cache, const bNode &node)
{
  const ComputeContext *context = compute_context_for_edittree(snode, compute_context_cache);
  if (!context) {
    return nullptr;
  }
  const bke::bNodeTreeZones *zones = snode.edittree->zones();
  if (!zones) {
    return nullptr;
  }
  const bke::bNodeTreeZone *zone = zones->get_zone_by_node(node.identifier);
  const Vector<const bke::bNodeTreeZone *> zone_stack = zones->get_zones_to_enter_from_root(zone);
  return compute_context_for_zones(zone_stack, compute_context_cache, context);
}

std::optional<nodes::FoundNestedNodeID> find_nested_node_id_in_root(const SpaceNode &snode,
                                                                    const bNode &query_node)
{
  if (snode.edittree == nullptr || snode.nodetree == nullptr) {
    return std::nullopt;
  }
  bke::ComputeContextCache compute_context_cache;
  const ComputeContext *compute_context = compute_context_for_edittree_node(
      snode, compute_context_cache, query_node);
  if (!compute_context) {
    return std::nullopt;
  }
  return find_nested_node_id_in_root(*snode.nodetree, compute_context, query_node.identifier);
}

void ui_template_node_asset_menu_items(ui::Layout & /*layout*/,
                                       const bContext & /*C*/,
                                       StringRef /*catalog_path*/,
                                       const ui::NodeAssetMenuOperatorType /*operator_type*/)
{
}

Map<int, bool> &node_can_sync_cache_get(SpaceNode &snode)
{
  ensure_runtime(&snode);
  return snode.runtime->node_can_sync_states;
}

void node_tree_interface_draw(bContext & /*C*/, ui::Layout & /*layout*/, bNodeTree & /*tree*/) {}

const char *node_socket_get_label(const bNodeSocket *socket, const char *panel_label)
{
  const std::optional<StringRefNull> socket_short_label = bke::node_socket_short_label(*socket);
  const char *socket_translation_context = bke::node_socket_translation_context(*socket);
  if (socket_short_label.has_value()) {
    return CTX_IFACE_(socket_translation_context, socket_short_label->c_str());
  }
  const StringRefNull socket_label = bke::node_socket_label(*socket);
  const char *translated_socket_label = CTX_IFACE_(socket_translation_context,
                                                   socket_label.c_str());
  if (panel_label) {
    const int len_prefix = strlen(panel_label);
    if (STREQLEN(translated_socket_label, panel_label, len_prefix) &&
        translated_socket_label[len_prefix] == ' ')
    {
      return translated_socket_label + len_prefix + 1;
    }
  }
  return translated_socket_label;
}

const char *node_socket_get_description(const bNodeSocket *socket)
{
  if (socket->runtime->declaration == nullptr) {
    if (socket->description[0]) {
      return TIP_(socket->description);
    }
    return nullptr;
  }
  const nodes::SocketDeclaration &socket_decl = *socket->runtime->declaration;
  if (!socket_decl.description.empty()) {
    return TIP_(socket_decl.description.c_str());
  }
  return nullptr;
}

std::optional<Bounds<float2>> node_bounds(Span<const bNode *> nodes)
{
  Bounds<float2> bounds{float2(1.0e30f), float2(-1.0e30f)};
  bool any = false;
  for (const bNode *node : nodes) {
    bounds.min.x = std::min(bounds.min.x, node->location[0]);
    bounds.min.y = std::min(bounds.min.y, node->location[1] - node->height);
    bounds.max.x = std::max(bounds.max.x, node->location[0] + node->width);
    bounds.max.y = std::max(bounds.max.y, node->location[1]);
    any = true;
  }
  if (!any) {
    return std::nullopt;
  }
  return bounds;
}

std::optional<Bounds<float2>> node_location_bounds(Span<const bNode *> nodes)
{
  return node_bounds(nodes);
}

bNode *find_common_parent_node(Span<bNode *> nodes)
{
  if (nodes.is_empty()) {
    return nullptr;
  }
  bNode *parent = nodes[0]->parent;
  for (bNode *node : nodes) {
    if (node->parent != parent) {
      return nullptr;
    }
  }
  return parent;
}

static SpaceLink *node_create(const ScrArea * /*area*/, const Scene * /*scene*/)
{
  SpaceNode *snode = MEM_new<SpaceNode>(__func__);
  snode->runtime = MEM_new<SpaceNode_Runtime>(__func__);
  snode->spacetype = SPACE_NODE;
  snode->flag = SNODE_SHOW_GPENCIL | SNODE_USE_ALPHA;
  snode->zoom = 1.0f;
  for (const bke::bNodeTreeType *treetype : bke::node_tree_types_get()) {
    STRNCPY_UTF8(snode->tree_idname, treetype->idname.c_str());
    break;
  }

  ARegion *region = BLK_area_region_new();
  BLD_addtail(&snode->regionbase, region);
  region->regiontype = RGN_TYPE_HEADER;
  region->alignment = (U.uiflag & USER_HEADER_BOTTOM) ? RGN_ALIGN_BOTTOM : RGN_ALIGN_TOP;

  region = BLK_area_region_new();
  BLD_addtail(&snode->regionbase, region);
  region->regiontype = RGN_TYPE_WINDOW;
  region->v2d.tot.xmin = -12.8f * U.widget_unit;
  region->v2d.tot.ymin = -12.8f * U.widget_unit;
  region->v2d.tot.xmax = 38.4f * U.widget_unit;
  region->v2d.tot.ymax = 38.4f * U.widget_unit;
  region->v2d.cur = region->v2d.tot;
  region->v2d.min[0] = 1.0f;
  region->v2d.min[1] = 1.0f;
  region->v2d.max[0] = 32000.0f;
  region->v2d.max[1] = 32000.0f;
  region->v2d.minzoom = 0.05f;
  region->v2d.maxzoom = 2.31f;
  region->v2d.scroll = (V2D_SCROLL_RIGHT | V2D_SCROLL_BOTTOM);
  region->v2d.keepzoom = V2D_LIMITZOOM | V2D_KEEPASPECT;
  region->v2d.keeptot = eView2D_KeepTot{};
  return reinterpret_cast<SpaceLink *>(snode);
}

static void node_free(SpaceLink *sl)
{
  SpaceNode *snode = reinterpret_cast<SpaceNode *>(sl);
  snode->treepath.free_no_destruct();
  MEM_delete(snode->runtime);
  snode->runtime = nullptr;
}

static void node_init(wmWindowManager * /*wm*/, ScrArea * /*area*/) {}
static void node_exit(wmWindowManager * /*wm*/, ScrArea * /*area*/) {}

static SpaceLink *node_duplicate(SpaceLink *sl)
{
  SpaceNode *snode = reinterpret_cast<SpaceNode *>(sl);
  SpaceNode *snoden = MEM_dupalloc(snode);
  BLD_duplicatelist(&snoden->treepath, &snode->treepath);
  snoden->runtime = MEM_new<SpaceNode_Runtime>(__func__);
  return reinterpret_cast<SpaceLink *>(snoden);
}

static void node_id_remap_one(ID *old_id, ID *new_id, SpaceNode *snode)
{
  if (snode->id == old_id) {
    snode->treepath.free_no_destruct();
    snode->id = new_id;
    snode->from = nullptr;
    snode->nodetree = nullptr;
    snode->edittree = nullptr;
  }
  else if (GS(old_id->name) == ID_OB) {
    if (snode->from == old_id) {
      if (new_id == nullptr) {
        snode->flag &= ~SNODE_PIN;
      }
      snode->from = new_id;
    }
  }
  else if (GS(old_id->name) == ID_GD_LEGACY) {
    if (id_cast<ID *>(snode->gpd) == old_id) {
      snode->gpd = id_cast<bGPdata *>(new_id);
      id_us_min(old_id);
      id_us_plus(new_id);
    }
  }
  else if (GS(old_id->name) == ID_NT) {
    if (snode->selected_node_group && &snode->selected_node_group->id == old_id) {
      snode->selected_node_group = reinterpret_cast<bNodeTree *>(new_id);
    }
    bNodeTreePath *path;
    bNodeTreePath *path_next;
    for (path = snode->treepath.first(); path; path = path->next) {
      if (id_cast<ID *>(path->nodetree) == old_id) {
        path->nodetree = id_cast<bNodeTree *>(new_id);
        id_us_ensure_real(new_id);
      }
      if (path == snode->treepath.first_) {
        snode->nodetree = path->nodetree;
      }
      if (path->nodetree == nullptr) {
        break;
      }
    }
    for (; path; path = path_next) {
      path_next = path->next;
      BLD_remlink(&snode->treepath, path);
      MEM_delete(path);
    }
    if (snode->treepath.last()) {
      path = snode->treepath.last();
      snode->edittree = path->nodetree;
      ED_node_set_active_viewer_key(snode);
    }
    else {
      snode->edittree = nullptr;
    }
  }
}

static void node_id_remap(ScrArea * /*area*/,
                          SpaceLink *slink,
                          const bke::id::IDRemapper &mappings)
{
  mappings.iter([&](ID *old_id, ID *new_id) {
    node_id_remap_one(old_id, new_id, reinterpret_cast<SpaceNode *>(slink));
  });
}

static void node_foreach_id(SpaceLink *space_link, LibraryForeachIDData *data)
{
  SpaceNode *snode = reinterpret_cast<SpaceNode *>(space_link);
  const int data_flags = BLK_lib_query_foreachid_process_flags_get(data);
  const bool is_readonly = (data_flags & IDWALK_READONLY) != 0;
  const bool allow_pointer_access = (data_flags & IDWALK_NO_ORIG_POINTERS_ACCESS) == 0;
  bool is_embedded_nodetree = snode->id != nullptr && allow_pointer_access &&
                              bke::node_tree_from_id(snode->id) == snode->nodetree;

  BLK_LIB_FOREACHID_PROCESS_ID(data, snode->id, IDWALK_CB_DIRECT_WEAK_LINK);
  BLK_LIB_FOREACHID_PROCESS_ID(data, snode->from, IDWALK_CB_DIRECT_WEAK_LINK);

  bNodeTreePath *path = snode->treepath.first();
  if (is_embedded_nodetree) {
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, snode->nodetree, IDWALK_CB_EMBEDDED_NOT_OWNING);
    if (path != nullptr) {
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, path->nodetree, IDWALK_CB_EMBEDDED_NOT_OWNING);
    }
    if (!is_readonly) {
      snode->nodetree = (snode->id == nullptr) ? nullptr : bke::node_tree_from_id(snode->id);
      if (path != nullptr) {
        path->nodetree = snode->nodetree;
      }
    }
  }
  else {
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(
        data, snode->nodetree, IDWALK_CB_USER_ONE | IDWALK_CB_DIRECT_WEAK_LINK);
    if (path != nullptr) {
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(
          data, path->nodetree, IDWALK_CB_USER_ONE | IDWALK_CB_DIRECT_WEAK_LINK);
    }
  }

  BLK_LIB_FOREACHID_PROCESS_IDSUPER(
      data, snode->selected_node_group, IDWALK_CB_USER_ONE | IDWALK_CB_DIRECT_WEAK_LINK);

  if (!is_readonly && snode->id && !snode->nodetree) {
    is_embedded_nodetree = true;
    snode->nodetree = bke::node_tree_from_id(snode->id);
    if (path != nullptr) {
      path->nodetree = snode->nodetree;
    }
  }

  if (path != nullptr) {
    for (path = path->next; path != nullptr; path = path->next) {
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(
          data, path->nodetree, IDWALK_CB_USER_ONE | IDWALK_CB_DIRECT_WEAK_LINK);
      if (path->nodetree == nullptr) {
        for (bNodeTreePath *path_next; path; path = path_next) {
          path_next = path->next;
          BLD_remlink(&snode->treepath, path);
          MEM_delete(path);
        }
        break;
      }
    }
  }

  if (!is_readonly) {
    if (snode->treepath.last() != nullptr) {
      path = snode->treepath.last();
      snode->edittree = path->nodetree;
    }
    else {
      snode->edittree = nullptr;
    }
  }
  else if (is_embedded_nodetree && snode->edittree == snode->nodetree) {
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, snode->edittree, IDWALK_CB_EMBEDDED_NOT_OWNING);
  }
  else {
    BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, snode->edittree, IDWALK_CB_DIRECT_WEAK_LINK);
  }
}

static int node_space_subtype_get(ScrArea *area)
{
  SpaceNode *snode = area->spacedata.first_as<SpaceNode>();
  return rna_node_tree_idname_to_enum(snode->tree_idname);
}

static void node_space_subtype_set(ScrArea *area, int value)
{
  SpaceNode *snode = area->spacedata.first_as<SpaceNode>();
  ED_node_set_tree_type(snode, rna_node_tree_type_from_enum(value));
}

static void node_space_subtype_item_extend(bContext *C, EnumPropertyItem **item, int *totitem)
{
  bool free;
  const EnumPropertyItem *item_src = BLR_enum_node_tree_types_itemf_impl(C, &free);
  BLR_enum_items_add(item, totitem, item_src);
  if (free) {
    MEM_delete(item_src);
  }
}

static StringRefNull node_space_name_get(const ScrArea *area)
{
  SpaceNode *snode = area->spacedata.first_as<SpaceNode>();
  bke::bNodeTreeType *tree_type = bke::node_tree_type_find(snode->tree_idname);
  if (tree_type == nullptr) {
    return IFACE_("Node Editor");
  }
  return tree_type->ui_name;
}

static int node_space_icon_get(const ScrArea *area)
{
  SpaceNode *snode = area->spacedata.first_as<SpaceNode>();
  bke::bNodeTreeType *tree_type = bke::node_tree_type_find(snode->tree_idname);
  if (tree_type == nullptr) {
    return ICON_NODETREE;
  }
  return tree_type->ui_icon;
}

static void node_space_blend_read_data(BlendDataReader *reader, SpaceLink *sl)
{
  SpaceNode *snode = reinterpret_cast<SpaceNode *>(sl);
  if (snode->gpd) {
    BLO_read_struct(reader, bGPdata, &snode->gpd);
    BLK_annotations_blend_read_data(reader, snode->gpd);
  }
  BLO_read_struct_list(reader, bNodeTreePath, &snode->treepath);
  snode->edittree = nullptr;
  snode->runtime = MEM_new<SpaceNode_Runtime>(__func__);
}

static void node_space_blend_write(BlendWriter *writer, SpaceLink *sl)
{
  SpaceNode *snode = reinterpret_cast<SpaceNode *>(sl);
  writer->write_struct_cast<SpaceNode>(snode, [](BlendStructWriter<SpaceNode> &struct_writer) {
    struct_writer.shallow_data.runtime = nullptr;
  });
  for (bNodeTreePath &path : snode->treepath) {
    writer->write_struct(&path);
  }
}

static void node_region_init(wmWindowManager * /*wm*/, ARegion *region)
{
  ED_region_header_init(region);
}

static void node_main_region_init(wmWindowManager * /*wm*/, ARegion *region)
{
  ui::view2d_region_reinit(&region->v2d, ui::V2D_COMMONVIEW_CUSTOM, region->winx, region->winy);
}

static void node_region_draw(const bContext * /*C*/, ARegion * /*region*/) {}

}  // namespace ed::space_node

void ED_spacetype_node()
{
  using namespace blinder::ed;
  using namespace blinder::ed::space_node;

  std::unique_ptr<SpaceType> st = std::make_unique<SpaceType>();
  ARegionType *art;

  st->spaceid = SPACE_NODE;
  STRNCPY_UTF8(st->name, "Node");
  st->struct_size = sizeof(SpaceNode);
  st->create = node_create;
  st->free = node_free;
  st->init = node_init;
  st->exit = node_exit;
  st->duplicate = node_duplicate;
  st->id_remap = node_id_remap;
  st->foreach_id = node_foreach_id;
  st->space_subtype_item_extend = node_space_subtype_item_extend;
  st->space_subtype_get = node_space_subtype_get;
  st->space_subtype_set = node_space_subtype_set;
  st->space_name_get = node_space_name_get;
  st->space_icon_get = node_space_icon_get;
  st->blend_read_data = node_space_blend_read_data;
  st->blend_write = node_space_blend_write;

  art = MEM_new_zeroed<ARegionType>("spacetype node region");
  art->regionid = RGN_TYPE_WINDOW;
  art->init = node_main_region_init;
  art->draw = node_region_draw;
  art->keymapflag = ED_KEYMAP_UI | ED_KEYMAP_VIEW2D;
  BLD_addhead(&st->regiontypes, art);

  art = MEM_new_zeroed<ARegionType>("spacetype node region");
  art->regionid = RGN_TYPE_HEADER;
  art->prefsizey = HEADERY;
  art->keymapflag = ED_KEYMAP_UI | ED_KEYMAP_HEADER;
  art->init = node_region_init;
  art->draw = node_region_draw;
  BLD_addhead(&st->regiontypes, art);

  art = MEM_new_zeroed<ARegionType>("spacetype node region");
  art->regionid = RGN_TYPE_UI;
  art->prefsizex = UI_SIDEBAR_PANEL_WIDTH;
  art->keymapflag = ED_KEYMAP_UI;
  art->init = node_region_init;
  art->draw = node_region_draw;
  BLD_addhead(&st->regiontypes, art);

  art = MEM_new_zeroed<ARegionType>("spacetype node region");
  art->regionid = RGN_TYPE_TOOLS;
  art->prefsizex = int(UI_TOOLBAR_WIDTH);
  art->keymapflag = ED_KEYMAP_UI;
  art->init = node_region_init;
  art->draw = node_region_draw;
  BLD_addhead(&st->regiontypes, art);

  art = MEM_new_zeroed<ARegionType>("spacetype node asset shelf region");
  art->regionid = RGN_TYPE_ASSET_SHELF;
  art->keymapflag = ED_KEYMAP_UI;
  art->draw = node_region_draw;
  BLD_addhead(&st->regiontypes, art);

  art = MEM_new_zeroed<ARegionType>("spacetype node asset shelf header region");
  art->regionid = RGN_TYPE_ASSET_SHELF_HEADER;
  art->prefsizey = HEADERY;
  art->keymapflag = ED_KEYMAP_UI;
  art->draw = node_region_draw;
  BLD_addhead(&st->regiontypes, art);

  BLK_spacetype_register(std::move(st));
}

}  // namespace blinder
