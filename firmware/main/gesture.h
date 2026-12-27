// Gestures from the motion chip (ideas from RIG-Omni's IMU use): picked up, put face down, turned back up, shaken.
// No hardware here, so it's tested on a PC (tools/gesture).
#pragma once
#include <stdbool.h>
#include <stdint.h>

enum { G_NONE, G_PICKUP, G_FACE_DOWN, G_FACE_UP, G_SHAKE };

typedef struct {
    int up;                 // +1 or -1: the sign z has when the screen faces up (learned from touches)
    int32_t still_since, moving, down_since, up_since, last_peak, peaks, shake_from, cooldown, shake_cooldown;
    bool face_down, still;
    int gx, gy, gz;         // a slow average of the readings: where gravity is
} gesture_t;

void gesture_init(gesture_t *g);
// One reading in milli-g at time ms (about 50 a second). Returns a G_ event, or G_NONE.
int gesture_feed(gesture_t *g, int x, int y, int z, int32_t ms);
// Someone touched the screen: they're looking at it, so z's sign now is "screen up".
void gesture_learn_up(gesture_t *g);
