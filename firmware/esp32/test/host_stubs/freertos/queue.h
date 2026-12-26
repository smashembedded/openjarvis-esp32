#pragma once

// Single-threaded bounded FIFO with the FreeRTOS static queue interface.

#include <cstddef>
#include <cstdint>
#include <cstring>

struct StaticQueue_t {
    uint8_t* storage;
    size_t itemSize;
    size_t depth;
    size_t head;
    size_t count;
};
using QueueHandle_t = StaticQueue_t*;

inline QueueHandle_t xQueueCreateStatic(size_t depth, size_t itemSize, uint8_t* storage,
                                        StaticQueue_t* control) {
    *control = {storage, itemSize, depth, 0, 0};
    return control;
}

inline int xQueueSend(QueueHandle_t queue, const void* item, int) {
    if (queue->count == queue->depth) return 0;
    const size_t slot = (queue->head + queue->count++) % queue->depth;
    std::memcpy(queue->storage + slot * queue->itemSize, item, queue->itemSize);
    return 1;
}

inline int xQueueReceive(QueueHandle_t queue, void* item, int) {
    if (queue->count == 0) return 0;
    std::memcpy(item, queue->storage + queue->head * queue->itemSize, queue->itemSize);
    queue->head = (queue->head + 1) % queue->depth;
    --queue->count;
    return 1;
}

inline void xQueueReset(QueueHandle_t queue) { queue->head = queue->count = 0; }
