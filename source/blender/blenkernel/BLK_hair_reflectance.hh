/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 *
 * Approximate hair reflectance for viewers that cannot shade
 * #ShaderNodeBsdfHairPrincipled. The absorption coefficients match Cycles'
 * melanin model (eumelanin / pheomelanin plus the Chiang tint term). Reflectance
 * is `exp(-sigma * path_scale)`, which reads as white at melanin 0, golden brown
 * near 0.3, and dark brown/black near 0.8.
 */

#include <algorithm>
#include <cmath>

namespace blinder::bke {

inline constexpr float hair_melanin_path_scale = 2.0f;
inline constexpr float hair_absorption_path_scale = 0.5f;

inline float hair_roughness_factor(const float azimuthal_roughness)
{
  const float x = azimuthal_roughness;
  return (((((0.245f * x) + 5.574f) * x - 10.73f) * x + 2.532f) * x - 0.215f) * x + 5.969f;
}

inline void hair_sigma_from_concentration(const float eumelanin,
                                          const float pheomelanin,
                                          float r_sigma[3])
{
  r_sigma[0] = eumelanin * 0.506f + pheomelanin * 0.343f;
  r_sigma[1] = eumelanin * 0.841f + pheomelanin * 0.733f;
  r_sigma[2] = eumelanin * 1.653f + pheomelanin * 1.924f;
}

inline void hair_sigma_from_reflectance(const float color[3],
                                        const float azimuthal_roughness,
                                        float r_sigma[3])
{
  const float fac = hair_roughness_factor(azimuthal_roughness);
  const float safe_fac = (fac == 0.0f) ? 1.0f : fac;
  for (int i = 0; i < 3; i++) {
    const float sigma = std::log(std::max(color[i], 1.0e-5f)) / safe_fac;
    r_sigma[i] = sigma * sigma;
  }
}

inline void hair_reflectance_from_sigma(const float sigma[3],
                                        const float path_scale,
                                        float r_color[3])
{
  for (int i = 0; i < 3; i++) {
    r_color[i] = std::exp(-sigma[i] * path_scale);
  }
}

/**
 * Melanin in 0..1, redness in 0..1, tint as linear RGB reflectance.
 * A white tint leaves the melanin color unchanged.
 */
inline void hair_melanin_reflectance(const float melanin,
                                     const float redness,
                                     const float tint[3],
                                     const float azimuthal_roughness,
                                     float r_color[3])
{
  const float melanin_clamped = std::clamp(melanin, 0.0f, 1.0f);
  const float redness_clamped = std::clamp(redness, 0.0f, 1.0f);
  const float melanin_lin = -std::log(std::max(1.0f - melanin_clamped, 0.0001f));
  const float eumelanin = melanin_lin * (1.0f - redness_clamped);
  const float pheomelanin = melanin_lin * redness_clamped;

  float sigma[3];
  hair_sigma_from_concentration(eumelanin, pheomelanin, sigma);
  float tint_sigma[3];
  hair_sigma_from_reflectance(tint, azimuthal_roughness, tint_sigma);
  sigma[0] += tint_sigma[0];
  sigma[1] += tint_sigma[1];
  sigma[2] += tint_sigma[2];
  hair_reflectance_from_sigma(sigma, hair_melanin_path_scale, r_color);
}

/** Absorption coefficient to a viewable reflectance: `exp(-coeff * 0.5)`. */
inline void hair_absorption_reflectance(const float coefficient[3], float r_color[3])
{
  float sigma[3];
  for (int i = 0; i < 3; i++) {
    sigma[i] = std::max(coefficient[i], 0.0f);
  }
  hair_reflectance_from_sigma(sigma, hair_absorption_path_scale, r_color);
}

}  // namespace blinder::bke
