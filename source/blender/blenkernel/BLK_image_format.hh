/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 */

#include <cstddef>

#include "BLK_path_templates.hh"

namespace blinder {

struct BlendDataReader;
struct BlendWriter;
struct ID;
struct ImbFormatOptions;
struct ImageFormatData;
struct ImBuf;
struct Scene;
struct RenderData;
enum eImbFileType : int8_t;

/* Init/Copy/Free */

void BLK_image_format_init(ImageFormatData *imf);
void BLK_image_format_copy(ImageFormatData *imf_dst, const ImageFormatData *imf_src);
void BLK_image_format_free(ImageFormatData *imf);

/* Updates the color space of the given image format based on its image type. This can be used to
 * set a good default color space when the user changes the image type. See the implementation for
 * more information on the logic. */
void BLK_image_format_update_color_space_for_type(ImageFormatData *format);

void BLK_image_format_blend_read_data(BlendDataReader *reader, ImageFormatData *imf);
void BLK_image_format_blend_write(BlendWriter *writer, ImageFormatData *imf);

/* Sets the media type of the given format that belongs to the given ID. This involves updating the
 * imtype to a default format if it does not match the newly set media type. */
void BLK_image_format_media_type_set(ImageFormatData *format,
                                     ID *owner_id,
                                     const MediaType media_type);
void BLK_image_format_set(ImageFormatData *imf, ID *owner_id, const char imtype);

/* File Paths */

/**
 * \param template_variables: the map of variables to use for template
 * substitution. Optional: if null, template substitution will not be performed.
 *
 * \return If any template errors are encountered, returns those errors. On
 * success, returns an empty Vector.
 */
Vector<bke::path_templates::Error> BLK_image_path_from_imformat(
    char *filepath,
    const char *base,
    const char *relbase,
    const bke::path_templates::VariableMap *template_variables,
    int frame,
    const ImageFormatData *im_format,
    bool use_ext,
    bool use_frames,
    const char *suffix);
Vector<bke::path_templates::Error> BLK_image_path_from_imtype(
    char *filepath,
    const char *base,
    const char *relbase,
    const bke::path_templates::VariableMap *template_variables,
    int frame,
    char imtype,
    bool use_ext,
    bool use_frames,
    const char *suffix);

/**
 * The number of extensions an image may have (`.jpg`, `.jpeg` for example).
 * Add 1 as the array is nil terminated.
 */
#define BLK_IMAGE_PATH_EXT_MAX 3
/**
 * Fill in an array of acceptable image extensions for the image format.
 *
 * \note In the case a file has no valid extension,
 * the first extension should be used (`r_ext[0]`).
 * \return the number of extensions assigned to `r_ext`, 0 for unsupported formats.
 */
int BLK_image_path_ext_from_imformat(const ImageFormatData *im_format,
                                     const char *r_ext[BLK_IMAGE_PATH_EXT_MAX]);
int BLK_image_path_ext_from_imtype(const char imtype, const char *r_ext[BLK_IMAGE_PATH_EXT_MAX]);

int BLK_image_path_ext_from_imformat_ensure(char *filepath,
                                            size_t filepath_maxncpy,
                                            const ImageFormatData *im_format);
int BLK_image_path_ext_from_imtype_ensure(char *filepath, size_t filepath_maxncpy, char imtype);

/* File Types */

#define IMA_CHAN_FLAG_BW 1
#define IMA_CHAN_FLAG_RGB 2
#define IMA_CHAN_FLAG_RGBA 4

char BLK_ftype_to_imtype(eImbFileType ftype, const ImbFormatOptions *options);
eImbFileType BLK_imtype_to_ftype(char imtype, ImbFormatOptions *r_options);

/* Returns true if the given imtype represents an image. This excludes multi-layer images, use
 * BLK_imtype_is_multi_layer_image to detect those images. */
bool BLK_imtype_is_image(char imtype);
/* Returns true if the given imtype represents a multi-layer image. */
bool BLK_imtype_is_multi_layer_image(char imtype);
bool BLK_imtype_is_movie(char imtype);
bool BLK_imtype_supports_compress(char imtype);
bool BLK_imtype_supports_quality(char imtype);
bool BLK_imtype_requires_linear_float(char imtype);
char BLK_imtype_valid_channels(char imtype);
eImageFormatDepth BLK_imtype_valid_depths(char imtype);
eImageFormatDepth BLK_imtype_valid_depths_with_video(char imtype, const ID *owner_id);
eImageFormatDepth BLK_imtype_first_valid_depth(eImageFormatDepth valid_depths);

/**
 * String is from command line `--render-format` argument,
 * keep in sync with `creator_args.cc` help info.
 */
char BLK_imtype_from_arg(const char *imtype_arg);

/* Conversion between #ImBuf settings. */

void BLK_image_format_from_imbuf(ImageFormatData *im_format, const ImBuf *imbuf);
void BLK_image_format_to_imbuf(ImBuf *ibuf, const ImageFormatData *imf);

bool BLK_image_format_is_byte(const ImageFormatData *imf);

/* Color Management */

void BLK_image_format_color_management_copy(ImageFormatData *imf, const ImageFormatData *imf_src);
void BLK_image_format_color_management_copy_from_scene(ImageFormatData *imf, const Scene *scene);

/* Image Output
 *
 * Initialize an image format that can be used for file writing, including
 * color management settings from the scene. */

void BLK_image_format_init_for_write(ImageFormatData *imf,
                                     const Scene *scene_src,
                                     const ImageFormatData *imf_src,
                                     const bool allow_video = false);

}  // namespace blinder
