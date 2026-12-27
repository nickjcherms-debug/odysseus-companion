// Morpheus: say "Hey Morpheus" or hold the screen to talk. Say it again, or tap, to interrupt.
// The Worker (/odie/talk) turns speech into a reply and streams back speech.
// Your words stream to the Worker while you talk; new builds install themselves (see "automatic updates").
// Set-up: Wi-Fi comes from the Morph phone app over Bluetooth (setup.c) or the desktop app over USB; then the
// screen shows a link code that you type into the signed-in desktop or phone app.
// Echo cancelling, the battery chip settings and Bluetooth set-up build on xiaozhi-esp32 (MIT) and ESP-IDF's examples.
// Board: Waveshare ESP32-S3-Touch-AMOLED-1.75C (its BSP drives screen, touch, mics, speaker).

#include <string.h>
#include <math.h>
#include <ctype.h>
#include "freertos/FreeRTOS.h"
#include "freertos/event_groups.h"
#include "freertos/semphr.h"
#include "esp_log.h"
#include "esp_wifi.h"
#include "esp_event.h"
#include "esp_heap_caps.h"
#include "esp_http_client.h"
#include "esp_crt_bundle.h"
#include "esp_https_ota.h"
#include "esp_ota_ops.h"
#include "esp_app_desc.h"
#include "esp_timer.h"
#include "nvs_flash.h"
#include "nvs.h"
#include "cJSON.h"
#include "driver/usb_serial_jtag.h"
#include "driver/usb_serial_jtag_vfs.h"
#include "esp_system.h"
#include <stdio.h>
#include "bsp/esp-bsp.h"
#include "display.h"
#include "esp_codec_dev.h"
#include "lvgl.h"
#include "widgets.h"
#include "settings.h"
#include "net.h"
#include "esp_bt.h"
#include "audio.h"
#include "power.h"
#include "setup.h"
#include "watch.h"
#include "table.h"
#include "wifi_pick.h"
#include "crash.h"
#include "gesture.h"
#include "eaf.h"
#include "esp_pm.h"
#include "src/image/lv_image_decoder_private.h"
#include "freertos/idf_additions.h"
#include "esp_sleep.h"
#include "esp_sntp.h"
#include "esp_netif_sntp.h"
#include "driver/gpio.h"

static const char *TAG = "odie";

#define RATE        16000
#define MAX_REC     (RATE * 2 * 15)   // 15 s of 16-bit mono
#define MIN_REC     (RATE / 2)        // 0.25 s
#define CHUNK       2048

// ---- faces (PNG files embedded by main/CMakeLists.txt) --------------------
#define FACE(n) extern const uint8_t n##_start[] asm("_binary_" #n "_png_start"); \
                extern const uint8_t n##_end[]   asm("_binary_" #n "_png_end");
FACE(neutral) FACE(listening) FACE(thinking) FACE(happy) FACE(confused) FACE(proud)

enum { F_NEUTRAL, F_LISTENING, F_THINKING, F_HAPPY, F_CONFUSED, F_PROUD, F_COUNT };
static const char *face_names[F_COUNT] = {"neutral", "listening", "thinking", "happy", "confused", "proud"};
static lv_image_dsc_t faces[F_COUNT];

static void face_init(int i, const uint8_t *start, const uint8_t *end)
{
    faces[i] = (lv_image_dsc_t){
        .header = {.magic = LV_IMAGE_HEADER_MAGIC, .cf = LV_COLOR_FORMAT_RAW_ALPHA, .w = 280, .h = 280},
        .data_size = end - start,
        .data = start,
    };
}

// Settings saved on the device (NVS), set over USB by the desktop app (see cfg_load).
static SemaphoreHandle_t net_turn;  // net.h
static char cfg_ssid2[33], cfg_pass2[65];  // the network before this one, such as home when this is the phone's hotspot
static char cfg_ssid[33], cfg_pass[65], cfg_url[160], cfg_token[80];

// ---- UI --------------------------------------------------------------------
// Morpheus's face is the first page; widgets Morpheus built are the pages to its right (widgets.c).
static lv_obj_t *tileview, *home_tile, *face_img, *caption;
static volatile bool holding, tapped_stop, plugged = true;
volatile bool talking_back;
static lv_obj_t *battery_label;
static volatile int32_t volume = 75, wake_on = 1, carry_on = 1;  // Settings, kept in flash
static esp_codec_dev_handle_t speaker;
static volatile int bright_max = 100;      // the owner's brightness (Morpheus can change it)
static volatile bool restart_after_reply;
static SemaphoreHandle_t press_sem;

static volatile int64_t last_activity_us;  // touches and new messages keep the screen lit

static volatile int64_t last_use_us;       // touches and talking only: being carried isn't using it
static volatile bool carrying;             // asleep in a pocket or bag (see carry mode)

static volatile int mood = F_NEUTRAL;  // the face showing, for the living looks below
static volatile int screen_level = 100;
static volatile bool face_down;        // turned over: dark, and not listening for its name

static void show(int face, const char *text)
{
    last_activity_us = esp_timer_get_time();
    display_lock(0);
    mood = face;
    lv_image_set_src(face_img, &faces[face]);
    lv_label_set_text(caption, text);
    display_unlock();
}

// ---- living faces, and RIG-Omni's robot eyes ------------------------------------------------
// Morpheus floats gently; a glowing ring while it listens or talks, a spinner while it thinks.
// The robot eyes (Apache 2.0, from RIG-Omni) are 240x240 animations, drawn twice the size.
#define EAF(n) extern const uint8_t n##_eaf_start[] asm("_binary_" #n "_eaf_start"); \
               extern const uint8_t n##_eaf_end[]   asm("_binary_" #n "_eaf_end");
EAF(neutral) EAF(listen) EAF(thinking) EAF(happy) EAF(confused) EAF(confident)
static const uint8_t *robot_start[F_COUNT] = {neutral_eaf_start, listen_eaf_start, thinking_eaf_start, happy_eaf_start, confused_eaf_start, confident_eaf_start};
static const uint8_t *robot_end[F_COUNT] = {neutral_eaf_end, listen_eaf_end, thinking_eaf_end, happy_eaf_end, confused_eaf_end, confident_eaf_end};
#define ROBOT 464
static lv_obj_t *robot_img, *glow, *spin;
static lv_image_dsc_t robot_dsc;

static void float_cb(void *obj, int32_t v) { lv_obj_set_style_translate_y(obj, v, 0); }

static void looks_cb(lv_timer_t *t)  // about 12 times a second, in the LVGL task
{
    static int shown_mood = -1;
    static uint32_t frame;
    bool on = screen_level > 0 && lv_tileview_get_tile_active(tileview) == home_tile;
    bool robot = watch_face() && robot_dsc.data;
    if (robot == lv_obj_has_flag(robot_img, LV_OBJ_FLAG_HIDDEN)) {
        if (robot) { lv_obj_remove_flag(robot_img, LV_OBJ_FLAG_HIDDEN); lv_obj_add_flag(face_img, LV_OBJ_FLAG_HIDDEN); }
        else { lv_obj_add_flag(robot_img, LV_OBJ_FLAG_HIDDEN); lv_obj_remove_flag(face_img, LV_OBJ_FLAG_HIDDEN); }
    }
    int m = mood;
    if (m != shown_mood) { shown_mood = m; frame = 0; }
    eaf_t e;
    if (robot && on && eaf_open(&e, robot_start[m], robot_end[m] - robot_start[m])) {
        if (eaf_draw(&e, frame % e.frames, (uint16_t *)robot_dsc.data, ROBOT)) lv_obj_invalidate(robot_img);
        frame++;
    }
    // The ring: slow while listening, quick while talking. Not with the robot eyes, which move on their own.
    bool ring = on && !robot && (m == F_LISTENING || talking_back);
    if (ring) {
        float s = 0.5f + 0.5f * sinf(esp_timer_get_time() / 1e6f * (talking_back ? 9.0f : 4.0f));
        lv_obj_set_style_border_opa(glow, (lv_opa_t)(60 + 160 * s), 0);
        lv_obj_remove_flag(glow, LV_OBJ_FLAG_HIDDEN);
    } else lv_obj_add_flag(glow, LV_OBJ_FLAG_HIDDEN);
    if (on && !robot && m == F_THINKING) lv_obj_remove_flag(spin, LV_OBJ_FLAG_HIDDEN);
    else lv_obj_add_flag(spin, LV_OBJ_FLAG_HIDDEN);
}

