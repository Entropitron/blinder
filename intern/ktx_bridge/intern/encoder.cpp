/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "encoder.h"
#include "common.h"

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <thread>
#include <optional>

namespace {

int write_basis(const char *filename,
                const unsigned char *pixels,
                unsigned int width,
                unsigned int height,
                unsigned int channels,
                int quality,
                int is_data,
                int use_uastc,
                int compress,
                std::optional<size_t> chain_size)
{
  if (!filename || !pixels || (channels != 3 && channels != 4) || !width || !height ||
      width % 4 || height % 4)
  {
    return KTX_INVALID_VALUE;
  }
  /* Validate the entire input before allocating the texture or reading any bytes. */
  unsigned int num_levels = 0;
  size_t total = 0;
  for (unsigned int w = width, h = height;; w = std::max(1u, w / 2), h = std::max(1u, h / 2)) {
    if (w > (SIZE_MAX - total) / h / channels) {
      return KTX_INVALID_VALUE;
    }
    total += size_t(w) * h * channels;
    num_levels++;
    if (!chain_size || (w == 1 && h == 1)) {
      break;
    }
  }
  if (chain_size && *chain_size != total) {
    return KTX_INVALID_VALUE;
  }

  ktxTextureCreateInfo create_info = {};
  if (channels == 3) {
    create_info.vkFormat = is_data ? VK_FORMAT_R8G8B8_UNORM : VK_FORMAT_R8G8B8_SRGB;
  }
  else {
    create_info.vkFormat = is_data ? VK_FORMAT_R8G8B8A8_UNORM : VK_FORMAT_R8G8B8A8_SRGB;
  }
  create_info.baseWidth = width;
  create_info.baseHeight = height;
  create_info.baseDepth = 1;
  create_info.numDimensions = 2;
  create_info.numLevels = num_levels;
  create_info.numLayers = 1;
  create_info.numFaces = 1;
  create_info.isArray = KTX_FALSE;
  /* Basis compression rejects generateMipmaps. Levels must already be stored. */
  create_info.generateMipmaps = KTX_FALSE;

  ktxTexture2 *texture = nullptr;
  ktx_error_code_e result = ktxTexture2_Create(
      &create_info, KTX_TEXTURE_CREATE_ALLOC_STORAGE, &texture);
  if (result != KTX_SUCCESS) {
    return result;
  }

  /* Flip directly into libktx storage. KTX2 rows are tight (even 1x1 RGB), but
   * adjacent levels can have padding, so query their offsets individually. */
  ktxTexture *base = ktxTexture(texture);
  const size_t capacity = ktxTexture_GetDataSize(base);
  for (unsigned int level = 0; level < num_levels; level++) {
    const size_t row = size_t(width) * channels;
    const size_t size = row * height;
    ktx_size_t offset;
    result = ktxTexture_GetImageOffset(base, level, 0, 0, &offset);
    if (result != KTX_SUCCESS || offset > capacity || size > capacity - offset ||
        size != ktxTexture_GetImageSize(base, level))
    {
      ktxTexture_Destroy(ktxTexture(texture));
      return result == KTX_SUCCESS ? KTX_INVALID_VALUE : result;
    }
    unsigned char *dst = ktxTexture_GetData(base) + offset;
    for (unsigned int y = 0; y < height; y++) {
      memcpy(dst + size_t(y) * row, pixels + size_t(height - 1 - y) * row, row);
    }
    pixels += size;
    width = std::max(1u, width / 2);
    height = std::max(1u, height / 2);
  }

  ktxBasisParams params = {};
  params.structSize = sizeof(params);
  params.threadCount = std::max(1u, std::thread::hardware_concurrency());

  if (use_uastc) {
    /* UASTC: higher quality than ETC1S, larger output.
     * Map `quality` [0, 100] to UASTC levels [0, KTX_PACK_UASTC_MAX_LEVEL]. */
    params.uastc = KTX_TRUE;
    const int level = int(float(quality) / 100.0f * float(KTX_PACK_UASTC_MAX_LEVEL) + 0.5f);
    params.uastcFlags = ktx_pack_uastc_flags(std::clamp(level, 0, int(KTX_PACK_UASTC_MAX_LEVEL)));
  }
  else {
    /* ETC1S: smaller output, lower quality than UASTC.
     * Map `quality` [0, 100] to qualityLevel [1, 255]. */
    params.compressionLevel = KTX_ETC1S_DEFAULT_COMPRESSION_LEVEL;
    params.qualityLevel = uint32_t(
        std::clamp(int(float(quality) / 100.0f * 254.0f + 1.5f), 1, 255));
  }

  result = ktxTexture2_CompressBasisEx(texture, &params);
  if (result != KTX_SUCCESS) {
    ktxTexture_Destroy(ktxTexture(texture));
    return result;
  }

  /* `ktxTexture2_Create()` always writes BT709 primaries, regardless of the source
   * VkFormat. KHR_texture_basisu requires UNSPECIFIED primaries for non-color data (normal
   * maps, etc.), so force it back for `is_data` textures. */
  if (is_data) {
    ktxTexture2_SetPrimaries(texture, KHR_DF_PRIMARIES_UNSPECIFIED);
  }

  /* Zstd supercompression can only be layered on top of UASTC: ETC1S already sets its own
   * `supercompressionScheme` (KTX_SS_BASIS_LZ), and `ktxTexture2_DeflateZstd()` rejects any
   * texture whose scheme isn't already KTX_SS_NONE. */
  if (use_uastc && compress > 0) {
    const ktx_uint32_t zstd_level = ktx_uint32_t(std::clamp(compress, 1, 22));
    result = ktxTexture2_DeflateZstd(texture, zstd_level);
    if (result != KTX_SUCCESS) {
      ktxTexture_Destroy(ktxTexture(texture));
      return result;
    }
  }

  result = ktxTexture_WriteToNamedFile(ktxTexture(texture), filename);
  ktxTexture_Destroy(ktxTexture(texture));

  return result;
}

}  // namespace

int encodeToFile(const char *filename,
                 const unsigned char *pixels,
                 unsigned int width,
                 unsigned int height,
                 unsigned int channels,
                 int quality,
                 int is_data,
                 int use_uastc,
                 int compress)
{
  return write_basis(
      filename, pixels, width, height, channels, quality, is_data, use_uastc, compress, std::nullopt);
}

int encodeMipChainToFile(const char *filename,
                         const unsigned char *pixels,
                         unsigned int width,
                         unsigned int height,
                         unsigned int channels,
                         int quality,
                         int is_data,
                         int use_uastc,
                         int compress,
                         size_t byte_length)
{
  return write_basis(
      filename, pixels, width, height, channels, quality, is_data, use_uastc, compress, byte_length);
}
