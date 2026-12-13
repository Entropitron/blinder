/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "encoder.h"
#include "common.h"

#include <algorithm>
#include <cstdint>
#include <cstring>
#include <thread>
#include <vector>

namespace {

struct LevelView {
  const unsigned char *bytes;
  unsigned width;
  unsigned height;
  size_t size;
};

int write_basis(const char *filename,
                unsigned int channels,
                int quality,
                int is_data,
                int use_uastc,
                int compress,
                const LevelView *levels,
                unsigned int num_levels)
{
  ktxTextureCreateInfo create_info = {};
  if (channels == 3) {
    create_info.vkFormat = is_data ? VK_FORMAT_R8G8B8_UNORM : VK_FORMAT_R8G8B8_SRGB;
  }
  else {
    create_info.vkFormat = is_data ? VK_FORMAT_R8G8B8A8_UNORM : VK_FORMAT_R8G8B8A8_SRGB;
  }
  create_info.baseWidth = levels[0].width;
  create_info.baseHeight = levels[0].height;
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

  for (unsigned int level = 0; level < num_levels; level++) {
    const ktx_size_t image_size = ktxTexture_GetImageSize(ktxTexture(texture), level);
    if (image_size != levels[level].size) {
      ktxTexture_Destroy(ktxTexture(texture));
      return KTX_INVALID_VALUE;
    }
    result = ktxTexture_SetImageFromMemory(ktxTexture(texture),
                                           level,
                                           /*layer*/ 0,
                                           /*faceSlice*/ 0,
                                           levels[level].bytes,
                                           levels[level].size);
    if (result != KTX_SUCCESS) {
      ktxTexture_Destroy(ktxTexture(texture));
      return result;
    }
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

void flip_bottom_up(const unsigned char *src,
                    unsigned int width,
                    unsigned int height,
                    unsigned int channels,
                    std::vector<unsigned char> &dst)
{
  const size_t row_size = size_t(width) * channels;
  dst.resize(row_size * height);
  for (unsigned int y = 0; y < height; y++) {
    memcpy(dst.data() + size_t(y) * row_size,
           src + size_t(height - 1 - y) * row_size,
           row_size);
  }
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
  if (pixels == nullptr || (channels != 3 && channels != 4)) {
    return KTX_INVALID_VALUE;
  }

  // KHR_texture_basisu requires width and height to be multiples of 4
  if (width % 4 != 0 || height % 4 != 0) {
    return KTX_INVALID_VALUE;
  }

  /* KTX2 stores rows top-to-bottom; `pixels` follows Blinder's bottom-to-top convention, so
   * flip while copying into a KTX-ready buffer. */
  std::vector<unsigned char> flipped;
  flip_bottom_up(pixels, width, height, channels, flipped);

  const LevelView level = {flipped.data(), width, height, flipped.size()};
  return write_basis(filename, channels, quality, is_data, use_uastc, compress, &level, 1);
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
  if (pixels == nullptr || filename == nullptr || (channels != 3 && channels != 4)) {
    return KTX_INVALID_VALUE;
  }

  // KHR_texture_basisu requires the base width and height to be multiples of 4.
  if (width == 0 || height == 0 || width % 4 != 0 || height % 4 != 0) {
    return KTX_INVALID_VALUE;
  }

  struct Geom {
    unsigned width;
    unsigned height;
    size_t offset;
    size_t size;
  };
  std::vector<Geom> chain;
  size_t offset = 0;
  unsigned level_w = width;
  unsigned level_h = height;
  for (;;) {
    const size_t row = size_t(level_w) * channels;
    if (row != 0 && level_h > SIZE_MAX / row) {
      return KTX_INVALID_VALUE;
    }
    const size_t level_bytes = row * level_h;
    if (offset > SIZE_MAX - level_bytes) {
      return KTX_INVALID_VALUE;
    }
    chain.push_back({level_w, level_h, offset, level_bytes});
    offset += level_bytes;
    if (level_w == 1 && level_h == 1) {
      break;
    }
    level_w = std::max(1u, level_w / 2);
    level_h = std::max(1u, level_h / 2);
  }
  if (offset != byte_length) {
    return KTX_INVALID_VALUE;
  }

  std::vector<std::vector<unsigned char>> flipped(chain.size());
  std::vector<LevelView> views(chain.size());
  for (size_t i = 0; i < chain.size(); i++) {
    flip_bottom_up(pixels + chain[i].offset,
                   chain[i].width,
                   chain[i].height,
                   channels,
                   flipped[i]);
    views[i] = {flipped[i].data(), chain[i].width, chain[i].height, flipped[i].size()};
  }

  return write_basis(filename,
                     channels,
                     quality,
                     is_data,
                     use_uastc,
                     compress,
                     views.data(),
                     static_cast<unsigned int>(views.size()));
}
