#include "gesture.h"
#include <stdlib.h>

#define STILL_MG 60       // readings within this of gravity count as still
#define MOVE_MG 300       // a pick-up moves at least this much off gravity
#define STILL_MS 2000     // still this long before a pick-up counts
#define DOWN_MG 800       // face down: z at least this far toward the table
#define SIDE_MG 350       // and lying flat
#define DOWN_MS 1500
#define UP_MS 500
#define SHAKE_MG 2200     // a shake swings past 2.2 g
#define SHAKE_GAP_MS 80
#define SHAKE_PEAKS 3
#define SHAKE_WINDOW_MS 1200
#define COOLDOWN_MS 2000

void gesture_init(gesture_t *g)
{
    *g = (gesture_t){.up = 1, .gz = 1000, .still = true};
}

void gesture_learn_up(gesture_t *g)
{
    if (abs(g->gz) > 500) g->up = g->gz > 0 ? 1 : -1;
}

int gesture_feed(gesture_t *g, int x, int y, int z, int32_t ms)
{
    g->gx += (x - g->gx) / 8;  // gravity, smoothed over about a sixth of a second
    g->gy += (y - g->gy) / 8;
    g->gz += (z - g->gz) / 8;
    int dev = abs(x - g->gx) + abs(y - g->gy) + abs(z - g->gz);
    int mag2 = x * x + y * y + z * z;

    // Shake: several big swings close together.
    if (mag2 > SHAKE_MG * SHAKE_MG && ms - g->last_peak >= SHAKE_GAP_MS) {
        if (ms - g->shake_from > SHAKE_WINDOW_MS) { g->shake_from = ms; g->peaks = 0; }
        g->last_peak = ms;
        if (++g->peaks >= SHAKE_PEAKS && ms >= g->shake_cooldown) {
            g->peaks = 0;
            g->shake_cooldown = ms + COOLDOWN_MS;
            g->still = false;
            g->still_since = ms;
            return G_SHAKE;
        }
    }

    // Face down and back up.
    int toward_table = -g->gz * g->up;
    bool flat_down = toward_table > DOWN_MG && abs(g->gx) < SIDE_MG && abs(g->gy) < SIDE_MG;
    if (!g->face_down) {
        if (!flat_down) g->down_since = ms;
        else if (ms - g->down_since >= DOWN_MS) {
            g->face_down = true;
            g->up_since = ms;
            return G_FACE_DOWN;
        }
    } else {
        if (toward_table > 300) g->up_since = ms;
        else if (ms - g->up_since >= UP_MS) {
            g->face_down = false;
            g->down_since = ms;
            g->still_since = ms;
            g->still = false;
            return G_FACE_UP;
        }
        return G_NONE;
    }

    // Pick-up: still for a while, then real movement.
    if (dev < STILL_MG) {
        if (!g->still && ms - g->still_since >= STILL_MS) g->still = true;
        g->moving = 0;
    } else {
        if (dev > MOVE_MG) g->moving++;
        if (dev >= STILL_MG && !g->still) g->still_since = ms;
        if (g->still && g->moving >= 3 && ms >= g->cooldown) {
            g->still = false;
            g->still_since = ms;
            g->moving = 0;
            g->cooldown = ms + COOLDOWN_MS;
            return G_PICKUP;
        }
    }
    return G_NONE;
}
