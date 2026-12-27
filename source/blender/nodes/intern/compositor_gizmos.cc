/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup nodes
 */

#include "BLD_node_types.h"

#include "BLK_node.hh"
#include "BLK_node_runtime.hh"

#include "NOD_compositor_gizmos.hh"

namespace blinder::nodes::gizmos {

bool node_has_gizmo(const bNode &node)
{
  return node.is_type("CompositorNodeBoxMask"_ustr) || node.is_type("CompositorNodeCrop"_ustr) ||
         node.is_type("CompositorNodeEllipseMask"_ustr) ||
         node.is_type("CompositorNodeGlare"_ustr) ||
         node.is_type("CompositorNodeCornerPin"_ustr) ||
         node.is_type("CompositorNodeSplit"_ustr) ||
         node.is_type("CompositorNodeTranslate"_ustr) ||
         node.is_type("CompositorNodeTransform"_ustr) ||
         node.is_type("CompositorNodeScale"_ustr) || node.is_type("CompositorNodeViewer"_ustr);
}

}  // namespace blinder::nodes::gizmos
