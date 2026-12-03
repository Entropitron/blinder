/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cstdlib>

#include "BLD_movieclip_types.h"
#include "BLD_scene_types.h"

#include "BLR_define.hh"

#include "rna_internal.hh"

#include "BLK_movieclip.hh"

#include "WM_types.hh"

#include "MOV_enums.hh"
#include "MOV_read.hh"

#ifdef BLR_RUNTIME

#  include "DEG_depsgraph.hh"

#  include "ED_clip.hh"

#  include "BLD_screen_types.h"
#  include "BLD_space_types.h"

#  include "BLK_scene.hh"

#  ifdef WITH_SEQUENCER
#    include "SEQ_relations.hh"
#  endif

namespace blinder {

static void rna_MovieClip_reload_update(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  MovieClip *clip = id_cast<MovieClip *>(ptr->owner_id);

  DEG_id_tag_update(&clip->id, ID_RECALC_SOURCE);
}

static void rna_MovieClip_size_get(PointerRNA *ptr, int *values)
{
  MovieClip *clip = id_cast<MovieClip *>(ptr->owner_id);

  values[0] = clip->lastsize[0];
  values[1] = clip->lastsize[1];
}

static float rna_MovieClip_fps_get(PointerRNA *ptr)
{
  MovieClip *clip = id_cast<MovieClip *>(ptr->owner_id);
  return BLK_movieclip_get_fps(clip);
}

static void rna_MovieClip_use_proxy_update(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  MovieClip *clip = id_cast<MovieClip *>(ptr->owner_id);
  BLK_movieclip_clear_cache(clip);
#  ifdef WITH_SEQUENCER
  seq::relations_invalidate_movieclip_strips(bmain, clip);
#  else
  (void)bmain;
#  endif
}

static void rna_MovieClipUser_proxy_render_settings_update(Main *bmain,
                                                           Scene * /*scene*/,
                                                           PointerRNA *ptr)
{
#  ifndef WITH_SEQUENCER
  (void)bmain;
#  endif
  ID *id = ptr->owner_id;
  MovieClipUser *user = static_cast<MovieClipUser *>(ptr->data);

  /* when changing render settings of space clip user
   * clear cache for clip, so all the memory is available
   * for new render settings
   */
  if (GS(id->name) == ID_SCR) {
    bScreen *screen = id_cast<bScreen *>(id);
    ScrArea *area;
    SpaceLink *sl;

    for (area = screen->areabase.first(); area; area = area->next) {
      for (sl = area->spacedata.first(); sl; sl = sl->next) {
        if (sl->spacetype == SPACE_CLIP) {
          SpaceClip *sc = reinterpret_cast<SpaceClip *>(sl);

          if (&sc->user == user) {
            MovieClip *clip = ED_space_clip_get_clip(sc);

            if (clip && (clip->flag & MCLIP_USE_PROXY)) {
              BLK_movieclip_clear_cache(clip);
#  ifdef WITH_SEQUENCER
              seq::relations_invalidate_movieclip_strips(bmain, clip);
#  endif
            }

            break;
          }
        }
      }
    }
  }
}

static PointerRNA rna_MovieClip_metadata_get(MovieClip *clip)
{
  if (clip == nullptr || clip->anim == nullptr) {
    return {};
  }

  IDProperty *metadata = MOV_load_metadata(clip->anim);
  if (metadata == nullptr) {
    return {};
  }

  PointerRNA ptr = BLR_pointer_create_discrete(nullptr, BLR_IDPropertyWrapPtr, metadata);
  return ptr;
}

static std::optional<std::string> rna_MovieClipUser_path(const PointerRNA *ptr)
{
  if (ptr->owner_id) {
    // MovieClipUser *mc_user = ptr->data;

    switch (GS(ptr->owner_id->name)) {
      case ID_CA:
        return rna_CameraBackgroundImage_image_or_movieclip_user_path(ptr);
      default:
        break;
    }
  }

  return "";
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_movieclip_proxy(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "MovieClipProxy", nullptr);
  BLR_def_struct_ui_text(srna, "Movie Clip Proxy", "Proxy parameters for a movie clip");
  BLR_def_struct_sdna(srna, "MovieClipProxy");

  /* build proxy sized */
  prop = BLR_def_property(srna, "build_25", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "build_size_flag", MCLIP_PROXY_SIZE_25);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "25%", "Build proxy resolution 25% of the original footage dimension");

