/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 *
 * Minimal stub RNA structs and enums for removed Video Sequence Editor.
 */

#include "BLD_scene_types.h"
#include "BLD_sequence_types.h"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"
#include "rna_internal.hh"

#include "UI_resources.hh"

namespace blinder {

/* clang-format off */
#define BLR_ENUM_SEQUENCER_VIDEO_MODIFIER_TYPE_ITEMS \
  {eSeqModifierType_BrightContrast, "BRIGHT_CONTRAST", ICON_MOD_BRIGHTNESS_CONTRAST, "Brightness/Contrast", ""}, \
  {eSeqModifierType_ColorBalance, "COLOR_BALANCE", ICON_MOD_COLOR_BALANCE, "Color Balance", ""}, \
  {eSeqModifierType_Compositor, "COMPOSITOR", ICON_NODE_COMPOSITING, "Compositor", ""}, \
  {eSeqModifierType_Curves, "CURVES", ICON_MOD_CURVES, "Curves", ""}, \
  {eSeqModifierType_HueCorrect, "HUE_CORRECT", ICON_MOD_HUE_CORRECT, "Hue Correct", ""}, \
  {eSeqModifierType_Mask, "MASK", ICON_MOD_MASK, "Mask", ""}, \
  {eSeqModifierType_Tonemap, "TONEMAP", ICON_MOD_TONEMAP, "Tone Map", ""}, \
  {eSeqModifierType_WhiteBalance, "WHITE_BALANCE", ICON_MOD_WHITE_BALANCE, "White Balance", ""}

#define BLR_ENUM_SEQUENCER_AUDIO_MODIFIER_TYPE_ITEMS \
  {eSeqModifierType_SoundEqualizer, "SOUND_EQUALIZER", ICON_NONE, "Sound Equalizer", ""}, \
  {eSeqModifierType_Pitch, "PITCH", ICON_NONE, "Pitch", ""}, \
  {eSeqModifierType_Echo, "ECHO", ICON_NONE, "Echo", ""}
/* clang-format on */

const EnumPropertyItem rna_enum_strip_modifier_type_items[] = {
    BLR_ENUM_SEQUENCER_VIDEO_MODIFIER_TYPE_ITEMS,
    BLR_ENUM_SEQUENCER_AUDIO_MODIFIER_TYPE_ITEMS,
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_strip_video_modifier_type_items[] = {
    BLR_ENUM_SEQUENCER_VIDEO_MODIFIER_TYPE_ITEMS,
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_strip_sound_modifier_type_items[] = {
    BLR_ENUM_SEQUENCER_AUDIO_MODIFIER_TYPE_ITEMS,
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_strip_color_items[] = {
    {STRIP_COLOR_NONE, "NONE", ICON_X, "None", "Assign no color tag to the collection"},
    {STRIP_COLOR_01, "COLOR_01", ICON_STRIP_COLOR_01, "Color 01", ""},
    {STRIP_COLOR_02, "COLOR_02", ICON_STRIP_COLOR_02, "Color 02", ""},
    {STRIP_COLOR_03, "COLOR_03", ICON_STRIP_COLOR_03, "Color 03", ""},
    {STRIP_COLOR_04, "COLOR_04", ICON_STRIP_COLOR_04, "Color 04", ""},
    {STRIP_COLOR_05, "COLOR_05", ICON_STRIP_COLOR_05, "Color 05", ""},
    {STRIP_COLOR_06, "COLOR_06", ICON_STRIP_COLOR_06, "Color 06", ""},
    {STRIP_COLOR_07, "COLOR_07", ICON_STRIP_COLOR_07, "Color 07", ""},
    {STRIP_COLOR_08, "COLOR_08", ICON_STRIP_COLOR_08, "Color 08", ""},
    {STRIP_COLOR_09, "COLOR_09", ICON_STRIP_COLOR_09, "Color 09", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_strip_scale_method_items[] = {
    {SEQ_SCALE_TO_FIT, "FIT", 0, "Scale to Fit", ""},
    {SEQ_SCALE_TO_FILL, "FILL", 0, "Scale to Fill", ""},
    {SEQ_STRETCH_TO_FILL, "STRETCH", 0, "Stretch to Fill", ""},
    {SEQ_USE_ORIGINAL_SIZE, "ORIGINAL", 0, "Use Original Size", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_strip_overlap_mode_items[] = {
    {SEQ_OVERLAP_RIPPLE, "RIPPLE", ICON_SEQ_OVERLAP_RIPPLE, "Ripple", ""},
    {SEQ_OVERLAP_OVERWRITE, "OVERWRITE", ICON_SEQ_OVERLAP_OVERWRITE, "Overwrite", ""},
    {SEQ_OVERLAP_SHUFFLE, "SHUFFLE", ICON_SEQ_OVERLAP_SHUFFLE, "Shuffle", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_pitch_mode_items[] = {
    {ePitchMode::PITCH_MODE_SEMITONES, "SEMITONES", 0, "Semitones", ""},
    {ePitchMode::PITCH_MODE_RATIO, "RATIO", 0, "Ratio", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

const EnumPropertyItem rna_enum_pitch_quality_items[] = {
    {ePitchQuality::PITCH_QUALITY_HIGH, "HIGH", 0, "High", ""},
    {ePitchQuality::PITCH_QUALITY_FAST, "FAST", 0, "Fast", ""},
    {ePitchQuality::PITCH_QUALITY_CONSISTENT, "CONSISTENT", 0, "Consistent", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

}  // namespace blinder

#ifndef BLR_RUNTIME

namespace blinder {

static void def_seq_struct(BlenderRNA *brna,
                           const char *name,
                           const char *parent = nullptr,
                           const char *sdna = nullptr)
{
  StructRNA *srna = BLR_def_struct(brna, name, parent);
  if (sdna) {
    BLR_def_struct_sdna(srna, sdna);
  }
}

void BLR_def_sequencer(BlenderRNA *brna)
{
  def_seq_struct(brna, "StripElement", nullptr, "StripElem");
  def_seq_struct(brna, "RetimingKey", nullptr, "SeqRetimingKey");
  def_seq_struct(brna, "StripCrop", nullptr, "StripCrop");
  def_seq_struct(brna, "StripTransform", nullptr, "StripTransform");
  def_seq_struct(brna, "StripProxy", nullptr, "StripProxy");
  def_seq_struct(brna, "StripColorBalanceData", nullptr, "StripColorBalance");
  def_seq_struct(brna, "StripColorBalance", "StripColorBalanceData", "StripColorBalance");
  def_seq_struct(brna, "StripModifiers", nullptr, "Strip");
  def_seq_struct(brna, "Strip");
  def_seq_struct(brna, "SequenceTimelineChannel", nullptr, "SeqTimelineChannel");
  def_seq_struct(brna, "StripsTopLevel", nullptr, "Editing");
  def_seq_struct(brna, "SequenceEditor", nullptr, "Editing");
  def_seq_struct(brna, "ImageStrip", "Strip", "Strip");
  def_seq_struct(brna, "StripsMeta", nullptr, "Strip");
  def_seq_struct(brna, "MetaStrip", "Strip", "Strip");
  def_seq_struct(brna, "SceneStrip", "Strip", "Strip");
  def_seq_struct(brna, "MovieStrip", "Strip", "Strip");
  def_seq_struct(brna, "MovieClipStrip", "Strip", "Strip");
  def_seq_struct(brna, "MaskStrip", "Strip", "Strip");
  def_seq_struct(brna, "SoundStrip", "Strip", "Strip");
  def_seq_struct(brna, "EffectStrip", "Strip", "Strip");
  def_seq_struct(brna, "SequencerCompositorEffectProperties");
  def_seq_struct(brna, "SequencerCompositorEffectPropertiesEmpty");
  def_seq_struct(brna, "StripModifier", nullptr, "StripModifierData");
  def_seq_struct(brna, "ColorBalanceModifier", "StripModifier", "ColorBalanceModifierData");
  def_seq_struct(brna, "WhiteBalanceModifier", "StripModifier", "WhiteBalanceModifierData");
  def_seq_struct(brna, "CurvesModifier", "StripModifier", "CurvesModifierData");
  def_seq_struct(brna, "HueCorrectModifier", "StripModifier", "HueCorrectModifierData");
  def_seq_struct(brna, "MaskStripModifier", "StripModifier", "BrightContrastModifierData");
  def_seq_struct(brna, "BrightContrastModifier", "StripModifier", "BrightContrastModifierData");
  def_seq_struct(
      brna, "SequencerTonemapModifierData", "StripModifier", "SequencerTonemapModifierData");
  def_seq_struct(brna, "SequencerCompositorModifierProperties");
  def_seq_struct(brna,
                 "SequencerCompositorModifierPropertiesEmpty",
                 nullptr,
                 "SequencerCompositorModifierData");
  def_seq_struct(brna,
                 "SequencerCompositorModifierData",
                 "StripModifier",
                 "SequencerCompositorModifierData");
  def_seq_struct(brna, "EQCurveMappingData", nullptr, "EQCurveMappingData");
  def_seq_struct(brna, "SoundEqualizerModifier", "StripModifier", "SoundEqualizerModifierData");
  def_seq_struct(brna, "PitchModifier", "StripModifier", "PitchModifierData");
  def_seq_struct(brna, "EchoModifier", "StripModifier", "EchoModifierData");
}

}  // namespace blinder

#endif
