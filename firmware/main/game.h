// The Table life counter's rules: a fixed-size game state and the actions that change it.
// No LVGL, no flash, no network here, so it runs and is tested on a PC (firmware/tools/game).
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "cJSON.h"

#define GAME_MAX 6
#define GAME_LOG 20
#define GAME_LINE 48

typedef struct {
    char name[25], color[8], commander[33];
    bool me, out;
    int16_t life, poison;
    int16_t cmd[GAME_MAX][2];   // commander damage taken from each seat, [0] its commander, [1] its partner
    int16_t hp, max, temp;      // D&D
    uint8_t slots[9][2];        // D&D spell slots by level: used, max
    uint8_t nres;
    struct { char name[17]; int8_t cur, max; } res[4];
} player_t;

typedef struct game {
    char id[9], mode[10], last[32];
    int32_t v;
    int16_t start, round, timer, timer_left;
    bool cmd_life, over;
    uint8_t n, turn, day, nlog;  // day: 0 not yet, 1 day, 2 night
    int8_t monarch, initiative, winner;
    uint32_t started;
    char log[GAME_LOG][GAME_LINE];  // newest last
    player_t p[GAME_MAX];
} game_t;

void game_init(game_t *g);
// NULL when the action was applied, else a short reason to show or say ("No player named Kat").
const char *game_apply(game_t *g, const cJSON *action, uint32_t (*rnd)(void), uint32_t now_s);
cJSON *game_to_json(const game_t *g);
bool game_from_json(game_t *g, const cJSON *state);
int game_version(const game_t *g);
