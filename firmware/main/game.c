#include "game.h"
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <strings.h>
#ifdef ESP_PLATFORM
#include "esp_heap_caps.h"
#endif

#define UNDO 50
static game_t *ring;        // snapshots taken before each change, oldest dropped (about 90 KB, so PSRAM)
static int ring_n, ring_at;
static game_t before;
static char why[64];

static const char *COLORS[GAME_MAX] = {"#ff4fa3", "#55aaff", "#ffcc33", "#66dd88", "#bb77ff", "#ff8844"};

static int clampi(int x, int lo, int hi) { return x < lo ? lo : x > hi ? hi : x; }
static bool dnd(const game_t *g) { return strcmp(g->mode, "dnd") == 0; }

static void addlog(game_t *g, const char *fmt, ...)
{
    if (g->nlog == GAME_LOG) {
        memmove(g->log[0], g->log[1], sizeof(g->log[0]) * (GAME_LOG - 1));
        g->nlog--;
    }
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(g->log[g->nlog++], GAME_LINE, fmt, ap);
    va_end(ap);
}

static const char *fail(const char *fmt, ...)
{
    va_list ap;
    va_start(ap, fmt);
    vsnprintf(why, sizeof why, fmt, ap);
    va_end(ap);
    return why;
}

// A seat number, "me", or the start of a name (any case). -1 with why set when nobody matches.
static int seat(const game_t *g, const cJSON *p)
{
    if (cJSON_IsNumber(p)) {
        int s = p->valueint;
        if (s >= 0 && s < g->n && p->valuedouble == s) return s;
        fail("No seat %d", s + 1);
        return -1;
    }
    const char *name = cJSON_GetStringValue(p);
    if (!name || !*name) { fail("Which player?"); return -1; }
    for (int i = 0; i < g->n; i++)
        if (strcasecmp(name, "me") == 0 ? g->p[i].me : strncasecmp(g->p[i].name, name, strlen(name)) == 0) return i;
    fail(strcasecmp(name, "me") == 0 ? "Nobody is marked as you" : "No player named %.24s", name);
    return -1;
}

static bool num(const cJSON *a, const char *key, int lo, int hi, int *out)
{
    const cJSON *x = cJSON_GetObjectItem(a, key);
    if (!cJSON_IsNumber(x) || x->valuedouble < lo || x->valuedouble > hi || x->valuedouble != (int)x->valuedouble) return false;
    *out = x->valueint;
    return true;
}

static void check_out(game_t *g)
{
    for (int i = 0; i < g->n; i++) {
        player_t *p = &g->p[i];
        bool out = !dnd(g) && (p->life <= 0 || p->poison >= 10);
        for (int s = 0; s < g->n && !dnd(g); s++) out |= p->cmd[s][0] >= 21 || p->cmd[s][1] >= 21;
        p->out = out;
    }
}

static void push_undo(void)
{
    if (!ring) {
#ifdef ESP_PLATFORM
        ring = heap_caps_malloc(sizeof(game_t) * UNDO, MALLOC_CAP_SPIRAM);
#else
        ring = malloc(sizeof(game_t) * UNDO);
#endif
        if (!ring) return;  // no undo, the game still works
    }
    ring[ring_at] = before;
    ring_at = (ring_at + 1) % UNDO;
    if (ring_n < UNDO) ring_n++;
}

