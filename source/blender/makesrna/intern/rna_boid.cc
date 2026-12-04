/* SPDX-FileCopyrightText: 2009 by Janne Karhu. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup RNA
 */

#include <cfloat>
#include <cstdlib>

#include "BLD_boid_types.h"

#include "BLR_define.hh"
#include "BLR_enum_types.hh"

#include "rna_internal.hh"

#include "WM_api.hh"
#include "WM_types.hh"

namespace blinder {

const EnumPropertyItem rna_enum_boidrule_type_items[] = {
    {eBoidRuleType_Goal,
     "GOAL",
     0,
     "Goal",
     "Go to assigned object or loudest assigned signal source"},
    {eBoidRuleType_Avoid,
     "AVOID",
     0,
     "Avoid",
     "Get away from assigned object or loudest assigned signal source"},
    {eBoidRuleType_AvoidCollision,
     "AVOID_COLLISION",
     0,
     "Avoid Collision",
     "Maneuver to avoid collisions with other boids and deflector objects in "
     "near future"},
    {eBoidRuleType_Separate, "SEPARATE", 0, "Separate", "Keep from going through other boids"},
    {eBoidRuleType_Flock,
     "FLOCK",
     0,
     "Flock",
     "Move to center of neighbors and match their velocity"},
    {eBoidRuleType_FollowLeader,
     "FOLLOW_LEADER",
     0,
     "Follow Leader",
     "Follow a boid or assigned object"},
    {eBoidRuleType_AverageSpeed,
     "AVERAGE_SPEED",
     0,
     "Average Speed",
     "Maintain speed, flight level or wander"},
    {eBoidRuleType_Fight, "FIGHT", 0, "Fight", "Go to closest enemy and attack when in range"},
#if 0
    {eBoidRuleType_Protect,
     "PROTECT",
     0,
     "Protect",
     "Go to enemy closest to target and attack when in range"},
    {eBoidRuleType_Hide,
     "HIDE",
     0,
     "Hide",
     "Find a deflector move to its other side from closest enemy"},
    {eBoidRuleType_FollowPath,
     "FOLLOW_PATH",
     0,
     "Follow Path",
     "Move along a assigned curve or closest curve in a group"},
    {eBoidRuleType_FollowWall,
     "FOLLOW_WALL",
     0,
     "Follow Wall",
     "Move next to a deflector object's in direction of its tangent"},
#endif
    {0, nullptr, 0, nullptr, nullptr},
};

#ifndef BLR_RUNTIME
static const EnumPropertyItem boidruleset_type_items[] = {
    {eBoidRulesetType_Fuzzy,
     "FUZZY",
     0,
     "Fuzzy",
     "Rules are gone through top to bottom (only the first rule which effect is above "
     "fuzziness threshold is evaluated)"},
    {eBoidRulesetType_Random, "RANDOM", 0, "Random", "A random rule is selected for each boid"},
    {eBoidRulesetType_Average, "AVERAGE", 0, "Average", "All rules are averaged"},
    {0, nullptr, 0, nullptr, nullptr},
};
#endif

}  // namespace blinder

#ifdef BLR_RUNTIME

#  include <fmt/format.h>

#  include "BLD_listbase.hh"
#  include "BLD_math_base_c.hh"
#  include "BLD_string.hh"

#  include "BLK_context.hh"
#  include "BLK_particle.h"

#  include "DEG_depsgraph.hh"
#  include "DEG_depsgraph_build.hh"

