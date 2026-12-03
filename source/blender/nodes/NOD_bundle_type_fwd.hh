/* SPDX-FileCopyrightText: 2026 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup nodes
 */

#pragma once

#include <memory>

namespace blinder::nodes {
class FlatBundleType;
class NestedBundleType;
class BundleType;

using FlatBundleTypePtr = std::shared_ptr<const FlatBundleType>;
using NestedBundleTypePtr = std::shared_ptr<const NestedBundleType>;

}  // namespace blinder::nodes