static void looks_init(void)  // with the display locked, after face_img exists
{
    robot_img = lv_image_create(home_tile);
    lv_obj_center(robot_img);
    lv_obj_add_flag(robot_img, LV_OBJ_FLAG_HIDDEN);
    lv_obj_move_to_index(robot_img, 0);  // behind the caption and the clock
    uint16_t *px = heap_caps_calloc(ROBOT * ROBOT, 2, MALLOC_CAP_SPIRAM);
    if (px) {
        robot_dsc = (lv_image_dsc_t){
            .header = {.magic = LV_IMAGE_HEADER_MAGIC, .cf = LV_COLOR_FORMAT_RGB565, .w = ROBOT, .h = ROBOT, .stride = ROBOT * 2},
            .data_size = ROBOT * ROBOT * 2, .data = (const uint8_t *)px,
        };
        lv_image_set_src(robot_img, &robot_dsc);
    }
    glow = lv_obj_create(home_tile);
    lv_obj_remove_style_all(glow);
    lv_obj_set_size(glow, 310, 310);
    lv_obj_align(glow, LV_ALIGN_CENTER, 0, -50);
    lv_obj_set_style_radius(glow, LV_RADIUS_CIRCLE, 0);
    lv_obj_set_style_border_width(glow, 6, 0);
    lv_obj_set_style_border_color(glow, lv_color_hex(0xFF4FA3), 0);
    lv_obj_remove_flag(glow, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_flag(glow, LV_OBJ_FLAG_HIDDEN | LV_OBJ_FLAG_EVENT_BUBBLE);
    spin = lv_spinner_create(home_tile);
    lv_obj_set_size(spin, 320, 320);
    lv_obj_align(spin, LV_ALIGN_CENTER, 0, -50);
    lv_obj_set_style_arc_color(spin, lv_color_hex(0xFF4FA3), LV_PART_INDICATOR);
    lv_obj_set_style_arc_opa(spin, LV_OPA_TRANSP, LV_PART_MAIN);
    lv_obj_set_style_arc_width(spin, 5, LV_PART_INDICATOR);
    lv_obj_remove_flag(spin, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_add_flag(spin, LV_OBJ_FLAG_HIDDEN | LV_OBJ_FLAG_EVENT_BUBBLE);
    lv_anim_t a;
    lv_anim_init(&a);
    lv_anim_set_var(&a, face_img);
    lv_anim_set_exec_cb(&a, float_cb);
    lv_anim_set_values(&a, -5, 5);
    lv_anim_set_duration(&a, 2200);
    lv_anim_set_reverse_duration(&a, 2200);
    lv_anim_set_repeat_count(&a, LV_ANIM_REPEAT_INFINITE);
    lv_anim_set_path_cb(&a, lv_anim_path_ease_in_out);
    lv_anim_start(&a);
    lv_timer_create(looks_cb, 83, NULL);
}

// Motion (watch.c reads the chip): picked up or turned back over wakes the screen; face down goes dark and stops
// listening for "Hey Morpheus" (and stops Morpheus talking) until it's turned back over.
static void gesture_cb(int ev)
{
    int64_t now = esp_timer_get_time();
    if (ev == G_PICKUP || ev == G_FACE_UP) last_activity_us = now;
    if (ev == G_FACE_UP) face_down = false;
    if (ev == G_FACE_DOWN) {
        face_down = true;
        last_activity_us = now - 10LL * 60 * 1000000;
        if (talking_back) tapped_stop = true;
    }
}

// Hold anywhere to talk. A long press, so a swipe between pages doesn't start listening.
static void touch_cb(lv_event_t *e)
{
    lv_event_code_t code = lv_event_get_code(e);
    if (code == LV_EVENT_PRESSED) {
        last_activity_us = esp_timer_get_time();
        if (talking_back) {  // a tap while Morpheus talks stops it
            tapped_stop = true;
            stop_talking = true;
        }
    } else if (code == LV_EVENT_LONG_PRESSED) {
        last_activity_us = esp_timer_get_time();
        holding = true;
        xSemaphoreGive(press_sem);
    } else if (code == LV_EVENT_RELEASED || code == LV_EVENT_PRESS_LOST) {
        holding = false;
    }
}

// Any touch anywhere (a page, the Wi-Fi keyboard, a menu) counts, not only touches on the pages that listen for it.
static void any_touch_cb(lv_event_t *e)
{
    last_activity_us = last_use_us = esp_timer_get_time();
    watch_touched();
}

static const settings_ops_t settings_ops;  // with talk_task, once everything it uses exists

// Bluetooth set-up needs more internal RAM than is left once everything runs. So it gets a start of its own, like a new
// device's; every other start gives Bluetooth's share to the rest.
static bool setup_asked;

void net_take(void) { xSemaphoreTake(net_turn, portMAX_DELAY); }
void net_give(void) { xSemaphoreGive(net_turn); }

static void ui_init(void)
{
    display_start();
    display_lock(0);
    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_black(), 0);
    lv_indev_set_long_press_time(lv_indev_get_next(NULL), 300);
    lv_indev_add_event_cb(lv_indev_get_next(NULL), any_touch_cb, LV_EVENT_PRESSED, NULL);
    tileview = lv_tileview_create(scr);
    lv_obj_set_style_bg_color(tileview, lv_color_black(), 0);
    lv_obj_set_scrollbar_mode(tileview, LV_SCROLLBAR_MODE_OFF);
    home_tile = lv_tileview_add_tile(tileview, 0, 0, LV_DIR_RIGHT | LV_DIR_BOTTOM);  // swipe up for the stopwatch, timers, alarms
    lv_obj_add_event_cb(home_tile, touch_cb, LV_EVENT_ALL, NULL);

    face_img = lv_image_create(home_tile);
    lv_obj_align(face_img, LV_ALIGN_CENTER, 0, -50);

    caption = lv_label_create(home_tile);
    lv_label_set_text(caption, "Starting up...");
    lv_obj_set_width(caption, 330);  // stays inside the round edge
    lv_label_set_long_mode(caption, LV_LABEL_LONG_WRAP);
    lv_obj_set_style_text_align(caption, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_color(caption, lv_color_hex(0xF4EEF6), 0);
    lv_obj_set_style_text_font(caption, &lv_font_montserrat_20, 0);
    lv_obj_align(caption, LV_ALIGN_CENTER, 0, 130);

    battery_label = lv_label_create(home_tile);
    lv_obj_set_style_text_color(battery_label, lv_color_hex(0xB9AFC0), 0);
    lv_obj_set_style_text_font(battery_label, &lv_font_montserrat_16, 0);
    lv_label_set_text(battery_label, "");
    lv_obj_align(battery_label, LV_ALIGN_TOP_MID, 0, 22);
    settings_init(&settings_ops);  // below the ringing page, which watch_ui makes
    watch_ui(tileview, home_tile);
    looks_init();
    table_ui(tileview, touch_cb, &last_activity_us);
    widgets_init(tileview, home_tile, cfg_url, cfg_token, touch_cb, &last_activity_us);
    lv_refr_now(NULL);
    bsp_display_brightness_set(bright_max);
    display_unlock();
}

// ---- settings saved on the device (NVS), set over USB by the desktop app ----

static void cfg_load(void)
{
    nvs_handle_t h;
    strlcpy(cfg_url, CONFIG_ODIE_URL, sizeof(cfg_url));
    if (nvs_open("odie", NVS_READONLY, &h) != ESP_OK) return;
    size_t n;
    n = sizeof(cfg_ssid);  nvs_get_str(h, "ssid", cfg_ssid, &n);
    n = sizeof(cfg_pass);  nvs_get_str(h, "pass", cfg_pass, &n);
    n = sizeof(cfg_ssid2); nvs_get_str(h, "ssid2", cfg_ssid2, &n);
    n = sizeof(cfg_pass2); nvs_get_str(h, "pass2", cfg_pass2, &n);
    n = sizeof(cfg_url);   nvs_get_str(h, "url", cfg_url, &n);
    n = sizeof(cfg_token); nvs_get_str(h, "token", cfg_token, &n);
    nvs_close(h);
}

static void cfg_set(const char *key, const char *value)
{
    nvs_handle_t h;
    if (nvs_open("odie", NVS_READWRITE, &h) != ESP_OK) return;
    if (value) nvs_set_str(h, key, value); else nvs_erase_key(h, key);
    nvs_commit(h);
    nvs_close(h);
}

// One command per line on the USB serial port:
//   ssid <name>   pass <password>   url <https://...>   unlink   restart   info
static void usb_task(void *arg)
{
    usb_serial_jtag_driver_config_t dc = USB_SERIAL_JTAG_DRIVER_CONFIG_DEFAULT();
    usb_serial_jtag_driver_install(&dc);
    usb_serial_jtag_vfs_use_driver();
    setvbuf(stdin, NULL, _IONBF, 0);
    static char line[200];
    for (;;) {
        if (!fgets(line, sizeof(line), stdin)) { vTaskDelay(pdMS_TO_TICKS(100)); continue; }
        line[strcspn(line, "\r\n")] = 0;
        if (!strncmp(line, "ssid ", 5) && strlen(line + 5) < sizeof(cfg_ssid)) cfg_set("ssid", line + 5);
        else if (!strncmp(line, "pass ", 5) && strlen(line + 5) < sizeof(cfg_pass)) cfg_set("pass", line + 5);
        else if (!strcmp(line, "pass")) cfg_set("pass", "");  // open network
        else if (!strncmp(line, "url https://", 12) && strlen(line + 4) < sizeof(cfg_url)) cfg_set("url", line + 4);
        else if (!strcmp(line, "unlink")) cfg_set("token", NULL);
        else if (!strcmp(line, "restart")) { printf("ok\n"); fflush(stdout); vTaskDelay(pdMS_TO_TICKS(200)); esp_restart(); }
        else if (!strcmp(line, "info")) { printf("odie ssid=%s url=%s linked=%d\n", cfg_ssid, cfg_url, cfg_token[0] != 0); continue; }
        else if (line[0]) { printf("error unknown command\n"); continue; }
        else continue;
        printf("ok\n");
        fflush(stdout);
    }
}

// ---- Wi-Fi -----------------------------------------------------------------
static EventGroupHandle_t wifi_events;
static volatile int wifi_reason;
static volatile bool wifi_hold;   // the Wi-Fi page is scanning or trying a network: don't rejoin the saved one  // why the last try failed (WIFI_REASON_*), for the message on screen

static void wifi_fill(wifi_config_t *wc, const char *ssid, const char *pass);

static void wifi_cb(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT && (id == WIFI_EVENT_STA_START || id == WIFI_EVENT_STA_DISCONNECTED)) {
        if (id == WIFI_EVENT_STA_DISCONNECTED) wifi_reason = ((wifi_event_sta_disconnected_t *)data)->reason;
        xEventGroupClearBits(wifi_events, 1);
        wifi_config_t wc;
        if (wifi_hold || esp_wifi_get_config(WIFI_IF_STA, &wc) != ESP_OK || !wc.sta.ssid[0]) return;  // nothing to join before set-up
        static int failed;
        if (id == WIFI_EVENT_STA_DISCONNECTED && ++failed % 3 == 0 && cfg_ssid2[0] && !strncmp((char *)wc.sta.ssid, cfg_ssid, sizeof(wc.sta.ssid))) {
            char t[65];  // out of reach: try the other saved network, and so on in turn
            strlcpy(t, cfg_ssid, sizeof t);  strlcpy(cfg_ssid, cfg_ssid2, sizeof cfg_ssid);  strlcpy(cfg_ssid2, t, sizeof cfg_ssid2);
            strlcpy(t, cfg_pass, sizeof t);  strlcpy(cfg_pass, cfg_pass2, sizeof cfg_pass);  strlcpy(cfg_pass2, t, sizeof cfg_pass2);
            wifi_fill(&wc, cfg_ssid, cfg_pass);
            esp_wifi_set_config(WIFI_IF_STA, &wc);
        }
        esp_wifi_connect();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        xEventGroupSetBits(wifi_events, 1);
    }
}

static void wifi_fill(wifi_config_t *wc, const char *ssid, const char *pass)
{
    memset(wc, 0, sizeof *wc);
    strlcpy((char *)wc->sta.ssid, ssid, sizeof(wc->sta.ssid));
    strlcpy((char *)wc->sta.password, pass, sizeof(wc->sta.password));
    // WPA3 and mixed WPA2/WPA3 routers, and the strongest of several access points (mesh), not the first one heard.
    wc->sta.pmf_cfg.capable = true;
    wc->sta.sae_pwe_h2e = WPA3_SAE_PWE_BOTH;
    wc->sta.scan_method = WIFI_ALL_CHANNEL_SCAN;
    wc->sta.sort_method = WIFI_CONNECT_AP_BY_SIGNAL;
}

static esp_err_t wifi_init(void)
{
    wifi_events = xEventGroupCreate();
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    esp_err_t err = esp_wifi_init(&cfg);
    if (err != ESP_OK) return err;  // said on the screen: aborting here restarted the device over and over
    esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_cb, NULL);
    esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_cb, NULL);
    wifi_config_t wc;
    wifi_fill(&wc, cfg_ssid, cfg_pass);
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wc));
    return esp_wifi_start();
}

