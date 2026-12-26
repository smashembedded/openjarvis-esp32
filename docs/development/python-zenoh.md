# Python Zenoh Bridge

## Runtime and compatibility

The host pins the official Python binding `eclipse-zenoh==1.10.2`, matching the ESP32's Zenoh-Pico 1.10.2 protocol release. Zenoh Python uses the Rust Zenoh implementation; the APIs used here are `Config.insert_json5`, `zenoh.open`, `Session.declare_subscriber`, `Session.declare_publisher`, `Session.liveliness().declare_subscriber(..., history=True)`, `Publisher.put`, and entity/session `undeclare`/`close`. This is Pub/Sub plus Liveliness; the bridge does not use Query/Queryable for application data.

The project supports Python `>=3.10,<3.14`. The published 1.10.2 wheels use the CPython 3.9 stable ABI, which covers CPython 3.10–3.13 on the listed wheel platforms. Upstream's README test list currently ends at Python 3.12, so Python 3.13 wheel compatibility is available but upstream test coverage for 3.13 is not claimed. Source builds require Rust; prefer a published wheel.

## Install and connect

From the repository root:

```bash
cd host/python
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[dev]"
```

The default client configuration connects in client mode to `tcp/127.0.0.1:7447`. Pass `ZenohClientConfig(connect_endpoints=("tcp/router-host:7447",))` to use another router locator. The configured Zenoh router must be reachable and permit the application keys. Set additional Zenoh settings through a future configuration extension if deployment needs them; this MVP exposes mode and connect endpoints only.

## Public API and behavior

The bridge is synchronous for callers and uses Zenoh callbacks only to update state and signal waiting command calls:

```python
from openjarvis_esp32_host import ZenohClient, ZenohClientConfig

config = ZenohClientConfig(connect_endpoints=("tcp/192.0.2.10:7447",))
with ZenohClient(config) as client:
    devices = client.get_available_devices()
    result = client.send_command(
        "esp32-01",
        "led.set",
        {"on": True, "rgb": {"r": 255, "g": 0, "b": 0}},
        timeout=3.0,
    )
```

`send_command(device_id, operation, payload, timeout=...)` is hardware-agnostic. It creates a UUIDv4 request ID, uses the client's UUIDv4 Host session ID, and allocates an increasing unsigned 32-bit sequence per device. It serializes compact UTF-8 JSON, counts the complete envelope against the Issue #2 512-byte request limit, and publishes with Reliable delivery and `BLOCK` congestion control. A response subscription for that exact device key and its pending correlation tuple are in place before publish.

The API permits requests to different devices concurrently and enforces the contract's one in-flight request per device. A response completes a request only if its request ID, device ID, session ID, and sequence all match. A malformed or mismatched response is rejected, and the request keeps waiting for a valid response or its timeout; rejected responses do not extend the timeout. A matching negative firmware response raises `CommandRejectedError` for defined rejection codes or `CommandExecutionFailedError` for other device error codes. Both expose the original firmware `code` and `message`.

## Device discovery and status

The client listens to `openjarvis/devices/*/liveliness` with Zenoh Liveliness history enabled, so currently live tokens and later appearance/disappearance are observed through one subscriber. `get_available_devices()` returns IDs with present tokens only. A DELETE marks the device unavailable and fails a pending request for it with `DeviceUnavailableError`.

