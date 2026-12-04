/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup blf
 */

#pragma once

#include "BLD_enum_flags.hh"

namespace blinder {

enum class FontShadowType {
  None = 0,
  Blur3x3 = 3,
  Blur5x5 = 5,
  Outline = 6,
};

enum class BLFWrapMode : int {
  /** Only on ASCII space and line feed. Legacy and invariant. */
  Minimal = 0,
  /** Multilingual, informed by Unicode Standard Annex #14. */
  Typographical = 1 << 0,
  /** Wrap on file path separators, space, underscores. */
  Path = 1 << 1,
  /** Line break at limit. */
  HardLimit = 1 << 2,
};
ENUM_OPERATORS(BLFWrapMode);

enum FontFlags {
  BLDF_NONE = 0,
  BLDF_ROTATION = 1 << 0,
  BLDF_CLIPPING = 1 << 1,
  BLDF_SHADOW = 1 << 2,
  // BLDF_FLAG_UNUSED_3 = 1 << 3, /* dirty */
  // BLDF_MATRIX = 1 << 4,
  BLDF_ASPECT = 1 << 5,
  BLDF_WORD_WRAP = 1 << 6,
  /** No anti-aliasing. */
  BLDF_MONOCHROME = 1 << 7,
  BLDF_HINTING_NONE = 1 << 8,
  BLDF_HINTING_SLIGHT = 1 << 9,
  BLDF_HINTING_FULL = 1 << 10,
  BLDF_BOLD = 1 << 11,
  BLDF_ITALIC = 1 << 12,
  /** Intended USE is monospaced, regardless of font type. */
  BLDF_MONOSPACED = 1 << 13,
  /** A font within the default stack of fonts. */
  BLDF_DEFAULT = 1 << 14,
  /** Must only be used as last font in the stack. */
  BLDF_LAST_RESORT = 1 << 15,
  /** Failure to load this font. Don't try again. */
  BLDF_BAD_FONT = 1 << 16,
  /**
   * At small sizes glyphs are rendered at multiple sub-pixel positions.
   *
   * \note Can be checked without checking #BLDF_MONOSPACED which can be assumed to be disabled.
   */
  BLDF_RENDER_SUBPIXELAA = 1 << 18,

  /** Do not look in other fonts when a glyph is not found in this font. */
  BLDF_NO_FALLBACK = 1 << 19,
};
ENUM_OPERATORS(FontFlags);

}  // namespace blinder