// For the Wi-Fi page on the screen (wifi_pick.c).
static void wifi_pause(void)
{
    wifi_hold = true;
    esp_wifi_disconnect();
}

static void wifi_resume(void)
{
    wifi_config_t wc;
    wifi_fill(&wc, cfg_ssid, cfg_pass);
    esp_wifi_set_config(WIFI_IF_STA, &wc);
    wifi_hold = false;
    if (cfg_ssid[0]) esp_wifi_connect();
}

static bool wifi_try(const char *ssid, const char *pass)
{
    wifi_hold = true;
    esp_wifi_disconnect();
    wifi_config_t wc;
    wifi_fill(&wc, ssid, pass);
    esp_wifi_set_config(WIFI_IF_STA, &wc);
    xEventGroupClearBits(wifi_events, 1);
    wifi_hold = false;
    esp_wifi_connect();
    if (xEventGroupWaitBits(wifi_events, 1, pdFALSE, pdTRUE, pdMS_TO_TICKS(20000)) & 1) return true;
    wifi_hold = true;  // stays on the page; it rejoins the saved network when the page closes
    esp_wifi_disconnect();
    return false;
}

// Called by setup.c once the network the phone sent has worked.
static void save_wifi(const char *ssid, const char *pass)
{
    if (cfg_ssid[0] && strcmp(ssid, cfg_ssid)) {  // the one it had is kept, to go back to
        cfg_set("ssid2", cfg_ssid);
        cfg_set("pass2", cfg_pass);
    }
    cfg_set("ssid", ssid);
    cfg_set("pass", pass);
}

void show_setup(const char *text)
{
    show(F_HAPPY, text);
    wifi_pick_new_code();
}

// ---- talking to the Worker -------------------------------------------------
static char reply_face[16];
static char reply_text[512];
static bool framed;  // the answer comes in pieces
static char reply_widget[16];  // "show my water tracker": the widget page to slide to
static char showing[16];       // the widget on screen when you started talking ("add one to this")
static int reply_volume = -1;

static void url_decode(char *dst, const char *src, size_t cap)
{
    size_t o = 0;
    for (size_t i = 0; src[i] && o + 1 < cap; i++) {
        if (src[i] == '%' && isxdigit((int)src[i + 1]) && isxdigit((int)src[i + 2])) {
            char hex[3] = {src[i + 1], src[i + 2], 0};
            dst[o++] = (char)strtol(hex, NULL, 16);
            i += 2;
        } else {
            dst[o++] = src[i];
        }
    }
    dst[o] = 0;
}

static esp_err_t http_cb(esp_http_client_event_t *e)
{
    if (e->event_id == HTTP_EVENT_ON_HEADER) {
        if (!strcasecmp(e->header_key, "x-odie-face")) strlcpy(reply_face, e->header_value, sizeof(reply_face));
        if (!strcasecmp(e->header_key, "content-type")) framed = !strcasecmp(e->header_value, "application/x-morpheus");
        if (!strcasecmp(e->header_key, "x-odie-text")) url_decode(reply_text, e->header_value, sizeof(reply_text));
        if (!strcasecmp(e->header_key, "x-odie-volume")) reply_volume = atoi(e->header_value);
        if (!strcasecmp(e->header_key, "x-odie-widget")) strlcpy(reply_widget, e->header_value, sizeof(reply_widget));
    }
    return ESP_OK;
}

static int face_index(const char *name)
{
    for (int i = 0; i < F_COUNT; i++) if (!strcmp(name, face_names[i])) return i;
    return F_NEUTRAL;
}

// ---- the brain connection ----------------------------------------------------
// One HTTPS connection to /odie/talk, kept open between questions, so the TLS handshake
// (about a second on this chip) isn't paid on every press.
static esp_http_client_handle_t brain;
static volatile int64_t carry_ended_us = -60LL * 1000000;
static char brain_url[200], brain_auth[100];

static void brain_reset(void)
{
    if (brain) esp_http_client_cleanup(brain);
    brain = NULL;
}

// Starts a POST to /odie/talk; len < 0 streams the body in chunks of unknown total length.
static esp_http_client_handle_t brain_open(int len)
{
    // Just out of carry mode, Wi-Fi needs a few seconds to rejoin.
    if (esp_timer_get_time() - carry_ended_us < 15LL * 1000000) xEventGroupWaitBits(wifi_events, 1, pdFALSE, pdTRUE, pdMS_TO_TICKS(10000));
    if (!brain) {
        snprintf(brain_url, sizeof(brain_url), "%s/odie/talk", cfg_url);
        snprintf(brain_auth, sizeof(brain_auth), "Bearer %s", cfg_token);
        esp_http_client_config_t cfg = {
            .url = brain_url,
            .method = HTTP_METHOD_POST,
            .crt_bundle_attach = esp_crt_bundle_attach,
            .event_handler = http_cb,
            .timeout_ms = 45000,  // the Worker gives the PC 10 s, then falls back and still has to speak
            .buffer_size = 2048,
            .keep_alive_enable = true,
        };
        brain = esp_http_client_init(&cfg);
        esp_http_client_set_header(brain, "Authorization", brain_auth);
        esp_http_client_set_header(brain, "Content-Type", "application/octet-stream");
        esp_http_client_set_header(brain, "X-Odie-Stream", "1");
    }
    reply_face[0] = reply_text[0] = reply_widget[0] = 0;
    framed = false;
    if (showing[0]) esp_http_client_set_header(brain, "X-Odie-Showing", showing);
    else esp_http_client_delete_header(brain, "X-Odie-Showing");
    reply_volume = -1;
    bool turn = xSemaphoreTake(net_turn, pdMS_TO_TICKS(3000));  // a question doesn't wait long for a check-in that's stuck
    esp_err_t opened = esp_http_client_open(brain, len);
    if (turn) net_give();
    if (opened != ESP_OK) {
        brain_reset();
        return NULL;
    }
    return brain;
}

static bool write_all(esp_http_client_handle_t h, const void *p, int n)
{
    for (int sent = 0; sent < n;) {
        int w = esp_http_client_write(h, (const char *)p + sent, n - sent);
        if (w <= 0) return false;
        sent += w;
    }
    return true;
}

static bool write_chunk(esp_http_client_handle_t h, const uint8_t *p, int n)
{
    char head[12];
    int hl = snprintf(head, sizeof(head), "%x\r\n", n);
    return write_all(h, head, hl) && write_all(h, p, n) && write_all(h, "\r\n", 2);
}

// ---- sending your words while you talk ----------------------------------------
// The connection opens the moment you touch the screen and your words go out as you say
// them, so when you let go only the last fraction of a second is left to send.
static uint8_t *rec;
static volatile int rec_len;
static volatile bool rec_done, up_ok;
static SemaphoreHandle_t up_done;

