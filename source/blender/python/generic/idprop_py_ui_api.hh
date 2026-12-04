/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pygen
 */

#pragma once

#include <Python.h>

namespace blinder {

struct IDProperty;

extern PyTypeObject BLPy_IDPropertyUIManager_Type;

struct BLPy_IDPropertyUIManager {
  PyObject_HEAD
  IDProperty *property;
};

void IDPropertyUIData_Init_Types();

}  // namespace blinder
