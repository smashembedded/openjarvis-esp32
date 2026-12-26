#pragma once

#include <ArduinoJson.h>

#include <cctype>
#include <cstddef>
#include <cstdint>
#include <cstring>

namespace request_validation {

enum class Verdict : uint8_t {
    Drop,               // Cannot be correlated, or addressed to another device: no response.
    Dispatch,           // Valid envelope: pass to the command handler.
    InvalidArgument,    // Correlatable, but the envelope is invalid.
    UnsupportedSchema,  // Correlatable, but the integer schema version is not supported.
};

inline bool isUuidV4(const char* id) {
    if (id == nullptr || std::strlen(id) != 36 || id[14] != '4' ||
        !(id[19] == '8' || id[19] == '9' || id[19] == 'a' || id[19] == 'b' ||
          id[19] == 'A' || id[19] == 'B')) return false;
    for (size_t index = 0; index < 36; ++index) {
        if (index == 8 || index == 13 || index == 18 || index == 23) {
            if (id[index] != '-') return false;
        } else if (!std::isxdigit(static_cast<unsigned char>(id[index]))) {
            return false;
        }
    }
    return true;
}

// Classifies the request envelope only. Operation arguments are validated by the command handler.
inline Verdict classify(const char* data, size_t length, const char* deviceId) {
    JsonDocument document;
    if (deserializeJson(document, data, length)) return Verdict::Drop;

    const char* requestDeviceId = document["device_id"].as<const char*>();
    const bool correlatable = isUuidV4(document["id"].as<const char*>()) &&
                              isUuidV4(document["session_id"].as<const char*>()) &&
                              document["sequence"].is<uint32_t>() &&
                              document["sequence"].as<uint32_t>() > 0 &&
                              requestDeviceId != nullptr &&
                              std::strcmp(requestDeviceId, deviceId) == 0;
    if (!correlatable) return Verdict::Drop;

    // The schema version is checked first because it defines the meaning of the other fields.
    JsonVariantConst schemaVersion = document["schema_version"];
    if (!schemaVersion.is<int64_t>() && !schemaVersion.is<uint64_t>()) {
        return Verdict::InvalidArgument;
    }
    if (!schemaVersion.is<int>() || schemaVersion.as<int>() != 1) {
        return Verdict::UnsupportedSchema;
    }

    const char* type = document["type"].as<const char*>();
    if (type == nullptr || std::strcmp(type, "command.request") != 0 ||
        !document["payload"].is<JsonObjectConst>()) {
        return Verdict::InvalidArgument;
    }
    return Verdict::Dispatch;
}

}  // namespace request_validation