static void upload_task(void *arg)
{
    int sent = 0, tries = 0;
    esp_http_client_handle_t h = brain_open(-1);
    while (h) {
        int have = rec_len;
        if (have > sent) {
            if (write_chunk(h, rec + sent, have - sent)) {
                sent = have;
                continue;
            }
            // The connection kept from the last question may have been closed by the Worker: reopen once.
            if (sent == 0 && tries++ == 0) {
                brain_reset();
                h = brain_open(-1);
                continue;
            }
            h = NULL;
            break;
        }
        if (rec_done) break;
        vTaskDelay(pdMS_TO_TICKS(20));
    }
    up_ok = h && sent == rec_len && write_all(h, "0\r\n\r\n", 5);
    xSemaphoreGive(up_done);
    vTaskDeleteWithCaps(NULL);
}

static bool read_all(esp_http_client_handle_t h, uint8_t *p, int n)
{
    while (n > 0) {
        int got = esp_http_client_read(h, (char *)p, n);
        if (got <= 0) return false;
        p += got;
        n -= got;
    }
    return true;
}

// Things Morpheus can do to this device, from the Worker: {"brightness": 5-100, "screen": "off", "restart": true, "wifi_setup": true}.
static void set_saved(const char *key, int32_t v)
{
    nvs_handle_t h;
    if (nvs_open("odie", NVS_READWRITE, &h) != ESP_OK) return;
    nvs_set_i32(h, key, v);
    nvs_commit(h);
    nvs_close(h);
}

static void set_volume(int v)
{
    if (v < 0 || v > 100) return;
    volume = v;
    if (speaker) esp_codec_dev_set_out_vol(speaker, v);
    set_saved("volume", v);
}

static void apply_device(const cJSON *d)
{
    if (!cJSON_IsObject(d)) return;
    const cJSON *b = cJSON_GetObjectItem(d, "brightness");
    if (cJSON_IsNumber(b) && b->valueint >= 5 && b->valueint <= 100) {
        bright_max = b->valueint;
        set_saved("bright", bright_max);
    }
    const char *screen = cJSON_GetStringValue(cJSON_GetObjectItem(d, "screen"));
    if (screen && !strcmp(screen, "off")) last_activity_us = esp_timer_get_time() - 10LL * 60 * 1000000;  // dark until touched
    if (cJSON_IsTrue(cJSON_GetObjectItem(d, "restart"))) restart_after_reply = true;
    if (cJSON_IsTrue(cJSON_GetObjectItem(d, "wifi_setup"))) { set_saved("setup", 1); restart_after_reply = true; }
    watch_apply(d);
    table_apply(d);
}

// The answer in pieces, spoken while the rest is still being written (relay/src/speak.js): a letter, four bytes of
// length, then what to show (J) or sound (A).
static bool play_frames(esp_http_client_handle_t h, esp_codec_dev_handle_t spk)
{
    static uint8_t buf[CHUNK];
    static char json[2048];
    uint8_t head[5];
    bool any = false;
    while (read_all(h, head, 5)) {
        uint32_t len = head[1] | head[2] << 8 | head[3] << 16 | (uint32_t)head[4] << 24;
        if (head[0] == 'J' && len < sizeof(json)) {
            if (!read_all(h, (uint8_t *)json, len)) break;
            json[len] = 0;
            cJSON *o = cJSON_Parse(json);
            const char *face = cJSON_GetStringValue(cJSON_GetObjectItem(o, "face"));
            const char *text = cJSON_GetStringValue(cJSON_GetObjectItem(o, "text"));
            const char *widget = cJSON_GetStringValue(cJSON_GetObjectItem(o, "widget"));
            cJSON *volume = cJSON_GetObjectItem(o, "volume");
            if (text) {
                // The newest words matter most when the answer outgrows the screen.
                size_t n = strlen(text);
                if (n >= sizeof(reply_text)) {
                    text += n - sizeof(reply_text) + 1;
                    while ((*text & 0xC0) == 0x80) text++;  // not into the middle of a letter
                }
                strlcpy(reply_text, text, sizeof(reply_text));
            }
            if (widget) strlcpy(reply_widget, widget, sizeof(reply_widget));
            if (cJSON_IsNumber(volume)) set_volume(volume->valueint);
            const cJSON *device = cJSON_GetObjectItem(o, "device");
            bool dark = device && cJSON_GetStringValue(cJSON_GetObjectItem(device, "screen"));
            if (!dark) show(face_index(face ? face : ""), reply_text);  // show() lights the screen
            apply_device(device);
            cJSON_Delete(o);
            any = true;
        } else {
            for (uint32_t left = len; left;) {
                if (stop_talking) return false;  // interrupted: the caller drops the rest with the connection
                int n = left < sizeof(buf) ? left : sizeof(buf);
                if (!read_all(h, buf, n)) goto broken;
                if (head[0] == 'A') esp_codec_dev_write(spk, buf, n);  // anything newer than this firmware is skipped
                left -= n;
            }
        }
    }
    if (esp_http_client_is_complete_data_received(h)) return true;
broken:
    if (!any) show(F_CONFUSED, "Lost the connection. Try again?");
    return false;
}

// Shows the reply and plays the spoken answer as it streams in.
// Returns false when the connection can't be reused for the next question.
static bool play_reply(esp_http_client_handle_t h, esp_codec_dev_handle_t spk)
{
    if (esp_http_client_fetch_headers(h) < 0) {
        show(F_CONFUSED, "Lost the connection. Try again?");
        return false;
    }
    int status = esp_http_client_get_status_code(h);
    if (status != 200) {
        if (status == 401) {  // unlinked from the app: forget the token and show a new code
            cfg_set("token", NULL);
            cfg_token[0] = 0;
            show(F_CONFUSED, "I've been unlinked. Restarting to get a new code...");
            vTaskDelay(pdMS_TO_TICKS(2500));
            esp_restart();
        }
        static char msg[64];
        snprintf(msg, sizeof(msg), "Brain error %d. Try again?", status);
        show(F_CONFUSED, msg);
        return false;
    }
    if (framed) return play_frames(h, spk);
    show(face_index(reply_face), reply_text);
    set_volume(reply_volume);  // -1: it didn't say

    // Stream the WAV to the speaker, skipping its header up to the "data" chunk.
    static uint8_t buf[CHUNK];
    bool in_data = false;
    int n;
    while ((n = esp_http_client_read(h, (char *)buf, sizeof(buf))) > 0) {
        if (stop_talking) return false;
        uint8_t *p = buf;
        if (!in_data) {
            uint8_t *d = memmem(buf, n, "data", 4);
            if (!d || d + 8 > buf + n) continue;  // shortcut: assumes the header fits in the first chunk
            p = d + 8;
            in_data = true;
        }
        int count = n - (p - buf);
        if (count > 0) esp_codec_dev_write(spk, p, count & ~1);
    }
    return n == 0 && esp_http_client_is_complete_data_received(h);
}

// ---- automatic updates -----------------------------------------------------------
// CI publishes version.txt (the build number) and odie-app.bin with every build of main.
// Morpheus checks every 6 hours and installs a new build at midnight where you live (the Worker
// says how long that is), once you haven't talked to it for 2 minutes. If the Worker can't be
// reached it doesn't wait for midnight. A new build that can't reach Wi-Fi rolls itself back.
#define RELEASES "https://github.com/nickjcherms-debug/odysseus-companion/releases/latest/download/"
static volatile bool updating;
static volatile int64_t last_talk_us;

static int my_build(void)
{
    return atoi(esp_app_get_description()->version);  // 0 for a local build: any release is newer
}

static esp_err_t text_cb(esp_http_client_event_t *e)
{
    char *buf = e->user_data;
    if (e->event_id == HTTP_EVENT_REDIRECT) buf[0] = 0;  // keep only the final page
    if (e->event_id == HTTP_EVENT_ON_DATA) {
        size_t have = strlen(buf), n = e->data_len < 31 - have ? e->data_len : 31 - have;
        memcpy(buf + have, e->data, n);
        buf[have + n] = 0;
    }
    return ESP_OK;
}

static int latest_build(void)
{
    static char buf[32];
    buf[0] = 0;
    esp_http_client_config_t cfg = {
        .url = RELEASES "version.txt", .crt_bundle_attach = esp_crt_bundle_attach, .event_handler = text_cb,
        .user_data = buf, .timeout_ms = 15000, .buffer_size = 4096, .buffer_size_tx = 2048,
    };
    esp_http_client_handle_t h = esp_http_client_init(&cfg);
    int build = esp_http_client_perform(h) == ESP_OK && esp_http_client_get_status_code(h) == 200 ? atoi(buf) : 0;
    esp_http_client_cleanup(h);
    return build;
}

// Tells the Worker which build this is, and gets back the seconds until midnight there. -1 if it can't.
static int seconds_to_midnight(void)
{
    static char buf[32], url[220], auth[100];
    buf[0] = 0;
    snprintf(url, sizeof(url), "%s/api/update-wait?build=%d", cfg_url, my_build());
    snprintf(auth, sizeof(auth), "Bearer %s", cfg_token);
    esp_http_client_config_t cfg = {.url = url, .crt_bundle_attach = esp_crt_bundle_attach, .event_handler = text_cb,
                                    .user_data = buf, .timeout_ms = 15000};
    esp_http_client_handle_t h = esp_http_client_init(&cfg);
    esp_http_client_set_header(h, "Authorization", auth);
    int s = esp_http_client_perform(h) == ESP_OK && esp_http_client_get_status_code(h) == 200 ? atoi(buf) : -1;
    esp_http_client_cleanup(h);
    return s >= 0 && s <= 86400 ? s : -1;
}

