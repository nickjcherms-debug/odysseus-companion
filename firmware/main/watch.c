// See watch.h. The clock chip is a PCF85063 (I2C 0x51) and the motion chip a QMI8658 (0x6B or 0x6A), both on the
// board's shared I2C bus; the accelerometer settings follow xiaozhi-esp32's QMI8658 code (MIT).
#include "watch.h"
#include "gesture.h"
#include "wifi_pick.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/time.h>
#include <time.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/idf_additions.h"
#include "driver/i2c_master.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_netif_sntp.h"
#include "esp_timer.h"
#include "nvs.h"
#include "bsp/esp-bsp.h"
#include "display.h"
#include "steps.h"

static const char *TAG = "watch";
#define RATE 16000
#define MAX_TIMERS 4
#define MAX_ALARMS 6
enum { FACE_MORPHEUS, FACE_DIGITAL, FACE_ANALOG, FACE_ROBOT };  // saved as numbers: new ones go at the end
enum { AOD_CHARGING, AOD_ALWAYS, AOD_NEVER };
static const char *FACES[] = {"morpheus", "digital", "analog", "robot"}, *AODS[] = {"charging", "always", "never"};

typedef struct { int64_t due_us; char label[28]; } timer_t_;
typedef struct { uint8_t used, h, m, daily; } alarm_t_;

static esp_codec_dev_handle_t speaker;
static i2c_master_dev_handle_t rtc, imu;
static portMUX_TYPE lock = portMUX_INITIALIZER_UNLOCKED;
static timer_t_ timers[MAX_TIMERS];
static alarm_t_ alarms[MAX_ALARMS];
static int32_t utc_offset, face = FACE_MORPHEUS, aod = AOD_CHARGING;
static int64_t snooze_epoch, ring_since_us, sw_start_us, sw_total_us;
static bool sw_running, clock_shown;
static volatile bool ringing;
static gesture_t gest;
static void (*volatile on_gesture)(int);
static volatile bool learn_up;
static volatile bool carried;  // carry mode is reading the motion chip
static char ring_text[48];
static int last_alarm_minute = -1;
static steps_t steps;
static int steps_yday = -1;

static lv_obj_t *small_time, *clock_layer, *big_time, *date_label, *steps_label, *dial, *hands[3];
static lv_obj_t *sw_label, *sw_go, *list_label, *ring_layer, *ring_label, *snooze_btn;
static lv_point_precise_t hand_pts[3][2];

// ---- settings kept across restarts -----------------------------------------------------
static void save(const char *key, const void *data, size_t n)
{
    nvs_handle_t h;
    if (nvs_open("watch", NVS_READWRITE, &h) != ESP_OK) return;
    nvs_set_blob(h, key, data, n);
    nvs_commit(h);
    nvs_close(h);
}

static void load(const char *key, void *data, size_t n)
{
    nvs_handle_t h;
    if (nvs_open("watch", NVS_READONLY, &h) != ESP_OK) return;
    nvs_get_blob(h, key, data, &n);
    nvs_close(h);
}

// ---- time --------------------------------------------------------------------------
static bool clock_valid(void) { return time(NULL) > 1767225600; }  // after 2026 began

static bool local_now(struct tm *out)
{
    time_t t = time(NULL) + utc_offset;
    gmtime_r(&t, out);
    return clock_valid();
}

static int bcd(uint8_t v) { return (v >> 4) * 10 + (v & 0x0f); }
static uint8_t to_bcd(int v) { return (uint8_t)(((v / 10) << 4) | (v % 10)); }

static void rtc_save(struct timeval *tv)  // after an internet time sync; the chip keeps UTC
{
    if (!rtc) return;
    struct tm u;
    gmtime_r(&tv->tv_sec, &u);
    uint8_t b[8] = {0x04, to_bcd(u.tm_sec), to_bcd(u.tm_min), to_bcd(u.tm_hour), to_bcd(u.tm_mday), (uint8_t)u.tm_wday,
                    to_bcd(u.tm_mon + 1), to_bcd(u.tm_year % 100)};
    i2c_master_transmit(rtc, b, sizeof(b), 100);
    ESP_LOGI(TAG, "time synced and saved to the clock chip");
}

