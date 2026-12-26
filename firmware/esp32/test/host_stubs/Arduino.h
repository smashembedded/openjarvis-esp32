#pragma once

// Minimal host replacements for the Arduino and LEDC functions used by the firmware.

#include <cstddef>
#include <cstdint>
#include <cstdio>

#define HIGH 1
#define LOW 0
#define OUTPUT 1

struct HostSerial {
    void begin(uint32_t) {}
    void println(const char*) {}
    template <typename... Args>
    void printf(const char*, Args...) {}
};
static HostSerial Serial __attribute__((unused));

inline uint32_t millis() { return 1000; }
inline void pinMode(uint8_t, uint8_t) {}
inline void digitalWrite(uint8_t, uint8_t) {}

namespace host {
extern unsigned ledWrites;
}

inline bool ledcAttach(uint8_t, uint32_t, uint8_t) { return true; }
inline bool ledcDetach(uint8_t) { return true; }
inline bool ledcWrite(uint8_t, uint32_t) {
    ++host::ledWrites;
    return true;
}
