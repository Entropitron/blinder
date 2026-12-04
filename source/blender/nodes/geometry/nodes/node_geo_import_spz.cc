/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "node_geometry_util.hh"

#include "BLDT_translation.hh"

namespace blinder::nodes::node_geo_import_spz {

static void node_declare(NodeDeclarationBuilder &b)
{
  b.add_input<decl::String>("Path"_ustr)
      .subtype(PROP_FILEPATH)
      .path_filter("*.spz")
      .optional_label()
      .description("Path to a SPZ file");

  b.add_output<decl::Geometry>("Points"_ustr);
}

static void node_geo_exec(GeoNodeExecParams params)
{
  params.error_message_add(NodeWarningType::Error, TIP_("SPZ import was removed from Blinder"));
  params.set_default_remaining_outputs();
}

static void node_register()
{
  static bke::bNodeType ntype;

  geo_node_type_base(&ntype, "GeometryNodeImportSPZ"_ustr);
  ntype.ui_name = "Import SPZ";
  ntype.ui_description = "SPZ import was removed from Blinder";
  ntype.nclass = NODE_CLASS_INPUT;
  ntype.geometry_node_execute = node_geo_exec;
  ntype.declare = node_declare;

  bke::node_register_type(ntype);
}
NOD_REGISTER_NODE(node_register)

}  // namespace blinder::nodes::node_geo_import_spz
