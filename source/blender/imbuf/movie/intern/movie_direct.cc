/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup imbuf
 */

#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <utility>

#include "BLD_fileops.hh"
#include "BLD_path_utils.hh"
#include "BLD_string.hh"
#include "BLD_utildefines.hh"
#include "BLD_vector.hh"

#include "BLD_scene_types.h"

#include "MEM_guardedalloc.h"

#include "IMB_colormanagement.hh"
#include "IMB_imbuf.hh"

#include "BLK_main.hh"
#include "BLK_report.hh"

#include "MOV_direct.hh"
#include "MOV_enums.hh"
#include "MOV_read.hh"
#include "MOV_util.hh"
#include "MOV_write.hh"

#ifdef WITH_FFMPEG
#  include "movie_read.hh"

#  include <cmath>

extern "C" {
#  include <libavcodec/avcodec.h>
#  include <libavutil/pixdesc.h>
}
#endif

namespace blinder {

struct MovieEncode {
  int width = 0;
  int height = 0;
  double fps = 0.0;
  int channels = 0;
  int frames_written = 0;
  bool failed = false;
  bool closed = false;
  bool use_ffmpeg = false;
  bool has_cicp = false;
  int cicp[4] = {};
  char filepath[FILE_MAX] = {};
  char format_name[16] = {};
  char error[512] = {};
  Vector<Vector<uint8_t>> png_frames;
#ifdef WITH_FFMPEG
  MovieWriter *writer = nullptr;
  Scene *scene = nullptr;
  ReportList *reports = nullptr;
#endif
};

static void set_error(MovieEncode *encode, const char *message)
{
  encode->failed = true;
  if (encode->error[0] == '\0') {
    BLD_strncpy(encode->error, message, sizeof(encode->error));
  }
}

static void ascii_lower(char *text)
{
  for (; *text != '\0'; text++) {
    if (*text >= 'A' && *text <= 'Z') {
      *text = char(*text - 'A' + 'a');
    }
  }
}

static void append_bytes(Vector<uint8_t> &out, const void *data, size_t length)
{
  if (length == 0 || data == nullptr) {
    return;
  }
  const int64_t old = out.size();
  out.resize(old + int64_t(length));
  memcpy(out.data() + old, data, length);
}

static void store_be16(uint8_t *dst, uint16_t value)
{
  dst[0] = uint8_t(value >> 8);
  dst[1] = uint8_t(value);
}

static void store_be32(uint8_t *dst, uint32_t value)
{
  dst[0] = uint8_t(value >> 24);
  dst[1] = uint8_t(value >> 16);
  dst[2] = uint8_t(value >> 8);
  dst[3] = uint8_t(value);
}

static uint16_t load_be16(const uint8_t *src)
{
  return uint16_t((uint16_t(src[0]) << 8) | uint16_t(src[1]));
}

static uint32_t load_be32(const uint8_t *src)
{
  return (uint32_t(src[0]) << 24) | (uint32_t(src[1]) << 16) | (uint32_t(src[2]) << 8) |
         uint32_t(src[3]);
}

static bool chunk_is(const char type[5], const char name[4])
{
  return memcmp(type, name, 4) == 0;
}

static uint32_t png_crc32(const uint8_t *data, size_t length)
{
  static uint32_t table[256] = {};
  static bool ready = false;
  if (!ready) {
    for (uint32_t index = 0; index < 256; index++) {
      uint32_t crc = index;
      for (int bit = 0; bit < 8; bit++) {
        crc = (crc & 1u) ? (0xedb88320u ^ (crc >> 1)) : (crc >> 1);
      }
      table[index] = crc;
    }
    ready = true;
  }

  uint32_t crc = 0xffffffffu;
  for (size_t index = 0; index < length; index++) {
    crc = table[(crc ^ data[index]) & 0xffu] ^ (crc >> 8);
  }
  return crc ^ 0xffffffffu;
}

static void write_png_chunk(Vector<uint8_t> &out, const char type[4], const uint8_t *data, uint32_t length)
{
  uint8_t header[8];
  store_be32(header, length);
  memcpy(header + 4, type, 4);
  append_bytes(out, header, sizeof(header));
  append_bytes(out, data, length);
  uint8_t crc_bytes[4];
  Vector<uint8_t> crc_input;
  append_bytes(crc_input, type, 4);
  append_bytes(crc_input, data, length);
  store_be32(crc_bytes, png_crc32(crc_input.data(), size_t(crc_input.size())));
  append_bytes(out, crc_bytes, sizeof(crc_bytes));
}

struct PngChunk {
  char type[5] = {};
  const uint8_t *bytes = nullptr;
  const uint8_t *data = nullptr;
  uint32_t data_length = 0;
  size_t total = 0;
};

static bool parse_png_chunks(const uint8_t *png,
                             size_t size,
                             Vector<PngChunk> &chunks,
                             char *error,
                             int error_maxncpy)
{
  static const uint8_t signature[8] = {137, 80, 78, 71, 13, 10, 26, 10};
  if (size < sizeof(signature) || memcmp(png, signature, sizeof(signature)) != 0) {
    BLD_strncpy(error, "encoded frame is not a PNG", error_maxncpy);
    return false;
  }

  size_t offset = sizeof(signature);
  while (offset + 12 <= size) {
    const uint32_t length = load_be32(png + offset);
    if (offset + 12 + size_t(length) > size) {
      BLD_strncpy(error, "truncated PNG frame", error_maxncpy);
      return false;
    }
    PngChunk chunk;
    memcpy(chunk.type, png + offset + 4, 4);
    chunk.type[4] = '\0';
    chunk.bytes = png + offset;
    chunk.data = png + offset + 8;
    chunk.data_length = length;
    chunk.total = 12 + size_t(length);
    chunks.append(chunk);
    offset += chunk.total;
    if (chunk_is(chunk.type, "IEND")) {
      return true;
    }
  }

  BLD_strncpy(error, "PNG frame is missing IEND", error_maxncpy);
  return false;
}

static void apng_delay(double fps, uint16_t &num, uint16_t &den)
{
  const double nearest = std::round(fps);
  if (std::abs(fps - nearest) < 1.0e-3 && nearest >= 1.0 && nearest <= 65535.0) {
    num = 1;
    den = uint16_t(nearest);
    return;
  }

  int den_i = 10000;
  int num_i = int(std::lround(10000.0 / fps));
  if (num_i < 1) {
    num_i = 1;
  }
  int div = num_i;
  int rem = den_i;
  while (rem != 0) {
    const int next = div % rem;
    div = rem;
    rem = next;
  }
  if (div > 0) {
    num_i /= div;
    den_i /= div;
  }
  num = uint16_t(num_i > 65535 ? 65535 : num_i);
  den = uint16_t(den_i > 65535 ? 65535 : den_i);
}

static void write_fctl(Vector<uint8_t> &out,
                       uint32_t sequence,
                       uint32_t width,
                       uint32_t height,
                       uint16_t delay_num,
                       uint16_t delay_den)
{
  uint8_t data[26] = {};
  store_be32(data + 0, sequence);
  store_be32(data + 4, width);
  store_be32(data + 8, height);
  store_be16(data + 20, delay_num);
  store_be16(data + 22, delay_den);
  data[24] = 0;
  data[25] = 0;
  write_png_chunk(out, "fcTL", data, sizeof(data));
}

static bool apng_finish(MovieEncode *encode)
{
  if (encode->png_frames.is_empty()) {
    set_error(encode, "no frames were written");
    return false;
  }

  uint16_t delay_num = 1;
  uint16_t delay_den = 1;
  apng_delay(encode->fps, delay_num, delay_den);

  Vector<uint8_t> out;
  static const uint8_t signature[8] = {137, 80, 78, 71, 13, 10, 26, 10};
  append_bytes(out, signature, sizeof(signature));

  char error[256];
  Vector<PngChunk> first;
  const Vector<uint8_t> &first_png = encode->png_frames[0];
  if (!parse_png_chunks(first_png.data(), size_t(first_png.size()), first, error, sizeof(error))) {
    set_error(encode, error);
    return false;
  }

  bool wrote_actl = false;
  bool wrote_fctl = false;
  uint32_t sequence = 0;
  uint32_t frame_w = uint32_t(encode->width);
  uint32_t frame_h = uint32_t(encode->height);
  for (const PngChunk &chunk : first) {
    if (chunk_is(chunk.type, "IEND") || chunk_is(chunk.type, "IDAT")) {
      if (chunk_is(chunk.type, "IDAT")) {
        if (!wrote_actl) {
          set_error(encode, "PNG frame is missing IHDR");
          return false;
        }
        if (!wrote_fctl) {
          write_fctl(out, sequence++, frame_w, frame_h, delay_num, delay_den);
          wrote_fctl = true;
        }
        append_bytes(out, chunk.bytes, chunk.total);
      }
      continue;
    }

    append_bytes(out, chunk.bytes, chunk.total);
    if (chunk_is(chunk.type, "IHDR")) {
      if (chunk.data_length < 8) {
        set_error(encode, "PNG IHDR is truncated");
        return false;
      }
      frame_w = load_be32(chunk.data);
      frame_h = load_be32(chunk.data + 4);
      uint8_t actl[8];
      store_be32(actl, uint32_t(encode->png_frames.size()));
      store_be32(actl + 4, 1);
      write_png_chunk(out, "acTL", actl, sizeof(actl));
      if (encode->has_cicp) {
        uint8_t cicp[4];
        for (int index = 0; index < 4; index++) {
          cicp[index] = uint8_t(encode->cicp[index]);
        }
        write_png_chunk(out, "cICP", cicp, sizeof(cicp));
      }
      wrote_actl = true;
    }
  }
  if (!wrote_fctl) {
    set_error(encode, "PNG frame has no image data");
    return false;
  }

  for (int64_t frame = 1; frame < encode->png_frames.size(); frame++) {
    Vector<PngChunk> chunks;
    const Vector<uint8_t> &png = encode->png_frames[frame];
    if (!parse_png_chunks(png.data(), size_t(png.size()), chunks, error, sizeof(error))) {
      set_error(encode, error);
      return false;
    }
    Vector<uint8_t> payload;
    for (const PngChunk &chunk : chunks) {
      if (chunk_is(chunk.type, "IDAT")) {
        append_bytes(payload, chunk.data, chunk.data_length);
      }
    }
    if (payload.is_empty()) {
      set_error(encode, "PNG frame has no image data");
      return false;
    }
    write_fctl(out, sequence++, frame_w, frame_h, delay_num, delay_den);
    Vector<uint8_t> fdat;
    uint8_t seq_bytes[4];
    store_be32(seq_bytes, sequence++);
    append_bytes(fdat, seq_bytes, sizeof(seq_bytes));
    append_bytes(fdat, payload.data(), size_t(payload.size()));
    write_png_chunk(out, "fdAT", fdat.data(), uint32_t(fdat.size()));
  }

  write_png_chunk(out, "IEND", nullptr, 0);

  if (!BLD_file_ensure_parent_dir_exists(encode->filepath)) {
    set_error(encode, "could not create the output directory");
    return false;
  }
  FILE *file = fopen(encode->filepath, "wb");
  if (file == nullptr) {
    set_error(encode, "could not open the APNG file");
    return false;
  }
  const size_t written = fwrite(out.data(), 1, size_t(out.size()), file);
  const int close_error = fclose(file);
  if (written != size_t(out.size()) || close_error != 0) {
    set_error(encode, "could not write the APNG file");
    return false;
  }
  return true;
}

static const char *colorspace_alias(const char *lower)
{
  if (STREQ(lower, "display p3") || STREQ(lower, "displayp3") || STREQ(lower, "p3")) {
    return "Display P3";
  }
  if (STREQ(lower, "bt2020") || STREQ(lower, "rec2020") || STREQ(lower, "rec.2020")) {
    return "Rec.2020";
  }
  if (STREQ(lower, "pq") || STREQ(lower, "rec2100-pq") || STREQ(lower, "rec.2100-pq")) {
    return "Rec.2100-PQ";
  }
  if (STREQ(lower, "srgb")) {
    return "sRGB";
  }
  return nullptr;
}

static const char *colorspace_interop_alias(const char *lower)
{
  if (STREQ(lower, "display p3") || STREQ(lower, "displayp3") || STREQ(lower, "p3")) {
    return "srgb_p3d65_display";
  }
  if (STREQ(lower, "bt2020") || STREQ(lower, "rec2020") || STREQ(lower, "rec.2020")) {
    return "blender:g24_rec2020_display";
  }
  if (STREQ(lower, "pq") || STREQ(lower, "rec2100-pq") || STREQ(lower, "rec.2100-pq")) {
    return "pq_rec2020_display";
  }
  if (STREQ(lower, "srgb")) {
    return "srgb_rec709_display";
  }
  return nullptr;
}

static bool is_bt709_name(const char *lower)
{
  return STREQ(lower, "bt709") || STREQ(lower, "rec709") || STREQ(lower, "rec.709") ||
         STREQ(lower, "bt.709");
}

static const ColorSpace *find_colorspace(const char *name)
{
  const ColorSpace *space = IMB_colormanagement_space_get_named(name);
  if (space == nullptr) {
    space = IMB_colormanagement_space_from_interop_id(name);
  }
  return space;
}

struct ResolvedColor {
  const ColorSpace *space = nullptr;
  bool has_cicp = false;
  int cicp[4] = {};
};

static bool resolve_colorspace(const char *colorspace,
                               ResolvedColor *resolved,
                               char *error,
                               int error_maxncpy)
{
  *resolved = {};
  if (colorspace == nullptr || colorspace[0] == '\0') {
    return true;
  }

  char lower[128];
  BLD_strncpy(lower, colorspace, sizeof(lower));
  ascii_lower(lower);
  if (is_bt709_name(lower)) {
    resolved->has_cicp = true;
    resolved->cicp[0] = 1;
    resolved->cicp[1] = 1;
    resolved->cicp[2] = 1;
    resolved->cicp[3] = 0;
    return true;
  }

  const ColorSpace *space = find_colorspace(colorspace);
  if (space == nullptr) {
    const char *alias = colorspace_alias(lower);
    if (alias != nullptr) {
      space = find_colorspace(alias);
    }
  }
  if (space == nullptr) {
    const char *interop = colorspace_interop_alias(lower);
    if (interop != nullptr) {
      space = find_colorspace(interop);
    }
  }
  if (space == nullptr) {
    BLD_snprintf(error, error_maxncpy, "unknown colorspace \"%s\"", colorspace);
    return false;
  }
  if (!IMB_colormanagement_space_to_cicp(
          space, ColorManagedFileOutput::Video, false, resolved->cicp))
  {
    BLD_snprintf(
        error, error_maxncpy, "colorspace \"%s\" cannot be tagged in a movie", colorspace);
    return false;
  }
  /* The movie writer retags sRGB-on-Rec.709 as BT.709. Keep APNG tags aligned. */
  if (resolved->cicp[0] == 1 && resolved->cicp[1] == 13 && resolved->cicp[2] == 1) {
    resolved->cicp[1] = 1;
  }
  resolved->space = space;
  resolved->has_cicp = true;
  return true;
}

#ifdef WITH_FFMPEG
static void copy_report_error(const ReportList *reports,
                              char *error,
                              int error_maxncpy,
                              const char *fallback)
{
  const char *message = nullptr;
  if (reports != nullptr) {
    for (const Report *report = reports->list.first(); report != nullptr; report = report->next) {
      if ((report->type & int(RPT_ERROR_ALL)) != 0 && report->message != nullptr) {
        message = report->message;
      }
    }
  }
  BLD_strncpy(error, message != nullptr ? message : fallback, error_maxncpy);
}
#endif

static void release_ffmpeg(MovieEncode *encode)
{
#ifdef WITH_FFMPEG
  if (encode->writer != nullptr) {
    MOV_write_end(encode->writer);
    encode->writer = nullptr;
  }
  if (encode->scene != nullptr) {
    MEM_delete(encode->scene);
    encode->scene = nullptr;
  }
  if (encode->reports != nullptr) {
    BLK_reports_free(encode->reports);
    MEM_delete(encode->reports);
    encode->reports = nullptr;
  }
#else
  UNUSED_VARS(encode);
#endif
}

#ifdef WITH_FFMPEG
static bool open_ffmpeg(MovieEncode *encode, const ColorSpace *colorspace_override, char *error, int error_n)
{
  Scene *scene = MEM_new<Scene>(__func__);
  scene->r.stamp = 0;
  scene->r.scemode &= ~int(R_EXTENSION);
  scene->r.sfra = 1;
  scene->r.efra = 1;
  BLD_strncpy(scene->r.pic, encode->filepath, sizeof(scene->r.pic));

  int fps_num = int(std::lround(encode->fps));
  if (fps_num < 1) {
    fps_num = 1;
  }
  scene->r.frs_sec = fps_num;
  scene->r.frs_sec_base = float(double(fps_num) / encode->fps);
  scene->r.xasp = 1.0f;
  scene->r.yasp = 1.0f;
  scene->r.im_format.imtype = R_IMF_IMTYPE_FFMPEG;
  scene->r.im_format.media_type = MEDIA_TYPE_VIDEO;
  scene->r.im_format.depth = R_IMF_CHAN_DEPTH_8;
  scene->r.im_format.color_mode = ImColorMode::RGB;

  const bool is_mov = STREQ(encode->format_name, "mov");
  scene->r.ffcodecdata.type = is_mov ? FFMPEG_MOV : FFMPEG_MPEG4;
  scene->r.ffcodecdata.audio_codec_id_set(FFMPEG_CODEC_ID_NONE);
  MOV_validate_output_settings(&scene->r, &scene->r.im_format);
  scene->r.ffcodecdata.type = is_mov ? FFMPEG_MOV : FFMPEG_MPEG4;
  scene->r.ffcodecdata.audio_codec_id_set(FFMPEG_CODEC_ID_NONE);

  ReportList *reports = MEM_new<ReportList>(__func__);
  BLK_reports_init(reports, RPT_STORE | RPT_PRINT_HANDLED_BY_OWNER);

  MovieWriter *writer = MOV_write_begin(scene,
                                        nullptr,
                                        &scene->r,
                                        &scene->r.im_format,
                                        encode->width,
                                        encode->height,
                                        reports,
                                        false,
                                        "",
                                        colorspace_override);
  if (writer == nullptr) {
    copy_report_error(reports, error, error_n, "failed to open the movie writer");
    BLK_reports_free(reports);
    MEM_delete(reports);
    MEM_delete(scene);
    return false;
  }

  encode->writer = writer;
  encode->scene = scene;
  encode->reports = reports;
  encode->use_ffmpeg = true;
  return true;
}
#endif

static ImBuf *imbuf_from_frame(const MovieEncode *encode, const uint8_t *pixels, int channels)
{
  ImBuf *ibuf = IMB_allocImBuf(unsigned(encode->width),
                               unsigned(encode->height),
                               ImBufFlags::ByteData | ImBufFlags::UninitializedPixels);
  if (ibuf == nullptr) {
    return nullptr;
  }
  ibuf->color_mode = (channels == 4) ? ImColorMode::RGBA : ImColorMode::RGB;
  uint8_t *dst = ibuf->byte_data_for_write();
  const int width = encode->width;
  const int height = encode->height;
  for (int y = 0; y < height; y++) {
    uint8_t *row = dst + size_t(height - 1 - y) * size_t(width) * 4;
    const uint8_t *src = pixels + size_t(y) * size_t(width) * size_t(channels);
    for (int x = 0; x < width; x++) {
      row[0] = src[0];
      row[1] = src[1];
      row[2] = src[2];
      row[3] = (channels == 4) ? src[3] : 255;
      row += 4;
      src += channels;
    }
  }
  return ibuf;
}

static bool write_apng_frame(MovieEncode *encode, const uint8_t *pixels, int channels)
{
  ImBuf *ibuf = imbuf_from_frame(encode, pixels, channels);
  if (ibuf == nullptr) {
    set_error(encode, "failed to allocate a frame");
    return false;
  }
  ibuf->ftype = IMB_FTYPE_PNG;
  Vector<uint8_t> png = IMB_save_image_to_buffer(ibuf, ImBufFlags::Zero);
  IMB_freeImBuf(ibuf);
  if (png.is_empty()) {
    set_error(encode, "failed to encode a PNG frame");
    return false;
  }
  encode->png_frames.append(std::move(png));
  encode->frames_written++;
  return true;
}

#ifdef WITH_FFMPEG
static bool write_ffmpeg_frame(MovieEncode *encode, const uint8_t *pixels, int channels)
{
  ImBuf *ibuf = imbuf_from_frame(encode, pixels, channels);
  if (ibuf == nullptr) {
    set_error(encode, "failed to allocate a frame");
    return false;
  }
  const bool ok = MOV_write_append(encode->writer,
                                   encode->scene,
                                   nullptr,
                                   &encode->scene->r,
                                   &encode->scene->r.im_format,
                                   1,
                                   encode->frames_written + 1,
                                   ibuf,
                                   "",
                                   encode->reports);
  IMB_freeImBuf(ibuf);
  if (!ok) {
    char error[512];
    copy_report_error(encode->reports, error, sizeof(error), "failed to write a movie frame");
    set_error(encode, error);
    return false;
  }
  encode->frames_written++;
  return true;
}
#endif

bool MOV_direct_ffmpeg_available()
{
#ifdef WITH_FFMPEG
  return true;
#else
  return false;
#endif
}

const char *MOV_direct_last_error(const MovieEncode *encode)
{
  if (encode == nullptr || encode->error[0] == '\0') {
    return "movie writer failed";
  }
  return encode->error;
}

MovieEncode *MOV_direct_open(const char *filepath,
                             int width,
                             int height,
                             double fps,
                             const char *format,
                             const char *colorspace,
                             char *r_format,
                             int r_format_maxncpy,
                             char *r_error,
                             int r_error_maxncpy)
{
  auto fail = [&](const char *message) -> MovieEncode * {
    if (r_error != nullptr && r_error_maxncpy > 0) {
      BLD_strncpy(r_error, message, r_error_maxncpy);
    }
    return nullptr;
  };

  if (filepath == nullptr || filepath[0] == '\0') {
    return fail("output path is empty");
  }
  if (strlen(filepath) >= FILE_MAX) {
    return fail("output path is too long");
  }
  if (width <= 0 || height <= 0 || !(fps > 0.0) || width > 16384 || height > 16384) {
    return fail("width, height, and fps must be positive and at most 16384");
  }

  const char *requested = (format != nullptr && format[0] != '\0') ? format : "mp4";
  char format_key[16];
  BLD_strncpy(format_key, requested, sizeof(format_key));
  ascii_lower(format_key);
  const bool want_apng = STREQ(format_key, "apng");
  const bool want_mov = STREQ(format_key, "mov");
  const bool want_mp4 = STREQ(format_key, "mp4");
  if (!want_apng && !want_mov && !want_mp4) {
    return fail("format must be mp4, mov, or apng");
  }

  ResolvedColor resolved;
  char error[512];
  if (!resolve_colorspace(colorspace, &resolved, error, sizeof(error))) {
    return fail(error);
  }

#ifdef WITH_FFMPEG
  const bool have_ffmpeg = true;
#else
  const bool have_ffmpeg = false;
#endif
  const bool use_ffmpeg = have_ffmpeg && !want_apng;
  if (use_ffmpeg && ((width % 2) != 0 || (height % 2) != 0)) {
    return fail("mp4 and mov need even width and height");
  }

  MovieEncode *encode = MEM_new<MovieEncode>(__func__);
  encode->width = width;
  encode->height = height;
  encode->fps = fps;
  BLD_strncpy(encode->filepath, filepath, sizeof(encode->filepath));
  BLD_path_abs(encode->filepath, BLK_main_blendfile_path_from_global());
  if (want_mov && use_ffmpeg) {
    BLD_strncpy(encode->format_name, "mov", sizeof(encode->format_name));
  }
  else if (use_ffmpeg) {
    BLD_strncpy(encode->format_name, "mp4", sizeof(encode->format_name));
  }
  else {
    BLD_strncpy(encode->format_name, "apng", sizeof(encode->format_name));
    encode->has_cicp = resolved.has_cicp;
    for (int index = 0; index < 4; index++) {
      encode->cicp[index] = resolved.cicp[index];
    }
  }

  if (use_ffmpeg) {
#ifdef WITH_FFMPEG
    if (!open_ffmpeg(encode, resolved.space, error, sizeof(error))) {
      BLD_strncpy(encode->error, error, sizeof(encode->error));
      encode->failed = true;
      MOV_direct_close(encode, nullptr, 0);
      return fail(error);
    }
#endif
  }
  else if (!BLD_file_ensure_parent_dir_exists(encode->filepath)) {
    MOV_direct_close(encode, nullptr, 0);
    return fail("could not create the output directory");
  }

  if (r_format != nullptr && r_format_maxncpy > 0) {
    BLD_strncpy(r_format, encode->format_name, r_format_maxncpy);
  }
  return encode;
}

bool MOV_direct_write(MovieEncode *encode, const uint8_t *pixels, size_t size)
{
  if (encode == nullptr || encode->closed) {
    return false;
  }
  if (encode->failed) {
    return false;
  }
  const size_t pixel_count = size_t(encode->width) * size_t(encode->height);
  const bool rgba = size == pixel_count * 4;
  const bool rgb = size == pixel_count * 3;
  if (pixels == nullptr || (!rgb && !rgba)) {
    set_error(encode, "frame must be packed RGB or RGBA");
    return false;
  }
  const int channels = rgba ? 4 : 3;
  if (encode->channels == 0) {
    encode->channels = channels;
  }
  else if (encode->channels != channels) {
    set_error(encode, "all frames must use the same number of channels");
    return false;
  }

#ifdef WITH_FFMPEG
  if (encode->use_ffmpeg) {
    return write_ffmpeg_frame(encode, pixels, channels);
  }
#endif
  return write_apng_frame(encode, pixels, channels);
}

bool MOV_direct_close(MovieEncode *encode, char *r_error, int r_error_maxncpy)
{
  if (encode == nullptr) {
    return true;
  }

  bool ok = !encode->failed;
  if (!encode->closed) {
#ifdef WITH_FFMPEG
    if (encode->use_ffmpeg) {
      if (encode->writer != nullptr) {
        MOV_write_end(encode->writer);
        encode->writer = nullptr;
      }
      if (encode->frames_written == 0 && !encode->failed) {
        set_error(encode, "no frames were written");
        ok = false;
      }
    }
    else
#endif
    if (!encode->use_ffmpeg) {
      if (!encode->png_frames.is_empty()) {
        if (!apng_finish(encode)) {
          ok = false;
        }
      }
      else if (!encode->failed) {
        set_error(encode, "no frames were written");
        ok = false;
      }
    }
    encode->closed = true;
    release_ffmpeg(encode);
  }

  if (r_error != nullptr && r_error_maxncpy > 0) {
    BLD_strncpy(r_error, encode->error, r_error_maxncpy);
  }
  MEM_delete(encode);
  return ok;
}

static const char *cicp_primary_name(int value)
{
  switch (value) {
    case 1:
      return "bt709";
    case 2:
      return "unspecified";
    case 9:
      return "bt2020";
    case 11:
      return "smpte431";
    case 12:
      return "smpte432";
    default:
      return nullptr;
  }
}

static const char *cicp_transfer_name(int value)
{
  switch (value) {
    case 1:
      return "bt709";
    case 2:
      return "unspecified";
    case 8:
      return "linear";
    case 13:
      return "iec61966-2-1";
    case 16:
      return "smpte2084";
    case 18:
      return "arib-std-b67";
    default:
      return nullptr;
  }
}

static const char *cicp_matrix_name(int value)
{
  switch (value) {
    case 0:
      return "rgb";
    case 1:
      return "bt709";
    case 2:
      return "unspecified";
    case 9:
      return "bt2020nc";
    default:
      return nullptr;
  }
}

static void copy_cicp_name(char *dst, int dst_maxncpy, int value, const char *(*known)(int))
{
  const char *name = known(value);
  if (name != nullptr) {
    BLD_strncpy(dst, name, dst_maxncpy);
  }
  else {
    BLD_snprintf(dst, dst_maxncpy, "%d", value);
  }
}

static bool read_entire_file(FILE *file, Vector<uint8_t> &out, char *error, int error_maxncpy)
{
  if (fseek(file, 0, SEEK_END) != 0) {
    BLD_strncpy(error, "cannot read the file", error_maxncpy);
    return false;
  }
  const long end = ftell(file);
  if (end < 8 || fseek(file, 0, SEEK_SET) != 0) {
    BLD_strncpy(error, "cannot read the file", error_maxncpy);
    return false;
  }
  out.resize(int64_t(end));
  if (fread(out.data(), 1, size_t(end), file) != size_t(end)) {
    BLD_strncpy(error, "cannot read the file", error_maxncpy);
    return false;
  }
  return true;
}

static bool probe_png(const uint8_t *bytes, size_t size, MovieProbe *probe)
{
  Vector<PngChunk> chunks;
  if (!parse_png_chunks(bytes, size, chunks, probe->error, sizeof(probe->error))) {
    return false;
  }

  int fctl_count = 0;
  bool saw_actl = false;
  double duration = 0.0;
  BLD_strncpy(probe->color_primaries, "unspecified", sizeof(probe->color_primaries));
  BLD_strncpy(probe->color_transfer, "unspecified", sizeof(probe->color_transfer));
  BLD_strncpy(probe->color_matrix, "unspecified", sizeof(probe->color_matrix));

  for (const PngChunk &chunk : chunks) {
    if (chunk_is(chunk.type, "IHDR") && chunk.data_length >= 8) {
      probe->width = int(load_be32(chunk.data));
      probe->height = int(load_be32(chunk.data + 4));
    }
    else if (chunk_is(chunk.type, "acTL") && chunk.data_length >= 4) {
      saw_actl = true;
      probe->frame_count = int(load_be32(chunk.data));
    }
    else if (chunk_is(chunk.type, "fcTL") && chunk.data_length >= 26) {
      fctl_count++;
      const uint16_t delay_num = load_be16(chunk.data + 20);
      uint16_t delay_den = load_be16(chunk.data + 22);
      if (delay_den == 0) {
        delay_den = 100;
      }
      duration += double(delay_num) / double(delay_den);
    }
    else if (chunk_is(chunk.type, "cICP") && chunk.data_length >= 4) {
      copy_cicp_name(
          probe->color_primaries, sizeof(probe->color_primaries), chunk.data[0], cicp_primary_name);
      copy_cicp_name(
          probe->color_transfer, sizeof(probe->color_transfer), chunk.data[1], cicp_transfer_name);
      copy_cicp_name(
          probe->color_matrix, sizeof(probe->color_matrix), chunk.data[2], cicp_matrix_name);
    }
  }

  if (probe->width <= 0 || probe->height <= 0) {
    BLD_strncpy(probe->error, "PNG is missing IHDR", sizeof(probe->error));
    return false;
  }
  if (fctl_count > 0) {
    probe->frame_count = fctl_count;
  }
  else if (!saw_actl) {
    probe->frame_count = 1;
  }
  probe->duration = duration;
  if (duration > 0.0 && probe->frame_count > 0) {
    probe->fps = double(probe->frame_count) / duration;
  }
  const char *format_name = saw_actl ? "apng" : "png";
  BLD_strncpy(probe->format, format_name, sizeof(probe->format));
  BLD_strncpy(probe->codec, format_name, sizeof(probe->codec));
  probe->ok = true;
  probe->error[0] = '\0';
  return true;
}

#ifdef WITH_FFMPEG
static const char *color_name_or_unspecified(const char *name)
{
  return (name != nullptr && name[0] != '\0') ? name : "unspecified";
}

static bool probe_ffmpeg(const char *filepath, MovieProbe *probe)
{
  MovieReader *anim = MOV_open_file(filepath, ImBufFlags::Zero, 0, false, nullptr);
  if (anim == nullptr || !MOV_is_initialized_and_valid(anim) || anim->codec_ctx == nullptr) {
    BLD_snprintf(probe->error, sizeof(probe->error), "cannot read movie \"%s\"", filepath);
    MOV_close(anim);
    return false;
  }

  probe->width = MOV_get_image_width(anim);
  probe->height = MOV_get_image_height(anim);
  int frames = MOV_get_duration_frames(anim);
  if (frames <= 0) {
    frames = 0;
    for (int index = 0; index < 100000; index++) {
      ImBuf *image = MOV_decode_frame(anim, index, IMB_PROXY_NONE);
      if (image == nullptr) {
        break;
      }
      IMB_freeImBuf(image);
      frames++;
    }
  }
  const float fps = MOV_get_fps(anim);
  probe->frame_count = frames;
  probe->fps = double(fps);
  if (fps > 0.0f && frames > 0) {
    probe->duration = double(frames) / double(fps);
  }

  const AVCodecContext *codec = anim->codec_ctx;
  BLD_strncpy(probe->codec,
              color_name_or_unspecified(avcodec_get_name(codec->codec_id)),
              sizeof(probe->codec));
  BLD_strncpy(probe->color_primaries,
              color_name_or_unspecified(av_color_primaries_name(codec->color_primaries)),
              sizeof(probe->color_primaries));
  BLD_strncpy(probe->color_transfer,
              color_name_or_unspecified(av_color_transfer_name(codec->color_trc)),
              sizeof(probe->color_transfer));
  BLD_strncpy(probe->color_matrix,
              color_name_or_unspecified(av_color_space_name(codec->colorspace)),
              sizeof(probe->color_matrix));

  const char *dot = strrchr(filepath, '.');
  const char *format_name = "mp4";
  if (dot != nullptr && BLD_strcasecmp(dot, ".mov") == 0) {
    format_name = "mov";
  }
  else if (dot != nullptr && BLD_strcasecmp(dot, ".webm") == 0) {
    format_name = "webm";
  }
  BLD_strncpy(probe->format, format_name, sizeof(probe->format));
  probe->ok = true;
  MOV_close(anim);
  MOV_direct_fill_audio_probe(filepath, probe);
  return true;
}
#endif

bool MOV_direct_probe(const char *filepath, MovieProbe *probe)
{
  if (probe == nullptr) {
    return false;
  }
  *probe = {};
  if (filepath == nullptr || filepath[0] == '\0') {
    BLD_strncpy(probe->error, "empty path", sizeof(probe->error));
    return false;
  }

  FILE *file = fopen(filepath, "rb");
  if (file == nullptr) {
    BLD_snprintf(probe->error, sizeof(probe->error), "cannot open \"%s\"", filepath);
    return false;
  }
  uint8_t signature[8] = {};
  const size_t signature_n = fread(signature, 1, sizeof(signature), file);
  const bool is_png = signature_n == sizeof(signature) && signature[0] == 137 &&
                      signature[1] == 80 && signature[2] == 78 && signature[3] == 71;
  if (is_png) {
    Vector<uint8_t> bytes;
    const bool read_ok = read_entire_file(file, bytes, probe->error, sizeof(probe->error));
    fclose(file);
    if (!read_ok) {
      return false;
    }
    return probe_png(bytes.data(), size_t(bytes.size()), probe);
  }
  fclose(file);

#ifdef WITH_FFMPEG
  return probe_ffmpeg(filepath, probe);
#else
  BLD_strncpy(probe->error, "FFmpeg movie reading is not available", sizeof(probe->error));
  return false;
#endif
}

}  // namespace blinder
