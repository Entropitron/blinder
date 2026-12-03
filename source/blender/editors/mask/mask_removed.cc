/* SPDX-FileCopyrightText: 2026 Blinder Contributors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edmask
 *
 * Mask editing was removed. Transform still asks whether a mask can be
 * edited; those checks report that it cannot.
 */

#include "ED_mask.hh"

#include "WM_types.hh"

namespace blender {

bool ED_maskedit_poll(bContext * /*C*/)
{
  return false;
}
bool ED_maskedit_visible_splines_poll(bContext * /*C*/)
{
  return false;
}
bool ED_maskedit_mask_poll(bContext * /*C*/)
{
  return false;
}
bool ED_maskedit_mask_visible_splines_poll(bContext * /*C*/)
{
  return false;
}

void ED_mask_deselect_all(const bContext * /*C*/) {}
void ED_operatortypes_mask() {}
void ED_keymap_mask(wmKeyConfig * /*keyconf*/) {}
void ED_operatormacros_mask() {}

void ED_mask_get_size(ScrArea * /*area*/, int *r_width, int *r_height)
{
  *r_width = 0;
  *r_height = 0;
}
void ED_mask_zoom(ScrArea * /*area*/, ARegion * /*region*/, float *r_zoomx, float *r_zoomy)
{
  *r_zoomx = 1.0f;
  *r_zoomy = 1.0f;
}
void ED_mask_get_aspect(ScrArea * /*area*/, ARegion * /*region*/, float *r_aspx, float *r_aspy)
{
  *r_aspx = 1.0f;
  *r_aspy = 1.0f;
}
void ED_mask_pixelspace_factor(ScrArea * /*area*/,
                               ARegion * /*region*/,
                               float *r_scalex,
                               float *r_scaley)
{
  *r_scalex = 1.0f;
  *r_scaley = 1.0f;
}
void ED_mask_mouse_pos(ScrArea * /*area*/, ARegion * /*region*/, const int /*mval*/[2], float r_co[2])
{
  r_co[0] = r_co[1] = 0.0f;
}
void ED_mask_point_pos(ScrArea * /*area*/,
                       ARegion * /*region*/,
                       float x,
                       float y,
                       float *r_x,
                       float *r_y)
{
  *r_x = x;
  *r_y = y;
}
void ED_mask_point_pos__reverse(ScrArea * /*area*/,
                                ARegion * /*region*/,
                                float x,
                                float y,
                                float *r_x,
                                float *r_y)
{
  *r_x = x;
  *r_y = y;
}
void ED_mask_cursor_location_get(ScrArea * /*area*/, float cursor[2])
{
  cursor[0] = cursor[1] = 0.0f;
}
bool ED_mask_selected_minmax(const bContext * /*C*/,
                             float /*min*/[2],
                             float /*max*/[2],
                             bool /*handles_as_knot*/,
                             bool /*handles_as_knot_selected_only*/)
{
  return false;
}
void ED_mask_center_from_pivot_ex(const bContext * /*C*/,
                                  ScrArea * /*area*/,
                                  char /*mode*/,
                                  bool /*handles_as_knot_selected_only*/,
                                  float r_center[2],
                                  bool *r_has_select)
{
  r_center[0] = r_center[1] = 0.0f;
  if (r_has_select) {
    *r_has_select = false;
  }
}

void ED_mask_draw_region(Depsgraph * /*depsgraph*/,
                         Mask * /*mask*/,
                         ARegion * /*region*/,
                         bool /*show_overlays*/,
                         MaskDrawFlag /*draw_flag*/,
                         MaskDrawType /*draw_type*/,
                         MaskOverlayMode /*overlay_mode*/,
                         float /*blend_factor*/,
                         int /*width_i*/,
                         int /*height_i*/,
                         float /*aspx*/,
                         float /*aspy*/,
                         bool /*do_scale_applied*/,
                         bool /*do_draw_cb*/,
                         float /*stabmat*/[4][4],
                         const bContext * /*C*/)
{
}
void ED_mask_draw_frames(Mask * /*mask*/, ARegion * /*region*/, int /*cfra*/, int /*sfra*/, int /*efra*/)
{
}

void ED_mask_layer_shape_auto_key(const bContext * /*C*/, MaskLayer * /*mask_layer*/, int /*frame*/)
{
}
bool ED_mask_layer_shape_auto_key_all(const bContext * /*C*/, Mask * /*mask*/, int /*frame*/)
{
  return false;
}
bool ED_mask_layer_shape_auto_key_select(const bContext * /*C*/, Mask * /*mask*/, int /*frame*/)
{
  return false;
}

bool ED_masklayer_frames_looper(MaskLayer * /*mask_layer*/,
                                Scene * /*scene*/,
                                bool (* /*mask_layer_shape_cb*/)(MaskLayerShape *, Scene *))
{
  return false;
}
void ED_masklayer_make_cfra_list(MaskLayer * /*mask_layer*/,
                                 ListBaseT<CfraElem> * /*elems*/,
                                 bool /*onlysel*/)
{
}
bool ED_masklayer_frame_select_check(const MaskLayer * /*mask_layer*/)
{
  return false;
}
void ED_masklayer_frame_select_set(MaskLayer * /*mask_layer*/, short /*mode*/) {}
void ED_masklayer_frames_select_box(MaskLayer * /*mask_layer*/,
                                    float /*min*/,
                                    float /*max*/,
                                    short /*select_mode*/)
{
}
void ED_masklayer_frames_select_region(KeyframeEditData * /*ked*/,
                                       MaskLayer * /*mask_layer*/,
                                       short /*tool*/,
                                       short /*select_mode*/)
{
}
void ED_mask_select_frames(MaskLayer * /*mask_layer*/, short /*select_mode*/) {}
void ED_mask_select_frame(MaskLayer * /*mask_layer*/, int /*selx*/, short /*select_mode*/) {}
bool ED_masklayer_frames_delete(Main * /*main*/, MaskLayer * /*mask_layer*/)
{
  return false;
}
bool ED_masklayer_frames_duplicate(Main * /*main*/, MaskLayer * /*mask_layer*/)
{
  return false;
}
void ED_masklayer_snap_frames(MaskLayer * /*mask_layer*/, Scene * /*scene*/, short /*mode*/) {}

}  // namespace blender
