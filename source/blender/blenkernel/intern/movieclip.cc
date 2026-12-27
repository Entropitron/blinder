/* SPDX-FileCopyrightText: 2011-2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include <cstdio>
#include <cstring>
#include <fcntl.h>
#include <optional>

#  include <unistd.h>

#include <ctime>

#include "MEM_guardedalloc.h"

/* Allow using deprecated functionality for .blend file I/O. */
#define BLD_DEPRECATED_ALLOW

#include "BLD_gpencil_legacy_types.h"

#include "BLD_movieclip_types.h"
#include "BLD_node_types.h"
#include "BLD_scene_types.h"
#include "BLD_space_types.h"

#include "BLD_fileops.hh"
#include "BLD_listbase.hh"
#include "BLD_math_vector_c.hh"
#include "BLD_path_utils.hh"
#include "BLD_string.hh"
#include "BLD_string_utf8.hh"
#include "BLD_threads.hh"
#include "BLD_utildefines.hh"

#include "BLDT_translation.hh"

#include "BLK_bpath.hh"
#include "BLK_colortools.hh"
#include "BLK_idtype.hh"
#include "BLK_image.hh" /* openanim */
#include "BLK_lib_id.hh"
#include "BLK_lib_query.hh"
#include "BLK_main.hh"
#include "BLK_movieclip.hh"
#include "BLK_node_tree_update.hh"
#include "BLK_tracking.hh"

#include "IMB_cache.hh"
#include "IMB_colormanagement.hh"
#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"

#include "MOV_read.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"

#include "GPU_texture.hh"

#include "BLO_read_write.hh"

#include "CLG_log.h"

namespace blinder {

static CLG_LogRef LOG = {"gpu.texture"};

static void free_buffers(MovieClip *clip);

/** Reset runtime mask fields when data-block is being initialized. */
static void movie_clip_runtime_reset(MovieClip *clip)
{
  /* TODO: we could store those in undo cache storage as well, and preserve them instead of
   * re-creating them... */
  clip->runtime.gputextures.clear_no_delete();

  clip->runtime.last_update = 0;
}

static void movie_clip_init_data(ID *id)
{
  MovieClip *movie_clip = id_cast<MovieClip *>(id);
  INIT_DEFAULT_STRUCT_AFTER(movie_clip, id);

  BLK_tracking_settings_init(&movie_clip->tracking);
  BLK_color_managed_colorspace_settings_init(&movie_clip->colorspace_settings);
}

static void movie_clip_copy_data(Main * /*bmain*/,
                                 std::optional<Library *> /*owner_library*/,
                                 ID *id_dst,
                                 const ID *id_src,
                                 const int flag)
{
  MovieClip *movie_clip_dst = id_cast<MovieClip *>(id_dst);
  const MovieClip *movie_clip_src = id_cast<const MovieClip *>(id_src);

  /* We never handle user-count here for owned data. */
  const int flag_subdata = flag | LIB_ID_CREATE_NO_USER_REFCOUNT;

  movie_clip_dst->anim = nullptr;
  movie_clip_dst->cache = nullptr;

  BLK_tracking_copy(&movie_clip_dst->tracking, &movie_clip_src->tracking, flag_subdata);
  movie_clip_dst->tracking_context = nullptr;

  BLK_color_managed_colorspace_settings_copy(&movie_clip_dst->colorspace_settings,
                                             &movie_clip_src->colorspace_settings);
}

static void movie_clip_free_data(ID *id)
{
  MovieClip *movie_clip = id_cast<MovieClip *>(id);

  /* Also frees animation-data. */
  free_buffers(movie_clip);

  BLK_tracking_free(&movie_clip->tracking);
}

static void movie_clip_foreach_id(ID *id, LibraryForeachIDData *data)
{
  MovieClip *movie_clip = id_cast<MovieClip *>(id);
  MovieTracking *tracking = &movie_clip->tracking;

  BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, movie_clip->gpd, IDWALK_CB_USER);

  for (MovieTrackingObject &object : tracking->objects) {
    for (MovieTrackingTrack &track : object.tracks) {
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, track.gpd, IDWALK_CB_USER);
    }
    for (MovieTrackingPlaneTrack &plane_track : object.plane_tracks) {
      BLK_LIB_FOREACHID_PROCESS_IDSUPER(data, plane_track.image, IDWALK_CB_USER);
    }
  }
}

