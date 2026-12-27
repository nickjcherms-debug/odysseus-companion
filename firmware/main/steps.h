// Step counting from the accelerometer, for a device carried in a pocket or bag. Plain C with no ESP-IDF, so
// tools/steps_test.c can check it on a computer. Values to retune on the real board are marked "tune".
#pragma once
#include <stdint.h>

typedef struct {
    int32_t base;     // slow average of the acceleration, in mg
    int32_t last_peak_ms, pending, above;
    int32_t peak;
    uint32_t total;   // steps counted
} steps_t;

void steps_init(steps_t *s);
void steps_feed(steps_t *s, int mg, int32_t ms);  // one reading: total acceleration in mg, time in ms
