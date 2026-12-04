/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLD_camera_types.h"
#include "BLD_text_types.h"

#include "BLI_math_rotation_c.hh"

#include "BLDT_translation.hh"

#include "BLR_define.hh"

#include "rna_internal.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#ifdef BLR_RUNTIME

#  include <fmt/format.h>

#  include "BLI_path_utils.hh"
#  include "BLI_string.hh"

#  include "BLK_camera.h"
#  include "BLK_lib_id.hh"
#  include "BLK_main.hh"
#  include "BLK_object.hh"
#  include "BLK_report.hh"

#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"

#  ifdef WITH_SEQUENCER
#    include "SEQ_relations.hh"
#  endif

#  include "RE_engine.h"

namespace blinder {

static float rna_Camera_angle_get(PointerRNA *ptr)
{
  const Camera *cam = id_cast<const Camera *>(ptr->owner_id);
  float sensor = BLK_camera_sensor_size(cam->sensor_fit, cam->sensor_x, cam->sensor_y);
  return focallength_to_fov(cam->lens, sensor);
}

static void rna_Camera_angle_set(PointerRNA *ptr, float value)
{
  Camera *cam = id_cast<Camera *>(ptr->owner_id);
  float sensor = BLK_camera_sensor_size(cam->sensor_fit, cam->sensor_x, cam->sensor_y);
  cam->lens = fov_to_focallength(value, sensor);
}

static float rna_Camera_angle_x_get(PointerRNA *ptr)
{
  const Camera *cam = id_cast<const Camera *>(ptr->owner_id);
  return focallength_to_fov(cam->lens, cam->sensor_x);
}

static void rna_Camera_angle_x_set(PointerRNA *ptr, float value)
{
  Camera *cam = id_cast<Camera *>(ptr->owner_id);
  cam->lens = fov_to_focallength(value, cam->sensor_x);
}

static float rna_Camera_angle_y_get(PointerRNA *ptr)
{
  const Camera *cam = id_cast<const Camera *>(ptr->owner_id);
  return focallength_to_fov(cam->lens, cam->sensor_y);
}

static void rna_Camera_angle_y_set(PointerRNA *ptr, float value)
{
  Camera *cam = id_cast<Camera *>(ptr->owner_id);
  cam->lens = fov_to_focallength(value, cam->sensor_y);
}

static void rna_Camera_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  Camera *camera = id_cast<Camera *>(ptr->owner_id);

  DEG_id_tag_update(&camera->id, 0);
}

static void rna_Camera_dependency_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  Camera *camera = id_cast<Camera *>(ptr->owner_id);
  DEG_relations_tag_update(bmain);
  DEG_id_tag_update(&camera->id, 0);
}

static void rna_Camera_custom_update(Main * /*bmain*/, Scene *scene, PointerRNA *ptr)
{
  Camera *camera = id_cast<Camera *>(ptr->owner_id);
  RenderEngineType *engine_type = (scene != nullptr) ? RE_engines_find(scene->r.engine) : nullptr;

  if (engine_type && engine_type->update_custom_camera) {
    /* auto update camera */
    RenderEngine *engine = RE_engine_create(engine_type);
    engine_type->update_custom_camera(engine, camera);
    RE_engine_free(engine);
  }

  DEG_id_tag_update(&camera->id, 0);
}

static void rna_Camera_custom_mode_set(PointerRNA *ptr, int value)
{
  Camera *camera = id_cast<Camera *>(ptr->owner_id);

  if (camera->custom_mode != eCamera_CustomMode(value)) {
    camera->custom_mode = eCamera_CustomMode(value);
    camera->custom_filepath[0] = '\0';

    /* replace text data-block by filepath */
    if (camera->custom_shader) {
      Text *text = reinterpret_cast<Text *>(camera->custom_shader);

      if (value == CAM_CUSTOM_SHADER_EXTERNAL && text->filepath) {
        STRNCPY(camera->custom_filepath, text->filepath);
        BLI_path_abs(camera->custom_filepath, ID_BLEND_PATH_FROM_GLOBAL(&text->id));
        BLI_path_rel(camera->custom_filepath, ID_BLEND_PATH_FROM_GLOBAL(&camera->id));
      }

      id_us_min(&camera->custom_shader->id);
      camera->custom_shader = nullptr;
    }

    /* remove any bytecode */
    if (camera->custom_bytecode) {
      MEM_delete(camera->custom_bytecode);
      camera->custom_bytecode = nullptr;
    }
    camera->custom_bytecode_hash[0] = '\0';
  }
}

static void rna_Camera_custom_bytecode_get(PointerRNA *ptr, char *value)
{
  Camera *camera = id_cast<Camera *>(ptr->owner_id);
  strcpy(value, (camera->custom_bytecode) ? camera->custom_bytecode : "");
}

static int rna_Camera_custom_bytecode_length(PointerRNA *ptr)
{
  Camera *camera = id_cast<Camera *>(ptr->owner_id);
  return (camera->custom_bytecode) ? strlen(camera->custom_bytecode) : 0;
}

