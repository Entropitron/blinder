/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Marker refinement is unused. Movie clip DNA still loads.
 */

#include "BLK_tracking.hh"

namespace blinder {

void BLK_tracking_refine_marker(MovieClip * /*clip*/,
                                MovieTrackingTrack * /*track*/,
                                MovieTrackingMarker * /*marker*/,
                                bool /*backwards*/)
{
}

}  // namespace blinder
