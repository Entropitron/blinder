/* SPDX-FileCopyrightText: 2019 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#include "intern/eval/deg_eval_runtime_backup_modifier.h"

#include "BLD_modifier_types.h"

namespace blinder::deg {

ModifierDataBackup::ModifierDataBackup(ModifierData *modifier_data)
    : type(modifier_data->type), runtime(modifier_data->runtime)
{
}

}  // namespace blinder::deg
