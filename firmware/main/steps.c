#include "steps.h"

#define RISE_MG 120      // tune: how far above the average a step's jolt must reach
#define MIN_GAP_MS 280   // faster than about 3.5 steps a second isn't walking
#define MAX_GAP_MS 2000  // a longer pause ends a walk
#define START_STEPS 6    // steps count only once there are this many in a row, so a bump or picking it up isn't a walk

void steps_init(steps_t *s)
{
    *s = (steps_t){.base = 1000, .last_peak_ms = -MAX_GAP_MS * 2};
}

void steps_feed(steps_t *s, int mg, int32_t ms)
{
    s->base += (mg - s->base) / 16;  // about a third of a second at 50 readings a second
    int rise = mg - s->base;
    if (rise > RISE_MG) {
        if (!s->above || rise > s->peak) s->peak = rise;
        s->above = 1;
        return;
    }
    if (!s->above || rise > RISE_MG / 3) return;  // wait until the jolt has passed
    s->above = 0;  // one jolt is one step candidate
    int32_t gap = ms - s->last_peak_ms;
    if (gap < MIN_GAP_MS) return;
    s->last_peak_ms = ms;
    if (gap > MAX_GAP_MS) {
        s->pending = 1;
        return;
    }
    if (s->pending > 0 && ++s->pending >= START_STEPS) {
        s->total += s->pending;
        s->pending = -1;  // walking: from now on each step counts at once
    } else if (s->pending < 0) {
        s->total++;
    }
}
