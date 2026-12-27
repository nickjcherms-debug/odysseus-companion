#include "table.h"
#include "net.h"
#include <math.h>
#include <stdio.h>
#include <string.h>
#include <time.h>
#include "bsp/esp-bsp.h"
#include "display.h"
#include "esp_crt_bundle.h"
#include "esp_heap_caps.h"
#include "esp_http_client.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/idf_additions.h"
#include "freertos/queue.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "game.h"
#include "nvs.h"

LV_FONT_DECLARE(font_big);
LV_FONT_DECLARE(font_mid);
extern volatile bool talking_back;  // main.c

#define PINK 0xFF4FA3
#define TEXT 0xF2E6EE
#define DIM 0xB9AFC0
#define PANEL 0x1C1722
#define RATE 16000
#define BUF 8192

static const char *TAG = "table";
static game_t g;                 // guarded by gm; take the display lock first when you need both
static SemaphoreHandle_t gm;
static volatile bool dirty, replied;
static volatile int64_t last_change_us;
static char note[64];            // the last refusal ("No player named Zed"), shown in the middle
static char view_url[96], seat_url[GAME_MAX][96];
static const char *url, *token;
static TaskHandle_t post_task_h;
static QueueHandle_t sounds;
static esp_codec_dev_handle_t speaker;

static lv_obj_t *tv, *tile, *wedge[GAME_MAX], *wname[GAME_MAX], *wlife[GAME_MAX], *wsub[GAME_MAX], *center_lbl, *info_lbl;
static lv_obj_t *pview, *pv_name, *pv_big, *pv_what, *pv_pending, *chips, *menu, *qr_layer, *qr, *qr_lbl;
static lv_event_cb_t talk;
static volatile int64_t *activity;

enum { M_LIFE, M_POISON, M_CMD, M_TEMP, M_SLOT, M_RES };
static int pv_seat = -1, mode, mode_arg, mode_partner, pending;
static float drag_prev, drag_acc;
static lv_timer_t *commit_timer;

// ---- sound: a click per point, a chime when the turn timer runs out ------------------------------
static void sound_task(void *arg)
{
    static int16_t click[80];
    const int chime_n = RATE * 3 / 10;
    int16_t *chime = heap_caps_malloc(chime_n * 2, MALLOC_CAP_SPIRAM);  // 10 KB: not internal RAM
    assert(chime);
    for (int i = 0; i < 80; i++) click[i] = (int16_t)(3500 * (1 - i / 80.0f) * sinf(2 * (float)M_PI * 2200 * i / RATE));
    for (int i = 0; i < chime_n; i++) chime[i] = (int16_t)(6000 * (1 - i / (RATE * 0.3f)) * sinf(2 * (float)M_PI * (i < RATE / 8 ? 988 : 1319) * i / RATE));
    for (uint8_t s;;) {
        if (xQueueReceive(sounds, &s, portMAX_DELAY) && !talking_back && speaker) {
            if (s) esp_codec_dev_write(speaker, chime, chime_n * 2);
            else esp_codec_dev_write(speaker, click, sizeof click);
        }
    }
}
static void beep(uint8_t chime) { if (sounds) xQueueSend(sounds, &chime, 0); }

// ---- talking to the Worker ---------------------------------------------------------------------
static int api(const char *path, const char *body, char *buf, int timeout_ms)
{
    char full[200], auth[100];
    snprintf(full, sizeof full, "%s%s", url, path);
    snprintf(auth, sizeof auth, "Bearer %s", token);
    esp_http_client_config_t cfg = {.url = full, .crt_bundle_attach = esp_crt_bundle_attach, .timeout_ms = timeout_ms,
                                    .method = body ? HTTP_METHOD_POST : HTTP_METHOD_GET};
    esp_http_client_handle_t h = esp_http_client_init(&cfg);
    esp_http_client_set_header(h, "Authorization", auth);
    if (body) esp_http_client_set_header(h, "Content-Type", "application/json");
    int len = body ? strlen(body) : 0, status = -1, n = 0, got;
    net_take();
    esp_err_t opened = esp_http_client_open(h, len);
    net_give();
    if (opened == ESP_OK && (!len || esp_http_client_write(h, body, len) == len)
        && esp_http_client_fetch_headers(h) >= 0) {
        status = esp_http_client_get_status_code(h);
        while (n < BUF - 1 && (got = esp_http_client_read(h, buf + n, BUF - 1 - n)) > 0) n += got;
    }
    buf[n] = 0;
    esp_http_client_cleanup(h);
    return status;
}