static void rna_Camera_custom_bytecode_set(PointerRNA *ptr, const char *value)
{
  Camera *camera = id_cast<Camera *>(ptr->owner_id);
  if (camera->custom_bytecode) {
    MEM_delete(camera->custom_bytecode);
  }

  if (value && value[0]) {
    camera->custom_bytecode = BLI_strdup(value);
  }
  else {
    camera->custom_bytecode = nullptr;
  }
}

static CameraBGImage *rna_Camera_background_images_new(Camera *cam)
{
  CameraBGImage *bgpic = BLK_camera_background_image_new(cam);

  WM_main_add_notifier(NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, cam);

  return bgpic;
}

static void rna_Camera_background_images_remove(Camera *cam,
                                                ReportList *reports,
                                                PointerRNA *bgpic_ptr)
{
  CameraBGImage *bgpic = static_cast<CameraBGImage *>(bgpic_ptr->data);
  if (BLI_findindex(&cam->bg_images, bgpic) == -1) {
    BLK_report(reports, RPT_ERROR, "Background image cannot be removed");
  }

  BLK_camera_background_image_remove(cam, bgpic);
  bgpic_ptr->invalidate();

  WM_main_add_notifier(NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, cam);
}

static void rna_Camera_background_images_clear(Camera *cam)
{
  BLK_camera_background_image_clear(cam);

  WM_main_add_notifier(NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, cam);
}

static std::optional<std::string> rna_Camera_background_image_path(const PointerRNA *ptr)
{
  const CameraBGImage *bgpic = static_cast<const CameraBGImage *>(ptr->data);
  const Camera *camera = id_cast<const Camera *>(ptr->owner_id);

  const int bgpic_index = BLI_findindex(&camera->bg_images, bgpic);

  if (bgpic_index >= 0) {
    return fmt::format("background_images[{}]", bgpic_index);
  }

  return std::nullopt;
}

std::optional<std::string> rna_CameraBackgroundImage_image_or_movieclip_user_path(
    const PointerRNA *ptr)
{
  const char *user = static_cast<const char *>(ptr->data);
  const Camera *camera = id_cast<const Camera *>(ptr->owner_id);

  int bgpic_index = BLI_findindex(&camera->bg_images, user - offsetof(CameraBGImage, iuser));
  if (bgpic_index >= 0) {
    return fmt::format("background_images[{}].image_user", bgpic_index);
  }

  bgpic_index = BLI_findindex(&camera->bg_images, user - offsetof(CameraBGImage, cuser));
  if (bgpic_index >= 0) {
    return fmt::format("background_images[{}].clip_user", bgpic_index);
  }

  return std::nullopt;
}

static bool rna_Camera_background_images_override_apply(
    Main *bmain, RNAPropertyOverrideApplyContext &rnaapply_ctx)
{
  PointerRNA *ptr_dst = &rnaapply_ctx.ptr_dst;
  PointerRNA *ptr_src = &rnaapply_ctx.ptr_src;
  PropertyRNA *prop_dst = rnaapply_ctx.prop_dst;
  IDOverrideLibraryPropertyOperation *opop = rnaapply_ctx.liboverride_operation;

  BLI_assert_msg(opop->operation == LIBOVERRIDE_OP_INSERT_AFTER,
                 "Unsupported RNA override operation on background images collection");

  Camera *cam_dst = id_cast<Camera *>(ptr_dst->owner_id);
  const Camera *cam_src = id_cast<const Camera *>(ptr_src->owner_id);

  /* Remember that insertion operations are defined and stored in correct order, which means that
   * even if we insert several items in a row, we always insert first one, then second one, etc.
   * So we should always find 'anchor' constraint in both _src *and* _dst. */
  CameraBGImage *bgpic_anchor = static_cast<CameraBGImage *>(
      BLI_findlink(&cam_dst->bg_images, opop->subitem_reference_index));

  /* If `bgpic_anchor` is nullptr, `bgpic_src` will be inserted in first position. */
  const CameraBGImage *bgpic_src = static_cast<const CameraBGImage *>(
      BLI_findlink(&cam_src->bg_images, opop->subitem_local_index));

  if (bgpic_src == nullptr) {
    BLI_assert(bgpic_src != nullptr);
    return false;
  }

  CameraBGImage *bgpic_dst = BLK_camera_background_image_copy(bgpic_src, 0);

  /* This handles nullptr anchor as expected by adding at head of list. */
  BLI_insertlinkafter(&cam_dst->bg_images, bgpic_anchor, bgpic_dst);

  BLR_property_update_main(bmain, nullptr, ptr_dst, prop_dst);
  return true;
}

static void rna_Camera_dof_update(Main *bmain, Scene *scene, PointerRNA * /*ptr*/)
{
#  ifdef WITH_SEQUENCER
  seq::relations_invalidate_scene_strips(bmain, scene);
#  else
  (void)bmain;
#  endif
  WM_main_add_notifier(NC_SCENE | ND_SEQUENCER, scene);
}

std::optional<std::string> rna_CameraDOFSettings_path(const PointerRNA *ptr)
{
  /* if there is ID-data, resolve the path using the index instead of by name,
   * since the name used is the name of the texture assigned, but the texture
   * may be used multiple times in the same stack
   */
  if (ptr->owner_id) {
    if (GS(ptr->owner_id->name) == ID_CA) {
      return "dof";
    }
  }

  return "";
}

