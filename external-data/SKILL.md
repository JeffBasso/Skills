---
name: external-data
description: >
  Architecture skill for external data integration in the ESP32 distributed
  automation system. Use this skill whenever working on electricity rate
  fetching, weather data, external API polling, the SCHEDULER_ACTOR/
  WIFI_BRIDGE/STATE_ACTOR data flow pattern, baseline calculation,
  rate-aware world state, or the external_data_source primitive type.
  Also triggers for questions about who executes HTTP calls, how the mesh
  handles internet outages, how baselines are calculated from history,
  or how external data flows through the system into GOAP planning.
---

# External Data Integration Skill

## Core Pattern

Three actors work together for any external data source:

```
SCHEDULER_ACTOR  → decides WHEN to fetch (manages schedule)
WIFI_BRIDGE      → executes HOW (has WiFi radio, makes HTTP call)
STATE_ACTOR      → stores WHAT and calculates baseline
GOAP PLANNER     → uses the result via world state
```

This separation is intentional:
  SCHEDULER_ACTOR has no WiFi radio — can't make HTTP calls
  WIFI_BRIDGE has no scheduler — doesn't know when to fetch
  STATE_ACTOR has history access — right place for baseline math
  GOAP needs clean world state — doesn't care where data came from

## Step-by-Step Flow (Electricity Rate Example)

Step 1 — SCHEDULER_ACTOR fires trigger:
```
external_data_source primitive loaded:
  { id: "src-electricity-rate",
    endpoint: "https://api.provider.com/rate",
    poll_interval_seconds: 300,
    execute_on: "wifi_bridge",
    maps_to_world_state: "current_rate_usd_kwh" }

Every 5 minutes, SCHEDULER publishes to bus:
  BUS_MSG_WORKFLOW_TRIGGER {
    source_id: "src-electricity-rate",
    execute_on_role: "wifi_bridge"
  }
```

Step 2 — WIFI_BRIDGE executes:
```
Receives trigger message
Checks: am I the elected wifi_bridge? YES
Makes HTTPS GET to provider endpoint
Gets response: { rate: 0.18, unit: "USD/kWh" }

Publishes to bus:
  BUS_MSG_SENSOR_READING {
    sensor: "electricity_rate",
    value: 0.18,
    unit: "USD/kWh",
    confidence: CONFIRMED,
    valid_until: now + 300_seconds
  }
```

Step 3 — STATE_ACTOR stores and analyzes:
```
Receives sensor reading
Appends to Layer 3 DB:
  { topic: utility_topic,
    sensor: electricity_rate,
    value: 0.18,
    hour_of_day: 14,
    day_of_week: Tuesday,
    timestamp: now }

Queries 30-day history for hour=14, day=Tuesday:
  [0.17, 0.19, 0.18, 0.21, 0.16, ...]
  
Calculates:
  baseline = average = 0.182
  std_dev = 0.018
  thresholds:
    normal_max:   baseline + 1*std_dev = 0.200
    elevated_max: baseline + 2*std_dev = 0.218
    high_max:     baseline + 3*std_dev = 0.236
    critical:     baseline + 4*std_dev = 0.254

Publishes to bus:
  BUS_MSG_CONTEXT_CHANGE {
    current_rate: 0.18,
    rate_category: normal,
    rate_multiplier: 0.18/0.182 = 0.989,
    thresholds: { elevated: 0.20, high: 0.218, critical: 0.236 }
  }
```

Step 4 — GOAP uses updated world state:
```
World state updates:
  current_rate_usd_kwh = 0.18
  rate_category = normal
  rate_multiplier = 0.989

Action costs now scaled:
  activate_coil_a cost = 5 * 0.989 = 4.95 (slightly cheaper than baseline)
  All coils available (rate_category != critical)
  Plans proceed normally
```

## Baseline Calculation Algorithm

