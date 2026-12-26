#pragma once

#include <Arduino.h>
#include <atomic>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <zenoh-pico.h>

#include "config.h"
#include "request_validation.h"

enum class ZenohConnectionState : uint8_t {
    Disconnected,
    Connecting,
    Connected,
};

class ZenohManager {
  public:
    static constexpr size_t requestPayloadLimit = 512;
    static constexpr size_t requestQueueDepth = 4;
    using CommandHandler = void (*)(const char* json, size_t length, void* context);

    void begin();
    void update(bool wifiConnected);
    void setCommandHandler(CommandHandler handler, void* context);
    bool isConnected() const;
    const char* bootId() const;
    uint64_t timestampMs();

    bool publishResponse(const char* requestId, const char* sessionId, uint32_t sequence,
                         const char* payloadJson, const char* errorCode,
                         const char* errorMessage);

  private:
    bool openSession(uint32_t now);
    void closeSession();
    bool declareEntities();
    void updateTimestamp();
    void processPendingRequest();
    bool sessionInitialized_ = false;
    bool readTaskStarted_ = false;
    bool leaseTaskStarted_ = false;
    bool subscriberInitialized_ = false;
    bool responsePublisherInitialized_ = false;
    bool statusPublisherInitialized_ = false;
    bool livelinessInitialized_ = false;
    bool configurationValid_ = false;
    CommandHandler commandHandler_ = nullptr;
    void* commandHandlerContext_ = nullptr;
    void publishStatus();
    static void requestReceived(z_loaned_sample_t* sample, void* context);

    struct PendingRequest {
        uint16_t length;
        request_validation::Verdict verdict;
        char json[requestPayloadLimit + 1];
    };
    void publishRejection(const PendingRequest& request);
    bool admitRequest(const PendingRequest& request);
    bool publishResponseBytes(const char* data, size_t length);
    const PendingRequest* executingRequest_ = nullptr;
    StaticQueue_t requestQueueControl_{};
    alignas(4) uint8_t requestQueueStorage_[requestQueueDepth * sizeof(PendingRequest)]{};
    QueueHandle_t requestQueue_ = nullptr;
    std::atomic<uint32_t> droppedQueueRequests_{0};
    portMUX_TYPE timestampMux_ = portMUX_INITIALIZER_UNLOCKED;
    uint64_t extendedTimestampMs_ = 0;

    z_owned_session_t session_ = {};
    z_owned_subscriber_t requestSubscriber_ = {};
    z_owned_publisher_t responsePublisher_ = {};
    z_owned_publisher_t statusPublisher_ = {};
    z_owned_liveliness_token_t livelinessToken_ = {};
    ZenohConnectionState state_ = ZenohConnectionState::Disconnected;
    uint32_t lastAttemptAt_ = 0;
    uint32_t messageCounter_ = 0;
    uint32_t lastMillis_ = 0;
    uint64_t millisEpoch_ = 0;
    char bootId_[37] = {};
    char statusKey_[96] = {};
    char requestKey_[96] = {};
    char responseKey_[96] = {};
    char livelinessKey_[96] = {};
    char temperatureKey_[96] = {};
};
