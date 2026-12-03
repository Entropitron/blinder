/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/** \file
 * \ingroup bke
 */

namespace blinder {

struct CBData;
struct ColorBand;
struct IDTypeForeachColorFunctionCallback;

/** #ColorBand.data length. */
#define MAXCOLORBAND 32

void BLK_colorband_init(ColorBand *coba, bool rangetype);
void BLK_colorband_init_from_table_rgba(ColorBand *coba,
                                        const float (*array)[4],
                                        int array_len,
                                        bool filter_samples);
ColorBand *BLK_colorband_add(bool rangetype);
bool BLK_colorband_evaluate(const ColorBand *coba, float in, float out[4]);
void BLK_colorband_evaluate_table_rgba(const ColorBand *coba, float **array, int *size);
CBData *BLK_colorband_element_add(ColorBand *coba, float position);
bool BLK_colorband_element_remove(ColorBand *coba, int index);
void BLK_colorband_update_sort(ColorBand *coba);
void BLK_colorband_foreach_working_space_color(ColorBand *coba,
                                               const IDTypeForeachColorFunctionCallback &fn);

}  // namespace blinder
