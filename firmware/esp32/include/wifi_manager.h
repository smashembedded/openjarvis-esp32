#pragma once

#include <Arduino.h>

#include "config.h"

enum class WifiConnectionState : uint8_t {
    Uninitialized,
    Disabled,
    Connecting,
    Connected,
    WaitingToRetry,
};

class WifiManager {
  public:
    explicit WifiManager(const app_config::WifiCredentials& credentials);

    void begin();
    void update();

    bool isConnected() const;
    WifiConnectionState state() const;

  private:
    void startConnectionAttempt(uint32_t now);

    const app_config::WifiCredentials& credentials_;
    WifiConnectionState state_ = WifiConnectionState::Uninitialized;
    uint32_t connectionStartedAt_ = 0;
    uint32_t lastAttemptFinishedAt_ = 0;
};