namespace blinder {

static void rna_Boids_reset(Main * /*bmain*/, Scene * /*scene*/, PointerRNA *ptr)
{
  if (ptr->type == BLR_ParticleSystem) {
    ParticleSystem *psys = static_cast<ParticleSystem *>(ptr->data);

    psys->recalc = ID_RECALC_PSYS_RESET;

    DEG_id_tag_update(ptr->owner_id, ID_RECALC_GEOMETRY);
  }
  else {
    DEG_id_tag_update(ptr->owner_id, ID_RECALC_GEOMETRY | ID_RECALC_PSYS_RESET);
  }

  WM_main_add_notifier(NC_OBJECT | ND_PARTICLE | NA_EDITED, nullptr);
}
static void rna_Boids_reset_deps(Main *bmain, Scene * /*scene*/, PointerRNA *ptr)
{
  if (ptr->type == BLR_ParticleSystem) {
    ParticleSystem *psys = static_cast<ParticleSystem *>(ptr->data);

    psys->recalc = ID_RECALC_PSYS_RESET;

    DEG_id_tag_update(ptr->owner_id, ID_RECALC_GEOMETRY);
  }
  else {
    DEG_id_tag_update(ptr->owner_id, ID_RECALC_GEOMETRY | ID_RECALC_PSYS_RESET);
  }

  DEG_relations_tag_update(bmain);

  WM_main_add_notifier(NC_OBJECT | ND_PARTICLE | NA_EDITED, nullptr);
}

static StructRNA *rna_BoidRule_refine(PointerRNA *ptr)
{
  BoidRule *rule = static_cast<BoidRule *>(ptr->data);

  switch (rule->type) {
    case eBoidRuleType_Goal:
      return BLR_BoidRuleGoal;
    case eBoidRuleType_Avoid:
      return BLR_BoidRuleAvoid;
    case eBoidRuleType_AvoidCollision:
      return BLR_BoidRuleAvoidCollision;
    case eBoidRuleType_FollowLeader:
      return BLR_BoidRuleFollowLeader;
    case eBoidRuleType_AverageSpeed:
      return BLR_BoidRuleAverageSpeed;
    case eBoidRuleType_Fight:
      return BLR_BoidRuleFight;
    default:
      return BLR_BoidRule;
  }
}

static std::optional<std::string> rna_BoidRule_path(const PointerRNA *ptr)
{
  const BoidRule *rule = static_cast<BoidRule *>(ptr->data);
  char name_esc[sizeof(rule->name) * 2];
  BLD_str_escape(name_esc, rule->name, sizeof(name_esc));
  return fmt::format("rules[\"{}\"]", name_esc); /* XXX not unique */
}

static PointerRNA rna_BoidState_active_boid_rule_get(PointerRNA *ptr)
{
  BoidState *state = static_cast<BoidState *>(ptr->data);
  BoidRule *rule = state->rules.first();

  for (; rule; rule = rule->next) {
    if (rule->flag & BOIDRULE_CURRENT) {
      return BLR_pointer_create_with_parent(*ptr, BLR_BoidRule, rule);
    }
  }
  return BLR_pointer_create_with_parent(*ptr, BLR_BoidRule, nullptr);
}
static void rna_BoidState_active_boid_rule_index_range(
    PointerRNA *ptr, int *min, int *max, int * /*softmin*/, int * /*softmax*/)
{
  BoidState *state = static_cast<BoidState *>(ptr->data);
  *min = 0;
  *max = max_ii(0, state->rules.count() - 1);
}

static int rna_BoidState_active_boid_rule_index_get(PointerRNA *ptr)
{
  BoidState *state = static_cast<BoidState *>(ptr->data);
  BoidRule *rule = state->rules.first();
  int i = 0;

  for (; rule; rule = rule->next, i++) {
    if (rule->flag & BOIDRULE_CURRENT) {
      return i;
    }
  }
  return 0;
}

static void rna_BoidState_active_boid_rule_index_set(PointerRNA *ptr, int value)
{
  BoidState *state = static_cast<BoidState *>(ptr->data);
  BoidRule *rule = state->rules.first();
  int i = 0;

  for (; rule; rule = rule->next, i++) {
    if (i == value) {
      rule->flag |= BOIDRULE_CURRENT;
    }
    else {
      rule->flag &= ~BOIDRULE_CURRENT;
    }
  }
}

static int particle_id_check(const PointerRNA *ptr)
{
  const ID *id = ptr->owner_id;

  return (GS(id->name) == ID_PA);
}

static std::optional<std::string> rna_BoidSettings_path(const PointerRNA *ptr)
{
  const BoidSettings *boids = static_cast<BoidSettings *>(ptr->data);

  if (particle_id_check(ptr)) {
    ParticleSettings *part = id_cast<ParticleSettings *>(ptr->owner_id);

    if (part->boids == boids) {
      return "boids";
    }
  }
  return std::nullopt;
}

static PointerRNA rna_BoidSettings_active_boid_state_get(PointerRNA *ptr)
{
  BoidSettings *boids = static_cast<BoidSettings *>(ptr->data);
  BoidState *state = boids->states.first();

  for (; state; state = state->next) {
    if (state->flag & BOIDSTATE_CURRENT) {
      return BLR_pointer_create_with_parent(*ptr, BLR_BoidState, state);
    }
  }
  return BLR_pointer_create_with_parent(*ptr, BLR_BoidState, nullptr);
}
static void rna_BoidSettings_active_boid_state_index_range(
    PointerRNA *ptr, int *min, int *max, int * /*softmin*/, int * /*softmax*/)
{
  BoidSettings *boids = static_cast<BoidSettings *>(ptr->data);
  *min = 0;
  *max = max_ii(0, boids->states.count() - 1);
}

static int rna_BoidSettings_active_boid_state_index_get(PointerRNA *ptr)
{
  BoidSettings *boids = static_cast<BoidSettings *>(ptr->data);
  BoidState *state = boids->states.first();
  int i = 0;

  for (; state; state = state->next, i++) {
    if (state->flag & BOIDSTATE_CURRENT) {
      return i;
    }
  }
  return 0;
}

static void rna_BoidSettings_active_boid_state_index_set(PointerRNA *ptr, int value)
{
  BoidSettings *boids = static_cast<BoidSettings *>(ptr->data);
  BoidState *state = boids->states.first();
  int i = 0;

  for (; state; state = state->next, i++) {
    if (i == value) {
      state->flag |= BOIDSTATE_CURRENT;
    }
    else {
      state->flag &= ~BOIDSTATE_CURRENT;
    }
  }
}

}  // namespace blinder