static const char *new_game(game_t *g, const cJSON *a, uint32_t (*rnd)(void), uint32_t now)
{
    const char *mode = cJSON_GetStringValue(cJSON_GetObjectItem(a, "mode"));
    if (!mode) mode = "commander";
    if (strcmp(mode, "commander") && strcmp(mode, "standard") && strcmp(mode, "dnd")) return fail("Unknown game type");
    const cJSON *list = cJSON_GetObjectItem(a, "players");
    int n = cJSON_GetArraySize(list);
    if (!cJSON_IsArray(list) || n < 1 || n > GAME_MAX) return fail("Pick 1 to 6 players");
    memset(g, 0, sizeof *g);
    snprintf(g->id, sizeof g->id, "%08lx", (unsigned long)rnd());
    snprintf(g->mode, sizeof g->mode, "%s", mode);
    g->v = 1;
    g->n = n;
    g->start = dnd(g) ? 0 : strcmp(mode, "standard") == 0 ? 20 : 40;
    g->cmd_life = true;
    g->round = 1;
    g->monarch = g->initiative = g->winner = -1;
    g->started = now;
    for (int i = 0; i < n; i++) {
        const cJSON *o = cJSON_GetArrayItem(list, i);
        player_t *p = &g->p[i];
        const char *name = cJSON_GetStringValue(cJSON_GetObjectItem(o, "name"));
        const char *color = cJSON_GetStringValue(cJSON_GetObjectItem(o, "color"));
        const char *cmdr = cJSON_GetStringValue(cJSON_GetObjectItem(o, "commander"));
        if (name && *name) snprintf(p->name, sizeof p->name, "%s", name);
        else snprintf(p->name, sizeof p->name, "Player %d", i + 1);
        snprintf(p->color, sizeof p->color, "%s", color && strlen(color) == 7 && color[0] == '#' ? color : COLORS[i]);
        if (cmdr) snprintf(p->commander, sizeof p->commander, "%s", cmdr);
        p->me = cJSON_IsTrue(cJSON_GetObjectItem(o, "me"));
        p->life = g->start;
        if (dnd(g)) {
            int hp;
            p->max = p->hp = num(o, "hp", 1, 999, &hp) ? hp : 10;
            const cJSON *slots = cJSON_GetObjectItem(o, "slots");
            for (int l = 0; l < 9 && l < cJSON_GetArraySize(slots); l++) {
                const cJSON *m = cJSON_GetArrayItem(slots, l);
                if (cJSON_IsNumber(m)) p->slots[l][1] = clampi(m->valueint, 0, 9);
            }
            const cJSON *res = cJSON_GetObjectItem(o, "res");
            for (int r = 0; r < 4 && r < cJSON_GetArraySize(res); r++) {
                const cJSON *x = cJSON_GetArrayItem(res, r);
                const char *rn = cJSON_GetStringValue(cJSON_GetObjectItem(x, "name"));
                int max;
                if (!rn || !num(x, "max", 1, 99, &max)) continue;
                snprintf(p->res[p->nres].name, sizeof p->res[0].name, "%s", rn);
                p->res[p->nres].cur = p->res[p->nres].max = max;
                p->nres++;
            }
        }
    }
    ring_n = 0;  // undo never reaches back into the last game
    addlog(g, "New %s game", dnd(g) ? "D&D" : mode);
    return NULL;
}

static void change_life(game_t *g, int s, int n)
{
    player_t *p = &g->p[s];
    if (dnd(g)) {
        if (n < 0) {
            int soak = p->temp < -n ? p->temp : -n;
            p->temp -= soak;
            n += soak;
        }
        p->hp = clampi(p->hp + n, 0, p->max);
        addlog(g, "%s %+d (%d HP)", p->name, n, p->hp);
    } else {
        p->life = clampi(p->life + n, -999, 999);
        addlog(g, "%s %+d (%d)", p->name, n, p->life);
    }
}