static void rtc_load(void)  // at start, before there's internet
{
    uint8_t reg = 0x04, b[7];
    if (!rtc || clock_valid() || i2c_master_transmit_receive(rtc, &reg, 1, b, 7, 100) != ESP_OK || (b[0] & 0x80)) return;
    struct tm u = {.tm_sec = bcd(b[0] & 0x7f), .tm_min = bcd(b[1] & 0x7f), .tm_hour = bcd(b[2] & 0x3f), .tm_mday = bcd(b[3] & 0x3f),
                   .tm_mon = bcd(b[5] & 0x1f) - 1, .tm_year = bcd(b[6]) + 100};
    struct timeval tv = {.tv_sec = mktime(&u)};  // TZ is never set on the device, so this reads it as UTC
    if (tv.tv_sec > 1767225600) settimeofday(&tv, NULL);  // the chip lost power (stopped bit) or was never set otherwise
}

static void sntp_synced(struct timeval *tv) { rtc_save(tv); }

static i2c_master_dev_handle_t add(uint8_t addr)
{
    i2c_master_dev_handle_t d = NULL;
    if (i2c_master_probe(bsp_i2c_get_handle(), addr, 50) != ESP_OK) return NULL;
    i2c_device_config_t c = {.dev_addr_length = I2C_ADDR_BIT_LEN_7, .device_address = addr, .scl_speed_hz = 400000};
    return i2c_master_bus_add_device(bsp_i2c_get_handle(), &c, &d) == ESP_OK ? d : NULL;
}

// ---- screen ------------------------------------------------------------------------
static void say_time(char *out, size_t n, const struct tm *t)
{
    snprintf(out, n, "%d:%02d %s", t->tm_hour % 12 ? t->tm_hour % 12 : 12, t->tm_min, t->tm_hour < 12 ? "AM" : "PM");
}

static void stop_ring(bool snooze)
{
    if (!ringing) return;
    ringing = false;
    if (snooze) snooze_epoch = time(NULL) + 9 * 60;
    display_lock(0);
    lv_obj_add_flag(ring_layer, LV_OBJ_FLAG_HIDDEN);
    display_unlock();
}

static void ring_btn_cb(lv_event_t *e) { stop_ring(lv_event_get_user_data(e) != NULL); }

static void start_ring(const char *text, bool can_snooze)
{
    strlcpy(ring_text, text, sizeof(ring_text));
    ring_since_us = esp_timer_get_time();
    ringing = true;
    display_lock(0);
    lv_label_set_text(ring_label, ring_text);
    if (can_snooze) lv_obj_remove_flag(snooze_btn, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(snooze_btn, LV_OBJ_FLAG_HIDDEN);
    lv_obj_remove_flag(ring_layer, LV_OBJ_FLAG_HIDDEN);
    display_unlock();
}

static void wifi_btn_cb(lv_event_t *e) { wifi_pick_open(); }

static void sw_cb(lv_event_t *e)
{
    int64_t now = esp_timer_get_time();
    if (lv_event_get_user_data(e)) {  // Reset
        sw_running = false;
        sw_total_us = 0;
    } else if (sw_running) {
        sw_running = false;
        sw_total_us += now - sw_start_us;
    } else {
        sw_running = true;
        sw_start_us = now;
    }
    lv_label_set_text(lv_obj_get_child(sw_go, 0), sw_running ? "Pause" : "Start");
}

static lv_obj_t *button(lv_obj_t *parent, const char *text, lv_event_cb_t cb, void *data, int x, int y)
{
    lv_obj_t *b = lv_button_create(parent);
    lv_obj_set_size(b, 150, 64);
    lv_obj_set_style_bg_color(b, lv_color_hex(0xE0609A), 0);
    lv_obj_set_style_radius(b, 32, 0);
    lv_obj_align(b, LV_ALIGN_CENTER, x, y);
    lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, data);
    lv_obj_t *l = lv_label_create(b);
    lv_obj_set_style_text_font(l, &lv_font_montserrat_20, 0);
    lv_label_set_text(l, text);
    lv_obj_center(l);
    return b;
}

