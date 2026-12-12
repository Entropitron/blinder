/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

namespace blinder {
struct bNode;
}

namespace blinder::compositor {

class Operation;
class Context;
class NodeOperation;

/* Returns an instance of a new NodeTreeOutputNodeOperation with the given parameters. See the
 * class for more information. */
NodeOperation *get_node_tree_output_node_operation(Context &context,
                                                   const bNode &node,
                                                   Operation &operation);

}  // namespace blinder::compositor
