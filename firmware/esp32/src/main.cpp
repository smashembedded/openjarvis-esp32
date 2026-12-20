#include <Arduino.h>

#include "config.h"
#include "wifi_manager.h"

namespace {
WifiManager wifiManager(app_config::wifiCredentials);
}

void setup() {
    Serial.begin(app_config::serialBaud);
    Serial.println("[INFO] device: startup");
    Serial.println("[INFO] config: configuration initialized");

    wifiManager.begin();
}

void loop() {
    wifiManager.update();
}