static void rna_CameraDOFSettings_aperture_blades_set(PointerRNA *ptr, const int value)
{
  CameraDOFSettings *dofsettings = static_cast<CameraDOFSettings *>(ptr->data);

  if (ELEM(value, 1, 2)) {
    if (dofsettings->aperture_blades == 0) {
      dofsettings->aperture_blades = 3;
    }
    else {
      dofsettings->aperture_blades = 0;
    }
  }
  else {
    dofsettings->aperture_blades = value;
  }
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_camera_background_image(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem bgpic_source_items[] = {
      {CAM_BGIMG_SOURCE_IMAGE, "IMAGE", 0, "Image", ""},
      {CAM_BGIMG_SOURCE_MOVIE, "MOVIE_CLIP", 0, "Movie Clip", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem bgpic_camera_frame_items[] = {
      {0, "STRETCH", 0, "Stretch", ""},
      {CAM_BGIMG_FLAG_CAMERA_ASPECT, "FIT", 0, "Fit", ""},
      {CAM_BGIMG_FLAG_CAMERA_ASPECT | CAM_BGIMG_FLAG_CAMERA_CROP, "CROP", 0, "Crop", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem bgpic_display_depth_items[] = {
      {0, "BACK", 0, "Back", ""},
      {CAM_BGIMG_FLAG_FOREGROUND, "FRONT", 0, "Front", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "CameraBackgroundImage", nullptr);
  BLR_def_struct_sdna(srna, "CameraBGImage");
  BLR_def_struct_ui_text(
      srna, "Background Image", "Image and settings for display in the 3D View background");
  BLR_def_struct_path_func(srna, "rna_Camera_background_image_path");

  prop = BLR_def_boolean(srna,
                         "is_override_data",
                         false,
                         "Override Background Image",
                         "In a local override camera, whether this background image comes from "
                         "the linked reference camera, or is local to the override");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_boolean_negative_sdna(
      prop, nullptr, "flag", CAM_BGIMG_FLAG_OVERRIDE_LIBRARY_LOCAL);

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "source", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "source");
  BLR_def_property_enum_items(prop, bgpic_source_items);
  BLR_def_property_ui_text(prop, "Background Source", "Data source used for background");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "image", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "ima");
  BLR_def_property_ui_text(prop, "Image", "Image displayed and edited in this space");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "clip", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "clip");
  BLR_def_property_ui_text(prop, "MovieClip", "Movie clip displayed and edited in this space");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "image_user", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "ImageUser");
  BLR_def_property_pointer_sdna(prop, nullptr, "iuser");
  BLR_def_property_ui_text(
      prop,
      "Image User",
      "Parameters defining which layer, pass and frame of the image is displayed");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "clip_user", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_struct_type(prop, "MovieClipUser");
  BLR_def_property_pointer_sdna(prop, nullptr, "cuser");
  BLR_def_property_ui_text(
      prop, "Clip User", "Parameters defining which frame of the movie clip is displayed");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "offset", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "offset");
  BLR_def_property_ui_text(prop, "Offset", "");
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 0.1, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "scale");
  BLR_def_property_ui_text(prop, "Scale", "Scale the background image");
  BLR_def_property_range(prop, 0.0, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0, 10.0, 0.100, BLR_TRANSLATION_PREC_DEFAULT);
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "rotation", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_float_sdna(prop, nullptr, "rotation");
  BLR_def_property_ui_text(
      prop, "Rotation", "Rotation for the background image (ortho view only)");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "use_flip_x", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_BGIMG_FLAG_FLIP_X);
  BLR_def_property_ui_text(prop, "Flip Horizontally", "Flip the background image horizontally");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "use_flip_y", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_BGIMG_FLAG_FLIP_Y);
  BLR_def_property_ui_text(prop, "Flip Vertically", "Flip the background image vertically");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "alpha", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "alpha");
  BLR_def_property_ui_text(
      prop, "Opacity", "Image opacity to blend the image against the background color");
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_expanded", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NO_DEG_UPDATE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_BGIMG_FLAG_EXPANDED);
  BLR_def_property_ui_text(prop, "Show Expanded", "Show the details in the user interface");
  BLR_def_property_ui_icon(prop, ICON_RIGHTARROW, 1);

  prop = BLR_def_property(srna, "use_camera_clip", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_BGIMG_FLAG_CAMERACLIP);
  BLR_def_property_ui_text(prop, "Camera Clip", "Use movie clip from active scene camera");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_background_image", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_negative_sdna(prop, nullptr, "flag", CAM_BGIMG_FLAG_DISABLED);
  BLR_def_property_ui_text(prop, "Show Background Image", "Show this image as background");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_on_foreground", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_BGIMG_FLAG_FOREGROUND);
  BLR_def_property_ui_text(
      prop, "Show On Foreground", "Show this image in front of objects in viewport");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  /* expose 1 flag as a enum of 2 items */
  prop = BLR_def_property(srna, "display_depth", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, bgpic_display_depth_items);
  BLR_def_property_ui_text(prop, "Depth", "Display under or over everything");
  BLR_def_property_translation_context(prop, BLDT_I18NCONTEXT_ID_CAMERA);
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  /* expose 2 flags as a enum of 3 items */
  prop = BLR_def_property(srna, "frame_method", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, bgpic_camera_frame_items);
  BLR_def_property_enum_default(prop, CAM_BGIMG_FLAG_CAMERA_ASPECT);
  BLR_def_property_ui_text(prop, "Frame Method", "How the image fits in the camera frame");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  BLR_define_lib_overridable(false);
}

