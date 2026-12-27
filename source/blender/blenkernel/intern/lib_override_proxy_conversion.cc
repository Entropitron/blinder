/* SPDX-FileCopyrightText: 2016 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include "BLK_lib_override.hh"

namespace blinder {

bool BLK_lib_override_library_proxy_convert(Main * /*bmain*/,
                                            Scene * /*scene*/,
                                            ViewLayer * /*view_layer*/,
                                            Object * /*ob_proxy*/)
{
  return false;
}

void BLK_lib_override_library_main_proxy_convert(Main * /*bmain*/,
                                                 BlendFileReadReport * /*reports*/)
{
}

}  // namespace blinder
