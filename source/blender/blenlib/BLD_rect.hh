/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bli
 */

#include "BLD_compiler_compat.hh"
#include "BLD_sys_types.hh" /* bool */
#include "BLD_vec_types.h"

namespace blinder {

struct rctf;
struct rcti;

/**
 * Determine if a `rect` is empty.
 * An empty `rect` is one with a zero (or negative) width or height.
 *
 * \return True if \a rect is empty.
 */
bool BLD_rcti_is_empty(const struct rcti *rect);
bool BLD_rctf_is_empty(const struct rctf *rect);
void BLD_rctf_init(struct rctf *rect, float xmin, float xmax, float ymin, float ymax);
void BLD_rcti_init(struct rcti *rect, int xmin, int xmax, int ymin, int ymax);
/**
 * Check if X-min and Y-min are less than or equal to X-max and Y-max, respectively.
 * If this returns false, #BLD_rctf_sanitize() can be called to address this.
 *
 * This is not a hard constraint or invariant for rectangles, in some cases it may be useful to
 * have max < min. Usually this is what you'd want though.
 */
bool BLD_rctf_is_valid(const struct rctf *rect);
bool BLD_rcti_is_valid(const struct rcti *rect);
/**
 * Ensure X-min and Y-min are less than or equal to X-max and Y-max, respectively.
 */
void BLD_rctf_sanitize(struct rctf *rect);
void BLD_rcti_sanitize(struct rcti *rect);
void BLD_rctf_init_pt_radius(struct rctf *rect, const float xy[2], float size);
void BLD_rcti_init_pt_radius(struct rcti *rect, const int xy[2], int size);
void BLD_rcti_init_minmax(struct rcti *rect);
void BLD_rctf_init_minmax(struct rctf *rect);
void BLD_rcti_do_minmax_v(struct rcti *rect, const int xy[2]);
void BLD_rctf_do_minmax_v(struct rctf *rect, const float xy[2]);
void BLD_rcti_do_minmax_rcti(struct rcti *rect, const struct rcti *other);

/**
 * Given 2 rectangles, transform a point from one to another.
 */
void BLD_rctf_transform_pt_v(const rctf *dst,
                             const rctf *src,
                             float xy_dst[2],
                             const float xy_src[2]);
/**
 * Calculate a 4x4 matrix representing the transformation between two rectangles.
 *
 * \note Multiplying a vector by this matrix does *not*
 * give the same value as #BLD_rctf_transform_pt_v.
 */
void BLD_rctf_transform_calc_m4_pivot_min_ex(
    const rctf *dst, const rctf *src, float matrix[4][4], uint x, uint y);
void BLD_rctf_transform_calc_m4_pivot_min(const rctf *dst, const rctf *src, float matrix[4][4]);
void BLD_rctf_transform_calc_m3_pivot_min(const rctf *dst, const rctf *src, float matrix[3][3]);

void BLD_rctf_translate(struct rctf *rect, float x, float y);
void BLD_rcti_translate(struct rcti *rect, int x, int y);
void BLD_rctf_mul(struct rctf *rect, float factor);
void BLD_rcti_mul(struct rcti *rect, int factor);
void BLD_rcti_recenter(struct rcti *rect, int x, int y);
void BLD_rctf_recenter(struct rctf *rect, float x, float y);
void BLD_rcti_resize(struct rcti *rect, int x, int y);
/**
 * Change width & height around the central X location.
 */
void BLD_rcti_resize_x(struct rcti *rect, int x);
/**
 * Change width & height around the central Y location.
 */
void BLD_rcti_resize_y(struct rcti *rect, int y);
void BLD_rcti_pad(struct rcti *rect, int pad_x, int pad_y);
void BLD_rctf_pad(struct rctf *rect, float pad_x, float pad_y);
void BLD_rctf_resize(struct rctf *rect, float x, float y);
void BLD_rctf_resize_x(struct rctf *rect, float x);
void BLD_rctf_resize_y(struct rctf *rect, float y);
void BLD_rcti_scale(rcti *rect, float scale);
void BLD_rctf_scale(rctf *rect, float scale);
void BLD_rctf_pad_y(struct rctf *rect, float boundary_size, float pad_min, float pad_max);
void BLD_rctf_interp(struct rctf *rect,
                     const struct rctf *rect_a,
                     const struct rctf *rect_b,
                     float fac);
// void BLD_rcti_interp(struct rctf *rect, struct rctf *rect_a, struct rctf *rect_b, float fac);
bool BLD_rctf_clamp_pt_v(const struct rctf *rect, float xy[2]);
bool BLD_rcti_clamp_pt_v(const struct rcti *rect, int xy[2]);
/**
 * Clamp \a rect within \a rect_bounds, setting \a r_xy to the offset.
 *
 * Keeps the top left corner within the bounds, which for user interface
 * elements is typically where the most important information is.
 *
 * \return true if a change is made.
 */
bool BLD_rctf_clamp(struct rctf *rect, const struct rctf *rect_bounds, float r_xy[2]);
bool BLD_rcti_clamp(struct rcti *rect, const struct rcti *rect_bounds, int r_xy[2]);
bool BLD_rctf_compare(const struct rctf *rect_a, const struct rctf *rect_b, float limit);
bool BLD_rcti_compare(const struct rcti *rect_a, const struct rcti *rect_b);
bool BLD_rctf_isect(const struct rctf *src1, const struct rctf *src2, struct rctf *dest);
bool BLD_rcti_isect(const struct rcti *src1, const struct rcti *src2, struct rcti *dest);
bool BLD_rctf_isect_rect_x(const struct rctf *src1, const struct rctf *src2, float range_x[2]);
bool BLD_rctf_isect_rect_y(const struct rctf *src1, const struct rctf *src2, float range_y[2]);
bool BLD_rcti_isect_rect_x(const struct rcti *src1, const struct rcti *src2, int range_x[2]);
bool BLD_rcti_isect_rect_y(const struct rcti *src1, const struct rcti *src2, int range_y[2]);
bool BLD_rcti_isect_x(const rcti *rect, int x);
bool BLD_rcti_isect_y(const rcti *rect, int y);
bool BLD_rcti_isect_pt(const struct rcti *rect, int x, int y);
bool BLD_rcti_isect_pt_v(const struct rcti *rect, const int xy[2]);
bool BLD_rctf_isect_x(const rctf *rect, float x);
bool BLD_rctf_isect_y(const rctf *rect, float y);
bool BLD_rctf_isect_pt(const struct rctf *rect, float x, float y);
bool BLD_rctf_isect_pt_v(const struct rctf *rect, const float xy[2]);
/**
 * \returns shortest distance from \a rect to x (0 if inside)
 */
int BLD_rcti_length_x(const rcti *rect, int x);
/**
 * \returns shortest distance from \a rect to y (0 if inside)
 */
int BLD_rcti_length_y(const rcti *rect, int y);
float BLD_rctf_length_x(const rctf *rect, float x);
float BLD_rctf_length_y(const rctf *rect, float y);
bool BLD_rcti_isect_segment(const struct rcti *rect, const int s1[2], const int s2[2]);
bool BLD_rctf_isect_segment(const struct rctf *rect, const float s1[2], const float s2[2]);
bool BLD_rcti_isect_circle(const struct rcti *rect, const float xy[2], float radius);
bool BLD_rctf_isect_circle(const struct rctf *rect, const float xy[2], float radius);
bool BLD_rcti_inside_rcti(const rcti *rct_a, const rcti *rct_b);
/**
 * is \a rct_b inside \a rct_a
 */
bool BLD_rctf_inside_rctf(const rctf *rct_a, const rctf *rct_b);
void BLD_rcti_union(struct rcti *rct_a, const struct rcti *rct_b);
void BLD_rctf_union(struct rctf *rct_a, const struct rctf *rct_b);
void BLD_rctf_union_x(struct rctf *rct, float x);
void BLD_rctf_union_y(struct rctf *rct, float y);
void BLD_rcti_rctf_copy(struct rcti *dst, const struct rctf *src);
void BLD_rctf_rcti_copy(struct rctf *dst, const struct rcti *src);
void BLD_rcti_rctf_copy_floor(struct rcti *dst, const struct rctf *src);
void BLD_rcti_rctf_copy_round(struct rcti *dst, const struct rctf *src);

/**
 * Clamps the given segment to be within the rectangle.
 *
 * \return False when no part of the segment is within the rectangle, in which case the s1 and s2
 * values should be ignored.
 */
bool BLD_rctf_clamp_segment(const struct rctf *rect, float s1[2], float s2[2]);

/**
 * Expand the rectangle to fit a rotated \a src.
 */
void BLD_rctf_rotate_expand(rctf *dst, const rctf *src, float angle);

/**
 * Rotate \a src around \a pivot and expand the rectangle to fit the result.
 */
void BLD_rctf_rotate_expand_around(rctf *dst, const rctf *src, const float pivot[2], float angle);

void print_rctf(const char *str, const struct rctf *rect);
void print_rcti(const char *str, const struct rcti *rect);

#define print_rctf_id(rect) print_rctf(STRINGIFY(rect), rect)
#define print_rcti_id(rect) print_rcti(STRINGIFY(rect), rect)

BLD_INLINE float BLD_rcti_cent_x_fl(const struct rcti *rct)
{
  return float(rct->xmin + rct->xmax) / 2.0f;
}
BLD_INLINE float BLD_rcti_cent_y_fl(const struct rcti *rct)
{
  return float(rct->ymin + rct->ymax) / 2.0f;
}
BLD_INLINE int BLD_rcti_cent_x(const struct rcti *rct)
{
  return (rct->xmin + rct->xmax) / 2;
}
BLD_INLINE int BLD_rcti_cent_y(const struct rcti *rct)
{
  return (rct->ymin + rct->ymax) / 2;
}
BLD_INLINE float BLD_rctf_cent_x(const struct rctf *rct)
{
  return (rct->xmin + rct->xmax) / 2.0f;
}
BLD_INLINE float BLD_rctf_cent_y(const struct rctf *rct)
{
  return (rct->ymin + rct->ymax) / 2.0f;
}

BLD_INLINE int BLD_rcti_size_x(const struct rcti *rct)
{
  return (rct->xmax - rct->xmin);
}
BLD_INLINE int BLD_rcti_size_y(const struct rcti *rct)
{
  return (rct->ymax - rct->ymin);
}
BLD_INLINE float BLD_rctf_size_x(const struct rctf *rct)
{
  return (rct->xmax - rct->xmin);
}
BLD_INLINE float BLD_rctf_size_y(const struct rctf *rct)
{
  return (rct->ymax - rct->ymin);
}

}  // namespace blinder
