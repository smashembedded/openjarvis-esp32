// Host test. After `pio run` has downloaded ArduinoJson, run from the repository root:
//   g++ -std=c++11 -Wall -Wextra -Werror -Ifirmware/esp32/include
//     -isystem firmware/esp32/.pio/libdeps/esp32dev/ArduinoJson/src
//     firmware/esp32/test/test_device_status.cpp -o /tmp/test_device_status
//   /tmp/test_device_status
#include <cassert>
#include <string>

#include "device_status.h"

int main() {
    JsonDocument document;
    device_status::writePayload(document.to<JsonObject>(), "1.2.3", true);

    // Comparing the whole payload also detects missing, renamed and extra fields.
    std::string json;
    serializeJson(document, json);
    assert(json ==
           "{\"firmware_version\":\"1.2.3\",\"wifi_connected\":true,"
           "\"temperature_sensor\":\"unavailable\"}");

    device_status::writePayload(document.to<JsonObject>(), "1.2.3", false);
    assert(document["wifi_connected"].is<bool>());
    assert(!document["wifi_connected"].as<bool>());
}
