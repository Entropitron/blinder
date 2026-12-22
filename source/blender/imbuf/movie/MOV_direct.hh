/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

#pragma once

/** \file
 * \ingroup imbuf
 *
 * Direct movie encode and probe for the agent. MP4 and MOV go through
 * #MOV_write_begin. APNG is written from imbuf PNG frames when FFmpeg is
 * off or the caller asks for it.
 */

#include <cstddef>

namespace blinder {

struct MovieEncode;

struct MovieProbe {
  bool ok = false;
  int width = 0;
  int height = 0;
  int frame_count = 0;
  double duration = 0.0;
  double fps = 0.0;
  char format[16] = {};
  char codec[64] = {};
  char color_primaries[32] = {};
  char color_transfer[32] = {};
  char color_matrix[32] = {};
  bool has_audio = false;
  char audio_codec[64] = {};
  int audio_sample_rate = 0;
  int audio_channels = 0;
  double audio_duration = 0.0;
  char error[256] = {};
};

/** One audio clip mixed onto a movie timeline. */
struct MovieAudioTrack {
  char path[1024] = {};
  double start_s = 0.0;
  double source_start_s = 0.0;
  /** <= 0 means read to the end of the source segment. */
  double duration_s = 0.0;
  double volume = 1.0;
  double gain_db = 0.0;
  double fade_in_s = 0.0;
  double fade_out_s = 0.0;
  bool loop = false;
};

bool MOV_direct_ffmpeg_available();

/**
 * \param format: "mp4", "mov", or "apng". Without FFmpeg, mp4 and mov become apng.
 * \param colorspace: OCIO name. Empty or a BT.709 alias keeps the movie writer's default tags.
 * \param r_format: Actual container written ("mp4", "mov", or "apng").
 */
MovieEncode *MOV_direct_open(const char *filepath,
                             int width,
                             int height,
                             double fps,
                             const char *format,
                             const char *colorspace,
                             char *r_format,
                             int r_format_maxncpy,
                             char *r_error,
                             int r_error_maxncpy);

/** \param pixels: Top-down packed RGB or RGBA. \param size: width*height*3 or width*height*4. */
bool MOV_direct_write(MovieEncode *encode, const uint8_t *pixels, size_t size);

/** Finish the file and delete \a encode. Safe on null. */
bool MOV_direct_close(MovieEncode *encode, char *r_error, int r_error_maxncpy);

const char *MOV_direct_last_error(const MovieEncode *encode);

bool MOV_direct_probe(const char *filepath, MovieProbe *probe);

/** Fill audio fields on an already opened probe. Safe when the file has no audio. */
void MOV_direct_fill_audio_probe(const char *filepath, MovieProbe *probe);

/**
 * Stream-copy the video track and mux mixed AAC audio into \a output_path.
 * \a keep_existing_audio mixes the input movie's current audio under the new tracks.
 */
bool MOV_direct_mux_audio(const char *video_path,
                          const char *output_path,
                          const MovieAudioTrack *tracks,
                          int track_count,
                          bool keep_existing_audio,
                          char *r_error,
                          int r_error_maxncpy);

/** Decode the first audio stream to 48 kHz stereo PCM 16-bit WAV. */
bool MOV_direct_extract_audio(const char *source_path,
                              const char *wav_path,
                              char *r_error,
                              int r_error_maxncpy);

/** One source clip for #MOV_direct_edit. */
struct MovieEditClip {
  char path[1024] = {};
  double trim_start = 0.0;
  /** < 0 means unused. */
  double trim_end = -1.0;
  /** <= 0 means unused. Required for a still image. */
  double duration = 0.0;
  char transition[16] = "cut";
  double transition_duration = 0.5;
  bool mute_audio = false;
  double audio_volume = 1.0;
};

struct MovieEditSettings {
  char output_path[1024] = {};
  int width = 0;
  int height = 0;
  double fps = 0.0;
  char format[16] = {};
  /** < 0 means the encoder default. */
  double crf = -1.0;
};

struct MovieEditResult {
  char output_path[1024] = {};
  double duration = 0.0;
  int frames = 0;
  double fps = 0.0;
  int width = 0;
  int height = 0;
  int clip_count = 0;
  MovieProbe probe;
};

/**
 * Stitch clips with the linked FFmpeg libraries. Master audio uses the same
 * track records as #MOV_direct_mux_audio.
 */
bool MOV_direct_edit(const MovieEditClip *clips,
                     int clip_count,
                     const MovieEditSettings *settings,
                     const MovieAudioTrack *audio,
                     int audio_count,
                     MovieEditResult *result,
                     char *r_error,
                     int r_error_maxncpy);

/** Decode one video frame to top-down packed RGB. \a r_pixels must hold width*height*3. */
bool MOV_direct_read_rgb(const char *filepath,
                         int frame_index,
                         uint8_t *r_pixels,
                         int pixels_size,
                         int *r_width,
                         int *r_height,
                         char *r_error,
                         int r_error_maxncpy);

/** Decode audio to interleaved stereo float at 48 kHz. \a duration_s <= 0 reads to the end. */
bool MOV_direct_decode_audio(const char *path,
                             double source_start_s,
                             double duration_s,
                             float **r_samples,
                             int *r_sample_count,
                             char *r_error,
                             int r_error_maxncpy);

void MOV_direct_free_audio(float *samples);

}  // namespace blinder