static const char *apply(game_t *g, const cJSON *a, uint32_t (*rnd)(void), uint32_t now)
{
    const char *what = cJSON_GetStringValue(cJSON_GetObjectItem(a, "a"));
    if (!what) return fail("Unknown action");
    if (strcmp(what, "new") == 0) return new_game(g, a, rnd, now);
    if (g->over) return fail("The game is over. Start a new one");
    const cJSON *pj = cJSON_GetObjectItem(a, "p");
    int n = 0, s;

    if (!strcmp(what, "life") || !strcmp(what, "hp")) {
        if (!strcmp(what, "hp") && !dnd(g)) return fail("Not a D&D game");
        if ((s = seat(g, pj)) < 0) return why;
        if (!num(a, "n", -999, 999, &n)) return fail("How much?");
        change_life(g, s, n);
    } else if (!strcmp(what, "all")) {
        if (!num(a, "n", -999, 999, &n)) return fail("How much?");
        for (int i = 0; i < g->n; i++) change_life(g, i, n);
    } else if (!strcmp(what, "cmd")) {
        if (dnd(g)) return fail("Not a Commander game");
        int from, partner = 0;
        if ((s = seat(g, pj)) < 0 || (from = seat(g, cJSON_GetObjectItem(a, "from"))) < 0) return why;
        if (!num(a, "n", -999, 999, &n)) return fail("How much?");
        if (cJSON_GetObjectItem(a, "partner") && !num(a, "partner", 0, 1, &partner)) return fail("Partner is 0 or 1");
        int16_t *c = &g->p[s].cmd[from][partner];
        int was = *c;
        *c = clampi(*c + n, 0, 999);
        if (g->cmd_life) g->p[s].life = clampi(g->p[s].life - (*c - was), -999, 999);
        addlog(g, "%s took %d from %s's %s", g->p[s].name, *c - was, g->p[from].name, partner ? "partner" : "commander");
    } else if (!strcmp(what, "poison")) {
        if ((s = seat(g, pj)) < 0) return why;
        if (!num(a, "n", -99, 99, &n)) return fail("How much?");
        g->p[s].poison = clampi(g->p[s].poison + n, 0, 99);
        addlog(g, "%s has %d poison", g->p[s].name, g->p[s].poison);
    } else if (!strcmp(what, "token")) {
        const char *t = cJSON_GetStringValue(cJSON_GetObjectItem(a, "t"));
        bool mon = t && !strcmp(t, "monarch");
        if (!t || (!mon && strcmp(t, "initiative"))) return fail("Monarch or initiative?");
        if ((s = seat(g, pj)) < 0) return why;
        *(mon ? &g->monarch : &g->initiative) = s;
        addlog(g, "%s %s", g->p[s].name, mon ? "is the monarch" : "has the initiative");
    } else if (!strcmp(what, "day")) {
        int to;
        g->day = num(a, "to", 1, 2, &to) ? to : g->day == 1 ? 2 : 1;  // "it's night", or flip it
        addlog(g, "It's %s", g->day == 1 ? "day" : "night");
    } else if (!strcmp(what, "turn")) {
        for (int k = 0; k < g->n; k++) {
            g->turn = (g->turn + 1) % g->n;
            if (g->turn == 0) g->round++;
            if (!g->p[g->turn].out) break;
        }
        g->timer_left = g->timer;
        addlog(g, "%s's turn", g->p[g->turn].name);
    } else if (!strcmp(what, "timer")) {
        if (!num(a, "s", 0, 600, &n)) return fail("The timer is 0 to 10 minutes");
        g->timer = g->timer_left = n;
        addlog(g, n ? "Turn timer %d min" : "Turn timer off", n / 60);
    } else if (!strcmp(what, "cmdlife")) {
        const cJSON *on = cJSON_GetObjectItem(a, "on");
        if (!cJSON_IsBool(on)) return fail("On or off?");
        g->cmd_life = cJSON_IsTrue(on);
        addlog(g, "Commander damage %s life", g->cmd_life ? "lowers" : "doesn't lower");
    } else if (!strcmp(what, "roll")) {
        int d, mod = 0;
        if (!num(a, "d", 2, 100, &d) || !strchr("\x04\x06\x08\x0a\x0c\x14\x64", d)) return fail("Roll a d4, d6, d8, d10, d12, d20 or d100");
        if (cJSON_GetObjectItem(a, "mod") && !num(a, "mod", -99, 99, &mod)) return fail("Bad modifier");
        int r = (int)(rnd() % d) + 1;
        if (mod) snprintf(g->last, sizeof g->last, "d%d %c %d: %d", d, mod > 0 ? '+' : '-', abs(mod), r + mod);
        else snprintf(g->last, sizeof g->last, "d%d: %d", d, r);
        addlog(g, "%s", g->last);
    } else if (!strcmp(what, "coin")) {
        snprintf(g->last, sizeof g->last, "Coin: %s", rnd() % 2 ? "heads" : "tails");
        addlog(g, "%s", g->last);
    } else if (!strcmp(what, "pick")) {
        int in[GAME_MAX], k = 0;
        for (int i = 0; i < g->n; i++) if (!g->p[i].out) in[k++] = i;
        if (!k) return fail("Everyone is out");
        snprintf(g->last, sizeof g->last, "Random player: %.16s", g->p[in[rnd() % k]].name);
        addlog(g, "%s", g->last);
    } else if (!strcmp(what, "end")) {
        const cJSON *w = cJSON_GetObjectItem(a, "winner");
        g->winner = w ? seat(g, w) : -1;
        if (w && g->winner < 0) return why;
        g->over = true;
        if (g->winner >= 0) addlog(g, "%s wins", g->p[g->winner].name);
        else addlog(g, "Game over");
    } else if (!strcmp(what, "temp") || !strcmp(what, "slot") || !strcmp(what, "res")) {
        if (!dnd(g)) return fail("Not a D&D game");
        if ((s = seat(g, pj)) < 0) return why;
        player_t *p = &g->p[s];
        if (!num(a, "n", -999, 999, &n)) return fail("How much?");
        if (!strcmp(what, "temp")) {
            p->temp = clampi(n, 0, 999);
            addlog(g, "%s has %d temp HP", p->name, p->temp);
        } else if (!strcmp(what, "slot")) {
            int l;
            if (!num(a, "lvl", 1, 9, &l)) return fail("Slot level 1 to 9");
            uint8_t *u = p->slots[l - 1];
            u[0] = clampi(u[0] - n, 0, u[1]);
            addlog(g, "%s: level %d slots %d of %d left", p->name, l, u[1] - u[0], u[1]);
        } else {
            int i;
            if (!num(a, "i", 0, 3, &i) || i >= p->nres) return fail("No such resource");
            p->res[i].cur = clampi(p->res[i].cur + n, 0, p->res[i].max);
            addlog(g, "%s: %s %d of %d", p->name, p->res[i].name, p->res[i].cur, p->res[i].max);
        }
    } else {
        return fail("Unknown action");
    }
    return NULL;
}