  prop = BLR_def_property(srna, "build_50", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "build_size_flag", MCLIP_PROXY_SIZE_50);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "50%", "Build proxy resolution 50% of the original footage dimension");

  prop = BLR_def_property(srna, "build_75", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "build_size_flag", MCLIP_PROXY_SIZE_75);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "75%", "Build proxy resolution 75% of the original footage dimension");

  prop = BLR_def_property(srna, "build_100", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "build_size_flag", MCLIP_PROXY_SIZE_100);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "100%", "Build proxy resolution 100% of the original footage dimension");

  prop = BLR_def_property(srna, "build_undistorted_25", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "build_size_flag", MCLIP_PROXY_UNDISTORTED_SIZE_25);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "25%", "Build proxy resolution 25% of the original undistorted footage dimension");

  prop = BLR_def_property(srna, "build_undistorted_50", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "build_size_flag", MCLIP_PROXY_UNDISTORTED_SIZE_50);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "50%", "Build proxy resolution 50% of the original undistorted footage dimension");

  prop = BLR_def_property(srna, "build_undistorted_75", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "build_size_flag", MCLIP_PROXY_UNDISTORTED_SIZE_75);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "75%", "Build proxy resolution 75% of the original undistorted footage dimension");

  prop = BLR_def_property(srna, "build_undistorted_100", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(
      prop, nullptr, "build_size_flag", MCLIP_PROXY_UNDISTORTED_SIZE_100);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "100%", "Build proxy resolution 100% of the original undistorted footage dimension");

  /* quality of proxied image */
  prop = BLR_def_property(srna, "quality", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_sdna(prop, nullptr, "quality");
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Quality", "JPEG quality of proxy images");
  BLR_def_property_ui_range(prop, 1, 100, 1, -1);

  /* directory */
  prop = BLR_def_property(srna, "directory", PROP_STRING, PROP_DIRPATH);
  BLR_def_property_string_sdna(prop, nullptr, "dir");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Directory", "Location to store the proxy files");
  BLR_def_property_update(prop, NC_MOVIECLIP | ND_DISPLAY, "rna_MovieClip_reload_update");
}