Runs in STATE_ACTOR every time new external data arrives:
```
function calculate_baseline(sensor_id, hour, day_of_week):
  
  readings = layer3_query(
    sensor = sensor_id,
    hour = hour,
    day_of_week = day_of_week,
    limit = 30  // last 30 matching readings
  )
  
  if readings.count < 3:
    return hardcoded_default  // not enough data yet
  
  average = sum(readings) / count
  
  variance = sum((r - average)^2 for r in readings) / count
  std_dev = sqrt(variance)
  
  return {
    baseline: average,
    std_dev: std_dev,
    normal_max:   average + (1 * std_dev),
    elevated_max: average + (2 * std_dev),
    high_max:     average + (3 * std_dev),
    critical:     average + (4 * std_dev)
  }
```

Memory: 30 days of 5-minute readings = 8,640 entries = 138KB.
Well within 700KB log_db partition.

## Fallback When WiFi Bridge Fails

Three levels of protection:

Level 1 — Bridge redundancy:
  New bridge elected within 2 seconds of failure
  New bridge takes over polling immediately
  Gap: ~2-5 seconds of missed data

Level 2 — Last known value:
  STATE_ACTOR uses last confirmed rate
  Marks world state: confidence = ESTIMATED
  GOAP adds small penalty to expensive actions when estimated

Level 3 — No data for 15+ minutes:
  World state: rate_category = UNKNOWN
  Policy fires: "unknown rate → assume elevated"
  Limit to 2 coils maximum
  Notify user: "Lost rate data, using conservative mode"

## Fallback When Internet Is Down

Bridge cannot reach provider API:
  Bridge publishes: { sensor: electricity_rate, confidence: UNAVAILABLE }
  
STATE_ACTOR steps in:
  Queries historical data: "What's typical for this hour/day?"
  World state: current_rate = historical_average, confidence = HISTORICAL
  
GOAP continues planning using historical estimate.
System keeps working. User notified once.

## external_data_source Primitive

```json
{
  "type": "external_data_source",
  "id": "src-electricity-rate",
  "endpoint": "https://api.provider.com/rate",
  "method": "GET",
  "poll_interval_seconds": 300,
  "execute_on": "wifi_bridge",
  "maps_to_world_state": "current_rate_usd_kwh",
  "fallback": "historical_estimate",
  "managed_by": "SCHEDULER_ACTOR"
}
```

Create via NLP gateway: "Check electricity rates every 5 minutes from my provider API"

## Rate Categories and World State Fields

```c
// World state fields updated by STATE_ACTOR:
float    current_rate_usd_kwh;
float    rate_baseline_usd_kwh;
float    rate_multiplier;          // current / baseline
uint8_t  rate_category;            // 0=normal 1=elevated 2=high 3=critical

// Category thresholds (derived from baseline):
typedef enum {
    RATE_NORMAL   = 0,  // rate <= baseline + 1*std_dev
    RATE_ELEVATED = 1,  // rate <= baseline + 2*std_dev
    RATE_HIGH     = 2,  // rate <= baseline + 3*std_dev
    RATE_CRITICAL = 3,  // rate > baseline + 4*std_dev
    RATE_UNKNOWN  = 4,  // no data available
} rate_category_t;
```

## Works For Any External Data Source

Same pattern applies universally:
  Weather forecast:     SCHEDULER → wifi_bridge → fetch → STATE_ACTOR
  Solar panel output:   SCHEDULER → wifi_bridge → fetch → STATE_ACTOR
  Calendar events:      SCHEDULER → wifi_bridge → fetch → STATE_ACTOR
  Traffic conditions:   SCHEDULER → wifi_bridge → fetch → STATE_ACTOR

Add new source: create external_data_source primitive, system handles rest.

## Key Files

  firmware/components/scheduler_actor/include/scheduler_actor.h
  firmware/components/state_actor/include/state_actor.h
  firmware/components/wifi_bridge/include/wifi_bridge.h
