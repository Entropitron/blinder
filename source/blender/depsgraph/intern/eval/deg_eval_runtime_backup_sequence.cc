/* SPDX-FileCopyrightText: 2019 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#include "intern/eval/deg_eval_runtime_backup_sequence.h"
#include "BLD_utildefines.hh"

#include "BLD_sequence_types.h"


#include "BLD_listbase.hh"

namespace blinder::deg {

StripModifierDataBackup::StripModifierDataBackup()
{
  reset();
}

void StripModifierDataBackup::reset()
{
  sound_in = nullptr;
  sound_out = nullptr;
  flag = STRIP_MODIFIER_FLAG_NONE;
  params_hash = 0;
}

void StripModifierDataBackup::init_from_modifier(StripModifierData *smd)
{
  UNUSED_VARS(smd);
}

void StripModifierDataBackup::restore_to_modifier(StripModifierData *smd)
{
  UNUSED_VARS(smd);
  reset();
}

bool StripModifierDataBackup::isEmpty() const
{
  return sound_in == nullptr && sound_out == nullptr;
}

StripBackup::StripBackup(const Depsgraph * /*depsgraph*/)
{
  reset();
}

void StripBackup::reset()
{
  scene_sound = nullptr;
  sound_time_stretch = nullptr;
  sound_time_stretch_fps = 0.0f;
  modifiers.clear();
}

void StripBackup::init_from_strip(Strip *strip)
{
  UNUSED_VARS(strip);
}

void StripBackup::restore_to_strip(Strip *strip)
{
  UNUSED_VARS(strip);

  reset();
}

bool StripBackup::isEmpty() const
{
  return (scene_sound == nullptr) && (sound_time_stretch == nullptr) && modifiers.is_empty();
}

}  // namespace blinder::deg
