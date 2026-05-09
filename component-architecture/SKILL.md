---
name: component-architecture
description: >
  Architecture skill for the ESP32 distributed automation component model.
  Use this skill whenever working on component registration, actor elections,
  FreeRTOS task lifecycle, component interface implementation, the component
  registry, message routing, XIP memory model, boot sequence, or adding new
  components to the system. Also triggers for questions about why one binary
  works for all nodes, how elections work, how components migrate on failure,
  or how to add a new functional module to the system.
---

# Component Architecture Skill

## Core Principle

One binary flashed to all nodes. Runtime elections determine which
FreeRTOS tasks activate. All code lives in flash (XIP).

XIP = Execute In Place: code stays in flash, CPU executes from there.
Unelected components: code in flash, NO RAM cost, NO CPU cost.
Elected components: code in flash + task stack in RAM + heap data.

## Three Component Layers

CORE (always active, no election needed):
  thread_mesh, coap_server, gossip, node_registry, bus_router, health

ACTOR (elected, one node per actor per mesh):
  PLANNER_ACTOR, SCHEDULER_ACTOR, SCENE_ACTOR,
  EVENT_BUS_ACTOR, STATE_ACTOR, POLICY_ACTOR

HARDWARE (conditional on WiFi radio):
  WIFI_BRIDGE, EXTERNAL_DATA, PROXY_ACTOR

## Standard Interface (every component implements all 9 functions)

```c
typedef struct component_t {
    const char        *name;           // "PLANNER_ACTOR"
    component_type_t   type;           // COMP_PLANNER_ACTOR

    esp_err_t         (*init)(void);
    esp_err_t         (*start)(void);
    esp_err_t         (*stop)(void);
    esp_err_t         (*reset)(void);

    bool              (*is_eligible)(void);
    uint8_t           (*election_score)(void);

    void              (*handle_message)(const bus_message_t *msg);

    esp_err_t         (*checkpoint)(component_checkpoint_t *out);
    esp_err_t         (*restore)(const component_checkpoint_t *in);

    // Runtime (managed by registry)
    component_status_t  status;
    TaskHandle_t        task_handle;
    QueueHandle_t       mailbox;
    uint32_t            messages_processed;
    uint32_t            messages_failed;
} component_t;
```

## Component Registration in app_main.c

```c
component_registry_t g_registry;
memset(&g_registry, 0, sizeof(g_registry));

// Always register all actor components
component_register(&g_registry, &PLANNER_ACTOR_COMPONENT);
component_register(&g_registry, &SCHEDULER_ACTOR_COMPONENT);
component_register(&g_registry, &STATE_ACTOR_COMPONENT);
component_register(&g_registry, &SCENE_ACTOR_COMPONENT);
component_register(&g_registry, &EVENT_BUS_ACTOR_COMPONENT);
component_register(&g_registry, &POLICY_ACTOR_COMPONENT);

// Hardware-conditional
if (g_wifi_available) {
    component_register(&g_registry, &WIFI_BRIDGE_COMPONENT);
    component_register(&g_registry, &EXTERNAL_DATA_COMPONENT);
}

// Run elections and start winners
component_run_elections(&g_registry);
component_start_elected(&g_registry);
```

## Election Scoring

Each component defines its own score formula based on what it needs most:
```c
// Helper — weights sum to 1.0
uint8_t component_calc_score(float ram_weight, float cpu_weight,
                              float uptime_weight, float wifi_weight);

// Example: PLANNER_ACTOR needs RAM and CPU most
static uint8_t planner_election_score(void) {
    return component_calc_score(0.5f, 0.3f, 0.2f, 0.0f);
}

// Example: SCHEDULER_ACTOR needs uptime and WiFi most
static uint8_t scheduler_election_score(void) {
    return component_calc_score(0.2f, 0.0f, 0.5f, 0.3f);
}
```

