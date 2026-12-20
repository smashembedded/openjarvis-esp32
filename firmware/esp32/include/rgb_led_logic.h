#pragma once

#include <cstdint>
#include <cstring>

namespace rgb_led {

enum class CommandResult : uint8_t {
    Apply,
    InvalidArguments,
    UnknownOperation,
    UnsupportedOperation,
};

struct CommandView {
    const char* operation = nullptr;
    bool operationPresent = false;
    bool onPresent = false;
    bool onIsBoolean = false;
    bool on = false;
    bool rgbPresent = false;
    bool rgbIsObject = false;
    bool redPresent = false;
    bool greenPresent = false;
    bool bluePresent = false;
    bool channelsAreIntegers = false;
    int32_t red = 0;
    int32_t green = 0;
    int32_t blue = 0;
    bool hasUnsupportedFields = false;
};

inline bool isValidChannel(int32_t value) { return value >= 0 && value <= 255; }

inline uint32_t maximumDuty(uint8_t resolutionBits) {
    return 1UL << resolutionBits;
}

inline uint32_t dutyCycle(uint8_t value, uint8_t resolutionBits, bool commonAnode) {
    const uint32_t maximum = maximumDuty(resolutionBits);
    const uint32_t scaled = (static_cast<uint32_t>(value) * maximum + 127U) / 255U;
    return commonAnode ? maximum - scaled : scaled;
}

inline CommandResult validate(const CommandView& command) {
    if (!command.operationPresent || command.operation == nullptr) {
        return CommandResult::InvalidArguments;
    }
    if (std::strcmp(command.operation, "led.set") != 0) {
        return std::strcmp(command.operation, "temperature.read") == 0 ? CommandResult::UnsupportedOperation
                                                                         : CommandResult::UnknownOperation;
    }
    if (command.hasUnsupportedFields || !command.onPresent || !command.onIsBoolean) {
        return CommandResult::InvalidArguments;
    }
    if (command.rgbPresent) {
        if (!command.rgbIsObject || !command.redPresent || !command.greenPresent ||
            !command.bluePresent || !command.channelsAreIntegers || !isValidChannel(command.red) ||
            !isValidChannel(command.green) || !isValidChannel(command.blue)) {
            return CommandResult::InvalidArguments;
        }
    } else if (command.on) {
        return CommandResult::InvalidArguments;
    }
    return CommandResult::Apply;
}

}  // namespace rgb_led
