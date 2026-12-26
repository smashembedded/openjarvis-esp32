#include "zenoh_manager.h"
#include "command_session.h"

#include <ArduinoJson.h>
#include <esp_system.h>

#include <cstdio>
#include <cctype>
#include <cstring>

#include "device_status.h"

#ifndef Z_FEATURE_UNSTABLE_API
#error "Zenoh-Pico sample reliability validation requires Z_FEATURE_UNSTABLE_API"
#endif

namespace {
constexpr uint32_t zenohRetryIntervalMs = 5000;

// Kept across Zenoh reconnects; only a reboot clears it. It is not a ZenohManager member because
// that object has nonzero initial values, so about 17 KB of zeros would be stored in flash.
CommandSession commandSession;

bool validDeviceId(const char* id) {
    if (id == nullptr || id[0] == '\0') return false;
    for (const char* character = id; *character != '\0'; ++character) {
        const unsigned char value = static_cast<unsigned char>(*character);
        if (!(std::isalnum(value) || value == '_' || value == '-')) return false;
    }
    return true;
}
}

void ZenohManager::begin() {
    if (!validDeviceId(app_config::deviceId)) {
        Serial.println("[ERROR] zenoh: invalid device ID; communication disabled");
        return;
    }
    configurationValid_ = true;
    const int idLength = std::snprintf(bootId_, sizeof(bootId_),
                                      "%08lx-%04lx-4%03lx-%04lx-%012llx",
                                      static_cast<unsigned long>(esp_random()),
                                      static_cast<unsigned long>(esp_random() & 0xffff),
                                      static_cast<unsigned long>(esp_random() & 0x0fff),
                                      static_cast<unsigned long>((esp_random() & 0x3fff) | 0x8000),
                                      static_cast<unsigned long long>(
                                          ((static_cast<uint64_t>(esp_random()) << 32) | esp_random()) &
                                          0xffffffffffffULL));
    if (idLength != 36) {
        std::strncpy(bootId_, "00000000-0000-4000-8000-000000000000", sizeof(bootId_));
    }
    std::snprintf(statusKey_, sizeof(statusKey_), "openjarvis/devices/%s/status", app_config::deviceId);
    std::snprintf(requestKey_, sizeof(requestKey_), "openjarvis/devices/%s/commands/request", app_config::deviceId);
    std::snprintf(responseKey_, sizeof(responseKey_), "openjarvis/devices/%s/commands/response", app_config::deviceId);
    std::snprintf(livelinessKey_, sizeof(livelinessKey_), "openjarvis/devices/%s/liveliness", app_config::deviceId);
    std::snprintf(temperatureKey_, sizeof(temperatureKey_),
                  "openjarvis/devices/%s/telemetry/temperature", app_config::deviceId);
    lastMillis_ = millis();
    lastAttemptAt_ = lastMillis_ - zenohRetryIntervalMs;
    requestQueue_ = xQueueCreateStatic(requestQueueDepth, sizeof(PendingRequest),
                                       requestQueueStorage_, &requestQueueControl_);
    if (requestQueue_ == nullptr) {
        configurationValid_ = false;
        Serial.println("[ERROR] zenoh: command queue initialization failed");
        return;
    }
    Serial.printf("[INFO] zenoh: boot_id=%s\n", bootId_);
}

void ZenohManager::update(bool wifiConnected) {
    updateTimestamp();
    if (!configurationValid_) return;
    const uint32_t droppedQueueRequests = droppedQueueRequests_.exchange(0, std::memory_order_relaxed);
    if (droppedQueueRequests > 0) {
        Serial.printf("[WARN] zenoh: command queue full; dropped %lu request(s)\n",
                      static_cast<unsigned long>(droppedQueueRequests));
    }
    const uint32_t now = millis();
    if (!wifiConnected) {
        if (state_ != ZenohConnectionState::Disconnected) {
            closeSession();
            state_ = ZenohConnectionState::Disconnected;
            Serial.println("[WARN] zenoh: WiFi unavailable; session closed");
        }
        if (requestQueue_ != nullptr) xQueueReset(requestQueue_);
        return;
    }
    if (state_ == ZenohConnectionState::Connected) {
        if (z_session_is_closed(z_session_loan(&session_))) {
            closeSession();
            state_ = ZenohConnectionState::Disconnected;
            lastAttemptAt_ = now;
            Serial.println("[WARN] zenoh: session closed; reconnect scheduled");
            return;
        }
        processPendingRequest();
        return;
    }
    if (static_cast<uint32_t>(now - lastAttemptAt_) < zenohRetryIntervalMs) {
        return;
    }
    lastAttemptAt_ = now;
    state_ = ZenohConnectionState::Connecting;
    if (openSession(now)) {
        state_ = ZenohConnectionState::Connected;
        Serial.println("[INFO] zenoh: session connected; command subscriber ready");
        publishStatus();
    } else {
        closeSession();
        state_ = ZenohConnectionState::Disconnected;
        Serial.println("[WARN] zenoh: session setup failed; retry scheduled");
    }
}

