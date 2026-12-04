/* SPDX-FileCopyrightText: 2025 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup nodes
 */

#pragma once

#include "BLD_string_ref.hh"

#include "NOD_bundle_type_fwd.hh"

namespace blinder::nodes::physics_bundles {

class MeshColliderBundle {
 public:
  static constexpr StringRefNull name = "Blinder.Collider.Mesh";
  static const FlatBundleTypePtr &get_bundle_type();
};

class CollisionContactsBundle {
 public:
  static constexpr StringRefNull name = "Blinder.CollisionContacts";
  static const FlatBundleTypePtr &get_bundle_type();
};

class DampingBundle {
 public:
  static constexpr StringRefNull name = "Blinder.Damping";
  static const FlatBundleTypePtr &get_bundle_type();
};

class PinPositionBundle {
 public:
  static constexpr StringRefNull name = "Blinder.Constraint.PinPosition";
  static const FlatBundleTypePtr &get_bundle_type();
};

class PinRotationBundle {
 public:
  static constexpr StringRefNull name = "Blinder.Constraint.PinRotation";
  static const FlatBundleTypePtr &get_bundle_type();
};

class RodStretchShearBundle {
 public:
  static constexpr StringRefNull name = "Blinder.Constraint.RodStretchShear";
  static const FlatBundleTypePtr &get_bundle_type();
};

class RodBendTwistBundle {
 public:
  static constexpr StringRefNull name = "Blinder.Constraint.RodBendTwist";
  static const FlatBundleTypePtr &get_bundle_type();
};

class EdgeLengthConstraintBundle {
 public:
  static constexpr StringRefNull name = "Blinder.Constraint.EdgeLength";
  static const FlatBundleTypePtr &get_bundle_type();
};

class CrossEdgeLengthConstraintBundle {
 public:
  static constexpr StringRefNull name = "Blinder.Constraint.CrossEdgeLength";
  static const FlatBundleTypePtr &get_bundle_type();
};

/** This is currently not used by built-in nodes but is used in essential assets. */
class ForceBundle {
 public:
  static constexpr StringRefNull name = "Blinder.Force";
  static const FlatBundleTypePtr &get_bundle_type();
};

/** This is currently not used by built-in nodes but is used in essential assets. */
class CustomGeometryEffector {
 public:
  static constexpr StringRefNull name = "Blinder.CustomEffector.Geometry";
  static const FlatBundleTypePtr &get_bundle_type();
};

/** This is currently not used by built-in nodes but is used in essential assets. */
class CustomWorldEffector {
 public:
  static constexpr StringRefNull name = "Blinder.CustomEffector.World";
  static const FlatBundleTypePtr &get_bundle_type();
};

}  // namespace blinder::nodes::physics_bundles