#else

namespace blinder {

static void rna_def_boidrule_goal(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "BoidRuleGoal", "BoidRule");
  BLR_def_struct_ui_text(srna, "Goal", "");
  BLR_def_struct_sdna(srna, "BoidRuleGoalAvoid");

  prop = BLR_def_property(srna, "object", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "ob");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Object", "Goal object");
  BLR_def_property_update(prop, 0, "rna_Boids_reset_deps");

  prop = BLR_def_property(srna, "use_predict", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "options", BRULE_GOAL_AVOID_PREDICT);
  BLR_def_property_ui_text(prop, "Predict", "Predict target movement");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");
}

static void rna_def_boidrule_avoid(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "BoidRuleAvoid", "BoidRule");
  BLR_def_struct_ui_text(srna, "Avoid", "");
  BLR_def_struct_sdna(srna, "BoidRuleGoalAvoid");

  prop = BLR_def_property(srna, "object", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "ob");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Object", "Object to avoid");
  BLR_def_property_update(prop, 0, "rna_Boids_reset_deps");

  prop = BLR_def_property(srna, "use_predict", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "options", BRULE_GOAL_AVOID_PREDICT);
  BLR_def_property_ui_text(prop, "Predict", "Predict target movement");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "fear_factor", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0f, 100.0f);
  BLR_def_property_ui_text(
      prop, "Fear Factor", "Avoid object if danger from it is above this threshold");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");
}

static void rna_def_boidrule_avoid_collision(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "BoidRuleAvoidCollision", "BoidRule");
  BLR_def_struct_ui_text(srna, "Avoid Collision", "");

  prop = BLR_def_property(srna, "use_avoid", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "options", BRULE_ACOLL_WITH_BOIDS);
  BLR_def_property_ui_text(prop, "Boids", "Avoid collision with other boids");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "use_avoid_collision", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "options", BRULE_ACOLL_WITH_DEFLECTORS);
  BLR_def_property_ui_text(prop, "Deflectors", "Avoid collision with deflector objects");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "look_ahead", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0f, 100.0f);
  BLR_def_property_ui_text(prop, "Look Ahead", "Time to look ahead in seconds");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");
}

