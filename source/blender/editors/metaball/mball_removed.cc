/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edmeta
 *
 * Metaball editing was removed. Edit mode is refused by the object editor.
 * Adding a metaball still creates its element through the kernel. These
 * symbols remain so selection and undo still link.
 */

#include "BKE_undo_system.hh"

#include "ED_mball.hh"
#include "ED_select_utils.hh"

#include "WM_types.hh"

namespace blender {

void ED_operatortypes_metaball() {}
void ED_operatormacros_metaball() {}
void ED_keymap_metaball(wmKeyConfig * /*keyconf*/) {}

MetaElem *ED_mball_add_primitive(bContext * /*C*/,
                                 Object * /*obedit*/,
                                 bool /*obedit_is_new*/,
                                 float /*mat*/[4][4],
                                 float /*dia*/,
                                 int /*type*/)
{
  return nullptr;
}

Base *ED_mball_base_and_elem_from_select_buffer(Span<Base *> /*bases*/,
                                                const uint /*select_id*/,
                                                MetaElem **r_ml)
{
  if (r_ml) {
    *r_ml = nullptr;
  }
  return nullptr;
}

bool ED_mball_select_pick(bContext * /*C*/,
                          const int /*mval*/[2],
                          const SelectPick_Params & /*params*/)
{
  return false;
}
bool ED_mball_deselect_all_multi(bContext * /*C*/)
{
  return false;
}

void ED_mball_editmball_free(Object * /*obedit*/) {}
void ED_mball_editmball_make(Object * /*obedit*/) {}
void ED_mball_editmball_load(Object * /*obedit*/) {}

static bool mball_undo_poll(bContext * /*C*/)
{
  return false;
}
static bool mball_undo_encode(bContext * /*C*/, Main * /*bmain*/, UndoStep * /*us*/)
{
  return false;
}
static void mball_undo_decode(
    bContext * /*C*/, Main * /*bmain*/, UndoStep * /*us*/, eUndoStepDir /*dir*/, bool /*is_final*/)
{
}
static void mball_undo_free(UndoStep * /*us*/) {}

void ED_mball_undosys_type(UndoType *ut)
{
  ut->identifier = "EDIT_MBALL";
  ut->poll = mball_undo_poll;
  ut->step_encode = mball_undo_encode;
  ut->step_decode = mball_undo_decode;
  ut->step_free = mball_undo_free;
  ut->flags = UNDOTYPE_FLAG_NEED_CONTEXT_FOR_ENCODE;
  ut->step_size = sizeof(UndoStep);
}

}  // namespace blender