Election scores by component:
  PLANNER:   (free_ram*0.5) + (cpu*0.3) + (uptime*0.2)
  SCHEDULER: (uptime*0.5) + (wifi*0.3) + (free_ram*0.2)
  SCENE:     (centrality*0.4) + (cpu*0.4) + (uptime*0.2)
  EVENT_BUS: (centrality*0.5) + (free_ram*0.3) + (cpu*0.2)
  STATE:     (flash*0.5) + (free_ram*0.3) + (uptime*0.2)
  POLICY:    (free_ram*0.4) + (cpu*0.4) + (uptime*0.2)
  WIFI_BRIDGE: (wifi_rssi*0.4) + (free_ram*0.3) + (cpu*0.2) + (uptime*0.1)

## Component Start Sequence

For each elected component:
  1. Create FreeRTOS mailbox queue (MESH_ACTOR_MAILBOX_SIZE = 10 messages)
  2. Call comp->init() (allocate state, register CoAP resources)
  3. Call component_restore_from_checkpoint() (failover recovery from Layer 3 DB)
  4. Call comp->start() (create FreeRTOS task)
  5. Set status = COMP_STATUS_RUNNING

## Message Routing Table

Bus router delivers messages to correct component mailbox:
  BUS_MSG_OBJECTIVE_REQUEST    → PLANNER_ACTOR
  BUS_MSG_PLAN_COMPLETE        → PLANNER_ACTOR
  BUS_MSG_SCENE_ACTIVATE       → SCENE_ACTOR
  BUS_MSG_WORKFLOW_TRIGGER     → SCHEDULER_ACTOR
  BUS_MSG_CONTEXT_CHANGE       → STATE_ACTOR
  BUS_MSG_PRESENCE_HEARTBEAT   → STATE_ACTOR
  BUS_MSG_SENSOR_READING       → STATE_ACTOR
  BUS_MSG_THRESHOLD_EXCEEDED   → POLICY_ACTOR
  BUS_MSG_NODE_JOINED          → EVENT_BUS_ACTOR
  BUS_MSG_EMERGENCY_*          → ALL components (broadcast)

## Adding A New Component

1. Create: firmware/components/my_component/include/my_component.h
2. Create: firmware/components/my_component/my_component.c
3. Implement all 9 interface functions
4. Define: extern component_t MY_COMPONENT;
5. Add to app_main.c: component_register(&g_registry, &MY_COMPONENT);
6. Rebuild and reflash all nodes

No other files need to change.

## Memory Budget

Core layer always running:         ~80KB RAM
Each running actor component:       ~6-10KB RAM
WiFi bridge when elected:           ~40KB RAM
FreeRTOS overhead per task:         ~4KB per task

Typical node (2 actors):           ~118KB of 512KB
Worst case (bridge + 3 actors):    ~188KB of 512KB
Minimum headroom:                  ~324KB

## Checkpoint / Restore (Failover)

Every MESH_ACTOR_CHECKPOINT_MS (5 seconds), checkpoint all running components:
```c
esp_err_t comp->checkpoint(component_checkpoint_t *out) {
    out->type = comp->type;
    out->checkpoint_time = esp_timer_get_time() / 1000;
    // Serialize component state into out->state_data
    // Write to Layer 3 DB: key = "checkpoint:TYPE_HEX"
}
```

When node takes over a failed actor:
  1. Win election
  2. component_restore_from_checkpoint() reads from Layer 3 DB
  3. comp->restore() applies saved state
  4. Actor resumes from last checkpoint, not from scratch

## Key Files

  firmware/shared/include/component_interface.h  ← interface definition
  firmware/shared/src/component_interface.c      ← registry + routing
  firmware/core/app_main.c                       ← registration + boot
  firmware/components/planner_actor/             ← GOAP planner
  firmware/components/scheduler_actor/           ← cron + external data
  firmware/components/state_actor/               ← snapshots + presence
  firmware/components/wifi_bridge/               ← phone interface
