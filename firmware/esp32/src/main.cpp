#include <Arduino.h>

#include "config.h"
#include "wifi_manager.h"
#include "zenoh_manager.h"

namespace {
WifiManager wifiManager(app_config::wifiCredentials);
ZenohManager zenohManager;
}

void setup() {
    Serial.begin(app_config::serialBaud);
    Serial.println("[INFO] device: startup");
    Serial.println("[INFO] config: configuration initialized");

    wifiManager.begin();
    zenohManager.begin();
}

void loop() {
    wifiManager.update();
    zenohManager.update(wifiManager.isConnected());
}
