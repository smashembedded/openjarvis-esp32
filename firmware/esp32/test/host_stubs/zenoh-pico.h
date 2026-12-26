#pragma once

// Minimal host replacement for the Zenoh-Pico functions used by ZenohManager.
// It records publications and lets a test deliver samples to the subscriber callback.

#include <cstddef>
#include <cstdint>
#include <string>
#include <vector>

#define Z_FEATURE_UNSTABLE_API 1
#define Z_FEATURE_MULTI_THREAD 1
#define Z_CONFIG_MODE_KEY 0

enum z_reliability_t { Z_RELIABILITY_BEST_EFFORT, Z_RELIABILITY_RELIABLE };
using z_result_t = int8_t;

struct z_loaned_sample_t {
    std::string payload;
    z_reliability_t reliability;
};
using z_loaned_bytes_t = std::string;
using z_owned_bytes_t = std::string;
using z_owned_slice_t = std::string;
using z_view_keyexpr_t = std::string;
using SampleCallback = void (*)(z_loaned_sample_t*, void*);

struct z_owned_config_t {};
struct z_owned_session_t {};
struct z_owned_subscriber_t {};
struct z_owned_liveliness_token_t {};
struct z_owned_publisher_t {
    std::string key;
};
struct z_owned_closure_sample_t {
    SampleCallback call;
    void* context;
};
struct z_open_options_t {
    bool auto_start_read_task;
};
struct z_publisher_options_t {
    z_reliability_t reliability;
};

namespace host {
struct Publication {
    std::string key;
    std::string payload;
};
extern std::vector<Publication> publications;
extern std::string subscribedKey;
extern z_owned_closure_sample_t subscriber;
extern bool publishFails;
extern bool sessionClosed;
extern unsigned sessionsOpened;
}  // namespace host

template <typename T>
T* hostPass(T* value) {
    return value;
}
#define z_config_loan_mut hostPass
#define z_config_move hostPass
#define z_session_loan hostPass
#define z_session_loan_mut hostPass
#define z_session_move hostPass
#define z_view_keyexpr_loan hostPass
#define z_closure_sample_move hostPass
#define z_publisher_loan hostPass
#define z_publisher_move hostPass
#define z_subscriber_move hostPass
#define z_liveliness_token_move hostPass
#define z_bytes_move hostPass
#define z_slice_loan hostPass
#define z_slice_move hostPass

inline void z_config_default(z_owned_config_t*) {}
inline void z_config_drop(z_owned_config_t*) {}
inline int zp_config_insert(z_owned_config_t*, int, const char*) { return 0; }
inline void z_open_options_default(z_open_options_t*) {}
inline int z_open(z_owned_session_t*, z_owned_config_t*, z_open_options_t*) {
    host::sessionClosed = false;
    ++host::sessionsOpened;
    return 0;
}
inline z_result_t zp_start_read_task(z_owned_session_t*, void*) { return 0; }
inline z_result_t zp_start_lease_task(z_owned_session_t*, void*) { return 0; }
inline void zp_stop_read_task(z_owned_session_t*) {}
inline void zp_stop_lease_task(z_owned_session_t*) {}
inline bool z_session_is_closed(z_owned_session_t*) { return host::sessionClosed; }
inline void z_session_drop(z_owned_session_t*) {}

inline int z_view_keyexpr_from_str(z_view_keyexpr_t* key, const char* value) {
    *key = value;
    return 0;
}
inline void z_closure_sample(z_owned_closure_sample_t* closure, SampleCallback call, void*,
                             void* context) {
    *closure = {call, context};
}
inline int z_declare_subscriber(z_owned_session_t*, z_owned_subscriber_t*, z_view_keyexpr_t* key,
                                z_owned_closure_sample_t* closure, void*) {
    host::subscribedKey = *key;
    host::subscriber = *closure;
    return 0;
}
inline void z_undeclare_subscriber(z_owned_subscriber_t*) {}
inline void z_publisher_options_default(z_publisher_options_t*) {}
inline int z_declare_publisher(z_owned_session_t*, z_owned_publisher_t* publisher,
                               z_view_keyexpr_t* key, z_publisher_options_t*) {
    publisher->key = *key;
    return 0;
}
inline void z_undeclare_publisher(z_owned_publisher_t*) {}
inline int z_publisher_put(z_owned_publisher_t* publisher, z_owned_bytes_t* bytes, void*) {
    if (host::publishFails) return -1;
    host::publications.push_back({publisher->key, *bytes});
    return 0;
}
inline int z_liveliness_declare_token(z_owned_session_t*, z_owned_liveliness_token_t*,
                                      z_view_keyexpr_t*, void*) {
    return 0;
}
inline void z_liveliness_undeclare_token(z_owned_liveliness_token_t*) {}

inline z_reliability_t z_sample_reliability(const z_loaned_sample_t* sample) {
    return sample->reliability;
}
inline const z_loaned_bytes_t* z_sample_payload(const z_loaned_sample_t* sample) {
    return &sample->payload;
}
inline size_t z_bytes_len(const z_loaned_bytes_t* bytes) { return bytes->size(); }
inline int z_bytes_to_slice(const z_loaned_bytes_t* bytes, z_owned_slice_t* slice) {
    *slice = *bytes;
    return 0;
}
inline void z_bytes_copy_from_buf(z_owned_bytes_t* bytes, const uint8_t* data, size_t size) {
    bytes->assign(reinterpret_cast<const char*>(data), size);
}
inline size_t z_slice_len(const z_owned_slice_t* slice) { return slice->size(); }
inline const uint8_t* z_slice_data(const z_owned_slice_t* slice) {
    return reinterpret_cast<const uint8_t*>(slice->data());
}
inline void z_slice_drop(z_owned_slice_t*) {}