static void rna_def_boidrule_follow_leader(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "BoidRuleFollowLeader", "BoidRule");
  BLR_def_struct_ui_text(srna, "Follow Leader", "");

  prop = BLR_def_property(srna, "object", PROP_POINTER, PROP_NONE);
  BLR_def_property_pointer_sdna(prop, nullptr, "ob");
  BLR_def_property_flag(prop, PROP_EDITABLE);
  BLR_def_property_ui_text(prop, "Object", "Follow this object instead of a boid");
  BLR_def_property_update(prop, 0, "rna_Boids_reset_deps");

  prop = BLR_def_property(srna, "distance", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0f, 100.0f);
  BLR_def_property_ui_text(prop, "Distance", "Distance behind leader to follow");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "queue_count", PROP_INT, PROP_NONE);
  BLR_def_property_int_sdna(prop, nullptr, "queue_size");
  BLR_def_property_range(prop, 0.0f, 100.0f);
  BLR_def_property_ui_text(prop, "Queue Size", "How many boids in a line");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "use_line", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "options", BRULE_LEADER_IN_LINE);
  BLR_def_property_ui_text(prop, "Line", "Follow leader in a line");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");
}

static void rna_def_boidrule_average_speed(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "BoidRuleAverageSpeed", "BoidRule");
  BLR_def_struct_ui_text(srna, "Average Speed", "");

  prop = BLR_def_property(srna, "wander", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Wander", "How fast velocity's direction is randomized");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "level", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Level", "How much velocity's z-component is kept constant");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "speed", PROP_FLOAT, PROP_FACTOR);
  BLR_def_property_range(prop, 0.0f, 1.0f);
  BLR_def_property_ui_text(prop, "Speed", "Percentage of maximum speed");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");
}

static void rna_def_boidrule_fight(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "BoidRuleFight", "BoidRule");
  BLR_def_struct_ui_text(srna, "Fight", "");

  prop = BLR_def_property(srna, "distance", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0f, 100.0f);
  BLR_def_property_ui_text(prop, "Fight Distance", "Attack boids at max this distance");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "flee_distance", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0f, 100.0f);
  BLR_def_property_ui_text(prop, "Flee Distance", "Flee to this distance");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");
}

static void rna_def_boidrule(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  /* data */
  srna = BLR_def_struct(brna, "BoidRule", nullptr);
  BLR_def_struct_ui_text(srna, "Boid Rule", "");
  BLR_def_struct_refine_func(srna, "rna_BoidRule_refine");
  BLR_def_struct_path_func(srna, "rna_BoidRule_path");

  /* strings */
  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop, "Name", "Boid rule name");
  BLR_def_struct_name_property(srna, prop);

  /* enums */
  prop = BLR_def_property(srna, "type", PROP_ENUM, PROP_NONE);
  BLR_def_property_clear_flag(prop, PROP_EDITABLE);
  BLR_def_property_enum_sdna(prop, nullptr, "type");
  BLR_def_property_enum_items(prop, rna_enum_boidrule_type_items);
  BLR_def_property_ui_text(prop, "Type", "");

  /* flags */
  prop = BLR_def_property(srna, "use_in_air", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", BOIDRULE_IN_AIR);
  BLR_def_property_ui_text(prop, "In Air", "Use rule when boid is flying");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "use_on_land", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "flag", BOIDRULE_ON_LAND);
  BLR_def_property_ui_text(prop, "On Land", "Use rule when boid is on land");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

