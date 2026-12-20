# Zenoh Communication Interface

This document defines the MVP contract between the Python Host and ESP32 firmware over the external [Eclipse Zenoh](https://github.com/eclipse-zenoh/zenoh) middleware. OpenJarvis calls registered Python tools; it does not use this protocol or access GPIO. MVP commands and data use Zenoh Pub/Sub. Zenoh Liveliness is used only to discover device connection availability. Key expressions use the hierarchical `/` separator and exact topic names ([Zenoh key expressions](https://zenoh.io/docs/manual/abstractions/)).

## Communication Overview

The Python Host publishes command requests and subscribes to device status, command responses, and temperature telemetry. ESP32 firmware subscribes to requests and publishes the three device message types. The device ID in a key must match the JSON envelope. IDs may contain only letters, digits, `_`, and `-`; `/`, `*`, and other Zenoh wildcard characters are forbidden.

```text
OpenJarvis → registered Python tool → Python Host → Zenoh Pub/Sub → ESP32 firmware → hardware
                                      Python Host ← Zenoh Pub/Sub ← ESP32 firmware
```

The Python Host declares a liveliness subscriber for device tokens and takes an initial liveliness snapshot so it can discover devices that were already online at host startup. It subscribes first, then obtains the snapshot; presence handling is idempotent because both may report the same token. This is Zenoh's Liveliness discovery operation, not an application Query/Queryable interface; commands and application data remain Pub/Sub. A command response echoes its request identifiers. An explicit temperature read returns through the response key; unsolicited temperature samples use the telemetry key.

## Zenoh Key Expressions

Replace `{device_id}` with one validated device ID. All message keys are exact expressions; the host subscribes to each device's exact key. JSON is UTF-8. Liveliness tokens have no application JSON payload.

| Key expression | Publisher / declarer | Subscriber / monitor | Purpose | Message type |
| --- | --- | --- | --- | --- |
| `openjarvis/devices/{device_id}/liveliness` | ESP32 firmware declares a Zenoh Liveliness Token | Python Host monitors token appearance and disappearance | Device connection availability | Zenoh Liveliness Token |
| `openjarvis/devices/{device_id}/status` | ESP32 firmware | Python Host | Firmware, WiFi, and sensor details on connect or state change | `device.status` |
| `openjarvis/devices/{device_id}/commands/request` | Python Host | ESP32 firmware | Request an MVP operation | `command.request` |
| `openjarvis/devices/{device_id}/commands/response` | ESP32 firmware | Python Host | Correlated command result or error | `command.response` |
| `openjarvis/devices/{device_id}/telemetry/temperature` | ESP32 firmware | Python Host | Unsolicited temperature reading | `temperature.telemetry` |

The firmware declares its token after its Zenoh session is connected and its command subscriber is ready. It undeclares the token when it intentionally stops serving the device; Zenoh also reports it gone when the declaring session closes. The host marks the device unavailable when the token disappears and fails any still-pending call with `DEVICE_UNAVAILABLE`; an already matched response is returned normally. The host does not retry automatically. It subscribes to liveliness changes and obtains the initial token snapshot during startup. Zenoh specifies that live tokens are visible to liveliness subscribers and that disappearance is reported when a token is undeclared or its session closes ([Liveliness specification](https://spec.zenoh.io/spec/1.0.0/concepts/entities.html), [official Liveliness API overview](https://zenoh.io/blog/2023-06-05-charmander2/)). The exact API and firmware support must be checked against the Zenoh and Zenoh-Pico versions selected.

Liveliness is the connection-availability signal, so no application heartbeat is required. `device.status` remains for descriptive state and is published when the device becomes ready and when firmware, WiFi, or sensor state changes. It need not be periodically republished. A live token does not imply a healthy sensor.

## Message Format and Versioning

Use compact JSON encoded as UTF-8. It is straightforward to inspect and parse on both endpoints and is sufficient for the MVP's small messages. Receivers validate JSON, type, required fields, value ranges, and the key-path device ID. Messages with an unsupported `schema_version` are rejected; command requests receive `UNSUPPORTED_SCHEMA` when their ID can be parsed, and hosts ignore unsupported device messages while recording a protocol error.

All JSON messages have `schema_version` (integer, initially `1`), `id`, `type`, and `device_id`. A request also has `session_id`, `sequence`, and `payload`. A response echoes `id`, `session_id`, `sequence`, and `device_id`; it has either `payload` or `error`. ESP32-published status, response, and telemetry messages also include `boot_id` and `timestamp_ms`. `boot_id` and `timestamp_ms` are absent from host requests because the host does not need device uptime to issue commands.

The host creates a UUIDv4 `session_id` once at process start, a new UUIDv4 `id` for every command, and increments an unsigned 32-bit `sequence` from 1 for commands to each device in that session. Sequence numbers are strictly increasing per device, with at most one command in flight per device. IDs and session IDs are opaque strings; sequence is not embedded in `id`. ESP32-published status and telemetry IDs are unique strings within a boot, for example `<device_id>-<boot_id>-<counter>`.

The ESP32 generates a random UUIDv4 `boot_id` once at boot. It distinguishes messages from different firmware executions. `timestamp_ms` is a monotonically increasing unsigned 64-bit millisecond count since that boot. Firmware extends the 32-bit `millis()` counter across rollover (about 49.7 days); it must not allow the exposed timestamp to wrap during a boot. The host compares timestamps only when `boot_id` matches. Values from different boot IDs are incomparable. No synchronized clock or NTP is required.

## Command Messages

Before publishing a request, the host subscribes to the device response key and records the pending `(device_id, session_id, sequence, id)` tuple. It then publishes to the request key. It accepts a response only if all four correlation fields match. Host application timeouts remain required even with Reliable delivery.

### Set RGB LED

`led.set` is the only MVP LED operation. When `on` is `true`, `rgb` is required and each channel must be an integer from 0 through 255. When `on` is `false`, the LED is off and `rgb` may be omitted. Color is represented only as RGB channel values; names, strings, and out-of-range values are unsupported.

```json
{
  "schema_version": 1,
  "id": "0bb19e8e-28d9-4c4a-9b01-f05d156cd456",
  "type": "command.request",
  "device_id": "esp32-01",
  "session_id": "e55e5131-9696-4057-a45d-eefc2baf02ad",
  "sequence": 42,
  "payload": {
    "operation": "led.set",
    "on": true,
    "rgb": {"r": 0, "g": 128, "b": 255}
  }
}
```

Successful response:

```json
{
  "schema_version": 1,
  "id": "0bb19e8e-28d9-4c4a-9b01-f05d156cd456",
  "type": "command.response",
  "device_id": "esp32-01",
  "session_id": "e55e5131-9696-4057-a45d-eefc2baf02ad",
  "sequence": 42,
  "boot_id": "c12e96d7-0631-41c1-8c31-f025df2dc130",
  "timestamp_ms": 123456,
  "payload": {"operation": "led.set", "state": "applied"}
}
```

### Read Temperature

`temperature.read` requests one DHT22 or equivalent sensor measurement. Its payload contains the explicit `operation` and no other fields. A successful response contains the value in degrees Celsius.

```json
{
  "schema_version": 1,
  "id": "2f86217f-2ccd-4d05-b8a9-03ea927d8ce3",
  "type": "command.request",
  "device_id": "esp32-01",
  "session_id": "e55e5131-9696-4057-a45d-eefc2baf02ad",
  "sequence": 43,
  "payload": {"operation": "temperature.read"}
}
```

Successful response:

```json
{
  "schema_version": 1,
  "id": "2f86217f-2ccd-4d05-b8a9-03ea927d8ce3",
  "type": "command.response",
  "device_id": "esp32-01",
  "session_id": "e55e5131-9696-4057-a45d-eefc2baf02ad",
  "sequence": 43,
  "boot_id": "c12e96d7-0631-41c1-8c31-f025df2dc130",
  "timestamp_ms": 124010,
  "payload": {"operation": "temperature.read", "temperature_c": 23.8}
}
```

Failed response example:

```json
{
  "schema_version": 1,
  "id": "2f86217f-2ccd-4d05-b8a9-03ea927d8ce3",
  "type": "command.response",
  "device_id": "esp32-01",
  "session_id": "e55e5131-9696-4057-a45d-eefc2baf02ad",
  "sequence": 43,
  "boot_id": "c12e96d7-0631-41c1-8c31-f025df2dc130",
  "timestamp_ms": 124010,
  "error": {"code": "SENSOR_UNAVAILABLE", "message": "Temperature sensor unavailable"}
}
```

## Telemetry and Device Status

Status is published when the device is ready and when its reported state changes. It is not a heartbeat or retained snapshot. A host uses Liveliness for immediate availability and treats detailed status fields as unknown until it receives a status publication. `wifi_connected` and `temperature_sensor` describe device details; connection availability is represented by Liveliness.

```json
{
  "schema_version": 1,
  "id": "esp32-01-status-12",
  "type": "device.status",
  "device_id": "esp32-01",
  "boot_id": "c12e96d7-0631-41c1-8c31-f025df2dc130",
  "timestamp_ms": 125000,
  "payload": {
    "firmware_version": "0.1.0",
    "wifi_connected": true,
    "temperature_sensor": "ready"
  }
}
```

`temperature_sensor` is `ready`, `unavailable`, or `error`. Temperature telemetry is unsolicited and published on the temperature key when a valid reading is available; no interval is mandated.

```json
{
  "schema_version": 1,
  "id": "esp32-01-temperature-18",
  "type": "temperature.telemetry",
  "device_id": "esp32-01",
  "boot_id": "c12e96d7-0631-41c1-8c31-f025df2dc130",
  "timestamp_ms": 125500,
  "payload": {"temperature_c": 23.8}
}
```

An explicit `temperature.read` result is sent only as its correlated response. It is not also published as telemetry unless it is independently selected for the unsolicited stream.

## Reliability and Error Handling

Command response errors use this shape:

```json
{
  "code": "INVALID_ARGUMENT",
  "message": "RGB channel out of range"
}
```

`code` is a stable machine-readable value; `message` is short diagnostic text and must not be used for program logic.

| Condition | Detected by | Behavior |
| --- | --- | --- |
| Unknown operation | ESP32 | Respond `UNKNOWN_COMMAND`; do not execute. |
| Malformed JSON, missing fields, wrong types, or invalid values | Host and ESP32 at their respective boundaries | Reject; the device responds `INVALID_ARGUMENT` when the request ID and correlation fields can be parsed. |
| Unsupported schema version | Receiving endpoint | Reject; device responds `UNSUPPORTED_SCHEMA` when it can correlate the request. |
| Reused request ID with different request fields | ESP32 | Respond `ID_CONFLICT`; do not execute. |
| Known but unavailable operation | ESP32 | Respond `UNSUPPORTED_OPERATION`; do not execute. |
| Missing sensor or failed measurement | ESP32 | Respond `SENSOR_UNAVAILABLE` or `SENSOR_READ_FAILED`; never return a fabricated value. |
| Device or Zenoh session unavailable before publish, including lost Liveliness | Python Host | Return `DEVICE_UNAVAILABLE` to the Python tool. |
| No matching response before the host deadline | Python Host | Return `TIMEOUT`; do not present the command as successful. |
| ESP32 boot changes while a command is pending | Python Host | Return `EXECUTION_UNKNOWN`; do not retry or report success. |
| Older sequence in the active session | ESP32 | Respond `STALE_COMMAND`; do not execute. |
| Request from a retired host session | ESP32 | Respond `STALE_SESSION`; do not execute. |
| New host session after session-history limit | ESP32 | Respond `SESSION_LIMIT`; do not execute until reboot. |

### Duplicate and Restart Policy

The ESP32 keeps a proposed maximum of 16 cached responses for the active session, each retained for a proposed 10 minutes. It also keeps up to 32 session IDs seen since boot (about 512 bytes when stored as UUID bytes). These are initial design parameters, not measured values. When the response cache is full, evict the oldest response; do not block new commands. The firmware also keeps the highest accepted sequence for the active session. A duplicate with a cached `id` and an identical request returns the cached response and never re-executes. Reusing an `id` with different request fields returns `ID_CONFLICT`. A duplicate or older sequence whose response expired or was evicted receives `STALE_COMMAND`; the sequence high-water mark remains, so cache expiration cannot make that command executable again in the active session. When a new, unseen session arrives, the firmware retires the active session, resets the sequence high-water mark, and accepts the new session. Requests from any previously seen, now inactive session receive `STALE_SESSION`.

Session history is not evicted: with random UUIDv4 session IDs, no synchronized clock, and no persistent state or session negotiation, the ESP32 cannot prove that an evicted ID is new rather than retired. At the proposed limit of 32 IDs, the active session remains usable, but every new session is rejected with `SESSION_LIMIT` until the ESP32 reboots. This is an intentional fail-closed operational limit; restarting only the Python Host cannot recover it. The limit and restart procedure are proposed design parameters, not measured values. A host timeout does not cause a retry. If the host explicitly retries an uncertain request while the same ESP32 boot is still known, it republishes the exact same `id`, `session_id`, and `sequence`.

The host starts each new session's per-device sequence at `1`. The ESP32 accepts the first positive sequence it observes for an unseen session, because the host may have remained running across an ESP32 reboot and its sequence may already be higher. It records that value as the session high-water mark; later requests must have a higher sequence or are duplicates/stale. Session IDs are remembered until ESP32 reboot, so requests from a previously seen session cannot become active again during that boot. No session negotiation is required. The request cache and session history are volatile and reset on ESP32 reboot. Deduplication is guaranteed only within the current firmware boot; an old request delivered after a reboot cannot always be distinguished from the first request of a still-running host session.

If the ESP32 restarts during a command, the host can observe a new `boot_id` but cannot know whether the operation completed before the response was lost. For example, the host publishes `led.set`, firmware applies the LED state, then reboots before publishing the response. On detecting the new `boot_id`, the host marks every affected pending request `EXECUTION_UNKNOWN`, does not retry it, and does not report it as successful. This is a host-side tool error, not a fabricated `command.response` from the ESP32. `led.set` is idempotent when repeated with the same target state, but this property must not be assumed for every hardware operation. Exactly-once execution across ESP32 restarts is not guaranteed without persistent deduplication state.

The ESP32 detects invalid requests, unsupported operations, and sensor failures. The host detects local Zenoh/device unavailability and response timeouts. A disconnected device cannot send an error response; Liveliness disappearance and host-side timeout provide the failure signal.

## QoS and Timing

Use Reliable delivery for requests, responses, and status; use BestEffort for temperature telemetry, where losing an individual sample is acceptable. Reliable transport does not replace request IDs, response correlation, or firmware duplicate handling. Before publishing each request, the host subscribes to its response key. The host remains responsible for application-level timeouts.

| Message | Initial reliability | Rationale |
| --- | --- | --- |
| `commands/request` | Reliable | Avoid losing an actuator or measurement request in transit. |
| `commands/response` | Reliable | Deliver the correlated result or error. |
| `status` | Reliable | Deliver device detail changes. |
| `telemetry/temperature` | BestEffort | Individual samples may be lost; stale retransmission is not required. |

Zenoh defines Reliable and BestEffort delivery, but exact API names and configuration depend on the Zenoh/Zenoh-Pico versions selected and must be validated during implementation ([official QoS specification](https://spec.zenoh.io/spec/1.0.0/concepts/qos.html)). Do not infer application-level exactly-once behavior from Reliable transport.

Initial design targets, not measured performance: allow up to 3 seconds for an LED command and 5 seconds for a temperature read. The host starts the deadline when publishing and reports `TIMEOUT` if no matching response arrives. Limit command requests to 512 bytes and status, response, and telemetry messages to 512 bytes each, including the JSON envelope. These are proposed bounds for the ESP32-WROOM-32D, not measurements.

## Security and Validation

- Validate the key path device ID against the envelope `device_id`; validate schema version, required fields, types, ranges, and operation before acting.
- Accept only `led.set` and `temperature.read`; never execute arbitrary commands or code received over Zenoh.
- Validate RGB channels and sensor requests in both the Python tools layer and firmware.
- OpenJarvis has no direct GPIO or Zenoh protocol access; only registered Python tools can request hardware operations.
- Keep firmware command handling deterministic and independent of LLM response timing.
- Authentication and encryption are out of scope for the MVP. They may be considered later if the deployment threat model requires them.
