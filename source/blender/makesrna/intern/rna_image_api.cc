/* SPDX-FileCopyrightText: 2009 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>
#include <cstring>
#include <ctime>
#include <fcntl.h>

#include "BLD_path_utils.hh"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "BLK_packedFile.hh"

#include "rna_internal.hh" /* own include */

#ifdef BLR_RUNTIME

#  include "BLD_listbase.hh"
#  include "BLD_math_base_c.hh"
#  include "BLD_string.hh"

#  include "BLK_context.hh"
#  include "BLK_image.hh"
#  include "BLK_image_format.hh"
#  include "BLK_image_gpu.hh"
#  include "BLK_image_save.hh"
#  include "BLK_library.hh"
#  include "BLK_main.hh"

#  include "BLK_report.hh"
#  include "BLK_scene.hh"
#  include "GPU_texture.hh"

#  include "IMB_imbuf.hh"
#  include "IMB_partial_update.hh"

#  include "BLD_image_types.h"
#  include "BLD_scene_types.h"

#  include "MEM_guardedalloc.h"

#  include "WM_api.hh"

namespace blinder {

static void rna_ImagePackedFile_save(ImagePackedFile *imapf, Main *bmain, ReportList *reports)
{
  if (BLK_packedfile_write_to_file(
          reports, BLK_main_blendfile_path(bmain), imapf->filepath, imapf->packedfile) != RET_OK)
  {
    BLK_reportf(reports, RPT_ERROR, "Could not save packed file to disk as '%s'", imapf->filepath);
  }
}

static void rna_Image_save_render(Image *image,
                                  bContext *C,
                                  ReportList *reports,
                                  const char *path,
                                  Scene *scene,
                                  const int quality)
{
  Main *bmain = CTX_data_main(C);

  if (scene == nullptr) {
    scene = CTX_data_scene(C);
  }

  ImageSaveOptions opts;

  if (BLK_image_save_options_init(&opts, bmain, scene, image, nullptr, false, true)) {
    opts.save_copy = true;
    STRNCPY(opts.filepath, path);
    if (quality != 0) {
      opts.im_format.quality = clamp_i(quality, 0, 100);
    }

    if (!BLK_image_save(reports, bmain, image, nullptr, &opts)) {
      BLK_reportf(
          reports, RPT_ERROR, "Image '%s' could not be saved to '%s'", image->id.name + 2, path);
    }
  }
  else {
    BLK_reportf(reports, RPT_ERROR, "Image '%s' does not have any image data", image->id.name + 2);
  }

  BLK_image_save_options_free(&opts);

  WM_event_add_notifier(C, NC_IMAGE | NA_EDITED, image);
}

static void rna_Image_save(Image *image,
                           Main *bmain,
                           bContext *C,
                           ReportList *reports,
                           const char *path,
                           const int quality,
                           const bool save_copy)
{
  Scene *scene = CTX_data_scene(C);
  ImageSaveOptions opts;

  if (BLK_image_save_options_init(&opts, bmain, scene, image, nullptr, false, false)) {
    if (path && path[0]) {
      STRNCPY(opts.filepath, path);
    }
    if (quality != 0) {
      opts.im_format.quality = clamp_i(quality, 0, 100);
    }
    opts.save_copy = save_copy;
    if (!BLK_image_save(reports, bmain, image, nullptr, &opts)) {
      BLK_reportf(reports,
                  RPT_ERROR,
                  "Image '%s' could not be saved to '%s'",
                  image->id.name + 2,
                  image->filepath);
    }
  }
  else {
    BLK_reportf(reports, RPT_ERROR, "Image '%s' does not have any image data", image->id.name + 2);
  }

  BLK_image_save_options_free(&opts);

  WM_event_add_notifier(C, NC_IMAGE | NA_EDITED, image);
}

static void rna_Image_pack(
    Image *image, Main *bmain, bContext *C, ReportList *reports, const char *data, int data_len)
{
  BLK_image_packfile_ensure(bmain, image, reports, data, data_len);
  WM_event_add_notifier(C, NC_IMAGE | NA_EDITED, image);
}

static void rna_Image_unpack(Image *image, Main *bmain, ReportList *reports, int method)
{
  if (!BLK_image_has_packedfile(image)) {
    BLK_report(reports, RPT_ERROR, "Image not packed");
    return;
  }

  if (!ID_IS_EDITABLE(&image->id)) {
    BLK_report(reports, RPT_ERROR, "Image is not editable");
    return;
  }

  if (ELEM(image->source, IMA_SRC_MOVIE, IMA_SRC_SEQUENCE)) {
    BLK_report(reports, RPT_ERROR, "Unpacking movies or image sequences not supported");
    return;
  }

  /* reports its own error on failure */
  BLK_packedfile_unpack_image(bmain, reports, image, ePF_FileStatus(method));
}

static void rna_Image_reload(Image *image, Main *bmain)
{
  BLK_image_signal(bmain, image, nullptr, IMA_SIGNAL_RELOAD);
  WM_main_add_notifier(NC_IMAGE | NA_EDITED, image);
}

static void rna_Image_update(Image *image, ReportList *reports)
{
  ImBuf *ibuf = BLK_image_acquire_ibuf(image, nullptr, nullptr);

  if (ibuf == nullptr) {
    BLK_reportf(reports, RPT_ERROR, "Image '%s' does not have any image data", image->id.name + 2);
    return;
  }

  if (ibuf->byte_data()) {
    IMB_byte_from_float(ibuf);
  }

  IMB_partial_update_mark_full(ibuf);

  BLK_image_release_ibuf(image, ibuf, nullptr);
}

static void rna_Image_scale(
    Image *image, ReportList *reports, int width, int height, int frame, int tile_index)
{
  ImageUser iuser{};
  BLK_imageuser_default(&iuser);
  iuser.framenr = frame;
  if (image->source == IMA_SRC_TILED) {
    const ImageTile *tile = static_cast<ImageTile *>(BLD_findlink(&image->tiles, tile_index));
    if (tile != nullptr) {
      iuser.tile = tile->tile_number;
    }
  }

  if (!BLK_image_scale(image, width, height, &iuser)) {
    BLK_reportf(reports, RPT_ERROR, "Image '%s' failed to load image buffer", image->id.name + 2);
    return;
  }
  WM_main_add_notifier(NC_IMAGE | NA_EDITED, image);
}

static int rna_Image_gl_load(
    Image *image, ReportList *reports, int frame, int layer_index, int pass_index)
{
  ImageUser iuser;
  BLK_imageuser_default(&iuser);
  iuser.framenr = frame;
  iuser.layer = layer_index;
  iuser.pass = pass_index;
  if (image->rr != nullptr) {
    BLK_image_multilayer_index(image->rr, &iuser);
  }

  gpu::Texture *tex = BLK_image_acquire_gpu_texture(image, &iuser);

  if (tex == nullptr) {
    BLK_reportf(reports, RPT_ERROR, "Failed to load image texture '%s'", image->id.name + 2);
    /* TODO(fclem): this error code makes no sense for vulkan. */
    return 0x0502; /* GL_INVALID_OPERATION */
  }

  GPU_texture_free(tex);

  return 0; /* GL_NO_ERROR */
}

static int rna_Image_gl_touch(
    Image *image, ReportList *reports, int frame, int layer_index, int pass_index)
{
  /* Load tags as well, so this is the same and effectively was already since the
   * initial implementation. */
  return rna_Image_gl_load(image, reports, frame, layer_index, pass_index);
}

static void rna_Image_gl_free(Image *image)
{
  BLK_image_free_gpu_texture_caches(image);

  /* Remove the no-collect flag, image is available for garbage collection again. */
  image->flag &= ~IMA_NOCOLLECT;
}

static void rna_Image_filepath_from_user(Image *image, ImageUser *image_user, char *filepath)
{
  BLK_image_user_file_path(image_user, image, filepath);
}

static void rna_Image_buffers_free(Image *image)
{
  BLK_image_free_buffers_ex(image, true);
}

}  // namespace blinder

