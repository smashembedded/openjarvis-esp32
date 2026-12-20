#include "rgb_led.h"

#include "rgb_led_logic.h"

namespace {
bool isPwmOutputPin(uint8_t pin) {
    switch (pin) {
        case 4:
        case 13:
        case 14:
        case 16:
        case 17:
        case 18:
        case 19:
        case 21:
        case 22:
        case 23:
        case 25:
        case 26:
        case 27:
        case 32:
        case 33:
            return true;
        default:
            return false;
    }
}
}

bool RgbLed::begin() {
    if (ready_) return true;
    if (redAttached_ || greenAttached_ || blueAttached_) detachAttachedPins();
    if (!pinsAreValid() || app_config::rgbLedPwmFrequencyHz == 0 ||
        app_config::rgbLedPwmResolutionBits == 0 || app_config::rgbLedPwmResolutionBits > 14) {
        return false;
    }

    redAttached_ = ledcAttach(app_config::rgbLedRedPin, app_config::rgbLedPwmFrequencyHz,
                              app_config::rgbLedPwmResolutionBits);
    if (!redAttached_) return false;
    if (!ledcWrite(app_config::rgbLedRedPin, offDuty())) {
        detachAttachedPins();
        return false;
    }
    greenAttached_ = ledcAttach(app_config::rgbLedGreenPin, app_config::rgbLedPwmFrequencyHz,
                                app_config::rgbLedPwmResolutionBits);
    if (!greenAttached_) {
        detachAttachedPins();
        return false;
    }
    if (!ledcWrite(app_config::rgbLedGreenPin, offDuty())) {
        detachAttachedPins();
        return false;
    }
    blueAttached_ = ledcAttach(app_config::rgbLedBluePin, app_config::rgbLedPwmFrequencyHz,
                               app_config::rgbLedPwmResolutionBits);
    if (!blueAttached_) {
        detachAttachedPins();
        return false;
    }
    if (!ledcWrite(app_config::rgbLedBluePin, offDuty())) {
        detachAttachedPins();
        return false;
    }
    ready_ = true;
    return true;
}

bool RgbLed::setColor(uint8_t red, uint8_t green, uint8_t blue) {
    if (!ready_) return false;
    return writeAll(rgb_led::dutyCycle(red, app_config::rgbLedPwmResolutionBits,
                                       app_config::rgbLedCommonAnode),
                    rgb_led::dutyCycle(green, app_config::rgbLedPwmResolutionBits,
                                       app_config::rgbLedCommonAnode),
                    rgb_led::dutyCycle(blue, app_config::rgbLedPwmResolutionBits,
                                       app_config::rgbLedCommonAnode));
}

bool RgbLed::turnOff() {
    if (!ready_) return false;
    return writeAll(offDuty(), offDuty(), offDuty());
}

bool RgbLed::isReady() const { return ready_; }

bool RgbLed::pinsAreValid() const {
    const uint8_t red = app_config::rgbLedRedPin;
    const uint8_t green = app_config::rgbLedGreenPin;
    const uint8_t blue = app_config::rgbLedBluePin;
    return isPwmOutputPin(red) && isPwmOutputPin(green) && isPwmOutputPin(blue) &&
           red != green && red != blue && green != blue;
}

uint32_t RgbLed::offDuty() const {
    return rgb_led::dutyCycle(0, app_config::rgbLedPwmResolutionBits, app_config::rgbLedCommonAnode);
}

bool RgbLed::writeAll(uint32_t redDuty, uint32_t greenDuty, uint32_t blueDuty) {
    const bool redWritten = ledcWrite(app_config::rgbLedRedPin, redDuty);
    const bool greenWritten = ledcWrite(app_config::rgbLedGreenPin, greenDuty);
    const bool blueWritten = ledcWrite(app_config::rgbLedBluePin, blueDuty);
    if (redWritten && greenWritten && blueWritten) return true;

    if (redAttached_) ledcWrite(app_config::rgbLedRedPin, offDuty());
    if (greenAttached_) ledcWrite(app_config::rgbLedGreenPin, offDuty());
    if (blueAttached_) ledcWrite(app_config::rgbLedBluePin, offDuty());
    detachAttachedPins();
    return false;
}

void RgbLed::detachAttachedPins() {
    const uint8_t inactiveLevel = app_config::rgbLedCommonAnode ? HIGH : LOW;
    if (redAttached_) {
        ledcDetach(app_config::rgbLedRedPin);
        pinMode(app_config::rgbLedRedPin, OUTPUT);
        digitalWrite(app_config::rgbLedRedPin, inactiveLevel);
    }
    if (greenAttached_) {
        ledcDetach(app_config::rgbLedGreenPin);
        pinMode(app_config::rgbLedGreenPin, OUTPUT);
        digitalWrite(app_config::rgbLedGreenPin, inactiveLevel);
    }
    if (blueAttached_) {
        ledcDetach(app_config::rgbLedBluePin);
        pinMode(app_config::rgbLedBluePin, OUTPUT);
        digitalWrite(app_config::rgbLedBluePin, inactiveLevel);
    }
    redAttached_ = false;
    greenAttached_ = false;
    blueAttached_ = false;
    ready_ = false;
}