bool ZenohManager::isConnected() const { return state_ == ZenohConnectionState::Connected; }
const char* ZenohManager::bootId() const { return bootId_; }
void ZenohManager::setCommandHandler(CommandHandler handler, void* context) {
    commandHandler_ = handler;
    commandHandlerContext_ = context;
}

uint64_t ZenohManager::timestampMs() {
    portENTER_CRITICAL(&timestampMux_);
    const uint64_t timestamp = extendedTimestampMs_;
    portEXIT_CRITICAL(&timestampMux_);
    return timestamp;
}

void ZenohManager::updateTimestamp() {
    const uint32_t now = millis();
    if (now < lastMillis_) millisEpoch_ += (1ULL << 32);
    lastMillis_ = now;
    portENTER_CRITICAL(&timestampMux_);
    extendedTimestampMs_ = millisEpoch_ + now;
    portEXIT_CRITICAL(&timestampMux_);
}

bool ZenohManager::openSession(uint32_t) {
    z_owned_config_t config;
    z_config_default(&config);
    if (zp_config_insert(z_config_loan_mut(&config), Z_CONFIG_MODE_KEY, "client") < 0) {
        z_config_drop(z_config_move(&config));
        return false;
    }
    z_open_options_t openOptions;
    z_open_options_default(&openOptions);
#if Z_FEATURE_MULTI_THREAD == 1
    openOptions.auto_start_read_task = false;
#endif
    if (z_open(&session_, z_config_move(&config), &openOptions) < 0) {
        return false;
    }
    sessionInitialized_ = true;
    const z_result_t readTaskResult = zp_start_read_task(z_session_loan_mut(&session_), NULL);
    readTaskStarted_ = readTaskResult >= 0;
    const z_result_t leaseTaskResult = zp_start_lease_task(z_session_loan_mut(&session_), NULL);
    leaseTaskStarted_ = leaseTaskResult >= 0;
    if (!readTaskStarted_ || !leaseTaskStarted_) {
        return false;
    }
    return declareEntities();
}

bool ZenohManager::declareEntities() {
    z_view_keyexpr_t requestKey;
    z_view_keyexpr_t responseKey;
    z_view_keyexpr_t statusKey;
    z_view_keyexpr_t livelinessKey;
    if (z_view_keyexpr_from_str(&requestKey, requestKey_) < 0 ||
        z_view_keyexpr_from_str(&responseKey, responseKey_) < 0 ||
        z_view_keyexpr_from_str(&statusKey, statusKey_) < 0 ||
        z_view_keyexpr_from_str(&livelinessKey, livelinessKey_) < 0) return false;

    z_owned_closure_sample_t callback;
    z_closure_sample(&callback, requestReceived, NULL, this);
    if (z_declare_subscriber(z_session_loan(&session_), &requestSubscriber_,
                             z_view_keyexpr_loan(&requestKey), z_closure_sample_move(&callback), NULL) < 0) return false;
    subscriberInitialized_ = true;

    z_publisher_options_t options;
    z_publisher_options_default(&options);
#ifdef Z_FEATURE_UNSTABLE_API
    options.reliability = Z_RELIABILITY_RELIABLE;
#endif
    if (z_declare_publisher(z_session_loan(&session_), &responsePublisher_,
                            z_view_keyexpr_loan(&responseKey), &options) < 0) return false;
    responsePublisherInitialized_ = true;
    if (z_declare_publisher(z_session_loan(&session_), &statusPublisher_,
                            z_view_keyexpr_loan(&statusKey), &options) < 0) return false;
    statusPublisherInitialized_ = true;

    livelinessInitialized_ = z_liveliness_declare_token(z_session_loan(&session_), &livelinessToken_,
                                                         z_view_keyexpr_loan(&livelinessKey), NULL) >= 0;
    return livelinessInitialized_;
}

