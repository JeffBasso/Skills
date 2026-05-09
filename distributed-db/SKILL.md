---
name: distributed-db
description: >
  Architecture skill for Layer 3 distributed database: immutable log,
  dotted version vectors, gossip protocol, and topic-aware replication.
  Use this skill whenever working on the gossip protocol, log entry format,
  DVV clocks, anti-entropy, topic subscriptions, rate limiting, CoAP
  gossip resources, flash storage layout, or any question about how data
  replicates across the mesh. Also triggers for questions about eventual
  consistency, duplicate detection, how timestamps and vector clocks work
  together, or how topics enable future selective replication.
---

# Distributed Database Skill

## Fundamental Principles

No shared filesystem. Everything is CoAP messages.
Each node has its own isolated flash storage (log_db partition).
Data moves exclusively through CoAP POST/GET messages.
All nodes eventually have the same data (eventual consistency).

## Immutable Log

Write-once, append-only journal in flash.
Entries never deleted or modified — only new entries appended.
Crash recovery: replay from last checkpoint.
Conflict resolution: via DVV + timestamps.
Replication: "give me entries after offset X."

Log entry format:
```c
typedef struct {
    uint32_t magic;              // LOG_ENTRY_MAGIC = 0xDA7ABA5E
    char     entry_id[37];       // UUID string
    char     source_node[16];    // originating node_id
    uint64_t timestamp_ms;       // wall clock (SNTP when available)
    dvv_t    dvv;                // dotted version vector
    uint8_t  message_type;       // maps to bus_msg_type_t
    uint8_t  topic;              // CRITICAL: enables future partitioning
    char     data[192];          // entry payload
    uint16_t data_len;
    uint32_t crc32;
} __attribute__((packed)) log_entry_t;
```

## Dotted Version Vectors (DVV)

Why DVV not full vector clocks:
  Full vector clock: 80 bytes at 20 nodes (1000 entries * 80 bytes = 80KB)
  DVV: ~10 bytes typical (60-80% storage reduction for sparse updates)

DVV structure:
```c
typedef struct {
    uint8_t  node_index;  // index in known node list
    uint32_t counter;     // logical clock for that node
} dvv_entry_t;

typedef struct {
    dvv_entry_t entries[DVV_MAX_ENTRIES];  // max 20 entries
    uint8_t     count;
} dvv_t;
```

Three operations:
```
dvv_increment(dvv, my_index)     // when I generate an event
dvv_merge(dst, src)              // when I receive from another node
dvv_dominates(a, b)              // returns true if a has seen everything b has
```

DVV role: detect duplicates ("have I seen this event?")
Timestamp role: pick winner ("which value is newest?")
Together: no duplicates + current data + causal ordering

## Gossip Protocol

Two-phase epidemic spread:

Phase 1 — Rumor Mongering (fast initial spread):
  New entry written → marked "hot"
  Every 2 seconds: push to random neighbors
  Reaches all nodes in ~30 seconds
  After 30 seconds: entry marked "cold"

Phase 2 — Anti-Entropy (guaranteed reliability):
  Every 5 minutes: full sync with one random neighbor
  Exchange ALL entries for a topic
  Catch anything Phase 1 missed
  Slower but guaranteed eventual consistency

Gossip round pseudocode:
```
Every MESH_GOSSIP_INTERVAL_MS (10 seconds):
  Pick MESH_GOSSIP_FANOUT (3) random peers
  For each peer:
    Send CoAP POST /db/gossip with recent entries
    Receive entries peer has that we don't
    Merge them into local log
```

## Rate Limiting (Issue-009 fix)

Per-node per-message-type token bucket:
  sensor_reading:    max 1 per 10 seconds per source
  motion_detected:   max 1 per 30 seconds per location
  health_report:     max 1 per 60 seconds per node

Implementation:
```c
bool rate_check(const char *node_id, uint8_t msg_type,
                uint32_t min_interval_ms) {
    // Find or create rate table entry for (node_id, msg_type)
    // Check: elapsed_ms >= min_interval_ms
    // If under rate: return false (drop the entry)
    // If OK: update last_seen, return true
}
```

Excess messages: neighbors drop and log node_misbehaving event.

## Topic System

Every entry tagged with a topic (1 byte):
  CRITICAL topics (replicate everywhere, high priority):
    node_registry, policies, primitives, security_topic
  LOCATION topics:
    sauna_topic, kitchen_topic, entry_topic, bedroom_topic
  FUNCTIONAL topics:
    lighting_topic, thermal_topic, utility_topic
  SYSTEM topics:
    health_reports, ota_updates

Current behavior (Phase 1-3): full replication, all topics go everywhere.
Future behavior (Phase 4+): selective gossip by subscription.

Topic field cost: 1 byte per entry.
Topic field value: enables partitioning later without log rewrite.
ALWAYS tag entries from day one.

## CoAP Gossip Resources

POST /db/gossip — receive entries from peers:
  Parse payload, check rate limit, check DVV for duplicates
  If new: append to local log, update DVV
  ACK with 2.04 Changed

GET /db/log — return log summary:
  Returns: total=X cached=Y node=Z

POST /db/query — filtered query:
  Body: filter string (substring match on data field)
  Returns: matching entries with count

## Storage Layout (4MB flash)

log_db partition: 700KB
Entry size: ~256 bytes average
Max entries: ~21,000
Rotation window: 7 days rolling
At 100 entries/hour: 8 days of history before rotation

In-memory ring buffer (50 entries): fast recent access
Flash storage: persistent, survives reboot
Write coalescing: batch 5 entries before flash write

## Deduplication Pattern

When Node C receives an entry from Node A:
```
1. Check entry_id: have I seen this UUID before?
   Scan recent entries for matching entry_id
   If found: discard duplicate

2. Check DVV: is this entry causally newer than what I know?
   dvv_dominates(my_knowledge, entry.dvv)?
   If my knowledge dominates: I already know this → discard

3. Check timestamp: if different data, same logical time
   Higher timestamp wins

4. If new: append to my local flash log
           update my DVV by merging with entry.dvv
```

## Flash Write Pattern

```c
esp_err_t log_append(const log_entry_t *entry) {
    // 1. Dedup check (scan recent entries)
    // 2. Calculate CRC32
    // 3. Write to flash at log_head offset
    // 4. Update log_head in metadata
    // 5. Update total entry count
    // 6. Trigger async gossip ("I have new data")
}
```

## Key Constants

LOG_ENTRY_MAGIC      0xDA7ABA5E
LOG_RAM_ENTRIES      50           (in-memory ring buffer size)
LOG_DATA_LEN         192          (max bytes in data field)
DVV_MAX_ENTRIES      20           (max nodes tracked per DVV)
MESH_GOSSIP_FANOUT   3            (peers per gossip round)
MESH_GOSSIP_INTERVAL_MS  10000   (10 seconds between rounds)
MESH_ANTIENTROPY_MS  300000       (5 minutes between full syncs)

## Key Files

  firmware/layer3_distributed_db/main/main.c
  firmware/shared/include/bus_message.h     (message types)
  firmware/shared/include/mesh_common.h     (constants)
