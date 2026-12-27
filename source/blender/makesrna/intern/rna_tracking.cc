/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 *
 * Minimal stub RNA structs for removed motion tracking subsystem.
 */

#include "BLD_movieclip_types.h"
#include "BLD_tracking_types.h"

#include "BLR_define.hh"
#include "rna_internal.hh"

#ifndef BLR_RUNTIME

namespace blinder {

static void def_stub_struct(BlenderRNA *brna, const char *name, const char *sdna = nullptr)
{
  StructRNA *srna = BLR_def_struct(brna, name, nullptr);
  if (sdna) {
    BLR_def_struct_sdna(srna, sdna);
  }
}

void BLR_def_tracking(BlenderRNA *brna)
{
  def_stub_struct(brna, "MovieTrackingSettings");
  def_stub_struct(brna, "MovieTrackingCamera");
  def_stub_struct(brna, "MovieTrackingMarker");
  def_stub_struct(brna, "MovieTrackingMarkers", "MovieTrackingTrack");
  def_stub_struct(brna, "MovieTrackingTrack");
  def_stub_struct(brna, "MovieTrackingPlaneMarker");
  def_stub_struct(brna, "MovieTrackingPlaneMarkers", "MovieTrackingPlaneTrack");
  def_stub_struct(brna, "MovieTrackingPlaneTrack");
  def_stub_struct(brna, "MovieTrackingStabilization");
  def_stub_struct(brna, "MovieReconstructedCamera");
  def_stub_struct(brna, "MovieTrackingReconstructedCameras", "MovieTrackingReconstruction");
  def_stub_struct(brna, "MovieTrackingReconstruction");
  def_stub_struct(brna, "MovieTrackingTracks", "MovieTracking");
  def_stub_struct(brna, "MovieTrackingPlaneTracks", "MovieTracking");
  def_stub_struct(brna, "MovieTrackingObjectTracks", "MovieTrackingObject");
  def_stub_struct(brna, "MovieTrackingObjectPlaneTracks", "MovieTrackingObject");
  def_stub_struct(brna, "MovieTrackingObject");
  def_stub_struct(brna, "MovieTrackingObjects", "MovieTracking");
  def_stub_struct(brna, "MovieTrackingDopesheet");
  def_stub_struct(brna, "MovieTracking");
}

}  // namespace blinder

#endif
