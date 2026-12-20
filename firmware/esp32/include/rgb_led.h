#pragma once

#include <Arduino.h>

#include "config.h"

class RgbLed {
  public:
    bool begin();
    bool setColor(uint8_t red, uint8_t green, uint8_t blue);
    bool turnOff();
    bool isReady() const;

  private:
    bool pinsAreValid() const;
    uint32_t offDuty() const;
    bool writeAll(uint32_t redDuty, uint32_t greenDuty, uint32_t blueDuty);
    void detachAttachedPins();

    bool ready_ = false;
    bool redAttached_ = false;
    bool greenAttached_ = false;
    bool blueAttached_ = false;
};