The client subscribes to `openjarvis/devices/*/status`. Valid `device.status` messages update `DeviceStatus`: device ID, boot ID, firmware version, WiFi state, temperature-sensor state, device timestamp, and current Liveliness availability. Invalid messages are logged and ignored (see [Protocol error logging](#protocol-error-logging)); they do not terminate Zenoh reception. `get_device_status()` returns `None` only when no valid status has arrived for that ID; `available` always reflects current Liveliness.

### Wildcard subscriptions

The communication contract says that the host subscribes to each device's exact key. Responses and temperature telemetry follow this. Liveliness and status use one wildcard subscription each:

- **Liveliness:** required for discovery. The host does not know the device IDs in advance, so it has no exact keys to subscribe to.
- **Status:** not required for discovery, but it avoids losing a message. The firmware publishes its status right after its Liveliness token. A host that subscribes to the exact key only after seeing the token can be too late, and status is not repeated or retained.

Devices still publish on exact keys only. The client checks that the device ID in a status message matches its key. The cost of the wildcard is that the host receives the status of every device on the same Zenoh network.

## Temperature telemetry

`subscribe_temperature(device_id, callback)` subscribes to `openjarvis/devices/{device_id}/telemetry/temperature` and passes each valid message to the callback as a `TemperatureReading`: `device_id`, `boot_id`, `message_id`, `timestamp_ms`, and `temperature_c`.

```python
from openjarvis_esp32_host import TemperatureReading


def on_temperature(reading: TemperatureReading) -> None:
    print(reading.device_id, reading.temperature_c)

with client.subscribe_temperature("esp32-01", on_temperature):
    ...  # readings arrive until the block ends
```

- The callback runs on a Zenoh thread. Return quickly, and do not call `send_command` from it. An exception in the callback is logged and does not stop later readings.
- The device does not have to be online when subscribing. `TemperatureSubscription.close()` or closing the client ends the subscription.
- Telemetry is BestEffort, so readings may be lost. `timestamp_ms` counts from ESP32 boot and is comparable only between readings with the same `boot_id`.
- The bridge does not store readings or judge their age.

## Sessions and device restarts

- **One host process per device.** The host session ID belongs to the Python process and is shared by all its `ZenohClient` objects. When a second process sends a command to the same ESP32, the firmware retires the first session. The first process then receives `STALE_SESSION` for every command to that device until it is restarted or the ESP32 reboots. Different processes may control different devices. Do not `fork` a process after importing the package: the child would reuse the parent's session ID. With `multiprocessing`, use the `spawn` start method.
- **32 sessions per ESP32 boot.** Each Python process that sends a command to the device uses one session. After 32 sessions, the firmware rejects every new one with `SESSION_LIMIT`; the active session keeps working. Restarting the Python process does not help: reboot the ESP32. Frequent restarts during development can reach this limit.
- **ESP32 reboot.** The firmware forgets its sessions, sequence numbers, and cached responses. A running host keeps its session ID and continues its sequence, which the firmware accepts, so no host restart is needed. A process that had received `STALE_SESSION` can also become active again, which is another reason to run only one.
- **Command pending during a reboot.** The host reports `ExecutionOutcomeUnknownError` if it sees a new `boot_id` in a status or telemetry message. This requires a boot ID already known from an earlier message of that device. Otherwise, or if the Liveliness token disappears first, the result is `RequestTimeoutError` or `DeviceUnavailableError`. The command may have run in all three cases.

## Timeouts and error semantics

The `timeout` of `send_command` starts immediately before the request is published and includes the publication itself.

Requests use `BLOCK` because Zenoh's default, `DROP`, can silently discard even a Reliable message when the link is congested. With `BLOCK`, publishing waits for space instead. This has three consequences on a stalled connection:

- Zenoh cannot interrupt a blocked publication, so `send_command` can return later than `timeout`. In local tests a stalled router delayed it by up to about 10 seconds. An outcome received in the meantime is still reported; otherwise the result is `RequestTimeoutError`.
- Ctrl+C takes effect, and `close()` completes, only when Zenoh stops blocking.
- After about 5 seconds Zenoh closes the connection and discards the waiting messages without an error. `BLOCK` therefore does not guarantee delivery.

A command that timed out may still have been sent, and may still run.


- `InvalidRequestError`: invalid IDs/arguments, non-JSON values, or a request over 512 encoded bytes.
- `DeviceUnavailableError`: no current Liveliness token or a token disappears while a request is pending.
- `RequestTimeoutError`: no matching response before the caller's deadline. No automatic retry occurs; the command may have run without a response.
- `ExecutionOutcomeUnknownError`: a changed `boot_id` is observed while a request is pending. The request is not retried and must not be reported as successful.
- `CommandRejectedError`: a valid correlated response says the device rejected the command.
- `CommandExecutionFailedError`: a valid correlated response reports another device-side failure.
- `RequestInProgressError`: another command to the same device is still pending in this process.
- `CommunicationError` / `ZenohConnectionError`: publish/client lifecycle or session setup failure. Closing the client resolves every pending call with `CommunicationError`.

An ESP32 reboot invalidates pending requests as `ExecutionOutcomeUnknownError` when the new boot ID is observed. Exactly-once execution across reboot is not guaranteed. A timeout is distinct from a reboot indication and remains a `RequestTimeoutError` per the Issue #2 contract. Do not retry either automatically.

An interruption such as Ctrl+C is raised to the caller unchanged and releases the device, so the next command can be sent. The interrupted command is not cancelled on the ESP32 and may still run; its late response is ignored.

## Protocol error logging

Invalid liveliness keys, status, telemetry, and responses are logged as `WARNING` by the logger `openjarvis_esp32_host.zenoh_client`. Each record has the attributes `device_id`, `message_type`, `reason`, and `suppressed`. Received content and command payloads are never logged.

The same combination of device, message type, and reason is logged at most once per 60 seconds; `suppressed` counts the repetitions left out since the previous record. Late, repeated, and other hosts' responses are normal and are logged only at `DEBUG`.

## Tests

Three levels of evidence are kept separate:

| Level | What it shows | Status |
| --- | --- | --- |
| Unit tests | Bridge logic against a fake Zenoh module | Automated, default |
| Integration tests | Bridge over real Zenoh sessions and a local router, with a simulated device | Automated, run on request |
| Hardware validation | Bridge with a physical ESP32 | Not performed |

### Unit tests and static checks

```bash
cd host/python
python -m pytest
ruff check .
ruff format --check .
python -m pip check
```

### Integration tests

```bash
cd host/python
python -m pytest -m integration
```

The tests start and stop their own router on a free loopback port, so no router installation or ESP32 is needed. The router and the simulated device run on the pinned `eclipse-zenoh` package. They cover discovery, correlation, concurrent devices, device loss, router restart, client shutdown, device reboot, timeouts, a blocked publication, and telemetry.

To run a router for manual experiments on the same computer:

```bash
python tests/integration/zenoh_router.py --port 7447
```

It accepts only local connections. A physical ESP32 needs a router reachable over the network; see [ESP32 Zenoh Setup](zenoh-setup.md).

### Hardware validation limits

The integration tests do not establish interoperability with the ESP32: the simulated device uses neither the project firmware nor Zenoh-Pico. Still to be verified on hardware are discovery, a correlated command, device and WiFi loss, reboot during a command, and `STALE_SESSION`/`SESSION_LIMIT` handling. Real temperature telemetry also requires the sensor firmware, which is not implemented yet.

## References

- [Official Zenoh Python API and examples](https://github.com/eclipse-zenoh/zenoh-python)
- [Zenoh Python 1.10.2 API documentation](https://zenoh-python.readthedocs.io/en/1.10.2/)
- [Zenoh Python 1.10.2 release](https://github.com/eclipse-zenoh/zenoh-python/releases/tag/1.10.2)
- [Zenoh-Pico 1.10.2 documentation](https://zenoh-pico.readthedocs.io/en/1.10.2/)
- [Issue #2 communication contract](../communication/zenoh-interface.md)
