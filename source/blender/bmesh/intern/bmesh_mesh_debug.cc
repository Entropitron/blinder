/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Evaluated mesh info printing function, to help track down differences output.
 *
 * Output from these functions can be evaluated as Python literals.
 * See `mesh_debug.cc` for the equivalent #Mesh functionality.
 */

#ifndef NDEBUG

#  include <cstdio>

#  include "MEM_guardedalloc.h"

#  include "BLK_customdata.hh"

#  include "bmesh.hh"

#  include "bmesh_mesh_debug.hh"

#  include "BLD_dynstr.hh"

namespace blinder {

char *BM_mesh_debug_info(BMesh *bm)
{
  DynStr *dynstr = BLD_dynstr_new();
  char *ret;

  const char *indent8 = "        ";

  BLD_dynstr_append(dynstr, "{\n");
  BLD_dynstr_appendf(dynstr, "    'ptr': '%p',\n", static_cast<void *>(bm));
  BLD_dynstr_appendf(dynstr, "    'totvert': %d,\n", bm->totvert);
  BLD_dynstr_appendf(dynstr, "    'totedge': %d,\n", bm->totedge);
  BLD_dynstr_appendf(dynstr, "    'totface': %d,\n", bm->totface);

  BLD_dynstr_append(dynstr, "    'vert_layers': (\n");
  CustomData_debug_info_from_layers(&bm->vdata, indent8, dynstr);
  BLD_dynstr_append(dynstr, "    ),\n");

  BLD_dynstr_append(dynstr, "    'edge_layers': (\n");
  CustomData_debug_info_from_layers(&bm->edata, indent8, dynstr);
  BLD_dynstr_append(dynstr, "    ),\n");

  BLD_dynstr_append(dynstr, "    'loop_layers': (\n");
  CustomData_debug_info_from_layers(&bm->ldata, indent8, dynstr);
  BLD_dynstr_append(dynstr, "    ),\n");

  BLD_dynstr_append(dynstr, "    'poly_layers': (\n");
  CustomData_debug_info_from_layers(&bm->pdata, indent8, dynstr);
  BLD_dynstr_append(dynstr, "    ),\n");

  BLD_dynstr_append(dynstr, "}\n");

  ret = BLD_dynstr_get_cstring(dynstr);
  BLD_dynstr_free(dynstr);
  return ret;
}

void BM_mesh_debug_print(BMesh *bm)
{
  char *str = BM_mesh_debug_info(bm);
  puts(str);
  fflush(stdout);
  MEM_delete(str);
}

}  // namespace blinder

#endif /* !NDEBUG */
