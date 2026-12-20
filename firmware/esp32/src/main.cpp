#include <Arduino.h>
#include <ArduinoJson.h>
#include <cstdio>
#include <cstring>

#include "config.h"
#include "rgb_led.h"
#include "rgb_led_logic.h"
#include "wifi_manager.h"
#include "zenoh_manager.h"

namespace {
WifiManager wifiManager(app_config::wifiCredentials);
ZenohManager zenohManager;
RgbLed rgbLed;

bool propertyPresent(JsonObjectConst object, const char* key) {
    return !object[key].isUnbound();
}

bool containsOnlyPayloadFields(JsonObjectConst object) {
    for (JsonPairConst item : object) {
        const char* key = item.key().c_str();
        if (std::strcmp(key, "operation") != 0 && std::strcmp(key, "on") != 0 &&
            std::strcmp(key, "rgb") != 0) return false;
    }
    return true;
}

bool containsOnlyRgbFields(JsonObjectConst object) {
    for (JsonPairConst item : object) {
        const char* key = item.key().c_str();
        if (std::strcmp(key, "r") != 0 && std::strcmp(key, "g") != 0 &&
            std::strcmp(key, "b") != 0) return false;
    }
    return true;
}

void commandReceived(const char* json, size_t length, void* context) {
    auto* led = static_cast<RgbLed*>(context);
    JsonDocument document;
    if (deserializeJson(document, json, length)) return;
    JsonObjectConst payload = document["payload"].as<JsonObjectConst>();

    rgb_led::CommandView command;
    command.operationPresent = propertyPresent(payload, "operation");
    command.operation = payload["operation"].is<const char*>()
                            ? payload["operation"].as<const char*>()
                            : nullptr;
    command.onPresent = propertyPresent(payload, "on");
    command.onIsBoolean = payload["on"].is<bool>();
    command.on = command.onIsBoolean && payload["on"].as<bool>();
    command.rgbPresent = propertyPresent(payload, "rgb");
    command.hasUnsupportedFields = !containsOnlyPayloadFields(payload);
    if (command.rgbPresent) {
        JsonObjectConst rgb = payload["rgb"].as<JsonObjectConst>();
        command.rgbIsObject = payload["rgb"].is<JsonObjectConst>();
        if (command.rgbIsObject) {
            command.redPresent = propertyPresent(rgb, "r");
            command.greenPresent = propertyPresent(rgb, "g");
            command.bluePresent = propertyPresent(rgb, "b");
            command.channelsAreIntegers = rgb["r"].is<int32_t>() && rgb["g"].is<int32_t>() &&
                                          rgb["b"].is<int32_t>() && containsOnlyRgbFields(rgb);
            if (command.channelsAreIntegers) {
                command.red = rgb["r"].as<int32_t>();
                command.green = rgb["g"].as<int32_t>();
                command.blue = rgb["b"].as<int32_t>();
            }
        }
    }

    const rgb_led::CommandResult result = rgb_led::validate(command);
    const char* requestId = document["id"].as<const char*>();
    const char* sessionId = document["session_id"].as<const char*>();
    const uint32_t sequence = document["sequence"].as<uint32_t>();
    const auto publishError = [&](const char* code, const char* message) {
        if (!zenohManager.publishResponse(requestId, sessionId, sequence, nullptr, code, message)) {
            Serial.println("[WARN] command: failed to publish error response");
        }
    };

    if (result == rgb_led::CommandResult::InvalidArguments) {
        publishError("INVALID_ARGUMENT", "Invalid led.set parameters");
        return;
    }
    if (result == rgb_led::CommandResult::UnknownOperation) {
        publishError("UNKNOWN_COMMAND", "Unknown command operation");
        return;
    }
    if (result == rgb_led::CommandResult::UnsupportedOperation) {
        publishError("UNSUPPORTED_OPERATION", "Operation is not available in this firmware");
        return;
    }
    if (led == nullptr || !led->isReady()) {
        publishError("UNSUPPORTED_OPERATION", "RGB LED is not initialized");
        return;
    }

    const bool applied = command.on ? led->setColor(static_cast<uint8_t>(command.red),
                                                    static_cast<uint8_t>(command.green),
                                                    static_cast<uint8_t>(command.blue))
                                    : led->turnOff();
    if (!applied) {
        publishError("UNSUPPORTED_OPERATION", "RGB LED operation could not be applied");
        return;
    }

    constexpr char successPayload[] = "{\"operation\":\"led.set\",\"state\":\"applied\"}";
    if (!zenohManager.publishResponse(requestId, sessionId, sequence, successPayload, nullptr, nullptr)) {
        Serial.println("[WARN] command: LED applied but response publication failed");
    }
}
}

void setup() {
    Serial.begin(app_config::serialBaud);
    Serial.println("[INFO] device: startup");
    Serial.println("[INFO] config: configuration initialized");

    if (rgbLed.begin()) {
        Serial.println("[INFO] led: RGB LED initialized and off");
    } else {
        Serial.println("[ERROR] led: RGB LED initialization failed");
    }
    zenohManager.setCommandHandler(commandReceived, &rgbLed);
    wifiManager.begin();
    zenohManager.begin();
}

void loop() {
    wifiManager.update();
    zenohManager.update(wifiManager.isConnected());
}