static uint32_t zero(void) { return 0; }

void game_init(game_t *g)
{
    cJSON *a = cJSON_Parse("{\"a\":\"new\",\"players\":[{},{},{},{}]}");
    new_game(g, a, zero, 0);
    cJSON_Delete(a);
}

const char *game_apply(game_t *g, const cJSON *a, uint32_t (*rnd)(void), uint32_t now_s)
{
    const char *what = cJSON_GetStringValue(cJSON_GetObjectItem(a, "a"));
    if (what && !strcmp(what, "undo")) {
        if (!ring_n) return fail("Nothing to undo");
        ring_at = (ring_at + UNDO - 1) % UNDO;
        ring_n--;
        int32_t v = g->v;
        *g = ring[ring_at];
        g->v = v + 1;  // still newer, so the Worker and phones take it
        return NULL;
    }
    before = *g;
    const char *err = apply(g, a, rnd, now_s);
    if (err) { *g = before; return err; }
    if (strcmp(what, "new")) {
        g->v++;
        push_undo();
    }
    check_out(g);
    return NULL;
}

int game_version(const game_t *g) { return g->v; }

cJSON *game_to_json(const game_t *g)
{
    cJSON *o = cJSON_CreateObject();
    cJSON_AddStringToObject(o, "id", g->id);
    cJSON_AddNumberToObject(o, "v", g->v);
    cJSON_AddStringToObject(o, "mode", g->mode);
    cJSON_AddNumberToObject(o, "start", g->start);
    cJSON_AddBoolToObject(o, "cmd_life", g->cmd_life);
    cJSON_AddNumberToObject(o, "turn", g->turn);
    cJSON_AddNumberToObject(o, "round", g->round);
    cJSON_AddNumberToObject(o, "timer", g->timer);
    cJSON_AddNumberToObject(o, "timer_left", g->timer_left);
    cJSON_AddNumberToObject(o, "day", g->day);
    cJSON_AddNumberToObject(o, "monarch", g->monarch);
    cJSON_AddNumberToObject(o, "initiative", g->initiative);
    cJSON_AddNumberToObject(o, "started", g->started);
    cJSON_AddBoolToObject(o, "over", g->over);
    cJSON_AddNumberToObject(o, "winner", g->winner);
    cJSON_AddStringToObject(o, "last", g->last);
    cJSON *log = cJSON_AddArrayToObject(o, "log");
    for (int i = 0; i < g->nlog; i++) cJSON_AddItemToArray(log, cJSON_CreateString(g->log[i]));
    cJSON *ps = cJSON_AddArrayToObject(o, "players");
    for (int i = 0; i < g->n; i++) {
        const player_t *p = &g->p[i];
        cJSON *x = cJSON_CreateObject();
        cJSON_AddStringToObject(x, "name", p->name);
        cJSON_AddStringToObject(x, "color", p->color);
        cJSON_AddStringToObject(x, "commander", p->commander);
        cJSON_AddBoolToObject(x, "me", p->me);
        cJSON_AddBoolToObject(x, "out", p->out);
        cJSON_AddNumberToObject(x, "life", p->life);
        cJSON_AddNumberToObject(x, "poison", p->poison);
        cJSON *cmd = cJSON_AddArrayToObject(x, "cmd");
        for (int s = 0; s < g->n; s++) {
            cJSON *pair = cJSON_CreateArray();
            cJSON_AddItemToArray(pair, cJSON_CreateNumber(p->cmd[s][0]));
            cJSON_AddItemToArray(pair, cJSON_CreateNumber(p->cmd[s][1]));
            cJSON_AddItemToArray(cmd, pair);
        }
        cJSON_AddNumberToObject(x, "hp", p->hp);
        cJSON_AddNumberToObject(x, "max", p->max);
        cJSON_AddNumberToObject(x, "temp", p->temp);
        cJSON *slots = cJSON_AddArrayToObject(x, "slots");
        for (int l = 0; l < 9; l++) {
            cJSON *pair = cJSON_CreateArray();
            cJSON_AddItemToArray(pair, cJSON_CreateNumber(p->slots[l][0]));
            cJSON_AddItemToArray(pair, cJSON_CreateNumber(p->slots[l][1]));
            cJSON_AddItemToArray(slots, pair);
        }
        cJSON *res = cJSON_AddArrayToObject(x, "res");
        for (int r = 0; r < p->nres; r++) {
            cJSON *y = cJSON_CreateObject();
            cJSON_AddStringToObject(y, "name", p->res[r].name);
            cJSON_AddNumberToObject(y, "cur", p->res[r].cur);
            cJSON_AddNumberToObject(y, "max", p->res[r].max);
            cJSON_AddItemToArray(res, y);
        }
        cJSON_AddItemToArray(ps, x);
    }
    return o;
}

