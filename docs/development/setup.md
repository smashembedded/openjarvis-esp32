# Development Setup

This repository keeps the ESP32 firmware and Python Host in separate projects. Hardware and Zenoh behavior are not implemented yet.

## Repository Layout

| Directory or file | Responsibility |
| --- | --- |
| `firmware/esp32/` | PlatformIO configuration and ESP32 firmware source. |
| `host/python/` | Python Host package, dependency/tool configuration, and Python tests. |
| `docs/architecture/` | System architecture, design decisions, and architecture diagrams. |
| `docs/communication/` | Host-to-device Zenoh interface contract. |
| `.gitignore` | Excludes firmware builds, Python environments, caches, and local files. |

There are no root `tests/` or `scripts/` directories yet because this setup has no shared tests or helper scripts to place there.

## System Requirements

- Linux, macOS, or Windows with Python 3.10–3.13.
- A USB data cable and ESP32-WROOM-32D DevKit-compatible board for firmware upload. A serial-port driver may be required on Windows or macOS.
- Internet access when installing PlatformIO packages or Python development tools.

## Development Tools

| Area | Tools and dependencies |
| --- | --- |
| Firmware | PlatformIO Core 6.2.0; Espressif 32 platform 9.0.0; Arduino framework supplied by that platform. |
| Python Host runtime | Python 3.10–3.13; no runtime third-party dependencies yet. |
| Python development | `setuptools` as the PEP 517 build backend; `pytest` and Ruff (`ruff`) for tests, linting, and formatting. These are development/build tools, not runtime dependencies. |
| Diagram editing | Graphviz, only when regenerating architecture SVGs (installation is documented in the root README). |
| Future integration | Zenoh and OpenJarvis are intentionally not installed or integrated in this issue. Their versions and APIs will be selected in later implementation issues. |

`host/python/pyproject.toml` is sufficient for package metadata, Python constraints, build backend, optional development dependencies, pytest settings, and Ruff settings. No separate requirements file is needed.

## ESP32 Firmware Environment

Install PlatformIO Core 6.2.0 in an isolated CLI environment with `pipx`. On Ubuntu or Debian:

```bash
sudo apt update
sudo apt install pipx
python3 -m pipx ensurepath
pipx install "platformio==6.2.0"
```

On macOS, install `pipx` with `brew install pipx`; on Windows, install it with `py -m pip install --user pipx`. Then run `pipx ensurepath` and `pipx install "platformio==6.2.0"`. Open a new shell if needed so `pipx` and `pio` are on `PATH`. PlatformIO downloads the pinned Espressif 32 platform and compiler packages on the first build.

The project targets `esp32dev`, the [PlatformIO board definition](https://docs.platformio.org/en/latest/boards/espressif32/esp32dev.html) for ESP32 DevKit-compatible boards with an ESP32-WROOM-32D module, using the Arduino framework. The Espressif 32 platform is pinned to 9.0.0 in `platformio.ini`; it supplies the framework and toolchain packages. The minimal `setup()` and `loop()` entry point confirms only that the toolchain builds; it contains no WiFi, Zenoh, LED, sensor, or application behavior.

From the repository root:

```bash
cd firmware/esp32
pio run
pio run -t upload
pio device monitor -b 115200
```

To select a serial port explicitly, add `--upload-port <port>` to the upload command and `--port <port>` to the monitor command, for example `/dev/ttyUSB0` on Linux or `COM3` on Windows. The `.pio/` directory contains generated build files and is ignored by Git.

## Python Host Environment

From the repository root, create and activate a virtual environment:

```bash
cd host/python
python3 -m venv .venv
source .venv/bin/activate
```

On Windows PowerShell, activate it with `.venv\Scripts\Activate.ps1`. Install the package and its development tools:

```bash
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

The editable install lets tests import the host package while keeping its source under `src/`. Python packages are declared in `pyproject.toml`; the `dev` extra contains only the test and quality tools.

Run the environment test, lint, and formatter checks with:

```bash
python -m pytest
ruff check .
ruff format --check .
```

Deactivate the virtual environment with `deactivate` when finished.

## Common Commands

| Purpose | Command (from the appropriate project directory) |
| --- | --- |
| Build firmware | `cd firmware/esp32 && pio run` |
| Upload firmware | `cd firmware/esp32 && pio run -t upload` |
| Monitor serial output | `cd firmware/esp32 && pio device monitor -b 115200` |
| Run Python tests | `cd host/python && python -m pytest` |
| Lint Python | `cd host/python && ruff check .` |
| Check formatting | `cd host/python && ruff format --check .` |

## Troubleshooting

- **`pio` not found:** open a new shell after `pipx ensurepath`, or add the reported pipx binary directory to `PATH`.
- **Upload cannot open the serial port:** check the USB cable and selected port. On Linux, grant the user serial-device access (commonly by adding the user to the `dialout` group and signing in again); on Windows, install the board's USB-to-serial driver if needed.
- **PlatformIO build cannot download packages:** confirm network access, then rerun `pio run`; the first build needs to download the platform and toolchain.
- **Python version rejected:** create `.venv` with Python 3.10, 3.11, 3.12, or 3.13, then rerun the editable install.
- **Python import fails:** activate the project virtual environment and run `python -m pip install -e ".[dev]"` from `host/python/`.