static void install_update(int build)
{
    static char msg[80];
    esp_http_client_config_t http = {
        .url = RELEASES "odie-app.bin", .crt_bundle_attach = esp_crt_bundle_attach,
        .timeout_ms = 30000, .buffer_size = 4096, .buffer_size_tx = 2048, .keep_alive_enable = true,
    };
    esp_https_ota_config_t ota = {.http_config = &http};
    esp_https_ota_handle_t o = NULL;
    esp_app_desc_t desc;
    if (esp_https_ota_begin(&ota, &o) != ESP_OK) goto failed;
    // Never install the same or an older build, even if the files were mid-publish.
    if (esp_https_ota_get_img_desc(o, &desc) != ESP_OK || atoi(desc.version) <= my_build()) {
        esp_https_ota_abort(o);
        return;
    }
    int total = esp_https_ota_get_image_size(o), shown = -1;
    esp_err_t err;
    while ((err = esp_https_ota_perform(o)) == ESP_ERR_HTTPS_OTA_IN_PROGRESS) {
        int pct = total > 0 ? esp_https_ota_get_image_len_read(o) * 100 / total : 0;
        if (pct / 10 != shown) {
            shown = pct / 10;
            snprintf(msg, sizeof(msg), "Updating to build %d... %d%%", build, pct);
            show(F_THINKING, msg);
        }
    }
    if (err != ESP_OK || !esp_https_ota_is_complete_data_received(o)) {
        esp_https_ota_abort(o);
        goto failed;
    }
    if (esp_https_ota_finish(o) != ESP_OK) goto failed;  // finish frees the handle either way
    show(F_PROUD, "Update installed. Restarting...");
    vTaskDelay(pdMS_TO_TICKS(2000));
    esp_restart();
failed:
    show(F_CONFUSED, "The update didn't install. I'll try again later.\nSay \"Hey Morpheus\" or hold the screen");
}

static TaskHandle_t update_h;
static volatile bool update_asked;  // from Settings: look now, and install without waiting for midnight

static void update_task(void *arg)
{
    ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(60 * 1000));  // let Wi-Fi and the first question settle
    for (;;) {
        bool asked = update_asked;
        update_asked = false;
        if (asked) show(F_THINKING, "Looking for an update...");
        net_take();
        int latest = latest_build(), wait = seconds_to_midnight();
        net_give();
        ESP_LOGI(TAG, "build %d, newest published %d, midnight in %d s", my_build(), latest, wait);
        if (latest > my_build()) {
            // The rest of the day as usual. By the clock, since task delays stand still while carry mode sleeps.
            int64_t at = esp_timer_get_time() + (wait > 0 ? wait : 0) * 1000000LL;
            while (!asked && !(asked = update_asked) && (esp_timer_get_time() < at || carrying || holding || esp_timer_get_time() - last_talk_us < 2LL * 60 * 1000000))
                ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(5000));
            update_asked = false;
            if (!asked && esp_timer_get_time() - at > 3600LL * 1000000) continue;  // slept through midnight: the next one, not mid-morning
            updating = true;
            install_update(latest);
            updating = false;
        } else if (asked) {
            char msg[80];
            if (latest > 0) snprintf(msg, sizeof msg, "I'm up to date (build %d)", my_build());
            else strcpy(msg, "I couldn't check for updates. Is Wi-Fi up?");
            show(latest > 0 ? F_HAPPY : F_CONFUSED, msg);
        }
        if (!update_asked) ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(6 * 3600 * 1000));
    }
}

// Small JSON POST to the Worker, no auth. Returns HTTP status, body in out.
static int post_json(const char *path, const char *body, char *out, int cap)
{
    char url[200];
    snprintf(url, sizeof(url), "%s%s", cfg_url, path);
    esp_http_client_config_t cfg = {.url = url, .method = HTTP_METHOD_POST,
                                    .crt_bundle_attach = esp_crt_bundle_attach, .timeout_ms = 15000};
    esp_http_client_handle_t h = esp_http_client_init(&cfg);
    esp_http_client_set_header(h, "Content-Type", "application/json");
    int status = -1, n = 0, got;
    net_take();
    esp_err_t opened = esp_http_client_open(h, strlen(body));
    net_give();
    if (opened == ESP_OK
        && esp_http_client_write(h, body, strlen(body)) >= 0
        && esp_http_client_fetch_headers(h) >= 0) {
        status = esp_http_client_get_status_code(h);
        while (n < cap - 1 && (got = esp_http_client_read(h, out + n, cap - 1 - n)) > 0) n += got;
    }
    out[n] = 0;
    esp_http_client_cleanup(h);
    return status;
}

// Shows a link code until a signed-in app approves it, then saves the device token.
static void link_device(void)
{
    static char buf[300], msg[160], poll_body[120];
    for (;;) {
        if (post_json("/link/start", "{}", buf, sizeof(buf)) != 200) {
            show(F_CONFUSED, "Can't reach my brain. Check the Worker address.");
            vTaskDelay(pdMS_TO_TICKS(10000));
            continue;
        }
        cJSON *j = cJSON_Parse(buf);
        const char *code = cJSON_GetStringValue(cJSON_GetObjectItem(j, "code"));
        const char *poll = cJSON_GetStringValue(cJSON_GetObjectItem(j, "poll"));
        if (!code || !poll) { cJSON_Delete(j); continue; }
        snprintf(msg, sizeof(msg), "Link code\n%s\nEnter it in the Morph app", code);
        snprintf(poll_body, sizeof(poll_body), "{\"poll\":\"%s\"}", poll);
        cJSON_Delete(j);
        show(F_LISTENING, msg);
        for (int i = 0; i < 190; i++) {  // codes last 10 minutes; poll every 3 s
            vTaskDelay(pdMS_TO_TICKS(3000));
            if (post_json("/link/poll", poll_body, buf, sizeof(buf)) == 410) break;
            cJSON *r = cJSON_Parse(buf);
            const char *token = cJSON_GetStringValue(cJSON_GetObjectItem(r, "token"));
            if (token && strlen(token) < sizeof(cfg_token)) {
                strlcpy(cfg_token, token, sizeof(cfg_token));
                cfg_set("token", cfg_token);
                widgets_refresh();
                cJSON_Delete(r);
                show(F_HAPPY, "Linked! Say \"Hey Morpheus\" or hold the screen");
                return;
            }
            cJSON_Delete(r);
        }
    }
}

// ---- sound cues and screen dimming ------------------------------------------------
// A rising chirp means "listening", a falling one "got it, thinking", so Morpheus can be used
// without looking at it. The screen dims after 30 s and turns off after 2 minutes; a touch
// (which also starts listening) or a new message turns it back on.
static void chirp(esp_codec_dev_handle_t spk, int from_hz, int to_hz)
{
    static int16_t tone[RATE / 10];  // 100 ms
    const int n = sizeof(tone) / sizeof(tone[0]);
    float phase = 0;
    for (int i = 0; i < n; i++) {
        float hz = from_hz + (to_hz - from_hz) * (float)i / n;
        phase += 2 * (float)M_PI * hz / RATE;
        float fade = i < n / 10 ? (float)i / (n / 10) : i > n * 9 / 10 ? (float)(n - i) / (n / 10) : 1;
        tone[i] = (int16_t)(6000 * fade * sinf(phase));
    }
    esp_codec_dev_write(spk, tone, sizeof(tone));
}

static esp_pm_lock_handle_t full_speed;

static void screen_task(void *arg)
{
    int level = bright_max;  // as ui_init left it
    bool slowed = false;
    for (;;) {
        int64_t idle = esp_timer_get_time() - last_activity_us;
        int dim = bright_max / 5 < 5 ? 5 : bright_max / 5;
        int want = (holding || watch_ringing() || idle < 30LL * 1000000) ? bright_max : idle < 120LL * 1000000 ? dim : 0;
        if (want == 0 && wifi_pick_showing()) want = dim;  // never dark while it's waiting for you to choose Wi-Fi
        want = face_down ? 0 : watch_screen(holding ? 0 : idle, want, plugged);
        screen_level = want;
        // Battery saver: screen off on battery, the chip slows to 160 MHz (still fast enough to hear its name).
        bool slow = want == 0 && !plugged;
        if (full_speed && slow != slowed) {
            if (slow) esp_pm_lock_release(full_speed);
            else esp_pm_lock_acquire(full_speed);
            slowed = slow;
        }
        if (want != level) {
            display_lock(0);
            bsp_display_brightness_set(want);
            display_unlock();
            level = want;
        }
        vTaskDelay(pdMS_TO_TICKS(250));
    }
}

// ---- battery, and what the Worker wants this device to do --------------------------------
static esp_err_t collect_cb(esp_http_client_event_t *e)
{
    char *buf = e->user_data;
    if (e->event_id == HTTP_EVENT_ON_DATA) {
        size_t have = strlen(buf), n = e->data_len < 511 - have ? e->data_len : 511 - have;
        memcpy(buf + have, e->data, n);
        buf[have + n] = 0;
    }
    return ESP_OK;
}

// Starts in a row that didn't last a minute. After 3, app_main stops and shows why instead of restarting forever.
// Kept in flash, not RAM, so losing power counts too.
static int32_t starts;

