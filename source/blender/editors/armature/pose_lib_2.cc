/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edarmature
 *
 * Pose library operators. Asset loading was removed with the asset editor.
 */

#include "ED_screen.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "armature_intern.hh"

namespace blinder {

static wmOperatorStatus poselib_asset_cancelled(bContext * /*C*/, wmOperator * /*op*/)
{
  return OPERATOR_CANCELLED;
}

static wmOperatorStatus poselib_asset_invoke(bContext *C, wmOperator *op, const wmEvent * /*event*/)
{
  return poselib_asset_cancelled(C, op);
}

void POSELIB_OT_apply_pose_asset(wmOperatorType *ot)
{
  ot->name = "Apply Pose Asset";
  ot->description = "Apply the given Pose Action to the rig";
  ot->idname = "POSELIB_OT_apply_pose_asset";
  ot->exec = poselib_asset_cancelled;
  ot->poll = ED_operator_posemode;
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;
}

void POSELIB_OT_blend_pose_asset(wmOperatorType *ot)
{
  ot->name = "Blend Pose Asset";
  ot->description = "Blend the given Pose Action to the rig";
  ot->idname = "POSELIB_OT_blend_pose_asset";
  ot->invoke = poselib_asset_invoke;
  ot->poll = ED_operator_posemode;
  ot->flag = OPTYPE_REGISTER | OPTYPE_UNDO;
}

}  // namespace blinder
