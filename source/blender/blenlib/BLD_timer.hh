/* SPDX-FileCopyrightText: 2018 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BLD_sys_types.hh"

namespace blinder {

/** \file
 * \ingroup bli
 */

/**
 * \return A value of:
 * - <  0: the timer will be removed.
 * - >= 0: the timer will be called again in this number of seconds.
 */
typedef double (*BLD_timer_func)(uintptr_t uuid, void *user_data);
typedef void (*BLD_timer_data_free)(uintptr_t uuid, void *user_data);

/* `func(...) < 0`: The timer will be removed.
 * `func(...) >= 0`: The function will be called again in that many seconds. */
void BLD_timer_register(uintptr_t uuid,
                        BLD_timer_func func,
                        void *user_data,
                        BLD_timer_data_free user_data_free,
                        double first_interval,
                        bool persistent);

bool BLD_timer_is_registered(uintptr_t uuid);

/** Returns False when the timer does not exist (anymore). */
bool BLD_timer_unregister(uintptr_t uuid);

/** Execute all registered functions that are due. */
void BLD_timer_execute();

void BLD_timer_free();

/* This function is to be called next to BLK_CB_EVT_LOAD_PRE, to make sure the module
 * is properly configured for the new file. */
void BLD_timer_on_file_load();

}  // namespace blinder
