# OpenJarvis Integration Research

## Scope and upstream snapshot

This is a source-based review of the OpenJarvis project, not an integration implementation. The upstream `main` ref resolved on 2026-12-20 to commit [`fc8b1149f0f8e3f58305dc7f06ab5738002ed3fd`](https://github.com/open-jarvis/OpenJarvis/commit/fc8b1149f0f8e3f58305dc7f06ab5738002ed3fd). The repository derives its package version from Git tags, so the commit is the reproducible source identifier used here.

The target boundary remains: OpenJarvis chooses a Python hardware tool; project code owns validation and Zenoh; firmware owns GPIO and device execution. OpenJarvis must not address GPIO or the ESP32 directly.

## Verified OpenJarvis interfaces

### Agent and native tools

`Jarvis`/`SystemBuilder` builds a configured system from an engine, model, agent, and tools. The `orchestrator` agent is a multi-turn tool-using agent. In its function-calling mode it supplies tool definitions to the configured inference engine, parses returned tool calls, invokes them, and puts results back into the conversation. Its structured mode is a separate text protocol. Thus tool choice is made by the model through the selected agent's tool-call loop; it is not a separate hardware-specific router. Tool execution is independent of which model backend is used only when that engine supports the selected agent's tool-call mode.

The native extension API is `BaseTool` (`spec` property and `execute(**params) -> ToolResult`) plus a `ToolSpec` containing a name, description, and JSON-schema-like `parameters`. `@ToolRegistry.register("name")` registers a tool class at import time. `SystemBuilder` resolves requested registered names into instances and passes them to a `ToolExecutor`; tools are exposed to the agent as function definitions. A custom native tool can therefore be project-owned without editing upstream files, but its module must be imported in the OpenJarvis process before registry resolution. The reviewed public docs do not establish an automatic third-party Python plugin/module loader.

`ToolExecutor` parses JSON arguments and rejects malformed JSON or a non-object argument value. It dispatches `execute`, and converts unknown tool names, parsing errors, and raised exceptions to failed `ToolResult`s. The tool itself must validate argument fields, types, and ranges; the schema describes arguments but does not replace runtime validation. A `ToolResult` provides `tool_name`, textual `content`, and boolean `success` (with optional latency/metadata fields). Agent loops return tool output to the model as an observation, including failures; the model then generates its user-facing response. The framework does not prove that the model's final prose is truthful, so the tool must return an explicit failure and the integration prompt must forbid claiming success without a confirmed device result.

### MCP and external processes

External MCP is supported in the reviewed implementation. `SystemBuilder` reads `[tools.mcp]` server configuration, creates an `MCPClient`, discovers tools through MCP `tools/list`, and wraps each in `MCPToolAdapter` as a native `BaseTool`. `MCPToolAdapter.execute()` calls MCP `tools/call` and returns a `ToolResult`; an MCP `isError` or an exception becomes `success=False`. Per-server include/exclude filters are available. OpenJarvis supports Streamable HTTP (`url`) and stdio (`command`/`args`) transports. Stdio launches a local subprocess; HTTP talks to a separate reachable service. Server startup/discovery failures are logged and skipped, while a runtime call failure is returned to the agent as a failed tool result.

OpenJarvis also contains an MCP server implementation that exposes OpenJarvis tools outward. That is the opposite direction from this project’s need. The relevant interface here is OpenJarvis as MCP client, consuming a project-owned hardware server.

## Approach comparison

| Approach | Fit and trade-offs |
| --- | --- |
| Native `BaseTool` + registry | Verified and light at runtime. Tool schema and results integrate directly with `ToolExecutor`; no MCP dependency or process boundary is needed. It requires the project tool module to be imported inside the OpenJarvis process and its Zenoh client/lifecycle to share that process. This couples the host integration to OpenJarvis Python APIs and complicates independent host operation. No OpenJarvis core fork is required. |
| External MCP server | Verified in current OpenJarvis and intended for external tools. A project-owned Python service exposes the hardware operation via MCP; OpenJarvis discovers it from config and wraps it as a native tool. Stdio is a simple local-process option; Streamable HTTP supports a separately managed service. It adds MCP transport/protocol code and lifecycle/error handling but keeps Zenoh and tool validation outside OpenJarvis and avoids upstream modifications. The configured local LLM is still used by the same agent tool loop. |
| Custom non-MCP Python service/adapter | No generic arbitrary RPC/plugin interface was found in the inspected tool path. Native tools execute in-process; external services are integrated through the verified MCP adapter. A bespoke HTTP/IPC adapter would require project-specific glue in the OpenJarvis process and would be less aligned with its public extension surface. |

## Recommendation and proposed RGB flow

Use a project-owned Python MCP server as the boundary between OpenJarvis and the Python Host. Keep `set_led` and future hardware tools in project code; the server can call the same project-owned host layer that manages Zenoh. Start with stdio if OpenJarvis and the host run on the same machine and can share one lifecycle; choose Streamable HTTP if they need separate supervision or deployments. Do not have OpenJarvis connect to Zenoh or the ESP32.

Proposed first tool schema:

```text
set_led(on: boolean, r: integer 0..255, g: integer 0..255, b: integer 0..255)
```

The MCP tool description should state that channel values are required and meaningful when `on=true`; `on=false` requests OFF. At runtime the project tool validates arguments again, selects the device, sends the existing `led.set` request through Zenoh, waits for its correlated response, and returns a result that distinguishes confirmed applied state from failure. Register future `get_temperature()` and `get_device_status()` as additional named tools with their own schemas; no generic command framework is needed.

For “Turn the LED red,” the agent may select `set_led(on=true, r=255, g=0, b=0)`. OpenJarvis passes the JSON-schema arguments to MCP, the Python tool maps them to the Issue #2 Zenoh envelope, and the correlated firmware response determines the tool outcome. Only a confirmed successful response may produce a success result. An ESP32 error, device loss, timeout, or `EXECUTION_UNKNOWN` must produce a failed tool result with a stable machine-readable outcome in its content. Do not retry an uncertain operation automatically. OpenJarvis returns the tool result to the agent as an observation, but final natural-language generation is still model behavior; descriptions and system instructions can reduce false claims, not mathematically guarantee that a model will never make one. If a hard guarantee is required, the application must gate or replace final success wording based on the tool result outside the model.

## Errors, timeouts, and runtime dependencies

The Python tool should validate before sending. Invalid arguments map to a failed tool result without issuing a Zenoh request. Use distinct result codes in JSON text for `INVALID_ARGUMENT`, `DEVICE_UNAVAILABLE`, `TIMEOUT`, and `EXECUTION_UNKNOWN`; preserve the firmware's existing stable error code for a correlated negative response (for example `UNSUPPORTED_OPERATION` or `SENSOR_READ_FAILED`). Do not rely on free-form message wording or OpenJarvis `ToolResult.success` alone to distinguish outcomes. Set `success=True` only for confirmed firmware success. If communication is lost after publication or a new `boot_id` is observed, report the outcome as unknown, never as success.

The MCP adapter converts server `isError` and transport exceptions into `success=False`. Tool calls run in-process in the adapter's executor, while stdio/HTTP transport crosses to the external Python service. Upstream MCP docs describe a 10-second HTTP connect timeout and 60-second request timeout; these are longer than the Zenoh interface's initial 3-second LED target, so the hardware tool must enforce its own protocol deadline and return promptly. The docs do not establish an equivalent fixed stdio call deadline; configure/enforce one in project code and test subprocess shutdown behavior.

The integration depends on an OpenJarvis installation with MCP enabled and a local LLM engine/model configured. Its MCP client and transports are part of OpenJarvis; the reviewed project dependencies include `httpx` for HTTP. Stdio additionally needs the project Python environment and server command available to OpenJarvis. The hardware server needs a Python MCP server implementation plus the project's Python Zenoh client/runtime and device configuration; the reviewed upstream client does not establish which server library this project should choose. HTTP additionally needs a reachable endpoint and transport security appropriate to the deployment. This issue does not add or implement those dependencies, and no OpenJarvis dependency is added to this repository.

## Limitations and unresolved questions

- The source confirms the public MCP configuration and adapter path, but the eventual deployment must choose stdio versus HTTP and define process ownership, restart policy, and credentials/network protection.
- OpenJarvis's tool schema is exposed to the model; runtime Python validation remains mandatory.
- A failed tool result is shown to the model, but current agent completion does not provide a verified hard guarantee over final prose. A deterministic output gate is needed if “never report success incorrectly” is a strict system property.
- MCP docs describe transport and discovery failure behavior; the project must decide whether startup should continue without hardware tools or fail the hardware-control application closed.
- The Python Host/Zenoh tool layer is not implemented by this research issue.

## Upstream references

The following paths are from the upstream commit recorded above:

- [`src/openjarvis/agents/orchestrator.py`](https://github.com/open-jarvis/OpenJarvis/blob/fc8b1149f0f8e3f58305dc7f06ab5738002ed3fd/src/openjarvis/agents/orchestrator.py) — tool-calling loop and agent registration.
- [`src/openjarvis/tools/_stubs.py`](https://github.com/open-jarvis/OpenJarvis/blob/fc8b1149f0f8e3f58305dc7f06ab5738002ed3fd/src/openjarvis/tools/_stubs.py) — `BaseTool`, `ToolSpec`, and `ToolExecutor`.
- [`src/openjarvis/core/registry.py`](https://github.com/open-jarvis/OpenJarvis/blob/fc8b1149f0f8e3f58305dc7f06ab5738002ed3fd/src/openjarvis/core/registry.py) — decorator-based `ToolRegistry`.
- [`src/openjarvis/system/builder.py`](https://github.com/open-jarvis/OpenJarvis/blob/fc8b1149f0f8e3f58305dc7f06ab5738002ed3fd/src/openjarvis/system/builder.py) — configured tool resolution and external MCP discovery.
- [`src/openjarvis/tools/mcp_adapter.py`](https://github.com/open-jarvis/OpenJarvis/blob/fc8b1149f0f8e3f58305dc7f06ab5738002ed3fd/src/openjarvis/tools/mcp_adapter.py) — MCP-to-`BaseTool` conversion and error mapping.
- [`src/openjarvis/mcp/client.py`](https://github.com/open-jarvis/OpenJarvis/blob/fc8b1149f0f8e3f58305dc7f06ab5738002ed3fd/src/openjarvis/mcp/client.py) and [`src/openjarvis/mcp/transport.py`](https://github.com/open-jarvis/OpenJarvis/blob/fc8b1149f0f8e3f58305dc7f06ab5738002ed3fd/src/openjarvis/mcp/transport.py) — MCP client and stdio/Streamable HTTP transports.
- [Tool system guide](https://github.com/open-jarvis/OpenJarvis/blob/fc8b1149f0f8e3f58305dc7f06ab5738002ed3fd/docs/user-guide/tools.md) — tool API and CLI/SDK exposure.
- [External MCP server guide](https://github.com/open-jarvis/OpenJarvis/blob/fc8b1149f0f8e3f58305dc7f06ab5738002ed3fd/docs/user-guide/mcp-external-servers.md) — configuration, transports, and documented errors.
- [Python SDK guide](https://github.com/open-jarvis/OpenJarvis/blob/fc8b1149f0f8e3f58305dc7f06ab5738002ed3fd/docs/user-guide/python-sdk.md) — `Jarvis` system/agent usage.
- [OpenJarvis repository](https://github.com/open-jarvis/OpenJarvis) — upstream project.
