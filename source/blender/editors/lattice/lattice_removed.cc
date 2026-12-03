/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edlattice
 *
 * Lattice editing was removed. Edit mode is refused by the object editor.
 * These symbols remain so selection, shape keys, and undo still link.
 */

#include "BKE_undo_system.hh"

#include "ED_lattice.hh"
#include "ED_select_utils.hh"

#include "WM_types.hh"

namespace blender {

void ED_operatortypes_lattice() {}
void ED_keymap_lattice(wmKeyConfig * /*keyconf*/) {}

KeyBlock *ED_lattice_get_edit_shape_key(const Lattice * /*latt*/)
{
  return nullptr;
}

bool ED_lattice_flags_set(Object * /*obedit*/, int /*flag*/)
{
  return false;
}
bool ED_lattice_select_pick(bContext * /*C*/,
                            const int /*mval*/[2],
                            const SelectPick_Params & /*params*/)
{
  return false;
}
bool ED_lattice_deselect_all_multi(bContext * /*C*/)
{
  return false;
}

static bool lattice_undo_poll(bContext * /*C*/)
{
  return false;
}
static bool lattice_undo_encode(bContext * /*C*/, Main * /*bmain*/, UndoStep * /*us*/)
{
  return false;
}
static void lattice_undo_decode(
    bContext * /*C*/, Main * /*bmain*/, UndoStep * /*us*/, eUndoStepDir /*dir*/, bool /*is_final*/)
{
}
static void lattice_undo_free(UndoStep * /*us*/) {}

void ED_lattice_undosys_type(UndoType *ut)
{
  ut->identifier = "EDIT_LATTICE";
  ut->poll = lattice_undo_poll;
  ut->step_encode = lattice_undo_encode;
  ut->step_decode = lattice_undo_decode;
  ut->step_free = lattice_undo_free;
  ut->flags = UNDOTYPE_FLAG_NEED_CONTEXT_FOR_ENCODE;
  ut->step_size = sizeof(UndoStep);
}

}  // namespace blender