#  if 0
  prop = BLR_def_property(srna, "show_expanded", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_flag(prop, PROP_NO_DEG_UPDATE);
  BLR_def_property_boolean_sdna(prop, nullptr, "mode", eModifierMode_Expanded);
  BLR_def_property_ui_text(prop, "Expanded", "Set modifier expanded in the user interface");
#  endif

  /* types */
  rna_def_boidrule_goal(brna);
  rna_def_boidrule_avoid(brna);
  rna_def_boidrule_avoid_collision(brna);
  rna_def_boidrule_follow_leader(brna);
  rna_def_boidrule_average_speed(brna);
  rna_def_boidrule_fight(brna);
}

static void rna_def_boidstate(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "BoidState", nullptr);
  BLR_def_struct_ui_text(srna, "Boid State", "Boid state for boid physics");

  prop = BLR_def_property(srna, "name", PROP_STRING, PROP_NONE);
  BLR_def_property_ui_text(prop, "Name", "Boid state name");
  BLR_def_struct_name_property(srna, prop);

  prop = BLR_def_property(srna, "ruleset_type", PROP_ENUM, PROP_NONE);
  BLR_def_property_enum_items(prop, boidruleset_type_items);
  BLR_def_property_ui_text(prop, "Rule Evaluation", "How the rules in the list are evaluated");

  prop = BLR_def_property(srna, "rules", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "BoidRule");
  BLR_def_property_ui_text(prop, "Boid Rules", "");

  prop = BLR_def_property(srna, "active_boid_rule", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "BoidRule");
  BLR_def_property_pointer_funcs(
      prop, "rna_BoidState_active_boid_rule_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Active Boid Rule", "");

  prop = BLR_def_property(srna, "active_boid_rule_index", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_funcs(prop,
                             "rna_BoidState_active_boid_rule_index_get",
                             "rna_BoidState_active_boid_rule_index_set",
                             "rna_BoidState_active_boid_rule_index_range");
  BLR_def_property_ui_text(prop, "Active Boid Rule Index", "");

  prop = BLR_def_property(srna, "rule_fuzzy", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "rule_fuzziness");
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_ui_text(prop, "Rule Fuzziness", "");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "volume", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 100.0);
  BLR_def_property_ui_text(prop, "Volume", "");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "falloff", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 10.0);
  BLR_def_property_ui_text(prop, "Falloff", "");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");
}
static void rna_def_boid_settings(BlenderRNA *brna)
{
  StructRNA *srna;
  PropertyRNA *prop;

  srna = BLR_def_struct(brna, "BoidSettings", nullptr);
  BLR_def_struct_path_func(srna, "rna_BoidSettings_path");
  BLR_def_struct_ui_text(srna, "Boid Settings", "Settings for boid physics");

  prop = BLR_def_property(srna, "land_smooth", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "landing_smoothness");
  BLR_def_property_range(prop, 0.0, 10.0);
  BLR_def_property_ui_text(prop, "Landing Smoothness", "How smoothly the boids land");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "bank", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "banking");
  BLR_def_property_range(prop, 0.0, 2.0);
  BLR_def_property_ui_text(prop, "Banking", "Amount of rotation around velocity vector on turns");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "pitch", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "pitch");
  BLR_def_property_range(prop, 0.0, 2.0);
  BLR_def_property_ui_text(prop, "Pitch", "Amount of rotation around side vector");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "height", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 2.0);
  BLR_def_property_ui_text(prop, "Height", "Boid height relative to particle size");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  /* states */
  prop = BLR_def_property(srna, "states", PROP_COLLECTION, PROP_NONE);
  BLR_def_property_struct_type(prop, "BoidState");
  BLR_def_property_ui_text(prop, "Boid States", "");

  prop = BLR_def_property(srna, "active_boid_state", PROP_POINTER, PROP_NONE);
  BLR_def_property_struct_type(prop, "BoidRule");
  BLR_def_property_pointer_funcs(
      prop, "rna_BoidSettings_active_boid_state_get", nullptr, nullptr, nullptr);
  BLR_def_property_ui_text(prop, "Active Boid Rule", "");

  prop = BLR_def_property(srna, "active_boid_state_index", PROP_INT, PROP_UNSIGNED);
  BLR_def_property_int_funcs(prop,
                             "rna_BoidSettings_active_boid_state_index_get",
                             "rna_BoidSettings_active_boid_state_index_set",
                             "rna_BoidSettings_active_boid_state_index_range");
  BLR_def_property_ui_text(prop, "Active Boid State Index", "");

  /* character properties */
  prop = BLR_def_property(srna, "health", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 100.0);
  BLR_def_property_ui_text(prop, "Health", "Initial boid health when born");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "strength", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 100.0);
  BLR_def_property_ui_text(prop, "Strength", "Maximum caused damage on attack per second");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "aggression", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 100.0);
  BLR_def_property_ui_text(prop, "Aggression", "Boid will fight this times stronger enemy");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "accuracy", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_ui_text(prop, "Accuracy", "Accuracy of attack");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "range", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 100.0);
  BLR_def_property_ui_text(prop, "Range", "Maximum distance from which a boid can attack");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  /* physical properties */
  prop = BLR_def_property(srna, "air_speed_min", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "air_min_speed");
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_ui_text(
      prop, "Min Air Speed", "Minimum speed in air (relative to maximum speed)");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "air_speed_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "air_max_speed");
  BLR_def_property_range(prop, 0.0, 100.0);
  BLR_def_property_ui_text(prop, "Max Air Speed", "Maximum speed in air");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "air_acc_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "air_max_acc");
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_ui_text(
      prop, "Max Air Acceleration", "Maximum acceleration in air (relative to maximum speed)");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "air_ave_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "air_max_ave");
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_ui_text(prop,
                           "Max Air Angular Velocity",
                           "Maximum angular velocity in air (relative to 180 degrees)");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "air_personal_space", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 10.0);
  BLR_def_property_ui_text(
      prop, "Air Personal Space", "Radius of boids personal space in air (% of particle size)");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "land_jump_speed", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 100.0);
  BLR_def_property_ui_text(prop, "Jump Speed", "Maximum speed for jumping");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "land_speed_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "land_max_speed");
  BLR_def_property_range(prop, 0.0, 100.0);
  BLR_def_property_ui_text(prop, "Max Land Speed", "Maximum speed on land");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "land_acc_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "land_max_acc");
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_ui_text(
      prop, "Max Land Acceleration", "Maximum acceleration on land (relative to maximum speed)");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "land_ave_max", PROP_FLOAT, PROP_NONE);
  BLR_def_property_float_sdna(prop, nullptr, "land_max_ave");
  BLR_def_property_range(prop, 0.0, 1.0);
  BLR_def_property_ui_text(prop,
                           "Max Land Angular Velocity",
                           "Maximum angular velocity on land (relative to 180 degrees)");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "land_personal_space", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 10.0);
  BLR_def_property_ui_text(
      prop, "Land Personal Space", "Radius of boids personal space on land (% of particle size)");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "land_stick_force", PROP_FLOAT, PROP_NONE);
  BLR_def_property_range(prop, 0.0, 1000.0);
  BLR_def_property_ui_text(
      prop, "Land Stick Force", "How strong a force must be to start effecting a boid on land");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  /* options */
  prop = BLR_def_property(srna, "use_flight", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "options", BOID_ALLOW_FLIGHT);
  BLR_def_property_ui_text(prop, "Allow Flight", "Allow boids to move in air");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "use_land", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "options", BOID_ALLOW_LAND);
  BLR_def_property_ui_text(prop, "Allow Land", "Allow boids to move on land");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");

  prop = BLR_def_property(srna, "use_climb", PROP_BOOLEAN, PROP_NONE);
  BLR_def_property_boolean_sdna(prop, nullptr, "options", BOID_ALLOW_CLIMB);
  BLR_def_property_ui_text(prop, "Allow Climbing", "Allow boids to climb goal objects");
  BLR_def_property_update(prop, 0, "rna_Boids_reset");
}

void BLR_def_boid(BlenderRNA *brna)
{
  rna_def_boidrule(brna);
  rna_def_boidstate(brna);
  rna_def_boid_settings(brna);
}

}  // namespace blinder

#endif
