/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup imbuf
 *
 * Stitch movie and still clips with the linked FFmpeg libraries.
 * This file does not start an ffmpeg process.
 */

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "BLD_fileops.hh"
#include "BLD_string.hh"
#include "BLD_utildefines.hh"

#include "MOV_direct.hh"

#ifdef WITH_FFMPEG
extern "C" {
#  include <libavcodec/avcodec.h>
#  include <libavformat/avformat.h>
#  include <libavutil/imgutils.h>
#  include <libavutil/opt.h>
#  include <libswscale/swscale.h>

#  include "ffmpeg_compat.h"
}
#endif

namespace blinder {

static void set_error(char *error, int error_n, const char *message)
{
  if (error != nullptr && error_n > 0) {
    BLD_strncpy(error, message != nullptr ? message : "video edit failed", error_n);
  }
}

#ifndef WITH_FFMPEG

bool MOV_direct_edit(const MovieEditClip * /*clips*/,
                     int /*clip_count*/,
                     const MovieEditSettings * /*settings*/,
                     const MovieAudioTrack * /*audio*/,
                     int /*audio_count*/,
                     MovieEditResult * /*result*/,
                     char *r_error,
                     int r_error_maxncpy)
{
  set_error(r_error, r_error_maxncpy, "FFmpeg video editing is not available");
  return false;
}

bool MOV_direct_read_rgb(const char * /*filepath*/,
                         int /*frame_index*/,
                         uint8_t * /*r_pixels*/,
                         int /*pixels_size*/,
                         int * /*r_width*/,
                         int * /*r_height*/,
                         char *r_error,
                         int r_error_maxncpy)
{
  set_error(r_error, r_error_maxncpy, "FFmpeg video decoding is not available");
  return false;
}

#else

static constexpr int kSampleRate = 48000;
static constexpr int kChannels = 2;

static void set_av_error(char *error, int error_n, const char *prefix, int code)
{
  char detail[AV_ERROR_MAX_STRING_SIZE];
  av_strerror(code, detail, sizeof(detail));
  char message[512];
  BLD_snprintf(message, sizeof(message), "%s: %s", prefix, detail);
  set_error(error, error_n, message);
}

static bool has_suffix_ci(const char *path, const char *suffix)
{
  if (path == nullptr || suffix == nullptr) {
    return false;
  }
  const size_t path_n = strlen(path);
  const size_t suffix_n = strlen(suffix);
  if (path_n < suffix_n) {
    return false;
  }
  for (size_t index = 0; index < suffix_n; index++) {
    char a = path[path_n - suffix_n + index];
    char b = suffix[index];
    if (a >= 'A' && a <= 'Z') {
      a = char(a - 'A' + 'a');
    }
    if (b >= 'A' && b <= 'Z') {
      b = char(b - 'A' + 'a');
    }
    if (a != b) {
      return false;
    }
  }
  return true;
}

static bool is_still_path(const char *path)
{
  return has_suffix_ci(path, ".png") || has_suffix_ci(path, ".jpg") || has_suffix_ci(path, ".jpeg") ||
         has_suffix_ci(path, ".bmp") || has_suffix_ci(path, ".tif") || has_suffix_ci(path, ".tiff") ||
         has_suffix_ci(path, ".webp") || has_suffix_ci(path, ".exr");
}

struct SourceFrame {
  double time = 0.0;
  std::vector<uint8_t> rgb;
};

static bool open_input(const char *path, AVFormatContext **format, char *error, int error_n);

struct LoadedClip {
  double duration = 0.0;
  double overlap = 0.0;
  double start = 0.0;
  std::string transition = "cut";
  bool has_audio = false;
  std::vector<SourceFrame> frames;
  std::vector<float> audio;
};

static bool peek_video(const char *path,
                       int *r_width,
                       int *r_height,
                       double *r_fps,
                       char *error,
                       int error_n)
{
  AVFormatContext *format = nullptr;
  if (!open_input(path, &format, error, error_n)) {
    return false;
  }
  const int stream_index = av_find_best_stream(format, AVMEDIA_TYPE_VIDEO, -1, -1, nullptr, 0);
  if (stream_index < 0) {
    avformat_close_input(&format);
    char message[512];
    BLD_snprintf(message, sizeof(message), "no video stream in \"%s\"", path);
    set_error(error, error_n, message);
    return false;
  }
  AVStream *stream = format->streams[stream_index];
  *r_width = stream->codecpar->width;
  *r_height = stream->codecpar->height;
  double fps = av_q2d(stream->avg_frame_rate);
  if (!(fps > 0.0)) {
    fps = av_q2d(stream->r_frame_rate);
  }
  *r_fps = fps > 0.0 ? fps : 0.0;
  avformat_close_input(&format);
  if (*r_width <= 0 || *r_height <= 0) {
    set_error(error, error_n, "clip has no frame size");
    return false;
  }
  return true;
}

static bool open_input(const char *path, AVFormatContext **format, char *error, int error_n)
{
  if (path == nullptr || path[0] == '\0' || !BLD_exists(path)) {
    char message[512];
    BLD_snprintf(message, sizeof(message), "clip file not found: %s", path != nullptr ? path : "");
    set_error(error, error_n, message);
    return false;
  }
  const int open_code = avformat_open_input(format, path, nullptr, nullptr);
  if (open_code < 0) {
    char message[512];
    BLD_snprintf(message, sizeof(message), "cannot open \"%s\"", path);
    set_av_error(error, error_n, message, open_code);
    return false;
  }
  if (avformat_find_stream_info(*format, nullptr) < 0) {
    avformat_close_input(format);
    set_error(error, error_n, "cannot read clip stream info");
    return false;
  }
  return true;
}

static bool scale_rgb(const AVFrame *frame,
                      int dst_w,
                      int dst_h,
                      std::vector<uint8_t> *rgb,
                      char *error,
                      int error_n)
{
  const int src_w = frame->width;
  const int src_h = frame->height;
  if (src_w <= 0 || src_h <= 0) {
    set_error(error, error_n, "clip frame has no size");
    return false;
  }
  const double scale = std::min(double(dst_w) / double(src_w), double(dst_h) / double(src_h));
  int fit_w = std::max(1, int(std::lround(double(src_w) * scale)));
  int fit_h = std::max(1, int(std::lround(double(src_h) * scale)));
  fit_w = std::min(fit_w, dst_w);
  fit_h = std::min(fit_h, dst_h);
  SwsContext *sws = sws_getContext(src_w,
                                   src_h,
                                   AVPixelFormat(frame->format),
                                   fit_w,
                                   fit_h,
                                   AV_PIX_FMT_RGB24,
                                   SWS_BILINEAR,
                                   nullptr,
                                   nullptr,
                                   nullptr);
  if (sws == nullptr) {
    set_error(error, error_n, "cannot scale the clip frame");
    return false;
  }
  std::vector<uint8_t> fitted(size_t(fit_w) * size_t(fit_h) * 3);
  uint8_t *dst_slices[4] = {fitted.data(), nullptr, nullptr, nullptr};
  int dst_stride[4] = {fit_w * 3, 0, 0, 0};
  sws_scale(sws, frame->data, frame->linesize, 0, src_h, dst_slices, dst_stride);
  sws_freeContext(sws);

  rgb->assign(size_t(dst_w) * size_t(dst_h) * 3, 0);
  const int x0 = (dst_w - fit_w) / 2;
  const int y0 = (dst_h - fit_h) / 2;
  for (int y = 0; y < fit_h; y++) {
    memcpy(rgb->data() + (size_t(y0 + y) * size_t(dst_w) + size_t(x0)) * 3,
           fitted.data() + size_t(y) * size_t(fit_w) * 3,
           size_t(fit_w) * 3);
  }
  return true;
}

static bool decode_video_frames(const char *path,
                                int dst_w,
                                int dst_h,
                                std::vector<SourceFrame> *frames,
                                double *r_fps,
                                double *r_duration,
                                int *r_src_w,
                                int *r_src_h,
                                char *error,
                                int error_n)
{
  AVFormatContext *format = nullptr;
  if (!open_input(path, &format, error, error_n)) {
    return false;
  }
  const int stream_index = av_find_best_stream(format, AVMEDIA_TYPE_VIDEO, -1, -1, nullptr, 0);
  if (stream_index < 0) {
    avformat_close_input(&format);
    char message[512];
    BLD_snprintf(message, sizeof(message), "no video stream in \"%s\"", path);
    set_error(error, error_n, message);
    return false;
  }
  AVStream *stream = format->streams[stream_index];
  const AVCodec *codec = avcodec_find_decoder(stream->codecpar->codec_id);
  AVCodecContext *decoder = codec != nullptr ? avcodec_alloc_context3(codec) : nullptr;
  if (decoder == nullptr || avcodec_parameters_to_context(decoder, stream->codecpar) < 0 ||
      avcodec_open2(decoder, codec, nullptr) < 0)
  {
    avcodec_free_context(&decoder);
    avformat_close_input(&format);
    set_error(error, error_n, "cannot open the clip video decoder");
    return false;
  }
  *r_src_w = decoder->width;
  *r_src_h = decoder->height;
  double fps = av_q2d(stream->avg_frame_rate);
  if (!(fps > 0.0)) {
    fps = av_q2d(stream->r_frame_rate);
  }
  if (!(fps > 0.0)) {
    fps = 24.0;
  }
  *r_fps = fps;

  AVPacket *packet = av_packet_alloc();
  AVFrame *frame = av_frame_alloc();
  bool ok = packet != nullptr && frame != nullptr;
  auto consume = [&](AVFrame *decoded) -> bool {
    SourceFrame item;
    const int64_t stamp = decoded->best_effort_timestamp != AV_NOPTS_VALUE ? decoded->best_effort_timestamp :
                                                                            decoded->pts;
    if (stamp != AV_NOPTS_VALUE) {
      item.time = double(stamp) * av_q2d(stream->time_base);
    }
    else {
      item.time = double(frames->size()) / fps;
    }
    if (!scale_rgb(decoded, dst_w, dst_h, &item.rgb, error, error_n)) {
      return false;
    }
    frames->push_back(std::move(item));
    return true;
  };

  while (ok) {
    const int read_code = av_read_frame(format, packet);
    if (read_code < 0) {
      break;
    }
    if (packet->stream_index != stream_index) {
      av_packet_unref(packet);
      continue;
    }
    if (avcodec_send_packet(decoder, packet) < 0) {
      av_packet_unref(packet);
      set_error(error, error_n, "clip video decode failed");
      ok = false;
      break;
    }
    av_packet_unref(packet);
    while (ok) {
      const int receive = avcodec_receive_frame(decoder, frame);
      if (receive == AVERROR(EAGAIN) || receive == AVERROR_EOF) {
        break;
      }
      if (receive < 0) {
        set_error(error, error_n, "clip video decode failed");
        ok = false;
        break;
      }
      ok = consume(frame);
      av_frame_unref(frame);
    }
  }
  if (ok) {
    avcodec_send_packet(decoder, nullptr);
    while (true) {
      const int receive = avcodec_receive_frame(decoder, frame);
      if (receive == AVERROR(EAGAIN) || receive == AVERROR_EOF) {
        break;
      }
      if (receive < 0 || !consume(frame)) {
        if (receive < 0) {
          set_error(error, error_n, "clip video decode failed");
        }
        ok = false;
        av_frame_unref(frame);
        break;
      }
      av_frame_unref(frame);
    }
  }
  av_frame_free(&frame);
  av_packet_free(&packet);
  avcodec_free_context(&decoder);
  double duration = 0.0;
  if (stream->duration > 0) {
    duration = double(stream->duration) * av_q2d(stream->time_base);
  }
  else if (format->duration > 0) {
    duration = double(format->duration) / double(AV_TIME_BASE);
  }
  else if (!frames->empty()) {
    duration = frames->back().time + 1.0 / fps;
  }
  avformat_close_input(&format);
  if (ok && frames->empty()) {
    set_error(error, error_n, "clip decoded no frames");
    return false;
  }
  if (!frames->empty()) {
    const double first = frames->front().time;
    for (SourceFrame &item : *frames) {
      item.time -= first;
    }
  }
  *r_duration = duration;
  return ok;
}

static const SourceFrame &frame_at(const std::vector<SourceFrame> &frames, double local_s)
{
  const SourceFrame *best = &frames.front();
  for (const SourceFrame &frame : frames) {
    if (frame.time <= local_s + 1.0e-6) {
      best = &frame;
    }
    else {
      break;
    }
  }
  return *best;
}

static void blend_pixel(uint8_t *dst, const uint8_t *a, const uint8_t *b, float alpha)
{
  for (int channel = 0; channel < 3; channel++) {
    const float value = float(a[channel]) * (1.0f - alpha) + float(b[channel]) * alpha;
    dst[channel] = uint8_t(std::clamp(int(std::lround(value)), 0, 255));
  }
}

static bool load_clip(const MovieEditClip &clip,
                      int width,
                      int height,
                      double fps,
                      LoadedClip *out,
                      char *error,
                      int error_n)
{
  if (clip.trim_start < 0.0 || !std::isfinite(clip.trim_start)) {
    set_error(error, error_n, "trim_start must be >= 0");
    return false;
  }
  if (clip.audio_volume < 0.0 || !std::isfinite(clip.audio_volume)) {
    set_error(error, error_n, "audio_volume must be >= 0");
    return false;
  }
  const bool still = is_still_path(clip.path);
  std::vector<SourceFrame> decoded;
  double src_fps = fps;
  double src_duration = 0.0;
  int src_w = 0;
  int src_h = 0;
  if (!decode_video_frames(
          clip.path, width, height, &decoded, &src_fps, &src_duration, &src_w, &src_h, error, error_n))
  {
    return false;
  }
  UNUSED_VARS(src_w, src_h);
  if (still && !(clip.duration > 0.0)) {
    set_error(error, error_n, "still image clips need a duration");
    return false;
  }
  if (clip.duration > 0.0 && clip.trim_end >= 0.0) {
    set_error(error, error_n, "set duration or trim_end, not both");
    return false;
  }
  if (still && (clip.trim_start > 0.0 || clip.trim_end >= 0.0)) {
    set_error(error, error_n, "still image clips use duration and do not take a trim range");
    return false;
  }
  const double available = still ? 0.0 :
                                   std::max(src_duration,
                                            decoded.empty() ? 0.0 :
                                                              decoded.back().time + 1.0 / std::max(src_fps, 1.0));
  double duration = 0.0;
  if (clip.duration > 0.0) {
    duration = clip.duration;
  }
  else if (clip.trim_end >= 0.0) {
    if (!(clip.trim_end > clip.trim_start)) {
      set_error(error, error_n, "trim_end must be greater than trim_start");
      return false;
    }
    if (!still && clip.trim_end > available + 1.0e-3) {
      set_error(error, error_n, "trim_end is past the end of the clip");
      return false;
    }
    duration = clip.trim_end - clip.trim_start;
  }
  else if (still) {
    set_error(error, error_n, "still image clips need a duration");
    return false;
  }
  else {
    duration = src_duration - clip.trim_start;
  }
  if (!(duration > 0.0) || !std::isfinite(duration)) {
    set_error(error, error_n, "clip duration must be > 0");
    return false;
  }
  if (!still && clip.trim_start >= available - 1.0e-4) {
    set_error(error, error_n, "trim_start is past the end of the clip");
    return false;
  }
  if (!still && clip.trim_start + duration > available + 1.0e-3) {
    set_error(error, error_n, "clip duration is past the end of the source");
    return false;
  }

  const int frame_count = std::max(1, int(std::llround(duration * fps)));
  out->duration = double(frame_count) / fps;
  out->frames.clear();
  out->frames.reserve(size_t(frame_count));
  for (int index = 0; index < frame_count; index++) {
    const double local = double(index) / fps;
    SourceFrame item;
    item.time = local;
    if (still) {
      item.rgb = decoded.front().rgb;
    }
    else {
      item.rgb = frame_at(decoded, clip.trim_start + local).rgb;
    }
    out->frames.push_back(std::move(item));
  }

  const int audio_frames = std::max(1, int(std::llround(out->duration * double(kSampleRate))));
  out->audio.assign(size_t(audio_frames) * size_t(kChannels), 0.0f);
  if (!clip.mute_audio && !still) {
    float *samples = nullptr;
    int sample_count = 0;
    char audio_error[256] = {};
    if (MOV_direct_decode_audio(clip.path,
                                clip.trim_start,
                                out->duration,
                                &samples,
                                &sample_count,
                                audio_error,
                                sizeof(audio_error)))
    {
      const int copy = std::min(sample_count, audio_frames * kChannels);
      for (int index = 0; index < copy; index++) {
        out->audio[size_t(index)] = samples[index] * float(clip.audio_volume);
      }
      out->has_audio = sample_count > 0;
      MOV_direct_free_audio(samples);
    }
    else if (strstr(audio_error, "no audio stream") == nullptr) {
      set_error(error, error_n, audio_error[0] != '\0' ? audio_error : "cannot decode clip audio");
      return false;
    }
  }
  return true;
}

static bool encode_movie(const char *path,
                         const char *format_name,
                         int width,
                         int height,
                         double fps,
                         double crf,
                         const std::vector<std::vector<uint8_t>> &frames,
                         const std::vector<float> &audio,
                         bool write_audio,
                         char *error,
                         int error_n)
{
  const bool webm = STREQ(format_name, "webm");
  const AVCodec *video_codec = avcodec_find_encoder(webm ? AV_CODEC_ID_VP9 : AV_CODEC_ID_H264);
  if (video_codec == nullptr) {
    set_error(error, error_n, webm ? "VP9 encoder is not available" : "H.264 encoder is not available");
    return false;
  }
  AVFormatContext *output = nullptr;
  if (avformat_alloc_output_context2(&output, nullptr, format_name, path) < 0 || output == nullptr) {
    set_error(error, error_n, "cannot create the output movie");
    return false;
  }
  AVCodecContext *video = avcodec_alloc_context3(video_codec);
  video->width = width;
  video->height = height;
  video->pix_fmt = AV_PIX_FMT_YUV420P;
  video->time_base = AVRational{1, int(std::lround(fps * 1000.0))};
  video->framerate = AVRational{int(std::lround(fps * 1000.0)), 1000};
  video->gop_size = 12;
  video->color_primaries = AVCOL_PRI_BT709;
  video->color_trc = AVCOL_TRC_BT709;
  video->colorspace = AVCOL_SPC_BT709;
  if (output->oformat->flags & AVFMT_GLOBALHEADER) {
    video->flags |= AV_CODEC_FLAG_GLOBAL_HEADER;
  }
  const double crf_value = crf >= 0.0 ? crf : (webm ? 32.0 : 23.0);
  char crf_text[32];
  BLD_snprintf(crf_text, sizeof(crf_text), "%.3f", crf_value);
  av_opt_set(video->priv_data, "crf", crf_text, 0);
  if (!webm) {
    av_opt_set(video->priv_data, "preset", "veryfast", 0);
  }
  if (avcodec_open2(video, video_codec, nullptr) < 0) {
    avcodec_free_context(&video);
    avformat_free_context(output);
    set_error(error, error_n, "cannot open the video encoder");
    return false;
  }
  AVStream *video_stream = avformat_new_stream(output, nullptr);
  avcodec_parameters_from_context(video_stream->codecpar, video);
  video_stream->time_base = video->time_base;
  video_stream->avg_frame_rate = video->framerate;

  AVCodecContext *audio_encoder = nullptr;
  AVStream *audio_stream = nullptr;
  if (write_audio) {
    const AVCodec *audio_codec = avcodec_find_encoder(webm ? AV_CODEC_ID_OPUS : AV_CODEC_ID_AAC);
    audio_encoder = audio_codec != nullptr ? avcodec_alloc_context3(audio_codec) : nullptr;
    if (audio_encoder == nullptr) {
      avcodec_free_context(&video);
      avformat_free_context(output);
      set_error(error, error_n, webm ? "Opus encoder is not available" : "AAC encoder is not available");
      return false;
    }
    audio_encoder->sample_rate = kSampleRate;
    audio_encoder->bit_rate = 192000;
    audio_encoder->sample_fmt = AV_SAMPLE_FMT_FLTP;
    const void *sample_configs = nullptr;
    int sample_config_count = 0;
    if (avcodec_get_supported_config(audio_encoder,
                                     audio_codec,
                                     AV_CODEC_CONFIG_SAMPLE_FORMAT,
                                     0,
                                     &sample_configs,
                                     &sample_config_count) >= 0 &&
        sample_configs != nullptr && sample_config_count > 0)
    {
      const auto *formats = static_cast<const AVSampleFormat *>(sample_configs);
      bool has_fltp = false;
      bool has_flt = false;
      for (int index = 0; index < sample_config_count; index++) {
        has_fltp = has_fltp || formats[index] == AV_SAMPLE_FMT_FLTP;
        has_flt = has_flt || formats[index] == AV_SAMPLE_FMT_FLT;
      }
      if (!has_fltp && has_flt) {
        audio_encoder->sample_fmt = AV_SAMPLE_FMT_FLT;
      }
      else if (!has_fltp && !has_flt) {
        audio_encoder->sample_fmt = AV_SAMPLE_FMT_NONE;
      }
    }
    if (audio_encoder->sample_fmt == AV_SAMPLE_FMT_NONE) {
      avcodec_free_context(&audio_encoder);
      avcodec_free_context(&video);
      avformat_free_context(output);
      set_error(error, error_n, "audio encoder has no float sample format");
      return false;
    }
    audio_encoder->strict_std_compliance = FF_COMPLIANCE_EXPERIMENTAL;
    av_channel_layout_default(&audio_encoder->ch_layout, kChannels);
    audio_encoder->time_base = AVRational{1, kSampleRate};
    if (output->oformat->flags & AVFMT_GLOBALHEADER) {
      audio_encoder->flags |= AV_CODEC_FLAG_GLOBAL_HEADER;
    }
    if (avcodec_open2(audio_encoder, audio_codec, nullptr) < 0) {
      avcodec_free_context(&audio_encoder);
      avcodec_free_context(&video);
      avformat_free_context(output);
      set_error(error, error_n, "cannot open the audio encoder");
      return false;
    }
    audio_stream = avformat_new_stream(output, nullptr);
    avcodec_parameters_from_context(audio_stream->codecpar, audio_encoder);
    audio_stream->time_base = audio_encoder->time_base;
  }

  if (!(output->oformat->flags & AVFMT_NOFILE)) {
    if (avio_open(&output->pb, path, AVIO_FLAG_WRITE) < 0) {
      avcodec_free_context(&audio_encoder);
      avcodec_free_context(&video);
      avformat_free_context(output);
      set_error(error, error_n, "cannot open the output movie");
      return false;
    }
  }
  AVDictionary *options = nullptr;
  if (!webm) {
    av_dict_set(&options, "movflags", "+faststart", 0);
  }
  if (avformat_write_header(output, &options) < 0) {
    av_dict_free(&options);
    set_error(error, error_n, "cannot write the movie header");
    avcodec_free_context(&audio_encoder);
    avcodec_free_context(&video);
    if (!(output->oformat->flags & AVFMT_NOFILE)) {
      avio_closep(&output->pb);
    }
    avformat_free_context(output);
    return false;
  }
  av_dict_free(&options);

  SwsContext *sws = sws_getContext(width,
                                   height,
                                   AV_PIX_FMT_RGB24,
                                   width,
                                   height,
                                   AV_PIX_FMT_YUV420P,
                                   SWS_BILINEAR,
                                   nullptr,
                                   nullptr,
                                   nullptr);
  AVFrame *yuv = av_frame_alloc();
  yuv->format = AV_PIX_FMT_YUV420P;
  yuv->width = width;
  yuv->height = height;
  av_frame_get_buffer(yuv, 32);
  AVPacket *packet = av_packet_alloc();
  bool ok = sws != nullptr && yuv != nullptr && packet != nullptr;
  const int fps_den = video->time_base.den;
  for (size_t index = 0; ok && index < frames.size(); index++) {
    const uint8_t *src_slices[4] = {frames[index].data(), nullptr, nullptr, nullptr};
    int src_stride[4] = {width * 3, 0, 0, 0};
    av_frame_make_writable(yuv);
    sws_scale(sws, src_slices, src_stride, 0, height, yuv->data, yuv->linesize);
    yuv->pts = int64_t(std::llround(double(index) * double(fps_den) / fps));
    if (avcodec_send_frame(video, yuv) < 0) {
      set_error(error, error_n, "video encode failed");
      ok = false;
      break;
    }
    while (ok) {
      const int receive = avcodec_receive_packet(video, packet);
      if (receive == AVERROR(EAGAIN) || receive == AVERROR_EOF) {
        break;
      }
      if (receive < 0) {
        set_error(error, error_n, "video encode failed");
        ok = false;
        break;
      }
      av_packet_rescale_ts(packet, video->time_base, video_stream->time_base);
      packet->stream_index = video_stream->index;
      if (av_interleaved_write_frame(output, packet) < 0) {
        set_error(error, error_n, "cannot write a video packet");
        ok = false;
      }
      av_packet_unref(packet);
    }
  }
  if (ok) {
    avcodec_send_frame(video, nullptr);
    while (true) {
      const int receive = avcodec_receive_packet(video, packet);
      if (receive == AVERROR(EAGAIN) || receive == AVERROR_EOF) {
        break;
      }
      if (receive < 0) {
        ok = false;
        break;
      }
      av_packet_rescale_ts(packet, video->time_base, video_stream->time_base);
      packet->stream_index = video_stream->index;
      if (av_interleaved_write_frame(output, packet) < 0) {
        ok = false;
      }
      av_packet_unref(packet);
    }
  }

  if (ok && write_audio) {
    const int frame_size = audio_encoder->frame_size > 0 ? audio_encoder->frame_size : 1024;
    const int total = int(audio.size() / size_t(kChannels));
    AVFrame *aframe = av_frame_alloc();
    aframe->format = audio_encoder->sample_fmt;
    aframe->sample_rate = kSampleRate;
    av_channel_layout_copy(&aframe->ch_layout, &audio_encoder->ch_layout);
    aframe->nb_samples = frame_size;
    av_frame_get_buffer(aframe, 0);
    int cursor = 0;
    while (ok && cursor < total) {
      const int count = std::min(frame_size, total - cursor);
      av_frame_make_writable(aframe);
      aframe->nb_samples = count;
      if (audio_encoder->sample_fmt == AV_SAMPLE_FMT_FLT) {
        float *interleaved = reinterpret_cast<float *>(aframe->data[0]);
        for (int index = 0; index < count; index++) {
          interleaved[index * 2] = audio[size_t(cursor + index) * 2];
          interleaved[index * 2 + 1] = audio[size_t(cursor + index) * 2 + 1];
        }
      }
      else {
        float *left = reinterpret_cast<float *>(aframe->data[0]);
        float *right = reinterpret_cast<float *>(aframe->data[1]);
        for (int index = 0; index < count; index++) {
          left[index] = audio[size_t(cursor + index) * 2];
          right[index] = audio[size_t(cursor + index) * 2 + 1];
        }
      }
      aframe->pts = cursor;
      if (avcodec_send_frame(audio_encoder, aframe) < 0) {
        set_error(error, error_n, "audio encode failed");
        ok = false;
        break;
      }
      cursor += count;
      while (ok) {
        const int receive = avcodec_receive_packet(audio_encoder, packet);
        if (receive == AVERROR(EAGAIN) || receive == AVERROR_EOF) {
          break;
        }
        if (receive < 0) {
          set_error(error, error_n, "audio encode failed");
          ok = false;
          break;
        }
        av_packet_rescale_ts(packet, audio_encoder->time_base, audio_stream->time_base);
        packet->stream_index = audio_stream->index;
        if (av_interleaved_write_frame(output, packet) < 0) {
          ok = false;
        }
        av_packet_unref(packet);
      }
    }
    if (ok) {
      avcodec_send_frame(audio_encoder, nullptr);
      while (true) {
        const int receive = avcodec_receive_packet(audio_encoder, packet);
        if (receive == AVERROR(EAGAIN) || receive == AVERROR_EOF) {
          break;
        }
        if (receive < 0) {
          ok = false;
          break;
        }
        av_packet_rescale_ts(packet, audio_encoder->time_base, audio_stream->time_base);
        packet->stream_index = audio_stream->index;
        av_interleaved_write_frame(output, packet);
        av_packet_unref(packet);
      }
    }
    av_frame_free(&aframe);
  }

  if (ok && av_write_trailer(output) < 0) {
    set_error(error, error_n, "cannot finish the output movie");
    ok = false;
  }
  av_packet_free(&packet);
  av_frame_free(&yuv);
  sws_freeContext(sws);
  avcodec_free_context(&audio_encoder);
  avcodec_free_context(&video);
  if (!(output->oformat->flags & AVFMT_NOFILE)) {
    avio_closep(&output->pb);
  }
  avformat_free_context(output);
  if (!ok) {
    BLD_delete(path, false, false);
  }
  return ok;
}

bool MOV_direct_edit(const MovieEditClip *clips,
                     int clip_count,
                     const MovieEditSettings *settings,
                     const MovieAudioTrack *audio,
                     int audio_count,
                     MovieEditResult *result,
                     char *r_error,
                     int r_error_maxncpy)
{
  set_error(r_error, r_error_maxncpy, "");
  if (clips == nullptr || clip_count < 1) {
    set_error(r_error, r_error_maxncpy, "clips must be a non-empty list");
    return false;
  }
  if (settings == nullptr || settings->output_path[0] == '\0') {
    set_error(r_error, r_error_maxncpy, "output_path is required");
    return false;
  }
  char format_name[16];
  if (settings->format[0] != '\0') {
    BLD_strncpy(format_name, settings->format, sizeof(format_name));
  }
  else if (has_suffix_ci(settings->output_path, ".mov")) {
    BLD_strncpy(format_name, "mov", sizeof(format_name));
  }
  else if (has_suffix_ci(settings->output_path, ".webm")) {
    BLD_strncpy(format_name, "webm", sizeof(format_name));
  }
  else if (has_suffix_ci(settings->output_path, ".mp4")) {
    BLD_strncpy(format_name, "mp4", sizeof(format_name));
  }
  else {
    set_error(r_error, r_error_maxncpy, "format must be mp4, mov, or webm");
    return false;
  }
  for (char *cursor = format_name; *cursor != '\0'; cursor++) {
    if (*cursor >= 'A' && *cursor <= 'Z') {
      *cursor = char(*cursor - 'A' + 'a');
    }
  }
  if (!STREQ(format_name, "mp4") && !STREQ(format_name, "mov") && !STREQ(format_name, "webm")) {
    set_error(r_error, r_error_maxncpy, "format must be mp4, mov, or webm");
    return false;
  }

  int first_w = 0;
  int first_h = 0;
  double first_fps = 0.0;
  if (!peek_video(clips[0].path, &first_w, &first_h, &first_fps, r_error, r_error_maxncpy)) {
    return false;
  }
  if (is_still_path(clips[0].path)) {
    first_fps = 0.0;
  }
  int width = settings->width > 0 ? settings->width : first_w;
  int height = settings->height > 0 ? settings->height : first_h;
  if (settings->width <= 0 && (width % 2) != 0) {
    width += 1;
  }
  if (settings->height <= 0 && (height % 2) != 0) {
    height += 1;
  }
  if (width < 2 || height < 2 || width > 4096 || height > 4096) {
    set_error(r_error, r_error_maxncpy, "width and height must be in [2, 4096]");
    return false;
  }
  if ((width % 2) != 0 || (height % 2) != 0) {
    set_error(r_error, r_error_maxncpy, "width and height must be even");
    return false;
  }
  double fps = settings->fps > 0.0 ? settings->fps : (first_fps > 0.0 ? first_fps : 24.0);
  if (!(fps > 0.0) || fps > 240.0) {
    set_error(r_error, r_error_maxncpy, "fps must be in (0, 240]");
    return false;
  }

  std::vector<LoadedClip> loaded;
  loaded.reserve(size_t(clip_count));
  for (int index = 0; index < clip_count; index++) {
    const char *transition = clips[index].transition[0] != '\0' ? clips[index].transition : "cut";
    if (!STREQ(transition, "cut") && !STREQ(transition, "crossfade") && !STREQ(transition, "fade_black")) {
      set_error(r_error, r_error_maxncpy, "transition must be cut, crossfade, or fade_black");
      return false;
    }
    if (!STREQ(transition, "cut") &&
        (!(clips[index].transition_duration > 0.0) || !std::isfinite(clips[index].transition_duration)))
    {
      set_error(r_error, r_error_maxncpy, "transition_duration must be > 0");
      return false;
    }
    LoadedClip clip;
    if (!load_clip(clips[index], width, height, fps, &clip, r_error, r_error_maxncpy)) {
      return false;
    }
    clip.transition = transition;
    loaded.push_back(std::move(clip));
  }

  loaded[0].start = 0.0;
  loaded[0].overlap = 0.0;
  for (int index = 1; index < clip_count; index++) {
    double overlap = 0.0;
    if (loaded[index].transition != "cut") {
      overlap = clips[index].transition_duration;
      const double limit = std::min(loaded[index - 1].duration, loaded[index].duration);
      if (overlap > limit) {
        overlap = limit;
      }
      const double frame = 1.0 / fps;
      if (overlap >= limit) {
        overlap = std::max(0.0, limit - frame);
      }
    }
    loaded[index].overlap = overlap;
    loaded[index].start = loaded[index - 1].start + loaded[index - 1].duration - overlap;
  }
  const double total = loaded.back().start + loaded.back().duration;
  const int frame_count = std::max(1, int(std::llround(total * fps)));

  std::vector<std::vector<uint8_t>> output_frames;
  output_frames.reserve(size_t(frame_count));
  const size_t rgb_size = size_t(width) * size_t(height) * 3;
  for (int frame_index = 0; frame_index < frame_count; frame_index++) {
    const double time = double(frame_index) / fps;
    std::vector<uint8_t> composed(rgb_size, 0);
    int active = -1;
    for (int index = 0; index < clip_count; index++) {
      if (time + 1.0e-6 >= loaded[index].start && time < loaded[index].start + loaded[index].duration - 1.0e-6) {
        active = index;
      }
    }
    if (active < 0) {
      active = clip_count - 1;
    }
    const LoadedClip &clip = loaded[active];
    const SourceFrame &base = frame_at(clip.frames, time - clip.start);
    composed = base.rgb;
    if (active > 0 && clip.overlap > 0.0 && time < clip.start + clip.overlap) {
      const LoadedClip &prev = loaded[active - 1];
      const SourceFrame &before = frame_at(prev.frames, time - prev.start);
      const float alpha = float(std::clamp((time - clip.start) / clip.overlap, 0.0, 1.0));
      for (size_t pixel = 0; pixel < rgb_size; pixel += 3) {
        if (clip.transition == "fade_black") {
          if (alpha < 0.5f) {
            const float fade = 1.0f - alpha * 2.0f;
            for (int channel = 0; channel < 3; channel++) {
              composed[pixel + channel] = uint8_t(std::lround(float(before.rgb[pixel + channel]) * fade));
            }
          }
          else {
            const float fade = (alpha - 0.5f) * 2.0f;
            for (int channel = 0; channel < 3; channel++) {
              composed[pixel + channel] = uint8_t(std::lround(float(base.rgb[pixel + channel]) * fade));
            }
          }
        }
        else {
          blend_pixel(composed.data() + pixel, before.rgb.data() + pixel, base.rgb.data() + pixel, alpha);
        }
      }
    }
    output_frames.push_back(std::move(composed));
  }

  const int audio_frames = std::max(1, int(std::llround(double(frame_count) / fps * double(kSampleRate))));
  std::vector<float> mix(size_t(audio_frames) * size_t(kChannels), 0.0f);
  bool any_audio = audio_count > 0;
  for (int index = 0; index < clip_count; index++) {
    const LoadedClip &clip = loaded[index];
    any_audio = any_audio || clip.has_audio;
    const int start = int(std::llround(clip.start * double(kSampleRate)));
    const int count = int(clip.audio.size() / size_t(kChannels));
    for (int sample = 0; sample < count; sample++) {
      const int dst = start + sample;
      if (dst < 0 || dst >= audio_frames) {
        continue;
      }
      float gain = 1.0f;
      const double local = double(sample) / double(kSampleRate);
      if (index > 0 && clip.overlap > 0.0 && local < clip.overlap) {
        if (clip.transition == "fade_black") {
          const double half = clip.overlap * 0.5;
          gain *= local <= half ? 0.0f : float((local - half) / half);
        }
        else {
          gain *= float(local / clip.overlap);
        }
      }
      if (index + 1 < clip_count && loaded[index + 1].overlap > 0.0) {
        const double overlap = loaded[index + 1].overlap;
        const double remain = clip.duration - local;
        if (remain < overlap) {
          if (loaded[index + 1].transition == "fade_black") {
            const double half = overlap * 0.5;
            gain *= remain >= half ? float((remain - half) / half) : 0.0f;
          }
          else {
            gain *= float(std::max(0.0, remain / overlap));
          }
        }
      }
      mix[size_t(dst) * 2] += clip.audio[size_t(sample) * 2] * gain;
      mix[size_t(dst) * 2 + 1] += clip.audio[size_t(sample) * 2 + 1] * gain;
    }
  }

  if (audio_count > 0) {
    for (int track_index = 0; track_index < audio_count; track_index++) {
      const MovieAudioTrack &track = audio[track_index];
      float *samples = nullptr;
      int sample_count = 0;
      if (!MOV_direct_decode_audio(track.path,
                                   track.source_start_s,
                                   track.duration_s,
                                   &samples,
                                   &sample_count,
                                   r_error,
                                   r_error_maxncpy))
      {
        return false;
      }
      const int source_frames = sample_count / kChannels;
      const int start = int(std::llround(track.start_s * double(kSampleRate)));
      const float gain = float(track.volume * std::pow(10.0, track.gain_db / 20.0));
      int play = audio_frames - start;
      if (!track.loop) {
        play = std::min(play, source_frames);
      }
      const double play_seconds = double(std::max(play, 0)) / double(kSampleRate);
      for (int sample = 0; sample < play; sample++) {
        const int dst = start + sample;
        if (dst < 0 || dst >= audio_frames || source_frames <= 0) {
          continue;
        }
        const int source = track.loop ? (sample % source_frames) : sample;
        double envelope = gain;
        const double local = double(sample) / double(kSampleRate);
        if (track.fade_in_s > 0.0 && local < track.fade_in_s) {
          envelope *= local / track.fade_in_s;
        }
        if (track.fade_out_s > 0.0 && play_seconds > 0.0 && local > play_seconds - track.fade_out_s) {
          envelope *= std::max(0.0, play_seconds - local) / track.fade_out_s;
        }
        mix[size_t(dst) * 2] += samples[source * 2] * float(envelope);
        mix[size_t(dst) * 2 + 1] += samples[source * 2 + 1] * float(envelope);
      }
      MOV_direct_free_audio(samples);
    }
  }
  for (float &sample : mix) {
    sample = std::clamp(sample, -1.0f, 1.0f);
  }

  if (!BLD_file_ensure_parent_dir_exists(settings->output_path)) {
    set_error(r_error, r_error_maxncpy, "could not create the output directory");
    return false;
  }
  if (!encode_movie(settings->output_path,
                    format_name,
                    width,
                    height,
                    fps,
                    settings->crf,
                    output_frames,
                    mix,
                    any_audio,
                    r_error,
                    r_error_maxncpy))
  {
    return false;
  }

  if (result != nullptr) {
    BLD_strncpy(result->output_path, settings->output_path, sizeof(result->output_path));
    result->duration = double(frame_count) / fps;
    result->frames = frame_count;
    result->fps = fps;
    result->width = width;
    result->height = height;
    result->clip_count = clip_count;
    MOV_direct_probe(settings->output_path, &result->probe);
  }
  return true;
}

bool MOV_direct_read_rgb(const char *filepath,
                         int frame_index,
                         uint8_t *r_pixels,
                         int pixels_size,
                         int *r_width,
                         int *r_height,
                         char *r_error,
                         int r_error_maxncpy)
{
  set_error(r_error, r_error_maxncpy, "");
  if (frame_index < 0 || r_pixels == nullptr) {
    set_error(r_error, r_error_maxncpy, "frame index must be >= 0");
    return false;
  }
  AVFormatContext *format = nullptr;
  if (!open_input(filepath, &format, r_error, r_error_maxncpy)) {
    return false;
  }
  const int stream_index = av_find_best_stream(format, AVMEDIA_TYPE_VIDEO, -1, -1, nullptr, 0);
  if (stream_index < 0) {
    avformat_close_input(&format);
    set_error(r_error, r_error_maxncpy, "no video stream");
    return false;
  }
  AVStream *stream = format->streams[stream_index];
  const AVCodec *codec = avcodec_find_decoder(stream->codecpar->codec_id);
  AVCodecContext *decoder = codec != nullptr ? avcodec_alloc_context3(codec) : nullptr;
  if (decoder == nullptr || avcodec_parameters_to_context(decoder, stream->codecpar) < 0 ||
      avcodec_open2(decoder, codec, nullptr) < 0)
  {
    avcodec_free_context(&decoder);
    avformat_close_input(&format);
    set_error(r_error, r_error_maxncpy, "cannot open the video decoder");
    return false;
  }
  const int width = decoder->width;
  const int height = decoder->height;
  if (pixels_size < width * height * 3) {
    avcodec_free_context(&decoder);
    avformat_close_input(&format);
    set_error(r_error, r_error_maxncpy, "pixel buffer is too small");
    return false;
  }
  AVPacket *packet = av_packet_alloc();
  AVFrame *frame = av_frame_alloc();
  int seen = -1;
  bool found = false;
  auto take = [&](AVFrame *decoded) {
    seen++;
    if (seen != frame_index) {
      return;
    }
    SwsContext *sws = sws_getContext(width,
                                     height,
                                     AVPixelFormat(decoded->format),
                                     width,
                                     height,
                                     AV_PIX_FMT_RGB24,
                                     SWS_BILINEAR,
                                     nullptr,
                                     nullptr,
                                     nullptr);
    uint8_t *dst[4] = {r_pixels, nullptr, nullptr, nullptr};
    int stride[4] = {width * 3, 0, 0, 0};
    sws_scale(sws, decoded->data, decoded->linesize, 0, height, dst, stride);
    sws_freeContext(sws);
    found = true;
  };
  while (!found) {
    if (av_read_frame(format, packet) < 0) {
      break;
    }
    if (packet->stream_index != stream_index) {
      av_packet_unref(packet);
      continue;
    }
    avcodec_send_packet(decoder, packet);
    av_packet_unref(packet);
    while (!found && avcodec_receive_frame(decoder, frame) == 0) {
      take(frame);
      av_frame_unref(frame);
    }
  }
  if (!found) {
    avcodec_send_packet(decoder, nullptr);
    while (!found && avcodec_receive_frame(decoder, frame) == 0) {
      take(frame);
      av_frame_unref(frame);
    }
  }
  av_frame_free(&frame);
  av_packet_free(&packet);
  avcodec_free_context(&decoder);
  avformat_close_input(&format);
  if (!found) {
    set_error(r_error, r_error_maxncpy, "frame index is past the end of the movie");
    return false;
  }
  if (r_width != nullptr) {
    *r_width = width;
  }
  if (r_height != nullptr) {
    *r_height = height;
  }
  return true;
}

#endif

}  // namespace blinder