static void rna_def_camera_background_images(BlenderRNA *brna, PropertyRNA *cprop)
{
  StructRNA *srna;
  FunctionRNA *func;
  PropertyRNA *parm;

  BLR_def_property_srna(cprop, "CameraBackgroundImages");
  srna = BLR_def_struct(brna, "CameraBackgroundImages", nullptr);
  BLR_def_struct_sdna(srna, "Camera");
  BLR_def_struct_ui_text(srna, "Background Images", "Collection of background images");

  func = BLR_def_function(srna, "new", "rna_Camera_background_images_new");
  BLR_def_function_ui_description(func, "Add new background image");
  parm = BLR_def_pointer(
      func, "image", "CameraBackgroundImage", "", "Image displayed as viewport background");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, ParameterFlag(0));
  BLR_def_function_return(func, parm);

  func = BLR_def_function(srna, "remove", "rna_Camera_background_images_remove");
  BLR_def_function_ui_description(func, "Remove background image");
  BLR_def_function_flag(func, FUNC_USE_REPORTS);
  parm = BLR_def_pointer(
      func, "image", "CameraBackgroundImage", "", "Image displayed as viewport background");
  BLR_def_parameter_flags(parm, PROP_NEVER_NULL, PARM_REQUIRED | PARM_RNAPTR);
  BLR_def_parameter_clear_flags(parm, PROP_THICK_WRAP, ParameterFlag(0));

  func = BLR_def_function(srna, "clear", "rna_Camera_background_images_clear");
  BLR_def_function_ui_description(func, "Remove all background images");
}

static void rna_def_camera_stereo_data(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem convergence_mode_items[] = {
      {CAM_S3D_OFFAXIS, "OFFAXIS", 0, "Off-Axis", "Off-axis frustums converging in a plane"},
      {CAM_S3D_PARALLEL, "PARALLEL", 0, "Parallel", "Parallel cameras with no convergence"},
      {CAM_S3D_TOE,
       "TOE",
       0,
       "Toe-in",
       "Rotated cameras, looking at the same point at the convergence distance"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem pivot_items[] = {
      {CAM_S3D_PIVOT_LEFT, "LEFT", 0, "Left", ""},
      {CAM_S3D_PIVOT_RIGHT, "RIGHT", 0, "Right", ""},
      {CAM_S3D_PIVOT_CENTER, "CENTER", 0, "Center", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "CameraStereoData", nullptr);
  BLR_def_struct_sdna(srna, "CameraStereoSettings");
  BLR_def_struct_nested(brna, srna, "Camera");
  BLR_def_struct_ui_text(srna, "Stereo", "Stereoscopy settings for a Camera data-block");

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "convergence_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, convergence_mode_items);
  BLR_def_property_ui_text(prop, "Mode", "");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "pivot", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, pivot_items);
  BLR_def_property_ui_text(prop, "Pivot", "");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "interocular_distance", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, 1e4f, 1, 3);
  BLR_def_property_ui_text(
      prop,
      "Interocular Distance",
      "Set the distance between the eyes - the stereo plane distance / 30 should be fine");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "convergence_distance", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_range(prop, 0.00001f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.00001f, 15.0f, 1, 3);
  BLR_def_property_ui_text(prop,
                           "Convergence Plane Distance",
                           "The converge point for the stereo cameras "
                           "(often the distance between a projector and the projection screen)");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "use_spherical_stereo", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_S3D_SPHERICAL);
  BLR_def_property_ui_text(prop,
                           "Spherical Stereo",
                           "Render every pixel rotating the camera around the "
                           "middle of the interocular distance");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "use_pole_merge", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_S3D_POLE_MERGE);
  BLR_def_property_ui_text(
      prop, "Use Pole Merge", "Fade interocular distance to 0 after the given cutoff angle");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "pole_merge_angle_from", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_range(prop, 0.0f, M_PI_2);
  BLR_def_property_ui_text(
      prop, "Pole Merge Start Angle", "Angle at which interocular distance starts to fade to 0");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "pole_merge_angle_to", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_range(prop, 0.0f, M_PI_2);
  BLR_def_property_ui_text(
      prop, "Pole Merge End Angle", "Angle at which interocular distance is 0");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  BLR_define_lib_overridable(false);
}

