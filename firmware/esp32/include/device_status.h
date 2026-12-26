#pragma once

#include <ArduinoJson.h>

namespace device_status {

// No temperature sensor is implemented yet, so it is always reported as unavailable.
static constexpr char temperatureSensorState[] = "unavailable";

inline void writePayload(JsonObject payload, const char* firmwareVersion, bool wifiConnected) {
    payload["firmware_version"] = firmwareVersion;
    payload["wifi_connected"] = wifiConnected;
    payload["temperature_sensor"] = temperatureSensorState;
}

}  // namespace device_status
