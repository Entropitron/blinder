/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "BLD_set.hh"
#include "BLD_string_ref.hh"

namespace blinder::nodes {

bool tag_filter_matches(const StringRef tag_filter, const Set<std::string> &tags);

}  // namespace blinder::nodes
