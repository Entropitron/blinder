/* SPDX-FileCopyrightText: 2026 Blinder Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Motion-tracking 2D stabilization is unused in Blinder.
 */

#include "BLD_math_matrix_c.hh"

#include "BLK_tracking.hh"

namespace blinder {

void BLK_tracking_stabilization_data_get(MovieClip * /*clip*/,
                                         int /*framenr*/,
                                         int /*width*/,
                                         int /*height*/,
                                         float translation[2],
                                         float *scale,
                                         float *angle)
{
  if (translation) {
    translation[0] = 0.0f;
    translation[1] = 0.0f;
  }
  if (scale) {
    *scale = 1.0f;
  }
  if (angle) {
    *angle = 0.0f;
  }
}

ImBuf *BLK_tracking_stabilize_frame(MovieClip * /*clip*/,
                                    int /*framenr*/,
                                    ImBuf *ibuf,
                                    float translation[2],
                                    float *scale,
                                    float *angle)
{
  if (translation) {
    translation[0] = 0.0f;
    translation[1] = 0.0f;
  }
  if (scale) {
    *scale = 1.0f;
  }
  if (angle) {
    *angle = 0.0f;
  }
  return ibuf;
}

void BLK_tracking_stabilization_data_to_mat4(int /*buffer_width*/,
                                             int /*buffer_height*/,
                                             float /*pixel_aspect*/,
                                             float /*translation*/[2],
                                             float /*scale*/,
                                             float /*angle*/,
                                             float r_mat[4][4])
{
  unit_m4(r_mat);
}

}  // namespace blinder
