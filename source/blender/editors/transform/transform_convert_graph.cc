/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup edtransform
 *
 * Graph editor transform is unused in headless Blinder. Animation evaluation
 * still runs through F-Curves, actions, and NLA.
 */

#include "transform.hh"
#include "transform_convert.hh"

namespace blinder::ed::transform {

static void createTransGraphEditData(bContext * /*C*/, TransInfo * /*t*/) {}
static void recalcData_graphedit(TransInfo * /*t*/) {}
static void special_aftertrans_update__graph(bContext * /*C*/, TransInfo * /*t*/) {}

TransConvertTypeInfo TransConvertType_Graph = {
    /*flags*/ (T_POINTS | T_2D_EDIT),
    /*create_trans_data*/ createTransGraphEditData,
    /*recalc_data*/ recalcData_graphedit,
    /*special_aftertrans_update*/ special_aftertrans_update__graph,
};

}  // namespace blinder::ed::transform
