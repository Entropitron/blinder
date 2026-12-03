/* SPDX-FileCopyrightText: 2009 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "rna_internal.hh" /* own include */

#ifdef BLR_RUNTIME

#else

namespace blinder {

void BLR_api_material(StructRNA * /*srna*/)
{
  // FunctionRNA *func;
  // PropertyRNA *parm;
}

}  // namespace blinder

#endif