// ---- drawing -----------------------------------------------------------------------------------
static uint32_t hex(const char *c) { return c && c[0] == '#' ? (uint32_t)strtoul(c + 1, NULL, 16) : PINK; }

static void big_number(lv_obj_t *l, const char *s)
{
    bool digits = strspn(s, "0123456789/") == strlen(s);
    lv_obj_set_style_text_font(l, digits && strlen(s) <= 3 ? &font_big : digits && strlen(s) <= 5 ? &font_mid : &lv_font_montserrat_48, 0);
    lv_label_set_text(l, s);
}

static int value(const player_t *p)
{
    switch (mode) {
        case M_POISON: return p->poison;
        case M_CMD: return p->cmd[mode_arg][mode_partner];
        case M_TEMP: return p->temp;
        case M_SLOT: return p->slots[mode_arg][1] - p->slots[mode_arg][0];
        case M_RES: return p->res[mode_arg].cur;
        default: return !strcmp(g.mode, "dnd") ? p->hp : p->life;
    }
}

static void refresh(void)  // display locked
{
    xSemaphoreTake(gm, portMAX_DELAY);
    bool dnd = !strcmp(g.mode, "dnd");
    for (int i = 0; i < GAME_MAX; i++) {
        if (i >= g.n) { lv_obj_add_flag(wedge[i], LV_OBJ_FLAG_HIDDEN); continue; }
        const player_t *p = &g.p[i];
        lv_obj_remove_flag(wedge[i], LV_OBJ_FLAG_HIDDEN);
        float a = (float)M_PI * 2 * i / g.n;
        int r = g.n == 1 ? 0 : g.n <= 2 ? 120 : 150, w = g.n >= 5 ? 128 : 150;
        lv_obj_set_size(wedge[i], w, 96);
        lv_obj_align(wedge[i], LV_ALIGN_CENTER, (int)(-r * sinf(a)), (int)(r * cosf(a)));
        lv_obj_set_style_transform_pivot_x(wedge[i], w / 2, 0);
        lv_obj_set_style_transform_pivot_y(wedge[i], 48, 0);
        lv_obj_set_style_transform_rotation(wedge[i], (int)(3600.0f * i / g.n), 0);  // each faces its seat
        lv_obj_set_style_border_color(wedge[i], lv_color_hex(hex(p->color)), 0);
        lv_obj_set_style_border_width(wedge[i], i == g.turn && !g.over ? 6 : 2, 0);
        lv_obj_set_style_opa(wedge[i], p->out ? LV_OPA_40 : LV_OPA_COVER, 0);
        lv_label_set_text(wname[i], p->name);
        lv_label_set_text_fmt(wlife[i], "%d", dnd ? p->hp : p->life);
        char sub[48] = "";
        if (p->poison) snprintf(sub + strlen(sub), sizeof sub - strlen(sub), "%dP ", p->poison);
        if (dnd && p->temp) snprintf(sub + strlen(sub), sizeof sub - strlen(sub), "+%d ", p->temp);
        if (i == g.monarch) strlcat(sub, "Monarch ", sizeof sub);
        if (i == g.initiative) strlcat(sub, "Init", sizeof sub);
        lv_label_set_text(wsub[i], sub);
    }
    char info[96];
    if (note[0]) snprintf(info, sizeof info, "%s", note);
    else if (g.over) snprintf(info, sizeof info, "%s", g.winner >= 0 ? g.p[g.winner].name : "Game over");
    else if (g.last[0]) snprintf(info, sizeof info, "%s", g.last);
    else if (dnd) snprintf(info, sizeof info, "D&D");
    else snprintf(info, sizeof info, "Round %d", g.round);
    lv_label_set_text(info_lbl, info);
    if (g.timer && !g.over) lv_label_set_text_fmt(center_lbl, "%d:%02d", g.timer_left / 60, g.timer_left % 60);
    else lv_label_set_text(center_lbl, LV_SYMBOL_LIST);
    lv_obj_set_style_text_color(center_lbl, lv_color_hex(g.timer && g.timer_left == 0 ? PINK : TEXT), 0);

    if (pv_seat >= 0 && pv_seat < g.n) {
        const player_t *p = &g.p[pv_seat];
        lv_label_set_text(pv_name, p->name);
        lv_obj_set_style_text_color(pv_name, lv_color_hex(hex(p->color)), 0);
        char s[16];
        int v = value(p) + pending;
        if (mode == M_LIFE && dnd) snprintf(s, sizeof s, "%d/%d", v, p->max);
        else snprintf(s, sizeof s, "%d", v);
        big_number(pv_big, s);
        static const char *WHAT[] = {"Life", "Poison", "", "Temp HP", "", ""};
        if (mode == M_CMD) lv_label_set_text_fmt(pv_what, "From %s's %s", g.p[mode_arg].name, mode_partner ? "partner" : "commander");
        else if (mode == M_SLOT) lv_label_set_text_fmt(pv_what, "Level %d slots left", mode_arg + 1);
        else if (mode == M_RES) lv_label_set_text(pv_what, p->res[mode_arg].name);
        else lv_label_set_text(pv_what, mode == M_LIFE && dnd ? "Hit points" : WHAT[mode]);
        if (pending) lv_label_set_text_fmt(pv_pending, "%+d", pending);
        else lv_label_set_text(pv_pending, "");
    }
    xSemaphoreGive(gm);
}