static void rna_def_camera_dof_settings_data(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "CameraDOFSettings", nullptr);
  BLR_def_struct_sdna(srna, "CameraDOFSettings");
  BLR_def_struct_path_func(srna, "rna_CameraDOFSettings_path");
  BLR_def_struct_ui_text(srna, "Depth of Field", "Depth of Field settings");

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "use_dof", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_DOF_ENABLED);
  BLR_def_property_ui_text(prop, "Depth of Field", "Use Depth of Field");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_dof_update");

  prop = BLR_def_property(srna, "focus_object", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "Object");
  BLR_def_property_pointer_sdna(prop, nullptr, "focus_object");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_override_flag(prop, PROPOVERRIDE_OVERRIDABLE_LIBRARY);
  BLR_def_property_ui_text(
      prop, "Focus Object", "Use this object to define the depth of field focal point");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_dependency_update");

  prop = BLR_def_property(srna, "focus_subtarget", PROP_STRING, PROP_NONE);
  BLR_def_property_string_sdna(prop, nullptr, "focus_subtarget");
  BLR_def_property_ui_text(
      prop, "Focus Bone", "Use this armature bone to define the depth of field focal point");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_dependency_update");

  prop = BLR_def_property(srna, "focus_distance", PROP_FLOAT, PROP_DISTANCE);
  // BLR_def_property_pointer_sdna(prop, nullptr, "focus_distance");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.0f, 5000.0f, 1, 4);
  BLR_def_property_ui_text(
      prop, "Focus Distance", "Distance to the focus point for depth of field");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_dof_update");

  prop = BLR_def_property(srna, "aperture_fstop", PROP_FLOAT, PROP_NONE);
  BLR_def_property_ui_text(
      prop,
      "F-Stop",
      "F-Stop ratio (lower numbers give more defocus, higher numbers give a sharper image)");
  BLR_def_property_range(prop, 0.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.1f, 128.0f, 10, 1);
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_dof_update");

  prop = BLR_def_property(srna, "aperture_blades", PROP_INT, PROP_NONE);
  BLR_def_property_ui_text(
      prop, "Blades", "Number of blades in aperture for polygonal bokeh (at least 3)");
  BLR_def_property_range(prop, 0, 16);
  BLR_def_property_int_funcs(prop, nullptr, "rna_CameraDOFSettings_aperture_blades_set", nullptr);
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_dof_update");

  prop = BLR_def_property(srna, "aperture_rotation", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_ui_text(prop, "Rotation", "Rotation of blades in aperture");
  BLR_def_property_range(prop, -M_PI, M_PI);
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_dof_update");

  prop = BLR_def_property(srna, "aperture_ratio", PROP_FLOAT, PROP_NONE);
  BLR_def_property_ui_text(prop, "Ratio", "Distortion to simulate anamorphic lens bokeh");
  BLR_def_property_range(prop, 0.01f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.01f, 2.0f, 0.1, 3);
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_dof_update");

  BLR_define_lib_overridable(false);
}

