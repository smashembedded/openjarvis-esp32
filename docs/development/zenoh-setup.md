# ESP32 Zenoh Setup

## Selected implementation

The firmware uses Eclipse Zenoh-Pico **1.10.2** (`6a881c21dad1f778d0529eb9f297bea339016526`), pinned in `firmware/esp32/platformio.ini`. Upstream provides an Arduino/ESP32 publisher example and PlatformIO integration. The selected configuration uses Arduino on Espressif 32 platform 9.0.0, WiFi, and Zenoh-Pico's client mode. With an empty locator, Zenoh-Pico uses its default scouting behavior to find a router on the LAN. Use a Zenoh router reachable from the ESP32 network.

The pinned Zenoh-Pico 1.10.2 PlatformIO `extra_script.py` passes `FRAG_MAX_SIZE=4096`, `BATCH_UNICAST_SIZE=2048`, and `BATCH_MULTICAST_SIZE=2048`; these match the dependency's CMake defaults in `cmake/feature_config.cmake`. The project does not override them. Reliable publisher delivery and received-sample reliability inspection use Zenoh-Pico's **unstable C API**, enabled explicitly for this dependency. The pin must be reviewed before upgrading because this API can change. Authentication and TLS are not configured in this MVP.

## Firmware behavior

`WifiManager` remains responsible for WiFi. `ZenohManager` starts a session only after WiFi reports connected, declares the request subscriber and reliable status/response publishers, then declares the device Liveliness token. It closes the session and drops entities when WiFi disconnects or Zenoh reports the session closed. Failed setup is retried after five seconds. The Zenoh-Pico subscriber options in 1.10.2 have no reliability field; request publishers must therefore select Reliable. The callback also checks received sample reliability and drops non-Reliable requests. Zenoh-Pico's read and lease executor services subscriptions and session maintenance; callbacks only validate and enqueue bounded data. Zenoh-Pico is built with its automatic reconnect feature enabled for router/transport loss.

The contract keys are `openjarvis/devices/<device_id>/liveliness`, `openjarvis/devices/<device_id>/status`, `openjarvis/devices/<device_id>/commands/request`, `openjarvis/devices/<device_id>/commands/response`, and `openjarvis/devices/<device_id>/telemetry/temperature`. The default device ID is `esp32-01` in `firmware/esp32/include/config.h`; change it to a unique value containing only letters, digits, `_`, or `-`. The boot ID is a random UUIDv4 generated once per boot. Device timestamps extend `millis()` across rollover.

Incoming command data is bounded to 512 bytes and validated for JSON syntax and the basic Issue #2 envelope (`schema_version`, type, device ID, UUIDv4 request/session IDs, positive sequence, and object payload). Requests that cannot be correlated, or that carry another device ID, are dropped without a response; correlation requires a UUIDv4 request ID and session ID, a positive sequence, and this device's ID. Correlatable requests with an invalid envelope receive `INVALID_ARGUMENT`, and those with an unsupported integer schema version receive `UNSUPPORTED_SCHEMA`. The callback only queues the verdict; the main loop publishes the response, and these requests never reach the command handler. Up to four valid or rejected requests wait in a fixed-size queue. If it fills, the new request is dropped without blocking the Zenoh callback; the main loop emits a warning with the number dropped. The queue uses statically allocated storage and FreeRTOS queue operations to synchronize the Zenoh callback producer with the main-loop consumer. The future handler runs from the firmware main loop; its JSON buffer is valid only for the duration of that call. This issue does not implement application command execution or generate successful command results. Status and response output buffers remain bounded to 512 bytes. The contract's temperature key is `openjarvis/devices/<device_id>/telemetry/temperature`; temperature telemetry is not implemented in this issue.

## Session and duplicate protection

`CommandSession` (`firmware/esp32/include/command_session.h`) implements the [Duplicate and Restart Policy](../communication/zenoh-interface.md#duplicate-and-restart-policy). The main loop checks each request with a valid envelope before the command handler runs. Accepting a request consumes its sequence number, even if its operation arguments are then rejected. Its response is cached before publication, so an identical request can recover a response that was lost. Requests rejected for their envelope or schema version change no session state.

The state uses about 17.4 KB of static RAM: 16 cached request/response pairs and 32 session IDs. It is kept across Zenoh reconnects and cleared only by a reboot. Each host process that sends a command uses one of the 32 sessions, and a new session retires the previous one, so only one host process should command a device at a time.

## Host tests

`firmware/esp32/test/test_request_handling.cpp` compiles the firmware sources on a PC against the fakes in `firmware/esp32/test/host_stubs/`. It covers request validation, queueing, session protection, and responses. `firmware/esp32/test/test_command_session.cpp` tests `CommandSession` alone with injected time; its command is at the top of the file. After `pio run` has downloaded ArduinoJson, run from the repository root:

```bash
g++ -std=c++11 -Wall -Wextra -Werror -Ifirmware/esp32/test/host_stubs -Ifirmware/esp32/include \
  -isystem firmware/esp32/.pio/libdeps/esp32dev/ArduinoJson/src \
  firmware/esp32/test/test_request_handling.cpp firmware/esp32/src/main.cpp \
  firmware/esp32/src/zenoh_manager.cpp firmware/esp32/src/rgb_led.cpp -o /tmp/test_request_handling
/tmp/test_request_handling
```

The fakes do not verify real Zenoh, FreeRTOS, or hardware behavior.

## Build and troubleshooting

From the repository root:

```bash
cd firmware/esp32
pio run
```

The build downloads the pinned Zenoh-Pico and ArduinoJson dependencies. On first build, CMake compiles Zenoh-Pico for the ESP32 Arduino platform. The generated build uses more flash than the WiFi-only firmware; inspect PlatformIO's final RAM and Flash report after changes.

- **No Liveliness token:** check that WiFi connected and that a Zenoh router is reachable on the LAN.
- **Session setup fails:** confirm the selected router's transport is reachable and inspect serial messages beginning `[WARN] zenoh:`.
- **Memory pressure or session-open failure:** keep the configured batch and fragment sizes conservative; do not raise message limits without measuring available RAM.
- **No command callback:** verify the host publishes Reliable samples to `openjarvis/devices/<device_id>/commands/request` and sends a valid JSON envelope no larger than 512 bytes. Requests are dropped if the four-entry pending queue is full.

Compilation does not verify physical WiFi, router discovery, host interoperability, or end-to-end command delivery. Those require an ESP32 and a running Zenoh router/host.
