/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup nodes
 *
 * RNA still describes GeometryNodeFieldToGrid socket items. The node itself
 * is not registered.
 */

#include "NOD_geo_field_to_grid.hh"

#include "BLR_prototypes.hh"

#include "BLO_read_write.hh"

namespace blinder::nodes {

StructRNA **FieldToGridItemsAccessor::item_srna = &BLR_GeometryNodeFieldToGridItem;
int FieldToGridItemsAccessor::node_type = 0;

void FieldToGridItemsAccessor::blend_write_item(BlendWriter *writer, const ItemT &item)
{
  writer->write_string(item.name);
}

void FieldToGridItemsAccessor::blend_read_data_item(BlendDataReader *reader, ItemT &item)
{
  BLO_read_string(reader, &item.name);
}

}  // namespace blinder::nodes