static void starts_save(int32_t n)
{
    nvs_handle_t h;
    if (n == starts || nvs_open("odie", NVS_READWRITE, &h) != ESP_OK) return;
    if (nvs_set_i32(h, "starts", n) == ESP_OK && nvs_commit(h) == ESP_OK) starts = n;
    nvs_close(h);
}

static TaskHandle_t device_h;
static volatile int checkins;

// Every minute: the battery on the screen, a warning when it's low, power off after 30 quiet minutes on the
// battery when carry mode couldn't start (never while a timer or alarm is set: nothing could wake it to ring), and a check-in with the Worker
// (battery level, and anything Morpheus was asked to do to this device).
static void device_task(void *arg)
{
    static char buf[512], body[384], url[200], auth[100];
    bool has_power = power_init(), warned = false;
    for (int tick = 0;; tick++) {
        int pct = -1;
        bool charging = false, on_battery = false;
        if (has_power && power_read(&pct, &charging, &on_battery)) {
            char text[48];
            snprintf(text, sizeof(text), "%s%d%%", charging ? LV_SYMBOL_CHARGE " " : "", pct);
            display_lock(0);
            lv_label_set_text(battery_label, text);
            display_unlock();
            if (on_battery && pct <= 15 && !warned && !talking_back) {
                warned = true;
                snprintf(text, sizeof(text), "Battery low: %d%%", pct);
                show(F_CONFUSED, text);
            }
            if (!on_battery || pct > 20) warned = false;
            plugged = !on_battery;
            if (on_battery && !holding && !talking_back && !carrying && !watch_waiting() && esp_timer_get_time() - last_activity_us > 30LL * 60 * 1000000
                && esp_timer_get_time() - last_talk_us > 30LL * 60 * 1000000) {
                show(F_NEUTRAL, "Saving the battery. Press the power button to wake me.");
                vTaskDelay(pdMS_TO_TICKS(3000));
                if (!watch_waiting()) power_off();  // again: one may have been set, or started ringing, meanwhile
            }
        }
        if (cfg_token[0] && (xEventGroupGetBits(wifi_events) & 1)) {
            snprintf(url, sizeof(url), "%s/api/device", cfg_url);
            snprintf(auth, sizeof(auth), "Bearer %s", cfg_token);
            char watch[200];
            watch_status(watch, sizeof(watch));
            snprintf(body, sizeof(body), "{\"battery\":%d,\"charging\":%s,\"on_battery\":%s,\"brightness\":%d%s}",
                     pct, charging ? "true" : "false", on_battery ? "true" : "false", bright_max, watch);
            buf[0] = 0;
            esp_http_client_config_t cfg = {.url = url, .crt_bundle_attach = esp_crt_bundle_attach, .event_handler = collect_cb,
                                            .user_data = buf, .timeout_ms = 15000, .method = HTTP_METHOD_POST};
            esp_http_client_handle_t h = esp_http_client_init(&cfg);
            esp_http_client_set_header(h, "Authorization", auth);
            esp_http_client_set_header(h, "Content-Type", "application/json");
            esp_http_client_set_post_field(h, body, strlen(body));
            net_take();
            esp_err_t sent = esp_http_client_perform(h);
            net_give();
            if (sent == ESP_OK && esp_http_client_get_status_code(h) == 200) {
                cJSON *d = cJSON_Parse(buf);
                apply_device(d);
                cJSON_Delete(d);
                if (restart_after_reply && !talking_back) esp_restart();
            }
            esp_http_client_cleanup(h);
        }
        checkins++;
        if (esp_timer_get_time() > 30LL * 1000000) starts_save(0);  // it has settled
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(60 * 1000));  // or sooner, when carry mode has Wi-Fi up for this
    }
}

// ---- carry mode ------------------------------------------------------------------------
// On the battery, 10 minutes after the last touch or talk: microphones, speaker, screen and Wi-Fi go off and the chip
// sleeps between readings of the motion chip, so steps still count and alarms still ring. A touch, the BOOT button,
// something ringing or a charger ends it. talk_task runs it, so it can't start in the middle of a conversation.
#define CARRY_AFTER_US  (10LL * 60 * 1000000)
#define CARRY_CHECK_US  (15LL * 60 * 1000000)  // Wi-Fi comes up this often: alarms set from the phone, and the right time
#define BOOT_BUTTON     GPIO_NUM_0
#define CARRY_MARK      0xCA44713D
static RTC_NOINIT_ATTR uint32_t carry_mark;    // survives a crash, so a board that can't sleep properly stops trying
static bool carry_broken;

static bool carry_due(void)
{
    int64_t now = esp_timer_get_time();
    return carry_on && !carry_broken && !plugged && screen_level == 0 && now - last_use_us > CARRY_AFTER_US && !updating && !restart_after_reply
        && !setup_running() && !wifi_pick_showing() && !watch_ringing() && !watch_due() && !table_in_use();
}

static void wifi_rest(bool on)
{
    wifi_hold = on;
    if (on) {
        esp_wifi_stop();
        xEventGroupClearBits(wifi_events, 1);
    } else esp_wifi_start();  // wifi_cb joins the saved network
}

static bool pressed(void) { return gpio_get_level(BOOT_BUTTON) == 0; }

// Wi-Fi up for one check-in and a time sync, at most 20 seconds. True if someone wants the device meanwhile.
static bool carry_check_in(void)
{
    int64_t from = esp_timer_get_time(), used = last_use_us;
    int seen = 0;
    bool asked = false, synced = false, wanted = false;
    wifi_rest(false);
    while (!wanted && esp_timer_get_time() - from < 20LL * 1000000 && !(asked && synced && checkins != seen)) {
        if (!asked && (xEventGroupGetBits(wifi_events) & 1)) {
            asked = true;
            seen = checkins;
            esp_netif_sntp_sync_wait(0);  // forget earlier syncs
            esp_sntp_restart();
            xTaskNotifyGive(device_h);
        }
        if (asked && !synced) synced = esp_netif_sntp_sync_wait(pdMS_TO_TICKS(50)) == ESP_OK;
        else vTaskDelay(pdMS_TO_TICKS(50));
        wanted = last_use_us != used || pressed() || watch_ringing();
    }
    if (!wanted) wifi_rest(true);
    return wanted;
}

static void carry(void)
{
    ESP_LOGI(TAG, "carry mode");
    carrying = true;
    carry_mark = CARRY_MARK;
    brain_reset();
    ear_sleep(true);
    wifi_rest(true);
    watch_carry(true);
    display_lock(0);  // held while it sleeps, so nothing draws
    display_sleep(true);

    // The chip lets go of its pins while it sleeps. These must hold: the touch and screen resets, the screen's
    // select line, the speaker's amplifier (off) and the bus to the other chips.
    const gpio_num_t keep[] = {BSP_LCD_TOUCH_RST, BSP_LCD_RST, BSP_LCD_CS, BSP_POWER_AMP_IO, BSP_I2C_SCL, BSP_I2C_SDA};
    for (int i = 0; i < sizeof(keep) / sizeof(keep[0]); i++) gpio_sleep_sel_dis(keep[i]);
    const gpio_config_t boot = {.pin_bit_mask = BIT64(BOOT_BUTTON), .mode = GPIO_MODE_INPUT, .pull_up_en = GPIO_PULLUP_ENABLE};
    gpio_config(&boot);
    gpio_wakeup_enable(BOOT_BUTTON, GPIO_INTR_LOW_LEVEL);
    bool touch = gpio_get_level(BSP_LCD_TOUCH_INT) == 1;  // low while idle would wake it at once, forever
    if (touch) gpio_wakeup_enable(BSP_LCD_TOUCH_INT, GPIO_INTR_LOW_LEVEL);
    else ESP_LOGW(TAG, "touch can't wake it: use BOOT");
    esp_sleep_enable_gpio_wakeup();

    int64_t next = esp_timer_get_time(), check = next + CARRY_CHECK_US, power = next;
    const char *why = NULL;
    int period = 20;
    while (!why) {
        next += period * 1000LL;
        int64_t left = next - esp_timer_get_time();
        if (left > 2000) {
            esp_sleep_enable_timer_wakeup(left);
            esp_light_sleep_start();
            if (esp_sleep_get_wakeup_cause() == ESP_SLEEP_WAKEUP_GPIO) { why = "touch or button"; break; }
        } else if (left < -1000000) next = esp_timer_get_time();  // after a check-in: don't race to catch up
        period = watch_motion(period);
        if (pressed() || (touch && !gpio_get_level(BSP_LCD_TOUCH_INT))) why = "touch or button";
        else if (watch_ringing() || watch_due()) why = "alarm or timer";
        else if (esp_timer_get_time() > power) {
            power = esp_timer_get_time() + 5LL * 1000000;
            int pct;
            bool charging, on_battery;
            if (power_read(&pct, &charging, &on_battery) && !on_battery) why = "charger";
            vTaskDelay(1);  // the other tasks get a turn too
        }
        if (!why && esp_timer_get_time() > check) {
            if (cfg_token[0] && cfg_ssid[0]) {
                display_unlock();
                watch_carry(false);
                if (carry_check_in()) why = "used during a check-in";
                watch_carry(true);
                display_lock(0);
            }
            check = esp_timer_get_time() + CARRY_CHECK_US;
        }
    }
    esp_sleep_disable_wakeup_source(ESP_SLEEP_WAKEUP_ALL);
    gpio_wakeup_disable(BOOT_BUTTON);
    if (touch) {
        gpio_wakeup_disable(BSP_LCD_TOUCH_INT);
        gpio_set_intr_type(BSP_LCD_TOUCH_INT, GPIO_INTR_NEGEDGE);  // as the touch driver left it
    }
    last_activity_us = last_use_us = esp_timer_get_time();
    display_sleep(false);
    if (wifi_hold) wifi_rest(false);
    ear_sleep(false);
    watch_carry(false);  // from here an alarm may use the speaker
    display_unlock();
    carry_ended_us = esp_timer_get_time();
    carry_mark = 0;
    carrying = false;
    ESP_LOGI(TAG, "awake: %s", why);
}

