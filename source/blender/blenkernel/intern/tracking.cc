/* SPDX-FileCopyrightText: 2011 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include <algorithm>
#include <climits>
#include <cmath>
#include <cstddef>
#include <cstdint>
#include <limits>
#include <memory.h>

#include "MEM_guardedalloc.h"

#include "BLD_anim_types.h"
#include "BLD_camera_types.h"
#include "BLD_gpencil_legacy_types.h"
#include "BLD_movieclip_types.h"
#include "BLD_object_types.h" /* SELECT */
#include "BLD_scene_types.h"

#include "BLD_bitmap_draw_2d.hh"
#include "BLD_ghash.hh"
#include "BLD_hash.hh"
#include "BLD_index_range.hh"
#include "BLD_listbase.hh"
#include "BLD_math_base_c.hh"
#include "BLD_math_geom_c.hh"
#include "BLD_math_matrix_c.hh"
#include "BLD_math_vector_c.hh"
#include "BLD_math_vector_types.hh"
#include "BLD_string.hh"
#include "BLD_string_utf8.hh"
#include "BLD_string_utils.hh"
#include "BLD_task.hh"
#include "BLD_utildefines.hh"

#include "BLDT_translation.hh"

#include "BLK_fcurve.hh"
#include "BLK_lib_id.hh"
#include "BLK_movieclip.hh"
#include "BLK_object.hh"
#include "BLK_scene.hh"
#include "BLK_tracking.hh"

#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"

#include "BLR_prototypes.hh"

#include "tracking_private.hh"

