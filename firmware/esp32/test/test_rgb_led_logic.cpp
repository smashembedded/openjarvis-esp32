#include <cassert>
#include <cstdint>

#include "rgb_led_logic.h"

int main() {
    assert(!rgb_led::isValidChannel(-1));
    assert(rgb_led::isValidChannel(0));
    assert(rgb_led::isValidChannel(255));
    assert(!rgb_led::isValidChannel(256));

    assert(rgb_led::maximumDuty(8) == 256);
    assert(rgb_led::maximumDuty(10) == 1024);
    assert(rgb_led::dutyCycle(0, 8, false) == 0);
    assert(rgb_led::dutyCycle(1, 8, false) == 1);
    assert(rgb_led::dutyCycle(127, 8, false) == 127);
    assert(rgb_led::dutyCycle(254, 8, false) == 255);
    assert(rgb_led::dutyCycle(255, 8, false) == 256);
    assert(rgb_led::dutyCycle(0, 8, true) == 256);
    assert(rgb_led::dutyCycle(1, 8, true) == 255);
    assert(rgb_led::dutyCycle(127, 8, true) == 129);
    assert(rgb_led::dutyCycle(254, 8, true) == 1);
    assert(rgb_led::dutyCycle(255, 8, true) == 0);
    assert(rgb_led::dutyCycle(0, 10, true) == 1024);
    assert(rgb_led::dutyCycle(255, 10, false) == 1024);

    rgb_led::CommandView command;
    assert(rgb_led::validate(command) == rgb_led::CommandResult::InvalidArguments);

    command.operationPresent = true;
    command.operation = "led.set";
    command.onPresent = true;
    command.onIsBoolean = true;
    command.on = false;
    assert(rgb_led::validate(command) == rgb_led::CommandResult::Apply);

    command.on = true;
    assert(rgb_led::validate(command) == rgb_led::CommandResult::InvalidArguments);
    command.rgbPresent = true;
    command.rgbIsObject = true;
    command.redPresent = command.greenPresent = command.bluePresent = true;
    command.channelsAreIntegers = true;
    command.red = 0;
    command.green = 128;
    command.blue = 255;
    assert(rgb_led::validate(command) == rgb_led::CommandResult::Apply);
    command.bluePresent = false;
    assert(rgb_led::validate(command) == rgb_led::CommandResult::InvalidArguments);
    command.bluePresent = true;
    command.channelsAreIntegers = false;
    assert(rgb_led::validate(command) == rgb_led::CommandResult::InvalidArguments);
    command.channelsAreIntegers = true;
    command.red = 256;
    assert(rgb_led::validate(command) == rgb_led::CommandResult::InvalidArguments);
    command.red = 0;
    command.hasUnsupportedFields = true;
    assert(rgb_led::validate(command) == rgb_led::CommandResult::InvalidArguments);

    command.hasUnsupportedFields = false;
    command.operation = "temperature.read";
    assert(rgb_led::validate(command) == rgb_led::CommandResult::UnsupportedOperation);
    command.operation = "custom.exec";
    assert(rgb_led::validate(command) == rgb_led::CommandResult::UnknownOperation);
    command.operationPresent = false;
    assert(rgb_led::validate(command) == rgb_led::CommandResult::InvalidArguments);
}
