/* SPDX-FileCopyrightText: 2007 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 *
 * Headless splash-screen operator stubs and project splash image helpers.
 */

#include <algorithm>
#include <string>

#include "BLD_math_vector_types.hh"
#include "BLD_utildefines.hh"

#include "BLK_blender_project.hh"

#include "IMB_imbuf.hh"
#include "IMB_imbuf_types.hh"

#include "WM_api.hh"
#include "WM_types.hh"

#include "wm.hh"

namespace blinder {

static wmOperatorStatus wm_splash_agent_unused_invoke(bContext * /*C*/,
                                                      wmOperator * /*op*/,
                                                      const wmEvent * /*event*/)
{
  return OPERATOR_CANCELLED;
}

void WM_OT_splash(wmOperatorType *ot)
{
  ot->name = "Splash Screen";
  ot->idname = "WM_OT_splash";
  ot->description = "Open the splash screen with release info";
  ot->invoke = wm_splash_agent_unused_invoke;
  ot->poll = WM_operator_winactive;
}

void WM_OT_splash_about(wmOperatorType *ot)
{
  ot->name = "About Blinder";
  ot->idname = "WM_OT_splash_about";
  ot->description = "Open a window with information about Blinder";
  ot->invoke = wm_splash_agent_unused_invoke;
  ot->poll = WM_operator_winactive;
}

std::string WM_project_splash_image_filepath(const Main *bmain)
{
  return BLK_blender_project_read_callback(
      bmain, [](const bke::BlenderProject *project) -> std::string {
        if (project == nullptr || project->get_splash_image_path().is_empty()) {
          return "";
        }
        return BLK_blender_project_path_resolve(project->get_splash_image_path(), *project);
      });
}

ImBuf *WM_project_splash_image_load(const StringRefNull filepath,
                                    const int width,
                                    const bool add_logo)
{
  if (filepath.is_empty() || width <= 0) {
    return nullptr;
  }

  ImBuf *ibuf = IMB_load_image_from_filepath(filepath.c_str(), ImBufFlags::ByteData);
  if (ibuf == nullptr) {
    return nullptr;
  }

  if (ibuf->byte_data() == nullptr) {
    IMB_byte_from_float(ibuf);
    IMB_free_float_pixels(ibuf);
  }
  if (ibuf->byte_data() == nullptr || ibuf->x <= 0 || ibuf->y <= 0) {
    IMB_freeImBuf(ibuf);
    return nullptr;
  }

  ibuf->color_mode = ImColorMode::RGBA;
  ibuf->channels = 4;

  const int2 size(ibuf->x, ibuf->y);
  const int2 crop_size(std::min(size.x, size.y * 2), std::max(std::min(size.y, size.x / 2), 1));
  if (crop_size != size) {
    IMB_crop(ibuf, (size - crop_size) / 2, crop_size);
  }

  const int height = std::max(width / 2, 1);
  if (width != ibuf->x || height != ibuf->y) {
    IMB_scale(ibuf, width, height, IMBScaleFilter::Box, false);
  }

  UNUSED_VARS(add_logo);
  return ibuf;
}

}  // namespace blinder
