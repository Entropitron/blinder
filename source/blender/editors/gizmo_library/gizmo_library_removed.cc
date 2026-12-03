/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edgizmolib
 *
 * The built-in gizmo shapes were removed. Registration is a no-op, and the
 * draw and snap helpers the viewport still calls do nothing.
 */

#include "ED_gizmo_library.hh"

namespace blender {

void ED_gizmotypes_arrow_3d() {}
void ED_gizmotypes_button_2d() {}
void ED_gizmotypes_cage_2d() {}
void ED_gizmotypes_cage_3d() {}
void ED_gizmotypes_dial_3d() {}
void ED_gizmotypes_move_3d() {}
void ED_gizmotypes_primitive_3d() {}
void ED_gizmotypes_blank_3d() {}
void ED_gizmotypes_snap_3d() {}

void ED_gizmo_draw_preset_box(const wmGizmo * /*gz*/, const float /*mat*/[4][4], int /*select_id*/)
{
}
void ED_gizmo_draw_preset_arrow(const wmGizmo * /*gz*/,
                                const float /*mat*/[4][4],
                                int /*axis*/,
                                int /*select_id*/)
{
}
void ED_gizmo_draw_preset_circle(const wmGizmo * /*gz*/,
                                 const float /*mat*/[4][4],
                                 int /*axis*/,
                                 int /*select_id*/)
{
}

void ED_gizmo_button2d_group_background(const bContext * /*C*/, wmGizmoGroup * /*gzgroup*/) {}

void ED_gizmo_arrow3d_set_ui_range(wmGizmo * /*gz*/, float /*min*/, float /*max*/) {}
void ED_gizmo_arrow3d_set_range_fac(wmGizmo * /*gz*/, float /*range_fac*/) {}
void ED_gizmo_arrow3d_reset_offset(wmGizmo * /*gz*/) {}

ed::transform::SnapObjectContext *ED_gizmotypes_snap_3d_context_ensure(Scene * /*scene*/,
                                                                       wmGizmo * /*gz*/)
{
  return nullptr;
}
void ED_gizmotypes_snap_3d_flag_set(wmGizmo * /*gz*/, int /*flag*/) {}
bool ED_gizmotypes_snap_3d_is_enabled(const wmGizmo * /*gz*/)
{
  return false;
}
void ED_gizmotypes_snap_3d_data_get(const bContext * /*C*/,
                                    wmGizmo * /*gz*/,
                                    float r_loc[3],
                                    float r_nor[3],
                                    int r_elem_index[3],
                                    eSnapMode *r_snap_elem)
{
  if (r_loc) {
    r_loc[0] = r_loc[1] = r_loc[2] = 0.0f;
  }
  if (r_nor) {
    r_nor[0] = r_nor[1] = r_nor[2] = 0.0f;
  }
  if (r_elem_index) {
    r_elem_index[0] = r_elem_index[1] = r_elem_index[2] = -1;
  }
  if (r_snap_elem) {
    *r_snap_elem = SCE_SNAP_TO_NONE;
  }
}

}  // namespace blender
