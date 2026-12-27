/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup edtransform
 *
 * Headless stubs for interactive 2D/3D transform gizmos and cursor drawing.
 */

#include "WM_types.hh"

#include "ED_transform.hh"

#include "transform.hh"
#include "transform_draw_cursors.hh"
#include "transform_gizmo.hh"

namespace blinder::ed::transform {

static bool gizmo_stub_poll(const bContext * /*C*/, wmGizmoGroupType * /*gzgt*/)
{
  return false;
}

static void gizmo_stub_setup(const bContext * /*C*/, wmGizmoGroup * /*gzgroup*/) {}

static void gizmo_stub_group_init(wmGizmoGroupType *gzgt, const char *name, const char *idname)
{
  gzgt->name = name;
  gzgt->idname = idname;
  gzgt->poll = gizmo_stub_poll;
  gzgt->setup = gizmo_stub_setup;
}

void VIEW3D_GGT_xform_gizmo(wmGizmoGroupType *gzgt)
{
  gizmo_stub_group_init(gzgt, "Transform Gizmo", "VIEW3D_GGT_xform_gizmo");
}

void VIEW3D_GGT_xform_gizmo_context(wmGizmoGroupType *gzgt)
{
  gizmo_stub_group_init(gzgt, "Transform Gizmo Context", "VIEW3D_GGT_xform_gizmo_context");
}

void VIEW3D_GGT_xform_cage(wmGizmoGroupType *gzgt)
{
  gizmo_stub_group_init(gzgt, "Transform Cage", "VIEW3D_GGT_xform_cage");
}

void VIEW3D_GGT_xform_shear(wmGizmoGroupType *gzgt)
{
  gizmo_stub_group_init(gzgt, "Transform Shear", "VIEW3D_GGT_xform_shear");
}

void VIEW3D_GGT_xform_extrude(wmGizmoGroupType *gzgt)
{
  gizmo_stub_group_init(gzgt, "Transform Extrude", "VIEW3D_GGT_xform_extrude");
}

void ED_widgetgroup_gizmo2d_xform_callbacks_set(wmGizmoGroupType *gzgt)
{
  gzgt->poll = gizmo_stub_poll;
  gzgt->setup = gizmo_stub_setup;
}

void ED_widgetgroup_gizmo2d_xform_no_cage_callbacks_set(wmGizmoGroupType *gzgt)
{
  gzgt->poll = gizmo_stub_poll;
  gzgt->setup = gizmo_stub_setup;
}

void ED_widgetgroup_gizmo2d_resize_callbacks_set(wmGizmoGroupType *gzgt)
{
  gzgt->poll = gizmo_stub_poll;
  gzgt->setup = gizmo_stub_setup;
}

void ED_widgetgroup_gizmo2d_rotate_callbacks_set(wmGizmoGroupType *gzgt)
{
  gzgt->poll = gizmo_stub_poll;
  gzgt->setup = gizmo_stub_setup;
}

int calc_gizmo_stats(const bContext * /*C*/,
                     const TransformCalcParams * /*params*/,
                     TransformBounds * /*tbounds*/,
                     RegionView3D * /*rv3d*/)
{
  return 0;
}

void gizmo_prepare_mat(const bContext * /*C*/,
                       RegionView3D * /*rv3d*/,
                       const TransformBounds * /*tbounds*/)
{
}

void gizmo_xform_message_subscribe(wmGizmoGroup * /*gzgroup*/,
                                   wmMsgBus * /*mbus*/,
                                   Scene * /*scene*/,
                                   bScreen * /*screen*/,
                                   ScrArea * /*area*/,
                                   ARegion * /*region*/,
                                   void (*/*type_fn*/)(wmGizmoGroupType *))
{
}

bool calc_pivot_pos(const bContext * /*C*/, const short /*pivot_type*/, float r_pivot_pos[3])
{
  r_pivot_pos[0] = 0.0f;
  r_pivot_pos[1] = 0.0f;
  r_pivot_pos[2] = 0.0f;
  return false;
}

void transform_gizmo_3d_model_from_constraint_and_mode_init(TransInfo * /*t*/) {}
void transform_gizmo_3d_model_from_constraint_and_mode_set(TransInfo * /*t*/) {}
void transform_gizmo_3d_model_from_constraint_and_mode_restore(TransInfo * /*t*/) {}

bool transform_draw_cursor_poll(bContext * /*C*/)
{
  return false;
}

void transform_draw_cursor_draw(bContext * /*C*/,
                                const int2 & /*xy*/,
                                const float2 & /*tilt*/,
                                void * /*customdata*/)
{
}

}  // namespace blinder::ed::transform