static void movie_clip_foreach_cache(ID *id,
                                     IDTypeForeachCacheFunctionCallback function_callback,
                                     void *user_data)
{
  MovieClip *movie_clip = id_cast<MovieClip *>(id);
  IDCacheKey key{};
  key.id_session_uid = id->session_uid;
  key.identifier = offsetof(MovieClip, cache);
  function_callback(id, &key, reinterpret_cast<void **>(&movie_clip->cache), 0, user_data);

  key.identifier = offsetof(MovieClip, tracking.camera.intrinsics);
  function_callback(id, &key, (&movie_clip->tracking.camera.intrinsics), 0, user_data);
}

static void movie_clip_foreach_path(ID *id, BPathForeachPathData *bpath_data)
{
  MovieClip *movie_clip = id_cast<MovieClip *>(id);
  BLK_bpath_foreach_path_fixed_process(
      bpath_data, movie_clip->filepath, sizeof(movie_clip->filepath));
}

static void write_movieTracks(BlendWriter *writer, ListBaseT<MovieTrackingTrack> *tracks)
{
  MovieTrackingTrack *track;

  track = tracks->first();
  while (track) {
    writer->write_struct(track);

    if (track->markers) {
      writer->write_struct_array(track->markersnr, track->markers);
    }

    track = track->next;
  }
}

static void write_moviePlaneTracks(BlendWriter *writer,
                                   ListBaseT<MovieTrackingPlaneTrack> *plane_tracks_base)
{
  for (MovieTrackingPlaneTrack &plane_track : *plane_tracks_base) {
    writer->write_struct(&plane_track);

    writer->write_pointer_array(plane_track.point_tracksnr, plane_track.point_tracks);
    writer->write_struct_array(plane_track.markersnr, plane_track.markers);
  }
}

static void write_movieReconstruction(BlendWriter *writer,
                                      MovieTrackingReconstruction *reconstruction)
{
  if (reconstruction->camnr) {
    writer->write_struct_array(reconstruction->camnr, reconstruction->cameras);
  }
}

static void movieclip_blend_write(BlendWriter *writer, ID *id, const void *id_address)
{
  MovieClip *clip = id_cast<MovieClip *>(id);

  /* Clean up, important in undo case to reduce false detection of changed datablocks. */
  clip->anim = nullptr;
  clip->tracking_context = nullptr;
  clip->tracking.stats = nullptr;

  MovieTracking *tracking = &clip->tracking;

  writer->write_id_struct(id_address, clip, [](BlendStructWriter<MovieClip> &struct_writer) {
    struct_writer.shallow_data.runtime = {};
  });
  BLK_id_blend_write(writer, &clip->id);

  for (MovieTrackingObject &object : tracking->objects) {
    writer->write_struct(&object);
    write_movieTracks(writer, &object.tracks);
    write_moviePlaneTracks(writer, &object.plane_tracks);
    write_movieReconstruction(writer, &object.reconstruction);
  }
}

static void direct_link_movieReconstruction(BlendDataReader *reader,
                                            MovieTrackingReconstruction *reconstruction)
{
  BLO_read_array_and_validate_size(reader, &reconstruction->cameras, &reconstruction->camnr);
}

static void direct_link_movieTracks(BlendDataReader *reader,
                                    ListBaseT<MovieTrackingTrack> *tracksbase)
{
  BLO_read_struct_list(reader, MovieTrackingTrack, tracksbase);

  for (MovieTrackingTrack &track : *tracksbase) {
    BLO_read_array_and_validate_size(reader, &track.markers, &track.markersnr);
  }
}

static void direct_link_moviePlaneTracks(BlendDataReader *reader,
                                         ListBaseT<MovieTrackingPlaneTrack> *plane_tracks_base)
{
  BLO_read_struct_list(reader, MovieTrackingPlaneTrack, plane_tracks_base);

  for (MovieTrackingPlaneTrack &plane_track : *plane_tracks_base) {
    BLO_read_pointer_array_and_validate_size(
        reader, &plane_track.point_tracks, &plane_track.point_tracksnr);
    for (int i = 0; i < plane_track.point_tracksnr; i++) {
      BLO_read_struct(reader, MovieTrackingTrack, &plane_track.point_tracks[i]);
    }

    BLO_read_array_and_validate_size(reader, &plane_track.markers, &plane_track.markersnr);
  }
}

