/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bli
 */

#include <cmath>
#include <cstdlib>
#include <cstring>
#include <ctime>
#include <random>

#include "MEM_guardedalloc.h"

#include "BLD_bitmap.hh"
#include "BLD_compiler_compat.hh"
#include "BLD_math_vector_c.hh"
#include "BLD_noise_c.hh"
#include "BLD_rand.hh"
#include "BLD_rand_c.hh"
#include "BLD_sys_types.hh"
#include "BLD_threads.hh"

#include "BLD_strict_flags.hh" /* IWYU pragma: keep. Keep last. */

namespace blinder {

#define hash BLD_noise_hash_uchar_512

/**
 * Random Number Generator.
 */
struct RNG {
  RandomNumberGenerator rng;

  MEM_CXX_CLASS_ALLOC_FUNCS("RNG")
};

RNG *BLD_rng_new(uint seed)
{
  RNG *rng = new RNG();
  rng->rng.seed(seed);
  return rng;
}

RNG *BLD_rng_new_srandom(uint seed)
{
  RNG *rng = new RNG();
  rng->rng.seed_random(seed);
  return rng;
}

void BLD_rng_free(RNG *rng)
{
  delete rng;
}

void BLD_rng_seed(RNG *rng, uint seed)
{
  rng->rng.seed(seed);
}

void BLD_rng_srandom(RNG *rng, uint seed)
{
  rng->rng.seed_random(seed);
}

void BLD_rng_get_char_n(RNG *rng, char *bytes, size_t bytes_len)
{
  rng->rng.get_bytes(MutableSpan(bytes, int64_t(bytes_len)));
}

int BLD_rng_get_int(RNG *rng)
{
  return rng->rng.get_int32();
}

uint BLD_rng_get_uint(RNG *rng)
{
  return rng->rng.get_uint32();
}

double BLD_rng_get_double(RNG *rng)
{
  return rng->rng.get_double();
}

float BLD_rng_get_float(RNG *rng)
{
  return rng->rng.get_float();
}

void BLD_rng_get_tri_sample_float_v2(
    RNG *rng, const float v1[2], const float v2[2], const float v3[2], float r_pt[2])
{
  copy_v2_v2(r_pt, rng->rng.get_triangle_sample(v1, v2, v3));
}

void BLD_rng_shuffle_array(RNG *rng, void *data, uint elem_size_i, uint elem_num)
{
  if (elem_num <= 1) {
    return;
  }

  const uint elem_size = elem_size_i;
  uint i = elem_num;
  void *temp = malloc(elem_size);

  while (i--) {
    const uint j = BLD_rng_get_uint(rng) % elem_num;
    if (i != j) {
      void *iElem = static_cast<uchar *>(data) + i * elem_size_i;
      void *jElem = static_cast<uchar *>(data) + j * elem_size_i;
      memcpy(temp, iElem, elem_size);
      memcpy(iElem, jElem, elem_size);
      memcpy(jElem, temp, elem_size);
    }
  }

  free(temp);
}

void BLD_rng_shuffle_bitmap(RNG *rng, BLD_bitmap *bitmap, uint bits_num)
{
  if (bits_num <= 1) {
    return;
  }

  uint i = bits_num;
  while (i--) {
    const uint j = BLD_rng_get_uint(rng) % bits_num;
    if (i != j) {
      const bool i_bit = BLD_BITMAP_TEST(bitmap, i);
      const bool j_bit = BLD_BITMAP_TEST(bitmap, j);
      BLD_BITMAP_SET(bitmap, i, j_bit);
      BLD_BITMAP_SET(bitmap, j, i_bit);
    }
  }
}

void BLD_rng_skip(RNG *rng, int n)
{
  rng->rng.skip(uint(n));
}

/***/

float BLD_hash_frand(uint seed)
{
  RNG rng;

  BLD_rng_srandom(&rng, seed);
  return BLD_rng_get_float(&rng);
}

void BLD_array_randomize(void *data, uint elem_size, uint elem_num, uint seed)
{
  RNG rng;

  BLD_rng_seed(&rng, seed);
  BLD_rng_shuffle_array(&rng, data, elem_size, elem_num);
}

void BLD_bitmap_randomize(BLD_bitmap *bitmap, uint bits_num, uint seed)
{
  RNG rng;

  BLD_rng_seed(&rng, seed);
  BLD_rng_shuffle_bitmap(&rng, bitmap, bits_num);
}

/* ********* for threaded random ************** */

struct RNG_THREAD_ARRAY {
  std::array<RNG, BLENDER_MAX_THREADS> rng_tab;
};

RNG_THREAD_ARRAY *BLD_rng_threaded_new()
{
  uint i;
  RNG_THREAD_ARRAY *rngarr = MEM_new<RNG_THREAD_ARRAY>("random_array");

  for (i = 0; i < BLENDER_MAX_THREADS; i++) {
    BLD_rng_srandom(&rngarr->rng_tab[i], uint(clock()));
  }

  return rngarr;
}

void BLD_rng_threaded_free(RNG_THREAD_ARRAY *rngarr)
{
  MEM_delete(rngarr);
}

int BLD_rng_thread_rand(RNG_THREAD_ARRAY *rngarr, int thread)
{
  return BLD_rng_get_int(&rngarr->rng_tab[size_t(thread)]);
}

/* ********* Low-discrepancy sequences ************** */

/* incremental halton sequence generator, from:
 * "Instant Radiosity", Keller A. */
BLD_INLINE double halton_ex(double invprimes, double *offset)
{
  double e = fabs((1.0 - *offset) - 1e-10);

  if (invprimes >= e) {
    double lasth;
    double h = invprimes;

    do {
      lasth = h;
      h *= invprimes;
    } while (h >= e);

    *offset += ((lasth + h) - 1.0);
  }
  else {
    *offset += invprimes;
  }

  return *offset;
}

void BLD_halton_1d(uint prime, double offset, int n, double *r)
{
  const double invprime = 1.0 / double(prime);

  *r = 0.0;

  for (int s = 0; s < n; s++) {
    *r = halton_ex(invprime, &offset);
  }
}

void BLD_halton_2d(const uint prime[2], double offset[2], int n, double *r)
{
  const double invprimes[2] = {1.0 / double(prime[0]), 1.0 / double(prime[1])};

  r[0] = r[1] = 0.0;

  for (int s = 0; s < n; s++) {
    for (int i = 0; i < 2; i++) {
      r[i] = halton_ex(invprimes[i], &offset[i]);
    }
  }
}

void BLD_halton_3d(const uint prime[3], double offset[3], int n, double *r)
{
  const double invprimes[3] = {
      1.0 / double(prime[0]), 1.0 / double(prime[1]), 1.0 / double(prime[2])};

  r[0] = r[1] = r[2] = 0.0;

  for (int s = 0; s < n; s++) {
    for (int i = 0; i < 3; i++) {
      r[i] = halton_ex(invprimes[i], &offset[i]);
    }
  }
}

/* From "Sampling with Hammersley and Halton Points" TT Wong
 * Appendix: Source Code 1 */
BLD_INLINE double radical_inverse(uint n)
{
  double u = 0;

  /* This reverse the bit-wise representation
   * around the decimal point. */
  for (double p = 0.5; n; p *= 0.5, n >>= 1) {
    if (n & 1) {
      u += p;
    }
  }

  return u;
}

void BLD_hammersley_1d(uint n, double *r)
{
  *r = radical_inverse(n);
}

RandomNumberGenerator RandomNumberGenerator::from_random_seed()
{
  std::random_device rd;
  std::mt19937 e{rd()};
  std::uniform_int_distribution<uint32_t> dist;
  const uint32_t seed = dist(e);
  return RandomNumberGenerator(seed);
}

void RandomNumberGenerator::seed_random(uint32_t seed)
{
  this->seed(seed + hash[seed & 255]);
  seed = this->get_uint32();
  this->seed(seed + hash[seed & 255]);
  seed = this->get_uint32();
  this->seed(seed + hash[seed & 255]);
}

int RandomNumberGenerator::round_probabilistic(float x)
{
  /* Support for negative values can be added when necessary. */
  BLD_assert(x >= 0.0f);
  const float round_up_probability = fractf(x);
  const bool round_up = round_up_probability > this->get_float();
  return int(x) + int(round_up);
}

float2 RandomNumberGenerator::get_unit_float2()
{
  float a = float(M_PI * 2.0) * this->get_float();
  return {cosf(a), sinf(a)};
}

float3 RandomNumberGenerator::get_unit_float3()
{
  float z = (2.0f * this->get_float()) - 1.0f;
  float r = 1.0f - z * z;
  if (r > 0.0f) {
    float a = float(M_PI * 2.0) * this->get_float();
    r = sqrtf(r);
    float x = r * cosf(a);
    float y = r * sinf(a);
    return {x, y, z};
  }
  return {0.0f, 0.0f, 1.0f};
}

float2 RandomNumberGenerator::get_triangle_sample(float2 v1, float2 v2, float2 v3)
{
  float u = this->get_float();
  float v = this->get_float();

  if (u + v > 1.0f) {
    u = 1.0f - u;
    v = 1.0f - v;
  }

  float2 side_u = v2 - v1;
  float2 side_v = v3 - v1;

  float2 sample = v1;
  sample += side_u * u;
  sample += side_v * v;
  return sample;
}

float3 RandomNumberGenerator::get_triangle_sample_3d(float3 v1, float3 v2, float3 v3)
{
  float u = this->get_float();
  float v = this->get_float();

  if (u + v > 1.0f) {
    u = 1.0f - u;
    v = 1.0f - v;
  }

  float3 side_u = v2 - v1;
  float3 side_v = v3 - v1;

  float3 sample = v1;
  sample += side_u * u;
  sample += side_v * v;
  return sample;
}

void RandomNumberGenerator::get_bytes(MutableSpan<char> r_bytes)
{
  constexpr int64_t mask_bytes = 2;
  constexpr int64_t rand_stride = int64_t(sizeof(x_)) - mask_bytes;

  int64_t last_len = 0;
  int64_t trim_len = r_bytes.size();

  if (trim_len > rand_stride) {
    last_len = trim_len % rand_stride;
    trim_len = trim_len - last_len;
  }
  else {
    trim_len = 0;
    last_len = r_bytes.size();
  }

  const char *data_src = reinterpret_cast<const char *>(&x_);
  int64_t i = 0;
  while (i != trim_len) {
    BLD_assert(i < trim_len);
    /* NOTE: this is endianness-sensitive.
     * Big Endian needs to iterate in reverse, with a `mask_bytes - 1` offset. */
    for (int64_t j = 0; j != rand_stride; j++) {
      r_bytes[i++] = data_src[j];
    }
    this->step();
  }
  if (last_len) {
    for (int64_t j = 0; j != last_len; j++) {
      r_bytes[i++] = data_src[j];
    }
  }
}

}  // namespace blinder
