/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup editors
 *
 * Point cloud editing was removed. Edit mode is refused by the object editor.
 * These symbols remain so viewport selection, snapping, and undo still link.
 */

#include "BLI_index_mask.hh"

#include "BKE_attribute.hh"
#include "BKE_report.hh"
#include "BKE_undo_system.hh"

#include "ED_pointcloud.hh"

#include "WM_types.hh"

namespace blender::ed::pointcloud {

void operatortypes_pointcloud() {}
void operatormacros_pointcloud() {}
void keymap_pointcloud(wmKeyConfig * /*keyconf*/) {}

static bool pointcloud_undo_poll(bContext * /*C*/)
{
  return false;
}
static bool pointcloud_undo_encode(bContext * /*C*/, Main * /*bmain*/, UndoStep * /*us*/)
{
  return false;
}
static void pointcloud_undo_decode(
    bContext * /*C*/, Main * /*bmain*/, UndoStep * /*us*/, eUndoStepDir /*dir*/, bool /*is_final*/)
{
}
static void pointcloud_undo_free(UndoStep * /*us*/) {}

void undosys_type_register(UndoType *ut)
{
  ut->identifier = "EDIT_POINT_CLOUD";
  ut->poll = pointcloud_undo_poll;
  ut->step_encode = pointcloud_undo_encode;
  ut->step_decode = pointcloud_undo_decode;
  ut->step_free = pointcloud_undo_free;
  ut->flags = UNDOTYPE_FLAG_NEED_CONTEXT_FOR_ENCODE;
  ut->step_size = sizeof(UndoStep);
}

VectorSet<PointCloud *> get_unique_editable_pointclouds(const bContext & /*C*/)
{
  return {};
}

void fill_selection_true(GMutableSpan /*selection*/) {}
void fill_selection_false(GMutableSpan /*selection*/, const IndexMask & /*mask*/) {}
void fill_selection_true(GMutableSpan /*selection*/, const IndexMask & /*mask*/) {}

bool has_anything_selected(const PointCloud & /*pointcloud*/)
{
  return false;
}

void select_all(PointCloud & /*pointcloud*/, int /*action*/) {}

bke::GSpanAttributeWriter ensure_selection_attribute(PointCloud & /*pointcloud*/,
                                                     bke::AttrType /*create_type*/)
{
  return {};
}

bool select_box(PointCloud & /*pointcloud*/,
                const ARegion & /*region*/,
                const float4x4 & /*projection*/,
                const rcti & /*rect*/,
                const eSelectOp /*sel_op*/)
{
  return false;
}

bool select_lasso(PointCloud & /*pointcloud*/,
                  const ARegion & /*region*/,
                  const float4x4 & /*projection*/,
                  const Span<int2> /*lasso_coords*/,
                  const eSelectOp /*sel_op*/)
{
  return false;
}

bool select_circle(PointCloud & /*pointcloud*/,
                   const ARegion & /*region*/,
                   const float4x4 & /*projection*/,
                   const int2 /*coord*/,
                   const float /*radius*/,
                   const eSelectOp /*sel_op*/)
{
  return false;
}

std::optional<FindClosestData> find_closest_point_to_screen_co(
    const ARegion & /*region*/,
    const Span<float3> /*positions*/,
    const float4x4 & /*projection*/,
    const IndexMask & /*points_mask*/,
    const float2 /*mouse_pos*/,
    const float /*radius*/,
    const FindClosestData & /*initial_closest*/)
{
  return std::nullopt;
}

IndexMask retrieve_selected_points(const PointCloud & /*pointcloud*/, IndexMaskMemory & /*memory*/)
{
  return {};
}

bool remove_selection(PointCloud & /*pointcloud*/)
{
  return false;
}

PointCloud *copy_selection(const PointCloud & /*src*/, const IndexMask & /*mask*/)
{
  return nullptr;
}

bool editable_pointcloud_in_edit_mode_poll(bContext * /*C*/)
{
  return false;
}

void POINTCLOUD_OT_attribute_set(wmOperatorType * /*ot*/) {}
void POINTCLOUD_OT_duplicate(wmOperatorType * /*ot*/) {}
void POINTCLOUD_OT_separate(wmOperatorType * /*ot*/) {}

wmOperatorStatus join_objects_exec(bContext * /*C*/, wmOperator *op)
{
  BKE_report(op->reports, RPT_ERROR, "Point cloud editing was removed");
  return OPERATOR_CANCELLED;
}

}  // namespace blender::ed::pointcloud
