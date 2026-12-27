/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edundo
 */

#include <cstring>

#include "ED_armature.hh"
#include "ED_curves.hh"
#include "ED_mesh.hh"
#include "ED_paint.hh"
#include "ED_text.hh"
#include "ED_undo.hh"

#include "undo_intern.hh"

/* Keep last */
#include "BLK_undo_system.hh"

namespace blinder {

void ED_undosys_type_init()
{
  /* Edit Modes */
  using namespace blinder::ed;
  BLK_undosys_type_append(ED_armature_undosys_type);
  BLK_undosys_type_append(ED_mesh_undosys_type);
  BLK_undosys_type_append(curves::undosys_type_register);

  /* Paint Modes */
  BLK_UNDOSYS_TYPE_IMAGE = BLK_undosys_type_append(ED_image_undosys_type);




  /* Text editor */

  /* Keep global undo last (as a fallback). */
  BLK_UNDOSYS_TYPE_MEMFILE = BLK_undosys_type_append(ED_memfile_undosys_type);
}

void ED_undosys_type_free()
{
  BLK_undosys_type_free_all();
}

}  // namespace blinder