void ZenohManager::closeSession() {
    if (livelinessInitialized_) z_liveliness_undeclare_token(z_liveliness_token_move(&livelinessToken_));
    if (subscriberInitialized_) z_undeclare_subscriber(z_subscriber_move(&requestSubscriber_));
    if (responsePublisherInitialized_) z_undeclare_publisher(z_publisher_move(&responsePublisher_));
    if (statusPublisherInitialized_) z_undeclare_publisher(z_publisher_move(&statusPublisher_));
    livelinessInitialized_ = false;
    subscriberInitialized_ = false;
    responsePublisherInitialized_ = false;
    statusPublisherInitialized_ = false;
    if (sessionInitialized_) {
        if (readTaskStarted_) zp_stop_read_task(z_session_loan_mut(&session_));
        if (leaseTaskStarted_) zp_stop_lease_task(z_session_loan_mut(&session_));
        z_session_drop(z_session_move(&session_));
        sessionInitialized_ = false;
    }
    readTaskStarted_ = false;
    leaseTaskStarted_ = false;
    if (requestQueue_ != nullptr) xQueueReset(requestQueue_);
}

void ZenohManager::publishStatus() {
    JsonDocument document;
    document["schema_version"] = 1;
    char id[64];
    std::snprintf(id, sizeof(id), "%s-%lu", app_config::deviceId,
                  static_cast<unsigned long>(++messageCounter_));
    document["id"] = id;
    document["type"] = "device.status";
    document["device_id"] = app_config::deviceId;
    document["boot_id"] = bootId_;
    document["timestamp_ms"] = timestampMs();
    device_status::writePayload(document["payload"].to<JsonObject>(), app_config::firmwareVersion,
                                true);
    char buffer[512];
    const size_t size = serializeJson(document, buffer, sizeof(buffer));
    if (size == 0 || size >= sizeof(buffer)) return;
    z_owned_bytes_t bytes;
    z_bytes_copy_from_buf(&bytes, reinterpret_cast<const uint8_t*>(buffer), size);
    z_publisher_put(z_publisher_loan(&statusPublisher_), z_bytes_move(&bytes), NULL);
}

bool ZenohManager::publishResponse(const char* requestId, const char* sessionId, uint32_t sequence,
                                   const char* payloadJson, const char* errorCode,
                                   const char* errorMessage) {
    if (requestId == nullptr || sessionId == nullptr ||
        ((payloadJson == nullptr) == (errorCode == nullptr))) return false;
    JsonDocument document;
    document["schema_version"] = 1;
    document["id"] = requestId;
    document["type"] = "command.response";
    document["device_id"] = app_config::deviceId;
    document["session_id"] = sessionId;
    document["sequence"] = sequence;
    document["boot_id"] = bootId_;
    document["timestamp_ms"] = timestampMs();
    if (errorCode != nullptr) {
        JsonObject error = document["error"].to<JsonObject>();
        error["code"] = errorCode;
        error["message"] = errorMessage == nullptr ? "Command failed" : errorMessage;
    } else {
        JsonDocument payload;
        if (deserializeJson(payload, payloadJson) || !payload.is<JsonObject>()) return false;
        document["payload"] = payload.as<JsonObject>();
    }
    char buffer[512];
    const size_t size = serializeJson(document, buffer, sizeof(buffer));
    if (size == 0 || size >= sizeof(buffer)) return false;
    // Cache before publishing so that an identical request can recover a lost response.
    if (executingRequest_ != nullptr) {
        commandSession.store(requestId, executingRequest_->json, executingRequest_->length,
                              buffer, size, timestampMs());
    }
    return publishResponseBytes(buffer, size);
}

bool ZenohManager::publishResponseBytes(const char* data, size_t length) {
    if (!isConnected()) return false;
    z_owned_bytes_t bytes;
    z_bytes_copy_from_buf(&bytes, reinterpret_cast<const uint8_t*>(data), length);
    return z_publisher_put(z_publisher_loan(&responsePublisher_), z_bytes_move(&bytes), NULL) >= 0;
}