static void movieclip_blend_read_data(BlendDataReader *reader, ID *id)
{
  MovieClip *clip = id_cast<MovieClip *>(id);
  MovieTracking *tracking = &clip->tracking;

  direct_link_movieTracks(reader, &tracking->tracks_legacy);
  direct_link_moviePlaneTracks(reader, &tracking->plane_tracks_legacy);
  direct_link_movieReconstruction(reader, &tracking->reconstruction_legacy);

  BLO_read_struct(reader, MovieTrackingTrack, &clip->tracking.act_track_legacy);
  BLO_read_struct(reader, MovieTrackingPlaneTrack, &clip->tracking.act_plane_track_legacy);

  clip->anim = nullptr;
  clip->tracking_context = nullptr;
  clip->tracking.stats = nullptr;

  /* Needed for proper versioning, will be nullptr for all newer files anyway. */
  BLO_read_struct(reader, MovieTrackingTrack, &clip->tracking.stabilization.rot_track_legacy);

  clip->tracking.dopesheet.ok = 0;
  clip->tracking.dopesheet.channels.clear_no_delete();
  clip->tracking.dopesheet.coverage_segments.clear_no_delete();

  BLO_read_struct_list(reader, MovieTrackingObject, &tracking->objects);

  for (MovieTrackingObject &object : tracking->objects) {
    direct_link_movieTracks(reader, &object.tracks);
    direct_link_moviePlaneTracks(reader, &object.plane_tracks);
    direct_link_movieReconstruction(reader, &object.reconstruction);

    BLO_read_struct(reader, MovieTrackingTrack, &object.active_track);
    BLO_read_struct(reader, MovieTrackingPlaneTrack, &object.active_plane_track);
  }

  movie_clip_runtime_reset(clip);
}

IDTypeInfo IDType_ID_MC = {
    .id_code = MovieClip::id_type,
    .id_filter = FILTER_ID_MC,
    .dependencies_id_types = FILTER_ID_GD_LEGACY | FILTER_ID_IM,
    .main_listbase_index = INDEX_ID_MC,
    .struct_size = sizeof(MovieClip),
    .name = "MovieClip",
    .name_plural = N_("movieclips"),
    .translation_context = BLDT_I18NCONTEXT_ID_MOVIECLIP,
    .flags = IDTYPE_FLAGS_APPEND_IS_REUSABLE,
    .asset_type_info = nullptr,

    .init_data = movie_clip_init_data,
    .copy_data = movie_clip_copy_data,
    .free_data = movie_clip_free_data,
    .make_local = nullptr,
    .foreach_id = movie_clip_foreach_id,
    .foreach_cache = movie_clip_foreach_cache,
    .foreach_path = movie_clip_foreach_path,
    .foreach_working_space_color = nullptr,
    .foreach_asset_weak_reference = nullptr,
    .owner_pointer_get = nullptr,

    .blend_write = movieclip_blend_write,
    .blend_read_data = movieclip_blend_read_data,
    .blend_read_after_liblink = nullptr,

    .blend_read_undo_preserve = nullptr,

    .lib_override_apply_post = nullptr,
};


static void free_buffers(MovieClip *clip)
{
  clip->cache = nullptr;
  clip->anim = nullptr;
  clip->runtime.gputextures.clear_no_delete();
}

MovieClip *BLK_movieclip_file_add(Main *bmain, const char *filepath)
{
  MovieClip *clip = static_cast<MovieClip *>(BLK_libblock_alloc(bmain, ID_MC, "MovieClip", 0));
  if (filepath) {
    STRNCPY_UTF8(clip->filepath, filepath);
  }
  return clip;
}

MovieClip *BLK_movieclip_file_add_exists_ex(Main *bmain, const char *filepath, bool *r_exists)
{
  if (r_exists) {
    *r_exists = false;
  }
  return BLK_movieclip_file_add(bmain, filepath);
}

MovieClip *BLK_movieclip_file_add_exists(Main *bmain, const char *filepath)
{
  return BLK_movieclip_file_add(bmain, filepath);
}

void BLK_movieclip_reload(Main * /*bmain*/, MovieClip * /*clip*/) {}
void BLK_movieclip_clear_cache(MovieClip *clip) { free_buffers(clip); }
void BLK_movieclip_clear_proxy_cache(MovieClip * /*clip*/) {}

ImBuf *BLK_movieclip_get_ibuf(MovieClip * /*clip*/, const MovieClipUser * /*user*/) { return nullptr; }
ImBuf *BLK_movieclip_get_postprocessed_ibuf(MovieClip * /*clip*/,
                                            const MovieClipUser * /*user*/,
                                            MovieClipPostprocFlag /*postprocess_flag*/)
{
  return nullptr;
}
ImBuf *BLK_movieclip_get_stable_ibuf(MovieClip * /*clip*/,
                                     const MovieClipUser * /*user*/,
                                     MovieClipPostprocFlag /*postprocess_flag*/,
                                     float /*r_loc*/[2],
                                     float * /*r_scale*/,
                                     float * /*r_angle*/)
{
  return nullptr;
}
ImBuf *BLK_movieclip_get_ibuf_flag(MovieClip * /*clip*/,
                                   const MovieClipUser * /*user*/,
                                   MovieClipFlag /*flag*/,
                                   MovieClipCacheFlag /*cache_flag*/)
{
  return nullptr;
}

