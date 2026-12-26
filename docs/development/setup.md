# Development Setup

This repository keeps the ESP32 firmware and Python Host in separate projects. The ESP32 Zenoh transport is implemented; RGB LED and sensor behavior and OpenJarvis integration are not implemented yet.

## Repository Layout

| Directory or file | Responsibility |
| --- | --- |
| `firmware/esp32/` | PlatformIO configuration and ESP32 firmware source. |
| `host/python/` | Python Host package, dependency/tool configuration, and Python tests. |
| `docs/architecture/` | System architecture, design decisions, and architecture diagrams. |
| `docs/communication/` | Host-to-device Zenoh interface contract. |
| `docs/development/zenoh-setup.md` | ESP32 Zenoh dependency, lifecycle, build, and troubleshooting. |
| `docs/development/rgb-led.md` | RGB LED wiring, configuration, commands, and software checks. |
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
| Python Host runtime | Python 3.10–3.13; `eclipse-zenoh` is the only runtime dependency. |
| Python development | `setuptools` as the PEP 517 build backend; `pytest` and Ruff (`ruff`) for tests, linting, and formatting. These are development/build tools, not runtime dependencies. |
| Diagram editing | Graphviz, only when regenerating architecture SVGs (installation is documented in the root README). |
| Zenoh firmware | Eclipse Zenoh-Pico 1.10.2 and ArduinoJson 7.4.2, pinned in PlatformIO. See [ESP32 Zenoh Setup](zenoh-setup.md). |
| Zenoh Python Host | `eclipse-zenoh` 1.10.2, pinned in `host/python/pyproject.toml`. See [Python Zenoh Bridge](python-zenoh.md). |
| Future integration | OpenJarvis is intentionally not installed or integrated in this issue. |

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

The project targets `esp32dev`, the [PlatformIO board definition](https://docs.platformio.org/en/latest/boards/espressif32/esp32dev.html) for ESP32 DevKit-compatible boards with an ESP32-WROOM-32D module, using the Arduino framework. The Espressif 32 platform is pinned to 9.0.0 in `platformio.ini`; it supplies the framework and toolchain packages.

### Local WiFi Credentials

Copy the safe example header and edit the copy with the access point credentials:

```bash
cp firmware/esp32/include/wifi_secrets.example.h firmware/esp32/include/wifi_secrets.h
```

On Windows PowerShell, use `Copy-Item firmware/esp32/include/wifi_secrets.example.h firmware/esp32/include/wifi_secrets.h`. Set `wifi_secrets::ssid` and `wifi_secrets::password` in `wifi_secrets.h`; leave the password empty only for an open network. The example contains empty values and is safe to commit. The real local header is excluded by `.gitignore`. If it is absent or SSID is empty, the firmware logs that credentials are missing and continues without WiFi. Configuration accepts SSIDs up to 32 bytes and either an empty password, an 8–63 character passphrase, or a 64-character hexadecimal key. This simple configuration supports open and PSK access points, not enterprise/802.1X or WEP. Credentials and SSIDs are never printed.

The WiFi manager starts one non-blocking connection attempt during setup. Each attempt is bounded to 15 seconds; after a timeout or disconnection it waits 5 seconds before trying again. Repeated failures do not restart the device or block `loop()`. These are initial design parameters and can be adjusted after hardware validation.

From the repository root, copy/configure credentials as above, then build, upload, and open the monitor:

```bash
cd firmware/esp32
pio run
pio run -t upload
pio device monitor -b 115200
```

To select a serial port explicitly, add `--upload-port <port>` to the upload command and `--port <port>` to the monitor command, for example `/dev/ttyUSB0` on Linux or `COM3` on Windows. The `.pio/` directory contains generated build files and is ignored by Git.

Serial output uses `[LEVEL] component: message` format at 115200 baud. A successful connection looks like:

```text
[INFO] device: startup
[INFO] config: configuration initialized
[INFO] wifi: station mode initialized
[INFO] wifi: connecting to configured access point
[INFO] wifi: connected; ip=192.168.1.20
```

With no local credentials, expect `[WARN] wifi: credentials missing; WiFi disabled`. Failed connections log a timeout and scheduled retry; no credential values are logged.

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
| Run Python integration tests | `cd host/python && python -m pytest -m integration` |
| Lint Python | `cd host/python && ruff check .` |
| Check formatting | `cd host/python && ruff format --check .` |

## Troubleshooting

- **`pio` not found:** open a new shell after `pipx ensurepath`, or add the reported pipx binary directory to `PATH`.
- **Upload cannot open the serial port:** check the USB cable and selected port. On Linux, grant the user serial-device access (commonly by adding the user to the `dialout` group and signing in again); on Windows, install the board's USB-to-serial driver if needed.
- **PlatformIO build cannot download packages:** confirm network access, then rerun `pio run`; the first build needs to download the platform and toolchain.
- **WiFi credentials missing:** copy `wifi_secrets.example.h` to `wifi_secrets.h`, set the SSID and password, and rebuild. The local header is ignored by Git.
- **WiFi does not connect:** verify the SSID and password in the local header, confirm the access point is available, and inspect serial output for timeout/retry messages. The firmware remains running and retries every 5 seconds after each bounded connection attempt.
- **Python version rejected:** create `.venv` with Python 3.10, 3.11, 3.12, or 3.13, then rerun the editable install.
- **Python import fails:** activate the project virtual environment and run `python -m pip install -e ".[dev]"` from `host/python/`.
