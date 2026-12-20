# Architecture Design Decisions

| Decision | Rationale | Consequence |
| --- | --- | --- |
| Run OpenJarvis externally on the PC. | Keep the local AI agent in its supported host environment. | OpenJarvis is installed and operated independently; this repository does not vendor it or include it as a Git submodule. See the [official OpenJarvis repository](https://github.com/open-jarvis/openjarvis) (Apache-2.0). |
| Use a Python Host between the agent and embedded communication. | Isolate agent/tool behavior from device transport and hardware operations. | Registered Python tools validate requests and manage device access. |
| Use Eclipse Zenoh for host-to-device communication. | Provide a dedicated communication middleware between the PC and ESP32. | The host and firmware communicate through Zenoh; it remains an external dependency, maintained by the [Eclipse Zenoh project](https://github.com/eclipse-zenoh/zenoh). |
| Let the ESP32 own deterministic hardware execution. | Hardware timing and control must not depend on variable LLM response time. | Firmware executes accepted commands and acquires sensor data independently of agent reasoning. |
| Require validation for hardware operations. | Prevent invalid or unsupported requests from reaching hardware. | Only registered tools may operate hardware, and tool arguments and commands are checked before execution. |
| Separate LLM reasoning from embedded control. | Keep natural-language interpretation outside the real-time device path. | The agent selects tools; the host and firmware enforce the command boundary and device behavior. |
