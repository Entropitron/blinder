/* SPDX-FileCopyrightText: 2019 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#include "intern/eval/deg_eval_runtime_backup_sequence.h"
#include "BLI_utildefines.hh"

#include "DNA_sequence_types.h"

#ifdef WITH_SEQUENCER
#  include "SEQ_modifier.hh"
#  include "SEQ_sequencer.hh"
#endif

#include "BLI_listbase.hh"

namespace blender::deg {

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
#ifdef WITH_SEQUENCER
  blender::seq::StripModifierDataRuntime *runtime = smd->runtime;

  if (smd->is_type_sound()) {
    flag = runtime->flag;
    sound_in = runtime->last_sound_in;
    sound_out = runtime->last_sound_out;
    params_hash = runtime->params_hash;

    runtime->last_sound_in = nullptr;
    runtime->last_sound_out = nullptr;
  }
#else
  UNUSED_VARS(smd);
#endif
}

void StripModifierDataBackup::restore_to_modifier(StripModifierData *smd)
{
#ifdef WITH_SEQUENCER
  blender::seq::StripModifierDataRuntime *runtime = smd->runtime;

  if (smd->is_type_sound()) {
    runtime->flag = flag;
    runtime->last_sound_in = sound_in;
    runtime->last_sound_out = sound_out;
    runtime->params_hash = params_hash;
  }
#else
  UNUSED_VARS(smd);
#endif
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
#ifdef WITH_SEQUENCER
  scene_sound = strip->runtime->scene_sound;
  sound_time_stretch = strip->runtime->sound_time_stretch;
  sound_time_stretch_fps = strip->runtime->sound_time_stretch_fps;

  for (StripModifierData &smd : strip->modifiers) {
    StripModifierDataBackup mod_backup;
    mod_backup.init_from_modifier(&smd);
    if (!mod_backup.isEmpty()) {
      modifiers.add(smd.persistent_uid, mod_backup);
    }
  }

  strip->runtime->scene_sound = nullptr;
  strip->runtime->sound_time_stretch = nullptr;
  strip->runtime->sound_time_stretch_fps = 0.0f;
#else
  UNUSED_VARS(strip);
#endif
}

void StripBackup::restore_to_strip(Strip *strip)
{
#ifdef WITH_SEQUENCER
  strip->runtime->scene_sound = scene_sound;
  strip->runtime->sound_time_stretch = sound_time_stretch;
  strip->runtime->sound_time_stretch_fps = sound_time_stretch_fps;

  for (StripModifierData &smd : strip->modifiers) {
    std::optional<StripModifierDataBackup> backup = modifiers.pop_try(smd.persistent_uid);
    if (backup) {
      backup->restore_to_modifier(&smd);
    }
  }
#else
  UNUSED_VARS(strip);
#endif

  reset();
}

bool StripBackup::isEmpty() const
{
  return (scene_sound == nullptr) && (sound_time_stretch == nullptr) && modifiers.is_empty();
}

}  // namespace blender::deg