// ---- changing the game -------------------------------------------------------------------------
static uint32_t now_s(void) { time_t t = time(NULL); return t > 1767225600 ? (uint32_t)t : 0; }

static const char *apply_locked(const cJSON *a)  // gm held
{
    const char *why = game_apply(&g, a, esp_random, now_s());
    if (why) snprintf(note, sizeof note, "%s", why);
    else {
        note[0] = 0;
        dirty = true;
        last_change_us = esp_timer_get_time();
    }
    return why;
}

static void apply_one(const cJSON *a)  // from a task: not from LVGL
{
    xSemaphoreTake(gm, portMAX_DELAY);
    const char *why = apply_locked(a);
    xSemaphoreGive(gm);
    if (!why && post_task_h) xTaskNotifyGive(post_task_h);
    if (!why) replied = true;  // the answer may bring it, or the inbox wait may get there first
    display_lock(0);
    refresh();
    display_unlock();
}

static void act_ui(const char *json)  // from LVGL events (display locked)
{
    cJSON *a = cJSON_Parse(json);
    if (!a) return;
    xSemaphoreTake(gm, portMAX_DELAY);
    const char *why = apply_locked(a);
    xSemaphoreGive(gm);
    cJSON_Delete(a);
    if (!why && post_task_h) xTaskNotifyGive(post_task_h);
    refresh();
}

static void commit(void)  // display locked: the dial and + / − add up, then go in as one change
{
    if (!pending || pv_seat < 0) return;
    char j[120];
    int n = pending;
    pending = 0;
    switch (mode) {
        case M_POISON: snprintf(j, sizeof j, "{\"a\":\"poison\",\"p\":%d,\"n\":%d}", pv_seat, n); break;
        case M_CMD: snprintf(j, sizeof j, "{\"a\":\"cmd\",\"p\":%d,\"from\":%d,\"partner\":%d,\"n\":%d}", pv_seat, mode_arg, mode_partner, n); break;
        case M_TEMP: snprintf(j, sizeof j, "{\"a\":\"temp\",\"p\":%d,\"n\":%d}", pv_seat, g.p[pv_seat].temp + n); break;
        case M_SLOT: snprintf(j, sizeof j, "{\"a\":\"slot\",\"p\":%d,\"lvl\":%d,\"n\":%d}", pv_seat, mode_arg + 1, n); break;
        case M_RES: snprintf(j, sizeof j, "{\"a\":\"res\",\"p\":%d,\"i\":%d,\"n\":%d}", pv_seat, mode_arg, n); break;
        default: snprintf(j, sizeof j, "{\"a\":\"life\",\"p\":%d,\"n\":%d}", pv_seat, n);
    }
    act_ui(j);
}

static void commit_cb(lv_timer_t *t)
{
    lv_timer_pause(t);
    commit();
}

static void bump(int d)
{
    pending += d;
    *activity = esp_timer_get_time();
    beep(0);
    lv_timer_reset(commit_timer);
    lv_timer_resume(commit_timer);
    refresh();
}

