/* SPDX-FileCopyrightText: 2021 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup draw_engine
 */

#pragma once

#include "BLD_camera_types.h"
#include "BLD_image_types.h"
#include "BLD_scene_types.h"

#include "BLI_math_vector_c.hh"

#include "IMB_imbuf_types.hh"

#include "BLK_image.hh"
#include "BLK_image_gpu.hh"

#include "DRW_render.hh"

#include "image_shader_shared.hh"
#include "image_space.hh"

namespace blinder::image_engine {

struct ShaderParameters {
  eImageDrawFlags flags = IMAGE_DRAW_FLAG_DEFAULT;
  float4 shuffle;
  float2 far_near;
  bool use_premul_alpha = false;

  void update(AbstractSpaceAccessor *space,
              const Scene *scene,
              blinder::Image *image,
              ImBuf *image_buffer)
  {
    flags = IMAGE_DRAW_FLAG_DEFAULT;
    shuffle = float4(1.0f);
    far_near = float2(100.0f, 0.0f);

    use_premul_alpha = BLK_image_has_gpu_texture_premultiplied_alpha(image, image_buffer);

    if (scene->camera && scene->camera->type == OB_CAMERA) {
      const Camera &camera = DRW_object_get_data_for_drawing<const Camera>(*scene->camera);
      far_near = float2(camera.clip_end, camera.clip_start);
    }
    space->get_shader_parameters(*this, image_buffer);
  }
};

}  // namespace blinder::image_engine
