// Host test of the request path: Zenoh callback, queue, main loop, command handler and responses.
// It compiles the real firmware sources against the fakes in host_stubs/. See
// docs/development/zenoh-setup.md for the command.
#include <cassert>
#include <string>
#include <vector>

#include "config.h"
#include "wifi_manager.h"
#include "zenoh_manager.h"

void setup();
void loop();

namespace host {
unsigned ledWrites = 0;
std::vector<Publication> publications;
std::string subscribedKey;
z_owned_closure_sample_t subscriber{};
}  // namespace host

// WiFi is always connected in this test.
WifiManager::WifiManager(const app_config::WifiCredentials& credentials)
    : credentials_(credentials) {}
void WifiManager::begin() {}
void WifiManager::update() {}
bool WifiManager::isConnected() const { return true; }

namespace {
const std::string requestId = "0bb19e8e-28d9-4c4a-9b01-f05d156cd456";
const std::string sessionId = "e55e5131-9696-4057-a45d-eefc2baf02ad";
const std::string validPayload = R"({"operation":"led.set","on":false})";

// Builds a request from raw JSON values. An empty value omits the field.
struct Request {
    std::string schemaVersion = "1";
    std::string id = '"' + requestId + '"';
    std::string type = R"("command.request")";
    std::string deviceId = '"' + std::string(app_config::deviceId) + '"';
    std::string session = '"' + sessionId + '"';
    std::string sequence = "42";
    std::string payload = validPayload;

