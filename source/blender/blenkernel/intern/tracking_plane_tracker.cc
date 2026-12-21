/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Plane tracking is unused. Homography between stored quads stays for mask
 * parenting and the compositor corner pin.
 */

#include <cmath>

#include "BLD_math_matrix_c.hh"

#include "BLK_tracking.hh"

namespace blinder {

void BLK_tracking_track_plane_from_existing_motion(MovieTrackingPlaneTrack * /*plane_track*/,
                                                   int /*start_frame*/)
{
}

void BLK_tracking_retrack_plane_from_existing_motion_at_segment(
    MovieTrackingPlaneTrack * /*plane_track*/, int /*start_frame*/)
{
}

void BLK_tracking_homography_between_two_quads(/*const*/ float reference_corners[4][2],
                                               /*const*/ float corners[4][2],
                                               float H[3][3])
{
  double A[8][9] = {};
  for (int i = 0; i < 4; i++) {
    const double x = reference_corners[i][0];
    const double y = reference_corners[i][1];
    const double u = corners[i][0];
    const double v = corners[i][1];
    A[i * 2 + 0][0] = x;
    A[i * 2 + 0][1] = y;
    A[i * 2 + 0][2] = 1.0;
    A[i * 2 + 0][6] = -u * x;
    A[i * 2 + 0][7] = -u * y;
    A[i * 2 + 0][8] = u;
    A[i * 2 + 1][3] = x;
    A[i * 2 + 1][4] = y;
    A[i * 2 + 1][5] = 1.0;
    A[i * 2 + 1][6] = -v * x;
    A[i * 2 + 1][7] = -v * y;
    A[i * 2 + 1][8] = v;
  }

  for (int col = 0; col < 8; col++) {
    int pivot = col;
    for (int row = col + 1; row < 8; row++) {
      if (std::fabs(A[row][col]) > std::fabs(A[pivot][col])) {
        pivot = row;
      }
    }
    if (std::fabs(A[pivot][col]) < 1.0e-12) {
      unit_m3(H);
      return;
    }
    if (pivot != col) {
      for (int k = col; k < 9; k++) {
        const double tmp = A[col][k];
        A[col][k] = A[pivot][k];
        A[pivot][k] = tmp;
      }
    }
    const double diag = A[col][col];
    for (int k = col; k < 9; k++) {
      A[col][k] /= diag;
    }
    for (int row = 0; row < 8; row++) {
      if (row == col) {
        continue;
      }
      const double factor = A[row][col];
      for (int k = col; k < 9; k++) {
        A[row][k] -= factor * A[col][k];
      }
    }
  }

  H[0][0] = float(A[0][8]);
  H[0][1] = float(A[1][8]);
  H[0][2] = float(A[2][8]);
  H[1][0] = float(A[3][8]);
  H[1][1] = float(A[4][8]);
  H[1][2] = float(A[5][8]);
  H[2][0] = float(A[6][8]);
  H[2][1] = float(A[7][8]);
  H[2][2] = 1.0f;
}

}  // namespace blinder