// ---- the player page: dial around the edge, + and −, and what to count --------------------------
static void dial_cb(lv_event_t *e)
{
    lv_event_code_t c = lv_event_get_code(e);
    lv_point_t pt;
    lv_indev_get_point(lv_indev_active(), &pt);
    float dx = pt.x - 233, dy = pt.y - 233, a = atan2f(dy, dx);
    if (c == LV_EVENT_PRESSED) { drag_prev = a; drag_acc = 0; }
    else if (c == LV_EVENT_PRESSING && dx * dx + dy * dy > 150 * 150) {  // only the ring near the edge turns
        float d = a - drag_prev;
        if (d > (float)M_PI) d -= 2 * (float)M_PI;
        if (d < -(float)M_PI) d += 2 * (float)M_PI;
        drag_prev = a;
        drag_acc += d;
        const float step = 6 * (float)M_PI / 180;  // one point per 6 degrees; clockwise counts up
        while (drag_acc >= step) { drag_acc -= step; bump(1); }
        while (drag_acc <= -step) { drag_acc += step; bump(-1); }
    } else if (c == LV_EVENT_PRESSING) {
        drag_prev = a;
    }
}

static void plus_cb(lv_event_t *e) { bump((int)(intptr_t)lv_event_get_user_data(e)); }

static lv_obj_t *button(lv_obj_t *parent, const char *text, lv_event_cb_t cb, void *data, int w, int h)
{
    lv_obj_t *b = lv_button_create(parent);
    lv_obj_set_size(b, w, h);
    lv_obj_set_style_bg_color(b, lv_color_hex(PANEL), 0);
    lv_obj_set_style_radius(b, h / 2, 0);
    lv_obj_t *l = lv_label_create(b);
    lv_label_set_text(l, text);
    lv_obj_set_style_text_font(l, &lv_font_montserrat_16, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(TEXT), 0);
    lv_obj_center(l);
    lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, data);
    return b;
}

