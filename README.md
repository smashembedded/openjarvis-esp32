# openjarvis-esp32
Connecting local AI agents powered by OpenJarvis with ESP32 devices using Eclipse Zenoh.

## Architecture

![System architecture](docs/architecture/diagrams/system-architecture.svg)

See [System Architecture](docs/architecture/system-architecture.md) for component responsibilities, communication flows, security principles, and MVP scope.
See [OpenJarvis integration research](docs/integration/openjarvis-integration-research.md) for the investigated tool interfaces and proposed hardware-tool boundary.

## Development Requirements

Graphviz is required to regenerate architecture diagrams on Ubuntu or Debian:

```bash
sudo apt update
sudo apt install graphviz
```

Verify the installation with `dot -V`. Generate the architecture SVG from its editable source with:

```bash
dot -Tsvg \
  docs/architecture/diagrams/system-architecture.dot \
  -o docs/architecture/diagrams/system-architecture.svg
```

DOT files are the editable source of truth; SVG files are generated artifacts and must not be edited manually. Graphviz is a development tool, not a runtime dependency.

See [Development Setup](docs/development/setup.md) for firmware and Python host environment instructions.
