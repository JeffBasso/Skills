---
name: proxy-actor
description: >
  Architecture skill for the PROXY_ACTOR pattern that represents Matter-only
  commercial devices (Hue bulbs, Ecobee thermostats, smart plugs) on the
  ESP32 mesh. Use this skill whenever working on Matter device integration,
  the device_binding primitive, proxy election by proximity, Matter command
  translation, state synchronization from Matter to bus, or how GOAP treats
  commercial devices the same as native ESP32 nodes. Also triggers for
  questions about how to add a Philips Hue bulb to the automation system,
  how commercial thermostats integrate, or how manual overrides on
  proxied devices are handled.
---

# Proxy Actor Skill

## The Problem

Matter-only commercial devices (Hue bulbs, Ecobee, smart plugs) can:
  ✓ Respond to Matter commands
  ✓ Report their current state
  ✓ Participate in Matter scenes

But they CANNOT:
  ✗ Run GOAP planning
  ✗ Hold actor mailboxes
  ✗ Publish to event bus
  ✗ Participate in gossip
  ✗ Register semantic capabilities

## The Solution: PROXY_ACTOR

Every Matter-only device gets a PROXY_ACTOR — a lightweight actor running
on the nearest capable ESP32-C6 that represents it in the mesh.

```
Matter-only device (Hue Bulb)
        ↕ Matter/Thread
PROXY_ACTOR (on nearest ESP32-C6)
        ↕ Event Bus
Rest of mesh (GOAP, Policy Engine, etc.)
```

From GOAP's perspective: no difference between native and proxied node.
Both appear in registry. Both respond to plan assignments. Both report
state changes to the bus. Proxy layer is transparent to intelligence above.

## Proxy Actor Data Structure

```c
typedef struct {
    actor_t        base;              // standard component interface
    char           proxy_for[37];     // matter_node_id of proxied device
    uint16_t       matter_endpoint;   // Matter endpoint ID
    node_descriptor_t descriptor;    // semantic desc on behalf of device
    bool           matter_reachable; // last known Matter link status
    uint64_t       last_seen_ms;     // last state report from device
    bool           on_off;           // cached state
    uint8_t        brightness;       // cached state
    uint16_t       color_temp;       // cached state
} proxy_actor_t;
```

## Proxy Election: Proximity-Based

When a new Matter device joins the Thread network:
  All nearby ESP32-C6 nodes calculate proxy score:

```
Proxy Score = (matter_link_quality * 0.5) +
              (free_ram_pct * 0.3) +
              (existing_proxy_count * -0.2)  ← penalize overloaded nodes
```

Node with best Matter link AND enough RAM wins.
Wins = creates proxy_actor_t, registers in node registry.
If winning node fails: next-best node takes over in seconds.

Result: sauna-area nodes naturally proxy sauna devices.
        Entry nodes naturally proxy entry devices.
        Organic locality without manual configuration.

## Two Message Directions

Inbound from bus → outbound to Matter device:
```
SCENE_ACTOR publishes: SCENE_ACTIVATE {target: "living_room_light", brightness: 30}
EVENT_BUS routes to: PROXY_ACTOR mailbox (for hue-living)

PROXY_ACTOR translates:
  Matter OnOff cluster → true
  Matter LevelControl cluster → 77 (30% of 254)
  Sends Matter commands to Hue bulb
  Waits for acknowledgment

If acknowledged: publish BUS_MSG_PLAN_COMPLETE
If failed: publish BUS_MSG_PLAN_FAILED (GOAP replans)
```

Inbound from Matter device → outbound to bus:
```
Hue bulb changed state (manually switched)
Matter attribute changed notification received by PROXY_ACTOR

PROXY_ACTOR reads new state from Matter attribute cache
Publishes to bus: BUS_MSG_SENSOR_READING {node: "hue-living", state: on, brightness: 100}
Updates proxy descriptor in node registry
```

## Device Binding Primitive

Created via NLP gateway: "I have a Hue bulb in the living room"
```json
{
  "type": "device_binding",
  "id": "bind-hue-living",
  "matter_node_id": "0x1234",
  "matter_endpoint": 1,
  "semantic_descriptor": {
    "location": "living_room",
    "semantic_category": "light_controller",
    "effect_target": "illumination",
    "effect_direction": "toggles"
  },
  "proxy_election": "proximity",
  "manual_override_policy": "ask_user"
}
```

Stored in Layer 3 DB, replicated to all nodes.
Proxy election triggers automatically when device is seen on network.

## Matter Device Lifecycle

New device joins:
  1. Thread commissioning (QR code or pre-provisioned)
  2. Matter device announces via DNS-SD on Thread mesh
  3. All ESP32-C6 nodes detect new Matter endpoint
  4. Proximity election runs — best-scoring node wins
  5. Winner creates proxy_actor_t, registers in node registry
  6. Proxy publishes BUS_MSG_NODE_JOINED on behalf of device
  7. GOAP planner discovers device via registry — now plannable

Device goes offline:
  1. PROXY_ACTOR stops receiving Matter state reports
  2. After timeout: proxy marks device unreachable
  3. Proxy publishes BUS_MSG_NODE_LEFT on behalf of device
  4. GOAP removes device from world state
  5. POLICY_ACTOR evaluates: any active primitives targeting this device?
     If yes: find alternative or mark objective partially failed
  6. Proxy Actor remains running, polling for device return

Device returns:
  Proxy marks reachable, re-publishes node_joined
  GOAP includes device in world state again
  Automatic — no user intervention needed

## Manual Override Conflict Resolution

Hue bulb set to 30% by scene. User manually switches to 100%.
Proxy sees state change via Matter subscription. Publishes to bus.
Policy Engine sees conflict: scene says 30%, actual is 100%.

Policy options (configured by user via NLP gateway):
```json
{
  "type": "policy",
  "id": "policy-manual-override",
  "trigger": "device_state_differs_from_scene",
  "resolution": "ask_user",
  "message": "Living room light manually changed. Keep manual or restore scene?",
  "options": ["Keep manual", "Restore scene", "Update scene to match"],
  "remember_answer": true
}
```

First occurrence: user asked. Answer stored as permanent policy.
Future occurrences: resolved automatically using stored preference.

## Key Files

  firmware/components/proxy_actor/include/proxy_actor.h
  firmware/components/proxy_actor/proxy_actor.c (stub, needs implementation)
  firmware/shared/include/primitive_types.h (device_binding primitive)
