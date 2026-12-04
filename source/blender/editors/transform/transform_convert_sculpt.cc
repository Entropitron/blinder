/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edtransform
 */

#include "MEM_guardedalloc.h"

#include "BLD_math_matrix_c.hh"
#include "BLD_math_rotation_c.hh"
#include "BLD_math_vector_c.hh"

#include "BLK_context.hh"
#include "BLK_layer.hh"
#include "BLK_lib_id.hh"
#include "BLK_object_types.hh"
#include "BLK_paint.hh"
#include "BLK_report.hh"

#ifdef WITH_SCULPT_PAINT
#  include "ED_sculpt.hh"
#endif

#include "transform.hh"
#include "transform_convert.hh"

namespace blinder::ed::transform {

/* -------------------------------------------------------------------- */
/** \name Sculpt Transform Creation
 * \{ */

static void createTransSculpt(bContext *C, TransInfo *t)
{
  TransData *td;
  TransDataExtension *td_ext;

#  ifndef WITH_SCULPT_PAINT
  (void)C;
#  endif

  Scene *scene = t->scene;
  if (!BLK_id_is_editable(t->bmain, &scene->id)) {
    BLK_report(t->reports, RPT_ERROR, "Cannot create transform on linked data");
    return;
  }

  BLK_view_layer_synced_ensure(*t->bmain, t->scene, t->view_layer);
  Object &ob = *BLK_view_layer_active_object_get(t->view_layer);
  SculptSession &ss = *ob.runtime->sculpt_session;

  /* Avoid editing locked shapes. */
#  ifdef WITH_SCULPT_PAINT
  if (t->mode != TFM_DUMMY && !sculpt_paint::shape_key_check(ob, t->reports)) {
    return;
  }
#  endif

  {
    BLD_assert(t->data_container_len == 1);
    TransDataContainer *tc = t->data_container;
    tc->data_len = 1;
    tc->is_active = true;
    td = tc->data = MEM_new_zeroed<TransData>(__func__);
    td_ext = tc->data_ext = MEM_new_zeroed<TransDataExtension>(__func__);
  }

  td->flag = TD_SELECTED;
  copy_v3_v3(td->center, ss.pivot_pos);
  mul_m4_v3(ob.object_to_world().ptr(), td->center);

  td->loc = ss.pivot_pos;
  copy_v3_v3(td->iloc, ss.pivot_pos);

  float obmat_inv[3][3];
  copy_m3_m4(obmat_inv, ob.object_to_world().ptr());
  invert_m3(obmat_inv);

  td_ext->rot = nullptr;
  td_ext->rotAxis = nullptr;
  td_ext->rotAngle = nullptr;
  td_ext->quat = ss.pivot_rot;
  copy_m4_m4(td_ext->obmat, ob.object_to_world().ptr());
  copy_m3_m3(td_ext->l_smtx, obmat_inv);
  copy_m3_m4(td_ext->r_mtx, ob.object_to_world().ptr());
  copy_m3_m3(td_ext->r_smtx, obmat_inv);

  copy_qt_qt(td_ext->iquat, ss.pivot_rot);
  td_ext->rotOrder = ROT_MODE_QUAT;

  ss.pivot_scale[0] = 1.0f;
  ss.pivot_scale[1] = 1.0f;
  ss.pivot_scale[2] = 1.0f;
  td_ext->scale = ss.pivot_scale;
  copy_v3_v3(ss.init_pivot_scale, ss.pivot_scale);
  copy_v3_v3(td_ext->iscale, ss.init_pivot_scale);

  copy_m3_m3(td->smtx, obmat_inv);
  copy_m3_m4(td->mtx, ob.object_to_world().ptr());
  copy_m3_m4(td->axismtx, ob.object_to_world().ptr());
  normalize_m3(td->axismtx);

  BLD_assert(!(t->options & CTX_PAINT_CURVE));
#  ifdef WITH_SCULPT_PAINT
  sculpt_paint::init_transform(C, ob, t->mval, t->undo_name);
#  endif
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Recalc Data object
 * \{ */

static void recalcData_sculpt(TransInfo *t)
{
  BLK_view_layer_synced_ensure(*t->bmain, t->scene, t->view_layer);
  Object *ob = BLK_view_layer_active_object_get(t->view_layer);

#  ifdef WITH_SCULPT_PAINT
  if (t->state == TRANS_CANCEL) {
    sculpt_paint::cancel_modal_transform(t->context, *ob);
  }
  else {
    sculpt_paint::update_modal_transform(t->context, *ob);
  }
#  else
  (void)ob;
#  endif
}

static void special_aftertrans_update__sculpt(bContext *C, TransInfo *t)
{
  Scene *scene = t->scene;
  if (!BLK_id_is_editable(t->bmain, &scene->id)) {
    /* `sculpt_paint::init_transform` was not called in this case. */
    return;
  }

  BLK_view_layer_synced_ensure(*t->bmain, t->scene, t->view_layer);
  Object *ob = BLK_view_layer_active_object_get(t->view_layer);
  BLD_assert(!(t->options & CTX_PAINT_CURVE));
#  ifdef WITH_SCULPT_PAINT
  sculpt_paint::end_transform(C, *ob);
#  else
  (void)C;
  (void)ob;
#  endif
}

/** \} */

TransConvertTypeInfo TransConvertType_Sculpt = {
    /*flags*/ 0,
    /*create_trans_data*/ createTransSculpt,
    /*recalc_data*/ recalcData_sculpt,
    /*special_aftertrans_update*/ special_aftertrans_update__sculpt,
};

}  // namespace blinder::ed::transform