void BLK_movieclip_get_size(MovieClip *clip,
                            const MovieClipUser * /*user*/,
                            int *r_width,
                            int *r_height)
{
  *r_width = clip->lastsize[0] ? clip->lastsize[0] : 1920;
  *r_height = clip->lastsize[1] ? clip->lastsize[1] : 1080;
}

void BLK_movieclip_get_size_fl(MovieClip *clip, const MovieClipUser *user, float r_size[2])
{
  int width, height;
  BLK_movieclip_get_size(clip, user, &width, &height);
  r_size[0] = float(width);
  r_size[1] = float(height);
}

int BLK_movieclip_get_duration(MovieClip *clip) { return clip->len; }
float BLK_movieclip_get_fps(MovieClip * /*clip*/) { return 0.0f; }

void BLK_movieclip_get_aspect(MovieClip *clip, float *aspx, float *aspy)
{
  *aspx = 1.0f;
  *aspy = (clip->aspx != 0.0f) ? (clip->aspy / clip->aspx) : 1.0f;
}

bool BLK_movieclip_has_frame(MovieClip * /*clip*/, const MovieClipUser * /*user*/) { return false; }

void BLK_movieclip_user_set_frame(MovieClipUser *user, int framenr) { user->framenr = framenr; }

void BLK_movieclip_update_scopes(MovieClip * /*clip*/,
                                 const MovieClipUser * /*user*/,
                                 MovieClipScopes * /*scopes*/)
{
}

void BLK_movieclip_get_cache_segments(MovieClip * /*clip*/,
                                      const MovieClipUser * /*user*/,
                                      int *r_totseg,
                                      int **r_points)
{
  *r_totseg = 0;
  *r_points = nullptr;
}

void BLK_movieclip_build_proxy_frame(MovieClip * /*clip*/,
                                     MovieClipFlag /*clip_flag*/,
                                     MovieDistortion * /*distortion*/,
                                     int /*cfra*/,
                                     const int * /*build_sizes*/,
                                     int /*build_count*/,
                                     bool /*undistorted*/)
{
}

void BLK_movieclip_build_proxy_frame_for_ibuf(MovieClip * /*clip*/,
                                              ImBuf * /*ibuf*/,
                                              MovieDistortion * /*distortion*/,
                                              int /*cfra*/,
                                              const int * /*build_sizes*/,
                                              int /*build_count*/,
                                              bool /*undistorted*/)
{
}

bool BLK_movieclip_proxy_enabled(MovieClip *clip) { return (clip->flag & MCLIP_USE_PROXY) != 0; }

float BLK_movieclip_remap_scene_to_clip_frame(const MovieClip *clip, float framenr)
{
  return framenr - float(clip->start_frame) + 1.0f;
}

float BLK_movieclip_remap_clip_to_scene_frame(const MovieClip *clip, float framenr)
{
  return framenr + float(clip->start_frame) - 1.0f;
}

void BLK_movieclip_filepath_for_frame(MovieClip *clip, const MovieClipUser * /*user*/, char *filepath)
{
  BLD_strncpy(filepath, clip->filepath, FILE_MAX);
}

ImBuf *BLK_movieclip_anim_ibuf_for_frame_no_lock(MovieClip * /*clip*/, const MovieClipUser * /*user*/)
{
  return nullptr;
}

bool BLK_movieclip_has_cached_frame(MovieClip * /*clip*/, const MovieClipUser * /*user*/)
{
  return false;
}

bool BLK_movieclip_put_frame_if_possible(MovieClip * /*clip*/,
                                         const MovieClipUser * /*user*/,
                                         ImBuf * /*ibuf*/)
{
  return false;
}

gpu::Texture *BLK_movieclip_get_gpu_texture(MovieClip * /*clip*/, MovieClipUser * /*cuser*/)
{
  return nullptr;
}

void BLK_movieclip_free_gputexture(MovieClip *clip) { clip->runtime.gputextures.clear_no_delete(); }

void BLK_movieclip_eval_update(Depsgraph * /*depsgraph*/, Main * /*bmain*/, MovieClip * /*clip*/) {}

}  // namespace blinder
