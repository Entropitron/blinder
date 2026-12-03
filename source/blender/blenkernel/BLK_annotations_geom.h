/* SPDX-FileCopyrightText: 2008 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 */

namespace blinder {

struct bGPDstroke;
struct bGPdata;

/* Stroke geometry utilities. */

/**
 * Recalc all internal geometry data for the stroke
 * \param gpd: Annotation data-block
 * \param gps: Annotation stroke
 */
void BLK_annotation_stroke_geometry_update(struct bGPdata *gpd, struct bGPDstroke *gps);

}  // namespace blinder
