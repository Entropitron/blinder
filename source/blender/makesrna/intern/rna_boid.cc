/* SPDX-FileCopyrightText: 2009 by Janne Karhu. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 *
 * Minimal stub RNA structs and enums for removed legacy particle boids.
 */

#include "BLD_boid_types.h"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"
#include "rna_internal.hh"

namespace blinder {

const EnumPropertyItem rna_enum_boidrule_type_items[] = {
    {eBoidRuleType_Goal, "GOAL", 0, "Goal", ""},
    {eBoidRuleType_Avoid, "AVOID", 0, "Avoid", ""},
    {eBoidRuleType_AvoidCollision, "AVOID_COLLISION", 0, "Avoid Collision", ""},
    {eBoidRuleType_Separate, "SEPARATE", 0, "Separate", ""},
    {eBoidRuleType_Flock, "FLOCK", 0, "Flock", ""},
    {eBoidRuleType_FollowLeader, "FOLLOW_LEADER", 0, "Follow Leader", ""},
    {eBoidRuleType_AverageSpeed, "AVERAGE_SPEED", 0, "Average Speed", ""},
    {eBoidRuleType_Fight, "FIGHT", 0, "Fight", ""},
    {0, nullptr, 0, nullptr, nullptr},
};

}  // namespace blinder

#ifndef BLR_RUNTIME

namespace blinder {

static void def_boid_struct(BlenderRNA *brna,
                            const char *name,
                            const char *parent = nullptr,
                            const char *sdna = nullptr)
{
  StructRNA *srna = BLR_def_struct(brna, name, parent);
  if (sdna) {
    BLR_def_struct_sdna(srna, sdna);
  }
}

void BLR_def_boid(BlenderRNA *brna)
{
  def_boid_struct(brna, "BoidRule");
  def_boid_struct(brna, "BoidRuleGoal", "BoidRule", "BoidRuleGoalAvoid");
  def_boid_struct(brna, "BoidRuleAvoid", "BoidRule", "BoidRuleGoalAvoid");
  def_boid_struct(brna, "BoidRuleAvoidCollision", "BoidRule");
  def_boid_struct(brna, "BoidRuleFollowLeader", "BoidRule");
  def_boid_struct(brna, "BoidRuleAverageSpeed", "BoidRule");
  def_boid_struct(brna, "BoidRuleFight", "BoidRule");
  def_boid_struct(brna, "BoidState");
  def_boid_struct(brna, "BoidSettings");
}

}  // namespace blinder

#endif
