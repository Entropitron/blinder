/* SPDX-FileCopyrightText: 2008 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edscr
 */

#include <cmath>
#include <cstring>
#include <fmt/format.h>
#include <optional>

#include "BLD_space_types.h"
#include "MEM_guardedalloc.h"

#include "BLD_build_config.hh"
#include "BLD_listbase.hh"
#include "BLD_math_rotation_c.hh"
#include "BLD_math_vector_c.hh"
#include "BLD_time.hh"
#include "BLD_utildefines.hh"

#include "BLDT_translation.hh"

#include "BLD_anim_types.h"
#include "BLD_armature_types.h"
#include "BLD_camera_types.h"
#include "BLD_curve_types.h"
#include "BLD_grease_pencil_types.h"
#include "BLD_lattice_types.h"
#include "BLD_mesh_types.h"
#include "BLD_meta_types.h"
#include "BLD_node_types.h"
#include "BLD_object_types.h"
#include "BLD_scene_types.h"
#include "BLD_userdef_types.h"
#include "BLD_workspace_types.h"

#include "BLK_callbacks.hh"
#include "BLK_context.hh"
#include "BLK_editmesh.hh"
#include "BLK_fcurve.hh"
#include "BLK_global.hh"
#include "BLK_icons.hh"
#include "BLK_layer.hh"
#include "BLK_lib_id.hh"
#include "BLK_library.hh"
#include "BLK_main.hh"
#include "BLK_mask.hh"
#include "BLK_object.hh"
#include "BLK_report.hh"
#include "BLK_scene.hh"
#include "BLK_scene_context.hh"
#include "BLK_screen.hh"
#include "BLK_sound.hh"
#include "BLK_workspace.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "DEG_depsgraph.hh"
#include "DEG_depsgraph_query.hh"

#include "ED_anim_api.hh"
#include "ED_armature.hh"
#include "ED_buttons.hh"
#include "ED_fileselect.hh"
#include "ED_image.hh"
#include "ED_keyframes_keylist.hh"
#include "ED_markers.hh"
#include "ED_mesh.hh"
#include "ED_object.hh"
#include "ED_scene.hh"
#include "ED_screen.hh"
#include "ED_screen_types.hh"
#include "ED_undo.hh"
#include "ED_view3d.hh"

#include "BLR_access.hh"
#include "BLR_define.hh"
#include "BLR_enum_types.hh"
#include "BLR_prototypes.hh"

#include "UI_interface.hh"
#include "UI_interface_layout.hh"
#include "UI_resources.hh"
#include "UI_view2d.hh"

#include "GPU_capabilities.hh"

#include "wm_window.hh"

#include "screen_intern.hh" /* own module include */

