/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 */

#pragma once

#include <Python.h>

struct CLG_LogRef;

namespace blinder {

struct bContext;

/** Creates the `blinder` module and adds it to `sys.modules` for importing. */
void BLPy_init_modules(bContext *C);

extern PyObject *bpy_package_py;

/* `bpy_interface_atexit.cc` */

void BPY_atexit_register();
void BPY_atexit_unregister();

extern CLG_LogRef *BPY_LOG_RNA;
extern CLG_LogRef *BPY_LOG_INTERFACE;

}  // namespace blinder
