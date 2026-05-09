---
name: actor-model
description: >
  Architecture skill for the distributed actor model in the ESP32 automation
  system. Use this skill whenever working on the six distributed actors
  (PLANNER, SCHEDULER, SCENE, EVENT_BUS, STATE, POLICY), actor elections,
  actor migration on failure, FreeRTOS mailbox processing, actor checkpointing,
  actor failover recovery, or the actor registry in Layer 3 DB. Also triggers
  for questions about how the coordinator distributes across nodes, why
  multiple actors can run on the same node, how actors communicate without
  calling each other directly, or how the system recovers when an actor's
  node fails.
---

# Actor Model Skill

## Why Distributed Actors

Old design: one elected coordinator node runs ALL intelligence.
Problem: one node failure = all intelligence goes down simultaneously.

Actor model: six independent actors, each placed on best-suited node.
Result: node failure only migrates 1-2 actors. Others keep running.

Research basis:
  Agha (1986) — Actors: A Model of Concurrent Computation. MIT Press.
  Colistra et al. (2014) — CONTASKI consensus task allocation. IEEE ICC.
  ACM (2025) — LoRaMesher distributed middleware.

## Six Actors

PLANNER_ACTOR:
  Responsibility: GOAP world state + A* search + plan distribution
  RAM budget: 8KB (world state + action graph + plan buffer)
  Election score: (free_ram*0.5) + (cpu*0.3) + (uptime*0.2)
  Key message types: OBJECTIVE_REQUEST, PLAN_ASSIGNED, PLAN_COMPLETE

SCHEDULER_ACTOR:
  Responsibility: cron triggers + SNTP time sync + external data schedule
  RAM budget: 4KB (schedule table + next-fire times)
  Election score: (uptime*0.5) + (wifi*0.3) + (free_ram*0.2)
  Key message types: WORKFLOW_TRIGGER, WORKFLOW_STEP_DONE

SCENE_ACTOR:
  Responsibility: parallel state application + quorum tracking
  RAM budget: 6KB (active scenes + pending queue)
  Election score: (centrality*0.4) + (cpu*0.4) + (uptime*0.2)
  Issue-004 fix: transaction_id + >50% quorum ack before confirming
  Key message types: SCENE_ACTIVATE, SCENE_EXPIRE

EVENT_BUS_ACTOR:
  Responsibility: subscription routing + message delivery + queuing
  RAM budget: 10KB (subscription registry + message queue)
  Election score: (centrality*0.5) + (free_ram*0.3) + (cpu*0.2)
  Key message types: NODE_JOINED, NODE_LEFT, ACTOR_MIGRATING

STATE_ACTOR:
  Responsibility: snapshots + restore + presence + baseline calculation
  RAM budget: 8KB (snapshot index + presence state)
  Election score: (flash*0.5) + (free_ram*0.3) + (uptime*0.2)
  BUG-001 fix: heartbeat-based presence (not MAC probe)
  Key message types: CONTEXT_CHANGE, PRESENCE_HEARTBEAT, SENSOR_READING

POLICY_ACTOR:
  Responsibility: conflict resolution + suppression + learned rules
  RAM budget: 6KB (active policies + priority table)
  Election score: (free_ram*0.4) + (cpu*0.4) + (uptime*0.2)
  Key message types: THRESHOLD_EXCEEDED, THRESHOLD_CLEARED

Total RAM if all six on one node: ~42KB (well within 512KB headroom)
Typical split (2-3 actors per node): ~20KB per node

## FreeRTOS Actor Pattern

Every actor follows this pattern:
```c
void actor_task(void *pvParameters) {
    actor_t *actor = (actor_t *)pvParameters;
    bus_message_t msg;
    
    while (1) {
        // Block waiting for message in mailbox
        if (xQueueReceive(actor->mailbox, &msg, portMAX_DELAY)) {
            actor_handle_message(actor, &msg);
            actor_checkpoint_state(actor);  // write state to Layer 3 DB
        }
    }
}
```

Key properties:
  Private state in RAM (never shared with other actors)
  FreeRTOS queue mailbox (10 messages max)
  Single task processes messages sequentially (no locking needed)
  Checkpoints to Layer 3 DB after every message

## Actor Communication Rule

Actors NEVER call each other directly.
ALL communication goes through EVENT_BUS_ACTOR.
Bus routes by message_type to correct actor mailbox on correct node.
No actor knows which physical node another actor is on.

