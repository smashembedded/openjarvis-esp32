# RGB LED Control

## Hardware and configuration

The firmware uses three independent ESP32 LEDC PWM outputs. Default pins are red GPIO 25, green GPIO 26, and blue GPIO 27. They are configurable in `firmware/esp32/include/config.h`; use distinct output-capable pins and avoid flash, UART, and boot-strapping pins. Connect one current-limiting resistor in series with each LED channel.

`rgbLedCommonAnode` is `false` for a common-cathode LED (common lead to ground). Set it to `true` for a common-anode LED (common lead to 3.3 V); firmware then inverts each PWM duty value and uses maximum duty for OFF. PWM defaults to 5 kHz and 8-bit resolution, both configurable in `config.h`. The LED is initialized OFF. No physical LED validation is implied by a successful build.

## Command behavior

The firmware accepts the Issue #2 `command.request` envelope with `payload.operation` equal to `led.set`. `payload.on` must be a Boolean. If true, `payload.rgb` is required with integer `r`, `g`, and `b` values from 0 to 255. If false, `rgb` may be omitted; if present, all three channels are still validated. Extra payload or RGB fields are rejected.

```json
{"operation":"led.set","on":true,"rgb":{"r":0,"g":128,"b":255}}
```

```json
{"operation":"led.set","on":false}
```

Malformed parameters return `INVALID_ARGUMENT`, unknown operation names return `UNKNOWN_COMMAND`, and known but unavailable operations return `UNSUPPORTED_OPERATION`. A success response is published only after all three PWM writes report success. Response correlation fields are copied from the original request by the Zenoh manager.

## Build and software checks

Build the ESP32 firmware from the repository root with `cd firmware/esp32 && pio run`. Portable validation and PWM duty conversion checks are in `firmware/esp32/test/test_rgb_led_logic.cpp`; run them on a host with:

```bash
g++ -std=c++11 -Wall -Wextra -Werror -Ifirmware/esp32/include \
  firmware/esp32/test/test_rgb_led_logic.cpp -o /tmp/test_rgb_led_logic
/tmp/test_rgb_led_logic
```

Software checks do not replace testing with a wired RGB LED and the selected polarity on physical hardware.
