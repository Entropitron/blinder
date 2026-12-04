/* SPDX-FileCopyrightText: 2011-2022 Blender Foundation
 *
 * SPDX-License-Identifier: Apache-2.0 */

#pragma once

namespace blinder {
struct Scene;
struct UserDef;
}  // namespace blinder

#include "device/device.h"

CCL_NAMESPACE_BEGIN

/* Get number of threads to use for rendering. */
int blender_device_threads(blinder::Scene &b_scene);

/* Convert Blinder settings to device specification. In addition, preferences_device contains the
 * device chosen in Cycles global preferences, which is useful for the denoiser device selection.
 */
DeviceInfo blender_device_info(blinder::UserDef &b_preferences,
                               blinder::Scene &b_scene,
                               bool background,
                               bool preview,
                               DeviceInfo &preferences_device);

CCL_NAMESPACE_END
