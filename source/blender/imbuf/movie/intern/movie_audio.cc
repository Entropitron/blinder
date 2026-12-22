/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-3.0-or-later */

/** \file
 * \ingroup imbuf
 *
 * Decode, mix, and mux audio with the linked FFmpeg libraries.
 * This file does not start an ffmpeg process and does not use Audaspace.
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

#include "MEM_guardedalloc.h"

#include "MOV_direct.hh"

#ifdef WITH_FFMPEG
extern "C" {
#  include <libavcodec/avcodec.h>
#  include <libavformat/avformat.h>
#  include <libavutil/channel_layout.h>
#  include <libavutil/opt.h>
#  include <libswresample/swresample.h>

#  include "ffmpeg_compat.h"
}
#endif

namespace blinder {

static void set_error(char *error, int error_n, const char *message)
{
  if (error != nullptr && error_n > 0) {
    BLD_strncpy(error, message != nullptr ? message : "audio operation failed", error_n);
  }
}

#ifdef WITH_FFMPEG

static constexpr int kSampleRate = 48000;
static constexpr int kChannels = 2;
static constexpr int kAudioBitrate = 192000;

static void set_av_error(char *error, int error_n, const char *prefix, int code)
{
  char detail[AV_ERROR_MAX_STRING_SIZE];
  av_strerror(code, detail, sizeof(detail));
  char message[512];
  BLD_snprintf(message, sizeof(message), "%s: %s", prefix, detail);
  set_error(error, error_n, message);
}

struct DecodedAudio {
  std::vector<float> samples;
};

static bool open_input(const char *path, AVFormatContext **format, char *error, int error_n)
{
  if (path == nullptr || path[0] == '\0') {
    set_error(error, error_n, "audio path is empty");
    return false;
  }
  if (!BLD_exists(path)) {
    char message[512];
    BLD_snprintf(message, sizeof(message), "cannot open \"%s\"", path);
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
  const int info_code = avformat_find_stream_info(*format, nullptr);
  if (info_code < 0) {
    avformat_close_input(format);
    set_av_error(error, error_n, "cannot read stream info", info_code);
    return false;
  }
  return true;
}

static int find_stream(AVFormatContext *format, AVMediaType type)
{
  return av_find_best_stream(format, type, -1, -1, nullptr, 0);
}

static bool decode_audio(const char *path,
                         double source_start_s,
                         double duration_s,
                         DecodedAudio *out,
                         char *error,
                         int error_n)
{
  AVFormatContext *format = nullptr;
  if (!open_input(path, &format, error, error_n)) {
    return false;
  }
  const int stream_index = find_stream(format, AVMEDIA_TYPE_AUDIO);
  if (stream_index < 0) {
    avformat_close_input(&format);
    char message[512];
    BLD_snprintf(message, sizeof(message), "no audio stream in \"%s\"", path);
    set_error(error, error_n, message);
    return false;
  }
  AVStream *stream = format->streams[stream_index];
  const AVCodec *codec = avcodec_find_decoder(stream->codecpar->codec_id);
  if (codec == nullptr) {
    avformat_close_input(&format);
    set_error(error, error_n, "no decoder for the audio stream");
    return false;
  }
  AVCodecContext *decoder = avcodec_alloc_context3(codec);
  if (decoder == nullptr || avcodec_parameters_to_context(decoder, stream->codecpar) < 0 ||
      avcodec_open2(decoder, codec, nullptr) < 0)
  {
    avcodec_free_context(&decoder);
    avformat_close_input(&format);
    set_error(error, error_n, "cannot open the audio decoder");
    return false;
  }

  AVChannelLayout input_layout = {};
  if (decoder->ch_layout.nb_channels > 0) {
    av_channel_layout_copy(&input_layout, &decoder->ch_layout);
  }
  else {
    av_channel_layout_default(&input_layout, std::max(1, decoder->ch_layout.nb_channels));
  }
  AVChannelLayout output_layout = AV_CHANNEL_LAYOUT_STEREO;
  SwrContext *resample = nullptr;
  int swr_code = swr_alloc_set_opts2(&resample,
                                     &output_layout,
                                     AV_SAMPLE_FMT_FLT,
                                     kSampleRate,
                                     &input_layout,
                                     decoder->sample_fmt,
                                     decoder->sample_rate > 0 ? decoder->sample_rate : kSampleRate,
                                     0,
                                     nullptr);
  av_channel_layout_uninit(&input_layout);
  if (swr_code < 0 || resample == nullptr || swr_init(resample) < 0) {
    swr_free(&resample);
    avcodec_free_context(&decoder);
    avformat_close_input(&format);
    set_error(error, error_n, "cannot resample audio to 48 kHz stereo");
    return false;
  }

  if (source_start_s > 0.0) {
    const int64_t timestamp = int64_t(source_start_s / av_q2d(stream->time_base));
    av_seek_frame(format, stream_index, timestamp, AVSEEK_FLAG_BACKWARD);
    avcodec_flush_buffers(decoder);
  }

  const double source_end = duration_s > 0.0 ? source_start_s + duration_s : -1.0;
  double decoded_time = 0.0;
  bool have_time = false;
  AVPacket *packet = av_packet_alloc();
  AVFrame *frame = av_frame_alloc();
  bool ok = packet != nullptr && frame != nullptr;

  auto consume_frame = [&](AVFrame *decoded) -> bool {
    const int input_rate = decoder->sample_rate > 0 ? decoder->sample_rate : kSampleRate;
    double frame_time = decoded_time;
    if (decoded->pts != AV_NOPTS_VALUE) {
      frame_time = double(decoded->pts) * av_q2d(stream->time_base);
      have_time = true;
    }
    else if (decoded->best_effort_timestamp != AV_NOPTS_VALUE) {
      frame_time = double(decoded->best_effort_timestamp) * av_q2d(stream->time_base);
      have_time = true;
    }
    const int max_out = swr_get_out_samples(resample, decoded->nb_samples) + 32;
    std::vector<float> converted(size_t(std::max(max_out, 1)) * size_t(kChannels));
    uint8_t *out_planes[1] = {reinterpret_cast<uint8_t *>(converted.data())};
    const int produced = swr_convert(resample,
                                     out_planes,
                                     max_out,
                                     const_cast<const uint8_t **>(decoded->extended_data),
                                     decoded->nb_samples);
    if (produced < 0) {
      set_error(error, error_n, "audio resample failed");
      return false;
    }
    for (int index = 0; index < produced; index++) {
      const double sample_time = frame_time + double(index) / double(kSampleRate);
      if (sample_time + 1.0e-9 < source_start_s) {
        continue;
      }
      if (source_end > 0.0 && sample_time >= source_end - 1.0e-9) {
        return true;
      }
      out->samples.push_back(converted[size_t(index) * 2]);
      out->samples.push_back(converted[size_t(index) * 2 + 1]);
    }
    decoded_time = frame_time + double(decoded->nb_samples) / double(input_rate);
    UNUSED_VARS(have_time);
    return source_end <= 0.0 || decoded_time < source_end;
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
      set_error(error, error_n, "audio decode failed");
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
        set_error(error, error_n, "audio decode failed");
        ok = false;
        break;
      }
      if (!consume_frame(frame)) {
        av_frame_unref(frame);
        if (error != nullptr && error[0] != '\0') {
          ok = false;
        }
        goto done;
      }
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
      if (receive < 0) {
        set_error(error, error_n, "audio decode failed");
        ok = false;
        break;
      }
      const bool keep_going = consume_frame(frame);
      av_frame_unref(frame);
      if (!keep_going) {
        if (error != nullptr && error[0] != '\0') {
          ok = false;
        }
        break;
      }
    }
  }

done:
  av_frame_free(&frame);
  av_packet_free(&packet);
  swr_free(&resample);
  avcodec_free_context(&decoder);
  avformat_close_input(&format);
  if (ok && out->samples.empty()) {
    char message[512];
    BLD_snprintf(message, sizeof(message), "no audio samples in \"%s\"", path);
    set_error(error, error_n, message);
    return false;
  }
  return ok;
}

static bool validate_track(const MovieAudioTrack &track, char *error, int error_n)
{
  if (track.path[0] == '\0') {
    set_error(error, error_n, "audio track path is empty");
    return false;
  }
  if (!(track.start_s >= 0.0) || !(track.source_start_s >= 0.0) || !(track.volume >= 0.0) ||
      !(track.fade_in_s >= 0.0) || !(track.fade_out_s >= 0.0))
  {
    set_error(error, error_n, "audio offsets, volume, and fades must be zero or greater");
    return false;
  }
  if (track.duration_s < 0.0) {
    set_error(error, error_n, "audio duration_s must be greater than zero when set");
    return false;
  }
  return true;
}

static float fade_gain(double local_s, double length_s, double fade_in_s, double fade_out_s)
{
  float gain = 1.0f;
  if (fade_in_s > 0.0 && local_s < fade_in_s) {
    gain *= float(local_s / fade_in_s);
  }
  if (fade_out_s > 0.0 && length_s > 0.0 && local_s > length_s - fade_out_s) {
    const double remain = std::max(0.0, length_s - local_s);
    gain *= float(remain / fade_out_s);
  }
  return gain;
}

static bool mix_tracks(const MovieAudioTrack *tracks,
                       int track_count,
                       double movie_duration,
                       std::vector<float> *mix,
                       char *error,
                       int error_n)
{
  const int frames = std::max(1, int(std::llround(movie_duration * double(kSampleRate))));
  mix->assign(size_t(frames) * size_t(kChannels), 0.0f);
  for (int track_index = 0; track_index < track_count; track_index++) {
    const MovieAudioTrack &track = tracks[track_index];
    if (!validate_track(track, error, error_n)) {
      return false;
    }
    DecodedAudio decoded;
    if (!decode_audio(track.path, track.source_start_s, track.duration_s, &decoded, error, error_n)) {
      return false;
    }
    const int source_frames = int(decoded.samples.size() / size_t(kChannels));
    if (source_frames <= 0) {
      set_error(error, error_n, "audio track decoded no samples");
      return false;
    }
    const int start_frame = int(std::llround(track.start_s * double(kSampleRate)));
    if (start_frame >= frames) {
      continue;
    }
    const int available = frames - start_frame;
    int play_frames = available;
    if (!track.loop) {
      play_frames = std::min(available, source_frames);
    }
    else {
      play_frames = available;
    }
    const double play_seconds = double(play_frames) / double(kSampleRate);
    const float gain = float(track.volume * std::pow(10.0, track.gain_db / 20.0));
    for (int index = 0; index < play_frames; index++) {
      const int source = track.loop ? (index % source_frames) : index;
      const double local_s = double(index) / double(kSampleRate);
      const float envelope = gain * fade_gain(local_s, play_seconds, track.fade_in_s, track.fade_out_s);
      const size_t dst = size_t(start_frame + index) * size_t(kChannels);
      const size_t src = size_t(source) * size_t(kChannels);
      (*mix)[dst] += decoded.samples[src] * envelope;
      (*mix)[dst + 1] += decoded.samples[src + 1] * envelope;
    }
  }
  for (float &sample : *mix) {
    sample = std::clamp(sample, -1.0f, 1.0f);
  }
  return true;
}

static double video_duration(AVFormatContext *format, int video_index)
{
  AVStream *stream = format->streams[video_index];
  if (stream->duration > 0) {
    return double(stream->duration) * av_q2d(stream->time_base);
  }
  if (format->duration > 0) {
    return double(format->duration) / double(AV_TIME_BASE);
  }
  return 0.0;
}

static bool has_suffix(const char *path, const char *suffix)
{
  const size_t path_n = strlen(path);
  const size_t suffix_n = strlen(suffix);
  if (path_n < suffix_n) {
    return false;
  }
  return BLD_strcasecmp(path + path_n - suffix_n, suffix) == 0;
}

#endif

void MOV_direct_fill_audio_probe(const char *filepath, MovieProbe *probe)
{
  if (probe == nullptr) {
    return;
  }
  probe->has_audio = false;
  probe->audio_codec[0] = '\0';
  probe->audio_sample_rate = 0;
  probe->audio_channels = 0;
  probe->audio_duration = 0.0;
#ifdef WITH_FFMPEG
  if (filepath == nullptr || filepath[0] == '\0') {
    return;
  }
  AVFormatContext *format = nullptr;
  if (avformat_open_input(&format, filepath, nullptr, nullptr) < 0) {
    return;
  }
  if (avformat_find_stream_info(format, nullptr) < 0) {
    avformat_close_input(&format);
    return;
  }
  const int index = find_stream(format, AVMEDIA_TYPE_AUDIO);
  if (index >= 0) {
    AVStream *stream = format->streams[index];
    probe->has_audio = true;
    const char *name = avcodec_get_name(stream->codecpar->codec_id);
    BLD_strncpy(probe->audio_codec, name != nullptr ? name : "", sizeof(probe->audio_codec));
    probe->audio_sample_rate = stream->codecpar->sample_rate;
    probe->audio_channels = stream->codecpar->ch_layout.nb_channels;
    if (stream->duration > 0) {
      probe->audio_duration = double(stream->duration) * av_q2d(stream->time_base);
    }
    else if (format->duration > 0) {
      probe->audio_duration = double(format->duration) / double(AV_TIME_BASE);
    }
  }
  avformat_close_input(&format);
#else
  UNUSED_VARS(filepath);
#endif
}

bool MOV_direct_extract_audio(const char *source_path,
                              const char *wav_path,
                              char *r_error,
                              int r_error_maxncpy)
{
  set_error(r_error, r_error_maxncpy, "");
#ifndef WITH_FFMPEG
  UNUSED_VARS(source_path, wav_path);
  set_error(r_error, r_error_maxncpy, "FFmpeg audio decoding is not available");
  return false;
#else
  if (wav_path == nullptr || wav_path[0] == '\0') {
    set_error(r_error, r_error_maxncpy, "wav path is empty");
    return false;
  }
  DecodedAudio decoded;
  if (!decode_audio(source_path, 0.0, 0.0, &decoded, r_error, r_error_maxncpy)) {
    return false;
  }
  if (!BLD_file_ensure_parent_dir_exists(wav_path)) {
    set_error(r_error, r_error_maxncpy, "could not create the WAV directory");
    return false;
  }
  FILE *file = fopen(wav_path, "wb");
  if (file == nullptr) {
    set_error(r_error, r_error_maxncpy, "cannot write the WAV file");
    return false;
  }
  const uint32_t frames = uint32_t(decoded.samples.size() / size_t(kChannels));
  const uint32_t data_bytes = frames * uint32_t(kChannels) * 2;
  const uint32_t riff_size = 36 + data_bytes;
  auto write_u16 = [&](uint16_t value) {
    uint8_t bytes[2] = {uint8_t(value), uint8_t(value >> 8)};
    fwrite(bytes, 1, 2, file);
  };
  auto write_u32 = [&](uint32_t value) {
    uint8_t bytes[4] = {
        uint8_t(value), uint8_t(value >> 8), uint8_t(value >> 16), uint8_t(value >> 24)};
    fwrite(bytes, 1, 4, file);
  };
  fwrite("RIFF", 1, 4, file);
  write_u32(riff_size);
  fwrite("WAVEfmt ", 1, 8, file);
  write_u32(16);
  write_u16(1);
  write_u16(uint16_t(kChannels));
  write_u32(uint32_t(kSampleRate));
  write_u32(uint32_t(kSampleRate * kChannels * 2));
  write_u16(uint16_t(kChannels * 2));
  write_u16(16);
  fwrite("data", 1, 4, file);
  write_u32(data_bytes);
  for (float sample : decoded.samples) {
    const float clamped = std::clamp(sample, -1.0f, 1.0f);
    const int value = int(std::lrint(clamped * 32767.0f));
    write_u16(uint16_t(int16_t(value)));
  }
  fclose(file);
  return true;
#endif
}

bool MOV_direct_mux_audio(const char *video_path,
                          const char *output_path,
                          const MovieAudioTrack *tracks,
                          int track_count,
                          bool keep_existing_audio,
                          char *r_error,
                          int r_error_maxncpy)
{
  set_error(r_error, r_error_maxncpy, "");
#ifndef WITH_FFMPEG
  UNUSED_VARS(video_path, output_path, tracks, track_count, keep_existing_audio);
  set_error(r_error, r_error_maxncpy, "FFmpeg audio muxing is not available");
  return false;
#else
  if (video_path == nullptr || output_path == nullptr || video_path[0] == '\0' ||
      output_path[0] == '\0')
  {
    set_error(r_error, r_error_maxncpy, "video and output paths are required");
    return false;
  }
  if (!has_suffix(output_path, ".mp4") && !has_suffix(output_path, ".mov")) {
    set_error(r_error, r_error_maxncpy, "mux_audio writes mp4 or mov");
    return false;
  }
  if (track_count < 0 || (track_count > 0 && tracks == nullptr)) {
    set_error(r_error, r_error_maxncpy, "audio tracks are invalid");
    return false;
  }

  AVFormatContext *input = nullptr;
  if (!open_input(video_path, &input, r_error, r_error_maxncpy)) {
    return false;
  }
  const int video_index = find_stream(input, AVMEDIA_TYPE_VIDEO);
  if (video_index < 0) {
    avformat_close_input(&input);
    set_error(r_error, r_error_maxncpy, "mux_audio needs a video stream");
    return false;
  }
  const double duration = video_duration(input, video_index);
  if (!(duration > 0.0)) {
    avformat_close_input(&input);
    set_error(r_error, r_error_maxncpy, "cannot read the video duration");
    return false;
  }

  std::vector<MovieAudioTrack> mix_list;
  if (keep_existing_audio) {
    const int audio_index = find_stream(input, AVMEDIA_TYPE_AUDIO);
    if (audio_index >= 0) {
      MovieAudioTrack existing;
      BLD_strncpy(existing.path, video_path, sizeof(existing.path));
      mix_list.push_back(existing);
    }
  }
  for (int index = 0; index < track_count; index++) {
    mix_list.push_back(tracks[index]);
  }
  if (mix_list.empty()) {
    avformat_close_input(&input);
    set_error(r_error, r_error_maxncpy, "mux_audio needs at least one audio track");
    return false;
  }

  std::vector<float> mix;
  if (!mix_tracks(mix_list.data(), int(mix_list.size()), duration, &mix, r_error, r_error_maxncpy)) {
    avformat_close_input(&input);
    return false;
  }

  const bool same_path = STREQ(video_path, output_path);
  char written_path[1024];
  if (same_path) {
    BLD_snprintf(written_path, sizeof(written_path), "%s.audio-tmp", output_path);
  }
  else {
    BLD_strncpy(written_path, output_path, sizeof(written_path));
  }
  if (!BLD_file_ensure_parent_dir_exists(written_path)) {
    avformat_close_input(&input);
    set_error(r_error, r_error_maxncpy, "could not create the output directory");
    return false;
  }

  const char *format_name = has_suffix(output_path, ".mov") ? "mov" : "mp4";
  AVFormatContext *output = nullptr;
  if (avformat_alloc_output_context2(&output, nullptr, format_name, written_path) < 0 ||
      output == nullptr)
  {
    avformat_close_input(&input);
    set_error(r_error, r_error_maxncpy, "cannot create the output movie");
    return false;
  }

  AVStream *video_out = avformat_new_stream(output, nullptr);
  if (video_out == nullptr ||
      avcodec_parameters_copy(video_out->codecpar, input->streams[video_index]->codecpar) < 0)
  {
    avformat_free_context(output);
    avformat_close_input(&input);
    set_error(r_error, r_error_maxncpy, "cannot copy the video stream");
    return false;
  }
  video_out->codecpar->codec_tag = 0;
  video_out->time_base = input->streams[video_index]->time_base;
  video_out->avg_frame_rate = input->streams[video_index]->avg_frame_rate;
  video_out->r_frame_rate = input->streams[video_index]->r_frame_rate;

  const AVCodec *aac = avcodec_find_encoder(AV_CODEC_ID_AAC);
  AVCodecContext *encoder = aac != nullptr ? avcodec_alloc_context3(aac) : nullptr;
  if (encoder == nullptr) {
    avformat_free_context(output);
    avformat_close_input(&input);
    set_error(r_error, r_error_maxncpy, "AAC encoder is not available");
    return false;
  }
  encoder->sample_rate = kSampleRate;
  encoder->bit_rate = kAudioBitrate;
  encoder->sample_fmt = AV_SAMPLE_FMT_FLTP;
  encoder->strict_std_compliance = FF_COMPLIANCE_EXPERIMENTAL;
  av_channel_layout_default(&encoder->ch_layout, kChannels);
  encoder->time_base = AVRational{1, kSampleRate};
  if (output->oformat->flags & AVFMT_GLOBALHEADER) {
    encoder->flags |= AV_CODEC_FLAG_GLOBAL_HEADER;
  }
  if (avcodec_open2(encoder, aac, nullptr) < 0) {
    avcodec_free_context(&encoder);
    avformat_free_context(output);
    avformat_close_input(&input);
    set_error(r_error, r_error_maxncpy, "cannot open the AAC encoder");
    return false;
  }
  AVStream *audio_out = avformat_new_stream(output, nullptr);
  if (audio_out == nullptr || avcodec_parameters_from_context(audio_out->codecpar, encoder) < 0) {
    avcodec_free_context(&encoder);
    avformat_free_context(output);
    avformat_close_input(&input);
    set_error(r_error, r_error_maxncpy, "cannot create the audio stream");
    return false;
  }
  audio_out->time_base = encoder->time_base;

  if (!(output->oformat->flags & AVFMT_NOFILE)) {
    if (avio_open(&output->pb, written_path, AVIO_FLAG_WRITE) < 0) {
      avcodec_free_context(&encoder);
      avformat_free_context(output);
      avformat_close_input(&input);
      set_error(r_error, r_error_maxncpy, "cannot open the output movie");
      return false;
    }
  }
  AVDictionary *options = nullptr;
  av_dict_set(&options, "movflags", "+faststart", 0);
  if (avformat_write_header(output, &options) < 0) {
    av_dict_free(&options);
    avcodec_free_context(&encoder);
    if (!(output->oformat->flags & AVFMT_NOFILE)) {
      avio_closep(&output->pb);
    }
    avformat_free_context(output);
    avformat_close_input(&input);
    set_error(r_error, r_error_maxncpy, "cannot write the movie header");
    return false;
  }
  av_dict_free(&options);

  /* Write AAC first, then copy video packets. The muxer interleaves by timestamp
   * only within av_interleaved_write_frame, so copy video before audio by
   * buffering video packets and writing both in timestamp order. */
  struct CopiedPacket {
    AVPacket *packet = nullptr;
    double time = 0.0;
    bool audio = false;
  };
  std::vector<CopiedPacket> packets;
  AVPacket *packet = av_packet_alloc();
  bool ok = packet != nullptr;
  while (ok && av_read_frame(input, packet) >= 0) {
    if (packet->stream_index != video_index) {
      av_packet_unref(packet);
      continue;
    }
    AVPacket *copy = av_packet_clone(packet);
    av_packet_unref(packet);
    if (copy == nullptr) {
      ok = false;
      break;
    }
    av_packet_rescale_ts(copy, input->streams[video_index]->time_base, video_out->time_base);
    copy->stream_index = video_out->index;
    copy->pos = -1;
    CopiedPacket item;
    item.packet = copy;
    item.audio = false;
    const int64_t stamp = copy->dts != AV_NOPTS_VALUE ? copy->dts : copy->pts;
    item.time = stamp == AV_NOPTS_VALUE ? 0.0 : double(stamp) * av_q2d(video_out->time_base);
    packets.push_back(item);
  }

  /* Encode audio into a temp movie is harder to merge, so encode into memory
   * packets by using a second pass: write video packets and AAC packets through
   * the same muxer in time order. Capture AAC by encoding to a vector via a
   * custom path: encode now and store packets. */
  std::vector<AVPacket *> audio_packets;
  if (ok) {
    const int frame_size = encoder->frame_size > 0 ? encoder->frame_size : 1024;
    const int total_frames = int(mix.size() / size_t(kChannels));
    AVFrame *frame = av_frame_alloc();
    AVPacket *audio_packet = av_packet_alloc();
    if (frame == nullptr || audio_packet == nullptr) {
      ok = false;
      set_error(r_error, r_error_maxncpy, "cannot allocate an audio frame");
    }
    else {
      frame->format = encoder->sample_fmt;
      frame->sample_rate = encoder->sample_rate;
      av_channel_layout_copy(&frame->ch_layout, &encoder->ch_layout);
      frame->nb_samples = frame_size;
      ok = av_frame_get_buffer(frame, 0) >= 0;
      int64_t pts = 0;
      auto take_packets = [&]() -> bool {
        while (true) {
          const int receive = avcodec_receive_packet(encoder, audio_packet);
          if (receive == AVERROR(EAGAIN) || receive == AVERROR_EOF) {
            return true;
          }
          if (receive < 0) {
            set_av_error(r_error, r_error_maxncpy, "AAC encode failed", receive);
            return false;
          }
          av_packet_rescale_ts(audio_packet, encoder->time_base, audio_out->time_base);
          audio_packet->stream_index = audio_out->index;
          AVPacket *stored = av_packet_clone(audio_packet);
          av_packet_unref(audio_packet);
          if (stored == nullptr) {
            return false;
          }
          audio_packets.push_back(stored);
        }
      };
      for (int offset = 0; ok && offset < total_frames; offset += frame_size) {
        ok = av_frame_make_writable(frame) >= 0;
        if (!ok) {
          break;
        }
        const int count = std::min(frame_size, total_frames - offset);
        float *left = reinterpret_cast<float *>(frame->data[0]);
        float *right = reinterpret_cast<float *>(frame->data[1]);
        if (encoder->sample_fmt != AV_SAMPLE_FMT_FLTP || frame->data[1] == nullptr) {
          set_error(r_error, r_error_maxncpy, "AAC encoder did not accept planar float samples");
          ok = false;
          break;
        }
        for (int index = 0; index < frame_size; index++) {
          left[index] = index < count ? mix[size_t(offset + index) * 2] : 0.0f;
          right[index] = index < count ? mix[size_t(offset + index) * 2 + 1] : 0.0f;
        }
        frame->pts = pts;
        pts += frame_size;
        if (avcodec_send_frame(encoder, frame) < 0 || !take_packets()) {
          ok = false;
          break;
        }
      }
      if (ok) {
        avcodec_send_frame(encoder, nullptr);
        ok = take_packets();
      }
    }
    av_frame_free(&frame);
    av_packet_free(&audio_packet);
  }

  for (AVPacket *audio_packet : audio_packets) {
    CopiedPacket item;
    item.packet = audio_packet;
    item.audio = true;
    const int64_t stamp = audio_packet->dts != AV_NOPTS_VALUE ? audio_packet->dts : audio_packet->pts;
    item.time = stamp == AV_NOPTS_VALUE ? 0.0 : double(stamp) * av_q2d(audio_out->time_base);
    packets.push_back(item);
  }
  audio_packets.clear();
  std::stable_sort(packets.begin(), packets.end(), [](const CopiedPacket &a, const CopiedPacket &b) {
    if (a.time == b.time) {
      return !a.audio && b.audio;
    }
    return a.time < b.time;
  });

  for (CopiedPacket &item : packets) {
    if (ok) {
      const int write_code = av_interleaved_write_frame(output, item.packet);
      if (write_code < 0) {
        set_av_error(r_error, r_error_maxncpy, "cannot write movie packet", write_code);
        ok = false;
      }
    }
    av_packet_free(&item.packet);
  }
  packets.clear();
  av_packet_free(&packet);

  if (ok && av_write_trailer(output) < 0) {
    set_error(r_error, r_error_maxncpy, "cannot finish the output movie");
    ok = false;
  }

  avcodec_free_context(&encoder);
  if (!(output->oformat->flags & AVFMT_NOFILE)) {
    avio_closep(&output->pb);
  }
  avformat_free_context(output);
  avformat_close_input(&input);

  if (!ok) {
    BLD_delete(written_path, false, false);
    return false;
  }
  if (same_path) {
    if (rename(written_path, output_path) != 0) {
      set_error(r_error, r_error_maxncpy, "cannot replace the movie with the muxed audio");
      return false;
    }
  }
  return true;
