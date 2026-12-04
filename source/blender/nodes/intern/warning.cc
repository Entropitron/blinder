/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup nodes
 */

#include "BLDT_translation.hh"

#include "BLK_report.hh"

#include "BLD_node_types.h"

#include "NOD_warning.hh"

#include "BLR_access.hh"
#include "BLR_enum_types.hh"

#include "UI_resources.hh"

namespace blinder::nodes {

NodeWarning::NodeWarning(const Report &report)
{
  switch (report.type) {
    case RPT_ERROR:
      this->type = NodeWarningType::Error;
      break;
    default:
      this->type = NodeWarningType::Info;
      break;
  }
  this->message = report.message;
}

int node_warning_type_icon(const NodeWarningType type)
{
  switch (type) {
    case NodeWarningType::Error:
      return ICON_STATUS_ERROR_FILLED;
    case NodeWarningType::Warning:
      return ICON_STATUS_WARNING_FILLED;
    case NodeWarningType::Info:
      return ICON_STATUS_INFO_FILLED;
  }
  BLD_assert_unreachable();
  return ICON_STATUS_ERROR_FILLED;
}

int node_warning_type_severity(const NodeWarningType type)
{
  switch (type) {
    case NodeWarningType::Error:
      return 3;
    case NodeWarningType::Warning:
      return 2;
    case NodeWarningType::Info:
      return 1;
  }
  BLD_assert_unreachable();
  return 0;
}

StringRefNull node_warning_type_name(const NodeWarningType type)
{
  const char *name = nullptr;
  BLR_enum_name_gettexted(
      rna_enum_node_warning_type_items, int(type), BLDT_I18NCONTEXT_DEFAULT, &name);
  BLD_assert(name);
  return name;
}

bool warning_is_propagated(const NodeWarningPropagation propagation,
                           const NodeWarningType warning_type)
{
  switch (propagation) {
    case NODE_WARNING_PROPAGATION_ALL:
      return true;
    case NODE_WARNING_PROPAGATION_NONE:
      return false;
    case NODE_WARNING_PROPAGATION_ONLY_ERRORS:
      return warning_type == NodeWarningType::Error;
    case NODE_WARNING_PROPAGATION_ONLY_ERRORS_AND_WARNINGS:
      return ELEM(warning_type, NodeWarningType::Error, NodeWarningType::Warning);
  }
  BLD_assert_unreachable();
  return true;
}

}  // namespace blinder::nodes
