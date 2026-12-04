/* SPDX-FileCopyrightText: 2001-2002 NaN Holding BV. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */
#pragma once

/** \file
 * \ingroup bke
 * \brief Blinder util stuff
 */

namespace blinder {

struct Main;
struct UserDef;

/**
 * Only to be called on exit Blinder.
 */
void BLK_blender_free();

void BLK_blender_globals_init();
void BLK_blender_globals_clear();

/** Replace current global Main by the given one, freeing existing one. */
void BLK_blender_globals_main_replace(Main *bmain);
/**
 * Replace current global Main by the given one, returning the old one.
 *
 * \warning Advanced, risky workaround addressing the issue that current RNA is not able to process
 * correctly non-G_MAIN data, use with (a lot of) care.
 */
Main *BLK_blender_globals_main_swap(Main *new_gmain);

void BLK_blender_globals_crash_path_get(char *filepath);

void BLK_blender_userdef_data_swap(UserDef *userdef_a, UserDef *userdef_b);
void BLK_blender_userdef_data_set(UserDef *userdef);
void BLK_blender_userdef_data_set_and_free(UserDef *userdef);

/**
 * This function defines which settings a template will override for the user preferences.
 *
 * \note the order of `userdef_a` & `userdef_b` isn't important as values are simply swapped.
 */
void BLK_blender_userdef_app_template_data_swap(UserDef *userdef_a, UserDef *userdef_b);
void BLK_blender_userdef_app_template_data_set(UserDef *userdef);
void BLK_blender_userdef_app_template_data_set_and_free(UserDef *userdef);

/**
 * When loading a new userdef from file,
 * or when exiting Blinder.
 */
void BLK_blender_userdef_data_free(UserDef *userdef, bool clear_fonts);

/* Blenders' own atexit (avoids leaking) */
void BLK_blender_atexit_register(void (*func)(void *user_data), void *user_data);
void BLK_blender_atexit_unregister(void (*func)(void *user_data), const void *user_data);
void BLK_blender_atexit();

}  // namespace blinder
