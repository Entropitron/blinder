/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 */

namespace blinder {

struct Main;

namespace bke::greasepencil::convert {

/**
 * Drop legacy grease pencil objects. Annotations stay.
 * The headless pipeline does not convert or evaluate grease pencil.
 */
void drop_legacy_main(Main &bmain);

}  // namespace bke::greasepencil::convert
}  // namespace blinder
