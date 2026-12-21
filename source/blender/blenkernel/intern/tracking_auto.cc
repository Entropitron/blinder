/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Autotracking is unused. Movie clip DNA still loads.
 */

#include "BLK_tracking.hh"

namespace blinder {

AutoTrackContext *BLK_autotrack_context_new(MovieClip * /*clip*/,
                                            MovieClipUser * /*user*/,
                                            bool /*is_backwards*/)
{
  return nullptr;
}

void BLK_autotrack_context_start(AutoTrackContext * /*context*/) {}

bool BLK_autotrack_context_step(AutoTrackContext * /*context*/)
{
  return false;
}

void BLK_autotrack_context_sync(AutoTrackContext * /*context*/) {}

void BLK_autotrack_context_sync_user(AutoTrackContext * /*context*/, MovieClipUser * /*user*/) {}

void BLK_autotrack_context_finish(AutoTrackContext * /*context*/) {}

void BLK_autotrack_context_free(AutoTrackContext * /*context*/) {}

}  // namespace blinder
