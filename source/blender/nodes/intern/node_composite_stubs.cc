/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup nodes
 *
 * Symbols the compositor node library normally provides. The headless preset compiles that
 * library out, so these keep RNA and the node editor linkable. Compositor nodes are not
 * registered and do not execute.
 */

#include "BLI_path_utils.hh"
#include "BLI_string_ref.hh"
#include "BLI_string_utils.hh"

#include "BKE_node.hh"

#include "NOD_common.hh"
#include "NOD_composite.hh"
#include "NOD_compositor_file_output.hh"
#include "NOD_register.hh"

#include "node_composite_util.hh"

namespace blender {

void register_compositor_nodes() {}

void register_node_type_cmp_custom_group(bke::bNodeType *ntype)
{
  if (ntype->poll == nullptr) {
    ntype->poll = cmp_node_poll_default;
  }
  if (ntype->insert_link == nullptr) {
    ntype->insert_link = node_insert_link_default;
  }
  ntype->declare = nodes::node_group_declare;
}

void ntreeCompositCryptomatteSyncFromAdd(bNode * /*node*/) {}

void ntreeCompositCryptomatteSyncFromRemove(bNode * /*node*/) {}

void ntreeCompositCryptomatteAddSocket(bNode * /*node*/) {}

bool ntreeCompositCryptomatteRemoveSocket(bNode * /*node*/)
{
  return false;
}

void ntreeCompositCryptomatteLayerPrefix(const bNode * /*node*/,
                                         char *r_prefix,
                                         size_t prefix_maxncpy)
{
  if (prefix_maxncpy > 0) {
    r_prefix[0] = '\0';
  }
}

void ntreeCompositCryptomatteUpdateLayerNames(bNode * /*node*/) {}

CryptomatteSession *ntreeCompositCryptomatteSession(bNode * /*node*/)
{
  return nullptr;
}

namespace nodes {

StructRNA **FileOutputItemsAccessor::item_srna = nullptr;

std::string FileOutputItemsAccessor::validate_name(const StringRef name)
{
  char file_name[FILE_MAX] = "";
  STRNCPY(file_name, name.data());
  BLI_path_make_safe(file_name);
  return file_name;
}

}  // namespace nodes

}  // namespace blender