    std::string json() const {
        std::string out;
        const auto add = [&out](const char* key, const std::string& value) {
            if (value.empty()) return;
            out += (out.empty() ? "{\"" : ",\"") + std::string(key) + "\":" + value;
        };
        add("schema_version", schemaVersion);
        add("id", id);
        add("type", type);
        add("device_id", deviceId);
        add("session_id", session);
        add("sequence", sequence);
        add("payload", payload);
        return out + "}";
    }
};

template <typename Change>
std::string with(Change change) {
    Request request;
    change(request);
    return request.json();
}

// The callback must only queue: it never publishes or touches hardware.
void deliver(const std::string& json, z_reliability_t reliability = Z_RELIABILITY_RELIABLE) {
    const size_t publications = host::publications.size();
    const unsigned ledWrites = host::ledWrites;
    z_loaned_sample_t sample{json, reliability};
    host::subscriber.call(&sample, host::subscriber.context);
    assert(host::publications.size() == publications);
    assert(host::ledWrites == ledWrites);
}

void reset() {
    host::publications.clear();
    host::ledWrites = 0;
}

void expectDropped(const std::string& json, z_reliability_t reliability = Z_RELIABILITY_RELIABLE) {
    reset();
    deliver(json, reliability);
    loop();
    assert(host::publications.empty());
    assert(host::ledWrites == 0);
}

void checkResponse(const host::Publication& publication, const std::string& id, uint32_t sequence,
                   const char* errorCode) {
    assert(publication.key ==
           "openjarvis/devices/" + std::string(app_config::deviceId) + "/commands/response");
    assert(publication.payload.size() <= 512);
    JsonDocument response;
    assert(!deserializeJson(response, publication.payload));
    assert(response.as<JsonObject>().size() == 9);
    assert(response["schema_version"] == 1);
    assert(response["type"] == "command.response");
    assert(response["id"] == id);
    assert(response["session_id"] == sessionId);
    assert(response["sequence"].is<uint32_t>());
    assert(response["sequence"].as<uint32_t>() == sequence);
    assert(response["device_id"] == app_config::deviceId);
    assert(request_validation::isUuidV4(response["boot_id"].as<const char*>()));
    assert(response["timestamp_ms"].is<uint64_t>());
    if (errorCode == nullptr) {
        assert(response["payload"]["operation"] == "led.set");
        assert(response["payload"]["state"] == "applied");
        return;
    }
    assert(response["error"].size() == 2);
    assert(response["error"]["code"] == errorCode);
    assert(response["error"]["message"].as<std::string>().size() > 0);
}

void expectError(const std::string& json, const char* errorCode, uint32_t sequence = 42) {
    reset();
    deliver(json);
    loop();
    assert(host::publications.size() == 1);
    checkResponse(host::publications[0], requestId, sequence, errorCode);
    assert(host::ledWrites == 0);
    loop();
    assert(host::publications.size() == 1);
}

void testUncorrelatableRequestsAreDropped() {
    expectDropped("");
    expectDropped("{");
    expectDropped("not json");
    expectDropped("[]");
    expectDropped("null");
    expectDropped("{}");
    for (const char* value : {"", "null", "7", R"("not-a-uuid")",
                              R"("0bb19e8e-28d9-1c4a-9b01-f05d156cd456")"}) {
        expectDropped(with([&](Request& r) { r.id = value; }));
        expectDropped(with([&](Request& r) { r.session = value; }));
        // An uncorrelatable request is dropped even if its schema is unsupported.
        expectDropped(with([&](Request& r) { r.id = value; r.schemaVersion = "2"; }));
    }
    for (const char* value : {"", "null", "0", "-1", "1.5", "4294967296", R"("42")"}) {
        expectDropped(with([&](Request& r) { r.sequence = value; }));
    }
}

void testMismatchedDeviceIdIsDropped() {
    for (const char* value : {"", "null", "1", R"("esp32-99")", R"("")"}) {
        expectDropped(with([&](Request& r) { r.deviceId = value; }));
        expectDropped(with([&](Request& r) { r.deviceId = value; r.schemaVersion = "2"; }));
    }
}

void testInvalidEnvelopes() {
    for (const char* value : {"", "null", "1.5", "true", R"("1")", "{}"}) {
        expectError(with([&](Request& r) { r.schemaVersion = value; }), "INVALID_ARGUMENT");
    }
    for (const char* value : {"", "null", "1", R"("command.response")"}) {
        expectError(with([&](Request& r) { r.type = value; }), "INVALID_ARGUMENT");
    }
    for (const char* value : {"", "null", "1", "[]", R"("led.set")"}) {
        expectError(with([&](Request& r) { r.payload = value; }), "INVALID_ARGUMENT");
    }
    expectError(with([](Request& r) { r.type = ""; r.sequence = "4294967295"; }),
                "INVALID_ARGUMENT", 4294967295U);
}

void testUnsupportedSchemas() {
    for (const char* value : {"0", "2", "-1", "4294967297", "18446744073709551615"}) {
        expectError(with([&](Request& r) { r.schemaVersion = value; }), "UNSUPPORTED_SCHEMA");
    }
    // Other fields may have a different meaning in another schema version.
    expectError(with([](Request& r) { r.schemaVersion = "2"; r.type = ""; r.payload = ""; }),
                "UNSUPPORTED_SCHEMA");
}

void testOperationErrors() {
    for (const char* value :
         {"{}", R"({"operation":7})", R"({"operation":"led.set"})",
          R"({"operation":"led.set","on":1})", R"({"operation":"led.set","on":true})",
          R"({"operation":"led.set","on":true,"rgb":{"r":0,"g":0,"b":256}})",
          R"({"operation":"led.set","on":false,"extra":1})"}) {
        expectError(with([&](Request& r) { r.payload = value; }), "INVALID_ARGUMENT");
    }
    expectError(with([](Request& r) { r.payload = R"({"operation":"custom.exec"})"; }),
                "UNKNOWN_COMMAND");
    expectError(with([](Request& r) { r.payload = R"({"operation":"temperature.read"})"; }),
                "UNSUPPORTED_OPERATION");
}

void testValidRequestReachesHardware() {
    reset();
    deliver(with([](Request& r) {
        r.payload = R"({"operation":"led.set","on":true,"rgb":{"r":0,"g":128,"b":255}})";
    }));
    loop();
    assert(host::publications.size() == 1);
    checkResponse(host::publications[0], requestId, 42, nullptr);
    assert(host::ledWrites == 3);
}

void testSizeAndReliabilityLimits() {
    const std::string invalid = with([](Request& r) { r.type = ""; });
    expectError(invalid + std::string(512 - invalid.size(), ' '), "INVALID_ARGUMENT");
    expectDropped(invalid + std::string(513 - invalid.size(), ' '));
    const std::string valid = Request().json();
    expectDropped(valid + std::string(513 - valid.size(), ' '));

    expectDropped(valid, Z_RELIABILITY_BEST_EFFORT);
    expectDropped(invalid, Z_RELIABILITY_BEST_EFFORT);
    expectDropped(with([](Request& r) { r.schemaVersion = "2"; }), Z_RELIABILITY_BEST_EFFORT);
}

void testQueueOrderAndOverflow() {
    const std::string idPrefix = "0bb19e8e-28d9-4c4a-9b01-f05d156cd45";
    const auto numbered = [&](unsigned number, void (*change)(Request&)) {
        Request request;
        request.id = '"' + idPrefix + std::to_string(number) + '"';
        request.sequence = std::to_string(number);
        change(request);
        return request.json();
    };
    const auto valid = [](Request&) {};
    const auto badType = [](Request& r) { r.type = ""; };
    const auto badSchema = [](Request& r) { r.schemaVersion = "2"; };

    reset();
    deliver("{");  // Dropped messages do not use a queue slot.
    deliver(numbered(1, badType));
    deliver(numbered(2, valid));
    deliver(numbered(3, badSchema));
    deliver(numbered(4, valid));
    deliver(numbered(5, valid));      // Queue full: dropped.
    deliver(numbered(6, badSchema));  // Queue full: dropped.

    const char* expected[] = {"INVALID_ARGUMENT", nullptr, "UNSUPPORTED_SCHEMA", nullptr};
    const unsigned ledWrites[] = {0, 3, 3, 6};
    for (unsigned index = 0; index < 4; ++index) {
        loop();  // Each iteration handles one request.
        assert(host::publications.size() == index + 1);
        checkResponse(host::publications[index], idPrefix + std::to_string(index + 1), index + 1,
                      expected[index]);
        assert(host::ledWrites == ledWrites[index]);
    }
    loop();
    assert(host::publications.size() == 4);

    // The queue accepts requests again after it has been drained.
    expectError(with(badType), "INVALID_ARGUMENT");
}
}  // namespace

int main() {
    setup();
    loop();  // Opens the session and declares the subscriber.
    assert(host::subscribedKey ==
           "openjarvis/devices/" + std::string(app_config::deviceId) + "/commands/request");

    testUncorrelatableRequestsAreDropped();
    testMismatchedDeviceIdIsDropped();
    testInvalidEnvelopes();
    testUnsupportedSchemas();
    testOperationErrors();
    testValidRequestReachesHardware();
    testSizeAndReliabilityLimits();
    testQueueOrderAndOverflow();
}
