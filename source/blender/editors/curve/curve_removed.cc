/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edcurve
 *
 * The curve and text edit operators were removed. Edit mode for legacy curves,
 * surfaces, and text is refused by the object editor. These symbols remain so
 * object, RNA, and undo code still link.
 */

#include <cstring>

#include "DNA_curve_types.h"
#include "DNA_object_types.h"

#include "BKE_context.hh"
#include "BLI_math_vector_c.hh"

#include "BKE_curve.hh"
#include "BKE_key.hh"
#include "BKE_main.hh"
#include "BKE_report.hh"
#include "BKE_undo_system.hh"

#include "ED_curve.hh"

#include "WM_api.hh"
#include "WM_types.hh"

namespace blender {

ListBaseT<Nurb> *object_editcurve_get(Object *ob)
{
  if (ob && ELEM(ob->type, OB_CURVES_LEGACY, OB_SURF)) {
    Curve *cu = id_cast<Curve *>(ob->data);
    if (cu->editnurb) {
      return &cu->editnurb->nurbs;
    }
  }
  return nullptr;
}

KeyBlock *ED_curve_get_edit_shape_key(const Curve *cu)
{
  if (cu == nullptr || cu->editnurb == nullptr || cu->key == nullptr) {
    return nullptr;
  }
  return BKE_keyblock_find_by_index(cu->key, cu->editnurb->shapenr - 1);
}

void ED_curve_editnurb_load(Main * /*bmain*/, Object * /*obedit*/) {}

void ED_curve_editnurb_make(Object * /*obedit*/) {}

void ED_curve_editnurb_free(Object *obedit)
{
  if (obedit == nullptr || !ELEM(obedit->type, OB_CURVES_LEGACY, OB_SURF)) {
    return;
  }
  Curve *cu = id_cast<Curve *>(obedit->data);
  if (cu->editnurb) {
    BKE_curve_editNurb_free(cu);
  }
}

bool ED_curve_editnurb_select_pick(bContext * /*C*/,
                                   const int /*mval*/[2],
                                   int /*dist_px*/,
                                   const SelectPick_Params & /*params*/)
{
  return false;
}

Nurb *ED_curve_add_nurbs_primitive(
    bContext * /*C*/, Object * /*obedit*/, float /*mat*/[4][4], int /*type*/, int /*newob*/)
{
  return nullptr;
}

bool ED_curve_nurb_select_check(const View3D * /*v3d*/, const Nurb * /*nu*/)
{
  return false;
}
int ED_curve_nurb_select_count(const View3D * /*v3d*/, const Nurb * /*nu*/)
{
  return 0;
}
bool ED_curve_nurb_select_all(const Nurb * /*nu*/)
{
  return false;
}
bool ED_curve_nurb_deselect_all(const Nurb * /*nu*/)
{
  return false;
}

wmOperatorStatus ED_curve_join_objects_exec(bContext * /*C*/, wmOperator *op)
{
  BKE_report(op->reports, RPT_ERROR, "Joining curves was removed with the curve editor");
  return OPERATOR_CANCELLED;
}

bool ED_curve_select_check(const View3D * /*v3d*/, const EditNurb * /*editnurb*/)
{
  return false;
}
bool ED_curve_deselect_all(EditNurb * /*editnurb*/)
{
  return false;
}
bool ED_curve_deselect_all_multi_ex(Span<Base *> /*bases*/)
{
  return false;
}
bool ED_curve_deselect_all_multi(bContext * /*C*/)
{
  return false;
}
bool ED_curve_select_all(EditNurb * /*editnurb*/)
{
  return false;
}
bool ED_curve_select_swap(EditNurb * /*editnurb*/, bool /*hide_handles*/)
{
  return false;
}
int ED_curve_select_count(const View3D * /*v3d*/, const EditNurb * /*editnurb*/)
{
  return 0;
}

void ED_curve_editfont_load(Object * /*obedit*/) {}
void ED_curve_editfont_make(Object * /*obedit*/) {}

void ED_curve_editfont_free(Object *obedit)
{
  if (obedit == nullptr || obedit->type != OB_FONT) {
    return;
  }
  Curve *cu = id_cast<Curve *>(obedit->data);
  if (cu->editfont) {
    BKE_curve_editfont_free(cu);
  }
}

void ED_text_to_object(bContext *C, const Text * /*text*/, bool /*split_lines*/)
{
  BKE_report(CTX_wm_reports(C), RPT_ERROR, "Converting text to a curve was removed");
}

void ED_curve_beztcpy(EditNurb * /*editnurb*/, BezTriple *dst, BezTriple *src, int count)
{
  if (dst != nullptr && src != nullptr && count > 0) {
    memcpy(dst, src, sizeof(BezTriple) * size_t(count));
  }
}

void ED_curve_bpcpy(EditNurb * /*editnurb*/, BPoint *dst, BPoint *src, int count)
{
  if (dst != nullptr && src != nullptr && count > 0) {
    memcpy(dst, src, sizeof(BPoint) * size_t(count));
  }
}

int ED_curve_updateAnimPaths(Main * /*bmain*/, Curve * /*cu*/)
{
  return 0;
}

bool ED_curve_active_center(Curve * /*cu*/, float center[3])
{
  if (center) {
    zero_v3(center);
  }
  return false;
}

bool ED_curve_editfont_select_pick(bContext * /*C*/,
                                   const int /*mval*/[2],
                                   const SelectPick_Params & /*params*/)
{
  return false;
}

void ED_operatortypes_curve() {}
void ED_operatormacros_curve() {}
void ED_keymap_curve(wmKeyConfig * /*keyconf*/) {}

static bool curve_undo_poll(bContext * /*C*/)
{
  return false;
}
static bool curve_undo_encode(bContext * /*C*/, Main * /*bmain*/, UndoStep * /*us*/)
{
  return false;
}
static void curve_undo_decode(
    bContext * /*C*/, Main * /*bmain*/, UndoStep * /*us*/, eUndoStepDir /*dir*/, bool /*is_final*/)
{
}
static void curve_undo_free(UndoStep * /*us*/) {}

void ED_curve_undosys_type(UndoType *ut)
{
  ut->identifier = "EDIT_CURVE";
  ut->poll = curve_undo_poll;
  ut->step_encode = curve_undo_encode;
  ut->step_decode = curve_undo_decode;
  ut->step_free = curve_undo_free;
  ut->flags = UNDOTYPE_FLAG_NEED_CONTEXT_FOR_ENCODE;
  ut->step_size = sizeof(UndoStep);
}

void ED_font_undosys_type(UndoType *ut)
{
  ut->identifier = "EDIT_FONT";
  ut->poll = curve_undo_poll;
  ut->step_encode = curve_undo_encode;
  ut->step_decode = curve_undo_decode;
  ut->step_free = curve_undo_free;
  ut->flags = UNDOTYPE_FLAG_NEED_CONTEXT_FOR_ENCODE;
  ut->step_size = sizeof(UndoStep);
}

}  // namespace blender
