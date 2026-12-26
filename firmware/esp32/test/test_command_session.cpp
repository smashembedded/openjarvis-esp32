// Host unit test of session, sequence and duplicate protection. Time is injected, so expiration is
// deterministic. After `pio run` has downloaded ArduinoJson, run from the repository root:
//   g++ -std=c++11 -Wall -Wextra -Werror -Ifirmware/esp32/include
//     -isystem firmware/esp32/.pio/libdeps/esp32dev/ArduinoJson/src
//     firmware/esp32/test/test_command_session.cpp -o /tmp/test_command_session
//   /tmp/test_command_session
#include <cassert>
#include <cstdio>
#include <memory>
#include <string>

#include "command_session.h"

namespace {
using Decision = CommandSession::Decision;

std::string uuid(unsigned number) {
    char text[37];
    std::snprintf(text, sizeof(text), "0bb19e8e-28d9-4c4a-9b01-%012x", number);
    return text;
}

// Mirrors the main loop: an executed request stores its response.
struct Device {
    std::unique_ptr<CommandSession> session{new CommandSession};
    uint64_t now = 0;
    unsigned executions = 0;
    std::string replayed;

    Decision send(unsigned id, unsigned sessionId, uint32_t sequence,
                  const std::string& request = "{}") {
        CommandSession::CachedResponse cached;
        const Decision decision =
            session->admit(uuid(id).c_str(), uuid(sessionId).c_str(), sequence, request.data(),
                           request.size(), now, cached);
        assert((cached.data != nullptr) == (decision == Decision::ReplayResponse));
        replayed = cached.data == nullptr ? "" : std::string(cached.data, cached.length);
        if (decision == Decision::Execute) {
            ++executions;
            const std::string response = "response-" + std::to_string(id);
            assert(session->store(uuid(id).c_str(), request.data(), request.size(),
                                  response.data(), response.size(), now));
        }
        return decision;
    }
};

void testSequences() {
    Device device;
    assert(device.send(1, 100, 7) == Decision::Execute);  // The first sequence may exceed 1.
    assert(device.send(2, 100, 8) == Decision::Execute);
    assert(device.send(3, 100, 20) == Decision::Execute);  // Gaps are allowed.
    assert(device.send(4, 100, 20) == Decision::StaleCommand);
    assert(device.send(4, 100, 19) == Decision::StaleCommand);
    assert(device.send(4, 100, 1) == Decision::StaleCommand);
    assert(device.send(4, 100, 21) == Decision::Execute);  // Rejections change nothing.
    assert(device.send(5, 100, 4294967295U) == Decision::Execute);
    assert(device.send(6, 100, 1) == Decision::StaleCommand);  // No wraparound.
    assert(device.executions == 5);
}

void testDuplicatesAndConflicts() {
    Device device;
    const std::string request = R"({"a":true,"b":{"x":1,"y":[1,2]},"c":null})";
    assert(device.send(1, 100, 1, request) == Decision::Execute);
    assert(device.send(2, 100, 2) == Decision::Execute);

    // Also replayed when it is not the latest command, and as often as requested.
    for (int repeat = 0; repeat < 3; ++repeat) {
        assert(device.send(1, 100, 1, request) == Decision::ReplayResponse);
        assert(device.replayed == "response-1");
    }
    // Whitespace and member order are not request fields.
    assert(device.send(1, 100, 1, R"({ "c":null, "b":{"y":[1,2],"x":1}, "a":true })") ==
           Decision::ReplayResponse);

    for (const char* different :
         {R"({"a":false,"b":{"x":1,"y":[1,2]},"c":null})",
          R"({"a":1,"b":{"x":1,"y":[1,2]},"c":null})",
          R"({"a":1.0,"b":{"x":1,"y":[1,2]},"c":null})",
          R"({"a":true,"b":{"x":1.0,"y":[1,2]},"c":null})",
          R"({"a":true,"b":{"x":"1","y":[1,2]},"c":null})",
          R"({"a":true,"b":{"x":1,"y":[2,1]},"c":null})",
          R"({"a":true,"b":{"x":1,"y":[1]},"c":null})",
          R"({"a":true,"b":[],"c":null})", R"({"a":true,"b":{"x":1,"y":[1,2]}})",
          R"({"a":true,"b":{"x":1,"y":[1,2]},"d":null})",
          R"({"a":true,"b":{"x":1,"y":[1,2]},"c":null,"d":1})", "{}", "[]", "{"}) {
        assert(device.send(1, 100, 1, different) == Decision::IdConflict);
    }
    // A reused ID conflicts even with a new sequence, and does not consume it.
    assert(device.send(1, 100, 3, R"({"sequence":3})") == Decision::IdConflict);
    assert(device.send(3, 100, 3) == Decision::Execute);
    assert(device.executions == 3);
}

void testExpiration() {
    Device device;
    device.now = 5000;
    assert(device.send(1, 100, 1) == Decision::Execute);
    device.now = 5000 + 10 * 60 * 1000 - 1;
    assert(device.send(1, 100, 1) == Decision::ReplayResponse);
    device.now += 1;  // Exactly 10 minutes; the replay did not extend the retention.
    assert(device.send(1, 100, 1) == Decision::StaleCommand);
    assert(device.send(1, 100, 1, "[]") == Decision::StaleCommand);
    assert(device.executions == 1);
    assert(device.send(2, 100, 2) == Decision::Execute);

    // Expiration also works beyond the 32-bit millisecond range.
    device.now = (1ULL << 32) - 1;
    assert(device.send(3, 100, 3) == Decision::Execute);
    device.now += 1000;
    assert(device.send(3, 100, 3) == Decision::ReplayResponse);
}

void testEviction() {
    Device device;
    for (unsigned id = 1; id <= 16; ++id) assert(device.send(id, 100, id) == Decision::Execute);
    for (unsigned id = 1; id <= 16; ++id) {
        assert(device.send(id, 100, id) == Decision::ReplayResponse);
        assert(device.replayed == "response-" + std::to_string(id));
    }
    // A full cache does not block new commands; it evicts the oldest response.
    assert(device.send(17, 100, 17) == Decision::Execute);
    assert(device.send(1, 100, 1) == Decision::StaleCommand);
    assert(device.send(2, 100, 2) == Decision::ReplayResponse);
    assert(device.send(17, 100, 17) == Decision::ReplayResponse);
    for (unsigned id = 18; id <= 40; ++id) assert(device.send(id, 100, id) == Decision::Execute);
    assert(device.send(24, 100, 24) == Decision::StaleCommand);
    assert(device.send(25, 100, 25) == Decision::ReplayResponse);
    assert(device.executions == 40);
}

void testSessions() {
    Device device;
    assert(device.send(1, 100, 50) == Decision::Execute);
    assert(device.send(2, 101, 1) == Decision::Execute);  // The high-water mark is reset.
    assert(device.send(3, 100, 51) == Decision::StaleSession);
    assert(device.send(1, 100, 50) == Decision::StaleSession);  // Not replayed either.
    assert(device.send(2, 101, 1) == Decision::ReplayResponse);  // Session 101 is still active.
    assert(device.send(1, 101, 2) == Decision::Execute);  // The old session's cache is gone.
    assert(device.executions == 3);

    // The same holds when the old session has cached several responses.
    for (unsigned id = 10; id <= 13; ++id) assert(device.send(id, 101, id) == Decision::Execute);
    assert(device.send(20, 102, 1) == Decision::Execute);
    assert(device.send(11, 102, 2) == Decision::Execute);
    assert(device.send(12, 102, 2) == Decision::StaleCommand);
}

void testSessionLimit() {
    Device device;
    for (unsigned number = 0; number < 32; ++number) {
        assert(device.send(number, 100 + number, 1) == Decision::Execute);
    }
    assert(device.send(50, 200, 1) == Decision::SessionLimit);
    assert(device.send(50, 201, 1) == Decision::SessionLimit);
    assert(device.send(50, 100, 2) == Decision::StaleSession);
    // The active session remains usable.
    assert(device.send(31, 131, 1) == Decision::ReplayResponse);
    assert(device.send(50, 131, 2) == Decision::Execute);
    assert(device.executions == 33);

    device.session.reset(new CommandSession);  // A reboot clears the volatile state.
    assert(device.send(50, 200, 1) == Decision::Execute);
}

void testCommandWithoutStoredResponseIsNotRepeated() {
    CommandSession session;
    CommandSession::CachedResponse cached;
    const std::string id = uuid(1);
    const std::string host = uuid(100);
    assert(session.admit(id.c_str(), host.c_str(), 1, "{}", 2, 0, cached) == Decision::Execute);
    assert(session.admit(id.c_str(), host.c_str(), 1, "{}", 2, 0, cached) ==
           Decision::StaleCommand);
}

void testStoreLimits() {
    CommandSession session;
    const std::string id = uuid(1);
    const std::string large(513, 'x');
    assert(session.store(id.c_str(), large.data(), 512, large.data(), 512, 0));
    assert(!session.store(id.c_str(), large.data(), 513, large.data(), 1, 0));
    assert(!session.store(id.c_str(), large.data(), 1, large.data(), 513, 0));
}
}  // namespace

int main() {
    testSequences();
    testDuplicatesAndConflicts();
    testExpiration();
    testEviction();
    testSessions();
    testSessionLimit();
    testCommandWithoutStoredResponseIsNotRepeated();
    testStoreLimits();
}