static int geti(const cJSON *o, const char *k, int lo, int hi, int def)
{
    const cJSON *x = cJSON_GetObjectItem(o, k);
    return cJSON_IsNumber(x) ? clampi(x->valueint, lo, hi) : def;
}

static void gets_(char *dst, size_t cap, const cJSON *o, const char *k)
{
    const char *s = cJSON_GetStringValue(cJSON_GetObjectItem(o, k));
    snprintf(dst, cap, "%s", s ? s : "");
}

static int pair(const cJSON *arr, int i, int j)
{
    const cJSON *x = cJSON_GetArrayItem(cJSON_GetArrayItem(arr, i), j);
    return cJSON_IsNumber(x) ? x->valueint : 0;
}

// For a game saved in flash. false (and g untouched) when it doesn't look like one.
bool game_from_json(game_t *g, const cJSON *o)
{
    const char *id = cJSON_GetStringValue(cJSON_GetObjectItem(o, "id"));
    const char *mode = cJSON_GetStringValue(cJSON_GetObjectItem(o, "mode"));
    const cJSON *ps = cJSON_GetObjectItem(o, "players");
    int n = cJSON_GetArraySize(ps);
    if (!id || strlen(id) != 8 || !mode || strlen(mode) >= sizeof g->mode || n < 1 || n > GAME_MAX) return false;
    memset(g, 0, sizeof *g);
    snprintf(g->id, sizeof g->id, "%s", id);
    snprintf(g->mode, sizeof g->mode, "%s", mode);
    g->v = geti(o, "v", 0, 0x7fffffff, 0);
    g->n = n;
    g->start = geti(o, "start", 0, 999, 40);
    g->cmd_life = !cJSON_IsFalse(cJSON_GetObjectItem(o, "cmd_life"));
    g->turn = geti(o, "turn", 0, n - 1, 0);
    g->round = geti(o, "round", 1, 9999, 1);
    g->timer = geti(o, "timer", 0, 600, 0);
    g->timer_left = geti(o, "timer_left", 0, 600, 0);
    g->day = geti(o, "day", 0, 2, 0);
    g->monarch = geti(o, "monarch", -1, n - 1, -1);
    g->initiative = geti(o, "initiative", -1, n - 1, -1);
    g->winner = geti(o, "winner", -1, n - 1, -1);
    const cJSON *st = cJSON_GetObjectItem(o, "started");
    g->started = cJSON_IsNumber(st) && st->valuedouble > 0 ? (uint32_t)st->valuedouble : 0;
    g->over = cJSON_IsTrue(cJSON_GetObjectItem(o, "over"));
    gets_(g->last, sizeof g->last, o, "last");
    const cJSON *log = cJSON_GetObjectItem(o, "log");
    for (int i = 0; i < cJSON_GetArraySize(log) && g->nlog < GAME_LOG; i++) {
        const char *line = cJSON_GetStringValue(cJSON_GetArrayItem(log, i));
        if (line) snprintf(g->log[g->nlog++], GAME_LINE, "%s", line);
    }
    for (int i = 0; i < n; i++) {
        const cJSON *x = cJSON_GetArrayItem(ps, i);
        player_t *p = &g->p[i];
        gets_(p->name, sizeof p->name, x, "name");
        gets_(p->color, sizeof p->color, x, "color");
        gets_(p->commander, sizeof p->commander, x, "commander");
        p->me = cJSON_IsTrue(cJSON_GetObjectItem(x, "me"));
        p->out = cJSON_IsTrue(cJSON_GetObjectItem(x, "out"));
        p->life = geti(x, "life", -999, 999, g->start);
        p->poison = geti(x, "poison", 0, 99, 0);
        const cJSON *cmd = cJSON_GetObjectItem(x, "cmd");
        for (int s = 0; s < n; s++) { p->cmd[s][0] = clampi(pair(cmd, s, 0), 0, 999); p->cmd[s][1] = clampi(pair(cmd, s, 1), 0, 999); }
        p->max = geti(x, "max", 0, 999, 0);
        p->hp = geti(x, "hp", 0, p->max, 0);
        p->temp = geti(x, "temp", 0, 999, 0);
        const cJSON *slots = cJSON_GetObjectItem(x, "slots");
        for (int l = 0; l < 9; l++) { p->slots[l][1] = clampi(pair(slots, l, 1), 0, 9); p->slots[l][0] = clampi(pair(slots, l, 0), 0, p->slots[l][1]); }
        const cJSON *res = cJSON_GetObjectItem(x, "res");
        for (int r = 0; r < 4 && r < cJSON_GetArraySize(res); r++) {
            const cJSON *y = cJSON_GetArrayItem(res, r);
            gets_(p->res[r].name, sizeof p->res[0].name, y, "name");
            p->res[r].max = geti(y, "max", 0, 99, 0);
            p->res[r].cur = geti(y, "cur", 0, p->res[r].max, 0);
            p->nres++;
        }
    }
    return true;
}
