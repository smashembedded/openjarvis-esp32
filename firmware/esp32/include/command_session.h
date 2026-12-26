#pragma once

#include <ArduinoJson.h>

#include <cstddef>
#include <cstdint>
#include <cstring>

// Session, sequence and duplicate protection defined by "Duplicate and Restart Policy" in
// docs/communication/zenoh-interface.md. All state is volatile and uses fixed-size storage.
// Not thread-safe: use it only from the main loop.
class CommandSession {
  public:
    static constexpr size_t cacheCapacity = 16;
    static constexpr size_t sessionCapacity = 32;
    static constexpr size_t messageLimit = 512;
    static constexpr uint64_t cacheRetentionMs = 10ULL * 60ULL * 1000ULL;

    enum class Decision : uint8_t {
        Execute,
        ReplayResponse,
        IdConflict,
        StaleCommand,
        StaleSession,
        SessionLimit,
    };

    struct CachedResponse {
        const char* data = nullptr;
        size_t length = 0;
    };

    // Decides how to handle a request with a valid envelope. Both IDs must be valid UUIDs.
    // Execute consumes the sequence number; every other decision leaves the state unchanged.
    // The cached response is set only for ReplayResponse and is valid until the next store().
    Decision admit(const char* requestId, const char* sessionId, uint32_t sequence,
                   const char* request, size_t requestLength, uint64_t nowMs,
                   CachedResponse& cached) {
        const Uuid session = parseUuid(sessionId);
        if (sessionCount_ == 0 || !(sessions_[sessionCount_ - 1] == session)) {
            for (size_t index = 0; index < sessionCount_; ++index) {
                if (sessions_[index] == session) return Decision::StaleSession;
            }
            if (sessionCount_ == sessionCapacity) return Decision::SessionLimit;
            sessions_[sessionCount_++] = session;
            cacheCount_ = 0;
            nextEntry_ = 0;
            highestSequence_ = sequence;
            return Decision::Execute;
        }

        const Entry* entry = find(parseUuid(requestId), nowMs);
        if (entry != nullptr) {
            if (!sameRequest(*entry, request, requestLength)) return Decision::IdConflict;
            cached.data = entry->response;
            cached.length = entry->responseLength;
            return Decision::ReplayResponse;
        }
        if (sequence <= highestSequence_) return Decision::StaleCommand;
        highestSequence_ = sequence;
        return Decision::Execute;
    }

    // Caches the response of the request most recently admitted with Execute, evicting the oldest
    // entry when the cache is full.
    bool store(const char* requestId, const char* request, size_t requestLength,
               const char* response, size_t responseLength, uint64_t nowMs) {
        if (requestLength > messageLimit || responseLength > messageLimit) return false;
        Entry& entry = entries_[nextEntry_];
        entry.requestId = parseUuid(requestId);
        entry.storedAtMs = nowMs;
        entry.requestLength = static_cast<uint16_t>(requestLength);
        entry.responseLength = static_cast<uint16_t>(responseLength);
        std::memcpy(entry.request, request, requestLength);
        std::memcpy(entry.response, response, responseLength);
        nextEntry_ = (nextEntry_ + 1) % cacheCapacity;
        if (cacheCount_ < cacheCapacity) ++cacheCount_;
        return true;
    }

  private:
    struct Uuid {
        uint8_t bytes[16];
        bool operator==(const Uuid& other) const {
            return std::memcmp(bytes, other.bytes, sizeof(bytes)) == 0;
        }
    };

    struct Entry {
        uint64_t storedAtMs;
        Uuid requestId;
        uint16_t requestLength;
        uint16_t responseLength;
        char request[messageLimit];
        char response[messageLimit];
    };

    static Uuid parseUuid(const char* text) {
        Uuid uuid{};
        size_t digit = 0;
        for (; *text != '\0' && digit < 32; ++text) {
            if (*text == '-') continue;
            const uint8_t value = static_cast<uint8_t>(
                *text <= '9' ? *text - '0' : (*text | 0x20) - 'a' + 10);
            uuid.bytes[digit / 2] = static_cast<uint8_t>((uuid.bytes[digit / 2] << 4) | value);
            ++digit;
        }
        return uuid;
    }

    const Entry* find(const Uuid& requestId, uint64_t nowMs) const {
        for (size_t index = 0; index < cacheCount_; ++index) {
            const Entry& entry = entries_[index];
            if (entry.requestId == requestId && nowMs - entry.storedAtMs < cacheRetentionMs) {
                return &entry;
            }
        }
        return nullptr;
    }

    // Whitespace and member order are not request fields, so differing bytes are compared as JSON.
    static bool sameRequest(const Entry& entry, const char* request, size_t length) {
        if (entry.requestLength == length && std::memcmp(entry.request, request, length) == 0) {
            return true;
        }
        JsonDocument original;
        JsonDocument repeated;
        if (deserializeJson(original, entry.request, entry.requestLength) ||
            deserializeJson(repeated, request, length)) return false;
        return sameJson(original.as<JsonVariantConst>(), repeated.as<JsonVariantConst>());
    }

    // ArduinoJson's operator== treats true, 1 and 1.0 as equal, but commands do not. Recursion is
    // bounded by ArduinoJson's nesting limit.
    static bool sameJson(JsonVariantConst left, JsonVariantConst right) {
        if (left.is<JsonObjectConst>()) {
            JsonObjectConst other = right.as<JsonObjectConst>();
            if (other.isNull() || left.size() != other.size()) return false;
            for (JsonPairConst member : left.as<JsonObjectConst>()) {
                JsonVariantConst value = other[member.key()];
                if (value.isUnbound() || !sameJson(member.value(), value)) return false;
            }
            return true;
        }
        if (left.is<JsonArrayConst>()) {
            if (!right.is<JsonArrayConst>() || left.size() != right.size()) return false;
            for (size_t index = 0; index < left.size(); ++index) {
                if (!sameJson(left[index], right[index])) return false;
            }
            return true;
        }
        return left.is<bool>() == right.is<bool>() &&
               left.is<int64_t>() == right.is<int64_t>() && left == right;
    }

    Entry entries_[cacheCapacity]{};
    Uuid sessions_[sessionCapacity]{};  // The last used entry is the active session.
    size_t cacheCount_ = 0;
    size_t nextEntry_ = 0;
    size_t sessionCount_ = 0;
    uint32_t highestSequence_ = 0;
};
