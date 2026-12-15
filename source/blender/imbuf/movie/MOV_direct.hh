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
  char error[256] = {};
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

}  // namespace blinder
