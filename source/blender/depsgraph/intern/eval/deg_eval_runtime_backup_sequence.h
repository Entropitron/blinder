/* SPDX-FileCopyrightText: 2019 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup depsgraph
 */

#pragma once

#include "BLD_listBase.h"

#include "BLK_sound_types.hh"

#include "BLD_map.hh"

#include "BLD_sequence_types.h"

namespace blinder {

struct Strip;
struct StripModifierData;

namespace deg {

struct Depsgraph;

class StripModifierDataBackup {
 public:
  StripModifierDataBackup();

  void reset();

  void init_from_modifier(StripModifierData *smd);
  void restore_to_modifier(StripModifierData *smd);

  bool isEmpty() const;

  /* For Sound Modifiers. */
  AUD_Sound sound_in;
  AUD_Sound sound_out;
  eStripModifierFlag flag;
  uint64_t params_hash;
};

/* Backup of a single strip. */
class StripBackup {
 public:
  StripBackup(const Depsgraph *depsgraph);

  void reset();

  void init_from_strip(Strip *strip);
  void restore_to_strip(Strip *strip);

  bool isEmpty() const;

  AUD_SequenceEntry scene_sound;
  AUD_Sound sound_time_stretch;
  float sound_time_stretch_fps;
  Map<int, StripModifierDataBackup> modifiers;
};

}  // namespace deg
}  // namespace blinder