// How loud a piece of sound is, for telling when someone has finished talking.
static int loudness(const int16_t *pcm, int n)
{
    int64_t sum = 0;
    for (int i = 0; i < n; i++) sum += abs(pcm[i]);
    return (int)(sum / n);
}

#define HEAR_MS   (CHUNK * 1000 / 2 / RATE)  // one piece of sound
#define START_MS  5000   // after "Hey Morpheus", this long to start talking
#define PAUSE_MS  1200   // and this much quiet means you've finished

// What start-up is doing, on the screen: if it ever stops, the last step shown says where.
// Decodes every face into LVGL's picture cache (300 KB each, external RAM), so Morpheus changes expression at once.
static void faces_ready(void)
{
    for (int i = 0; i < F_COUNT; i++) {
        lv_image_decoder_dsc_t d;
        display_lock(0);  // one at a time, so the screen keeps moving in between
        if (lv_image_decoder_open(&d, &faces[i], NULL) == LV_RESULT_OK) lv_image_decoder_close(&d);
        display_unlock();
        vTaskDelay(pdMS_TO_TICKS(20));
    }
    ESP_LOGI(TAG, "running: internal %u free, external %u free", (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL),
             (unsigned)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
}

static void step(const char *what)
{
    ESP_LOGI(TAG, "start-up: %s", what);
    display_lock(0);
    lv_label_set_text(caption, what);
    display_unlock();
}

// ---- Settings (settings.c draws it) ------------------------------------------------------
static void settings_state(settings_state_t *s)
{
    bool on_battery;
    *s = (settings_state_t){.ssid = cfg_ssid, .face = watch_face_name(), .aod = watch_aod_name(),
                            .online = wifi_events && (xEventGroupGetBits(wifi_events) & 1), .linked = cfg_token[0], .bluetooth = setup_running(),
                            .wake = wake_on, .carry = carry_on, .bright = bright_max, .volume = volume, .battery = -1, .build = my_build()};
    if (!power_read(&s->battery, &s->charging, &on_battery)) s->battery = -1;
}

static void settings_next(const char *key)  // watch.c steps to the next face or always-on choice, and saves it
{
    cJSON *d = cJSON_CreateObject();
    cJSON_AddStringToObject(d, key, "next");
    watch_apply(d);
    cJSON_Delete(d);
}

static void settings_act(int what, int v)
{
    switch (what) {
    case SET_BRIGHT: bright_max = v; set_saved("bright", v); break;
    case SET_VOLUME: set_volume(v); break;
    case SET_WAKE: wake_on = v; set_saved("wake", v); break;
    case SET_CARRY: carry_on = v; set_saved("carry", v); break;
    case SET_FACE_NEXT: settings_next("face"); break;
    case SET_AOD_NEXT: settings_next("aod"); break;
    case SET_WIFI: wifi_pick_open(); break;
    case SET_BLUETOOTH:
        set_saved("setup", 1);
        esp_restart();
    case SET_UNLINK: cfg_set("token", NULL); esp_restart();
    case SET_RESTART: esp_restart();
    case SET_UPDATE:
        widgets_go_home();
        if (!update_h) { show(F_CONFUSED, "Connect me to Wi-Fi first."); break; }
        update_asked = true;
        xTaskNotifyGive(update_h);
        break;
    case GO_HOME: widgets_go_home(); break;
    case GO_TIMERS: lv_tileview_set_tile_by_index(tileview, 0, 1, LV_ANIM_ON); break;
    case GO_TABLE: table_show(); break;
    }
}

static bool settings_wake(void)
{
    bool dark = screen_level < 5;  // off, or the dim always-on clock
    last_activity_us = last_use_us = esp_timer_get_time();
    return dark;
}

static bool settings_at_home(void) { return lv_tileview_get_tile_active(tileview) == home_tile; }

static const settings_ops_t settings_ops = {settings_state, settings_act, settings_wake, settings_at_home};

static void talk_task(void *arg)
{
    static const wifi_pick_ops_t pick = {wifi_pause, wifi_resume, wifi_try, save_wifi};
    step("Starting up 1/5: Wi-Fi page");
    wifi_pick_init(&pick);
    if (!cfg_ssid[0] || setup_asked) {  // first: nothing else has to start for Wi-Fi to be chosen
        wifi_pick_open();        // on the screen,
        setup_start(save_wifi);  // or from the phone over Bluetooth; either restarts once a network works
        if (setup_asked) {       // nobody finished it: back to normal, on the network it had
            vTaskDelay(pdMS_TO_TICKS(10 * 60 * 1000));
            esp_restart();
        }
        vTaskDelete(NULL);
    }
    step("Starting up 2/5: microphone and speaker");
    esp_codec_dev_handle_t spk = audio_start();
    speaker = spk;
    esp_codec_dev_set_out_vol(spk, volume);
    step("Starting up 3/5: clock and step counter");
    watch_start(spk);
    step("Starting up 4/5: life counter");
    table_start(spk, cfg_url, cfg_token);
    step("Starting up 5/5: memory");

    rec = heap_caps_malloc(MAX_REC, MALLOC_CAP_SPIRAM);
    up_done = xSemaphoreCreateBinary();
    assert(rec && up_done);
    show(F_NEUTRAL, "Connecting to Wi-Fi...");
    // Keeps trying, but says so after 20 s instead of looking stuck (usually a wrong password).
    esp_ota_img_states_t ota_state = ESP_OTA_IMG_VALID;
    esp_ota_get_state_partition(esp_ota_get_running_partition(), &ota_state);
    bool just_updated = ota_state == ESP_OTA_IMG_PENDING_VERIFY;
    for (int tries = 1; !(xEventGroupWaitBits(wifi_events, 1, pdFALSE, pdTRUE, pdMS_TO_TICKS(20000)) & 1); tries++) {
        // A new build that can't get online in a minute goes back to the one that could.
        if (just_updated && tries >= 3) esp_ota_mark_app_invalid_rollback_and_reboot();
        if (tries == 3) wifi_pick_open();  // a minute without the network: offer the others
        if (tries >= 3 && wifi_pick_showing()) {
            // The page stops it looking for the saved ones, so it doesn't stay up when nobody is there.
            if (tries >= 9 && esp_timer_get_time() - last_activity_us > 60LL * 1000000) wifi_pick_close();
            continue;
        }
        char msg[160];
        int r = wifi_reason;
        if (r == WIFI_REASON_NO_AP_FOUND || r == WIFI_REASON_NO_AP_FOUND_W_COMPATIBLE_SECURITY || r == WIFI_REASON_NO_AP_FOUND_IN_AUTHMODE_THRESHOLD)
            snprintf(msg, sizeof(msg), "Can't find %s.\nI need a 2.4 GHz network, and the name must match exactly.", cfg_ssid);
        else if (r == WIFI_REASON_AUTH_FAIL || r == WIFI_REASON_4WAY_HANDSHAKE_TIMEOUT || r == WIFI_REASON_HANDSHAKE_TIMEOUT || r == WIFI_REASON_CONNECTION_FAIL)
            snprintf(msg, sizeof(msg), "%s refused the password.\nSet it again from the desktop app or your phone.", cfg_ssid);
        else
            snprintf(msg, sizeof(msg), "Can't join %s (reason %d).\nCheck the Wi-Fi name and password.", cfg_ssid, r);
        show(F_CONFUSED, msg);
    }
    if (just_updated) esp_ota_mark_app_valid_cancel_rollback();
    xTaskCreatePinnedToCore(update_task, "update", 8192, NULL, 3, &update_h, 0);
    widgets_start();
    faces_ready();
    if (!cfg_token[0]) link_device();
    else if (just_updated) {
        static char msg[80];
        snprintf(msg, sizeof(msg), "I updated myself to build %d.\nSay \"Hey Morpheus\" or hold the screen", my_build());
        show(F_PROUD, msg);
    } else show(F_NEUTRAL, "Say \"Hey Morpheus\" or hold the screen");

    for (;;) {
        bool hands_free = false;
        while (!hands_free && xSemaphoreTake(press_sem, 0) != pdTRUE) {
            hands_free = ear_woke(50) && wake_on && !updating && !face_down;
            if (!hands_free && carry_due()) carry();
        }
        last_activity_us = last_use_us = esp_timer_get_time();
        last_talk_us = esp_timer_get_time();
        if (updating) {
            show(F_THINKING, "Installing an update, one moment...");
            continue;
        }
        widgets_showing(showing, sizeof(showing));
        bool on_table = table_showing();
        table_take_reply();  // only changes made while this answer plays open the Table
        widgets_go_home();  // from any page (a widget, the stopwatch): Morpheus listens on its own, then a widget slides back
        show(F_LISTENING, "Listening...");
        chirp(spk, 660, 990);
        rec_len = 0;
        rec_done = false;
        ear_record(true);
        // Hands-free, nothing is sent until someone really speaks, so waking by mistake shares nothing.
        bool sending = !hands_free;
        if (sending) xTaskCreatePinnedToCoreWithCaps(upload_task, "upload", 8192, NULL, 4, NULL, 0, MALLOC_CAP_SPIRAM);
        int len = 0, quiet_ms = 0, heard_ms = 0;
        bool spoke = false, deaf = false;
        while ((hands_free || holding) && len + CHUNK <= MAX_REC) {
            int voice = ear_read((int16_t *)(rec + len), CHUNK / 2);
            if ((deaf = voice == EAR_DEAF)) break;
            if (hands_free) {
                // Loud enough, and (when the board can tell) a voice rather than a door or a dish; past its own chirp.
                bool loud = loudness((const int16_t *)(rec + len), CHUNK / 2) > ear_room() * 2 + 60 && voice != 0 && heard_ms > 400;
                heard_ms += HEAR_MS;
                spoke |= loud;
                quiet_ms = loud ? 0 : quiet_ms + HEAR_MS;
                if (quiet_ms >= (spoke ? PAUSE_MS : START_MS)) break;
            }
            len += CHUNK;
            rec_len = len;
            if (spoke && !sending) {
                sending = true;
                xTaskCreatePinnedToCoreWithCaps(upload_task, "upload", 8192, NULL, 4, NULL, 0, MALLOC_CAP_SPIRAM);
            }
        }
        ear_record(false);
        if (deaf) {
            if (sending) {  // the half-sent question is abandoned with its connection
                rec_done = true;
                xSemaphoreTake(up_done, portMAX_DELAY);
                brain_reset();
            }
            ear_sleep(true);  // microphones off and on again
            ear_sleep(false);
            show(F_CONFUSED, "My microphone stopped, so I restarted it. Try again.");
            continue;
        }
        if (!sending) {  // woken by mistake, or nothing was asked
            show(F_NEUTRAL, "I didn't hear a question");
            ear_reset();
            continue;
        }
        rec_done = true;
        if (len >= MIN_REC) {
            show(F_THINKING, "Thinking...");
            chirp(spk, 880, 550);
        }
        xSemaphoreTake(up_done, portMAX_DELAY);
        if (len < MIN_REC) {
            brain_reset();  // the half-sent question is abandoned with its connection
            show(F_NEUTRAL, "Hold the screen while you talk");
            ear_reset();
            continue;
        }
        esp_http_client_handle_t h = up_ok ? brain : NULL;
        if (!h) {  // streaming didn't work: send the whole recording on a fresh connection
            brain_reset();
            h = brain_open(len);
            if (!h || !write_all(h, rec, len)) {
                brain_reset();
                show(F_CONFUSED, "Can't reach my brain. Is Wi-Fi up?");
                continue;
            }
        }
        tapped_stop = false;
        ear_speaking(true);
        talking_back = true;
        bool finished = play_reply(h, spk);
        talking_back = false;
        bool by_voice = stop_talking && !tapped_stop;
        ear_speaking(false);
        if (!finished) brain_reset();
        widgets_refresh();  // Morpheus may have just made, changed or removed one
        if (reply_widget[0]) widgets_show(reply_widget);
        else if (table_take_reply() || on_table) table_show();
        else if (showing[0]) widgets_show(showing);
        last_talk_us = last_use_us = esp_timer_get_time();
        if (restart_after_reply) {
            vTaskDelay(pdMS_TO_TICKS(500));
            esp_restart();
        }
        if (by_voice) continue;  // "Hey Morpheus" stopped it: the wake is waiting, so it listens again at once
        if (tapped_stop) show(F_NEUTRAL, "Okay, stopped.");
        xSemaphoreTake(press_sem, 0);  // ignore taps made while Morpheus was talking
        ear_reset();                   // and what the microphones heard of its own voice
    }
}

static void retry_cb(lv_event_t *e) { xSemaphoreGive(press_sem); }

// Only the screen and the USB commands: whatever keeps failing isn't started, so the reason stays readable.
static void stopped(esp_reset_reason_t why)
{
    char msg[260], where[80] = "";
    crash_last(where, sizeof where);
    snprintf(msg, sizeof msg, "I keep restarting, so I stopped here.\n\nCode %d%s\n%s\n\nHold the screen to try again.", why,
             why == ESP_RST_BROWNOUT || why == ESP_RST_POWERON ? ": lost power. Try another cable or charger." : "", where);
    ESP_LOGE(TAG, "%s", msg);
    display_start();
    display_lock(0);
    lv_obj_t *scr = lv_screen_active(), *l = lv_label_create(scr);
    lv_obj_set_style_bg_color(scr, lv_color_black(), 0);
    lv_obj_set_width(l, 350);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(0xF4EEF6), 0);
    lv_obj_set_style_text_font(l, &lv_font_montserrat_20, 0);
    lv_label_set_text(l, msg);
    lv_obj_center(l);
    lv_obj_add_event_cb(scr, retry_cb, LV_EVENT_LONG_PRESSED, NULL);
    lv_refr_now(NULL);
    bsp_display_brightness_set(bright_max);
    display_unlock();
    xTaskCreate(usb_task, "usb", 4096, NULL, 3, NULL);
    xSemaphoreTake(press_sem, portMAX_DELAY);
    starts_save(0);
    esp_restart();
}