void ZenohManager::requestReceived(z_loaned_sample_t* sample, void* context) {
    auto* self = static_cast<ZenohManager*>(context);
    if (z_sample_reliability(sample) != Z_RELIABILITY_RELIABLE) {
        return;
    }
    const z_loaned_bytes_t* payload = z_sample_payload(sample);
    const size_t size = z_bytes_len(payload);
    if (size == 0 || size > requestPayloadLimit) return;
    char buffer[requestPayloadLimit + 1];
    z_owned_slice_t slice;
    if (z_bytes_to_slice(payload, &slice) < 0) return;
    if (z_slice_len(z_slice_loan(&slice)) != size) {
        z_slice_drop(z_slice_move(&slice));
        return;
    }
    std::memcpy(buffer, z_slice_data(z_slice_loan(&slice)), size);
    z_slice_drop(z_slice_move(&slice));
    buffer[size] = '\0';
    const request_validation::Verdict verdict =
        request_validation::classify(buffer, size, app_config::deviceId);
    if (verdict == request_validation::Verdict::Drop) return;
    if (self->requestQueue_ == nullptr) {
        return;
    }
    PendingRequest request{};
    request.length = static_cast<uint16_t>(size);
    request.verdict = verdict;
    std::memcpy(request.json, buffer, size + 1);
    if (xQueueSend(self->requestQueue_, &request, 0) != pdTRUE) {
        self->droppedQueueRequests_.fetch_add(1, std::memory_order_relaxed);
    }
}

void ZenohManager::processPendingRequest() {
    if (requestQueue_ == nullptr) return;
    PendingRequest request{};
    if (xQueueReceive(requestQueue_, &request, 0) == pdTRUE) {
        if (request.verdict != request_validation::Verdict::Dispatch) {
            publishRejection(request);
            return;
        }
        if (commandHandler_ == nullptr) {
            Serial.println("[WARN] zenoh: valid request dropped; no command handler");
            return;
        }
        if (!admitRequest(request)) return;
        executingRequest_ = &request;
        commandHandler_(request.json, request.length, commandHandlerContext_);
        executingRequest_ = nullptr;
    }
}

// Returns true if the request must be executed. Otherwise it publishes the protocol response.
bool ZenohManager::admitRequest(const PendingRequest& request) {
    JsonDocument document;
    if (deserializeJson(document, request.json, request.length)) return false;
    const char* requestId = document["id"].as<const char*>();
    const char* sessionId = document["session_id"].as<const char*>();
    const uint32_t sequence = document["sequence"].as<uint32_t>();

    CommandSession::CachedResponse cached;
    const char* code = nullptr;
    const char* message = nullptr;
    switch (commandSession.admit(requestId, sessionId, sequence, request.json, request.length,
                                  timestampMs(), cached)) {
        case CommandSession::Decision::Execute:
            return true;
        case CommandSession::Decision::ReplayResponse:
            break;
        case CommandSession::Decision::IdConflict:
            code = "ID_CONFLICT";
            message = "Request ID reused with different fields";
            break;
        case CommandSession::Decision::StaleCommand:
            code = "STALE_COMMAND";
            message = "Sequence is not newer than the last accepted command";
            break;
        case CommandSession::Decision::StaleSession:
            code = "STALE_SESSION";
            message = "Host session has been retired";
            break;
        case CommandSession::Decision::SessionLimit:
            code = "SESSION_LIMIT";
            message = "Session limit reached; reboot required";
            break;
    }
    const bool published = code == nullptr
                               ? publishResponseBytes(cached.data, cached.length)
                               : publishResponse(requestId, sessionId, sequence, nullptr, code,
                                                 message);
    if (!published) Serial.println("[WARN] zenoh: failed to publish session response");
    return false;
}

void ZenohManager::publishRejection(const PendingRequest& request) {
    JsonDocument document;
    if (deserializeJson(document, request.json, request.length)) return;
    const bool unsupportedSchema =
        request.verdict == request_validation::Verdict::UnsupportedSchema;
    if (!publishResponse(document["id"].as<const char*>(), document["session_id"].as<const char*>(),
                         document["sequence"].as<uint32_t>(), nullptr,
                         unsupportedSchema ? "UNSUPPORTED_SCHEMA" : "INVALID_ARGUMENT",
                         unsupportedSchema ? "Unsupported schema version"
                                           : "Invalid request envelope")) {
        Serial.println("[WARN] zenoh: failed to publish rejection response");
    }
}