Example flow:
```
NLP Gateway → WiFi Bridge → bus message: OBJECTIVE_REQUEST
EVENT_BUS_ACTOR routes to → PLANNER_ACTOR mailbox (wherever it lives)
PLANNER_ACTOR plans → publishes PLAN_ASSIGNED messages
EVENT_BUS_ACTOR routes → individual actuator node mailboxes
Actuators execute → publish PLAN_COMPLETE
EVENT_BUS_ACTOR routes → PLANNER_ACTOR (closes objective)
```

## Actor Placement Consensus

When mesh forms or topology changes:
  Each node broadcasts capability scores for each actor type
  Gossip converges in 3-5 rounds
  Highest-scoring node assigned that actor
  Multiple actors CAN share one node if scores dictate
  Actor Registry stored in Layer 3 DB, replicated to all

Example 5-node placement:
  Node A (highest centrality): SCENE_ACTOR + EVENT_BUS_ACTOR
  Node B (most RAM + CPU):     PLANNER_ACTOR + POLICY_ACTOR
  Node C (best uptime + WiFi): SCHEDULER_ACTOR
  Node D (most flash):         STATE_ACTOR
  Node E (WiFi radio):         WIFI_BRIDGE + backup roles

## Actor Registry (Layer 3 DB)

```json
{
  "actor_registry": [
    { "actor_id": "PLANNER_ACTOR",   "node_id": "b2c3...",
      "status": "running", "last_checkpoint": 1234567890 },
    { "actor_id": "SCHEDULER_ACTOR", "node_id": "c3d4...",
      "status": "running", "last_checkpoint": 1234567880 },
    { "actor_id": "STATE_ACTOR",     "node_id": "d4e5...",
      "status": "running", "last_checkpoint": 1234567875 }
  ]
}
```

All nodes replicate this via gossip.
Any node can see where every actor is running.
Bus routing table built from actor registry.

## Actor Migration

Trigger: load pressure (RAM < 30KB on actor's node) or node failure

On load pressure:
  Actor announces: BUS_MSG_ACTOR_MIGRATING
  Remaining nodes bid with capability scores
  Winning node receives state via CBOR-encoded CoAP transfer
  Old host tears down task, frees RAM
  New host creates task, restores state from transfer

On node failure:
  EVENT_BUS_ACTOR detects: BUS_MSG_NODE_LEFT
  Triggers re-placement for actors on failed node
  New hosts elected via consensus
  State recovered from Layer 3 DB checkpoint
  Recovery time: < 3 seconds

## Checkpoint and Restore

Actor state persisted to Layer 3 DB every MESH_ACTOR_CHECKPOINT_MS (5s):
```c
typedef struct {
    component_type_t type;
    uint32_t         checkpoint_seq;  // monotonically increasing
    uint64_t         checkpoint_time;
    uint8_t          state_data[256]; // component-specific state (CBOR)
    uint16_t         state_len;
} component_checkpoint_t;
```

DB key: "checkpoint:TYPE_HEX" (e.g. "checkpoint:10" for PLANNER_ACTOR)
On failover: new node reads key, calls comp->restore(), resumes immediately

## Presence State (BUG-001 fix)

STATE_ACTOR manages presence via heartbeat beacon:
  NOT WiFi MAC probe (broken iOS 14+/Android 10+ — MAC randomization)
  YES phone POSTs /presence/heartbeat every 2 minutes to WiFi Bridge
  Bridge publishes BUS_MSG_PRESENCE_HEARTBEAT to bus
  STATE_ACTOR receives, updates last_heartbeat_ms
  Absence check task runs every 30 seconds:
    If now - last_heartbeat > MESH_PRESENCE_TIMEOUT_MS (10 min):
      Publish BUS_MSG_PRESENCE_CHANGE { state: AWAY }

## Actor Startup in app_main.c

```c
// After elections, start winning actors:
if (component_get_status(&registry, COMP_PLANNER_ACTOR) == ELECTED) {
    // Automatically handled by component_start_elected()
    // Which calls: init → restore_checkpoint → start_task
}
```

## Key Files

  firmware/components/planner_actor/include/planner_actor.h
  firmware/components/scheduler_actor/include/scheduler_actor.h
  firmware/components/scene_actor/include/scene_actor.h
  firmware/components/state_actor/include/state_actor.h
  firmware/components/wifi_bridge/include/wifi_bridge.h
  firmware/shared/include/component_interface.h
  firmware/shared/src/component_interface.c