static void rna_def_movieclipUser(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  static const EnumPropertyItem clip_render_size_items[] = {
      {MCLIP_PROXY_RENDER_SIZE_25, "PROXY_25", 0, "25%", ""},
      {MCLIP_PROXY_RENDER_SIZE_50, "PROXY_50", 0, "50%", ""},
      {MCLIP_PROXY_RENDER_SIZE_75, "PROXY_75", 0, "75%", ""},
      {MCLIP_PROXY_RENDER_SIZE_100, "PROXY_100", 0, "100%", ""},
      {MCLIP_PROXY_RENDER_SIZE_FULL, "FULL", 0, "None, full render", ""},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "MovieClipUser", nullptr);
  BLR_def_struct_ui_text(
      srna,
      "Movie Clip User",
      "Parameters defining how a MovieClip data-block is used by another data-block");
  BLR_def_struct_path_func(srna, "rna_MovieClipUser_path");

  BLR_define_lib_overridable(true);

  prop = BLR_def_property(srna, "frame_current", PROP_INT, PROP_TIME);
  BLR_def_property_int_sdna(prop, nullptr, "framenr");
  BLR_def_property_range(prop, MINAFRAME, MAXFRAME);
  BLR_def_property_ui_text(
      prop, "Current Frame", "Current frame number in movie or image sequence");

  /* render size */
  prop = BLR_def_property(srna, "proxy_render_size", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_sdna(prop, nullptr, "render_size");
  BLR_def_property_enum_items(prop, clip_render_size_items);
  BLR_def_property_ui_text(prop,
                           "Proxy Render Size",
                           "Display preview using full resolution or different proxy resolutions");
  BLR_def_property_update(
      prop, NC_MOVIECLIP | ND_DISPLAY, "rna_MovieClipUser_proxy_render_settings_update");

  /* render undistorted */
  prop = BLR_def_property(srna, "use_render_undistorted", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "render_flag", MCLIP_PROXY_RENDER_UNDISTORT);
  BLR_def_property_ui_text(prop, "Render Undistorted", "Render preview using undistorted proxy");
  BLR_def_property_update(
      prop, NC_MOVIECLIP | ND_DISPLAY, "rna_MovieClipUser_proxy_render_settings_update");

  BLR_define_lib_overridable(false);
}

static void rna_def_movieClipScopes(BlenderRNA *brna)
{
  StructRNA *srna;

  srna = BLR_def_struct(brna, "MovieClipScopes", nullptr);
  BLR_def_struct_ui_text(srna, "MovieClipScopes", "Scopes for statistical view of a movie clip");
}

static void rna_def_movieclip(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;
  FunctionRNA *func;
  PropertyRNA *parm;

  static const EnumPropertyItem clip_source_items[] = {
      {MCLIP_SRC_SEQUENCE, "SEQUENCE", 0, "Image Sequence", "Multiple image files, as a sequence"},
      {MCLIP_SRC_MOVIE, "MOVIE", 0, "Movie File", "Movie file"},
      {0, nullptr, 0, nullptr, nullptr},
  };

  srna = BLR_def_struct(brna, "MovieClip", "ID");
  BLR_def_struct_ui_text(
      srna, "MovieClip", "MovieClip data-block referencing an external movie file");
  BLR_def_struct_ui_icon(srna, ICON_SEQUENCE);

  prop = BLR_def_property(srna, "filepath", PROP_STRING, PROP_FILEPATH);
  BLR_def_property_string_sdna(prop, nullptr, "filepath");
  BLR_def_property_ui_text(prop, "File Path", "Filename of the movie or sequence file");
  BLR_def_property_flag(prop, PROP_PATH_SUPPORTS_BLEND_RELATIVE);
  BLR_def_property_update(prop, NC_MOVIECLIP | ND_DISPLAY, "rna_MovieClip_reload_update");

  prop = BLR_def_property(srna, "tracking", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "MovieTracking");

  prop = BLR_def_property(srna, "proxy", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "MovieClipProxy");

  /* use proxy */
  prop = BLR_def_property(srna, "use_proxy", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", MCLIP_USE_PROXY);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(prop, "Use Proxy", "Use a preview proxy for this clip");
  BLR_def_property_update(prop, NC_MOVIECLIP | ND_DISPLAY, "rna_MovieClip_use_proxy_update");

  prop = BLR_def_int_vector(srna,
                            "size",
                            2,
                            nullptr,
                            0,
                            0,
                            "Size",
                            "Width and height in pixels, zero when image data cannot be loaded",
                            0,
                            0);
  BLR_def_property_int_funcs(prop, "rna_MovieClip_size_get", nullptr, nullptr);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  prop = BLR_def_property(srna, "display_aspect", PROP_FLOAT, PROP_XYZ);
  BLR_def_property_float_sdna(prop, nullptr, "aspx");
  BLR_def_property_array(prop, 2);
  BLR_def_property_range(prop, 0.1f, FLT_MAX);
  BLR_def_property_ui_range(prop, 0.1f, 5000.0f, 1, 2);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop, "Display Aspect", "Display Aspect for this clip, does not affect rendering");
  BLR_def_property_update(prop, NC_MOVIECLIP | ND_DISPLAY, nullptr);

  /* source */
  prop = BLR_def_property(srna, "source", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, clip_source_items);
  BLR_def_property_ui_text(prop, "Source", "Where the clip comes from");
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);

  /* custom proxy directory */
  prop = BLR_def_property(srna, "use_proxy_custom_directory", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", MCLIP_USE_PROXY_CUSTOM_DIR);
  BLR_def_property_clear_flag(prop, PROP_ANIMATABLE);
  BLR_def_property_ui_text(
      prop,
      "Proxy Custom Directory",
      "Create proxy images in a custom directory (default is movie location)");
  BLR_def_property_update(prop, NC_MOVIECLIP | ND_DISPLAY, "rna_MovieClip_reload_update");

  /* annotations */
  prop = BLR_def_property(srna, "annotation", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "gpd");
  BLR_def_property_struct_type(prop, "Annotation");
  BLR_def_property_pointer_funcs(
      prop, nullptr, nullptr, nullptr, "rna_GPencil_datablocks_annotations_poll");
  BLR_def_property_flag(prop, PROP_EDITABLE | PROP_ID_REFCOUNT);
  BLR_def_property_ui_text(prop, "Annotation", "Annotation data for this movie clip");
  BLR_def_property_update(prop, NC_MOVIECLIP | ND_DISPLAY, nullptr);

  /* start_frame */
  prop = BLR_def_property(srna, "frame_start", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "start_frame");
  BLR_def_property_ui_text(prop,
                           "Start Frame",
                           "Global scene frame number at which this movie starts playing "
                           "(affects all data associated with a clip)");
  BLR_def_property_update(prop, NC_MOVIECLIP | ND_DISPLAY, nullptr);

  /* frame_offset */
  prop = BLR_def_property(srna, "frame_offset", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "frame_offset");
  BLR_def_property_ui_text(
      prop,
      "Frame Offset",
      "Offset of footage first frame relative to its file name "
      "(affects only how footage is loading, does not change data associated with a clip)");
  BLR_def_property_update(prop, NC_MOVIECLIP | ND_DISPLAY, nullptr);

  /* length */
  prop = BLR_def_property(srna, "frame_duration", PROP_INT, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_int_sdna(prop, nullptr, "len");
  BLR_def_property_ui_text(prop, "Duration", "Detected duration of movie clip in frames");

  /* FPS */
  prop = BLR_def_property(srna, "fps", PROP_FLOAT, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_float_funcs(prop, "rna_MovieClip_fps_get", nullptr, nullptr);
  BLR_def_property_ui_text(
      prop, "Frame Rate", "Detected frame rate of the movie clip in frames per second");

  /* color management */
  prop = BLR_def_property(srna, "colorspace_settings", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "colorspace_settings");
  BLR_def_property_struct_type(prop, "ColorManagedInputColorspaceSettings");
  BLR_def_property_ui_text(prop, "Color Space Settings", "Input color space settings");

  /* metadata */
  func = BLR_def_function(srna, "metadata", "rna_MovieClip_metadata_get");
  BLR_def_function_ui_description(func, "Retrieve metadata of the movie file");
  /* return type */
  parm = BLR_def_pointer(
      func, "metadata", "IDPropertyWrapPtr", "", "Dict-like object containing the metadata");
  BLR_def_parameter_flags(parm, PropertyFlag(0), PARM_RNAPTR);
  BLR_def_function_return(func, parm);

  rna_def_animdata_common(srna);
}

void BLR_def_movieclip(BlenderRNA *brna)
{
  rna_def_movieclip(brna);
  rna_def_movieclip_proxy(brna);
  rna_def_movieclipUser(brna);
  rna_def_movieClipScopes(brna);
}

}  // namespace blinder

#endif
