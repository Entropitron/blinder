/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Camera solving is unused. Stored reconstruction DNA still scales with the camera.
 */

#include "BLD_listbase.hh"
#include "BLD_math_vector_c.hh"
#include "BLD_movieclip_types.h"
#include "BLD_string_utf8.hh"
#include "BLD_tracking_types.h"

#include "BLDT_translation.hh"

#include "BLK_tracking.hh"

namespace blinder {

bool BLK_tracking_reconstruction_check(MovieTracking * /*tracking*/,
                                       MovieTrackingObject * /*tracking_object*/,
                                       char *error_msg,
                                       int error_msg_maxncpy)
{
  if (error_msg != nullptr && error_msg_maxncpy > 0) {
    BLD_strncpy_utf8(error_msg, N_("Motion tracking solve is unavailable"), error_msg_maxncpy);
  }
  return false;
}

MovieReconstructContext *BLK_tracking_reconstruction_context_new(MovieClip * /*clip*/,
                                                                MovieTrackingObject * /*tracking_object*/,
                                                                int /*keyframe1*/,
                                                                int /*keyframe2*/,
                                                                int /*width*/,
                                                                int /*height*/)
{
  return nullptr;
}

void BLK_tracking_reconstruction_context_free(MovieReconstructContext * /*context*/) {}

void BLK_tracking_reconstruction_solve(MovieReconstructContext * /*context*/,
                                       bool * /*stop*/,
                                       bool * /*do_update*/,
                                       float * /*progress*/,
                                       char * /*stats_message*/,
                                       int /*message_size*/)
{
}

bool BLK_tracking_reconstruction_finish(MovieReconstructContext * /*context*/,
                                        MovieTracking * /*tracking*/)
{
  return false;
}

void BLK_tracking_reconstruction_report_error_message(MovieReconstructContext * /*context*/,
                                                      const char * /*error_message*/)
{
}

const char *BLK_tracking_reconstruction_error_message_get(const MovieReconstructContext * /*context*/)
{
  return "";
}

static void tracking_scale_reconstruction(ListBaseT<MovieTrackingTrack> *tracksbase,
                                          MovieTrackingReconstruction *reconstruction,
                                          const float scale[3])
{
  float first_camera_delta[3] = {0.0f, 0.0f, 0.0f};

  if (reconstruction->camnr > 0) {
    mul_v3_v3v3(first_camera_delta, reconstruction->cameras[0].mat[3], scale);
  }

  for (int i = 0; i < reconstruction->camnr; i++) {
    MovieReconstructedCamera *camera = &reconstruction->cameras[i];
    mul_v3_v3(camera->mat[3], scale);
    sub_v3_v3(camera->mat[3], first_camera_delta);
  }

  for (MovieTrackingTrack &track : *tracksbase) {
    if (track.flag & TRACK_HAS_BUNDLE) {
      mul_v3_v3(track.bundle_pos, scale);
      sub_v3_v3(track.bundle_pos, first_camera_delta);
    }
  }
}

void BLK_tracking_reconstruction_scale(MovieTracking *tracking, float scale[3])
{
  for (MovieTrackingObject &object : tracking->objects) {
    tracking_scale_reconstruction(&object.tracks, &object.reconstruction, scale);
  }
}

}  // namespace blinder
