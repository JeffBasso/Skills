---
name: thread-mesh
description: >
  Architecture skill for ESP32-C6 Thread mesh firmware using ESP-IDF,
  OpenThread, Matter, and CoAP. Use this skill whenever working on
  ESP32-C6 firmware, Thread network initialization, Matter endpoints,
  CoAP resource registration, FreeRTOS task structure, node ID generation,
  NVS configuration, or partition table design for the distributed
  automation system. Also triggers for any question about how nodes join
  the mesh, how CoAP resources are structured, or how the firmware binary
  is organized across all nodes.
---

# Thread Mesh Skill

## Hardware Context

Target: Seeed Studio XIAO ESP32-C6
  Flash: 4MB (non-negotiable — only variant Seeed makes for C6)
  SRAM: 512KB
  Radio: 802.15.4 (Thread/Matter) — reason C6 is non-negotiable
  WiFi: 6 (used by elected bridge node only)
  SDK: ESP-IDF v5.4+, esp-matter SDK

## One Binary, All Nodes

Same firmware flashed to every node. Node ID generated from MAC address
at runtime. NVS config sets location and semantic category per node.
Elections determine which components activate (see component-architecture skill).

## Node ID Generation

Always derive from 802.15.4 MAC address — stable across reboots:
```c
uint8_t mac[6];
esp_read_mac(mac, ESP_MAC_IEEE802154);
snprintf(node_id, 16, "%02x%02x%02x%02x%02x%02x",
         mac[0], mac[1], mac[2], mac[3], mac[4], mac[5]);
```

## Thread Network Initialization

```c
// Platform config
esp_openthread_platform_config_t ot_cfg = {
    .radio_config = ESP_OPENTHREAD_DEFAULT_RADIO_CONFIG(),
    .host_config  = { .host_connection_mode = HOST_CONNECTION_MODE_NONE },
    .port_config  = { .storage_partition_name = "nvs", .netif_queue_size = 10 },
};

esp_openthread_init(&ot_cfg);
g_ot_instance = esp_openthread_get_instance();

// Form or join network
otOperationalDataset dataset;
if (otDatasetGetActive(g_ot_instance, &dataset) != OT_ERROR_NONE) {
    otDatasetCreateNewNetwork(g_ot_instance, &dataset);
    otDatasetSetActive(g_ot_instance, &dataset);
}
otIp6SetEnabled(g_ot_instance, true);
otThreadSetEnabled(g_ot_instance, true);
```

## CoAP Resource Registration

Standard pattern for all resources:
```c
static otCoapResource g_res;
memset(&g_res, 0, sizeof(g_res));
g_res.mUriPath = "sensor/temperature";
g_res.mHandler = handler_function;
otCoapAddResource(instance, &g_res);
otCoapStart(instance, MESH_COAP_PORT);  // port 5683
```

## Standard CoAP Resources (all nodes)

  /sensor/temperature    GET (+ Observe)    float in Celsius
  /control/light         POST               body: "1" or "0"
  /health                GET                key=value health summary
  /registry/node         GET                semantic descriptor
  /mesh/bus              POST               typed bus messages from peers
  /mesh/event            POST               events from peers
  /db/gossip             POST               gossip entries from peers
  /db/log                GET                recent log summary
  /db/query              POST               filtered query

## Partition Table (4MB flash)

```csv
nvs,       data, nvs,     0x9000,   0x6000,
otadata,   data, ota,     0xF000,   0x2000,
phy_init,  data, phy,     0x11000,  0x1000,
factory,   app,  factory, 0x20000,  0x180000,
ota_0,     app,  ota_0,   0x1A0000, 0x180000,
config,    data, nvs,     0x320000, 0x20000,
log_db,    data, 0x99,    0x340000, 0xB0000,
```

log_db = 700KB = ~21,000 entries = 8 days rolling at 100 entries/hour

## NVS Configuration

Namespace: "mesh_cfg"
Keys:
  location     → string  (e.g. "sauna", "kitchen", "entry")
  category     → uint8   (semantic_category_t enum value)
  fw_ver       → string  "0.1.2"
  learned_eff  → float   (thermal effect per second)
  learned_con  → float   (model confidence 0.0-1.0)

Configure via idf.py monitor console:
  nvs_set mesh_cfg location sauna
  nvs_set mesh_cfg category 6   (CAT_THERMAL_PRODUCER)

## sdkconfig.defaults (key settings)

```
CONFIG_IDF_TARGET="esp32c6"
CONFIG_OPENTHREAD_ENABLED=y
CONFIG_OPENTHREAD_FTD=y
CONFIG_OPENTHREAD_RADIO_NATIVE=y
CONFIG_OPENTHREAD_COAP=y
CONFIG_OPENTHREAD_NETWORK_NAME="ESP32AutoMesh"
CONFIG_OPENTHREAD_NETWORK_CHANNEL=15
CONFIG_OPENTHREAD_NETWORK_PANID=0xABCD
CONFIG_OPENTHREAD_NETWORK_MASTERKEY="00112233445566778899aabbccddeeff"
CONFIG_FREERTOS_HZ=1000
CONFIG_PARTITION_TABLE_CUSTOM=y
CONFIG_PARTITION_TABLE_CUSTOM_FILENAME="partitions.csv"
```

## FreeRTOS Task Structure

All nodes always run:
  thread_task     stack 8192  priority 5  (OpenThread mainloop)
  sensor_task     stack 2048  priority 3  (reads temperature every 10s)
  gossip_task     stack 4096  priority 3  (gossip every 10s)
  uptime_task     stack 1024  priority 1  (increments counter)
  checkpoint_task stack 2048  priority 2  (checkpoints actors every 5s)
  health_task     stack 2048  priority 1  (publishes health every 60s)

Elected components add their own tasks (see actor-model skill).

## OpenThread Mainloop Pattern

Always run OT in dedicated task. Lock before OT calls:
```c
while (1) {
    esp_openthread_lock_acquire(portMAX_DELAY);
    while (otTaskletsArePending(g_ot_instance)) {
        otTaskletsProcess(g_ot_instance);
    }
    // Your OT operations here
    esp_openthread_lock_release();
    vTaskDelay(pdMS_TO_TICKS(1));
}
```

## Key Constants (mesh_common.h)

MESH_COAP_PORT              5683
MESH_MULTICAST_ADDR         "ff03::1"  (all Thread routers)
MESH_GOSSIP_INTERVAL_MS     10000
MESH_ELECTION_TIMEOUT_MS     2000
MESH_ACTOR_CHECKPOINT_MS     5000
MESH_PRESENCE_TIMEOUT_MS    600000  (10 min no heartbeat = away)
MESH_RATE_LIMIT_SENSOR_MS   10000

## Build and Flash Commands

```bash
cd firmware/layer1_thread_matter
idf.py set-target esp32c6   # once only
idf.py build
idf.py -p /dev/ttyUSB0 flash monitor

# Flash all 5 nodes
bash scripts/flash_all.sh layer1_thread_matter
```

## CMakeLists.txt Pattern

```cmake
cmake_minimum_required(VERSION 3.16)
include($ENV{IDF_PATH}/tools/cmake/project.cmake)
project(layer_name)

# In main/CMakeLists.txt:
idf_component_register(
    SRCS "main.c"
    INCLUDE_DIRS "." "../../shared/include"
    REQUIRES esp_openthread nvs_flash esp_netif esp_event
             driver esp_timer esp_system esp_hw_support
)
```

## Reference Files

For component architecture: see component-architecture skill
For distributed DB: see distributed-db skill
For actor model: see actor-model skill
For GOAP planning: see goap-planner skill
