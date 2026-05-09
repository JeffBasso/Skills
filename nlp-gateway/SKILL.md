---
name: nlp-gateway
description: >
  Architecture skill for the NLP gateway that converts natural language
  directives into automation primitives for the ESP32 mesh. Use this skill
  whenever working on the gateway.py, primitive decomposition rules, the
  10 primitive types, Claude API integration, local LLM integration,
  offline fallback commands, the primitive confidence threshold, or how
  natural language maps to automation primitives. Also triggers for
  questions about how "turn off all lights" becomes mesh commands, how
  seasonal scenes or context states are created, how primitives flow
  from phone to mesh, or how to swap between Claude API and local LLM.
---

# NLP Gateway Skill

## Purpose

Converts natural language directives into flat arrays of independent
automation primitives. Primitives are stored in Layer 3 DB and replicated
to all nodes. Actors consume them based on type.

## Primitive Decomposition Rules

NEVER build complex chains.
MAX depth: trigger → binding → preference → action (4 levels).
Separate trigger from notification preference.
Separate WHAT fires from HOW it notifies.
Show primitives to user before confirming.
Confidence < 0.70 → return clarification_needed question.

## 10 Primitive Types

event_trigger:    sensor event causes action
time_trigger:     time-based trigger (cron expression or solar event)
action:           what happens (apply_scene, notify, activate, etc.)
preference:       how action is taken based on context
binding:          connects trigger to action or preference
presence_state:   home/away/sleeping/entertaining context
context_state:    resting/working/guest_mode + auto-expiry
policy:           conflict resolution rule with priority score
biometric_trigger: Apple Watch inferred state (sleeping/stirring/awake)
scene:            named parallel multi-node state with quorum

## Response Format (JSON only, no markdown)

```json
{
  "primitives": [
    { "type": "time_trigger", "id": "trig-sunset", ... },
    { "type": "policy", "id": "policy-arrival", ... },
    { "type": "scene", "id": "scene-arrival-dark", ... }
  ],
  "ambiguities": ["location not specified for 'the lights'"],
  "confidence": 0.85,
  "clarification_needed": null
}
```

## Offline Fallback Commands (no Claude API needed)

```python
LOCAL_COMMANDS = {
    "activate scene":  → scene apply action primitive
    "cancel context":  → cancel_context_state action
    "presence home":   → presence_state { state: home }
    "presence away":   → presence_state { state: away }
    "security mode":   → apply scene-security-mode action
    "list scenes":     → list_scenes action
}
```

Always try local command first. Falls back to Claude API if no match.

## Claude API Integration

```python
client = anthropic.Anthropic()  # uses ANTHROPIC_API_KEY

message = client.messages.create(
    model="claude-sonnet-4-6",
    max_tokens=2000,
    system=SYSTEM_PROMPT.format(
        threshold=0.70,
        mesh_context=json.dumps(get_mesh_context())
    ),
    messages=[{"role": "user", "content": directive}]
)
```

## Local LLM Integration (Future — Jetson/DGX Spark)

One line change to switch from Claude API to local LLM:
```python
# Claude API (current):
client = anthropic.Anthropic()

# Local LLM via Ollama (future):
client = openai.OpenAI(
    base_url="http://jetson.local:11434/v1",
    api_key="local"
)
MODEL = "qwen2.5:72b"  # or llama3.1:70b
```

Rest of decomposition code stays identical.

Hybrid approach:
  Local LLM first (privacy, no cost, fast)
  If confidence < 0.75: fall back to Claude API
  Simple directives stay local. Complex ones use cloud.

## Mesh Context for System Prompt

Gateway fetches mesh state from WiFi bridge before calling Claude:
```python
GET http://esp32-bridge.local/registry/summary
Returns:
{
  "locations": ["sauna", "kitchen", "entry", "bedroom", "living_room"],
  "device_categories": ["temperature_sensor", "thermal_producer",
                         "light_controller", "motion_sensor", "relay"],
  "presence_states": {"owner": "home"},
  "active_scenes": ["scene-evening-relax"],
  "active_contexts": [],
  "active_workflows": 3,
  "offline": false
}
```

If bridge offline: use hardcoded default context, mark as offline.

## Presence Detection (BUG-001 fix)

NOT WiFi MAC probe (broken on iOS 14+/Android 10+).
YES heartbeat beacon: phone app POSTs every 2 minutes:
```
POST http://esp32-bridge.local/presence/heartbeat
{ "owner": "owner", "timestamp": 1234567890 }
```

Bridge marks absent after 10 minutes without heartbeat.
Fallback: mDNS hostname probe (owner-iphone.local).
Fallback: manual "presence home" local command.

## Sending Primitives to Mesh

```python
def send_primitives_to_mesh(primitives, bridge_url):
    requests.post(
        f"{bridge_url}/mesh/primitives",
        json={"primitives": primitives, "timestamp": int(time.time())},
        timeout=5
    )
```

Bridge receives, validates, stores in Layer 3 DB.
Gossip replicates to all nodes.
Actors consume based on primitive type.

## Priority Scores (for policy primitives)

security_emergency:  95
security_mode:       80
resting_context:     75
guest_mode:          70
seasonal_scenes:     50
daily_routines:      40
default_idle:        10

When two policies conflict: higher priority wins. Lower logged as suppressed.

## Key Directives and Expected Decompositions

"Turn off all lights" →
  [action: apply_scene {nodes: [all light_controller nodes], state: off}]

"When I get home after dark, turn on entry lights at 30%" →
  [presence_state, time_trigger: solar_sunset,
   scene: arrival-dark, policy: applies when home+after_sunset]

"When electricity is expensive, reduce sauna heating" →
  [policy: rate_aware_sauna
    {rules: elevated→limit_2_coils, high→limit_1_coil, critical→pause}]

"I'm resting, don't disturb me" →
  [context_state: resting {auto_expire: 4h, suppresses: non-emergency scenes}]

## Key File

  nlp_gateway/gateway.py