static lv_obj_t *text(lv_obj_t *parent, const lv_font_t *font, uint32_t color, int y)
{
    lv_obj_t *l = lv_label_create(parent);
    lv_obj_set_style_text_font(l, font, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    lv_label_set_text(l, "");
    lv_obj_align(l, LV_ALIGN_CENTER, 0, y);
    lv_obj_remove_flag(l, LV_OBJ_FLAG_CLICKABLE);
    return l;
}

void watch_ui(lv_obj_t *tileview, lv_obj_t *home)
{
    small_time = text(home, &lv_font_montserrat_20, 0xF2E6EE, -175);

    // The clock that covers Morpheus's face while it's quiet. Touches pass through to the face underneath.
    clock_layer = lv_obj_create(home);
    lv_obj_remove_style_all(clock_layer);
    lv_obj_set_size(clock_layer, LV_PCT(100), LV_PCT(100));
    lv_obj_set_style_bg_color(clock_layer, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(clock_layer, LV_OPA_COVER, 0);
    lv_obj_remove_flag(clock_layer, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_flag(clock_layer, LV_OBJ_FLAG_HIDDEN | LV_OBJ_FLAG_EVENT_BUBBLE);
    dial = lv_obj_create(clock_layer);
    lv_obj_remove_style_all(dial);
    lv_obj_set_size(dial, 466, 466);
    lv_obj_center(dial);
    lv_obj_remove_flag(dial, LV_OBJ_FLAG_CLICKABLE);
    static lv_point_precise_t ticks[12][2];
    for (int i = 0; i < 12; i++) {
        float a = i * (float)M_PI / 6;
        int r1 = i % 3 ? 205 : 185;
        ticks[i][0] = (lv_point_precise_t){233 + r1 * sinf(a), 233 - r1 * cosf(a)};
        ticks[i][1] = (lv_point_precise_t){233 + 222 * sinf(a), 233 - 222 * cosf(a)};
        lv_obj_t *t = lv_line_create(dial);
        lv_line_set_points(t, ticks[i], 2);
        lv_obj_set_style_line_width(t, i % 3 ? 4 : 8, 0);
        lv_obj_set_style_line_color(t, lv_color_hex(0xB9AFC0), 0);
        lv_obj_set_style_line_rounded(t, true, 0);
    }
    const int widths[3] = {12, 8, 3};
    const uint32_t colors[3] = {0xF2E6EE, 0xF2E6EE, 0xE0609A};
    for (int i = 0; i < 3; i++) {
        hands[i] = lv_line_create(dial);
        lv_obj_set_style_line_width(hands[i], widths[i], 0);
        lv_obj_set_style_line_color(hands[i], lv_color_hex(colors[i]), 0);
        lv_obj_set_style_line_rounded(hands[i], true, 0);
    }
    big_time = text(clock_layer, &lv_font_montserrat_48, 0xF2E6EE, -20);
    date_label = text(clock_layer, &lv_font_montserrat_20, 0xB9AFC0, 40);
    steps_label = text(clock_layer, &lv_font_montserrat_20, 0xE0609A, 80);

    // Swipe up from Morpheus: stopwatch, timers and alarms.
    lv_obj_t *tools = lv_tileview_add_tile(tileview, 0, 1, LV_DIR_TOP | LV_DIR_RIGHT);  // right: the Table
    lv_obj_set_style_bg_color(tools, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(tools, LV_OPA_COVER, 0);
    lv_tileview_set_tile(tileview, home, LV_ANIM_OFF);
    lv_obj_t *title = text(tools, &lv_font_montserrat_20, 0xB9AFC0, -150);
    lv_label_set_text(title, "Stopwatch");
    sw_label = text(tools, &lv_font_montserrat_48, 0xF2E6EE, -95);
    lv_label_set_text(sw_label, "0:00.0");
    sw_go = button(tools, "Start", sw_cb, NULL, -80, -20);
    button(tools, "Reset", sw_cb, (void *)1, 80, -20);
    list_label = text(tools, &lv_font_montserrat_20, 0xF2E6EE, 85);
    lv_obj_set_size(button(tools, LV_SYMBOL_WIFI " Wi-Fi", wifi_btn_cb, NULL, 0, 165), 130, 52);  // choose a network here

    ring_layer = lv_obj_create(lv_layer_top());
    lv_obj_remove_style_all(ring_layer);
    lv_obj_set_size(ring_layer, LV_PCT(100), LV_PCT(100));
    lv_obj_set_style_bg_color(ring_layer, lv_color_hex(0x1A0712), 0);
    lv_obj_set_style_bg_opa(ring_layer, LV_OPA_COVER, 0);
    lv_obj_add_flag(ring_layer, LV_OBJ_FLAG_HIDDEN);
    ring_label = text(ring_layer, &lv_font_montserrat_28, 0xF2E6EE, -60);
    button(ring_layer, "Stop", ring_btn_cb, NULL, 0, 40);
    snooze_btn = button(ring_layer, "Snooze", ring_btn_cb, (void *)1, 0, 120);
}

static void set_hand(int i, float turns, int len)
{
    float a = turns * 2 * (float)M_PI;
    hand_pts[i][0] = (lv_point_precise_t){233 - 20 * sinf(a), 233 + 20 * cosf(a)};
    hand_pts[i][1] = (lv_point_precise_t){233 + len * sinf(a), 233 - len * cosf(a)};
    lv_line_set_points(hands[i], hand_pts[i], 2);
}

static void draw(bool show_clock)
{
    struct tm t;
    bool valid = local_now(&t);
    char buf[160];
    display_lock(0);
    if (valid) say_time(buf, sizeof(buf), &t); else buf[0] = 0;
    lv_label_set_text(small_time, face == FACE_MORPHEUS || face == FACE_ROBOT ? buf : "");
    if (show_clock != clock_shown) {
        clock_shown = show_clock;
        if (show_clock) lv_obj_remove_flag(clock_layer, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(clock_layer, LV_OBJ_FLAG_HIDDEN);
    }
    if (show_clock) {
        bool analog = face == FACE_ANALOG && valid;
        if (analog) lv_obj_remove_flag(dial, LV_OBJ_FLAG_HIDDEN); else lv_obj_add_flag(dial, LV_OBJ_FLAG_HIDDEN);
        if (analog) {
            set_hand(0, ((t.tm_hour % 12) + t.tm_min / 60.0f) / 12, 120);
            set_hand(1, (t.tm_min + t.tm_sec / 60.0f) / 60, 175);
            set_hand(2, t.tm_sec / 60.0f, 195);
        }
        lv_label_set_text(big_time, analog ? "" : valid ? buf : "--:--");
        static const char *days[] = {"Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"};
        static const char *months[] = {"Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"};
        if (valid) snprintf(buf, sizeof(buf), "%s, %s %d", days[t.tm_wday], months[t.tm_mon], t.tm_mday); else buf[0] = 0;
        lv_label_set_text(date_label, buf);
        lv_obj_align(date_label, LV_ALIGN_CENTER, 0, analog ? 90 : 40);
        snprintf(buf, sizeof(buf), "%lu steps", (unsigned long)steps.total);
        lv_label_set_text(steps_label, buf);
        lv_obj_align(steps_label, LV_ALIGN_CENTER, 0, analog ? 125 : 80);
    }

    // The stopwatch and the list of timers and alarms.
    int64_t now = esp_timer_get_time(), sw = sw_total_us + (sw_running ? now - sw_start_us : 0);
    snprintf(buf, sizeof(buf), "%d:%02d.%d", (int)(sw / 60000000), (int)(sw / 1000000 % 60), (int)(sw / 100000 % 10));
    lv_label_set_text(sw_label, buf);
    size_t used = 0;
    buf[0] = 0;
    for (int i = 0; i < MAX_TIMERS; i++) {
        if (!timers[i].due_us) continue;
        int left = (int)((timers[i].due_us - now) / 1000000);
        used += snprintf(buf + used, sizeof(buf) - used, "%s %d:%02d left\n", timers[i].label[0] ? timers[i].label : "Timer",
                         left / 60, left % 60);
    }
    for (int i = 0; i < MAX_ALARMS && used < sizeof(buf); i++) {
        if (!alarms[i].used) continue;
        struct tm a = {.tm_hour = alarms[i].h, .tm_min = alarms[i].m};
        char at[12];
        say_time(at, sizeof(at), &a);
        used += snprintf(buf + used, sizeof(buf) - used, "Alarm %s%s\n", at, alarms[i].daily ? " daily" : "");
    }
    lv_label_set_text(list_label, used ? buf : "Say \"set a timer\"\nor \"set an alarm\"");
    display_unlock();
}

int watch_screen(int64_t idle_us, int want, bool plugged)
{
    bool aod_ok = aod == AOD_ALWAYS || (aod == AOD_CHARGING && plugged);
    // Morpheus is the home screen. A clock face replaces it only when the owner picks one, or in the dim always-on mode.
    bool show_clock = !talking_back && (face == FACE_DIGITAL || face == FACE_ANALOG) && idle_us > 20LL * 1000000;
    if (want == 0 && aod_ok) {
        want = 3;  // the always-on clock: nearly all-black pixels cost an AMOLED very little
        show_clock = !talking_back;
    }
    if (want == 0) show_clock = false;
    static int64_t last_draw;
    int64_t now = esp_timer_get_time();
    if (show_clock != clock_shown || now - last_draw > (show_clock ? 1000000 : 10000000)) {
        last_draw = now;
        draw(show_clock);
    }
    return want;
}

// ---- timers, alarms and ringing ------------------------------------------------------------
static void add_timer(int seconds, const char *label)
{
    taskENTER_CRITICAL(&lock);
    int slot = 0;
    for (int i = 0; i < MAX_TIMERS; i++) {
        if (!timers[i].due_us) { slot = i; break; }
        if (timers[i].due_us < timers[slot].due_us) slot = i;  // all in use: the soonest makes room
    }
    timers[slot].due_us = esp_timer_get_time() + seconds * 1000000LL;
    strlcpy(timers[slot].label, label ? label : "", sizeof(timers[slot].label));
    taskEXIT_CRITICAL(&lock);
}

static void add_alarm(int h, int m, bool daily)
{
    for (int i = 0; i < MAX_ALARMS; i++) {
        if (alarms[i].used && alarms[i].h == h && alarms[i].m == m) {
            alarms[i].daily = daily;
            save("alarms", alarms, sizeof(alarms));
            return;
        }
    }
    for (int i = 0; i < MAX_ALARMS; i++) {
        if (!alarms[i].used) {
            alarms[i] = (alarm_t_){1, (uint8_t)h, (uint8_t)m, daily};
            save("alarms", alarms, sizeof(alarms));
            return;
        }
    }
}

static void check_due(void)
{
    int64_t now = esp_timer_get_time();
    for (int i = 0; i < MAX_TIMERS; i++) {
        if (timers[i].due_us && now >= timers[i].due_us) {
            char t[48];
            snprintf(t, sizeof(t), "%s\nis done", timers[i].label[0] ? timers[i].label : "Your timer");
            timers[i].due_us = 0;
            start_ring(t, false);
        }
    }
    struct tm t;
    if (!local_now(&t)) return;
    if (snooze_epoch && time(NULL) >= snooze_epoch) {
        snooze_epoch = 0;
        start_ring(ring_text, true);
    }
    int minute = t.tm_hour * 60 + t.tm_min;
    if (minute == last_alarm_minute) return;
    last_alarm_minute = minute;
    for (int i = 0; i < MAX_ALARMS; i++) {
        if (!alarms[i].used || alarms[i].h != t.tm_hour || alarms[i].m != t.tm_min) continue;
        char at[12], msg[40];
        say_time(at, sizeof(at), &t);
        snprintf(msg, sizeof(msg), "Alarm\n%s", at);
        if (!alarms[i].daily) {
            alarms[i].used = 0;
            save("alarms", alarms, sizeof(alarms));
        }
        start_ring(msg, true);
    }
}

static void ring_task(void *arg)
{
    int16_t *tone = heap_caps_malloc(RATE / 4 * 2, MALLOC_CAP_SPIRAM);
    assert(tone);
    for (int i = 0; i < RATE / 4; i++) {
        float f = i < RATE / 8 ? 880 : 1320;
        float fade = i % (RATE / 8) < 160 ? (i % (RATE / 8)) / 160.0f : 1;
        tone[i] = (int16_t)(7000 * fade * sinf(2 * (float)M_PI * f * i / RATE));
    }
    for (int tick = 0;; tick++) {
        if (!ringing && tick % 4 == 0) check_due();
        if (ringing && esp_timer_get_time() - ring_since_us > 2LL * 60 * 1000000) stop_ring(false);  // two minutes is enough
        // Alarms ring even with the volume turned down or off; afterwards it goes back.
        static int quiet = -1;
        if (ringing && quiet < 0 && esp_codec_dev_get_out_vol(speaker, &quiet) == ESP_CODEC_DEV_OK && quiet < 60) esp_codec_dev_set_out_vol(speaker, 60);
        if (!ringing && quiet >= 0) {
            if (quiet < 60) esp_codec_dev_set_out_vol(speaker, quiet);
            quiet = -1;
        }
        if (ringing && !talking_back && !carried) {  // carry mode opens the speaker again first
            esp_codec_dev_write(speaker, tone, RATE / 4 * 2);  // a quarter second of sound, a quarter of quiet
            vTaskDelay(pdMS_TO_TICKS(250));
        } else {
            vTaskDelay(pdMS_TO_TICKS(250));
        }
    }
}

// ---- steps -----------------------------------------------------------------------------
static struct { uint32_t total; int32_t yday; } kept = {0, -1};  // the steps last saved to flash

// Steps and gestures need 50 readings a second, but only while it moves: after 10 still seconds 5 a second will do
// for carry mode, whose chip sleeps between them.
int watch_motion(int ms)
{
    static int32_t t, day_at, save_at, moved_at;
    static int last;
    t += ms;
    uint8_t r = 0x35, b[6];
    if (imu && i2c_master_transmit_receive(imu, &r, 1, b, 6, 50) == ESP_OK) {
        float x = (int16_t)(b[0] | b[1] << 8), y = (int16_t)(b[2] | b[3] << 8), z = (int16_t)(b[4] | b[5] << 8);
        int mg = (int)(sqrtf(x * x + y * y + z * z) * 1000 / 4096);
        if (abs(mg - last) > 60) moved_at = t;
        last = mg;
        steps_feed(&steps, mg, t);
        int ev = gesture_feed(&gest, (int)(x * 1000 / 4096), (int)(y * 1000 / 4096), (int)(z * 1000 / 4096), t);
        if (learn_up) {
            int was = gest.up;
            gesture_learn_up(&gest);
            learn_up = false;
            if (gest.up != was) save("up", &gest.up, sizeof(gest.up));
        }
        if (ev == G_SHAKE && ringing) stop_ring(true);        // shake to snooze
        if (ev == G_FACE_DOWN && ringing) stop_ring(false);   // turn it over to stop it
        if (ev && on_gesture) on_gesture(ev);
    }
    if (t - day_at >= 1000) {  // a new day starts at zero
        day_at = t;
        struct tm now;
        if (local_now(&now) && now.tm_yday != steps_yday) {
            if (steps_yday >= 0) steps.total = 0;
            steps_yday = now.tm_yday;
        }
    }
    if (t - save_at >= 5 * 60 * 1000) {
        save_at = t;
        if (kept.total != steps.total || kept.yday != steps_yday) {
            kept.total = steps.total;
            kept.yday = steps_yday;
            save("steps", &kept, sizeof(kept));
        }
    }
    return imu && t - moved_at < 10000 ? 20 : 200;
}

static void steps_task(void *arg)
{
    // QMI8658: register auto-increment (little-endian), accelerometer +/-8 g at 250 Hz, on.
    const uint8_t setup[][2] = {{0x02, 0x40}, {0x03, 0x25}, {0x08, 0x01}};
    uint8_t reg = 0x00, id = 0;
    if (!imu || i2c_master_transmit_receive(imu, &reg, 1, &id, 1, 50) != ESP_OK || id != 0x05) {
        ESP_LOGW(TAG, "no motion chip: no steps");
        imu = NULL;
        vTaskDelete(NULL);
    }
    for (int i = 0; i < 3; i++) i2c_master_transmit(imu, setup[i], 2, 50);
    load("steps", &kept, sizeof(kept));
    gesture_init(&gest);
    load("up", &gest.up, sizeof(gest.up));  // which way is screen-up, learned from touches
    if (gest.up != 1 && gest.up != -1) gest.up = 1;
    steps.total = kept.total;
    steps_yday = kept.yday;
    for (;;) {
        if (!carried) watch_motion(20);
        vTaskDelay(pdMS_TO_TICKS(20));
    }
}

void watch_carry(bool on)
{
    carried = on;
    if (on) vTaskDelay(pdMS_TO_TICKS(60));  // steps_task finishes the reading it's in
}

void watch_start(esp_codec_dev_handle_t spk)
{
    speaker = spk;
    load("alarms", alarms, sizeof(alarms));
    load("offset", &utc_offset, sizeof(utc_offset));
    load("face", &face, sizeof(face));
    load("aod", &aod, sizeof(aod));
    if (face < 0 || face > FACE_ROBOT) face = FACE_MORPHEUS;
    if (aod < 0 || aod > AOD_NEVER) aod = AOD_CHARGING;
    rtc = add(0x51);
    imu = add(0x6B);
    if (!imu) imu = add(0x6A);
    rtc_load();
    esp_sntp_config_t c = ESP_NETIF_SNTP_DEFAULT_CONFIG("time.google.com");
    c.sync_cb = sntp_synced;
    esp_netif_sntp_init(&c);
    // Both save settings to flash, which a task with its stack in external memory may not do.
    xTaskCreatePinnedToCore(ring_task, "ring", 4096, NULL, 3, NULL, 0);
    xTaskCreatePinnedToCore(steps_task, "steps", 4096, NULL, 3, NULL, 0);
}

static int pick(const char *v, const char **names, int n)
{
    for (int i = 0; v && i < n; i++)
        if (!strcmp(v, names[i])) return i;
    return -1;
}

void watch_apply(const cJSON *d)
{
    if (!cJSON_IsObject(d)) return;
    const cJSON *off = cJSON_GetObjectItem(d, "utc_offset");
    if (cJSON_IsNumber(off) && off->valueint >= -14 * 3600 && off->valueint <= 14 * 3600 && off->valueint != utc_offset) {
        utc_offset = off->valueint;
        save("offset", &utc_offset, sizeof(utc_offset));
    }
    const cJSON *t = cJSON_GetObjectItem(d, "timer");
    const cJSON *secs = cJSON_GetObjectItem(t, "seconds");
    if (cJSON_IsNumber(secs) && secs->valueint >= 1 && secs->valueint <= 86400) add_timer(secs->valueint, cJSON_GetStringValue(cJSON_GetObjectItem(t, "label")));
    const cJSON *a = cJSON_GetObjectItem(d, "alarm");
    const char *at = cJSON_GetStringValue(cJSON_GetObjectItem(a, "at"));
    int h, m;
    if (at && sscanf(at, "%d:%d", &h, &m) == 2 && h >= 0 && h < 24 && m >= 0 && m < 60) add_alarm(h, m, cJSON_IsTrue(cJSON_GetObjectItem(a, "daily")));
    const char *cancel = cJSON_GetStringValue(cJSON_GetObjectItem(d, "cancel"));
    if (cancel && !strcmp(cancel, "timers")) memset(timers, 0, sizeof(timers));
    if (cancel && !strcmp(cancel, "alarms")) {
        memset(alarms, 0, sizeof(alarms));
        snooze_epoch = 0;
        save("alarms", alarms, sizeof(alarms));
    }
    const char *ring = cJSON_GetStringValue(cJSON_GetObjectItem(d, "ring"));
    if (ring) stop_ring(!strcmp(ring, "snooze"));
    const char *f = cJSON_GetStringValue(cJSON_GetObjectItem(d, "face"));
    int nf = f && !strcmp(f, "next") ? (face + 1) % 4 : pick(f, FACES, 4);
    if (nf >= 0) {
        face = nf;
        save("face", &face, sizeof(face));
    }
    const char *al = cJSON_GetStringValue(cJSON_GetObjectItem(d, "aod"));
    int na = al && !strcmp(al, "next") ? (aod + 1) % 3 : pick(al, AODS, 3);
    if (na >= 0) {
        aod = na;
        save("aod", &aod, sizeof(aod));
    }
}

bool watch_ringing(void) { return ringing; }

bool watch_due(void)
{
    int64_t now = esp_timer_get_time();
    bool due = snooze_epoch && time(NULL) >= snooze_epoch;
    taskENTER_CRITICAL(&lock);
    for (int i = 0; i < MAX_TIMERS; i++) due |= timers[i].due_us && now >= timers[i].due_us;
    taskEXIT_CRITICAL(&lock);
    struct tm t;
    if (due || !local_now(&t) || t.tm_hour * 60 + t.tm_min == last_alarm_minute) return due;
    for (int i = 0; i < MAX_ALARMS; i++) due |= alarms[i].used && alarms[i].h == t.tm_hour && alarms[i].m == t.tm_min;
    return due;
}

bool watch_waiting(void)
{
    if (ringing || snooze_epoch) return true;
    for (int i = 0; i < MAX_ALARMS; i++) if (alarms[i].used) return true;
    bool any = false;
    taskENTER_CRITICAL(&lock);
    for (int i = 0; i < MAX_TIMERS; i++) any |= timers[i].due_us != 0;
    taskEXIT_CRITICAL(&lock);
    return any;
}

const char *watch_face_name(void) { return FACES[face]; }
const char *watch_aod_name(void) { return AODS[aod]; }
int watch_face(void) { return face == FACE_ROBOT ? 1 : 0; }
void watch_on_gesture(void (*cb)(int)) { on_gesture = cb; }
void watch_touched(void) { learn_up = true; }

void watch_status(char *out, size_t n)
{
    int timers_on = 0, alarms_on = 0;
    for (int i = 0; i < MAX_TIMERS; i++) timers_on += timers[i].due_us != 0;
    for (int i = 0; i < MAX_ALARMS; i++) alarms_on += alarms[i].used;
    struct tm t;
    char day[16] = "";
    if (local_now(&t)) strftime(day, sizeof(day), "%Y-%m-%d", &t);
    snprintf(out, n, ",\"steps\":%lu,\"steps_day\":\"%s\",\"face\":\"%s\",\"aod\":\"%s\",\"timers\":%d,\"alarms\":%d",
             (unsigned long)steps.total, day, FACES[face], AODS[aod], timers_on, alarms_on);
}