void app_main(void)
{
    esp_err_t err = nvs_flash_init();
    if (err == ESP_ERR_NVS_NO_FREE_PAGES || err == ESP_ERR_NVS_NEW_VERSION_FOUND) {
        nvs_flash_erase();
        nvs_flash_init();
    }
    face_init(F_NEUTRAL, neutral_start, neutral_end);
    face_init(F_LISTENING, listening_start, listening_end);
    face_init(F_THINKING, thinking_start, thinking_end);
    face_init(F_HAPPY, happy_start, happy_end);
    face_init(F_CONFUSED, confused_start, confused_end);
    face_init(F_PROUD, proud_start, proud_end);

    cfg_load();
    nvs_handle_t nh;
    int32_t bright = 100;
    if (nvs_open("odie", NVS_READONLY, &nh) == ESP_OK) {
        nvs_get_i32(nh, "bright", &bright);
        nvs_get_i32(nh, "starts", &starts);
        int32_t v;
        if (nvs_get_i32(nh, "volume", &v) == ESP_OK && v >= 0 && v <= 100) volume = v;
        if (nvs_get_i32(nh, "wake", &v) == ESP_OK) wake_on = v != 0;
        if (nvs_get_i32(nh, "carry", &v) == ESP_OK) carry_on = v != 0;
        setup_asked = nvs_get_i32(nh, "setup", &v) == ESP_OK && v;
        nvs_close(nh);
        if (setup_asked) set_saved("setup", 0);  // once: the next start is an ordinary one
    }
    bright_max = bright >= 5 && bright <= 100 ? bright : 100;
    press_sem = xSemaphoreCreateBinary();
    esp_reset_reason_t why = esp_reset_reason();
    if (why != ESP_RST_SW) {  // its own restarts (new Wi-Fi, an update) aren't failures
        if (starts >= 3) stopped(why);
        starts_save(starts + 1);
    }
    net_turn = xSemaphoreCreateMutex();
    if (cfg_ssid[0] && !setup_asked) esp_bt_mem_release(ESP_BT_MODE_BLE);
    else wifi_hold = true;  // set-up chooses the network
    ui_init();
    if (why == ESP_RST_PANIC || why == ESP_RST_INT_WDT || why == ESP_RST_TASK_WDT || why == ESP_RST_WDT || why == ESP_RST_BROWNOUT) {
        char msg[160], where[80] = "";
        if (why == ESP_RST_PANIC && crash_last(where, sizeof where)) ESP_LOGE(TAG, "crashed in %s", where);
        snprintf(msg, sizeof msg, "I restarted after a problem (code %d).%s%s%s", why,
                 why == ESP_RST_BROWNOUT ? " Try another USB cable or charger." : "", where[0] ? " Where: " : "", where);
        show(F_CONFUSED, msg);
        carry_broken = carry_mark == CARRY_MARK;  // it happened asleep: no more carry mode until it's switched off and on
    }
    carry_mark = 0;
    ESP_LOGI(TAG, "free: internal %u, external %u", (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL), (unsigned)heap_caps_get_free_size(MALLOC_CAP_SPIRAM));
    xTaskCreate(usb_task, "usb", 4096, NULL, 3, NULL);
    esp_pm_config_t pm = {.max_freq_mhz = CONFIG_ESP_DEFAULT_CPU_FREQ_MHZ, .min_freq_mhz = 160, .light_sleep_enable = false};
    if (esp_pm_configure(&pm) == ESP_OK && esp_pm_lock_create(ESP_PM_CPU_FREQ_MAX, 0, "screen", &full_speed) == ESP_OK)
        esp_pm_lock_acquire(full_speed);
    else full_speed = NULL;
    watch_on_gesture(gesture_cb);
    xTaskCreate(screen_task, "screen", 3072, NULL, 2, NULL);
    err = wifi_init();  // also without a network yet: Bluetooth set-up needs it to scan and join
    if (err == ESP_OK && xTaskCreatePinnedToCore(talk_task, "talk", 12288, NULL, 5, NULL, 1) != pdPASS) err = ESP_ERR_NO_MEM;
    if (err != ESP_OK) {
        char msg[80];
        snprintf(msg, sizeof msg, "I couldn't finish starting up.\n%s, %u bytes free", esp_err_to_name(err), (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL));
        ESP_LOGE(TAG, "%s", msg);
        show(F_CONFUSED, msg);
        return;
    }
    xTaskCreate(device_task, "device", 6144, NULL, 2, &device_h);
    ESP_LOGI(TAG, "Morpheus ready");
}
