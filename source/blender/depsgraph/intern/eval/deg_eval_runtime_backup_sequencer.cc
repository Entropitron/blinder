/* SPDX-FileCopyrightText: 2019 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#include "BLI_session_uid.hh"
#include "BLI_utildefines.hh"

#include "intern/eval/deg_eval_runtime_backup_sequencer.h"

#include "DNA_scene_types.h"
#include "DNA_sequence_types.h"

#include "BLI_assert.hh"

#include "BKE_sound.hh"

#ifdef WITH_SEQUENCER
#  include "SEQ_iterator.hh"
#  include "SEQ_sequencer.hh"
#endif

namespace blender::deg {

SequencerBackup::SequencerBackup(const Depsgraph *depsgraph) : depsgraph(depsgraph) {}

#ifdef WITH_SEQUENCER
static bool strip_init_cb(Strip *strip, void *user_data)
{
  SequencerBackup *sb = static_cast<SequencerBackup *>(user_data);
  StripBackup strip_backup(sb->depsgraph);
  strip_backup.init_from_strip(strip);
  if (!strip_backup.isEmpty()) {
    const SessionUID &session_uid = strip->runtime->session_uid;
    BLI_assert(session_uid.is_generated());
    sb->strips_backup.add(session_uid, strip_backup);
  }
  return true;
}
#endif


void SequencerBackup::init_from_scene(Scene *scene)
{
#ifdef WITH_SEQUENCER
  if (scene->ed != nullptr) {
    seq::foreach_strip(&scene->ed->seqbase, strip_init_cb, this);
  }
#else
  UNUSED_VARS(scene);
#endif
}

#ifdef WITH_SEQUENCER
static bool strip_restore_cb(Strip *strip, void *user_data)
{
  SequencerBackup *sb = static_cast<SequencerBackup *>(user_data);
  const SessionUID &session_uid = strip->runtime->session_uid;
  BLI_assert(session_uid.is_generated());
  StripBackup *strip_backup = sb->strips_backup.lookup_ptr(session_uid);
  if (strip_backup != nullptr) {
    strip_backup->restore_to_strip(strip);
  }
  return true;
}
#endif


void SequencerBackup::restore_to_scene(Scene *scene)
{
#ifdef WITH_SEQUENCER
  if (scene->ed != nullptr) {
    seq::foreach_strip(&scene->ed->seqbase, strip_restore_cb, this);
  }
#endif
  /* Cleanup audio while the scene is still known. */
  for (StripBackup &strip_backup : strips_backup.values()) {
    if (strip_backup.scene_sound != nullptr) {
      BKE_sound_remove_scene_sound(scene, strip_backup.scene_sound);
      strip_backup.scene_sound.reset();
    }
  }
}

}  // namespace blender::deg
