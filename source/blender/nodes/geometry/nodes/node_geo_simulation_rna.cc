/* SPDX-FileCopyrightText: 2024 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup nodes
 *
 * RNA still describes simulation-zone socket items. The input and output
 * nodes are not registered, and their evaluation was removed.
 */

#include "NOD_geo_simulation.hh"
#include "NOD_geometry_nodes_lazy_function.hh"

#include "BLR_prototypes.hh"

#include "BLD_span.hh"

#include "BLO_read_write.hh"

namespace blinder {

namespace nodes {

StructRNA **SimulationItemsAccessor::item_srna = &BLR_SimulationStateItem;
int SimulationItemsAccessor::node_type = 0;

void SimulationItemsAccessor::blend_write_item(BlendWriter *writer, const ItemT &item)
{
  writer->write_string(item.name);
}

void SimulationItemsAccessor::blend_read_data_item(BlendDataReader *reader, ItemT &item)
{
  BLO_read_string(reader, &item.name);
}

std::unique_ptr<LazyFunction> get_simulation_output_lazy_function(
    const bNode & /*node*/, GeometryNodesLazyFunctionGraphInfo & /*own_lf_graph_info*/)
{
  return nullptr;
}

std::unique_ptr<LazyFunction> get_simulation_input_lazy_function(
    const bNodeTree & /*node_tree*/,
    const bNode & /*node*/,
    GeometryNodesLazyFunctionGraphInfo & /*own_lf_graph_info*/)
{
  return nullptr;
}

}  // namespace nodes

Span<NodeSimulationItem> NodeGeometrySimulationOutput::items_span() const
{
  return Span<NodeSimulationItem>(items, items_num);
}

MutableSpan<NodeSimulationItem> NodeGeometrySimulationOutput::items_span()
{
  return MutableSpan<NodeSimulationItem>(items, items_num);
}

}  // namespace blinder
