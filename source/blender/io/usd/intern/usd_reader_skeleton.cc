/* SPDX-FileCopyrightText: 2021 NVIDIA Corporation. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "usd_reader_skeleton.hh"
#include "usd_skel_convert.hh"

#include "BLK_armature.hh"
#include "BLK_object.hh"

#include "BLD_armature_types.h"
#include "BLD_object_types.h"

namespace blinder::io::usd {

void USDSkeletonReader::create_object(Main *bmain)
{
  bArmature *arm = BLK_armature_add(bmain, name_.c_str());

  object_ = BLK_object_add_only_object(bmain, OB_ARMATURE, name_.c_str());
  object_->data = id_cast<ID *>(arm);
}

void USDSkeletonReader::read_object_data(Main *bmain, const pxr::UsdTimeCode time)
{
  if (!object_ || !object_->data) {
    return;
  }

  import_skeleton(bmain, object_, skel_, reports());

  USDXformReader::read_object_data(bmain, time);
}

}  // namespace blinder::io::usd
