/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup blenloader
 *
 * startup.blend is 5.1 subversion 16, so only later 5.1 versioning remains.
 */

#define BLD_DEPRECATED_ALLOW

#include "BLD_ID.h"

#include "MEM_guardedalloc.h"

#include "BLD_brush_enums.h"
#include "BLD_brush_types.h"
#include "BLD_material_types.h"
#include "BLD_mesh_types.h"
#include "BLD_node_types.h"
#include "BLD_scene_types.h"

#include "BLD_listbase.hh"
#include "BLD_string.hh"

#include "BLK_attribute_legacy_convert.hh"
#include "BLK_main.hh"
#include "BLK_node.hh"
#include "BLK_node_legacy_types.hh"
#include "BLK_node_runtime.hh"
#include "BLK_tracking.hh"

#include "readfile.hh"

#include "versioning_common.hh"

namespace blinder {

static void version_string_to_curves_node_inputs(bNodeTree &tree, bNode &node)
{
  if (!node.storage) {
    return;
  }
  auto &storage = *reinterpret_cast<NodeGeometryStringToCurves *>(node.storage);
  if (!blinder::bke::node_find_socket(node, SOCK_IN, "Font"_ustr)) {
    bNodeSocket &socket = version_node_add_socket(tree, node, SOCK_IN, "NodeSocketFont", "Font");
    socket.default_value_typed<bNodeSocketValueFont>()->value = reinterpret_cast<VFont *>(node.id);
    node.id = nullptr;
  }
  if (!blinder::bke::node_find_socket(node, SOCK_IN, "Overflow"_ustr)) {
    bNodeSocket &socket = version_node_add_socket(
        tree, node, SOCK_IN, "NodeSocketMenu", "Overflow");
    socket.default_value_typed<bNodeSocketValueMenu>()->value = storage.overflow;
  }
  if (!blinder::bke::node_find_socket(node, SOCK_IN, "Align X"_ustr)) {
    bNodeSocket &socket = version_node_add_socket(
        tree, node, SOCK_IN, "NodeSocketMenu", "Align X");
    socket.default_value_typed<bNodeSocketValueMenu>()->value = storage.align_x;
  }
  if (!blinder::bke::node_find_socket(node, SOCK_IN, "Align Y"_ustr)) {
    bNodeSocket &socket = version_node_add_socket(
        tree, node, SOCK_IN, "NodeSocketMenu", "Align Y");
    socket.default_value_typed<bNodeSocketValueMenu>()->value = storage.align_y;
  }
  if (!blinder::bke::node_find_socket(node, SOCK_IN, "Pivot Point"_ustr)) {
    bNodeSocket &socket = version_node_add_socket(
        tree, node, SOCK_IN, "NodeSocketMenu", "Pivot Point");
    socket.default_value_typed<bNodeSocketValueMenu>()->value = storage.pivot_mode;
  }
}

static void do_version_render_layers_node_albedo_normal_swap(bNode &node)
{
  bNodeSocket *socket_denoise_normal = nullptr;
  bNodeSocket *socket_denoise_albedo = nullptr;
  for (bNodeSocket &socket : node.outputs) {
    if (STREQ(socket.identifier, "Denoising Normal")) {
      socket_denoise_normal = &socket;
    }
    if (STREQ(socket.identifier, "Denoising Albedo")) {
      socket_denoise_albedo = &socket;
    }
  }
  if (socket_denoise_albedo && socket_denoise_normal) {
    BLD_listbase_swaplinks(&node.outputs, socket_denoise_normal, socket_denoise_albedo);
  }
}

static void free_compositor_forward_compatibility_storage(bNode &node)
{
  if (!node.storage) {
    return;
  }

  switch (node.type_legacy) {
    case CMP_NODE_BOKEHIMAGE:
      MEM_delete(static_cast<NodeBokehImage *>(node.storage));
      break;
    case CMP_NODE_MASK:
      MEM_delete(static_cast<NodeMask *>(node.storage));
      break;
    case CMP_NODE_ANTIALIASING:
      MEM_delete(static_cast<NodeAntiAliasingData *>(node.storage));
      break;
    case CMP_NODE_VECBLUR:
      MEM_delete(static_cast<NodeBlurData *>(node.storage));
      break;
    case CMP_NODE_CHROMA_MATTE:
    case CMP_NODE_COLOR_MATTE:
    case CMP_NODE_DIFF_MATTE:
    case CMP_NODE_LUMA_MATTE:
      MEM_delete(static_cast<NodeChroma *>(node.storage));
      break;
    case CMP_NODE_COLORCORRECTION:
      MEM_delete(static_cast<NodeColorCorrection *>(node.storage));
      break;
    case CMP_NODE_MASK_BOX:
      MEM_delete(static_cast<NodeBoxMask *>(node.storage));
      break;
    case CMP_NODE_MASK_ELLIPSE:
      MEM_delete(static_cast<NodeEllipseMask *>(node.storage));
      break;
    case CMP_NODE_SUNBEAMS_DEPRECATED:
      MEM_delete(static_cast<NodeSunBeams *>(node.storage));
      break;
    case CMP_NODE_DBLUR:
      MEM_delete(static_cast<NodeDBlurData *>(node.storage));
      break;
    case CMP_NODE_BILATERALBLUR:
      MEM_delete(static_cast<NodeBilateralBlurData *>(node.storage));
      break;
    case CMP_NODE_CROP:
      MEM_delete(static_cast<NodeTwoXYs *>(node.storage));
      break;
    case CMP_NODE_COLORBALANCE:
      MEM_delete(static_cast<NodeColorBalance *>(node.storage));
      break;
    default:
      return;
  }

  node.storage = nullptr;
}

static void convert_brush_flags_to_type(Brush &brush)
{
  constexpr eBrushFlags BRUSH_AIRBRUSH = eBrushFlags(1 << 0);
  if (brush.flag & BRUSH_AIRBRUSH) {
    brush.flag &= ~BRUSH_AIRBRUSH;
    brush.stroke_method = BRUSH_STROKE_AIRBRUSH;
  }
  else if (brush.flag & BRUSH_UNUSED_2) {
    brush.flag &= ~BRUSH_UNUSED_2;
    brush.stroke_method = BRUSH_STROKE_ANCHORED;
  }
  else if (brush.flag & BRUSH_UNUSED_3) {
    brush.flag &= ~BRUSH_UNUSED_3;
    brush.stroke_method = BRUSH_STROKE_SPACE;
  }
  else if (brush.flag & BRUSH_UNUSED_4) {
    brush.flag &= ~BRUSH_UNUSED_4;
    brush.stroke_method = BRUSH_STROKE_DRAG_DOT;
  }
  else if (brush.flag & BRUSH_UNUSED_5) {
    brush.flag &= ~BRUSH_UNUSED_5;
    brush.stroke_method = BRUSH_STROKE_LINE;
  }
  else if (brush.flag & BRUSH_UNUSED_6) {
    brush.flag &= ~BRUSH_UNUSED_6;
    brush.stroke_method = BRUSH_STROKE_CURVE;
  }
  else {
    brush.stroke_method = BRUSH_STROKE_DOTS;
  }
}

void do_versions_after_linking_501(FileData * /*fd*/, Main *bmain)
{
  if (!MAIN_VERSION_FILE_ATLEAST(bmain, 501, 24)) {
    for (Brush &brush : bmain->brushes) {
      if (BrushGpencilSettings *settings = brush.gpencil_settings) {
        if (Material *material = settings->material) {
          SET_FLAG_FROM_TEST(settings->flag2,
                             (material->gp_style->flag & GP_MATERIAL_STROKE_SHOW) != 0,
                             GP_BRUSH_USE_STROKE);
          SET_FLAG_FROM_TEST(settings->flag2,
                             (material->gp_style->flag & GP_MATERIAL_FILL_SHOW) != 0,
                             GP_BRUSH_USE_FILL);
        }
        else {
          settings->flag2 |= GP_BRUSH_USE_STROKE;
          settings->flag2 &= ~GP_BRUSH_USE_FILL;
        }
      }
    }
    for (Material &material : bmain->materials) {
      if (material.gp_style == nullptr) {
        continue;
      }
      MaterialGPencilStyle &gp_style = *material.gp_style;
      if ((gp_style.flag & GP_MATERIAL_STROKE_SHOW) == 0) {
        gp_style.stroke_rgba[3] = 0.0f;
      }
      if ((gp_style.flag & GP_MATERIAL_FILL_SHOW) == 0) {
        gp_style.fill_rgba[3] = 0.0f;
      }
    }
  }
}

void blo_do_versions_501(FileData * /*fd*/, Library * /*lib*/, Main *bmain)
{
  /* Always free compositor forward-compat storage; write-time reallocates it. */
  FOREACH_NODETREE_BEGIN (bmain, node_tree, id) {
    if (node_tree->type == NTREE_COMPOSIT) {
      for (bNode &node : node_tree->nodes) {
        if (ELEM(node.type_legacy, CMP_NODE_IMAGE, CMP_NODE_R_LAYERS)) {
          for (bNodeSocket &socket : node.outputs) {
            if (socket.storage) {
              MEM_delete_void(socket.storage);
              socket.storage = nullptr;
            }
          }
        }
      }
    }
  }
  FOREACH_NODETREE_END;

  if (!MAIN_VERSION_FILE_ATLEAST(bmain, 501, 17)) {
    FOREACH_NODETREE_BEGIN (bmain, node_tree, id) {
      if (node_tree->type == NTREE_COMPOSIT) {
        for (bNode &node : node_tree->nodes) {
          if (node.type_legacy == CMP_NODE_MOVIEDISTORTION) {
            if (node.storage) {
              BLK_tracking_distortion_free(static_cast<MovieDistortion *>(node.storage));
            }
            node.storage = nullptr;
          }
        }
      }
    }
    FOREACH_NODETREE_END;
  }

  if (!MAIN_VERSION_FILE_ATLEAST(bmain, 501, 18)) {
    FOREACH_NODETREE_BEGIN (bmain, tree, id) {
      if (tree->type == NTREE_GEOMETRY) {
        for (bNode &node : tree->nodes) {
          if (node.type_legacy == GEO_NODE_STRING_TO_CURVES) {
            version_string_to_curves_node_inputs(*tree, node);
          }
        }
      }
    }
    FOREACH_NODETREE_END;
  }

  if (!MAIN_VERSION_FILE_ATLEAST(bmain, 501, 19)) {
    for (Mesh &mesh : bmain->meshes) {
      bke::mesh_convert_customdata_to_storage(mesh);
    }
  }

  if (!MAIN_VERSION_FILE_ATLEAST(bmain, 501, 21)) {
    FOREACH_NODETREE_BEGIN (bmain, node_tree, id) {
      if (node_tree->type == NTREE_COMPOSIT) {
        for (bNode &node : node_tree->nodes) {
          if (node.type_legacy == CMP_NODE_R_LAYERS) {
            do_version_render_layers_node_albedo_normal_swap(node);
          }
        }
      }
    }
    FOREACH_NODETREE_END;
  }

  if (!MAIN_VERSION_FILE_ATLEAST(bmain, 501, 22)) {
    FOREACH_NODETREE_BEGIN (bmain, node_tree, id) {
      if (node_tree->type == NTREE_COMPOSIT) {
        for (bNode &node : node_tree->nodes) {
          free_compositor_forward_compatibility_storage(node);
        }
      }
    }
    FOREACH_NODETREE_END;
  }

  if (!MAIN_VERSION_FILE_ATLEAST(bmain, 501, 23)) {
    for (Brush &brush : bmain->brushes) {
      convert_brush_flags_to_type(brush);
    }
  }

  if (!MAIN_VERSION_FILE_ATLEAST(bmain, 501, 24)) {
    FOREACH_NODETREE_BEGIN (bmain, node_tree, id) {
      if (node_tree->type == NTREE_COMPOSIT) {
        node_tree->flag &= ~NTREE_VIEWER_BORDER;
      }
    }
    FOREACH_NODETREE_END;
  }

  if (!MAIN_VERSION_FILE_ATLEAST(bmain, 501, 25)) {
    for (Scene &scene : bmain->scenes) {
      scene.eevee.direct_light_intensity = 1.0f;
      scene.eevee.indirect_light_intensity = 1.0f;
    }
  }

  if (!MAIN_VERSION_FILE_ATLEAST(bmain, 501, 27)) {
    for (Scene &scene : bmain->scenes) {
      if (scene.toolsettings) {
        const short snap_geom_old = SCE_SNAP_TO_VERTEX | SCE_SNAP_TO_EDGE | SCE_SNAP_TO_FACE |
                                    SCE_SNAP_TO_EDGE_MIDPOINT | SCE_SNAP_TO_EDGE_PERPENDICULAR;
        static_assert(snap_geom_old == 63);
        if (scene.toolsettings->snap_mode_tools == snap_geom_old) {
          scene.toolsettings->snap_mode_tools = SCE_SNAP_TO_GEOM;
        }
      }
    }
  }
}

}  // namespace blinder
