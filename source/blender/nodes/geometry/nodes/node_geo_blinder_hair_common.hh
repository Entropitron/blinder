/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** Shared helpers for the Blinder hair grooming nodes.
 *
 * Randomness is SplitMix64 seeded only from `(seed, index)` so a strand's
 * result does not depend on which thread evaluates it.
 */

#include <cmath>
#include <cstdint>

#include "BLD_array.hh"
#include "BLD_math_base.hh"
#include "BLD_math_vector.hh"
#include "BLD_span.hh"

namespace blinder::nodes::blinder_hair {

inline uint64_t splitmix64(uint64_t &state)
{
  uint64_t z = (state += 0x9E3779B97F4A7C15ULL);
  z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL;
  z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL;
  return z ^ (z >> 31);
}

/** Mix a node seed and a per-strand index into a SplitMix64 state. */
inline uint64_t mix_seed(const int seed, const int index)
{
  uint64_t state = 0x9E3779B97F4A7C15ULL;
  state ^= uint64_t(uint32_t(seed)) + 0xBF58476D1CE4E5B9ULL;
  splitmix64(state);
  state ^= uint64_t(uint32_t(index)) + 0x94D049BB133111EBULL;
  return splitmix64(state);
}

/** Uniform float in `[0, 1)`. The top 24 bits match the float32 mantissa. */
inline float rand01(uint64_t &state)
{
  return float(splitmix64(state) >> 40) * (1.0f / 16777216.0f);
}

/** Uniform double in `[0, 1)` with a 53-bit mantissa. */
inline double rand01_double(uint64_t &state)
{
  return double(splitmix64(state) >> 11) * (1.0 / 9007199254740992.0);
}

inline float smoothstep01(const float edge0, const float edge1, const float x)
{
  if (!(edge1 > edge0)) {
    return x <= edge0 ? 0.0f : 1.0f;
  }
  const float t = math::clamp((x - edge0) / (edge1 - edge0), 0.0f, 1.0f);
  return t * t * (3.0f - 2.0f * t);
}

inline float3 safe_direction(const float3 &direction, const float3 &fallback)
{
  const float length_sq = math::length_squared(direction);
  if (length_sq > 1.0e-20f && std::isfinite(length_sq)) {
    return direction / math::sqrt(length_sq);
  }
  return fallback;
}

/**
 * Parameter along a curve. Uses `spline_factor` when that attribute exists,
 * otherwise an even spacing from 0 at the root to 1 at the tip.
 */
inline float curve_point_factor(const int local_index,
                                const int point_count,
                                const Span<float> spline_factor,
                                const int global_index)
{
  if (global_index >= 0 && int64_t(global_index) < spline_factor.size()) {
    const float factor = spline_factor[global_index];
    if (std::isfinite(factor)) {
      return math::clamp(factor, 0.0f, 1.0f);
    }
  }
  if (point_count <= 1) {
    return 0.0f;
  }
  return float(local_index) / float(point_count - 1);
}

/** Sample a polyline by factor `t` in `[0, 1]`, interpolating when sizes differ. */
inline float3 sample_polyline(const Span<float3> points, const float t)
{
  if (points.is_empty()) {
    return float3(0.0f);
  }
  if (points.size() == 1) {
    return points[0];
  }
  const float clamped = math::clamp(t, 0.0f, 1.0f);
  const float scaled = clamped * float(points.size() - 1);
  const int last_segment = int(points.size()) - 2;
  int index = int(scaled);
  if (index > last_segment) {
    index = last_segment;
  }
  if (index < 0) {
    index = 0;
  }
  const float fraction = scaled - float(index);
  return math::interpolate(points[index], points[index + 1], fraction);
}

/**
 * Segment lengths for one strand. Hair curves are short, so the common case
 * stays on the stack. Longer curves fall back to a heap array.
 */
struct SegmentLengths {
  static constexpr int stack_capacity = 128;

  float stack[stack_capacity];
  Array<float> heap;
  MutableSpan<float> lengths;

  explicit SegmentLengths(const int count)
  {
    if (count <= stack_capacity) {
      lengths = MutableSpan<float>(stack, math::max(count, 0));
    }
    else {
      heap = Array<float>(count);
      lengths = heap.as_mutable_span();
    }
  }

  SegmentLengths(const SegmentLengths &) = delete;
  SegmentLengths &operator=(const SegmentLengths &) = delete;
};

inline void capture_segment_lengths(const Span<float3> positions,
                                    MutableSpan<float> lengths,
                                    const float scale)
{
  const float safe_scale = std::isfinite(scale) ? math::max(scale, 0.0f) : 0.0f;
  const int count = math::min(int(lengths.size()), int(positions.size()) - 1);
  for (int i = 0; i < count; i++) {
    lengths[i] = math::distance(positions[i + 1], positions[i]) * safe_scale;
  }
}

/** Pin the root and project every later point back onto its stored segment length. */
inline void restore_stored_lengths(MutableSpan<float3> positions, const Span<float> segment_lengths)
{
  const int count = math::min(int(positions.size()) - 1, int(segment_lengths.size()));
  for (int i = 1; i <= count; i++) {
    const float target = math::max(segment_lengths[i - 1], 0.0f);
    const float3 delta = positions[i] - positions[i - 1];
    const float length = math::length(delta);
    if (length > 1.0e-12f && target > 0.0f) {
      positions[i] = positions[i - 1] + delta * (target / length);
    }
    else if (target > 0.0f) {
      float3 direction = (i >= 2) ? positions[i - 1] - positions[i - 2] : float3(0.0f, 0.0f, 1.0f);
      direction = safe_direction(direction, float3(0.0f, 0.0f, 1.0f));
      positions[i] = positions[i - 1] + direction * target;
    }
    else {
      positions[i] = positions[i - 1];
    }
  }
}

}  // namespace blinder::nodes::blinder_hair
