/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup DNA
 */

#pragma once

namespace blinder::dna {

/**
 * Each DNA struct has an integer identifier which is unique within a specific Blinder build, but
 * not necessarily across different builds. The identifier can be used to index into
 * `SDNA.structs`.
 */
template<typename T> int sdna_struct_id_get();

/**
 * The maximum identifier that will be returned by #sdna_struct_id_get in this Blinder build.
 */
int sdna_struct_id_get_max();

}  // namespace blinder::dna