#endif
}

bool MOV_direct_decode_audio(const char *path,
                             double source_start_s,
                             double duration_s,
                             float **r_samples,
                             int *r_sample_count,
                             char *r_error,
                             int r_error_maxncpy)
{
  if (r_samples != nullptr) {
    *r_samples = nullptr;
  }
  if (r_sample_count != nullptr) {
    *r_sample_count = 0;
  }
  set_error(r_error, r_error_maxncpy, "");
#ifndef WITH_FFMPEG
  UNUSED_VARS(path, source_start_s, duration_s);
  set_error(r_error, r_error_maxncpy, "FFmpeg audio decoding is not available");
  return false;
#else
  DecodedAudio decoded;
  if (!decode_audio(path, source_start_s, duration_s, &decoded, r_error, r_error_maxncpy)) {
    return false;
  }
  const int count = int(decoded.samples.size());
  float *samples = MEM_new_array_uninitialized<float>(size_t(std::max(count, 1)), __func__);
  if (count > 0) {
    memcpy(samples, decoded.samples.data(), sizeof(float) * size_t(count));
  }
  if (r_samples != nullptr) {
    *r_samples = samples;
  }
  else {
    MEM_delete(samples);
  }
  if (r_sample_count != nullptr) {
    *r_sample_count = count;
  }
  return true;
#endif
}

void MOV_direct_free_audio(float *samples)
{
  if (samples != nullptr) {
    MEM_delete(samples);
  }
}

}  // namespace blinder