static lv_obj_t *label(lv_obj_t *parent, const lv_font_t *f, uint32_t color, int y)
{
    lv_obj_t *l = lv_label_create(parent);
    lv_obj_set_style_text_font(l, f, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    lv_label_set_text(l, "");
    lv_obj_align(l, LV_ALIGN_CENTER, 0, y);
    return l;
}

static void show_qr(const char *link, const char *caption)
{
    lv_obj_remove_flag(qr_layer, LV_OBJ_FLAG_HIDDEN);
    if (link[0]) {
        lv_obj_remove_flag(qr, LV_OBJ_FLAG_HIDDEN);
        lv_qrcode_update(qr, link, strlen(link));
        lv_label_set_text(qr_lbl, caption);
    } else {
        lv_obj_add_flag(qr, LV_OBJ_FLAG_HIDDEN);
        lv_label_set_text(qr_lbl, "Connect to Wi-Fi to share this game.");
    }
}

static void chip_cb(lv_event_t *e)
{
    commit();
    intptr_t v = (intptr_t)lv_event_get_user_data(e);
    int m = v >> 8, arg = v & 0xff;
    char j[80];
    if (m == 100 || m == 101) {  // Monarch, Initiative: right away
        snprintf(j, sizeof j, "{\"a\":\"token\",\"t\":\"%s\",\"p\":%d}", m == 100 ? "monarch" : "initiative", pv_seat);
        act_ui(j);
        return;
    }
    if (m == 102) { show_qr(seat_url[pv_seat], "Scan to follow the game and change your own life on your phone."); return; }
    if (m == 103) { pv_seat = -1; lv_obj_add_flag(pview, LV_OBJ_FLAG_HIDDEN); refresh(); return; }
    if (m == M_CMD && mode == M_CMD && mode_arg == arg) mode_partner ^= 1;  // tap again for their partner
    else mode_partner = 0;
    mode = m;
    mode_arg = arg;
    refresh();
}

static void chip(const char *text, int m, int arg)
{
    lv_obj_t *b = button(chips, text, chip_cb, (void *)(intptr_t)((m << 8) | arg), LV_SIZE_CONTENT, 40);
    lv_obj_set_style_pad_hor(b, 14, 0);
}

static void open_player(int s)
{
    pv_seat = s;
    mode = M_LIFE;
    mode_arg = mode_partner = pending = 0;
    lv_obj_clean(chips);
    xSemaphoreTake(gm, portMAX_DELAY);
    bool dnd = !strcmp(g.mode, "dnd");
    chip(dnd ? "HP" : "Life", M_LIFE, 0);
    if (dnd) {
        chip("Temp", M_TEMP, 0);
        for (int l = 0; l < 9; l++) {
            if (!g.p[s].slots[l][1]) continue;
            char t[8];
            snprintf(t, sizeof t, "L%d", l + 1);
            chip(t, M_SLOT, l);
        }
        for (int r = 0; r < g.p[s].nres; r++) chip(g.p[s].res[r].name, M_RES, r);
    } else {
        chip("Poison", M_POISON, 0);
        for (int o = 0; o < g.n; o++) if (o != s) chip(g.p[o].name, M_CMD, o);
        chip("Monarch", 100, 0);
        chip("Initiative", 101, 0);
    }
    chip("QR", 102, 0);
    chip(LV_SYMBOL_LEFT " Back", 103, 0);
    xSemaphoreGive(gm);
    lv_obj_remove_flag(pview, LV_OBJ_FLAG_HIDDEN);
    refresh();
}

static void wedge_cb(lv_event_t *e) { open_player((int)(intptr_t)lv_event_get_user_data(e)); }

// ---- the menu in the middle --------------------------------------------------------------------
static void rematch(void)
{
    cJSON *a = cJSON_CreateObject(), *ps = cJSON_CreateArray();
    xSemaphoreTake(gm, portMAX_DELAY);
    cJSON_AddStringToObject(a, "a", "new");
    cJSON_AddStringToObject(a, "mode", g.mode);
    for (int i = 0; i < g.n; i++) {
        const player_t *p = &g.p[i];
        cJSON *o = cJSON_CreateObject();
        cJSON_AddStringToObject(o, "name", p->name);
        cJSON_AddStringToObject(o, "color", p->color);
        cJSON_AddStringToObject(o, "commander", p->commander);
        cJSON_AddBoolToObject(o, "me", p->me);
        cJSON_AddNumberToObject(o, "hp", p->max ? p->max : 10);
        cJSON *sl = cJSON_AddArrayToObject(o, "slots"), *rs = cJSON_AddArrayToObject(o, "res");
        for (int l = 0; l < 9; l++) cJSON_AddItemToArray(sl, cJSON_CreateNumber(p->slots[l][1]));
        for (int r = 0; r < p->nres; r++) {
            cJSON *x = cJSON_CreateObject();
            cJSON_AddStringToObject(x, "name", p->res[r].name);
            cJSON_AddNumberToObject(x, "max", p->res[r].max);
            cJSON_AddItemToArray(rs, x);
        }
        cJSON_AddItemToArray(ps, o);
    }
    cJSON_AddItemToObject(a, "players", ps);
    apply_locked(a);
    xSemaphoreGive(gm);
    cJSON_Delete(a);
    if (post_task_h) xTaskNotifyGive(post_task_h);
}

static void menu_cb(lv_event_t *e)
{
    static const int TIMERS[] = {0, 60, 120, 180, 300, 600};
    int what = (int)(intptr_t)lv_event_get_user_data(e);
    char j[64];
    lv_obj_add_flag(menu, LV_OBJ_FLAG_HIDDEN);
    switch (what) {
        case 0: act_ui("{\"a\":\"turn\"}"); break;
        case 1: act_ui("{\"a\":\"undo\"}"); break;
        case 2: act_ui("{\"a\":\"roll\",\"d\":20}"); break;
        case 3: act_ui("{\"a\":\"roll\",\"d\":6}"); break;
        case 4: act_ui("{\"a\":\"coin\"}"); break;
        case 5: act_ui("{\"a\":\"pick\"}"); break;
        case 6: act_ui("{\"a\":\"day\"}"); break;
        case 7: {
            int k = 0;
            while (k < 5 && TIMERS[k] != g.timer) k++;
            snprintf(j, sizeof j, "{\"a\":\"timer\",\"s\":%d}", TIMERS[(k + 1) % 6]);
            act_ui(j);
            break;
        }
        case 8: rematch(); refresh(); break;
        case 9: {  // the last one standing wins; otherwise no winner (say it or set it on the phone)
            int left = -1, alive = 0;
            for (int i = 0; i < g.n; i++) if (!g.p[i].out) { alive++; left = i; }
            if (alive == 1) snprintf(j, sizeof j, "{\"a\":\"end\",\"winner\":%d}", left);
            else snprintf(j, sizeof j, "{\"a\":\"end\"}");
            act_ui(j);
            break;
        }
        case 10: show_qr(view_url, "Scan to watch the game on your phone."); break;
        default: break;
    }
}

static void center_cb(lv_event_t *e)
{
    note[0] = 0;
    lv_obj_remove_flag(menu, LV_OBJ_FLAG_HIDDEN);
}

static void qr_close_cb(lv_event_t *e) { lv_obj_add_flag(qr_layer, LV_OBJ_FLAG_HIDDEN); }

static void tick_cb(lv_timer_t *t)  // the turn timer counts down here, on the device only
{
    bool rang = false;
    xSemaphoreTake(gm, portMAX_DELAY);
    if (g.timer && !g.over && g.timer_left > 0 && --g.timer_left == 0) rang = true;
    bool show = g.timer && !g.over;
    xSemaphoreGive(gm);
    if (rang) beep(1);
    if (show && lv_tileview_get_tile_active(tv) == tile) refresh();
}

static lv_obj_t *layer(void)
{
    lv_obj_t *o = lv_obj_create(tile);
    lv_obj_set_size(o, 466, 466);
    lv_obj_center(o);
    lv_obj_set_style_bg_color(o, lv_color_black(), 0);
    lv_obj_set_style_border_width(o, 0, 0);
    lv_obj_set_style_radius(o, 233, 0);
    lv_obj_remove_flag(o, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(o, LV_OBJ_FLAG_HIDDEN);
    return o;
}

void table_ui(lv_obj_t *tileview, lv_event_cb_t talk_cb, volatile int64_t *last_activity_us)
{
    tv = tileview;
    talk = talk_cb;
    activity = last_activity_us;
    gm = xSemaphoreCreateMutex();
    tile = lv_tileview_add_tile(tv, 1, 1, LV_DIR_LEFT);  // right of the stopwatch
    lv_obj_add_event_cb(tile, talk, LV_EVENT_ALL, NULL);
    for (int i = 0; i < GAME_MAX; i++) {
        wedge[i] = lv_obj_create(tile);
        lv_obj_set_style_bg_color(wedge[i], lv_color_hex(PANEL), 0);
        lv_obj_set_style_radius(wedge[i], 18, 0);
        lv_obj_set_style_pad_all(wedge[i], 4, 0);
        lv_obj_remove_flag(wedge[i], LV_OBJ_FLAG_SCROLLABLE);
        lv_obj_add_flag(wedge[i], LV_OBJ_FLAG_CLICKABLE);
        lv_obj_add_event_cb(wedge[i], wedge_cb, LV_EVENT_CLICKED, (void *)(intptr_t)i);
        wname[i] = label(wedge[i], &lv_font_montserrat_16, DIM, -30);
        wlife[i] = label(wedge[i], &lv_font_montserrat_48, TEXT, 4);
        wsub[i] = label(wedge[i], &lv_font_montserrat_16, PINK, 34);
    }
    lv_obj_t *c = button(tile, "", center_cb, NULL, 84, 84);
    lv_obj_center(c);
    center_lbl = lv_obj_get_child(c, 0);
    lv_obj_set_style_text_font(center_lbl, &lv_font_montserrat_20, 0);
    info_lbl = label(tile, &lv_font_montserrat_16, DIM, 0);
    lv_obj_set_width(info_lbl, 120);
    lv_label_set_long_mode(info_lbl, LV_LABEL_LONG_DOT);
    lv_obj_align(info_lbl, LV_ALIGN_CENTER, 0, g.n == 2 ? 0 : -62);
    lv_obj_add_flag(info_lbl, LV_OBJ_FLAG_HIDDEN);  // shown once a game is loaded (table_start)

    pview = layer();
    lv_obj_add_flag(pview, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(pview, dial_cb, LV_EVENT_ALL, NULL);
    pv_name = label(pview, &lv_font_montserrat_28, PINK, -150);
    pv_what = label(pview, &lv_font_montserrat_16, DIM, -112);
    pv_big = label(pview, &font_big, TEXT, -30);
    pv_pending = label(pview, &lv_font_montserrat_28, PINK, 50);
    lv_obj_align(button(pview, "-1", plus_cb, (void *)(intptr_t)-1, 72, 72), LV_ALIGN_CENTER, -150, -30);
    lv_obj_align(button(pview, "+1", plus_cb, (void *)(intptr_t)1, 72, 72), LV_ALIGN_CENTER, 150, -30);
    chips = lv_obj_create(pview);
    lv_obj_set_size(chips, 330, 100);
    lv_obj_align(chips, LV_ALIGN_CENTER, 0, 120);
    lv_obj_set_style_bg_opa(chips, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(chips, 0, 0);
    lv_obj_set_flex_flow(chips, LV_FLEX_FLOW_ROW_WRAP);
    lv_obj_set_flex_align(chips, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_gap(chips, 6, 0);
    lv_obj_set_scroll_dir(chips, LV_DIR_VER);
    commit_timer = lv_timer_create(commit_cb, 1500, NULL);
    lv_timer_set_repeat_count(commit_timer, -1);
    lv_timer_pause(commit_timer);

    menu = layer();
    static const char *ITEMS[] = {"Next turn", "Undo", "d20", "d6", "Coin", "Random", "Day/Night", "Timer", "Rematch", "End game", "Share", "Close"};
    for (int i = 0; i < 12; i++) {
        lv_obj_t *b = button(menu, ITEMS[i], menu_cb, (void *)(intptr_t)i, 104, 60);
        lv_obj_align(b, LV_ALIGN_CENTER, (i % 3 - 1) * 112, (i / 3) * 72 - 108);
    }

    qr_layer = layer();
    lv_obj_add_flag(qr_layer, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_event_cb(qr_layer, qr_close_cb, LV_EVENT_CLICKED, NULL);
    qr = lv_qrcode_create(qr_layer);
    lv_qrcode_set_size(qr, 250);
    lv_qrcode_set_dark_color(qr, lv_color_black());
    lv_qrcode_set_light_color(qr, lv_color_white());
    lv_obj_add_flag(qr, LV_OBJ_FLAG_EVENT_BUBBLE);  // a tap on the code closes it too
    lv_obj_set_style_border_color(qr, lv_color_white(), 0);
    lv_obj_set_style_border_width(qr, 8, 0);
    lv_obj_align(qr, LV_ALIGN_CENTER, 0, -30);
    qr_lbl = label(qr_layer, &lv_font_montserrat_16, TEXT, 140);
    lv_obj_set_width(qr_lbl, 300);
    lv_label_set_long_mode(qr_lbl, LV_LABEL_LONG_WRAP);
    lv_timer_create(tick_cb, 1000, NULL);
}

// ---- keeping the game: flash, then the Worker ---------------------------------------------------
static void save(const game_t *s)
{
    nvs_handle_t h;
    if (nvs_open("table", NVS_READWRITE, &h) != ESP_OK) return;
    nvs_set_blob(h, "game", s, sizeof *s);
    nvs_commit(h);
    nvs_close(h);
}

static bool load(game_t *s)
{
    nvs_handle_t h;
    size_t n = sizeof *s;
    if (nvs_open("table", NVS_READONLY, &h) != ESP_OK) return false;
    bool ok = nvs_get_blob(h, "game", s, &n) == ESP_OK && n == sizeof *s;  // a different size is an older build's game
    nvs_close(h);
    return ok;
}

static void links(const char *body)
{
    cJSON *r = cJSON_Parse(body);
    const char *base = cJSON_GetStringValue(cJSON_GetObjectItem(r, "base"));
    const char *code = cJSON_GetStringValue(cJSON_GetObjectItem(r, "code"));
    const cJSON *seats = cJSON_GetObjectItem(r, "seats");
    view_url[0] = 0;
    for (int i = 0; i < GAME_MAX; i++) seat_url[i][0] = 0;
    if (base && code) {
        snprintf(view_url, sizeof view_url, "%s/t/%s", base, code);
        for (int i = 0; i < GAME_MAX && i < cJSON_GetArraySize(seats); i++) {
            const char *c = cJSON_GetStringValue(cJSON_GetArrayItem(seats, i));
            if (c) snprintf(seat_url[i], sizeof seat_url[i], "%s/t/%s", base, c);
        }
    }
    cJSON_Delete(r);
}

static void post_task(void *arg)
{
    static game_t snap;
    char *buf = heap_caps_malloc(BUF, MALLOC_CAP_SPIRAM);
    assert(buf);
    bool unsent = true;  // the game as loaded at start goes up once too
    for (;;) {
        ulTaskNotifyTake(pdTRUE, unsent ? pdMS_TO_TICKS(10000) : portMAX_DELAY);
        xSemaphoreTake(gm, portMAX_DELAY);
        bool changed = dirty;
        dirty = false;
        snap = g;
        xSemaphoreGive(gm);
        if (changed) save(&snap);
        if (!changed && !unsent) continue;
        cJSON *s = game_to_json(&snap);
        char *body = cJSON_PrintUnformatted(s);
        cJSON_Delete(s);
        int status = body ? api("/api/table", body, buf, 15000) : -1;
        cJSON_free(body);
        unsent = status != 200;  // offline: try again in 10 seconds with whatever is newest then
        if (!unsent) links(buf);
        else ESP_LOGW(TAG, "post: %d", status);
    }
}

static void poll_task(void *arg)
{
    char *buf = heap_caps_malloc(BUF, MALLOC_CAP_SPIRAM);
    assert(buf);
    for (;;) {
        bool over;
        xSemaphoreTake(gm, portMAX_DELAY);
        over = g.over;
        xSemaphoreGive(gm);
        // Wait for the phone and the players' links while the Table is up or a game was played in the last 2 hours.
        if (!table_showing() && (over || esp_timer_get_time() - last_change_us > 2LL * 3600 * 1000000)) {
            vTaskDelay(pdMS_TO_TICKS(3000));
            continue;
        }
        int status = api("/api/table/inbox", NULL, buf, 35000);
        if (status != 200) {
            vTaskDelay(pdMS_TO_TICKS(10000));
            continue;
        }
        cJSON *r = cJSON_Parse(buf), *a;
        cJSON_ArrayForEach(a, cJSON_GetObjectItem(r, "actions")) apply_one(a);
        cJSON_Delete(r);
    }
}

void table_start(esp_codec_dev_handle_t spk, const char *u, const char *tok)
{
    speaker = spk;
    url = u;
    token = tok;
    xSemaphoreTake(gm, portMAX_DELAY);
    if (load(&g)) { if (!g.over) last_change_us = esp_timer_get_time(); }
    else {
        game_init(&g);
        snprintf(g.id, sizeof g.id, "%08lx", (unsigned long)esp_random());  // a fresh id, so the Worker never takes it for an older copy
    }
    xSemaphoreGive(gm);
    display_lock(0);
    lv_obj_remove_flag(info_lbl, LV_OBJ_FLAG_HIDDEN);
    refresh();
    display_unlock();
    sounds = xQueueCreate(8, 1);
    xTaskCreate(sound_task, "tsound", 3072, NULL, 3, NULL);
    if (!url || !url[0]) return;  // not linked to a Morpheus yet: the counter still works here
    xTaskCreate(post_task, "tpost", 6144, NULL, 2, &post_task_h);  // writes flash, so an internal stack
    xTaskCreateWithCaps(poll_task, "tpoll", 6144, NULL, 2, NULL, MALLOC_CAP_SPIRAM);
}

void table_apply(const cJSON *d)
{
    const cJSON *list = cJSON_GetObjectItem(d, "table"), *a;
    if (!cJSON_IsArray(list) || !cJSON_GetArraySize(list)) return;
    cJSON_ArrayForEach(a, list) apply_one(a);
}

bool table_in_use(void) { return !g.over && last_change_us && esp_timer_get_time() - last_change_us < 30LL * 60 * 1000000; }

bool table_showing(void)
{
    display_lock(0);
    bool on = tile && lv_tileview_get_tile_active(tv) == tile;
    display_unlock();
    return on;
}

bool table_take_reply(void)
{
    bool r = replied;
    replied = false;
    return r;
}

void table_show(void)
{
    display_lock(0);
    lv_tileview_set_tile(tv, tile, LV_ANIM_ON);
    display_unlock();
}