namespace blinder {

struct MovieDistortion {
  /* Parameters needed for coordinates normalization. */
  float principal_px[2];
  float pixel_aspect;
  float focal;
};

/* --------------------------------------------------------------------
 * Common functions.
 */

/* Free the whole list of tracks, list's head and tail are set to nullptr. */
static void tracking_tracks_free(ListBaseT<MovieTrackingTrack> *tracks)
{
  for (MovieTrackingTrack &track : *tracks) {
    BLK_tracking_track_free(&track);
  }

  tracks->free_no_destruct();
}

/* Free the whole list of plane tracks, list's head and tail are set to nullptr. */
static void tracking_plane_tracks_free(ListBaseT<MovieTrackingPlaneTrack> *plane_tracks)
{
  for (MovieTrackingPlaneTrack &plane_track : *plane_tracks) {
    BLK_tracking_plane_track_free(&plane_track);
  }

  plane_tracks->free_no_destruct();
}

/* Free reconstruction structures, only frees contents of a structure,
 * (if structure is allocated in heap, it shall be handled outside).
 *
 * All the pointers inside structure becomes invalid after this call.
 */
static void tracking_reconstruction_free(MovieTrackingReconstruction *reconstruction)
{
  if (reconstruction->cameras) {
    MEM_delete(reconstruction->cameras);
  }
}

/* Free memory used by tracking object, only frees contents of the structure,
 * (if structure is allocated in heap, it shall be handled outside).
 *
 * All the pointers inside structure becomes invalid after this call.
 */
static void tracking_object_free(MovieTrackingObject *tracking_object)
{
  tracking_tracks_free(&tracking_object->tracks);
  tracking_plane_tracks_free(&tracking_object->plane_tracks);
  tracking_reconstruction_free(&tracking_object->reconstruction);
}

/* Free list of tracking objects, list's head and tail is set to nullptr. */
static void tracking_objects_free(ListBaseT<MovieTrackingObject> *objects)
{
  /* Free objects contents. */
  for (MovieTrackingObject &object : *objects) {
    tracking_object_free(&object);
  }

  /* Free objects themselves. */
  objects->free_no_destruct();
}

/* Free memory used by a dopesheet, only frees dopesheet contents.
 * leaving dopesheet crystal clean for further usage.
 */
static void tracking_dopesheet_free(MovieTrackingDopesheet *dopesheet)
{
  MovieTrackingDopesheetChannel *channel;

  /* Free channel's segments. */
  channel = dopesheet->channels.first();
  while (channel) {
    if (channel->segments) {
      MEM_delete(channel->segments);
    }

    channel = channel->next;
  }

  /* Free lists themselves. */
  dopesheet->channels.free_no_destruct();
  dopesheet->coverage_segments.free_no_destruct();

  /* Ensure lists are clean. */
  dopesheet->channels.clear_no_delete();
  dopesheet->coverage_segments.clear_no_delete();
  dopesheet->tot_channel = 0;
}

void BLK_tracking_free(MovieTracking *tracking)
{
  tracking_objects_free(&tracking->objects);

  if (tracking->camera.intrinsics) {
    BLK_tracking_distortion_free(static_cast<MovieDistortion *>(tracking->camera.intrinsics));
  }

  tracking_dopesheet_free(&tracking->dopesheet);
}

struct TrackingCopyContext {
  /* Map from point and plane track pointer from the source object to the destination object. */
  Map<MovieTrackingTrack *, MovieTrackingTrack *> *old_to_new_track_map;
  Map<MovieTrackingPlaneTrack *, MovieTrackingPlaneTrack *> *old_to_new_plane_track_map;
};

static TrackingCopyContext tracking_copy_context_new()
{
  TrackingCopyContext ctx = {};
  ctx.old_to_new_track_map = MEM_new<Map<MovieTrackingTrack *, MovieTrackingTrack *>>(__func__);
  ctx.old_to_new_plane_track_map =
      MEM_new<Map<MovieTrackingPlaneTrack *, MovieTrackingPlaneTrack *>>(__func__);
  return ctx;
}

static void tracking_copy_context_delete(TrackingCopyContext *ctx)
{
  MEM_delete(ctx->old_to_new_track_map);
  MEM_delete(ctx->old_to_new_plane_track_map);
}

/* Copy the whole list of tracks. */
static void tracking_tracks_copy(TrackingCopyContext *ctx,
                                 ListBaseT<MovieTrackingTrack> *tracks_dst,
                                 const ListBaseT<MovieTrackingTrack> *tracks_src,
                                 const int flag)
{
  tracks_dst->clear_no_delete();

  for (MovieTrackingTrack &track_src : *tracks_src) {
    MovieTrackingTrack *track_dst = MEM_new<MovieTrackingTrack>(__func__, track_src);
    if (track_src.markers) {
      track_dst->markers = MEM_dupalloc(track_src.markers);
    }
    if ((flag & LIB_ID_CREATE_NO_USER_REFCOUNT) == 0) {
      id_us_plus(&track_dst->gpd->id);
    }
    BLD_addtail(tracks_dst, track_dst);

    ctx->old_to_new_track_map->add(&track_src, track_dst);
  }
}

/* Copy the whole list of plane tracks
 * (need whole MovieTracking structures due to embedded pointers to tracks).
 * WARNING: implies tracking_[dst/src] and their tracks have already been copied. */
static void tracking_plane_tracks_copy(
    TrackingCopyContext *ctx,
    ListBaseT<MovieTrackingPlaneTrack> *plane_tracks_list_dst,
    const ListBaseT<MovieTrackingPlaneTrack> *plane_tracks_list_src,
    const int flag)
{
  plane_tracks_list_dst->clear_no_delete();

  for (MovieTrackingPlaneTrack &plane_track_src : *plane_tracks_list_src) {
    MovieTrackingPlaneTrack *plane_track_dst = MEM_new<MovieTrackingPlaneTrack>(__func__,
                                                                                plane_track_src);
    if (plane_track_src.markers) {
      plane_track_dst->markers = static_cast<MovieTrackingPlaneMarker *>(
          MEM_dupalloc(plane_track_src.markers));
    }
    plane_track_dst->point_tracks = MEM_new_array_zeroed<MovieTrackingTrack *>(
        sizeof(*plane_track_dst->point_tracks) * plane_track_dst->point_tracksnr, __func__);
    for (int i = 0; i < plane_track_dst->point_tracksnr; i++) {
      plane_track_dst->point_tracks[i] = ctx->old_to_new_track_map->lookup(
          plane_track_src.point_tracks[i]);
      BLD_assert(plane_track_dst->point_tracks[i] != nullptr);
    }
    if ((flag & LIB_ID_CREATE_NO_USER_REFCOUNT) == 0) {
      id_us_plus(&plane_track_dst->image->id);
    }
    BLD_addtail(plane_tracks_list_dst, plane_track_dst);

    ctx->old_to_new_plane_track_map->add(&plane_track_src, plane_track_dst);
  }
}

/* Copy reconstruction structure. */
static void tracking_reconstruction_copy(TrackingCopyContext * /*ctx*/,
                                         MovieTrackingReconstruction *reconstruction_dst,
                                         const MovieTrackingReconstruction *reconstruction_src,
                                         const int /*flag*/)
{
  *reconstruction_dst = *reconstruction_src;
  if (reconstruction_src->cameras) {
    reconstruction_dst->cameras = static_cast<MovieReconstructedCamera *>(
        MEM_dupalloc(reconstruction_src->cameras));
  }
}

/* Copy stabilization structure. */
static void tracking_stabilization_copy(MovieTrackingStabilization *stabilization_dst,
                                        const MovieTrackingStabilization *stabilization_src,
                                        const int /*flag*/)
{
  *stabilization_dst = *stabilization_src;
}

/* Copy tracking object. */
static void tracking_object_copy(MovieTrackingObject *tracking_object_dst,
                                 const MovieTrackingObject *tracking_object_src,
                                 const int flag)
{
  TrackingCopyContext ctx = tracking_copy_context_new();

  *tracking_object_dst = *tracking_object_src;

  tracking_tracks_copy(&ctx, &tracking_object_dst->tracks, &tracking_object_src->tracks, flag);
  tracking_plane_tracks_copy(
      &ctx, &tracking_object_dst->plane_tracks, &tracking_object_src->plane_tracks, flag);
  tracking_reconstruction_copy(
      &ctx, &tracking_object_dst->reconstruction, &tracking_object_src->reconstruction, flag);

  if (tracking_object_src->active_track) {
    tracking_object_dst->active_track = ctx.old_to_new_track_map->lookup(
        tracking_object_src->active_track);
    BLD_assert(tracking_object_dst->active_track != nullptr);
  }
  if (tracking_object_src->active_plane_track) {
    tracking_object_dst->active_plane_track = ctx.old_to_new_plane_track_map->lookup(
        tracking_object_src->active_plane_track);
    BLD_assert(tracking_object_dst->active_plane_track != nullptr);
  }

  tracking_copy_context_delete(&ctx);
}

/* Copy list of tracking objects. */
static void tracking_objects_copy(ListBaseT<MovieTrackingObject> *tracking_objects_dst,
                                  const ListBaseT<MovieTrackingObject> *tracking_objects_src,
                                  const int flag)
{
  tracking_objects_dst->clear_no_delete();

  for (MovieTrackingObject &tracking_object_src : *tracking_objects_src) {
    MovieTrackingObject *tracking_object_dst = MEM_new<MovieTrackingObject>(__func__);
    tracking_object_copy(tracking_object_dst, &tracking_object_src, flag);
    BLD_addtail(tracking_objects_dst, tracking_object_dst);
  }
}

void BLK_tracking_copy(MovieTracking *tracking_dst,
                       const MovieTracking *tracking_src,
                       const int flag)
{
  *tracking_dst = *tracking_src;

  tracking_stabilization_copy(&tracking_dst->stabilization, &tracking_src->stabilization, flag);

  tracking_objects_copy(&tracking_dst->objects, &tracking_src->objects, flag);

  /* Those remaining are runtime data, they will be reconstructed as needed,
   * do not bother copying them. */
  tracking_dst->dopesheet.ok = false;
  tracking_dst->dopesheet.channels.clear_no_delete();
  tracking_dst->dopesheet.coverage_segments.clear_no_delete();

  tracking_dst->camera.intrinsics = nullptr;
  tracking_dst->stats = nullptr;
}

void BLK_tracking_settings_init(MovieTracking *tracking)
{
  tracking->camera.sensor_width = 35.0f;
  tracking->camera.pixel_aspect = 1.0f;
  tracking->camera.units = CAMERA_UNITS_MM;

  tracking->settings.default_motion_model = TRACK_MOTION_MODEL_TRANSLATION;
  tracking->settings.default_minimum_correlation = 0.75;
  tracking->settings.default_pattern_size = 21;
  tracking->settings.default_search_size = 71;
  tracking->settings.default_algorithm_flag |= TRACK_ALGORITHM_FLAG_USE_BRUTE;
  tracking->settings.default_weight = 1.0f;
  tracking->settings.dist = 1;
  tracking->settings.object_distance = 1;
  tracking->settings.refine_camera_intrinsics = REFINE_NO_INTRINSICS;

  tracking->stabilization.scaleinf = 1.0f;
  tracking->stabilization.anchor_frame = 1;
  zero_v2(tracking->stabilization.target_pos);
  tracking->stabilization.target_rot = 0.0f;
  tracking->stabilization.scale = 1.0f;

  tracking->stabilization.act_track = 0;
  tracking->stabilization.act_rot_track = 0;
  tracking->stabilization.tot_track = 0;
  tracking->stabilization.tot_rot_track = 0;

  tracking->stabilization.scaleinf = 1.0f;
  tracking->stabilization.locinf = 1.0f;
  tracking->stabilization.rotinf = 1.0f;
  tracking->stabilization.maxscale = 2.0f;
  tracking->stabilization.filter = TRACKING_FILTER_BILINEAR;
  tracking->stabilization.flag |= TRACKING_SHOW_STAB_TRACKS;

  /* Descending order of average error: tracks with the highest error are on top. */
  tracking->dopesheet.sort_method = TRACKING_DOPE_SORT_AVERAGE_ERROR;
  tracking->dopesheet.flag |= TRACKING_DOPE_SORT_INVERSE;

  BLK_tracking_object_add(tracking, DATA_("Camera"));
}

void BLK_tracking_get_camera_object_matrix(const Object *camera_object, float mat[4][4])
{
  if (camera_object) {
    BLK_object_where_is_calc_mat4(camera_object, mat);
  }
  else {
    unit_m4(mat);
  }
}

void BLK_tracking_get_projection_matrix(MovieTracking * /*tracking*/,
                                        MovieTrackingObject * /*tracking_object*/,
                                        int /*framenr*/,
                                        int /*winx*/,
                                        int /*winy*/,
                                        float mat[4][4])
{
  unit_m4(mat);
}

void BLK_tracking_clipboard_free() {}
void BLK_tracking_clipboard_copy_tracks(MovieTracking * /*tracking*/,
                                        MovieTrackingObject * /*tracking_object*/)
{
}
bool BLK_tracking_clipboard_has_tracks() { return false; }
void BLK_tracking_clipboard_paste_tracks(MovieTracking * /*tracking*/,
                                         MovieTrackingObject * /*tracking_object*/)
{
}

MovieTrackingTrack *BLK_tracking_track_add_empty(MovieTracking * /*tracking*/,
                                                 ListBaseT<MovieTrackingTrack> *tracks_list)
{
  MovieTrackingTrack *track = MEM_new<MovieTrackingTrack>("tracking track");
  BLD_addtail(tracks_list, track);
  return track;
}

MovieTrackingTrack *BLK_tracking_track_add(MovieTracking *tracking,
                                           ListBaseT<MovieTrackingTrack> *tracksbase,
                                           float /*x*/,
                                           float /*y*/,
                                           int /*framenr*/,
                                           int /*width*/,
                                           int /*height*/)
{
  return BLK_tracking_track_add_empty(tracking, tracksbase);
}

MovieTrackingTrack *BLK_tracking_track_duplicate(MovieTrackingTrack *track)
{
  MovieTrackingTrack *copy = MEM_dupalloc(track);
  copy->prev = copy->next = nullptr;
  if (track->markers) {
    copy->markers = MEM_dupalloc(track->markers);
  }
  return copy;
}

void BLK_tracking_track_unique_name(ListBaseT<MovieTrackingTrack> * /*tracksbase*/,
                                    MovieTrackingTrack * /*track*/)
{
}

void BLK_tracking_track_free(MovieTrackingTrack *track)
{
  if (track->markers) {
    MEM_delete(track->markers);
    track->markers = nullptr;
  }
}

void BLK_tracking_track_first_last_frame_get(const MovieTrackingTrack *track,
                                             int *r_first_frame,
                                             int *r_last_frame)
{
  if (track->markersnr <= 0) {
    *r_first_frame = *r_last_frame = 0;
    return;
  }
  *r_first_frame = track->markers[0].framenr;
  *r_last_frame = track->markers[track->markersnr - 1].framenr;
}

void BLK_tracking_tracks_first_last_frame_minmax(MovieTrackingTrack **tracks,
                                                 int num_tracks,
                                                 int *r_first_frame,
                                                 int *r_last_frame)
{
  *r_first_frame = INT_MAX;
  *r_last_frame = INT_MIN;
  for (int i = 0; i < num_tracks; i++) {
    int first, last;
    BLK_tracking_track_first_last_frame_get(tracks[i], &first, &last);
    *r_first_frame = std::min(*r_first_frame, first);
    *r_last_frame = std::max(*r_last_frame, last);
  }
}

int BLK_tracking_count_selected_tracks_in_list(const ListBaseT<MovieTrackingTrack> * /*tracks_list*/)
{
  return 0;
}
int BLK_tracking_count_selected_tracks_in_active_object(MovieTracking * /*tracking*/) { return 0; }

MovieTrackingTrack **BLK_tracking_selected_tracks_in_active_object(MovieTracking * /*tracking*/,
                                                                   int *r_num_tracks)
{
  *r_num_tracks = 0;
  return nullptr;
}

void BLK_tracking_track_flag_set(MovieTrackingTrack * /*track*/,
                                 eTrackArea /*area*/,
                                 TrackingTrackFlag /*flag*/)
{
}
void BLK_tracking_track_flag_clear(MovieTrackingTrack * /*track*/,
                                   eTrackArea /*area*/,
                                   TrackingTrackFlag /*flag*/)
{
}

bool BLK_tracking_track_has_marker_at_frame(MovieTrackingTrack *track, int framenr)
{
  return BLK_tracking_marker_get_exact(track, framenr) != nullptr;
}
bool BLK_tracking_track_has_enabled_marker_at_frame(MovieTrackingTrack *track, int framenr)
{
  MovieTrackingMarker *marker = BLK_tracking_marker_get_exact(track, framenr);
  return marker && (marker->flag & MARKER_DISABLED) == 0;
}

void BLK_tracking_track_path_clear(MovieTrackingTrack * /*track*/,
                                   int /*ref_frame*/,
                                   eTrackClearAction /*action*/)
{
}
void BLK_tracking_tracks_join(MovieTracking * /*tracking*/,
                              MovieTrackingTrack * /*dst_track*/,
                              MovieTrackingTrack * /*src_track*/)
{
}
void BLK_tracking_tracks_average(MovieTrackingTrack * /*dst_track*/,
                                 MovieTrackingTrack ** /*src_tracks*/,
                                 int /*num_src_tracks*/)
{
}

MovieTrackingTrack *BLK_tracking_track_get_for_selection_index(
    MovieTracking * /*tracking*/, int /*selection_index*/, ListBaseT<MovieTrackingTrack> **r_tracksbase)
{
  if (r_tracksbase) {
    *r_tracksbase = nullptr;
  }
  return nullptr;
}

float *BLK_tracking_track_get_mask(int /*frame_width*/,
                                   int /*frame_height*/,
                                   const MovieTrackingTrack * /*track*/,
                                   const MovieTrackingMarker * /*marker*/)
{
  return nullptr;
}

float BLK_tracking_track_get_weight_for_marker(MovieClip * /*clip*/,
                                               MovieTrackingTrack * /*track*/,
                                               MovieTrackingMarker * /*marker*/)
{
  return 1.0f;
}

void BLK_tracking_track_select(ListBaseT<MovieTrackingTrack> * /*tracksbase*/,
                               MovieTrackingTrack * /*track*/,
                               eTrackArea /*area*/,
                               bool /*extend*/)
{
}
void BLK_tracking_track_deselect(MovieTrackingTrack * /*track*/, eTrackArea /*area*/) {}
void BLK_tracking_tracks_deselect_all(ListBaseT<MovieTrackingTrack> * /*tracksbase*/) {}

MovieTrackingMarker *BLK_tracking_marker_insert(MovieTrackingTrack * /*track*/,
                                                MovieTrackingMarker *marker)
{
  return marker;
}
void BLK_tracking_marker_delete(MovieTrackingTrack * /*track*/, int /*framenr*/) {}
void BLK_tracking_marker_clamp_pattern_position(MovieTrackingMarker * /*marker*/) {}
void BLK_tracking_marker_clamp_search_size(MovieTrackingMarker * /*marker*/) {}
void BLK_tracking_marker_clamp_search_position(MovieTrackingMarker * /*marker*/) {}

MovieTrackingMarker *BLK_tracking_marker_get(MovieTrackingTrack *track, int framenr)
{
  if (track->markersnr <= 0) {
    return nullptr;
  }
  int best = 0;
  for (int i = 0; i < track->markersnr; i++) {
    if (track->markers[i].framenr == framenr) {
      return &track->markers[i];
    }
    if (track->markers[i].framenr < framenr) {
      best = i;
    }
  }
  return &track->markers[best];
}

MovieTrackingMarker *BLK_tracking_marker_get_exact(MovieTrackingTrack *track, int framenr)
{
  MovieTrackingMarker *marker = BLK_tracking_marker_get(track, framenr);
  if (marker && marker->framenr == framenr) {
    return marker;
  }
  return nullptr;
}

MovieTrackingMarker *BLK_tracking_marker_ensure(MovieTrackingTrack *track, int framenr)
{
  return BLK_tracking_marker_get(track, framenr);
}

bool BLK_tracking_marker_get_interpolated(MovieTrackingTrack *track,
                                          int framenr,
                                          MovieTrackingMarker *r_marker)
{
  MovieTrackingMarker *marker = BLK_tracking_marker_get(track, framenr);
  if (!marker) {
    return false;
  }
  *r_marker = *marker;
  r_marker->framenr = framenr;
  return true;
}

void BLK_tracking_marker_pattern_minmax(const MovieTrackingMarker *marker,
                                        float min[2],
                                        float max[2])
{
  INIT_MINMAX2(min, max);
  for (int i = 0; i < 4; i++) {
    minmax_v2v2_v2(min, max, marker->pattern_corners[i]);
  }
}

void BLK_tracking_marker_get_subframe_position(MovieTrackingTrack *track,
                                               float framenr,
                                               float pos[2])
{
  MovieTrackingMarker *marker = BLK_tracking_marker_get(track, int(framenr));
  if (!marker) {
    zero_v2(pos);
    return;
  }
  copy_v2_v2(pos, marker->pos);
  add_v2_v2(pos, track->offset);
}

MovieTrackingPlaneTrack *BLK_tracking_plane_track_add(
    MovieTracking * /*tracking*/,
    ListBaseT<MovieTrackingPlaneTrack> *plane_tracks_base,
    ListBaseT<MovieTrackingTrack> * /*tracks*/,
    int /*framenr*/)
{
  MovieTrackingPlaneTrack *plane = MEM_new<MovieTrackingPlaneTrack>("plane track");
  BLD_addtail(plane_tracks_base, plane);
  return plane;
}

void BLK_tracking_plane_track_unique_name(ListBaseT<MovieTrackingPlaneTrack> * /*plane_tracks_base*/,
                                          MovieTrackingPlaneTrack * /*plane_track*/)
{
}

void BLK_tracking_plane_track_free(MovieTrackingPlaneTrack *plane_track)
{
  if (plane_track->markers) {
    MEM_delete(plane_track->markers);
    plane_track->markers = nullptr;
  }
  if (plane_track->point_tracks) {
    MEM_delete(plane_track->point_tracks);
    plane_track->point_tracks = nullptr;
  }
}

bool BLK_tracking_plane_track_has_marker_at_frame(MovieTrackingPlaneTrack *plane_track, int framenr)
{
  return BLK_tracking_plane_marker_get_exact(plane_track, framenr) != nullptr;
}
bool BLK_tracking_plane_track_has_enabled_marker_at_frame(MovieTrackingPlaneTrack *plane_track,
                                                          int framenr)
{
  MovieTrackingPlaneMarker *marker = BLK_tracking_plane_marker_get_exact(plane_track, framenr);
  return marker && (marker->flag & PLANE_MARKER_DISABLED) == 0;
}

void BLK_tracking_plane_tracks_deselect_all(ListBaseT<MovieTrackingPlaneTrack> * /*plane_tracks_base*/)
{
}
bool BLK_tracking_plane_track_has_point_track(MovieTrackingPlaneTrack * /*plane_track*/,
                                              MovieTrackingTrack * /*track*/)
{
  return false;
}
bool BLK_tracking_plane_track_remove_point_track(MovieTrackingPlaneTrack * /*plane_track*/,
                                                 MovieTrackingTrack * /*track*/)
{
  return false;
}
void BLK_tracking_plane_tracks_remove_point_track(MovieTracking * /*tracking*/,
                                                  MovieTrackingTrack * /*track*/)
{
}
void BLK_tracking_plane_track_replace_point_track(MovieTrackingPlaneTrack * /*plane_track*/,
                                                  MovieTrackingTrack * /*old_track*/,
                                                  MovieTrackingTrack * /*new_track*/)
{
}
void BLK_tracking_plane_tracks_replace_point_track(MovieTracking * /*tracking*/,
                                                   MovieTrackingTrack * /*old_track*/,
                                                   MovieTrackingTrack * /*new_track*/)
{
}

MovieTrackingPlaneMarker *BLK_tracking_plane_marker_insert(MovieTrackingPlaneTrack * /*plane_track*/,
                                                           MovieTrackingPlaneMarker *plane_marker)
{
  return plane_marker;
}
void BLK_tracking_plane_marker_delete(MovieTrackingPlaneTrack * /*plane_track*/, int /*framenr*/) {}

MovieTrackingPlaneMarker *BLK_tracking_plane_marker_get(MovieTrackingPlaneTrack *plane_track,
                                                        int framenr)
{
  if (plane_track->markersnr <= 0) {
    return nullptr;
  }
  int best = 0;
  for (int i = 0; i < plane_track->markersnr; i++) {
    if (plane_track->markers[i].framenr == framenr) {
      return &plane_track->markers[i];
    }
    if (plane_track->markers[i].framenr < framenr) {
      best = i;
    }
  }
  return &plane_track->markers[best];
}

MovieTrackingPlaneMarker *BLK_tracking_plane_marker_get_exact(MovieTrackingPlaneTrack *plane_track,
                                                              int framenr)
{
  MovieTrackingPlaneMarker *marker = BLK_tracking_plane_marker_get(plane_track, framenr);
  if (marker && marker->framenr == framenr) {
    return marker;
  }
  return nullptr;
}

MovieTrackingPlaneMarker *BLK_tracking_plane_marker_ensure(MovieTrackingPlaneTrack *plane_track,
                                                           int framenr)
{
  return BLK_tracking_plane_marker_get(plane_track, framenr);
}

void BLK_tracking_plane_marker_get_subframe_corners(MovieTrackingPlaneTrack *plane_track,
                                                    float framenr,
                                                    float corners[4][2])
{
  MovieTrackingPlaneMarker *marker = BLK_tracking_plane_marker_get(plane_track, int(framenr));
  if (!marker) {
    for (int i = 0; i < 4; i++) {
      zero_v2(corners[i]);
    }
    return;
  }
  for (int i = 0; i < 4; i++) {
    copy_v2_v2(corners[i], marker->corners[i]);
  }
}

MovieTrackingObject *BLK_tracking_object_add(MovieTracking *tracking, const char *name)
{
  MovieTrackingObject *tracking_object = MEM_new<MovieTrackingObject>("tracking object");
  if (tracking->tot_object == 0) {
    STRNCPY_UTF8(tracking_object->name, "Camera");
    tracking_object->flag |= TRACKING_OBJECT_CAMERA;
  }
  else if (name) {
    STRNCPY_UTF8(tracking_object->name, name);
  }
  BLD_addtail(&tracking->objects, tracking_object);
  tracking->tot_object++;
  tracking->objectnr = tracking->tot_object - 1;
  return tracking_object;
}

bool BLK_tracking_object_delete(MovieTracking * /*tracking*/, MovieTrackingObject * /*tracking_object*/)
{
  return false;
}

void BLK_tracking_object_unique_name(MovieTracking * /*tracking*/,
                                     MovieTrackingObject * /*tracking_object*/)
{
}

MovieTrackingObject *BLK_tracking_object_get_named(MovieTracking *tracking, const char *name)
{
  if (!tracking || !name) {
    return nullptr;
  }
  for (MovieTrackingObject &tracking_object : tracking->objects) {
    if (STREQ(tracking_object.name, name)) {
      return &tracking_object;
    }
  }
  return nullptr;
}

MovieTrackingObject *BLK_tracking_object_get_active(const MovieTracking *tracking)
{
  return static_cast<MovieTrackingObject *>(BLD_findlink(&tracking->objects, tracking->objectnr));
}

MovieTrackingObject *BLK_tracking_object_get_camera(const MovieTracking *tracking)
{
  for (MovieTrackingObject &tracking_object : tracking->objects) {
    if (tracking_object.flag & TRACKING_OBJECT_CAMERA) {
      return &tracking_object;
    }
  }
  return nullptr;
}

MovieTrackingTrack *BLK_tracking_object_find_track_with_name(MovieTrackingObject *tracking_object,
                                                             const char *name)
{
  if (!tracking_object || !name) {
    return nullptr;
  }
  for (MovieTrackingTrack &track : tracking_object->tracks) {
    if (STREQ(track.name, name)) {
      return &track;
    }
  }
  return nullptr;
}

MovieTrackingPlaneTrack *BLK_tracking_object_find_plane_track_with_name(
    MovieTrackingObject *tracking_object, const char *name)
{
  if (!tracking_object || !name) {
    return nullptr;
  }
  for (MovieTrackingPlaneTrack &plane_track : tracking_object->plane_tracks) {
    if (STREQ(plane_track.name, name)) {
      return &plane_track;
    }
  }
  return nullptr;
}

void BLK_tracking_camera_shift_get(MovieTracking * /*tracking*/,
                                   int /*winx*/,
                                   int /*winy*/,
                                   float *shiftx,
                                   float *shifty)
{
  *shiftx = 0.0f;
  *shifty = 0.0f;
}

void BLK_tracking_camera_to_blender(MovieTracking * /*tracking*/,
                                    Scene * /*scene*/,
                                    Camera * /*camera*/,
                                    int /*width*/,
                                    int /*height*/)
{
}

MovieReconstructedCamera *BLK_tracking_camera_get_reconstructed(MovieTracking * /*tracking*/,
                                                               MovieTrackingObject * /*tracking_object*/,
                                                               int /*framenr*/)
{
  return nullptr;
}

void BLK_tracking_camera_get_reconstructed_interpolate(MovieTracking * /*tracking*/,
                                                       MovieTrackingObject * /*tracking_object*/,
                                                       float /*framenr*/,
                                                       float mat[4][4])
{
  unit_m4(mat);
}

void BLK_tracking_camera_principal_point_pixel_get(MovieClip * /*clip*/,
                                                   float r_principal_point_pixel[2])
{
  r_principal_point_pixel[0] = 0.0f;
  r_principal_point_pixel[1] = 0.0f;
}
void BLK_tracking_camera_principal_point_pixel_set(MovieClip * /*clip*/,
                                                   const float /*principal_point_pixel*/[2])
{
}

bool BLK_tracking_camera_distortion_equal(const MovieTrackingCamera * /*a*/,
                                          const MovieTrackingCamera * /*b*/)
{
  return true;
}
uint64_t BLK_tracking_camera_distortion_hash(const MovieTrackingCamera * /*camera*/) { return 0; }

MovieDistortion *BLK_tracking_distortion_new(MovieTracking * /*tracking*/,
                                             int /*calibration_width*/,
                                             int /*calibration_height*/)
{
  return MEM_new<MovieDistortion>("MovieDistortion");
}
void BLK_tracking_distortion_update(MovieDistortion * /*distortion*/,
                                    MovieTracking * /*tracking*/,
                                    int /*calibration_width*/,
                                    int /*calibration_height*/)
{
}
MovieDistortion *BLK_tracking_distortion_copy(MovieDistortion *distortion)
{
  return distortion ? MEM_dupalloc(distortion) : nullptr;
}
ImBuf *BLK_tracking_distortion_exec(MovieDistortion * /*distortion*/,
                                    MovieTracking * /*tracking*/,
                                    ImBuf *ibuf,
                                    int /*width*/,
                                    int /*height*/,
                                    float /*overscan*/,
                                    bool /*undistort*/)
{
  return ibuf;
}
void BLK_tracking_distortion_distort_v2(MovieDistortion * /*distortion*/,
                                        const float co[2],
                                        float r_co[2])
{
  copy_v2_v2(r_co, co);
}
void BLK_tracking_distortion_undistort_v2(MovieDistortion * /*distortion*/,
                                          const float co[2],
                                          float r_co[2])
{
  copy_v2_v2(r_co, co);
}
void BLK_tracking_distortion_free(MovieDistortion *distortion) { MEM_delete(distortion); }

void BLK_tracking_distort_v2(MovieTracking * /*tracking*/,
                             int /*image_width*/,
                             int /*image_height*/,
                             const float co[2],
                             float r_co[2])
{
  copy_v2_v2(r_co, co);
}
void BLK_tracking_undistort_v2(MovieTracking * /*tracking*/,
                               int /*image_width*/,
                               int /*image_height*/,
                               const float co[2],
                               float r_co[2])
{
  copy_v2_v2(r_co, co);
}

ImBuf *BLK_tracking_undistort_frame(MovieTracking * /*tracking*/,
                                    ImBuf *ibuf,
                                    int /*calibration_width*/,
                                    int /*calibration_height*/,
                                    float /*overscan*/)
{
  return ibuf;
}
ImBuf *BLK_tracking_distort_frame(MovieTracking * /*tracking*/,
                                  ImBuf *ibuf,
                                  int /*calibration_width*/,
                                  int /*calibration_height*/,
                                  float /*overscan*/)
{
  return ibuf;
}

ImBuf *BLK_tracking_sample_pattern(int /*frame_width*/,
                                   int /*frame_height*/,
                                   const ImBuf * /*search_ib*/,
                                   const MovieTrackingTrack * /*track*/,
                                   const MovieTrackingMarker * /*marker*/,
                                   bool /*from_anchor*/,
                                   bool /*use_mask*/,
                                   int /*num_samples_x*/,
                                   int /*num_samples_y*/,
                                   float pos[2])
{
  if (pos) {
    zero_v2(pos);
  }
  return nullptr;
}
ImBuf *BLK_tracking_get_pattern_imbuf(const ImBuf * /*ibuf*/,
                                      const MovieTrackingTrack * /*track*/,
                                      const MovieTrackingMarker * /*marker*/,
                                      bool /*anchored*/,
                                      bool /*disable_channels*/)
{
  return nullptr;
}
ImBuf *BLK_tracking_get_search_imbuf(const ImBuf * /*ibuf*/,
                                     const MovieTrackingTrack * /*track*/,
                                     const MovieTrackingMarker * /*marker*/,
                                     bool /*anchored*/,
                                     bool /*disable_channels*/)
{
  return nullptr;
}
ImBuf *BLK_tracking_get_plane_imbuf(const ImBuf * /*frame_ibuf*/,
                                    const MovieTrackingPlaneMarker * /*plane_marker*/)
{
  return nullptr;
}
void BLK_tracking_disable_channels(ImBuf * /*ibuf*/,
                                   bool /*disable_red*/,
                                   bool /*disable_green*/,
                                   bool /*disable_blue*/,
                                   bool /*grayscale*/)
{
}

AutoTrackContext *BLK_autotrack_context_new(MovieClip * /*clip*/,
                                            MovieClipUser * /*user*/,
                                            bool /*is_backwards*/)
{
  return nullptr;
}
void BLK_autotrack_context_start(AutoTrackContext * /*context*/) {}
bool BLK_autotrack_context_step(AutoTrackContext * /*context*/) { return false; }
void BLK_autotrack_context_sync(AutoTrackContext * /*context*/) {}
void BLK_autotrack_context_sync_user(AutoTrackContext * /*context*/, MovieClipUser * /*user*/) {}
void BLK_autotrack_context_finish(AutoTrackContext * /*context*/) {}
void BLK_autotrack_context_free(AutoTrackContext * /*context*/) {}

void BLK_tracking_dopesheet_tag_update(MovieTracking * /*tracking*/) {}
void BLK_tracking_dopesheet_update(MovieTracking * /*tracking*/) {}

MovieTrackingObject *BLK_tracking_find_object_for_track(const MovieTracking *tracking,
                                                        const MovieTrackingTrack *track)
{
  for (MovieTrackingObject &object : tracking->objects) {
    for (MovieTrackingTrack &candidate : object.tracks) {
      if (&candidate == track) {
        return (object.flag & TRACKING_OBJECT_CAMERA) ? nullptr : &object;
      }
    }
  }
  return nullptr;
}

MovieTrackingObject *BLK_tracking_find_object_for_plane_track(
    const MovieTracking *tracking, const MovieTrackingPlaneTrack *plane_track)
{
  for (MovieTrackingObject &object : tracking->objects) {
    for (MovieTrackingPlaneTrack &candidate : object.plane_tracks) {
      if (&candidate == plane_track) {
        return (object.flag & TRACKING_OBJECT_CAMERA) ? nullptr : &object;
      }
    }
  }
  return nullptr;
}

void BLK_tracking_get_rna_path_for_track(const MovieTracking * /*tracking*/,
                                         const MovieTrackingTrack * /*track*/,
                                         char *rna_path,
                                         size_t rna_path_maxncpy)
{
  if (rna_path_maxncpy) {
    rna_path[0] = '\0';
  }
}
void BLK_tracking_get_rna_path_prefix_for_track(const MovieTracking * /*tracking*/,
                                                const MovieTrackingTrack * /*track*/,
                                                char *rna_path,
                                                size_t rna_path_maxncpy)
{
  if (rna_path_maxncpy) {
    rna_path[0] = '\0';
  }
}
void BLK_tracking_get_rna_path_for_plane_track(const MovieTracking * /*tracking*/,
                                               const MovieTrackingPlaneTrack * /*plane_track*/,
                                               char *rna_path,
                                               size_t rna_path_maxncpy)
{
  if (rna_path_maxncpy) {
    rna_path[0] = '\0';
  }
}
void BLK_tracking_get_rna_path_prefix_for_plane_track(const MovieTracking * /*tracking*/,
                                                      const MovieTrackingPlaneTrack * /*plane_track*/,
                                                      char *rna_path,
                                                      size_t rna_path_maxncpy)
{
  if (rna_path_maxncpy) {
    rna_path[0] = '\0';
  }
}

}  // namespace blinder
