# System Architecture

The system connects a local AI agent on a Linux PC to ESP32 hardware through a Python host application and Eclipse Zenoh. The [architecture diagram](diagrams/system-architecture.svg) is generated from its [DOT source](diagrams/system-architecture.dot).

## Components and Ownership

| Component | Ownership | Responsibility |
| --- | --- | --- |
| OpenJarvis | External dependency | Interprets natural language requests and selects tools. OpenJarvis is maintained by its [upstream project](https://github.com/open-jarvis/openjarvis), which identifies its license as Apache-2.0. Its code and functionality are not owned by this project. |
| Python Host | Project-owned | Executes registered tools, validates arguments, and manages device communication. |
| Eclipse Zenoh | External dependency | Provides host-to-device communication middleware. See the [official Eclipse Zenoh project](https://github.com/eclipse-zenoh/zenoh). |
| ESP32 | Project-owned | Runs firmware that performs deterministic hardware execution, acquires sensor readings, and controls actuators. |
| Hardware | Project-owned system hardware | MVP peripherals: RGB LED and DHT22 temperature sensor or equivalent. |

## Communication Flows

1. **Actuator control:** user request → OpenJarvis → Python tool → Zenoh → ESP32 → hardware.
2. **Sensor query:** user request → OpenJarvis → Python tool → Zenoh → ESP32 → sensor reading → agent response.
3. **Failure handling:** communication errors, timeouts, unavailable devices, and invalid measurements are reported as failures; they are not converted into successful results.

Message formats and detailed protocol behavior are defined separately in Issue #2.

## Security Principles

- The LLM has no direct GPIO access.
- Only explicitly registered tools can perform hardware operations.
- Validate all tool arguments and reject unsupported commands.
- Bound command execution time and report communication failures.
- Never fabricate successful execution or sensor readings.
- Keep embedded execution independent of LLM response timing.

## MVP Scope

- ESP32-WROOM-32D with RGB LED control.
- Temperature acquisition using a DHT22 or equivalent sensor.
- A local AI agent running on a Linux PC.
- A Python host application and Eclipse Zenoh communication.
