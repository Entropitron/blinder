/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Feature detection is unused. Movie clip DNA still loads.
 */

#include "BLD_listbase.hh"
#include "BLD_tracking_types.h"

#include "BLK_tracking.hh"

namespace blinder {

void BLK_tracking_detect_fast(MovieTracking * /*tracking*/,
                              ListBaseT<MovieTrackingTrack> * /*tracksbase*/,
                              ImBuf * /*ibuf*/,
                              int /*framenr*/,
                              int /*margin*/,
                              int /*min_trackness*/,
                              int /*min_distance*/,
                              bGPDlayer * /*layer*/,
                              bool /*place_outside_layer*/)
{
}

void BLK_tracking_detect_harris(MovieTracking * /*tracking*/,
                                ListBaseT<MovieTrackingTrack> * /*tracksbase*/,
                                ImBuf * /*ibuf*/,
                                int /*framenr*/,
                                int /*margin*/,
                                float /*threshold*/,
                                int /*min_distance*/,
                                bGPDlayer * /*layer*/,
                                bool /*place_outside_layer*/)
{
}

}  // namespace blinder