#else

namespace blinder {

void BLR_api_image_packed_file(StructRNA *srna)
{
  FunctionRNA *func;

  func = BLR_def_function(srna, "save", "rna_ImagePackedFile_save");
  BLR_def_function_ui_description(func, "Save the packed file to its filepath");
  BLR_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_REPORTS);
}

void BLR_api_image(StructRNA *srna)
{
  FunctionRNA *func;
  PropertyRNA *parm;

  func = BLR_def_function(srna, "save_render", "rna_Image_save_render");
  BLR_def_function_ui_description(func,
                                  "Save image to a specific path using a scenes render settings");
  BLR_def_function_flag(func, FUNC_USE_CONTEXT | FUNC_USE_REPORTS);
  parm = BLR_def_string_file_path(func, "filepath", nullptr, 0, "", "Output path");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_pointer(func, "scene", "Scene", "", "Scene to take image parameters from");
  BLR_def_int(func,
              "quality",
              0,
              0,
              100,
              "Quality",
              "Quality for image formats that support lossy compression, uses default quality if "
              "not specified",
              0,
              100);

  func = BLR_def_function(srna, "save", "rna_Image_save");
  BLR_def_function_ui_description(func, "Save image");
  BLR_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_CONTEXT | FUNC_USE_REPORTS);
  BLR_def_string_file_path(func,
                           "filepath",
                           nullptr,
                           0,
                           "",
                           "Output path, uses image data-block filepath if not specified");
  BLR_def_int(func,
              "quality",
              0,
              0,
              100,
              "Quality",
              "Quality for image formats that support lossy compression, uses default quality if "
              "not specified",
              0,
              100);
  BLR_def_boolean(func,
                  "save_copy",
                  false,
                  "Save Copy",
                  "Save the image as a copy, without updating current image's filepath");

  func = BLR_def_function(srna, "pack", "rna_Image_pack");
  BLR_def_function_ui_description(func, "Pack an image as embedded data into the .blend file");
  BLR_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_CONTEXT | FUNC_USE_REPORTS);
  parm = BLR_def_property(func, "data", PROP_STRING, PROP_BYTESTRING);
  BLR_def_property_ui_text(parm, "data", "Raw data (bytes, exact content of the embedded file)");
  BLR_def_int(func,
              "data_len",
              0,
              0,
              INT_MAX,
              "data_len",
              "length of given data (mandatory if data is provided)",
              0,
              INT_MAX);

  func = BLR_def_function(srna, "unpack", "rna_Image_unpack");
  BLR_def_function_ui_description(func, "Save an image packed in the .blend file to disk");
  BLR_def_function_flag(func, FUNC_USE_MAIN | FUNC_USE_REPORTS);
  BLR_def_enum(
      func, "method", rna_enum_unpack_method_items, PF_USE_LOCAL, "method", "How to unpack");

  func = BLR_def_function(srna, "reload", "rna_Image_reload");
  BLR_def_function_flag(func, FUNC_USE_MAIN);
  BLR_def_function_ui_description(func, "Reload the image from its source path");

  func = BLR_def_function(srna, "update", "rna_Image_update");
  BLR_def_function_ui_description(func, "Update the display image from the floating-point buffer");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);

  func = BLR_def_function(srna, "scale", "rna_Image_scale");
  BLR_def_function_ui_description(func, "Scale the buffer of the image, in pixels");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_int(func, "width", 1, 1, INT_MAX, "", "Width", 1, INT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  parm = BLR_def_int(func, "height", 1, 1, INT_MAX, "", "Height", 1, INT_MAX);
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_REQUIRED);
  BLR_def_int(func, "frame", 0, 0, INT_MAX, "Frame", "Frame (for image sequences)", 0, INT_MAX);
  BLR_def_int(
      func, "tile_index", 0, 0, INT_MAX, "Tile", "Tile index (for tiled images)", 0, INT_MAX);

  func = BLR_def_function(srna, "gl_touch", "rna_Image_gl_touch");
  BLR_def_function_ui_description(
      func, "Delay the image from being cleaned from the cache due inactivity");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_int(
      func, "frame", 0, 0, INT_MAX, "Frame", "Frame of image sequence or movie", 0, INT_MAX);
  BLR_def_int(func,
              "layer_index",
              0,
              0,
              INT_MAX,
              "Layer",
              "Index of layer that should be loaded",
              0,
              INT_MAX);
  BLR_def_int(func,
              "pass_index",
              0,
              0,
              INT_MAX,
              "Pass",
              "Index of pass that should be loaded",
              0,
              INT_MAX);
  /* return value */
  parm = BLR_def_int(
      func, "error", 0, INT_MIN, INT_MAX, "Error", "OpenGL error value", INT_MIN, INT_MAX);
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "gl_load", "rna_Image_gl_load");
  BLR_def_function_ui_description(
      func,
      "Load the image into an OpenGL texture. On success, image.bindcode will contain the "
      "OpenGL texture bindcode. Colors read from the texture will be in scene linear color space "
      "and have premultiplied or straight alpha matching the image alpha mode.");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  BLR_def_int(
      func, "frame", 0, 0, INT_MAX, "Frame", "Frame of image sequence or movie", 0, INT_MAX);
  BLR_def_int(func,
              "layer_index",
              0,
              0,
              INT_MAX,
              "Layer",
              "Index of layer that should be loaded",
              0,
              INT_MAX);
  BLR_def_int(func,
              "pass_index",
              0,
              0,
              INT_MAX,
              "Pass",
              "Index of pass that should be loaded",
              0,
              INT_MAX);
  /* return value */
  parm = BLR_def_int(
      func, "error", 0, INT_MIN, INT_MAX, "Error", "OpenGL error value", INT_MIN, INT_MAX);
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "gl_free", "rna_Image_gl_free");
  BLR_def_function_ui_description(func, "Free the image from OpenGL graphics memory");

  /* path to an frame specified by image user */
  func = BLR_def_function(srna, "filepath_from_user", "rna_Image_filepath_from_user");
  BLR_def_function_ui_description(
      func,
      "Return the absolute path to the filepath of an image frame specified by the image user");
  BLR_def_pointer(
      func, "image_user", "ImageUser", "", "Image user of the image to get filepath for");
  parm = BLR_def_string_file_path(func,
                                  "filepath",
                                  nullptr,
                                  FILE_MAX,
                                  "File Path",
                                  "The resulting filepath from the image and its user");
  BLR_def_parameter_flags(
      parm, PROP_THICK_WRAP, ParameterFlag(0)); /* needed for string return value */
  BLR_def_function_output(func, parm);

  func = BLR_def_function(srna, "buffers_free", "rna_Image_buffers_free");
  BLR_def_function_ui_description(func, "Free the image buffers from memory");

  /* TODO: pack/unpack, maybe should be generic functions? */
}

}  // namespace blinder

#endif
