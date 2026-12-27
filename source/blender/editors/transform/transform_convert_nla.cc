/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edtransform
 *
 * NLA editor transform is unused in headless Blinder. NLA evaluation stays in
 * the animation system.
 */

#include "transform.hh"
#include "transform_convert.hh"

namespace blinder::ed::transform {

static void createTransNlaData(bContext * /*C*/, TransInfo * /*t*/) {}
static void recalcData_nla(TransInfo * /*t*/) {}
static void special_aftertrans_update__nla(bContext * /*C*/, TransInfo * /*t*/) {}

TransConvertTypeInfo TransConvertType_NLA = {
    /*flags*/ (T_POINTS | T_2D_EDIT),
    /*create_trans_data*/ createTransNlaData,
    /*recalc_data*/ recalcData_nla,
    /*special_aftertrans_update*/ special_aftertrans_update__nla,
};

}  // namespace blinder::ed::transform