namespace blinder {

#define KM_MODAL_CANCEL 1
#define KM_MODAL_APPLY 2
#define KM_MODAL_SNAP_ON 3
#define KM_MODAL_SNAP_OFF 4

static wmOperatorStatus start_playback(bContext *C, int sync, int mode);
static void stop_playback(bContext *C);

/* -------------------------------------------------------------------- */
/** \name Public Poll API
 * \{ */

bool ED_operator_regionactive(bContext *C)
{
  if (CTX_wm_window(C) == nullptr) {
    return false;
  }
  if (CTX_wm_screen(C) == nullptr) {
    return false;
  }
  if (CTX_wm_region(C) == nullptr) {
    return false;
  }
  return true;
}

bool ED_operator_areaactive(bContext *C)
{
  if (CTX_wm_window(C) == nullptr) {
    return false;
  }
  if (CTX_wm_screen(C) == nullptr) {
    return false;
  }
  if (CTX_wm_area(C) == nullptr) {
    return false;
  }
  return true;
}

bool ED_operator_screenactive(bContext *C)
{
  if (CTX_wm_window(C) == nullptr) {
    return false;
  }
  if (CTX_wm_screen(C) == nullptr) {
    return false;
  }
  return true;
}

bool ED_operator_active_screen_and_scene(bContext *C)
{
  if (CTX_wm_window(C) == nullptr) {
    return false;
  }
  if (CTX_wm_screen(C) == nullptr) {
    return false;
  }
  /* In case of sequencer, scene may not be set. */
  if (CTX_wm_space_seq(C) != nullptr) {
    return CTX_data_sequencer_scene(C) != nullptr;
  }
  return true;
}

/* XXX added this to prevent anim state to change during renders */
static bool operator_screenactive_norender(bContext *C)
{
  if (G.is_rendering) {
    return false;
  }
  if (CTX_wm_window(C) == nullptr) {
    return false;
  }
  if (CTX_wm_screen(C) == nullptr) {
    return false;
  }
  return true;
}

bool ED_operator_scene(bContext *C)
{
  Scene *scene = CTX_data_scene(C);
  if (scene) {
    return true;
  }
  return false;
}

bool ED_operator_scene_editable(bContext *C)
{
  Scene *scene = CTX_data_scene(C);
  if (scene == nullptr || !BLK_id_is_editable(CTX_data_main(C), &scene->id)) {
    return false;
  }
  return true;
}

bool ED_operator_objectmode(bContext *C)
{
  Scene *scene = CTX_data_scene(C);
  Object *obact = CTX_data_active_object(C);

  if (scene == nullptr || !ID_IS_EDITABLE(scene)) {
    return false;
  }
  if (CTX_data_edit_object(C)) {
    return false;
  }

  /* add a check for ob->mode too? */
  if (obact && (obact->mode != OB_MODE_OBJECT)) {
    return false;
  }

  return true;
}

bool ED_operator_objectmode_poll_msg(bContext *C)
{
  if (!ED_operator_objectmode(C)) {
    CTX_wm_operator_poll_msg_set(C, "Only supported in object mode");
    return false;
  }

  return true;
}

bool ED_operator_objectmode_with_view3d_poll_msg(bContext *C)
{
  if (!ED_operator_objectmode_poll_msg(C)) {
    return false;
  }
  if (!ED_operator_region_view3d_active(C)) {
    return false;
  }
  return true;
}

static bool ed_spacetype_test(bContext *C, int type)
{
  if (ED_operator_areaactive(C)) {
    SpaceLink *sl = static_cast<SpaceLink *>(CTX_wm_space_data(C));
    return sl && (sl->spacetype == type);
  }
  return false;
}

bool ED_operator_view3d_active(bContext *C)
{
  return ed_spacetype_test(C, SPACE_VIEW3D);
}

bool ED_operator_region_view3d_active(bContext *C)
{
  if (CTX_wm_region_view3d(C)) {
    return true;
  }

  CTX_wm_operator_poll_msg_set(C, "Expected a view3d region");
  return false;
}

bool ED_operator_image_active(bContext *C)
{
  return ed_spacetype_test(C, SPACE_IMAGE);
}

static bool ed_object_hidden(const Object *ob)
{
  /* if hidden but in edit mode, we still display, can happen with animation */
  return ((ob->visibility_flag & OB_HIDE_VIEWPORT) && !(ob->mode & OB_MODE_EDIT));
}

bool ED_operator_object_active_only(bContext *C)
{
  Object *ob = ed::object::context_active_object(C);
  return (ob != nullptr);
}

bool ED_operator_object_active(bContext *C)
{
  Object *ob = ed::object::context_active_object(C);
  return ((ob != nullptr) && !ed_object_hidden(ob));
}

bool ED_operator_object_active_objectmode(bContext *C)
{
  Object *ob = ed::object::context_active_object(C);
  return ((ob != nullptr) && !ed_object_hidden(ob) && (ob->mode == OB_MODE_OBJECT));
}

bool ED_operator_object_active_editable_ex(bContext *C, const Object *ob)
{
  if (ob == nullptr) {
    CTX_wm_operator_poll_msg_set(C, "Context missing active object");
    return false;
  }

  if (!BLK_id_is_editable(CTX_data_main(C), id_cast<ID *>(const_cast<Object *>(ob)))) {
    CTX_wm_operator_poll_msg_set(C, "Cannot edit library linked or non-editable override object");
    return false;
  }

  if (ed_object_hidden(ob)) {
    CTX_wm_operator_poll_msg_set(C, "Cannot edit hidden object");
    return false;
  }

  return true;
}

bool ED_operator_object_active_editable(bContext *C)
{
  Object *ob = ed::object::context_active_object(C);
  return ED_operator_object_active_editable_ex(C, ob);
}

bool ED_operator_object_active_only_from_view_layer(bContext *C)
{
  Main &bmain = *CTX_data_main(C);
  Scene *scene = CTX_data_scene(C);
  ViewLayer *view_layer = CTX_data_view_layer(C);
  BLK_view_layer_synced_ensure(bmain, scene, view_layer);
  Object *obact = BLK_view_layer_active_object_get(view_layer);
  return (obact != nullptr);
}

bool ED_operator_object_active_local_editable_ex(bContext *C, const Object *ob)
{
  return ED_operator_object_active_editable_ex(C, ob) && !ID_IS_OVERRIDE_LIBRARY(ob);
}

bool ED_operator_object_active_local_editable(bContext *C)
{
  Object *ob = ed::object::context_active_object(C);
  return ED_operator_object_active_editable_ex(C, ob) && !ID_IS_OVERRIDE_LIBRARY(ob);
}

bool ED_operator_object_active_editable_mesh(bContext *C)
{
  Object *ob = ed::object::context_active_object(C);
  return ((ob != nullptr) && ID_IS_EDITABLE(ob) && !ed_object_hidden(ob) &&
          (ob->type == OB_MESH) && ID_IS_EDITABLE(ob->data) && !ID_IS_OVERRIDE_LIBRARY(ob->data));
}

bool ED_operator_editable_mesh(bContext *C)
{
  Mesh *mesh = ED_mesh_context(C);
  return (mesh != nullptr) && ID_IS_EDITABLE(mesh) && !ID_IS_OVERRIDE_LIBRARY(mesh);
}

bool ED_operator_editmesh(bContext *C)
{
  Object *obedit = CTX_data_edit_object(C);
  if (obedit && obedit->type == OB_MESH) {
    return nullptr != BLK_editmesh_from_object(obedit);
  }
  return false;
}

bool ED_operator_editmesh_view3d(bContext *C)
{
  return ED_operator_editmesh(C) && ED_operator_view3d_active(C);
}

bool ED_operator_editmesh_region_view3d(bContext *C)
{
  if (ED_operator_editmesh(C) && CTX_wm_region_view3d(C)) {
    return true;
  }

  CTX_wm_operator_poll_msg_set(C, "Expected a view3d region & editmesh");
  return false;
}

bool ED_operator_editarmature(bContext *C)
{
  Object *obedit = CTX_data_edit_object(C);
  if (obedit && obedit->type == OB_ARMATURE) {
    return nullptr != (id_cast<bArmature *>(obedit->data))->edbo;
  }
  return false;
}

/**
 * Check for pose mode (no mixed modes).
 *
 * We want to enable most pose operations in weight paint mode, when it comes to transforming
 * bones, but managing bones layers/groups and their constraints can be left for pose mode only
 * (not weight paint mode).
 */
static bool ed_operator_posemode_exclusive_ex(bContext *C, Object *obact)
{
  if (obact != nullptr && !(obact->mode & OB_MODE_EDIT)) {
    if (obact == BLK_object_pose_armature_get(obact)) {
      return true;
    }
  }

  CTX_wm_operator_poll_msg_set(C, "No object, or not exclusively in pose mode");
  return false;
}

bool ED_operator_posemode_exclusive(bContext *C)
{
  Object *obact = ed::object::context_active_object(C);

  return ed_operator_posemode_exclusive_ex(C, obact);
}

bool ED_operator_object_active_local_editable_posemode_exclusive(bContext *C)
{
  Object *obact = ed::object::context_active_object(C);

  if (!ed_operator_posemode_exclusive_ex(C, obact)) {
    return false;
  }

  if (ID_IS_OVERRIDE_LIBRARY(obact)) {
    CTX_wm_operator_poll_msg_set(C, "Object is a local library override");
    return false;
  }

  return true;
}

bool ED_operator_posemode_context(bContext *C)
{
  Object *obpose = ED_pose_object_from_context(C);

  if (obpose && !(obpose->mode & OB_MODE_EDIT)) {
    if (BLK_object_pose_context_check(obpose)) {
      return true;
    }
  }

  return false;
}

bool ED_operator_posemode(bContext *C)
{
  Object *obact = CTX_data_active_object(C);

  if (obact && !(obact->mode & OB_MODE_EDIT)) {
    Object *obpose = BLK_object_pose_armature_get(obact);
    if (obpose != nullptr) {
      if ((obact == obpose) || (obact->mode & OB_MODE_ALL_WEIGHT_PAINT)) {
        return true;
      }
    }
  }

  return false;
}

bool ED_operator_posemode_local(bContext *C)
{
  if (ED_operator_posemode(C)) {
    Main *bmain = CTX_data_main(C);
    Object *ob = BLK_object_pose_armature_get(CTX_data_active_object(C));
    bArmature *arm = id_cast<bArmature *>(ob->data);
    return (BLK_id_is_editable(bmain, &ob->id) && BLK_id_is_editable(bmain, &arm->id));
  }
  return false;
}

bool ED_operator_uvedit(bContext *C)
{
  SpaceImage *sima = CTX_wm_space_image(C);
  Object *obedit = CTX_data_edit_object(C);
  return ED_space_image_show_uvedit(sima, obedit);
}

bool ED_operator_uvedit_space_image(bContext *C)
{
  SpaceImage *sima = CTX_wm_space_image(C);
  Object *obedit = CTX_data_edit_object(C);
  return sima && ED_space_image_show_uvedit(sima, obedit);
}

bool ED_operator_uvmap(bContext *C)
{
  Object *obedit = CTX_data_edit_object(C);
  if (!obedit) {
    return false;
  }
  if (obedit->type != OB_MESH) {
    return false;
  }
  BMEditMesh *em = BLK_editmesh_from_object(obedit);
  if (!em) {
    return false;
  }
  const BMesh *bm = BLK_editmesh_bmesh_get(obedit);
  if (bm->totface == 0) {
    return false;
  }
  return true;
}

bool ED_operator_editsurfcurve(bContext *C)
{
  Object *obedit = CTX_data_edit_object(C);
  if (obedit && ELEM(obedit->type, OB_CURVES_LEGACY, OB_SURF)) {
    return nullptr != (id_cast<Curve *>(obedit->data))->editnurb;
  }
  return false;
}

bool ED_operator_editlattice(bContext *C)
{
  Object *obedit = CTX_data_edit_object(C);
  if (obedit && obedit->type == OB_LATTICE) {
    return nullptr != (id_cast<Lattice *>(obedit->data))->editlatt;
  }
  return false;
}

bool ED_operator_editmball(bContext *C)
{
  Object *obedit = CTX_data_edit_object(C);
  if (obedit && obedit->type == OB_MBALL) {
    return nullptr != (id_cast<MetaBall *>(obedit->data))->editelems;
  }
  return false;
}

bool ED_operator_camera_poll(bContext *C)
{
  Camera *cam = static_cast<Camera *>(CTX_data_pointer_get_type(C, "camera", BLR_Camera).data);
  return (cam != nullptr && ID_IS_EDITABLE(cam));
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Action Zone Operator
 * \{ */

/* operator state vars used:
 * none
 *
 * functions:
 *
 * apply() set action-zone event
 *
 * exit()   free customdata
 *
 * callbacks:
 *
 * exec()   never used
 *
 * invoke() check if in zone
 * add customdata, put mouseco and area in it
 * add modal handler
 *
 * modal()  accept modal events while doing it
 * call apply() with gesture info, active window, nonactive window
 * call exit() and remove handler when LMB confirm
 */

struct sActionzoneData {
  ScrArea *sa1, *sa2;
  AZone *az;
  int x, y;
  eScreenDir gesture_dir;
  int modifier;
};

/* the debug drawing of the click_rect is in area_draw_azone_fullscreen, keep both in sync */
static void fullscreen_click_rcti_init(
    rcti *rect, const short /*x1*/, const short /*y1*/, const short x2, const short y2)
{
  BLD_rcti_init(rect, x2 - U.widget_unit, x2, y2 - U.widget_unit, y2);
}

static bool azone_clipped_rect_calc(const AZone *az, rcti *r_rect_clip)
{
  const ARegion *region = az->region;
  *r_rect_clip = az->rect;
  if (az->type == AZONE_REGION) {
    if (region->overlap && (region->v2d.keeptot != V2D_KEEPTOT_STRICT) &&
        /* Only when this isn't hidden (where it's displayed as an button that expands). */
        region->runtime->visible)
    {
      /* A floating region to be resized, clip by the visible region. */
      switch (az->edge) {
        case AE_TOP_TO_BOTTOMRIGHT:
        case AE_BOTTOM_TO_TOPLEFT: {
          r_rect_clip->xmin = max_ii(
              r_rect_clip->xmin,
              (region->winrct.xmin +
               ui::view2d_view_to_region_x(&region->v2d, region->v2d.tot.xmin)) -
                  UI_REGION_OVERLAP_MARGIN);
          r_rect_clip->xmax = min_ii(
              r_rect_clip->xmax,
              (region->winrct.xmin +
               ui::view2d_view_to_region_x(&region->v2d, region->v2d.tot.xmax)) +
                  UI_REGION_OVERLAP_MARGIN);
          return true;
        }
        case AE_LEFT_TO_TOPRIGHT:
        case AE_RIGHT_TO_TOPLEFT: {
          r_rect_clip->ymin = max_ii(
              r_rect_clip->ymin,
              (region->winrct.ymin +
               ui::view2d_view_to_region_y(&region->v2d, region->v2d.tot.ymin)) -
                  UI_REGION_OVERLAP_MARGIN);
          r_rect_clip->ymax = min_ii(
              r_rect_clip->ymax,
              (region->winrct.ymin +
               ui::view2d_view_to_region_y(&region->v2d, region->v2d.tot.ymax)) +
                  UI_REGION_OVERLAP_MARGIN);
          return true;
        }
      }
    }
  }
  return false;
}

/* Return the azone's calculated rect. */
static void area_actionzone_get_rect(AZone *az, rcti *r_rect)
{
  if (az->type == AZONE_REGION_SCROLL) {
    const bool is_horizontal = az->direction == AZ_SCROLL_HOR;
    const bool is_vertical = az->direction == AZ_SCROLL_VERT;
    const bool is_right = is_vertical && bool(az->region->v2d.scroll & V2D_SCROLL_RIGHT);
    const bool is_left = is_vertical && bool(az->region->v2d.scroll & V2D_SCROLL_LEFT);
    const bool is_top = is_horizontal && bool(az->region->v2d.scroll & V2D_SCROLL_TOP);
    const bool is_bottom = is_horizontal && bool(az->region->v2d.scroll & V2D_SCROLL_BOTTOM);
    /* For scroll azones use the area around the region's scroll-bar location. */
    rcti scroller_vert = is_horizontal ? az->region->v2d.hor : az->region->v2d.vert;
    BLD_rcti_translate(&scroller_vert, az->region->winrct.xmin, az->region->winrct.ymin);

    /* Pull the zone in from edge and match the visible hit zone. */
    const int edge_padding = int(-3.0f * UI_SCALE_FAC);
    r_rect->xmin = scroller_vert.xmin - (is_right ? V2D_SCROLL_HIDE_HEIGHT : edge_padding);
    r_rect->ymin = scroller_vert.ymin - (is_top ? V2D_SCROLL_HIDE_WIDTH : edge_padding);
    r_rect->xmax = scroller_vert.xmax + (is_left ? V2D_SCROLL_HIDE_HEIGHT : edge_padding);
    r_rect->ymax = scroller_vert.ymax + (is_bottom ? V2D_SCROLL_HIDE_WIDTH : edge_padding);
  }
  else {
    azone_clipped_rect_calc(az, r_rect);
  }
}

static AZone *area_actionzone_refresh_xy(ScrArea *area, const int xy[2], const bool test_only)
{
  AZone *az = nullptr;

  for (az = area->actionzones.first(); az; az = az->next) {
    rcti az_rect;
    area_actionzone_get_rect(az, &az_rect);
    if (BLD_rcti_isect_pt_v(&az_rect, xy)) {

      if (az->type == AZONE_AREA) {
        break;
      }
      if (az->type == AZONE_REGION_QUAD) {
        break;
      }
      if (az->type == AZONE_REGION) {
        const ARegion *region = az->region;
        const int local_xy[2] = {xy[0] - region->winrct.xmin, xy[1] - region->winrct.ymin};

        /* Respect button sections: Clusters of buttons (separated using separator-spacers) are
         * drawn with a background, in-between them the region is fully transparent (if "Region
         * Overlap" is enabled). Only allow dragging visible edges, so at the button sections. */
        if (region->runtime->visible && region->overlap &&
            (region->flag & RGN_FLAG_RESIZE_RESPECT_BUTTON_SECTIONS) &&
            !ui::region_button_sections_is_inside_x(az->region, local_xy[0]))
        {
          az = nullptr;
          break;
        }

        break;
      }
      if (az->type == AZONE_FULLSCREEN) {
        rcti click_rect;
        fullscreen_click_rcti_init(&click_rect, az->x1, az->y1, az->x2, az->y2);
        const bool click_isect = BLD_rcti_isect_pt_v(&click_rect, xy);

        if (test_only) {
          if (click_isect) {
            break;
          }
        }
        else {
          if (click_isect) {
            az->alpha = 1.0f;
          }
          else {
            const int mouse_sq = square_i(xy[0] - az->x2) + square_i(xy[1] - az->y2);
            const int spot_sq = square_i(UI_AZONESPOTW_RIGHT);
            const int fadein_sq = square_i(AZONEFADEIN);
            const int fadeout_sq = square_i(AZONEFADEOUT);

            if (mouse_sq < spot_sq) {
              az->alpha = 1.0f;
            }
            else if (mouse_sq < fadein_sq) {
              az->alpha = 1.0f;
            }
            else if (mouse_sq < fadeout_sq) {
              az->alpha = 1.0f - float(mouse_sq - fadein_sq) / float(fadeout_sq - fadein_sq);
            }
            else {
              az->alpha = 0.0f;
            }

            /* fade in/out but no click */
            az = nullptr;
          }

          /* XXX force redraw to show/hide the action zone */
          ED_area_tag_redraw(area);
          break;
        }
      }
      else if (az->type == AZONE_REGION_SCROLL && az->region->runtime->visible) {
        /* If the region is not visible we can ignore this scroll-bar zone. */
        ARegion *region = az->region;
        View2D *v2d = &region->v2d;
        int scroll_flag = 0;
        const int isect_value = ui::view2d_mouse_in_scrollers_ex(region, v2d, xy, &scroll_flag);

        /* Check if we even have scroll bars. */
        if (((az->direction == AZ_SCROLL_HOR) && !(scroll_flag & V2D_SCROLL_HORIZONTAL)) ||
            ((az->direction == AZ_SCROLL_VERT) && !(scroll_flag & V2D_SCROLL_VERTICAL)))
        {
          /* No scroll-bars, do nothing. */
        }
        else if (test_only) {
          if (isect_value != 0) {
            break;
          }
        }
        else {
          bool redraw = false;

          if (isect_value == 'h') {
            if (az->direction == AZ_SCROLL_HOR) {
              az->alpha = 1.0f;
              v2d->alpha_hor = 255;
              redraw = true;
            }
          }
          else if (isect_value == 'v') {
            if (az->direction == AZ_SCROLL_VERT) {
              az->alpha = 1.0f;
              v2d->alpha_vert = 255;
              redraw = true;
            }
          }
          else {
            const int local_xy[2] = {xy[0] - region->winrct.xmin, xy[1] - region->winrct.ymin};
            float dist_fac = 0.0f, alpha = 0.0f;

            if (az->direction == AZ_SCROLL_HOR) {
              dist_fac = BLD_rcti_length_y(&v2d->hor, local_xy[1]) / V2D_SCROLL_HIDE_WIDTH;
              CLAMP(dist_fac, 0.0f, 1.0f);
              alpha = 1.0f - dist_fac;

              v2d->alpha_hor = alpha * 255;
            }
            else if (az->direction == AZ_SCROLL_VERT) {
              dist_fac = BLD_rcti_length_x(&v2d->vert, local_xy[0]) / V2D_SCROLL_HIDE_HEIGHT;
              CLAMP(dist_fac, 0.0f, 1.0f);
              alpha = 1.0f - dist_fac;

              v2d->alpha_vert = alpha * 255;
            }
            az->alpha = alpha;
            redraw = true;
          }

          if (redraw) {
            ED_region_tag_redraw_no_rebuild(region);
          }
          /* Don't return! */
        }
      }
    }
    else if (!test_only && !IS_EQF(az->alpha, 0.0f)) {
      if (az->type == AZONE_FULLSCREEN) {
        az->alpha = 0.0f;
        area->flag &= ~AREA_FLAG_ACTIONZONES_UPDATE;
        ED_area_tag_redraw_no_rebuild(area);
      }
      else if (az->type == AZONE_REGION_SCROLL && az->region->runtime->visible) {
        /* If the region is not visible we can ignore this scroll-bar zone. */
        if (az->direction == AZ_SCROLL_VERT) {
          az->alpha = az->region->v2d.alpha_vert = 0;
          area->flag &= ~AREA_FLAG_ACTIONZONES_UPDATE;
          ED_region_tag_redraw_no_rebuild(az->region);
        }
        else if (az->direction == AZ_SCROLL_HOR) {
          az->alpha = az->region->v2d.alpha_hor = 0;
          area->flag &= ~AREA_FLAG_ACTIONZONES_UPDATE;
          ED_region_tag_redraw_no_rebuild(az->region);
        }
        else {
          BLD_assert(false);
        }
      }
    }
  }

  return az;
}

AZone *ED_area_actionzone_find_xy(ScrArea *area, const int xy[2])
{
  return area_actionzone_refresh_xy(area, xy, true);
}

AZone *ED_area_azones_update(ScrArea *area, const int xy[2])
{
  return area_actionzone_refresh_xy(area, xy, false);
}

static const EnumPropertyItem prop_direction_items[] = {
    {SCREEN_AXIS_H, "HORIZONTAL", 0, "Horizontal", ""},
    {SCREEN_AXIS_V, "VERTICAL", 0, "Vertical", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

/** \} */

/* -------------------------------------------------------------------- */
/** \name Frame Change Operator
 * \{ */

static bool screen_animation_region_supports_time_follow(eSpace_Type spacetype,
                                                         eRegion_Type regiontype)
{
  return (regiontype == RGN_TYPE_WINDOW &&
          ELEM(spacetype, SPACE_SEQ, SPACE_GRAPH, SPACE_ACTION, SPACE_NLA)) ||
         (spacetype == SPACE_CLIP && regiontype == RGN_TYPE_PREVIEW);
}

void ED_areas_do_frame_follow(bContext *C, bool center_view)
{
  bScreen *screen_ctx = CTX_wm_screen(C);
  if (!(screen_ctx->redraws_flag & TIME_FOLLOW)) {
    return;
  }

  const int current_frame = CTX_data_scene(C)->r.cfra;
  wmWindowManager *wm = CTX_wm_manager(C);
  for (wmWindow &window : wm->windows) {
    const bScreen *screen = WM_window_get_active_screen(&window);

    for (ScrArea &area : screen->areabase) {
      for (ARegion &region : area.regionbase) {
        /* Only frame/center the current-frame indicator here if editor type supports it */
        if (!screen_animation_region_supports_time_follow(eSpace_Type(area.spacetype),
                                                          eRegion_Type(region.regiontype)))
        {
          continue;
        }

        if ((current_frame >= region.v2d.cur.xmin) && (current_frame <= region.v2d.cur.xmax)) {
          /* The current-frame indicator is already in view, do nothing. */
          continue;
        }

        const float w = BLD_rctf_size_x(&region.v2d.cur);

        if (center_view) {
          region.v2d.cur.xmax = current_frame + (w / 2);
          region.v2d.cur.xmin = current_frame - (w / 2);
          continue;
        }
        if (current_frame < region.v2d.cur.xmin) {
          region.v2d.cur.xmax = current_frame;
          region.v2d.cur.xmin = region.v2d.cur.xmax - w;
        }
        else {
          region.v2d.cur.xmin = current_frame;
          region.v2d.cur.xmax = region.v2d.cur.xmin + w;
        }
      }
    }
  }
}

/** Wrap a frame value within the playback range using modulo arithmetic.
 *
 * If the frame is already within the range, it is returned unchanged. Otherwise,
 * the frame wraps around (e.g., going past the end jumps to the start).
 */
static int wrap_frame_in_range(const int frame, const ScenePlaybackRange &range)
{
  if (range.contains(frame)) {
    return frame;
  }

  const int range_size = range.end_frame - range.start_frame + 1;
  const int frames_since_start = frame - range.start_frame;
  int offset = frames_since_start % range_size;
  if (offset < 0) {
    offset += range_size;
  }
  return range.start_frame + offset;
}

/* function to be called outside UI context, or for redo */
static wmOperatorStatus frame_offset_exec(bContext *C, wmOperator *op)
{
  Scene *scene = bke::scene_or_sequencer_scene_from_context(*C);
  if (!scene) {
    return OPERATOR_CANCELLED;
  }

  int delta = BLR_int_get(op->ptr, "delta");

  /* In order to jump from e.g. 1.5 to 1 the delta needs to be incremented by 1 since the sub-frame
   * is always zeroed. Otherwise it would jump to 0. */
  if (delta < 0 && scene->r.subframe > 0) {
    delta += 1;
  }
  scene->r.cfra += delta;

  const bool wrap_timeline_navigation = scene->r.flag & SCER_WRAP_TIMELINE_NAVIGATION;
  if (wrap_timeline_navigation) {
    const ScenePlaybackRange playback_range = BLK_scene_get_playback_range(scene);
    scene->r.cfra = wrap_frame_in_range(scene->r.cfra, playback_range);
  }
  else {
    FRAMENUMBER_MIN_CLAMP(scene->r.cfra);
  }
  scene->r.subframe = 0.0f;

  ED_areas_do_frame_follow(C, false);

  DEG_id_tag_update(&scene->id, ID_RECALC_FRAME_CHANGE);

  WM_event_add_notifier(C, NC_SCENE | ND_FRAME, scene);

  return OPERATOR_FINISHED;
}

static void SCREEN_OT_frame_offset(wmOperatorType *ot)
{
  ot->name = "Frame Offset";
  ot->idname = "SCREEN_OT_frame_offset";
  ot->description = "Move current frame forward/backward by a given number";

  ot->exec = frame_offset_exec;

  ot->poll = operator_screenactive_norender;
  ot->flag = OPTYPE_UNDO_GROUPED;
  ot->undo_group = "Frame Change";

  /* rna */
  BLR_def_int(ot->srna, "delta", 0, INT_MIN, INT_MAX, "Delta", "", INT_MIN, INT_MAX);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Frame Jump Operator
 * \{ */

/* function to be called outside UI context, or for redo */
static wmOperatorStatus frame_jump_exec(bContext *C, wmOperator *op)
{
  Scene *scene = bke::scene_or_sequencer_scene_from_context(*C);
  if (!scene) {
    return OPERATOR_CANCELLED;
  }
  wmTimer *animtimer = CTX_wm_screen(C)->animtimer;
  const ScenePlaybackRange playback_range = BLK_scene_get_playback_range(scene);

  /* Don't change scene->r.cfra directly if animtimer is running as this can cause
   * first/last frame not to be actually shown (bad since for example physics
   * simulations aren't reset properly).
   */
  if (animtimer) {
    ScreenAnimData *sad = static_cast<ScreenAnimData *>(animtimer->customdata);

    sad->flag |= ANIMPLAY_FLAG_USE_NEXT_FRAME;

    if (BLR_boolean_get(op->ptr, "end")) {
      sad->nextfra = playback_range.end_frame;
    }
    else {
      sad->nextfra = playback_range.start_frame;
    }
  }
  else {
    if (BLR_boolean_get(op->ptr, "end")) {
      scene->r.cfra = playback_range.end_frame;
    }
    else {
      scene->r.cfra = playback_range.start_frame;
    }
    scene->r.subframe = 0.0f;

    ED_areas_do_frame_follow(C, true);

    DEG_id_tag_update(&scene->id, ID_RECALC_FRAME_CHANGE);

    WM_event_add_notifier(C, NC_SCENE | ND_FRAME, scene);
  }

  return OPERATOR_FINISHED;
}

static void SCREEN_OT_frame_jump(wmOperatorType *ot)
{
  ot->name = "Jump to Endpoint";
  ot->description = "Jump to first/last frame in frame range";
  ot->idname = "SCREEN_OT_frame_jump";

  ot->exec = frame_jump_exec;

  ot->poll = operator_screenactive_norender;
  ot->flag = OPTYPE_UNDO_GROUPED;
  ot->undo_group = "Frame Change";

  /* rna */
  BLR_def_boolean(
      ot->srna, "end", false, "Last Frame", "Jump to the last frame of the frame range");
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Time Jump Operator
 * \{ */

/* function to be called outside UI context, or for redo */
static wmOperatorStatus frame_jump_delta_exec(bContext *C, wmOperator *op)
{
  Scene *scene = CTX_wm_space_seq(C) != nullptr ? CTX_data_sequencer_scene(C) : CTX_data_scene(C);
  const bool backward = BLR_boolean_get(op->ptr, "backward");

  if (scene == nullptr) {
    return OPERATOR_CANCELLED;
  }

  float delta = scene->r.time_jump_delta;

  if (scene->r.time_jump_unit == SCE_TIME_JUMP_SECOND) {
    delta *= scene->r.frs_sec / scene->r.frs_sec_base;
  }

  int step = int(delta);
  float fraction = delta - step;
  if (!(scene->r.flag & SCER_SHOW_SUBFRAME)) {
    step = round_fl_to_int(delta);
    fraction = 0.0f;
  }

  if (backward) {
    scene->r.cfra -= step;
    scene->r.subframe -= fraction;
  }
  else {
    scene->r.cfra += step;
    scene->r.subframe += fraction;
  }

  /* Check if subframe has a non-fractional component, and roll that into cfra. */
  if (scene->r.subframe < 0.0f || scene->r.subframe >= 1.0f) {
    const float subframe_offset = floorf(scene->r.subframe);
    const int frame_offset = int(subframe_offset);
    scene->r.cfra += frame_offset;
    scene->r.subframe -= subframe_offset;
  }

  const bool wrap_timeline_navigation = scene->r.flag & SCER_WRAP_TIMELINE_NAVIGATION;
  if (wrap_timeline_navigation) {
    const ScenePlaybackRange playback_range = BLK_scene_get_playback_range(scene);
    scene->r.cfra = wrap_frame_in_range(scene->r.cfra, playback_range);
  }
  else {
    FRAMENUMBER_MIN_CLAMP(scene->r.cfra);
  }

  ED_areas_do_frame_follow(C, true);

  DEG_id_tag_update(&scene->id, ID_RECALC_FRAME_CHANGE);

  WM_event_add_notifier(C, NC_SCENE | ND_FRAME, scene);

  return OPERATOR_FINISHED;
}

static void SCREEN_OT_time_jump(wmOperatorType *ot)
{
  ot->name = "Jump Time by Delta";
  ot->description = "Jump forward/backward by a given number of frames or seconds";
  ot->idname = "SCREEN_OT_time_jump";

  ot->exec = frame_jump_delta_exec;

  ot->poll = operator_screenactive_norender;
  ot->flag = OPTYPE_UNDO_GROUPED;
  ot->undo_group = "Frame Change";

  /* rna */
  BLR_def_boolean(ot->srna, "backward", false, "Backwards", "Jump backwards in time");
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Jump to Key-Frame Operator
 * \{ */

static void keylist_from_dopesheet(bContext &C, AnimKeylist &keylist)
{
  bAnimContext ac;

  if (ANIM_animdata_get_context(&C, &ac) == 0) {
    return;
  }
  BLD_assert(ac.area->spacetype == SPACE_ACTION);
  summary_to_keylist(&ac, &keylist, 0, {-FLT_MAX, FLT_MAX});
}

static void keylist_from_graph_editor(bContext &C, AnimKeylist &keylist)
{
  bAnimContext ac;

  if (ANIM_animdata_get_context(&C, &ac) == 0) {
    return;
  }

  ListBaseT<bAnimListElem> anim_data = {nullptr, nullptr};

  for (bAnimListElem &ale : anim_data) {
    FCurve *fcu = static_cast<FCurve *>(ale.key_data);
    if (!fcu->bezt) {
      continue;
    }

    const bool use_nla_mapping = ANIM_nla_mapping_allowed(&ale);
    fcurve_to_keylist(ale.adt, fcu, &keylist, 0, {-FLT_MAX, FLT_MAX}, use_nla_mapping);
  }

  ANIM_animdata_freelist(&anim_data);
}

/* This is used for all editors where a more specific function isn't implemented. */
static void keylist_fallback_for_keyframe_jump(bContext &C, Scene *scene, AnimKeylist &keylist)
{
  bDopeSheet ads = {nullptr};

  /* Speed up dummy dope-sheet context with flags to perform necessary filtering. */
  if ((scene->flag & SCE_KEYS_NO_SELONLY) == 0) {
    /* Only selected channels are included. */
    ads.filterflag |= ADS_FILTER_ONLYSEL;
  }

  /* populate tree with keyframe nodes */
  scene_to_keylist(&ads, scene, &keylist, 0, {-FLT_MAX, FLT_MAX});

  /* Return early when invoked from sequencer with sequencer scene. Objects may belong to different
   * scenes and are irrelevant. */
  if (CTX_wm_space_seq(&C) != nullptr && scene == CTX_data_sequencer_scene(&C)) {
    return;
  }

  Object *ob = CTX_data_active_object(&C);
  if (ob) {
    ob_to_keylist(&ads, ob, &keylist, 0, {-FLT_MAX, FLT_MAX});

    if (ob->type == OB_GREASE_PENCIL) {
      const bool active_layer_only = !(scene->flag & SCE_KEYS_NO_SELONLY);
      grease_pencil_data_block_to_keylist(
          nullptr, id_cast<const GreasePencil *>(ob->data), &keylist, 0, active_layer_only);
    }
  }

  {
    Mask *mask = CTX_data_edit_mask(&C);
    if (mask) {
      MaskLayer *masklay = BLK_mask_layer_active(mask);
      mask_to_keylist(&ads, masklay, &keylist);
    }
  }
}

template<typename KeyColumnIterator>
static bool scene_to_first_key_column_in_range(Scene *scene,
                                               const ScenePlaybackRange playback_range,
                                               KeyColumnIterator key_columns)
{
  for (const ActKeyColumn &ak_wrap : key_columns) {
    if (playback_range.contains(ak_wrap.cfra)) {
      BLK_scene_frame_set(scene, ak_wrap.cfra);
      return true;
    }
  }
  return false;
}

/* function to be called outside UI context, or for redo */
static wmOperatorStatus keyframe_jump_exec(bContext *C, wmOperator *op)
{
  Scene *scene = CTX_wm_space_seq(C) != nullptr ? CTX_data_sequencer_scene(C) : CTX_data_scene(C);
  const bool next = BLR_boolean_get(op->ptr, "next");
  bool done = false;

  /* sanity checks */
  if (scene == nullptr) {
    return OPERATOR_CANCELLED;
  }

  AnimKeylist *keylist = ED_keylist_create();

  ScrArea *area = CTX_wm_area(C);
  switch (area ? eSpace_Type(area->spacetype) : SPACE_EMPTY) {
    case SPACE_ACTION: {
      keylist_from_dopesheet(*C, *keylist);
      break;
    }

    case SPACE_GRAPH:
      keylist_from_graph_editor(*C, *keylist);
      break;

    default:
      keylist_fallback_for_keyframe_jump(*C, scene, *keylist);
      break;
  }

  /* Initialize binary-tree-list for getting keyframes. */
  ED_keylist_prepare_for_direct_access(keylist);

  const float cfra = BLK_scene_frame_get(scene);

  const bool wrap_timeline_navigation = scene->r.flag & SCER_WRAP_TIMELINE_NAVIGATION;
  const ScenePlaybackRange playback_range = BLK_scene_get_playback_range(scene);

  /* Find matching keyframe in the right direction. */
  const ActKeyColumn *ak;

  if (next) {
    ak = ED_keylist_find_next(keylist, cfra);
    while ((ak != nullptr) && (done == false)) {
      if (wrap_timeline_navigation) {
        /* Ignore keyframes before playback_range. */
        if (ak->cfra < playback_range.start_frame) {
          ak = ak->next;
          continue;
        }
        /* No more keyframes within playback_range. */
        if (ak->cfra > playback_range.end_frame) {
          break;
        }
      }

      if (cfra < ak->cfra) {
        BLK_scene_frame_set(scene, ak->cfra);
        done = true;
      }
      else {
        ak = ak->next;
      }
    }

    /* Wrap around to the beginning of the frame range. */
    if (!done && wrap_timeline_navigation) {
      done = scene_to_first_key_column_in_range(
          scene, playback_range, *ED_keylist_listbase(keylist));
    }
  }

  else {
    ak = ED_keylist_find_prev(keylist, cfra);
    while ((ak != nullptr) && (done == false)) {
      if (wrap_timeline_navigation) {
        /* Ignore keyframes after playback_range. */
        if (ak->cfra > playback_range.end_frame) {
          ak = ak->prev;
          continue;
        }
        /* No more keyframes within playback_range. */
        if (ak->cfra < playback_range.start_frame) {
          break;
        }
      }

      if (cfra > ak->cfra) {
        BLK_scene_frame_set(scene, ak->cfra);
        done = true;
      }
      else {
        ak = ak->prev;
      }
    }

    /* Wrap around to the end of the frame range. */
    if (!done && wrap_timeline_navigation) {
      done = scene_to_first_key_column_in_range(
          scene, playback_range, ED_keylist_listbase(keylist)->items_reversed());
    }
  }

  /* free temp stuff */
  ED_keylist_free(keylist);

  /* any success? */
  if (done == false) {
    BLK_report(op->reports, RPT_INFO, "No more keyframes to jump to in this direction");

    return OPERATOR_CANCELLED;
  }

  ED_areas_do_frame_follow(C, true);

  DEG_id_tag_update(&scene->id, ID_RECALC_FRAME_CHANGE);

  WM_event_add_notifier(C, NC_SCENE | ND_FRAME, scene);

  return OPERATOR_FINISHED;
}

static bool keyframe_jump_poll(bContext *C)
{
  return operator_screenactive_norender(C);
}

static void SCREEN_OT_keyframe_jump(wmOperatorType *ot)
{
  ot->name = "Jump to Keyframe";
  ot->description = "Jump to previous/next keyframe";
  ot->idname = "SCREEN_OT_keyframe_jump";

  ot->exec = keyframe_jump_exec;

  ot->poll = keyframe_jump_poll;
  ot->flag = OPTYPE_UNDO_GROUPED;
  ot->undo_group = "Frame Change";

  /* properties */
  BLR_def_boolean(ot->srna, "next", true, "Next Keyframe", "");
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Jump to Marker Operator
 * \{ */

enum class SearchDirection {
  BACKWARDS,
  FORWARDS,
};

static std::optional<int> find_marker_in_direction(
    const ListBaseT<TimeMarker> &markers,
    const int from_frame,
    const SearchDirection direction,
    const std::optional<ScenePlaybackRange> playback_range)
{
  std::optional<int> closest;
  for (const TimeMarker &marker : markers) {
    /* Ignore markers outside the playback range, when one is provided. */
    if (playback_range && !playback_range->contains(marker.frame)) {
      continue;
    }

    if (direction == SearchDirection::FORWARDS) {
      /* Ignore frames at or before from_frame. */
      if (marker.frame <= from_frame) {
        continue;
      }
      /* Keep the earliest marker's frame. */
      closest = std::min(closest.value_or(marker.frame), marker.frame);
    }
    else {
      /* Ignore frames at or after from_frame. */
      if (marker.frame >= from_frame) {
        continue;
      }
      /* Keep the latest marker's frame. */
      closest = std::max(closest.value_or(marker.frame), marker.frame);
    }
  }

  return closest;
}

/* function to be called outside UI context, or for redo */
static wmOperatorStatus marker_jump_exec(bContext *C, wmOperator *op)
{
  Scene *scene = bke::scene_or_sequencer_scene_from_context(*C);
  if (!scene) {
    return OPERATOR_CANCELLED;
  }

  std::optional<ScenePlaybackRange> playback_range;
  if (scene->r.flag & SCER_WRAP_TIMELINE_NAVIGATION) {
    playback_range = BLK_scene_get_playback_range(scene);
  }

  const bool next = BLR_boolean_get(op->ptr, "next");
  const SearchDirection direction = next ? SearchDirection::FORWARDS : SearchDirection::BACKWARDS;

  ListBaseT<TimeMarker> *markers = ED_scene_markers_get(C, scene);
  if (!markers) {
    BLK_report(op->reports, RPT_INFO, "No markers to jump to");
    return OPERATOR_CANCELLED;
  }

  /* Find matching marker in the right direction. */
  std::optional<int> frame_to_jump_to = find_marker_in_direction(
      *markers, scene->r.cfra, direction, playback_range);

  /* Wrap around playback range and try to look for markers again.
   * Anchor just outside the range, so a marker sitting on the boundary still passes the
   * strict comparison in the scan. */
  if (!frame_to_jump_to && playback_range) {
    const int from_frame = direction == SearchDirection::FORWARDS ?
                               (playback_range->start_frame - 1) :
                               (playback_range->end_frame + 1);
    frame_to_jump_to = find_marker_in_direction(*markers, from_frame, direction, playback_range);
  }

  /* any success? */
  if (!frame_to_jump_to) {
    BLK_report(op->reports, RPT_INFO, "No more markers to jump to in this direction");

    return OPERATOR_CANCELLED;
  }

  scene->r.cfra = *frame_to_jump_to;
  scene->r.subframe = 0.0f;

  ED_areas_do_frame_follow(C, true);

  DEG_id_tag_update(&scene->id, ID_RECALC_FRAME_CHANGE);

  WM_event_add_notifier(C, NC_SCENE | ND_FRAME, scene);

  return OPERATOR_FINISHED;
}

static void SCREEN_OT_marker_jump(wmOperatorType *ot)
{
  ot->name = "Jump to Marker";
  ot->description = "Jump to previous/next marker";
  ot->idname = "SCREEN_OT_marker_jump";

  ot->exec = marker_jump_exec;

  ot->poll = operator_screenactive_norender;
  ot->flag = OPTYPE_UNDO_GROUPED;
  ot->undo_group = "Frame Change";

  /* properties */
  BLR_def_boolean(ot->srna, "next", true, "Next Marker", "");
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Space Data Cleanup Operator
 * \{ */

static wmOperatorStatus spacedata_cleanup_exec(bContext *C, wmOperator *op)
{
  Main *bmain = CTX_data_main(C);
  int tot = 0;

  for (bScreen &screen : bmain->screens) {
    for (ScrArea &area : screen.areabase) {
      if (area.spacedata.first() != area.spacedata.last()) {
        SpaceLink *sl = area.spacedata.first_as<SpaceLink>();

        BLD_remlink(&area.spacedata, sl);
        tot += area.spacedata.count();
        BLK_spacedata_freelist(&area.spacedata);
        BLD_addtail(&area.spacedata, sl);
      }
    }
  }
  BLK_reportf(op->reports, RPT_INFO, "Removed amount of editors: %d", tot);

  return OPERATOR_FINISHED;
}

static void SCREEN_OT_spacedata_cleanup(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Clean Up Space Data";
  ot->description = "Remove unused settings for invisible editors";
  ot->idname = "SCREEN_OT_spacedata_cleanup";

  /* API callbacks. */
  ot->exec = spacedata_cleanup_exec;
  ot->poll = WM_operator_winactive;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Animation Step Operator
 *
 * Animation Step.
 * \{ */

static bool match_region_with_redraws(const ScrArea *area,
                                      eRegion_Type regiontype,
                                      eScreen_Redraws_Flag redraws,
                                      bool from_anim_edit)
{
  const eSpace_Type spacetype = eSpace_Type(area->spacetype);
  if (regiontype == RGN_TYPE_WINDOW) {

    switch (spacetype) {
      case SPACE_VIEW3D:
        if ((redraws & TIME_ALL_3D_WIN) || from_anim_edit) {
          return true;
        }
        break;
      case SPACE_GRAPH:
      case SPACE_NLA:
        if ((redraws & TIME_ALL_ANIM_WIN) || from_anim_edit) {
          return true;
        }
        break;
      case SPACE_ACTION:
        /* if only 1 window or 3d windows, we do timeline too
         * NOTE: Now we do action editor in all these cases, since timeline is here. */
        if ((redraws & (TIME_ALL_ANIM_WIN | TIME_REGION | TIME_ALL_3D_WIN)) || from_anim_edit) {
          return true;
        }
        break;
      case SPACE_PROPERTIES:
        if (redraws & TIME_ALL_BUTS_WIN) {
          return true;
        }
        break;
      case SPACE_SEQ:
        if ((redraws & (TIME_SEQ | TIME_ALL_ANIM_WIN)) || from_anim_edit) {
          return true;
        }
        break;
      case SPACE_NODE:
        if (redraws & TIME_NODES) {
          return true;
        }
        break;
      case SPACE_IMAGE:
        if ((redraws & TIME_ALL_IMAGE_WIN) || from_anim_edit) {
          return true;
        }
        break;
      case SPACE_CLIP:
        if ((redraws & TIME_CLIPS) || from_anim_edit) {
          return true;
        }
        break;
      case SPACE_SPREADSHEET:
        if (redraws & TIME_SPREADSHEETS) {
          return true;
        }
        break;
      default:
        break;
    }
  }
  else if (regiontype == RGN_TYPE_UI) {
    if (spacetype == SPACE_CLIP) {
      /* Track Preview button is on Properties Editor in SpaceClip,
       * and it's very common case when users want it be refreshing
       * during playback, so asking people to enable special option
       * for this is a bit tricky, so add exception here for refreshing
       * Properties Editor for SpaceClip always */
      return true;
    }

    if (redraws & TIME_ALL_BUTS_WIN) {
      return true;
    }
  }
  else if (regiontype == RGN_TYPE_HEADER) {
    /* The Timeline mode of the Dope Sheet shows playback controls in the header. */
    if (spacetype == SPACE_ACTION) {
      SpaceAction *saction = area->spacedata.first_as<SpaceAction>();
      return saction->mode == SACTCONT_TIMELINE;
    }
  }
  else if (regiontype == RGN_TYPE_FOOTER) {
    /* The footer region in animation editors shows the current frame. */
    if (ELEM(spacetype, SPACE_ACTION, SPACE_GRAPH, SPACE_SEQ, SPACE_NLA)) {
      return true;
    }
  }
  else if (regiontype == RGN_TYPE_PREVIEW) {
    switch (spacetype) {
      case SPACE_SEQ:
        if (redraws & (TIME_SEQ | TIME_ALL_ANIM_WIN)) {
          return true;
        }
        break;
      case SPACE_CLIP:
        return true;
      default:
        break;
    }
  }
  else if (regiontype == RGN_TYPE_TOOLS) {
    switch (spacetype) {
      case SPACE_SPREADSHEET:
        if (redraws & TIME_SPREADSHEETS) {
          return true;
        }
        break;
      default:
        break;
    }
  }
  else if (regiontype == RGN_TYPE_SCRUBBING) {
    return true;
  }

  return false;
}

static void screen_animation_region_tag_redraw(
    bContext *C, ScrArea *area, ARegion *region, const Scene *scene, eScreen_Redraws_Flag redraws)
{
  /* Do follow time here if editor type supports it */
  if ((redraws & TIME_FOLLOW) &&
      screen_animation_region_supports_time_follow(eSpace_Type(area->spacetype),
                                                   eRegion_Type(region->regiontype)))
  {
    float w = BLD_rctf_size_x(&region->v2d.cur);
    if (scene->r.cfra < region->v2d.cur.xmin) {
      region->v2d.cur.xmax = scene->r.cfra;
      region->v2d.cur.xmin = region->v2d.cur.xmax - w;
      ED_region_tag_redraw(region);
      return;
    }
    if (scene->r.cfra > region->v2d.cur.xmax) {
      region->v2d.cur.xmin = scene->r.cfra;
      region->v2d.cur.xmax = region->v2d.cur.xmin + w;
      ED_region_tag_redraw(region);
      return;
    }
  }

  /* No need to do a full redraw as the current frame indicator is only updated.
   * We do need to redraw when this area is in full screen as no other areas
   * will be tagged for redrawing. */
  if (region->regiontype == RGN_TYPE_WINDOW && !area->full) {
    if (ELEM(area->spacetype, SPACE_NLA, SPACE_ACTION)) {
      return;
    }

    /* Drivers Editor needs a full redraw on playback for graph_draw_driver_debug().
     * This will make it slower than regular graph editor during playback, but drawing this in
     * graph_main_region_draw_overlay() is not feasible because it requires animation filtering
     * which has significant overhead which needs to be avoided in the overlay which is redrawn on
     * every UI interaction. */
    if (area->spacetype == SPACE_GRAPH) {
      const SpaceGraph *sipo = area->spacedata.first_as<SpaceGraph>();
      if (sipo->mode != SIPO_MODE_DRIVERS) {
        return;
      }
      bAnimContext ac;
      if (ANIM_animdata_get_context(C, &ac) == false) {
        return;
      }
      if (ac.datatype != ANIMCONT_DRIVERS) {
        return;
      }
    }

    if (area->spacetype == SPACE_SEQ) {
    }
  }
  ED_region_tag_redraw(region);
}

// #define PROFILE_AUDIO_SYNC

static wmOperatorStatus screen_animation_step_invoke(bContext *C,
                                                     wmOperator * /*op*/,
                                                     const wmEvent *event)
{
  bScreen *screen = CTX_wm_screen(C);
  wmTimer *wt = screen->animtimer;

  if (!(wt && wt == event->customdata)) {
    return OPERATOR_PASS_THROUGH;
  }

#ifdef PROFILE_AUDIO_SYNC
  static int old_frame = 0;
  int newfra_int;
#endif

  Main *bmain = CTX_data_main(C);
  ScreenAnimData *sad = static_cast<ScreenAnimData *>(wt->customdata);
  Scene *scene = sad->scene;
  ViewLayer *view_layer = sad->view_layer;
  Depsgraph *depsgraph = BLK_scene_get_depsgraph(scene, view_layer);
  Scene *scene_eval = (depsgraph != nullptr) ? DEG_get_evaluated_scene(depsgraph) : nullptr;
  wmWindowManager *wm = CTX_wm_manager(C);
  int sync;
  double time;

  /* sync, don't sync, or follow scene setting */
  if (sad->flag & ANIMPLAY_FLAG_SYNC) {
    sync = 1;
  }
  else if (sad->flag & ANIMPLAY_FLAG_NO_SYNC) {
    sync = 0;
  }
  else {
    sync = (scene->flag & SCE_FRAME_DROP);
  }

  if (scene_eval == nullptr) {
    /* Happens when undo/redo system is used during playback, nothing meaningful we can do here. */
  }
  else if (scene_eval->id.recalc & ID_RECALC_FRAME_CHANGE) {
    /* Ignore seek here, the audio will be updated to the scene frame after jump during next
     * dependency graph update. */
  }
  else if ((scene->audio.flag & AUDIO_SYNC) && (sad->flag & ANIMPLAY_FLAG_REVERSE) == false &&
           isfinite(time = BLK_sound_sync_scene(scene_eval)))
  {
    scene->r.cfra = round(time * scene->frames_per_second());

#ifdef PROFILE_AUDIO_SYNC
    newfra_int = scene->r.cfra;
    if (newfra_int < old_frame) {
      printf("back -%d jump detected, frame %d!\n", old_frame - newfra_int, old_frame);
    }
    else if (newfra_int > old_frame + 1) {
      printf("forward +%d jump detected, frame %d!\n", newfra_int - old_frame, old_frame);
    }
    fflush(stdout);
    old_frame = newfra_int;
#endif
  }
  else {
    if (sync) {
      /* Try to keep the playback in realtime by dropping frames. */

      /* How much time (in frames) has passed since the last frame was drawn? */
      double delta_frames = wt->time_delta * scene->frames_per_second();

      /* Add the remaining fraction from the last time step. */
      delta_frames += sad->lagging_frame_count;

      if (delta_frames < 1.0) {
        /* We can render faster than the scene frame rate. However skipping or delaying frames
         * here seems to in practice lead to jittery playback so just step forward a minimum of
         * one frame. (Even though this can lead to too fast playback, the jitteriness is more
         * annoying)
         */
        delta_frames = 1.0f;
        sad->lagging_frame_count = 0;
      }
      else {
        /* Extract the delta frame fractions that will be skipped when converting to int. */
        sad->lagging_frame_count = delta_frames - int(delta_frames);
      }

      const int step = delta_frames;

      /* skip frames */
      if (sad->flag & ANIMPLAY_FLAG_REVERSE) {
        scene->r.cfra -= step;
      }
      else {
        scene->r.cfra += step;
      }
    }
    else {
      /* one frame +/- */
      if (sad->flag & ANIMPLAY_FLAG_REVERSE) {
        scene->r.cfra--;
      }
      else {
        scene->r.cfra++;
      }
    }
  }

  /* Calling stop_playback() frees the animation timer `wt`, and `sad` with it. Instead of calling
   * that function directly, set this boolean to `true`, which will call the function at the end of
   * this function. */
  bool do_stop_playback = false;

  /* Handle reaching the extreme frames. */
  const int start_frame = scene->playback_start();
  const int end_frame = scene->playback_end();
  const bool is_playing_forward = (sad->flag & ANIMPLAY_FLAG_REVERSE) == 0;
  const bool is_extreme_frame = is_playing_forward ? scene->r.cfra > end_frame :
                                                     scene->r.cfra < start_frame;
  if (is_extreme_frame) {
    sad->flag |= ANIMPLAY_FLAG_JUMPED;

    switch (scene->playback_loop_mode) {
      case SCE_LOOP_MODE_STOP_START_FRAME:
        do_stop_playback = true;
        ATTR_FALLTHROUGH;
      case SCE_LOOP_MODE_INFINITE:
        scene->r.cfra = is_playing_forward ? start_frame : end_frame;
        break;
      case SCE_LOOP_MODE_STOP_END_FRAME:
        /* Looping happens when playback overshoots the start/end frame. This means that this
         * mode will visit the last frame twice (once during playback, and once after overshoot +
         * clamping). If this turns out to be undesired, the `is_extreme_frame` computation will
         * have to take the loop mode into account. */
        CLAMP(scene->r.cfra, start_frame, end_frame);
        do_stop_playback = true;
        break;
      case SCE_LOOP_MODE_RESTORE:
        scene->r.cfra = sad->sfra;
        do_stop_playback = true;
        break;
      case SCE_LOOP_MODE_BOUNCE:
        if (is_playing_forward) {
          BLK_sound_stop_scene(scene_eval);
          sad->flag |= ANIMPLAY_FLAG_REVERSE;
          scene->r.cfra = end_frame - 1;
        }
        else {
          sad->flag &= ~ANIMPLAY_FLAG_REVERSE;
          BLK_sound_play_scene(scene_eval);
          scene->r.cfra = start_frame + 1;
        }
        CLAMP(scene->r.cfra, start_frame, end_frame);
        break;
    }
  }
  else {
    sad->flag &= ~ANIMPLAY_FLAG_JUMPED;
  }

  /* next frame overridden by user action (pressed jump to first/last frame) */
  if (sad->flag & ANIMPLAY_FLAG_USE_NEXT_FRAME) {
    scene->r.cfra = sad->nextfra;
    sad->flag &= ~ANIMPLAY_FLAG_USE_NEXT_FRAME;
    sad->flag |= ANIMPLAY_FLAG_JUMPED;
  }

  /* Always reset the subframe on animation playback. */
  scene->r.subframe = 0.0f;

  if (sad->flag & ANIMPLAY_FLAG_JUMPED) {
    DEG_id_tag_update(&scene->id, ID_RECALC_FRAME_CHANGE);
#ifdef PROFILE_AUDIO_SYNC
    old_frame = scene->r.cfra;
#endif
  }

  WM_event_add_notifier(C, NC_SCREEN | ND_ANIMATION_PLAYBACK, screen);

  /* Since we follow draw-flags, we can't send notifier but tag regions ourselves. */
  if (depsgraph != nullptr) {
    ED_update_for_newframe(bmain, depsgraph);

    /* Updating the frame, and invoking the frame pre/post hooks, can result in the current timer
     * being removed. For example, calling `screen.animation_cancel` inside `frame_change_post`. */
    if (wt->flags & WM_TIMER_TAGGED_FOR_REMOVAL) {
      return OPERATOR_FINISHED;
    }
  }

  for (wmWindow &window : wm->windows) {
    bScreen *win_screen = WM_window_get_active_screen(&window);

    for (ScrArea &area : win_screen->areabase) {
      for (ARegion &region : area.regionbase) {
        bool redraw = false;
        if (&region == sad->region) {
          redraw = true;
        }
        else if (match_region_with_redraws(&area,
                                           eRegion_Type(region.regiontype),
                                           eScreen_Redraws_Flag(sad->redraws),
                                           sad->from_anim_edit))
        {
          redraw = true;
        }

        if (redraw) {
          screen_animation_region_tag_redraw(
              C, &area, &region, scene, eScreen_Redraws_Flag(sad->redraws));
          /* Doesn't trigger a full redraw of the screen but makes sure at least overlay drawing
           * (#ARegionType.draw_overlay()) is triggered, which is how the current-frame is drawn.
           */
          win_screen->do_draw = true;
        }
      }
    }
  }

  if (U.uiflag & USER_SHOW_FPS) {
    /* Update frame rate info too.
     * NOTE: this may not be accurate enough, since we might need this after modifiers/etc.
     * have been calculated instead of just before updates have been done? */
    ED_scene_fps_average_accumulate(scene, U.playback_fps_samples, wt->time_last);
  }

  /* Recalculate the time-step for the timer now that we've finished calculating this,
   * since the frames-per-second value may have been changed.
   */
  /* TODO: this may make evaluation a bit slower if the value doesn't change...
   * any way to avoid this? */
  wt->time_step = (1.0 / scene->frames_per_second());

  if (do_stop_playback) {
    stop_playback(C);
  }

  return OPERATOR_FINISHED;
}

static void SCREEN_OT_animation_step(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Animation Step";
  ot->description = "Step through animation by position";
  ot->idname = "SCREEN_OT_animation_step";

  /* API callbacks. */
  ot->invoke = screen_animation_step_invoke;

  ot->poll = operator_screenactive_norender;
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Animation Playback Operator
 *
 * Animation Playback with Timer.
 * \{ */

void ED_reset_audio_device(bContext *C)
{
  /* If sound was playing back when we changed any sound settings, we need to make sure that
   * we reinitialize the playback state properly. Audaspace pauses playback on re-initializing
   * the playback device, so we need to make sure we reinitialize the playback state on our
   * end as well. (Otherwise the sound device might be in a weird state and crashes Blinder). */
  bScreen *screen = ED_screen_animation_playing(CTX_wm_manager(C));
  wmWindow *timer_win = nullptr;
  const bool is_playing = screen != nullptr;
  bool playback_sync = false;
  int play_direction = 0;

  if (is_playing) {
    ScreenAnimData *sad = static_cast<ScreenAnimData *>(screen->animtimer->customdata);
    timer_win = screen->animtimer->win;
    /* -1 means play backwards. */
    play_direction = (sad->flag & ANIMPLAY_FLAG_REVERSE) ? -1 : 1;
    playback_sync = sad->flag & ANIMPLAY_FLAG_SYNC;
    /* Stop playback. */
    ED_screen_animation_play(C, 0, 0);
  }
  Main *bmain = CTX_data_main(C);
  /* Re-initialize the audio device. */
  BLK_sound_init(bmain);
  if (is_playing) {
    /* We need to set the context window to the window that was playing back previously.
     * Otherwise we will attach the new playback timer to an other window.
     */
    wmWindow *win = CTX_wm_window(C);
    CTX_wm_window_set(C, timer_win);
    ED_screen_animation_play(C, playback_sync, play_direction);
    CTX_wm_window_set(C, win);
  }
}

wmWindow *ED_window_animation_playing_no_scrub(const wmWindowManager *wm)
{
  for (wmWindow &win : wm->windows) {
    bScreen *screen = WM_window_get_active_screen(&win);

    if (screen->animtimer) {
      return &win;
    }
  }

  return nullptr;
}

bScreen *ED_screen_animation_playing(const wmWindowManager *wm)
{
  for (wmWindow &win : wm->windows) {
    bScreen *screen = WM_window_get_active_screen(&win);

    if (screen->animtimer || screen->scrubbing) {
      return screen;
    }
  }

  return nullptr;
}

Scene *ED_screen_find_playing_scene(const bScreen *screen, const bool scrub)
{
  if (!screen->animtimer) {
    return nullptr;
  }
  wmTimer *wt = screen->animtimer;
  ScreenAnimData *sad = static_cast<ScreenAnimData *>(wt->customdata);
  if (scrub) {
    if (screen->scrubbing) {
      return sad->scene;
    }
    return nullptr;
  }
  return sad->scene;
}

bScreen *ED_screen_animation_no_scrub(const wmWindowManager *wm)
{
  for (wmWindow &win : wm->windows) {
    bScreen *screen = WM_window_get_active_screen(&win);

    if (screen->animtimer) {
      return screen;
    }
  }

  return nullptr;
}

void screen_stop_playback(Main *bmain, wmWindowManager *wm, wmWindow *win, bScreen *screen)
{
  if (!screen || !screen->animtimer) {
    /* Allow calls without knowing whether animation is actually running or not. */
    return;
  }

  wmTimer *wt = screen->animtimer;
  ScreenAnimData *sad = static_cast<ScreenAnimData *>(wt->customdata);
  Scene *scene = sad->scene;

  ViewLayer *view_layer = sad->view_layer;
  Depsgraph *depsgraph = BLK_scene_ensure_depsgraph(bmain, scene, view_layer);
  BLK_scene_graph_evaluated_ensure(depsgraph, bmain);
  Scene *scene_eval = DEG_get_evaluated_scene(depsgraph);

  /* Only stop sound playback, when playing forward, since there is no sound for reverse
   * playback. */
  if ((sad->flag & ANIMPLAY_FLAG_REVERSE) == 0) {
    BLK_sound_stop_scene(scene_eval);
  }

  ED_screen_animation_timer_remove(wm, win);
  ED_scene_fps_average_clear(scene);
  BLK_callback_exec_id_depsgraph(bmain, &scene->id, depsgraph, BLK_CB_EVT_ANIMATION_PLAYBACK_POST);

  /* Send a fake mouse-move event so that the active button (the one the mouse hovers over) is
   * updated for the change in playback buttons (Pause button disappearing, Reverse/Normal playback
   * buttons appearing). */
  WM_event_add_mousemove(win);

  /* Triggers redraw of sequencer preview so that it does not show to fps anymore after stopping
   * playback. */
  WM_event_add_notifier_ex(wm, win, NC_SPACE | ND_SPACE_SEQUENCER, scene);
  WM_event_add_notifier_ex(wm, win, NC_SPACE | ND_SPACE_SPREADSHEET, scene);
  WM_event_add_notifier_ex(wm, win, NC_SCENE | ND_TRANSFORM, scene);
  WM_event_add_notifier_ex(wm, win, NC_SCREEN | ND_ANIMPLAY, nullptr);
}

static void stop_playback(bContext *C)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  bScreen *stopscreen = ED_screen_animation_playing(wm);
  screen_stop_playback(CTX_data_main(C), wm, CTX_wm_window(C), stopscreen);
}

static wmOperatorStatus start_playback(bContext *C, int sync, int mode)
{
  Main *bmain = CTX_data_main(C);
  bScreen *screen = CTX_wm_screen(C);

  Scene *scene = bke::scene_or_sequencer_scene_from_context(*C);
  if (!scene) {
    return OPERATOR_CANCELLED;
  }

  /* The anim timer's 'started from' frame, which gets restored on cancelling the playback, must
   * be the actual current frame, not the one the STOP_END_FRAME jump below sets it to. So record
   * it before that jump happens, and restore it into the timer's data further down, after the
   * timer has been created. Note that the timer is deliberately not created here already: its
   * presence is used elsewhere (e.g. `ED_screen_animation_playing()`) to tell whether playback
   * has started, and that should not become true before the ANIMATION_PLAYBACK_PRE callback and
   * sound playback below have run. */
  const int frame_before_loop_jump = scene->r.cfra;

  const bool is_sequencer = CTX_wm_space_seq(C) != nullptr;
  ViewLayer *view_layer = is_sequencer ? BLK_view_layer_default_render(scene) :
                                         CTX_data_view_layer(C);

  /* The SCE_LOOP_MODE_STOP_END_FRAME loop mode is special: playback should stop at the end frame,
   * but when playback starts, in this mode, already at the end frame, it should actually start
   * playback from the start frame. This way, you can repeatedly play back the scene, each time
   * ending at the last frame. */
  if (scene->playback_loop_mode == SCE_LOOP_MODE_STOP_END_FRAME) {
    /* What are the actual start/end frames depends on whether playback is reversed or not. */
    const bool is_playing_forward = mode > 0;
    const int end_frame = is_playing_forward ? scene->playback_end() : scene->playback_start();
    if (scene->r.cfra == end_frame) {
      const int start_frame = is_playing_forward ? scene->playback_start() : scene->playback_end();
      scene->r.cfra = start_frame;
      scene->r.subframe = 0.0f;
      DEG_id_tag_update(&scene->id, ID_RECALC_FRAME_CHANGE);
    }
  }

  Depsgraph *depsgraph = is_sequencer ? BLK_scene_ensure_depsgraph(bmain, scene, view_layer) :
                                        CTX_data_ensure_evaluated_depsgraph(C);
  if (is_sequencer) {
    BLK_scene_graph_evaluated_ensure(depsgraph, bmain);
  }
  Scene *scene_eval = DEG_get_evaluated_scene(depsgraph);

  BLK_callback_exec_id_depsgraph(bmain, &scene->id, depsgraph, BLK_CB_EVT_ANIMATION_PLAYBACK_PRE);

  /* Only play sound when playing forward. Reverse sound playback is not implemented. */
  if (mode == 1) {
    BLK_sound_play_scene(scene_eval);
  }

  ED_screen_animation_timer(C, scene, view_layer, screen->redraws_flag, sync, /*enable=*/mode);
  ED_scene_fps_average_clear(scene);

  if (screen->animtimer) {
    wmTimer *wt = screen->animtimer;
    ScreenAnimData *sad = static_cast<ScreenAnimData *>(wt->customdata);

    sad->region = CTX_wm_region(C);
    sad->sfra = frame_before_loop_jump;
  }

  /* Send a fake mouse-move event so that the active button (the one the mouse hovers over) is
   * updated for the change in playback buttons (Pause button appearing, Reverse/Normal playback
   * buttons disappearing). */
  WM_event_add_mousemove(CTX_wm_window(C));

  return OPERATOR_FINISHED;
}

wmOperatorStatus ED_screen_animation_play(bContext *C, int sync, int mode)
{
  if (ED_screen_animation_playing(CTX_wm_manager(C))) {
    stop_playback(C);
    return OPERATOR_FINISHED;
  }

  return start_playback(C, sync, mode);
}

static wmOperatorStatus screen_animation_play_exec(bContext *C, wmOperator *op)
{
  int mode = BLR_boolean_get(op->ptr, "reverse") ? -1 : 1;
  int sync = -1;

  if (BLR_struct_property_is_set(op->ptr, "sync")) {
    sync = BLR_boolean_get(op->ptr, "sync");
  }

  const wmOperatorStatus status = ED_screen_animation_play(C, sync, mode);

  if (!ED_screen_animation_playing(CTX_wm_manager(C)) && !ED_undo_has_redo_step(C)) {
    /* Only pushing undo step when stopping playback so that there are no undo steps that seemingly
     * do nothing. Creating an undo step is important though, so that undoing an action right
     * after playback stop doesn't also change the current frame. See #144058. However adding an
     * undo step would remove any redo steps so we only do it when there are none. See #157688.*/
    ED_undo_grouped_push_op(C, op);
  }
  return status;
}

static void SCREEN_OT_animation_play(wmOperatorType *ot)
{
  PropertyRNA *prop;

  /* identifiers */
  ot->name = "Play Animation";
  ot->description = "Play animation";
  ot->idname = "SCREEN_OT_animation_play";

  /* API callbacks. */
  ot->exec = screen_animation_play_exec;

  ot->poll = operator_screenactive_norender;
  ot->undo_group = "Frame Change";

  prop = BLR_def_boolean(
      ot->srna, "reverse", false, "Play in Reverse", "Animation is played backwards");
  BLR_def_property_flag(prop, PROP_SKIP_SAVE);
  prop = BLR_def_boolean(ot->srna, "sync", false, "Sync", "Drop frames to maintain framerate");
  BLR_def_property_flag(prop, PROP_SKIP_SAVE);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Animation Pause Operator
 *
 * This operator exists because of a UI quirk in Blinder. The active button under the mouse is
 * stored & restored between redraws, so that the correct button is kept highlighted (among other
 * things). This storing & restoring is done based on the operator's idname.
 *
 * Since during playback the "Pause" button takes the place of the "Reverse Playback" and "Normal
 * Playback" buttons, and historically these were all three the same operator, Blinder would get
 * confused. Under certain conditions it would activate the "Normal Playback" button when the mouse
 * was over the "Reverse Playback" button. This is resolved by making the 'Pause' button its own
 * operator with its own idname.
 *
 * Additionally, a fake mouse event is sent to force Blinder to reevaluate which button is being
 * hovered. This only works when there's a difference in the hovered operator's idname though.
 * \{ */

static wmOperatorStatus screen_animation_pause_exec(bContext *C, wmOperator * /*op*/)
{
  bScreen *screen = ED_screen_animation_playing(CTX_wm_manager(C));
  if (!screen) {
    return OPERATOR_CANCELLED;
  }
  stop_playback(C);
  return OPERATOR_FINISHED;
}

static void SCREEN_OT_animation_pause(wmOperatorType *ot)
{
  /* Identifiers. */
  ot->name = "Pause Animation";
  ot->description = "Pause animation, stopping at the current frame";
  ot->idname = "SCREEN_OT_animation_pause";

  /* API callbacks. */
  ot->exec = screen_animation_pause_exec;
  ot->poll = ED_operator_screenactive;
  ot->flag = OPTYPE_UNDO_GROUPED;
  ot->undo_group = "Frame Change";
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Animation Cancel Operator
 * \{ */

static wmOperatorStatus screen_animation_cancel_exec(bContext *C, wmOperator *op)
{
  bScreen *screen = ED_screen_animation_playing(CTX_wm_manager(C));

  if (screen) {
    bool restore_start_frame = BLR_boolean_get(op->ptr, "restore_frame") && screen->animtimer;
    int frame;
    Scene *scene;
    if (restore_start_frame) {
      ScreenAnimData *sad = static_cast<ScreenAnimData *>(screen->animtimer->customdata);
      frame = sad->sfra;
      scene = sad->scene;
    }

    /* Stop playback */
    ED_screen_animation_play(C, 0, 0);
    if (restore_start_frame) {
      /* reset current frame and just send a notifier to deal with the rest */
      scene->r.cfra = frame;
      WM_event_add_notifier(C, NC_SCENE | ND_FRAME, scene);
    }
  }

  return OPERATOR_PASS_THROUGH;
}

static void SCREEN_OT_animation_cancel(wmOperatorType *ot)
{
  /* identifiers */
  ot->name = "Cancel Animation";
  ot->description = "Cancel animation, returning to the original frame";
  ot->idname = "SCREEN_OT_animation_cancel";

  /* API callbacks. */
  ot->exec = screen_animation_cancel_exec;

  ot->poll = ED_operator_screenactive;

  BLR_def_boolean(ot->srna,
                  "restore_frame",
                  true,
                  "Restore Frame",
                  "Restore the frame when animation was initialized");
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Region Alpha Blending Operator
 *
 * Implementation NOTE: a disappearing region needs at least 1 last draw with
 * 100% back-buffer texture over it - then triple buffer will clear it entirely.
 * This because flag #RGN_FLAG_HIDDEN is set in end - region doesn't draw at all then.
 *
 * \{ */

struct RegionAlphaInfo {
  ScrArea *area;
  ARegion *region, *child_region; /* other region */
  eRegion_Flag hidden;
};

#define TIMEOUT 0.22f
#define TIMESTEP (1.0f / 60.0f)

float ED_region_blend_alpha(ARegion *region)
{
  /* check parent too */
  if (region->runtime->regiontimer == nullptr &&
      (region->alignment & (RGN_SPLIT_PREV | RGN_ALIGN_HIDE_WITH_PREV)) && region->prev)
  {
    region = region->prev;
  }

  if (region->runtime->regiontimer) {
    RegionAlphaInfo *rgi = static_cast<RegionAlphaInfo *>(
        region->runtime->regiontimer->customdata);
    float alpha;

    alpha = float(region->runtime->regiontimer->time_duration) / TIMEOUT;
    /* makes sure the blend out works 100% - without area redraws */
    if (rgi->hidden) {
      alpha = 0.9f - TIMESTEP - alpha;
    }

    CLAMP(alpha, 0.0f, 1.0f);
    /* Quadratic ease-out: 1 - (1 - alpha)^2 == alpha * (2 - alpha). */
    const float alpha_easing = alpha * (2.0f - alpha);
    return alpha_easing;
  }
  return 1.0f;
}

void ED_region_blend_rect(ARegion *region, rcti *r_rect)
{
  *r_rect = region->winrct;
  const float alpha = ED_region_blend_alpha(region);
  if (alpha >= 1.0f) {
    return;
  }
  const float ofs_x = BLD_rcti_size_x(r_rect) * (1.0f - alpha);
  const float ofs_y = BLD_rcti_size_y(r_rect) * (1.0f - alpha);
  switch (RGN_ALIGN_ENUM_FROM_MASK(region->alignment)) {
    case RGN_ALIGN_RIGHT:
      r_rect->xmin += ofs_x;
      break;
    case RGN_ALIGN_LEFT:
      r_rect->xmax -= ofs_x;
      break;
    case RGN_ALIGN_TOP:
      r_rect->ymin += ofs_y;
      break;
    case RGN_ALIGN_BOTTOM:
      r_rect->ymax -= ofs_y;
      break;
    default:
      break;
  }
}

/**
 * Region-blend animations don't re-run area layout on every tick, so the cached
 * #ARegion::runtime::visible_rect of every region in the area needs to be invalidated on each
 * tick, the same way normal area resizing does, otherwise it stays stale for the whole
 * animation and anything positioned from #ED_region_visible_rect (navigate gizmos, lookdev
 * preview, etc.) won't look correct.
 */
static void region_blend_invalidate_visible_rect(ScrArea *area)
{
  for (ARegion &region_iter : area->regionbase) {
    region_iter.runtime->visible_rect = rcti{};
  }
}

/* assumes region has running region-blend timer */
static void region_blend_end(bContext *C, ARegion *region, const bool is_running)
{
  RegionAlphaInfo *rgi = static_cast<RegionAlphaInfo *>(region->runtime->regiontimer->customdata);

  /* always send redraw */
  ED_region_tag_redraw(region);
  if (rgi->child_region) {
    ED_region_tag_redraw(rgi->child_region);
  }

  /* if running timer was hiding, the flag toggle went wrong */
  if (is_running) {
    if (rgi->hidden) {
      rgi->region->flag &= ~RGN_FLAG_HIDDEN;
    }
  }
  else {
    if (rgi->hidden) {
      rgi->region->flag |= rgi->hidden;
      ED_area_init(C, CTX_wm_window(C), rgi->area);
    }
    /* area decoration needs redraw in end */
    ED_area_tag_redraw(rgi->area);
  }
  WM_event_timer_remove(CTX_wm_manager(C), nullptr, region->runtime->regiontimer); /* frees rgi */
  region->runtime->regiontimer = nullptr;
}
void ED_region_visibility_change_update_animated(bContext *C, ScrArea *area, ARegion *region)
{
  wmWindowManager *wm = CTX_wm_manager(C);
  wmWindow *win = CTX_wm_window(C);

  /* end running timer */
  if (region->runtime->regiontimer) {

    region_blend_end(C, region, true);
  }
  RegionAlphaInfo *rgi = MEM_new_zeroed<RegionAlphaInfo>("RegionAlphaInfo");

  rgi->hidden = region->flag & RGN_FLAG_HIDDEN;
  rgi->area = area;
  rgi->region = region;
  region->flag &= ~RGN_FLAG_HIDDEN;

  /* blend in, reinitialize regions because it got unhidden */
  if (rgi->hidden == 0) {
    ED_area_init(C, win, area);
  }
  else {
    ED_region_visibility_change_update_ex(C, area, region, true, false);
  }

  if (region->next) {
    if (region->next->alignment & (RGN_SPLIT_PREV | RGN_ALIGN_HIDE_WITH_PREV)) {
      rgi->child_region = region->next;
    }
  }

  /* new timer */
  region->runtime->regiontimer = WM_event_timer_add(wm, win, TIMERREGION, TIMESTEP);
  region->runtime->regiontimer->customdata = rgi;

  /* Ensure the first redraw already reflects the animation's starting alpha,
   * rather than one stale frame at the pre-animation state. */
  region_blend_invalidate_visible_rect(area);
  ED_area_tag_redraw(area);
}

/** \} */

/* -------------------------------------------------------------------- */
/** \name Space Context Cycle Operator
 * \{ */

static const EnumPropertyItem space_context_cycle_direction[] = {
    {SPACE_CONTEXT_CYCLE_PREV, "PREV", 0, "Previous", ""},
    {SPACE_CONTEXT_CYCLE_NEXT, "NEXT", 0, "Next", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

/** \} */

/* -------------------------------------------------------------------- */
/** \name Assigning Operator Types
 * \{ */

void ED_operatortypes_screen()
{
  /* Headless Blinder keeps spacedata cleanup, frame changes, and animation
   * playback. Desktop area/workspace/screenshot operators stay unregistered.
   * Undo/redo live in editors/undo/ed_undo.cc. */
  WM_operatortype_append(SCREEN_OT_spacedata_cleanup);

  WM_operatortype_append(SCREEN_OT_frame_offset);
  WM_operatortype_append(SCREEN_OT_frame_jump);
  WM_operatortype_append(SCREEN_OT_time_jump);
  WM_operatortype_append(SCREEN_OT_keyframe_jump);
  WM_operatortype_append(SCREEN_OT_marker_jump);

  WM_operatortype_append(SCREEN_OT_animation_step);
  WM_operatortype_append(SCREEN_OT_animation_play);
  WM_operatortype_append(SCREEN_OT_animation_pause);
  WM_operatortype_append(SCREEN_OT_animation_cancel);
}

static bool blend_file_drop_poll(bContext * /*C*/, wmDrag *drag, const wmEvent * /*event*/)
{
  if (drag->type == WM_DRAG_PATH) {
    const eFileSel_File_Types file_type = eFileSel_File_Types(WM_drag_get_path_file_type(drag));
    if (ELEM(file_type, FILE_TYPE_BLENDER, FILE_TYPE_BLENDER_BACKUP)) {
      return true;
    }
  }
  return false;
}

static void blend_file_drop_copy(bContext * /*C*/, wmDrag *drag, wmDropBox *drop)
{
  /* copy drag path to properties */
  BLR_string_set(drop->ptr, "filepath", WM_drag_get_single_path(drag));
}

static bool screen_drop_scene_poll(bContext *C, wmDrag *drag, const wmEvent * /*event*/)
{
  /* Make sure we're dropping the scene outside the asset browser. */
  SpaceFile *sfile = CTX_wm_space_file(C);
  if (sfile && ED_fileselect_is_asset_browser(sfile)) {
    return false;
  }
  return WM_drag_is_ID_type(drag, ID_SCE);
}

static void screen_drop_scene_copy(bContext *C, wmDrag *drag, wmDropBox *drop)
{
  ID *id = WM_drag_get_local_ID_or_import_from_asset(C, drag, ID_SCE);
  if (id) {
    BLR_int_set(drop->ptr, "session_uid", int(id->session_uid));
  }
}

static std::string screen_drop_scene_tooltip(bContext * /*C*/,
                                             wmDrag *drag,
                                             const int /*xy*/
                                                 [2],
                                             wmDropBox * /*drop*/)
{
  const std::string dragged_scene_name = WM_drag_get_item_name(drag);
  wmDragAsset *asset_drag = WM_drag_get_asset_data(drag, ID_SCE);
  if (asset_drag) {
    switch (asset_drag->import_settings.method) {
      case ASSET_IMPORT_LINK:
        return fmt::format(fmt::runtime(TIP_("Link {}")), dragged_scene_name);
      case ASSET_IMPORT_PACK:
        return fmt::format(fmt::runtime(TIP_("Pack {}")), dragged_scene_name);
      case ASSET_IMPORT_APPEND:
        return fmt::format(fmt::runtime(TIP_("Append {}")), dragged_scene_name);
      case ASSET_IMPORT_APPEND_REUSE:
        return fmt::format(fmt::runtime(TIP_("Append (Reuse) {}")), dragged_scene_name);
    }
  }
  return fmt::format(fmt::runtime(TIP_("Set {} as active")), dragged_scene_name);
}

void ED_keymap_screen(wmKeyConfig *keyconf)
{
  /* Screen Editing ------------------------------------------------ */
  WM_keymap_ensure(keyconf, "Screen Editing", SPACE_EMPTY, RGN_TYPE_WINDOW);

  /* Screen General ------------------------------------------------ */
  WM_keymap_ensure(keyconf, "Screen", SPACE_EMPTY, RGN_TYPE_WINDOW);

  /* Anim Playback ------------------------------------------------ */
  WM_keymap_ensure(keyconf, "Frames", SPACE_EMPTY, RGN_TYPE_WINDOW);

  /* dropbox for entire window */
  ListBaseT<wmDropBox> *lb = WM_dropboxmap_find("Window", SPACE_EMPTY, RGN_TYPE_WINDOW);
  WM_dropbox_add(
      lb, "WM_OT_drop_blend_file", blend_file_drop_poll, blend_file_drop_copy, nullptr, nullptr);
  WM_dropbox_add(
      lb, "UI_OT_drop_color", ui::drop_color_poll, ui::drop_color_copy, nullptr, nullptr);
  WM_dropbox_add(lb,
                 "SCENE_OT_drop_scene_asset",
                 screen_drop_scene_poll,
                 screen_drop_scene_copy,
                 WM_drag_free_imported_drag_ID,
                 screen_drop_scene_tooltip);

}

/** \} */

}  // namespace blinder
