// Widgets on the round screen, drawn like the round-device mockups: true black, a thin ring
// that fills toward the goal, Morpheus folded into the widget's shape, and the main number big.
// Layout mirrors phone/lib/screens/widgets_screen.dart (both use the 466 px mockup coordinates).
#include <string.h>
#include <stdio.h>
#include "freertos/FreeRTOS.h"
#include "net.h"
#include "freertos/idf_additions.h"
#include "freertos/queue.h"
#include "esp_log.h"
#include "esp_heap_caps.h"
#include "esp_http_client.h"
#include "esp_crt_bundle.h"
#include "esp_timer.h"
#include "cJSON.h"
#include "bsp/esp-bsp.h"
#include "display.h"
#include "widgets.h"

static const char *TAG = "widgets";
LV_FONT_DECLARE(font_big);
LV_FONT_DECLARE(font_mid);

// ---- Morpheus's widget shapes (PNG files embedded by main/CMakeLists.txt, made by tools/make_faces.py) ----
#define ICON(n) extern const uint8_t n##_png_start[] asm("_binary_" #n "_png_start"); \
                extern const uint8_t n##_png_end[]   asm("_binary_" #n "_png_end");
ICON(drop) ICON(cup) ICON(check) ICON(clock) ICON(card) ICON(note) ICON(sun) ICON(book) ICON(heart) ICON(star)
#define N_ICONS 10
static const char *icon_names[N_ICONS] = {"drop", "cup", "check", "clock", "card", "note", "sun", "book", "heart", "star"};
static const uint8_t *icon_data[N_ICONS][2] = {
    {drop_png_start, drop_png_end}, {cup_png_start, cup_png_end}, {check_png_start, check_png_end},
    {clock_png_start, clock_png_end}, {card_png_start, card_png_end}, {note_png_start, note_png_end},
    {sun_png_start, sun_png_end}, {book_png_start, book_png_end}, {heart_png_start, heart_png_end},
    {star_png_start, star_png_end}};
static lv_image_dsc_t icons[N_ICONS];

static uint32_t color_of(const char *name)
{
    static const struct { const char *name; uint32_t hex; } colors[] = {
        {"violet", 0xA77BFF}, {"teal", 0x3DD6C6}, {"amber", 0xFFB547}, {"green", 0x5FD39A}, {"sky", 0x5AB8FF}};
    for (int i = 0; i < 5; i++) if (name && !strcmp(name, colors[i].name)) return colors[i].hex;
    return 0xFF4FA3;  // Morpheus pink
}

#define TEXT   0xF4EEF6
#define MUTED  0xABA3B5
#define TRACK  0x2B2630
#define MAX_W  20
#define MAX_CHECKS 4
#define BUF    (32 * 1024)

// What a page needs to update itself right away when tapped, before the Worker answers.
typedef struct {
    char id[16];
    int hero;  // index of the big block, -1 for none
    char type[8];
    int n, goal, step;
    lv_obj_t *tile, *arc, *num;
    lv_obj_t *checks[MAX_CHECKS];
    int check_block[MAX_CHECKS], nchecks;
} page_t;

typedef struct { char id[16]; int block; char op[8]; } act_t;

static lv_obj_t *tv, *home, *home_ring, *pins[2];
static const char *url, *token;
static lv_event_cb_t talk_cb;
static volatile int64_t *activity;
static page_t pages[MAX_W];
static int npages;
static char pending_show[16];
static QueueHandle_t acts;
static char *buf, *last;