void BLR_def_camera(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  static const EnumPropertyItem prop_type_items[] = {
      {CAM_PERSP, "PERSP", 0, "Perspective", ""},
      {CAM_ORTHO, "ORTHO", 0, "Orthographic", ""},
      {CAM_PANO, "PANO", 0, "Panoramic", ""},
      {CAM_CUSTOM, "CUSTOM", 0, "Custom", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };
  static const EnumPropertyItem prop_lens_unit_items[] = {
      {0, "MILLIMETERS", 0, "Millimeters", "Specify focal length of the lens in millimeters"},
      {CAM_ANGLETOGGLE,
       "FOV",
       0,
       "Field of View",
       "Specify the lens as the field of view's angle"},
      {0, nullptr, 0, nullptr, nullptr},
  };
  static const EnumPropertyItem sensor_fit_items[] = {
      {CAMERA_SENSOR_FIT_AUTO,
       "AUTO",
       0,
       "Auto",
       "Fit to the sensor width or height depending on image resolution"},
      {CAMERA_SENSOR_FIT_HOR, "HORIZONTAL", 0, "Horizontal", "Fit to the sensor width"},
      {CAMERA_SENSOR_FIT_VERT, "VERTICAL", 0, "Vertical", "Fit to the sensor height"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem panorama_type_items[] = {
      {CAM_PANORAMA_EQUIRECTANGULAR,
       "EQUIRECTANGULAR",
       0,
       "Equirectangular",
       "Spherical camera for environment maps, also known as Lat Long panorama"},
      {CAM_PANORAMA_EQUIANGULAR_CUBEMAP_FACE,
       "EQUIANGULAR_CUBEMAP_FACE",
       0,
       "Equiangular Cubemap Face",
       "Single face of an equiangular cubemap"},
      {CAM_PANORAMA_MIRRORBALL,
       "MIRRORBALL",
       0,
       "Mirror Ball",
       "Mirror ball mapping for environment maps"},
      {CAM_PANORAMA_FISHEYE_EQUIDISTANT,
       "FISHEYE_EQUIDISTANT",
       0,
       "Fisheye Equidistant",
       "Ideal for fulldomes, ignore the sensor dimensions"},
      {CAM_PANORAMA_FISHEYE_EQUISOLID,
       "FISHEYE_EQUISOLID",
       0,
       "Fisheye Equisolid",
       "Similar to most fisheye modern lens, takes sensor dimensions into consideration"},
      {CAM_PANORAMA_FISHEYE_LENS_POLYNOMIAL,
       "FISHEYE_LENS_POLYNOMIAL",
       0,
       "Fisheye Lens Polynomial",
       "Defines the lens projection as polynomial to allow real world camera lenses to be "
       "mimicked"},
      {CAM_PANORAMA_CENTRAL_CYLINDRICAL,
       "CENTRAL_CYLINDRICAL",
       0,
       "Central Cylindrical",
       "Projection onto a virtual cylinder from its center, similar as a rotating panoramic "
       "camera"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  static const EnumPropertyItem custom_mode_items[] = {
      {CAM_CUSTOM_SHADER_INTERNAL, "INTERNAL", 0, "Internal", "Use internal text data-block"},
      {CAM_CUSTOM_SHADER_EXTERNAL, "EXTERNAL", 0, "External", "Use external file"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "Camera", "ID");
  BLR_def_struct_ui_text(srna, "Camera", "Camera data-block for storing camera settings");
  BLR_def_struct_ui_icon(srna, ICON_CAMERA_DATA);

  BLR_define_lib_overridable(true);

  /* Enums */
  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, prop_type_items);
  BLR_def_property_ui_text(prop, "Type", "Camera types");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "sensor_fit", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "sensor_fit");
  BLR_def_property_enum_items(prop, sensor_fit_items);
  BLR_def_property_ui_text(
      prop, "Sensor Fit", "Method to fit image and field of view angle inside the sensor");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  /* Number values */

  prop = BLR_def_property(srna, "passepartout_alpha", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_float_sdna(prop, nullptr, "passepartalpha");
  BLR_def_property_ui_text(
      prop, "Passepartout Alpha", "Opacity (alpha) of the darkened overlay in Camera view");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "angle_x", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_range(prop, DEG2RAD(0.367), DEG2RAD(172.847));
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Horizontal FOV", "Camera lens horizontal field of view");
  BLR_def_property_float_funcs(prop, "rna_Camera_angle_x_get", "rna_Camera_angle_x_set", nullptr);
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "angle_y", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_range(prop, DEG2RAD(0.367), DEG2RAD(172.847));
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Vertical FOV", "Camera lens vertical field of view");
  BLR_def_property_float_funcs(prop, "rna_Camera_angle_y_get", "rna_Camera_angle_y_set", nullptr);
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "angle", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_range(prop, DEG2RAD(0.367), DEG2RAD(172.847));
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Field of View", "Camera lens field of view");
  BLR_def_property_float_funcs(prop, "rna_Camera_angle_get", "rna_Camera_angle_set", nullptr);
  BLR_def_property_float_default(prop, 0.6911504f);
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "clip_start", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_range(prop, 1e-6f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.001f, FLT_MAX, 10, 3);
  BLR_def_property_ui_text(prop, "Clip Start", "Camera near clipping distance");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "clip_end", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_range(prop, 1e-6f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.001f, FLT_MAX, 10, 3);
  BLR_def_property_ui_text(prop, "Clip End", "Camera far clipping distance");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "lens", PROP_FLOAT, PROP_DISTANCE_CAMERA);
  BLR_def_property_float_sdna(prop, nullptr, "lens");
  BLR_def_property_range(prop, 1.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 1.0f, 5000.0f, 100, 4);
  BLR_def_property_ui_text(
      prop, "Focal Length", "Perspective Camera focal length value in millimeters");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "sensor_width", PROP_FLOAT, PROP_DISTANCE_CAMERA);
  BLR_def_property_float_sdna(prop, nullptr, "sensor_x");
  BLR_def_property_range(prop, 1.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 1.0f, 100.0f, 100, 4);
  BLR_def_property_ui_text(
      prop, "Sensor Width", "Horizontal size of the image sensor area in millimeters");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "sensor_height", PROP_FLOAT, PROP_DISTANCE_CAMERA);
  BLR_def_property_float_sdna(prop, nullptr, "sensor_y");
  BLR_def_property_range(prop, 1.0f, FLT_MAX);
  BLR_def_property_ui_range(prop, 1.0f, 100.0f, 100, 4);
  BLR_def_property_ui_text(
      prop, "Sensor Height", "Vertical size of the image sensor area in millimeters");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "ortho_scale", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "ortho_scale");
  BLR_def_property_range(prop, FLT_MIN, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.001f, 10000.0f, 10, 3);
  BLR_def_property_ui_text(
      prop, "Orthographic Scale", "Orthographic Camera scale (similar to zoom)");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "display_size", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_float_sdna(prop, nullptr, "drawsize");
  BLR_def_property_range(prop, 0.01f, 1000.0f);
  BLR_def_property_ui_range(prop, 0.01, 100, 1, 2);
  BLR_def_property_ui_text(
      prop, "Display Size", "Apparent size of the Camera object in the 3D View");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "shift_x", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "shiftx");
  BLR_def_property_ui_range(prop, -2.0, 2.0, 1, 3);
  BLR_def_property_ui_text(prop, "Shift X", "Camera horizontal shift");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "shift_y", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "shifty");
  BLR_def_property_ui_range(prop, -2.0, 2.0, 1, 3);
  BLR_def_property_ui_text(prop, "Shift Y", "Camera vertical shift");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  /* Stereo Settings */
  prop = BLR_def_property(srna, "stereo", PROP_POINTER, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NEVER_NULL);
  BLR_def_property_pointer_sdna(prop, nullptr, "stereo");
  BLR_def_property_struct_type(prop, "CameraStereoData");
  BLR_def_property_ui_text(prop, "Stereo", "");

  /* flag */
  prop = BLR_def_property(srna, "show_limits", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_SHOWLIMITS);
  BLR_def_property_ui_text(
      prop, "Show Limits", "Display the clipping range and focus point on the camera");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "show_mist", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_SHOWMIST);
  BLR_def_property_ui_text(
      prop, "Show Mist", "Display a line from the Camera to indicate the mist area");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "show_passepartout", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_SHOWPASSEPARTOUT);
  BLR_def_property_ui_text(
      prop, "Show Passepartout", "Show a darkened overlay outside the image area in Camera view");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_safe_areas", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_SHOW_SAFE_MARGINS);
  BLR_def_property_ui_text(
      prop, "Show Safe Areas", "Show TV title safe and action safe areas in Camera view");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_safe_center", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_SHOW_SAFE_CENTER);
  BLR_def_property_ui_text(prop,
                           "Show Center-Cut Safe Areas",
                           "Show safe areas to fit content in a different aspect ratio");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_name", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_SHOWNAME);
  BLR_def_property_ui_text(prop, "Show Name", "Show the active Camera's name in Camera view");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_sensor", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_SHOWSENSOR);
  BLR_def_property_ui_text(
      prop, "Show Sensor Size", "Show sensor size (film gate) in Camera view");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_background_images", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", CAM_SHOW_BG_IMAGE);
  BLR_def_property_ui_text(
      prop, "Display Background Images", "Display reference images behind objects in the 3D View");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "lens_unit", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_bitflag_sdna(prop, nullptr, "flag");
  BLR_def_property_enum_items(prop, prop_lens_unit_items);
  BLR_def_property_ui_text(prop, "Lens Unit", "Unit to edit lens in for the user interface");

  /* Composition Guides */
  prop = BLR_def_property(srna, "composition_guide_color", PROP_FLOAT, PROP_COLOR);
  BLR_def_property_ui_text(
      prop, "Composition Guide Color", "Color and alpha for compositional guide overlays");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_composition_center", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "composition_guide_flags", COMPOSITION_GUIDES_CENTER);
  BLR_def_property_ui_text(
      prop, "Center", "Display center composition guide inside the camera view");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_composition_center_diagonal", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "composition_guide_flags", COMPOSITION_GUIDES_CENTER_DIAG);
  BLR_def_property_ui_text(
      prop, "Center Diagonal", "Display diagonal center composition guide inside the camera view");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_composition_thirds", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "composition_guide_flags", COMPOSITION_GUIDES_THIRDS);
  BLR_def_property_ui_text(
      prop, "Thirds", "Display rule of thirds composition guide inside the camera view");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_composition_golden", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "composition_guide_flags", COMPOSITION_GUIDES_GOLDEN);
  BLR_def_property_ui_text(
      prop, "Golden Ratio", "Display golden ratio composition guide inside the camera view");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_composition_golden_tria_a", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "composition_guide_flags", COMPOSITION_GUIDES_GOLDEN_TRI_A);
  BLR_def_property_ui_text(prop,
                           "Golden Triangle A",
                           "Display golden triangle A composition guide inside the camera view");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_composition_golden_tria_b", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "composition_guide_flags", COMPOSITION_GUIDES_GOLDEN_TRI_B);
  BLR_def_property_ui_text(prop,
                           "Golden Triangle B",
                           "Display golden triangle B composition guide inside the camera view");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_composition_harmony_tri_a", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "composition_guide_flags", COMPOSITION_GUIDES_HARMONY_TRI_A);
  BLR_def_property_ui_text(
      prop, "Harmonious Triangle A", "Display harmony A composition guide inside the camera view");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  prop = BLR_def_property(srna, "show_composition_harmony_tri_b", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "composition_guide_flags", COMPOSITION_GUIDES_HARMONY_TRI_B);
  BLR_def_property_ui_text(
      prop, "Harmonious Triangle B", "Display harmony B composition guide inside the camera view");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  /* Panoramic settings. */
  prop = BLR_def_property(srna, "panorama_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, panorama_type_items);
  BLR_def_property_ui_text(prop, "Panorama Type", "Distortion to use for the calculation");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "fisheye_fov", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_range(prop, 0.1745, 10.0 * M_PI);
  BLR_def_property_ui_range(prop, 0.1745, 2.0 * M_PI, 3, 2);
  BLR_def_property_ui_text(prop, "Field of View", "Field of view for the fisheye lens");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "fisheye_lens", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.01, 100.0);
  BLR_def_property_ui_range(prop, 0.01, 15.0, 3, 2);
  BLR_def_property_ui_text(prop, "Fisheye Lens", "Lens focal length (mm)");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "latitude_min", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_range(prop, -0.5 * M_PI, 0.5 * M_PI);
  BLR_def_property_ui_range(prop, -0.5 * M_PI, 0.5 * M_PI, 3, 2);
  BLR_def_property_ui_text(
      prop, "Min Latitude", "Minimum latitude (vertical angle) for the equirectangular lens");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "latitude_max", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_range(prop, -0.5 * M_PI, 0.5 * M_PI);
  BLR_def_property_ui_range(prop, -0.5 * M_PI, 0.5 * M_PI, 3, 2);
  BLR_def_property_ui_text(
      prop, "Max Latitude", "Maximum latitude (vertical angle) for the equirectangular lens");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "longitude_min", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_ui_range(prop, -M_PI, M_PI, 3, 2);
  BLR_def_property_ui_text(
      prop, "Min Longitude", "Minimum longitude (horizontal angle) for the equirectangular lens");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "longitude_max", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_ui_range(prop, -M_PI, M_PI, 3, 2);
  BLR_def_property_ui_text(
      prop, "Max Longitude", "Maximum longitude (horizontal angle) for the equirectangular lens");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "fisheye_polynomial_k0", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 0.1, 6);
  BLR_def_property_ui_text(prop, "Fisheye Polynomial K0", "Coefficient K0 of the lens polynomial");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "fisheye_polynomial_k1", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 0.1, 6);
  BLR_def_property_ui_text(prop, "Fisheye Polynomial K1", "Coefficient K1 of the lens polynomial");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "fisheye_polynomial_k2", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 0.1, 6);
  BLR_def_property_ui_text(prop, "Fisheye Polynomial K2", "Coefficient K2 of the lens polynomial");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "fisheye_polynomial_k3", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 0.1, 6);
  BLR_def_property_ui_text(prop, "Fisheye Polynomial K3", "Coefficient K3 of the lens polynomial");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "fisheye_polynomial_k4", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_ui_range(prop, -FLT_MAX, FLT_MAX, 0.1, 6);
  BLR_def_property_ui_text(prop, "Fisheye Polynomial K4", "Coefficient K4 of the lens polynomial");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "central_cylindrical_range_u_min", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_ui_range(prop, -M_PI, M_PI, 3, 2);
  BLR_def_property_ui_text(
      prop, "Min Longitude", "Minimum Longitude value for the central cylindrical lens");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "central_cylindrical_range_u_max", PROP_FLOAT, PROP_ANGLE);
  BLR_def_property_ui_range(prop, -M_PI, M_PI, 3, 2);
  BLR_def_property_ui_text(
      prop, "Max Longitude", "Maximum Longitude value for the central cylindrical lens");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "central_cylindrical_range_v_min", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_ui_range(prop, -10.0f, 10.0f, 0.1f, 3);
  BLR_def_property_ui_text(
      prop, "Min Height", "Minimum Height value for the central cylindrical lens");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "central_cylindrical_range_v_max", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_ui_range(prop, -10.0f, 10.0f, 0.1f, 3);
  BLR_def_property_ui_text(
      prop, "Max Height", "Maximum Height value for the central cylindrical lens");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "central_cylindrical_radius", PROP_FLOAT, PROP_DISTANCE);
  BLR_def_property_range(prop, 0.00001f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.00001f, 10.0f, 0.1f, 3);
  BLR_def_property_ui_text(prop, "Cylinder Radius", "Radius of the virtual cylinder");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  /* Custom camera. */
  prop = BLR_def_property(srna, "custom_filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_ui_text(
      prop, "Custom File Path", "Path to the shader defining the custom camera");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_custom_update");

  prop = BLR_def_property(srna, "custom_shader", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "Text");
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_ID_REFCOUNT);
  BLR_def_property_ui_text(prop, "Custom Shader", "Shader defining the custom camera");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_custom_update");

  prop = BLR_def_property(srna, "custom_mode", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_funcs(prop, nullptr, "rna_Camera_custom_mode_set", nullptr);
  BLR_def_property_enum_items(prop, custom_mode_items);
  BLR_def_property_ui_text(prop, "Custom shader source", "");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "custom_bytecode", PROP_STRING, PROP_NONE);
  BLR_def_property_string_funcs(prop,
                                "rna_Camera_custom_bytecode_get",
                                "rna_Camera_custom_bytecode_length",
                                "rna_Camera_custom_bytecode_set");
  BLR_def_property_ui_text(prop, "Custom Bytecode", "Compiled bytecode of the custom shader");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  prop = BLR_def_property(srna, "custom_bytecode_hash", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(
      prop,
      "Custom Bytecode Hash",
      "Hash of the compiled bytecode of the custom shader, for quick equality checking");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, "rna_Camera_update");

  /* pointers */
  prop = BLR_def_property(srna, "dof", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "CameraDOFSettings");
  BLR_def_property_ui_text(prop, "Depth Of Field", "");
  BLR_def_property_update(prop, NC_OBJECT | ND_DRAW, nullptr);

  prop = BLR_def_property(srna, "background_images", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_collection_sdna(prop, nullptr, "bg_images", nullptr);
  BLR_def_property_struct_type(prop, "CameraBackgroundImage");
  BLR_def_property_ui_text(prop, "Background Images", "List of background images");
  BLR_def_property_override_flag(prop, PROPOVERRIDE_LIBRARY_INSERTION | PROPOVERRIDE_NO_PROP_NAME);
  BLR_def_property_override_funcs(
      prop, nullptr, nullptr, "rna_Camera_background_images_override_apply");
  BLR_def_property_update(prop, NC_CAMERA | ND_DRAW_RENDER_VIEWPORT, nullptr);

  BLR_define_lib_overridable(false);

  rna_def_animdata_common(srna);

  rna_def_camera_background_image(brna);
  rna_def_camera_background_images(brna, prop);

  /* Nested Data. */
  BLR_define_animate_sdna(true);

  /* *** Animated *** */
  rna_def_camera_stereo_data(brna);
  rna_def_camera_dof_settings_data(brna);

  /* Camera API */
  BLR_api_camera(srna);
}

}  // namespace blinder

#endif
