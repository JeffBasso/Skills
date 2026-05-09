---
name: goap-planner
description: >
  Architecture skill for the GOAP (Goal-Oriented Action Planning) system
  in the ESP32 distributed automation project. Use this skill whenever
  working on the PLANNER_ACTOR, A* search, world state, action definitions,
  preconditions, effects, cost functions, rate-aware planning, thermal
  learning models, plan distribution, or replanning on failure. Also
  triggers for questions about how the system decides what to do, how
  sensors connect to actions, how electricity rates affect planning,
  how coil activation decisions are made, or how GOAP compares to
  traditional IF/THEN automation rules.
---

# GOAP Planner Skill

## Core Concept

You define GOALS not commands.
GOAP finds the cheapest path through action space to reach the goal.
Traditional: "IF temp < 75 THEN turn on coil A"
GOAP: "GOAL: temperature = 80" → system figures out the steps

## Three Components

World State (current facts as bitmask pair):
```c
typedef struct {
    uint64_t values;  // current state bits
    uint64_t care;    // which bits matter for this goal
} world_state_t;
```

Actions (what nodes can do):
```c
typedef struct {
    char          name[32];
    world_state_t preconditions;   // must be true before action runs
    world_state_t effects;         // what changes after action runs
    uint8_t       cost;            // scaled by rate_multiplier
    char          target_node_id[16]; // who executes this
    bool          operational;
} goap_action_t;
```

Goal State: desired world state (what you want to be true)

## A* Search

GOAP uses A* to find lowest-cost path from current state to goal.
Works backwards from goal. Preconditions prune impossible branches.
Cost guides toward optimal path. Heuristic estimates remaining cost.

On ESP32-C6: ~5-50ms for 10-15 actions, depth 3-8.
Budget: MESH_PLAN_TIMEOUT_MS = 50ms
If timeout: return partial plan, log plan_timeout metric.

Cost formula per path:
  f(n) = g(n) + h(n)
  g(n) = actual cost so far (sum of action costs taken)
  h(n) = estimated remaining cost (heuristic)
  A* always expands lowest f(n) path first

## World State Population

GOAP doesn't hardcode sensors. It asks two questions:
  1. "What information do I need?" → current_temperature, heat_output
  2. "Who can provide that?" → queries Node Registry

```
GOAP: "I need current_temperature in sauna"
Registry query: semantic_category=temperature_sensor, location=sauna
Registry returns: [sensor_d, sensor_e]

GOAP: CoAP GET /sensor/temperature from sensor_d
Gets: 65.5°C

World state updated:
  current_temperature = 65.5
  target_temperature = 80      (from objective)
  gap = 14.5 degrees
```

## Precondition / Effect Chain

The association between sensors and actions:
```
sensor_d reads 65°C
  → world state: current_temperature = 65
  
Action: activate_coil_a
  preconditions: power_available=true, coil_a_operational=true,
                 current_temperature < target_temperature
  
Check: 65 < 80? YES → action allowed → coil activates
Check: 80 >= 80? NO → action blocked → coil deactivates → goal reached
```

Rate of change for smarter preconditions:
```
world state adds: temperature_rate = +2 degrees/minute

Action: activate_coil_b
  preconditions:
    current_temperature < target_temperature (always check)
    temperature_rate < 1.5 degrees/minute    (only add more if rising slowly)
```

## Rate-Aware Planning (Electricity Integration)

World state includes electricity rate fields:
  current_rate_usd_kwh    (fetched every 5 minutes by WIFI_BRIDGE)
  rate_baseline           (calculated by STATE_ACTOR from 30-day history)
  rate_multiplier         (current / baseline)
  rate_category           (normal / elevated / high / critical)

Action cost scales with rate:
```c
uint8_t scaled_cost = base_cost * rate_multiplier;
// normal (1.0x):   cost = 5
// elevated (1.5x): cost = 7.5
// high (2.0x):     cost = 10
// critical: precondition blocks action entirely
```

Precondition blocks activation at critical rates:
```
Action: activate_coil_a
  preconditions:
    power_available = true
    current_temperature < target_temperature
    rate_category != critical    ← NEW: blocks during price spike
```

Pre-heating strategy (predictive):
```
Bridge fetches upcoming rate schedule
SCHEDULER_ACTOR sees: expensive period in 2 hours
GOAP replans: heat sauna to 85°C NOW (cheap rate)
Sauna thermal mass holds 85→75°C for 2+ hours
Re-heat after expensive period ends
```

## Plan Distribution

After A* finds optimal plan:
```c
esp_err_t planner_distribute_plan(const goap_plan_t *plan) {
    for each step in plan:
        bus_message_t msg = {
            .message_type = BUS_MSG_PLAN_ASSIGNED,
            .payload = { step action, step parameters }
        };
        publish to bus → routed to target_node_id
}
```

Each actuator node receives its assignment and executes independently.
Coordinator doesn't micromanage — it plans and distributes.

## Plan Persistence (Failover)

Active plan written to Layer 3 DB on each step:
```
PLANNER_ACTOR writes: key="active_plan", value=serialized_plan
Step 1 complete → update: key="active_plan_step", value=2
Node fails → new PLANNER_ACTOR reads from DB → resumes from step 2
```

## Thermal Learning Model

Each actuator node maintains learned_model_t:
```c
typedef struct {
    float    effect_per_second;    // degrees or units per second
    float    warmup_seconds;       // time before effect is measurable
    float    confidence;           // 0.0 to 1.0
    uint32_t observation_count;    // grows with each cycle
} learned_model_t;
```

After each activation/measurement cycle:
```c
void node_descriptor_update_model(node_descriptor_t *desc,
                                  float delta_effect,
                                  float duration_secs) {
    float observed = delta_effect / duration_secs;
    // Rolling weighted average (new observations weighted more)
    desc->learned_model.effect_per_second =
        (desc->learned_model.effect_per_second * 0.8f) +
        (observed * 0.2f);
    desc->learned_model.confidence =
        min(1.0f, desc->learned_model.confidence + 0.05f);
    desc->learned_model.observation_count++;
}
```

GOAP uses learned model to set accurate action costs and heuristics.

## OTA Gate (Issue-008)

Before any OTA:
```c
bool planner_ota_safe(const char *node_id) {
    // Check Layer 3 DB: does node_id have an active plan step?
    // If yes: return false (defer OTA, max 5 minutes)
    // If no: return true (OTA can proceed)
}
```

## Replanning on Failure

```
Plan executing: activate_a, wait, activate_b, wait, done
Coil B reports: "I'm offline" via bus

Coordinator immediately:
  Updates world state: coil_b = UNAVAILABLE
  Re-runs A* search from current state
  New plan: activate_a, wait, activate_c, wait, done
  Re-distributes plan

Time to replan: ~10ms
Transition: seamless, no user intervention
```

## Key Files

  firmware/components/planner_actor/include/planner_actor.h
  firmware/components/planner_actor/planner_actor.c (stub, needs implementation)
  firmware/shared/include/node_descriptor.h  (learned_model_t)

## GPGOAP Reference

Library used: GPGOAP (stolk/GPGOAP) adapted for ESP32
World state as uint64_t bitmask pairs
Max actions: MESH_MAX_ACTIONS = 15
Max depth: MESH_MAX_PLAN_DEPTH = 8
Timeout: MESH_PLAN_TIMEOUT_MS = 50