// ---- talking to the Worker ---------------------------------------------------
static int api(const char *path, const char *body)  // GET without a body, POST with one
{
    char full[220], auth[100];
    snprintf(full, sizeof(full), "%s%s", url, path);
    snprintf(auth, sizeof(auth), "Bearer %s", token);
    esp_http_client_config_t cfg = {.url = full, .crt_bundle_attach = esp_crt_bundle_attach, .timeout_ms = 30000,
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

static void queue_act(const char *id, int block, const char *op)
{
    act_t a = {.block = block};
    strlcpy(a.id, id, sizeof(a.id));
    strlcpy(a.op, op, sizeof(a.op));
    xQueueSend(acts, &a, 0);
}

// ---- drawing -------------------------------------------------------------------
// The built-in fonts are plain ASCII: swap the punctuation Claude likes for look-alikes
// and drop other symbols, so they don't show as boxes.
static void plain(char *out, const char *in, int cap)
{
    static const struct { const char *from, *to; } swaps[] = {
        {"\u2019", "'"}, {"\u2018", "'"}, {"\u201C", "\""}, {"\u201D", "\""}, {"\u2014", "-"}, {"\u2013", "-"},
        {"\u2026", "..."}, {"\u00B0", ""}, {"\u00B7", "-"}};
    int o = 0;
    while (*in && o < cap - 4) {
        int hit = 0;
        for (int i = 0; i < (int)(sizeof(swaps) / sizeof(swaps[0])) && !hit; i++) {
            int n = strlen(swaps[i].from);
            if (!strncmp(in, swaps[i].from, n)) {
                o += snprintf(out + o, cap - o, "%s", swaps[i].to);
                in += n;
                hit = 1;
            }
        }
        if (hit) continue;
        if ((unsigned char)*in < 0x80) out[o++] = *in++;
        else in++;  // the rest of an unknown character's bytes
    }
    out[o] = 0;
}

static lv_obj_t *text(lv_obj_t *parent, const char *s, const lv_font_t *font, uint32_t color, int y, int width)
{
    char clean[320];
    plain(clean, s, sizeof(clean));
    lv_obj_t *l = lv_label_create(parent);
    lv_label_set_text(l, clean);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_width(l, width);
    lv_label_set_long_mode(l, LV_LABEL_LONG_WRAP);
    lv_obj_align(l, LV_ALIGN_TOP_MID, 0, y);
    return l;
}

static void shape(lv_obj_t *parent, const char *icon, int y, int px)
{
    int i = 0;
    while (i < N_ICONS && !(icon && !strcmp(icon, icon_names[i]))) i++;
    lv_obj_t *img = lv_image_create(parent);
    lv_image_set_src(img, &icons[i < N_ICONS ? i : 0]);
    lv_image_set_scale(img, px * 256 / 140);
    lv_obj_align(img, LV_ALIGN_TOP_MID, 0, y + (px - 140) / 2);  // scaling keeps the image's 140 px box
}

static lv_obj_t *ring(lv_obj_t *parent, uint32_t color, int permille)
{
    lv_obj_t *a = lv_arc_create(parent);
    lv_obj_set_size(a, 448, 448);
    lv_obj_center(a);
    lv_arc_set_rotation(a, 270);
    lv_arc_set_bg_angles(a, 0, 360);
    lv_arc_set_range(a, 0, 1000);
    lv_arc_set_value(a, permille);
    lv_obj_remove_style(a, NULL, LV_PART_KNOB);
    lv_obj_set_clickable(a, false);
    lv_obj_set_style_arc_width(a, 6, LV_PART_MAIN);
    lv_obj_set_style_arc_color(a, lv_color_hex(TRACK), LV_PART_MAIN);
    lv_obj_set_style_arc_width(a, 6, LV_PART_INDICATOR);
    lv_obj_set_style_arc_color(a, lv_color_hex(color), LV_PART_INDICATOR);
    lv_obj_set_style_arc_opa(a, permille > 0 ? LV_OPA_COVER : LV_OPA_TRANSP, LV_PART_INDICATOR);
    return a;
}

static int permille(int n, int of) { return of > 0 ? (n >= of ? 1000 : n * 1000 / of) : 0; }

static void show_counter(page_t *p)
{
    char s[16];
    snprintf(s, sizeof(s), "%d", p->n);
    lv_label_set_text(p->num, s);
    lv_obj_set_style_text_font(p->num, p->n > 999 ? &lv_font_montserrat_48 : p->n > 99 ? &font_mid : &font_big, 0);
    lv_obj_align(p->num, LV_ALIGN_CENTER, 0, -8);  // level with the - and + buttons whatever the size
    lv_arc_set_value(p->arc, permille(p->n, p->goal));
    lv_obj_set_style_arc_opa(p->arc, p->goal > 0 && p->n > 0 ? LV_OPA_COVER : LV_OPA_TRANSP, LV_PART_INDICATOR);
}

static void show_checks(page_t *p)
{
    int done = 0;
    for (int i = 0; i < p->nchecks; i++) done += lv_obj_has_state(p->checks[i], LV_STATE_CHECKED);
    char s[16];
    snprintf(s, sizeof(s), "%d/%d", done, p->nchecks);
    lv_label_set_text(p->num, s);
    lv_arc_set_value(p->arc, permille(done, p->nchecks));
    lv_obj_set_style_arc_opa(p->arc, done ? LV_OPA_COVER : LV_OPA_TRANSP, LV_PART_INDICATOR);
}

static void counter_cb(lv_event_t *e)
{
    page_t *p = lv_event_get_user_data(e);
    int dir = (int)(intptr_t)lv_obj_get_user_data(lv_event_get_target_obj(e));
    *activity = esp_timer_get_time();
    p->n = p->n + dir * p->step < 0 ? 0 : p->n + dir * p->step;  // shown now; the Worker keeps the real count
    show_counter(p);
    queue_act(p->id, p->hero, dir > 0 ? "inc" : "dec");
}

static void check_cb(lv_event_t *e)
{
    page_t *p = lv_event_get_user_data(e);
    lv_obj_t *box = lv_event_get_target_obj(e);
    *activity = esp_timer_get_time();
    show_checks(p);
    for (int i = 0; i < p->nchecks; i++) if (p->checks[i] == box) queue_act(p->id, p->check_block[i], "toggle");
}

static lv_obj_t *side_button(lv_obj_t *parent, page_t *p, int cx, int dir, uint32_t color)
{
    lv_obj_t *b = lv_button_create(parent);
    lv_obj_set_size(b, 72, 72);
    lv_obj_set_pos(b, cx - 36, 228 - 36);
    lv_obj_set_style_radius(b, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_bg_color(b, lv_color_hex(color), 0);
    lv_obj_set_style_bg_opa(b, LV_OPA_20, 0);
    lv_obj_set_style_bg_opa(b, LV_OPA_50, LV_STATE_PRESSED);
    lv_obj_set_style_border_color(b, lv_color_hex(color), 0);
    lv_obj_set_style_border_opa(b, LV_OPA_50, 0);
    lv_obj_set_style_border_width(b, 2, 0);
    lv_obj_set_style_shadow_width(b, 0, 0);
    lv_obj_set_user_data(b, (void *)(intptr_t)dir);
    lv_obj_add_event_cb(b, counter_cb, LV_EVENT_CLICKED, p);
    lv_obj_t *l = lv_label_create(b);
    lv_label_set_text(l, dir > 0 ? LV_SYMBOL_PLUS : LV_SYMBOL_MINUS);
    lv_obj_set_style_text_font(l, &lv_font_montserrat_28, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(TEXT), 0);
    lv_obj_center(l);
    return b;
}

static int hero_of(cJSON *blocks)
{
    int i = 0;
    cJSON *b;
    cJSON_ArrayForEach(b, blocks) {
        const char *t = cJSON_GetStringValue(cJSON_GetObjectItem(b, "type"));
        if (t && (!strcmp(t, "counter") || !strcmp(t, "check") || !strcmp(t, "live"))) return i;
        i++;
    }
    return -1;
}

static const char *str(cJSON *o, const char *k) { const char *s = cJSON_GetStringValue(cJSON_GetObjectItem(o, k)); return s ? s : ""; }
static int num(cJSON *o, const char *k, int dflt) { cJSON *v = cJSON_GetObjectItem(o, k); return cJSON_IsNumber(v) ? v->valueint : dflt; }

static void build_page(page_t *p, cJSON *w)
{
    lv_obj_t *t = p->tile;
    cJSON *blocks = cJSON_GetObjectItem(w, "blocks"), *values = cJSON_GetObjectItem(w, "values");
    uint32_t color = color_of(str(w, "color"));
    const char *icon = str(w, "icon"), *title = str(w, "title");
    strlcpy(p->id, str(w, "id"), sizeof(p->id));
    p->hero = hero_of(blocks);
    cJSON *hero = p->hero >= 0 ? cJSON_GetArrayItem(blocks, p->hero) : NULL;
    strlcpy(p->type, hero ? str(hero, "type") : "", sizeof(p->type));
    p->arc = ring(t, color, 0);
    char s[96];

    if (!strcmp(p->type, "counter")) {
        const char *label = str(hero, "label"), *unit = str(hero, "unit");
        p->n = num(values, label, 0);
        p->goal = num(hero, "goal", 0);
        p->step = num(hero, "step", 1);
        shape(t, icon, 40, 110);
        p->num = text(t, "", &font_big, TEXT, 160, 300);
        if (p->goal) snprintf(s, sizeof(s), "of %d%s%s", p->goal, *unit ? " " : "", unit);
        else snprintf(s, sizeof(s), "%s%s%s", label, *unit ? " " : "", unit);
        text(t, s, &lv_font_montserrat_20, MUTED, 300, 300);
        text(t, title, &lv_font_montserrat_16, MUTED, 364, 260);
        side_button(t, p, 96, -1, color);
        side_button(t, p, 370, +1, color);
        show_counter(p);
    } else if (!strcmp(p->type, "check")) {
        shape(t, icon, 36, 90);
        p->num = text(t, "", &font_big, TEXT, 120, 320);
        p->nchecks = 0;
        int i = 0;
        cJSON *b;
        cJSON_ArrayForEach(b, blocks) {
            if (!strcmp(str(b, "type"), "check") && p->nchecks < MAX_CHECKS) {
                lv_obj_t *box = lv_checkbox_create(t);
                lv_checkbox_set_text(box, str(b, "label"));
                lv_obj_set_style_text_font(box, &lv_font_montserrat_20, 0);
                lv_obj_set_style_text_color(box, lv_color_hex(TEXT), 0);
                lv_obj_set_style_bg_color(box, lv_color_hex(color), LV_PART_INDICATOR | LV_STATE_CHECKED);
                lv_obj_set_style_border_color(box, lv_color_hex(color), LV_PART_INDICATOR);
                lv_obj_set_width(box, 280);
                lv_obj_align(box, LV_ALIGN_TOP_MID, 0, 262 + p->nchecks * 40);
                if (cJSON_IsTrue(cJSON_GetObjectItem(values, str(b, "label")))) lv_obj_add_state(box, LV_STATE_CHECKED);
                lv_obj_add_event_cb(box, check_cb, LV_EVENT_VALUE_CHANGED, p);
                p->check_block[p->nchecks] = i;
                p->checks[p->nchecks++] = box;
            }
            i++;
        }
        show_checks(p);
    } else if (!strcmp(p->type, "live")) {
        cJSON *live = cJSON_GetObjectItem(cJSON_GetObjectItem(w, "live"), (snprintf(s, sizeof(s), "%d", p->hero), s));
        shape(t, icon, 34, 140);
        text(t, live ? str(live, "text") : "Checking...", &lv_font_montserrat_28, TEXT, 190, 330);
        lv_obj_t *pill = text(t, str(hero, "label"), &lv_font_montserrat_16, MUTED, 340, LV_SIZE_CONTENT);
        lv_obj_set_style_pad_hor(pill, 18, 0);
        lv_obj_set_style_pad_ver(pill, 8, 0);
        lv_obj_set_style_radius(pill, 18, 0);
        lv_obj_set_style_bg_color(pill, lv_color_hex(0x17131C), 0);
        lv_obj_set_style_bg_opa(pill, LV_OPA_COVER, 0);
        lv_obj_set_style_border_color(pill, lv_color_hex(color), 0);
        lv_obj_set_style_border_width(pill, 1, 0);
    } else {
        shape(t, icon, 60, 170);
        text(t, title, &lv_font_montserrat_28, TEXT, 250, 320);
        cJSON *b;
        cJSON_ArrayForEach(b, blocks) if (!strcmp(str(b, "type"), "text")) { text(t, str(b, "text"), &lv_font_montserrat_20, MUTED, 300, 300); break; }
    }
}

// Up to two pinned widgets: a short readout above Morpheus, and the first one's ring around the face.
static void build_pins(cJSON *list)
{
    char s[64];
    int ringed = 0, shown = 0;
    cJSON *w;
    cJSON_ArrayForEach(w, list) {
        if (!cJSON_IsTrue(cJSON_GetObjectItem(w, "pin"))) continue;
        cJSON *blocks = cJSON_GetObjectItem(w, "blocks"), *values = cJSON_GetObjectItem(w, "values");
        int h = hero_of(blocks), n = 0, of = 0;
        cJSON *hero = h >= 0 ? cJSON_GetArrayItem(blocks, h) : NULL;
        const char *type = hero ? str(hero, "type") : "";
        if (!strcmp(type, "counter")) {
            n = num(values, str(hero, "label"), 0);
            of = num(hero, "goal", 0);
        } else if (!strcmp(type, "check")) {
            cJSON *b;
            cJSON_ArrayForEach(b, blocks) if (!strcmp(str(b, "type"), "check")) {
                of++;
                n += cJSON_IsTrue(cJSON_GetObjectItem(values, str(b, "label")));
            }
        }
        if (of) snprintf(s, sizeof(s), "%s %d/%d", str(w, "title"), n, of);
        else snprintf(s, sizeof(s), "%s %d", str(w, "title"), n);
        if (shown < 2) {
            char clean[64];
            plain(clean, s, sizeof(clean));
            lv_label_set_text(pins[shown++], clean);
        }
        if (!ringed && of) {
            ringed = 1;
            lv_obj_set_style_arc_color(home_ring, lv_color_hex(color_of(str(w, "color"))), LV_PART_INDICATOR);
            lv_arc_set_value(home_ring, permille(n, of));
        }
    }
    for (int i = shown; i < 2; i++) lv_label_set_text(pins[i], "");
    lv_obj_set_style_arc_opa(home_ring, ringed ? LV_OPA_COVER : LV_OPA_TRANSP, LV_PART_INDICATOR);
    lv_obj_set_style_arc_opa(home_ring, ringed ? LV_OPA_COVER : LV_OPA_TRANSP, LV_PART_MAIN);
}

static int page_index(const char *id)
{
    for (int i = 0; i < npages; i++) if (!strcmp(pages[i].id, id)) return i;
    return -1;
}

static void rebuild(cJSON *list)
{
    display_lock(0);
    lv_obj_t *now = lv_tileview_get_tile_active(tv);
    char keep[16] = "";
    for (int i = 0; i < npages; i++) if (pages[i].tile == now) strlcpy(keep, pages[i].id, sizeof(keep));
    for (int i = 0; i < npages; i++) lv_obj_delete(pages[i].tile);
    npages = 0;
    cJSON *w;
    cJSON_ArrayForEach(w, list) {
        if (npages >= MAX_W) break;
        page_t *p = &pages[npages];
        memset(p, 0, sizeof(*p));
        p->tile = lv_tileview_add_tile(tv, npages + 1, 0, LV_DIR_HOR);
        lv_obj_add_event_cb(p->tile, talk_cb, LV_EVENT_ALL, NULL);
        build_page(p, w);
        npages++;
    }
    build_pins(list);
    const char *go = pending_show[0] ? pending_show : keep;
    int i = page_index(go);
    lv_tileview_set_tile_by_index(tv, i >= 0 ? i + 1 : 0, 0, pending_show[0] && i >= 0 ? LV_ANIM_ON : LV_ANIM_OFF);
    if (i >= 0) pending_show[0] = 0;
    display_unlock();
}

static void tile_changed_cb(lv_event_t *e)
{
    lv_obj_t *now = lv_tileview_get_tile_active(tv);
    *activity = esp_timer_get_time();
    for (int i = 0; i < npages; i++)  // a live answer is checked when its page is opened (the Worker caches it)
        if (pages[i].tile == now && !strcmp(pages[i].type, "live")) queue_act(pages[i].id, pages[i].hero, "refresh");
}

static void widgets_task(void *arg)
{
    for (;;) {
        act_t a;
        bool got = xQueueReceive(acts, &a, pdMS_TO_TICKS(5 * 60 * 1000));
        if (!token[0] || !url[0]) continue;
        if (got && a.op[0]) {
            char path[48], body[64];
            snprintf(path, sizeof(path), "/api/widgets/%s", a.id);
            snprintf(body, sizeof(body), "{\"block\":%d,\"op\":\"%s\"}", a.block, a.op);
            int st = api(path, body);
            if (st != 200) ESP_LOGW(TAG, "tap %s: %d", a.op, st);
        }
        if (uxQueueMessagesWaiting(acts)) continue;  // more taps coming: show them first, fetch after
        int st = api("/api/widgets", NULL);
        if (st != 200) {
            ESP_LOGW(TAG, "list: %d", st);
            continue;
        }
        if (!strcmp(buf, last) && !pending_show[0]) continue;  // nothing changed: no redraw
        cJSON *list = cJSON_Parse(buf);
        if (cJSON_IsArray(list)) {
            strlcpy(last, buf, BUF);
            rebuild(list);
        }
        cJSON_Delete(list);
    }
}

// ---- called from main.c --------------------------------------------------------
void widgets_init(lv_obj_t *tileview, lv_obj_t *home_tile, const char *u, const char *tok,
                  lv_event_cb_t cb, volatile int64_t *last_activity_us)
{
    tv = tileview;
    home = home_tile;
    url = u;
    token = tok;
    talk_cb = cb;
    activity = last_activity_us;
    for (int i = 0; i < N_ICONS; i++) {
        icons[i] = (lv_image_dsc_t){
            .header = {.magic = LV_IMAGE_HEADER_MAGIC, .cf = LV_COLOR_FORMAT_RAW_ALPHA, .w = 140, .h = 140},
            .data_size = icon_data[i][1] - icon_data[i][0],
            .data = icon_data[i][0],
        };
    }
    buf = heap_caps_malloc(BUF, MALLOC_CAP_SPIRAM);
    last = heap_caps_calloc(1, BUF, MALLOC_CAP_SPIRAM);
    acts = xQueueCreate(16, sizeof(act_t));
    assert(buf && last && acts);
    // Caller holds the display lock.
    home_ring = ring(home, 0xFF4FA3, 0);
    lv_obj_set_style_arc_opa(home_ring, LV_OPA_TRANSP, LV_PART_MAIN);
    pins[0] = text(home, "", &lv_font_montserrat_16, MUTED, 52, 280);   // above Morpheus
    pins[1] = text(home, "", &lv_font_montserrat_16, MUTED, 404, 280);  // below the caption
    lv_obj_add_event_cb(tv, tile_changed_cb, LV_EVENT_VALUE_CHANGED, NULL);
    widgets_refresh();  // waits in the queue until widgets_start
}

// Once Wi-Fi has joined. Started with the screen, it asked for the widgets before networking existed, which crashed
// every linked device at start-up, over and over.
void widgets_start(void) { xTaskCreatePinnedToCoreWithCaps(widgets_task, "widgets", 8192, NULL, 3, NULL, 0, MALLOC_CAP_SPIRAM); }

void widgets_refresh(void) { queue_act("", 0, ""); }

void widgets_showing(char *id, int cap)
{
    display_lock(0);
    lv_obj_t *now = lv_tileview_get_tile_active(tv);
    id[0] = 0;
    for (int i = 0; i < npages; i++) if (pages[i].tile == now) strlcpy(id, pages[i].id, cap);
    display_unlock();
}

void widgets_show(const char *id)
{
    display_lock(0);
    int i = page_index(id);
    if (i >= 0) lv_tileview_set_tile_by_index(tv, i + 1, 0, LV_ANIM_ON);
    else strlcpy(pending_show, id, sizeof(pending_show));  // a widget Morpheus just made: shown once it arrives
    display_unlock();
    if (i < 0) widgets_refresh();
}

void widgets_go_home(void)
{
    display_lock(0);
    lv_tileview_set_tile_by_index(tv, 0, 0, LV_ANIM_ON);
    display_unlock();
}
