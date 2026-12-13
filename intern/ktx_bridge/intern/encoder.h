/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "common.h"

#include <ktx.h>

/* Encodes a tightly packed RGB(A)8 pixel buffer (`channels` is 3 or 4, rows bottom-to-top,
 * matching Blinder's `Image.pixels` convention) as a Basis Universal KTX2 file.
 * `quality` is in [0, 100]. `is_data` selects a UNORM VkFormat instead of sRGB, for data
 * textures (normal maps, roughness, etc.) that must not be gamma-encoded. `use_uastc` selects
 * UASTC (higher quality, larger output) instead of ETC1S (smaller, lower quality, faster).
 * `compress` in [0, 22] applies additional Zstandard supercompression on top of UASTC, as a
 * raw Zstd level (0 disables it, 1 = fastest/lowest ratio, 22 = slowest/highest ratio); ignored
 * when `use_uastc` is false, since ETC1S cannot be Zstd-compressed.
 * Returns a `ktx_error_code_e` (0 = success). */
API(int)
encodeToFile(const char *filename,
             const unsigned char *pixels,
             unsigned int width,
             unsigned int height,
             unsigned int channels,
             int quality,
             int is_data,
             int use_uastc,
             int compress);

/* Same arguments as `encodeToFile`, plus `byte_length`. `pixels` is a contiguous concatenation
 * of a full tight pyramid, base through 1×1, each level `max(1, dim/2)` of the previous and
 * already filtered. Rows are bottom-to-top, RGB or RGBA uint8, with no row padding. This does
 * not generate mip texels. `byte_length` must equal the sum of those level sizes. Each level is
 * flipped and stored tightly, then compressed with the same Basis path as `encodeToFile`.
 * Returns a `ktx_error_code_e` (0 = success). */
API(int)
encodeMipChainToFile(const char *filename,
                     const unsigned char *pixels,
                     unsigned int width,
                     unsigned int height,
                     unsigned int channels,
                     int quality,
                     int is_data,
                     int use_uastc,
                     int compress,
                     size_t byte_length);
