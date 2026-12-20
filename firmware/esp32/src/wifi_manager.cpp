#include "wifi_manager.h"

#include <WiFi.h>

WifiManager::WifiManager(const app_config::WifiCredentials& credentials)
    : credentials_(credentials) {}

void WifiManager::begin() {
    if (!app_config::hasConfiguredSsid(credentials_)) {
        state_ = WifiConnectionState::Disabled;
        Serial.println("[WARN] wifi: credentials missing; WiFi disabled");
        return;
    }

    if (!app_config::isValidWifiConfiguration(credentials_)) {
        state_ = WifiConnectionState::Disabled;
        Serial.println("[ERROR] wifi: invalid configuration; WiFi disabled");
        return;
    }

    WiFi.persistent(false);
    WiFi.setAutoReconnect(false);
    WiFi.mode(WIFI_STA);
    Serial.println("[INFO] wifi: station mode initialized");

    startConnectionAttempt(millis());
}

void WifiManager::update() {
    if (state_ == WifiConnectionState::Disabled ||
        state_ == WifiConnectionState::Uninitialized) {
        return;
    }

    const uint32_t now = millis();
    if (WiFi.status() == WL_CONNECTED) {
        if (state_ != WifiConnectionState::Connected) {
            state_ = WifiConnectionState::Connected;
            Serial.print("[INFO] wifi: connected; ip=");
            Serial.println(WiFi.localIP());
        }
        return;
    }

    if (state_ == WifiConnectionState::Connected) {
        state_ = WifiConnectionState::WaitingToRetry;
        lastAttemptFinishedAt_ = now;
        Serial.println("[WARN] wifi: disconnected; retry scheduled");
        return;
    }

    if (state_ == WifiConnectionState::Connecting) {
        if (static_cast<uint32_t>(now - connectionStartedAt_) >=
            app_config::connectionAttemptTimeoutMs) {
            WiFi.disconnect(false, false);
            state_ = WifiConnectionState::WaitingToRetry;
            lastAttemptFinishedAt_ = now;
            Serial.println("[WARN] wifi: connection timed out; retry scheduled");
        }
        return;
    }

    if (static_cast<uint32_t>(now - lastAttemptFinishedAt_) >=
        app_config::reconnectIntervalMs) {
        startConnectionAttempt(now);
    }
}

bool WifiManager::isConnected() const {
    return state_ == WifiConnectionState::Connected && WiFi.status() == WL_CONNECTED;
}

WifiConnectionState WifiManager::state() const {
    return state_;
}

void WifiManager::startConnectionAttempt(uint32_t now) {
    state_ = WifiConnectionState::Connecting;
    connectionStartedAt_ = now;
    Serial.println("[INFO] wifi: connecting to configured access point");
    WiFi.begin(credentials_.ssid, credentials_.password);
}
