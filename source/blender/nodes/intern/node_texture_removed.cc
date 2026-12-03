/* SPDX-FileCopyrightText: 2005 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup nodes
 *
 * Texture node trees were removed. Callers in texture evaluation, sculpt, and
 * RNA still link these symbols. They do not register or execute a node tree.
 */

#include "DNA_node_types.h"
#include "DNA_texture_types.h"

#include "RE_texture.h"

#include "NOD_texture.h"

namespace blinder {

bke::bNodeTreeType *ntreeType_Texture = nullptr;

void ntreeTexCheckCyclics(bNodeTree * /*ntree*/) {}

bNodeTreeExec *ntreeTexBeginExecTree(bNodeTree * /*ntree*/)
{
  return nullptr;
}

void ntreeTexEndExecTree(bNodeTreeExec * /*exec*/) {}

int ntreeTexExecTree(bNodeTree * /*ntree*/,
                     TexResult * /*target*/,
                     const float /*co*/[3],
                     short /*thread*/,
                     const Tex * /*tex*/,
                     short /*which_output*/,
                     int /*cfra*/,
                     int /*preview*/,
                     MTex * /*mtex*/)
{
  return 0;
}

}  // namespace blinder
