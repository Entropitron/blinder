/* SPDX-FileCopyrightText: 2009 by Janne Karhu. All rights reserved.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Legacy particle boid simulation is unused in Blinder. DNA allocation,
 * duplication, and freeing remain so older .blend files stay readable.
 */

#include "MEM_guardedalloc.h"

#include "BLD_boid_types.h"
#include "BLD_particle_types.h"

#include "BLD_listbase.hh"
#include "BLD_string_utf8.hh"
#include "BLD_utildefines.hh"

#include "BLDT_translation.hh"

#include "BLK_boids.h"

#include "BLR_enum_types.hh"

namespace blinder {

void boids_precalc_rules(ParticleSettings * /*part*/, float /*cfra*/) {}

void boid_brain(BoidBrainData * /*bbd*/, int /*p*/, ParticleData * /*pa*/) {}

void boid_body(BoidBrainData * /*bbd*/, ParticleData * /*pa*/) {}

BoidRule *boid_new_rule(eBoidRuleType type)
{
  BoidRule *rule = nullptr;
  if (type <= eBoidRuleType_None) {
    return nullptr;
  }

  switch (type) {
    case eBoidRuleType_Goal:
    case eBoidRuleType_Avoid: {
      BoidRuleGoalAvoid *rule_goal = MEM_new<BoidRuleGoalAvoid>("BoidRuleGoalAvoid");
      rule = reinterpret_cast<BoidRule *>(rule_goal);
      break;
    }
    case eBoidRuleType_AvoidCollision: {
      BoidRuleAvoidCollision *rule_avoid = MEM_new<BoidRuleAvoidCollision>(
          "BoidRuleAvoidCollision");
      rule_avoid->look_ahead = 2.0f;
      rule = reinterpret_cast<BoidRule *>(rule_avoid);
      break;
    }
    case eBoidRuleType_FollowLeader: {
      BoidRuleFollowLeader *rule_follow = MEM_new<BoidRuleFollowLeader>("BoidRuleFollowLeader");
      rule_follow->distance = 1.0f;
      rule = reinterpret_cast<BoidRule *>(rule_follow);
      break;
    }
    case eBoidRuleType_AverageSpeed: {
      BoidRuleAverageSpeed *rule_avgspeed = MEM_new<BoidRuleAverageSpeed>("BoidRuleAverageSpeed");
      rule_avgspeed->speed = 0.5f;
      rule = reinterpret_cast<BoidRule *>(rule_avgspeed);
      break;
    }
    case eBoidRuleType_Fight: {
      BoidRuleFight *rule_fight = MEM_new<BoidRuleFight>("BoidRuleFight");
      rule_fight->distance = 100.0f;
      rule_fight->flee_distance = 100.0f;
      rule = reinterpret_cast<BoidRule *>(rule_fight);
      break;
    }
    default:
      rule = MEM_new<BoidRule>("BoidRule");
      break;
  }

  rule->type = type;
  rule->flag |= BOIDRULE_IN_AIR | BOIDRULE_ON_LAND;
  STRNCPY_UTF8(rule->name, DATA_(rna_enum_boidrule_type_items[int(type) - 1].name));

  return rule;
}

void boid_default_settings(BoidSettings *boids)
{
  boids->air_max_speed = 10.0f;
  boids->air_max_acc = 0.5f;
  boids->air_max_ave = 0.5f;
  boids->air_personal_space = 1.0f;

  boids->land_max_speed = 5.0f;
  boids->land_max_acc = 0.5f;
  boids->land_max_ave = 0.5f;
  boids->land_personal_space = 1.0f;

  boids->options = BOID_ALLOW_FLIGHT;

  boids->landing_smoothness = 3.0f;
  boids->banking = 1.0f;
  boids->pitch = 1.0f;
  boids->height = 1.0f;

  boids->health = 1.0f;
  boids->accuracy = 1.0f;
  boids->aggression = 2.0f;
  boids->range = 1.0f;
  boids->strength = 0.1f;
}

BoidState *boid_new_state(BoidSettings *boids)
{
  BoidState *state = MEM_new<BoidState>("BoidState");

  state->id = boids->last_state_id++;
  if (state->id) {
    SNPRINTF_UTF8(state->name, "State %i", state->id);
  }
  else {
    STRNCPY_UTF8(state->name, "State");
  }

  state->rule_fuzziness = 0.5;
  state->volume = 1.0f;
  state->channels |= ~0;

  return state;
}

BoidState *boid_duplicate_state(BoidSettings *boids, BoidState *state)
{
  BoidState *staten = MEM_dupalloc(state);

  BLD_duplicatelist(&staten->rules, &state->rules);
  BLD_duplicatelist(&staten->conditions, &state->conditions);
  BLD_duplicatelist(&staten->actions, &state->actions);

  staten->id = boids->last_state_id++;

  return staten;
}

void boid_free_settings(BoidSettings *boids)
{
  if (boids) {
    BoidState *state = boids->states.first();

    for (; state; state = state->next) {
      state->rules.free_no_destruct();
      BLD_freelistN(&state->conditions);
      BLD_freelistN(&state->actions);
    }

    boids->states.free_no_destruct();

    MEM_delete(boids);
  }
}

BoidSettings *boid_copy_settings(const BoidSettings *boids)
{
  BoidSettings *nboids = nullptr;

  if (boids) {
    BoidState *state;
    BoidState *nstate;

    nboids = MEM_dupalloc(boids);

    BLD_duplicatelist(&nboids->states, &boids->states);

    state = boids->states.first();
    nstate = nboids->states.first();
    for (; state; state = state->next, nstate = nstate->next) {
      BLD_duplicatelist(&nstate->rules, &state->rules);
      BLD_duplicatelist(&nstate->conditions, &state->conditions);
      BLD_duplicatelist(&nstate->actions, &state->actions);
    }
  }

  return nboids;
}

BoidState *boid_get_current_state(BoidSettings *boids)
{
  BoidState *state = boids->states.first();

  for (; state; state = state->next) {
    if (state->flag & BOIDSTATE_CURRENT) {
      break;
    }
  }

  return state;
}

}  // namespace blinder
