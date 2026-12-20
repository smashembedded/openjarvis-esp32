#pragma once

#include <cctype>
#include <cstdint>
#include <cstring>

#if __has_include("wifi_secrets.h")
#include "wifi_secrets.h"
#else
#include "wifi_secrets.example.h"
#endif

namespace app_config {

struct WifiCredentials {
    const char* ssid;
    const char* password;
};

static const WifiCredentials wifiCredentials = {
    wifi_secrets::ssid,
    wifi_secrets::password,
};

static constexpr uint32_t serialBaud = 115200;
static constexpr uint32_t connectionAttemptTimeoutMs = 15000;
static constexpr uint32_t reconnectIntervalMs = 5000;
static constexpr char deviceId[] = "esp32-01";
static constexpr char firmwareVersion[] = "0.2.0";
static constexpr uint8_t rgbLedRedPin = 25;
static constexpr uint8_t rgbLedGreenPin = 26;
static constexpr uint8_t rgbLedBluePin = 27;
static constexpr uint32_t rgbLedPwmFrequencyHz = 5000;
static constexpr uint8_t rgbLedPwmResolutionBits = 8;
static constexpr bool rgbLedCommonAnode = false;

inline bool hasConfiguredSsid(const WifiCredentials& credentials) {
    return credentials.ssid != nullptr && credentials.ssid[0] != '\0';
}

inline bool isValidWifiConfiguration(const WifiCredentials& credentials) {
    if (!hasConfiguredSsid(credentials) || credentials.password == nullptr) {
        return false;
    }

    const size_t ssidLength = std::strlen(credentials.ssid);
    const size_t passwordLength = std::strlen(credentials.password);
    if (ssidLength > 32) {
        return false;
    }

    if (passwordLength == 0 || (passwordLength >= 8 && passwordLength <= 63)) {
        return true;
    }

    if (passwordLength != 64) {
        return false;
    }

    for (size_t index = 0; index < passwordLength; ++index) {
        if (!std::isxdigit(static_cast<unsigned char>(credentials.password[index]))) {
            return false;
        }
    }
    return true;
}

}  // namespace app_config
