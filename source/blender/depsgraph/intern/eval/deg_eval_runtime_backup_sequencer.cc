/* SPDX-FileCopyrightText: 2019 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#include "BLD_session_uid.hh"
#include "BLD_utildefines.hh"

#include "intern/eval/deg_eval_runtime_backup_sequencer.h"

#include "BLD_scene_types.h"
#include "BLD_sequence_types.h"

#include "BLD_assert.hh"

#include "BLK_sound.hh"


namespace blinder::deg {

SequencerBackup::SequencerBackup(const Depsgraph *depsgraph) : depsgraph(depsgraph) {}



void SequencerBackup::init_from_scene(Scene *scene)
{
  UNUSED_VARS(scene);
}



void SequencerBackup::restore_to_scene(Scene *scene)
{
  /* Cleanup audio while the scene is still known. */
  for (StripBackup &strip_backup : strips_backup.values()) {
    if (strip_backup.scene_sound != nullptr) {
      BLK_sound_remove_scene_sound(scene, strip_backup.scene_sound);
      strip_backup.scene_sound.reset();
    }
  }
}

}  // namespace blinder::deg
