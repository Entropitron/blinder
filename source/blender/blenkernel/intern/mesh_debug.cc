/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Evaluated mesh info printing function, to help track down differences output.
 *
 * Output from these functions can be evaluated as Python literals.
 * See `bmesh_debug.c` for the equivalent #BMesh functionality.
 */

#ifndef NDEBUG

#  include <cstdio>

#  include "MEM_guardedalloc.h"

#  include "BLD_mesh_types.h"

#  include "BLK_customdata.hh"

#  include "BLK_mesh.hh"

#  include "BLD_dynstr.hh"

namespace blinder {

char *BLK_mesh_debug_info(const Mesh *mesh)
{
  DynStr *dynstr = BLD_dynstr_new();
  char *ret;

  const char *indent8 = "        ";

  BLD_dynstr_append(dynstr, "{\n");
  BLD_dynstr_appendf(dynstr, "    'ptr': '%p',\n", mesh);
  BLD_dynstr_appendf(dynstr, "    'totvert': %d,\n", mesh->verts_num);
  BLD_dynstr_appendf(dynstr, "    'totedge': %d,\n", mesh->edges_num);
  BLD_dynstr_appendf(dynstr, "    'totface': %d,\n", mesh->totface_legacy);
  BLD_dynstr_appendf(dynstr, "    'faces_num': %d,\n", mesh->faces_num);

  BLD_dynstr_appendf(dynstr, "    'runtime.deformed_only': %d,\n", mesh->runtime->deformed_only);
  BLD_dynstr_appendf(
      dynstr, "    'runtime->is_original_bmesh': %d,\n", mesh->runtime->is_original_bmesh);

  BLD_dynstr_append(dynstr, "    'vert_layers': (\n");
  CustomData_debug_info_from_layers(&mesh->vert_data, indent8, dynstr);
  BLD_dynstr_append(dynstr, "    ),\n");

  BLD_dynstr_append(dynstr, "    'edge_layers': (\n");
  CustomData_debug_info_from_layers(&mesh->edge_data, indent8, dynstr);
  BLD_dynstr_append(dynstr, "    ),\n");

  BLD_dynstr_append(dynstr, "    'loop_layers': (\n");
  CustomData_debug_info_from_layers(&mesh->corner_data, indent8, dynstr);
  BLD_dynstr_append(dynstr, "    ),\n");

  BLD_dynstr_append(dynstr, "    'poly_layers': (\n");
  CustomData_debug_info_from_layers(&mesh->face_data, indent8, dynstr);
  BLD_dynstr_append(dynstr, "    ),\n");

  BLD_dynstr_append(dynstr, "    'tessface_layers': (\n");
  CustomData_debug_info_from_layers(&mesh->fdata_legacy, indent8, dynstr);
  BLD_dynstr_append(dynstr, "    ),\n");

  BLD_dynstr_append(dynstr, "}\n");

  ret = BLD_dynstr_get_cstring(dynstr);
  BLD_dynstr_free(dynstr);
  return ret;
}

void BLK_mesh_debug_print(const Mesh *mesh)
{
  char *str = BLK_mesh_debug_info(mesh);
  puts(str);
  fflush(stdout);
  MEM_delete(str);
}

}  // namespace blinder

#endif /* !NDEBUG */
