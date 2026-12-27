// Morpheus: hold the screen to talk, let go to send.
// The Worker (/odie/talk) turns speech into a reply and streams back speech.
// Your words stream to the Worker while you talk; new builds install themselves (see "automatic updates").
// Set-up: the Morph desktop app sends Wi-Fi and the Worker address over USB; then the
// screen shows a link code that you type into the signed-in desktop or phone app.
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
#include "esp_codec_dev.h"
#include "lvgl.h"
#include "widgets.h"
#include "wake.h"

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
static char cfg_ssid[33], cfg_pass[65], cfg_url[160], cfg_token[80];

// ---- UI --------------------------------------------------------------------
// Morpheus's face is the first page; widgets Morpheus built are the pages to its right (widgets.c).
static lv_obj_t *tileview, *home_tile, *face_img, *caption;
static volatile bool holding;
static SemaphoreHandle_t press_sem;

static volatile int64_t last_activity_us;  // touches and new messages keep the screen lit

static void show(int face, const char *text)
{
    last_activity_us = esp_timer_get_time();
    bsp_display_lock(0);
    lv_image_set_src(face_img, &faces[face]);
    lv_label_set_text(caption, text);
    bsp_display_unlock();
}

// Hold anywhere to talk. A long press, so a swipe between pages doesn't start listening.
static void touch_cb(lv_event_t *e)
{
    lv_event_code_t code = lv_event_get_code(e);
    if (code == LV_EVENT_PRESSED) {
        last_activity_us = esp_timer_get_time();
    } else if (code == LV_EVENT_LONG_PRESSED) {
        last_activity_us = esp_timer_get_time();
        holding = true;
        xSemaphoreGive(press_sem);
    } else if (code == LV_EVENT_RELEASED || code == LV_EVENT_PRESS_LOST) {
        holding = false;
    }
}

static void ui_init(void)
{
    bsp_display_start();
    bsp_display_brightness_set(80);
    bsp_display_lock(0);
    lv_obj_t *scr = lv_screen_active();
    lv_obj_set_style_bg_color(scr, lv_color_black(), 0);
    lv_indev_set_long_press_time(lv_indev_get_next(NULL), 300);
    tileview = lv_tileview_create(scr);
    lv_obj_set_style_bg_color(tileview, lv_color_black(), 0);
    lv_obj_set_scrollbar_mode(tileview, LV_SCROLLBAR_MODE_OFF);
    home_tile = lv_tileview_add_tile(tileview, 0, 0, LV_DIR_RIGHT);
    lv_obj_add_event_cb(home_tile, touch_cb, LV_EVENT_ALL, NULL);

    face_img = lv_image_create(home_tile);
    lv_obj_align(face_img, LV_ALIGN_CENTER, 0, -50);

    caption = lv_label_create(home_tile);
    lv_obj_set_width(caption, 330);  // stays inside the round edge
    lv_label_set_long_mode(caption, LV_LABEL_LONG_WRAP);
    lv_obj_set_style_text_align(caption, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_color(caption, lv_color_hex(0xF4EEF6), 0);
    lv_obj_set_style_text_font(caption, &lv_font_montserrat_20, 0);
    lv_obj_align(caption, LV_ALIGN_CENTER, 0, 130);
    widgets_init(tileview, home_tile, cfg_url, cfg_token, touch_cb, &last_activity_us);
    bsp_display_unlock();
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

static void wifi_cb(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == WIFI_EVENT && (id == WIFI_EVENT_STA_START || id == WIFI_EVENT_STA_DISCONNECTED)) {
        xEventGroupClearBits(wifi_events, 1);
        esp_wifi_connect();
    } else if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP) {
        xEventGroupSetBits(wifi_events, 1);
    }
}

static void wifi_init(void)
{
    // shortcut: Wi-Fi is set over USB from the desktop app; phone setup over Bluetooth comes later.
    wifi_events = xEventGroupCreate();
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_cb, NULL);
    esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_cb, NULL);
    wifi_config_t wc = {0};
    strlcpy((char *)wc.sta.ssid, cfg_ssid, sizeof(wc.sta.ssid));
    strlcpy((char *)wc.sta.password, cfg_pass, sizeof(wc.sta.password));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wc));
    ESP_ERROR_CHECK(esp_wifi_start());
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
static char brain_url[200], brain_auth[100];

static void brain_reset(void)
{
    if (brain) esp_http_client_cleanup(brain);
    brain = NULL;
}

// Starts a POST to /odie/talk; len < 0 streams the body in chunks of unknown total length.
static esp_http_client_handle_t brain_open(int len)
{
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
    if (esp_http_client_open(brain, len) != ESP_OK) {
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
    vTaskDelete(NULL);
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
            if (cJSON_IsNumber(volume) && volume->valueint >= 0 && volume->valueint <= 100) esp_codec_dev_set_out_vol(spk, volume->valueint);
            show(face_index(face ? face : ""), reply_text);
            cJSON_Delete(o);
            any = true;
        } else {
            for (uint32_t left = len; left;) {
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
    if (reply_volume >= 0 && reply_volume <= 100) esp_codec_dev_set_out_vol(spk, reply_volume);

    // Stream the WAV to the speaker, skipping its header up to the "data" chunk.
    static uint8_t buf[CHUNK];
    bool in_data = false;
    int n;
    while ((n = esp_http_client_read(h, (char *)buf, sizeof(buf))) > 0) {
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

static void update_task(void *arg)
{
    vTaskDelay(pdMS_TO_TICKS(60 * 1000));  // let Wi-Fi and the first question settle
    for (;;) {
        int latest = latest_build(), wait = seconds_to_midnight();
        ESP_LOGI(TAG, "build %d, newest published %d, midnight in %d s", my_build(), latest, wait);
        if (latest > my_build()) {
            if (wait > 0) vTaskDelay(pdMS_TO_TICKS(wait * 1000LL));  // the rest of the day as usual
            while (holding || esp_timer_get_time() - last_talk_us < 2LL * 60 * 1000000) vTaskDelay(pdMS_TO_TICKS(5000));
            updating = true;
            install_update(latest);
            updating = false;
        }
        vTaskDelay(pdMS_TO_TICKS(6 * 3600 * 1000));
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
    if (esp_http_client_open(h, strlen(body)) == ESP_OK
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

static void screen_task(void *arg)
{
    int level = 100;
    for (;;) {
        int64_t idle = esp_timer_get_time() - last_activity_us;
        int want = (holding || idle < 30LL * 1000000) ? 100 : idle < 120LL * 1000000 ? 20 : 0;
        if (want != level) {
            bsp_display_lock(0);
            bsp_display_brightness_set(want);
            bsp_display_unlock();
            level = want;
        }
        vTaskDelay(pdMS_TO_TICKS(250));
    }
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

static void talk_task(void *arg)
{
    esp_codec_dev_handle_t spk = bsp_audio_codec_speaker_init();
    esp_codec_dev_handle_t mic = bsp_audio_codec_microphone_init();
    esp_codec_dev_sample_info_t fs = {.sample_rate = RATE, .channel = 1, .bits_per_sample = 16};
    esp_codec_dev_open(spk, &fs);
    esp_codec_dev_open(mic, &fs);
    esp_codec_dev_set_out_vol(spk, 75);
    esp_codec_dev_set_in_gain(mic, 30.0);  // tune on the real board if speech is too quiet or clips

    rec = heap_caps_malloc(MAX_REC, MALLOC_CAP_SPIRAM);
    up_done = xSemaphoreCreateBinary();
    assert(rec && up_done);
    if (!cfg_ssid[0]) {
        show(F_NEUTRAL, "Plug me into your PC and open the Morph desktop app to set up Wi-Fi");
        vTaskDelete(NULL);
    }
    show(F_NEUTRAL, "Connecting to Wi-Fi...");
    // Keeps trying, but says so after 20 s instead of looking stuck (usually a wrong password).
    esp_ota_img_states_t ota_state = ESP_OTA_IMG_VALID;
    esp_ota_get_state_partition(esp_ota_get_running_partition(), &ota_state);
    bool just_updated = ota_state == ESP_OTA_IMG_PENDING_VERIFY;
    for (int tries = 1; !(xEventGroupWaitBits(wifi_events, 1, pdFALSE, pdTRUE, pdMS_TO_TICKS(20000)) & 1); tries++) {
        // A new build that can't get online in a minute goes back to the one that could.
        if (just_updated && tries >= 3) esp_ota_mark_app_invalid_rollback_and_reboot();
        char msg[120];
        snprintf(msg, sizeof(msg), "Can't join %s.\nCheck the Wi-Fi name and password in the desktop app.", cfg_ssid);
        show(F_CONFUSED, msg);
    }
    if (just_updated) esp_ota_mark_app_valid_cancel_rollback();
    xTaskCreatePinnedToCore(update_task, "update", 8192, NULL, 3, NULL, 0);
    if (!cfg_token[0]) link_device();
    else if (just_updated) {
        static char msg[80];
        snprintf(msg, sizeof(msg), "I updated myself to build %d.\nSay \"Hey Morpheus\" or hold the screen", my_build());
        show(F_PROUD, msg);
    } else show(F_NEUTRAL, "Say \"Hey Morpheus\" or hold the screen");

    static int16_t ear[CHUNK / 2];
    bool can_wake = wake_init();
    int room = 100;  // how loud the room is when nobody's talking to Morpheus
    for (;;) {
        bool hands_free = false;
        if (!can_wake) xSemaphoreTake(press_sem, portMAX_DELAY);
        else while (!hands_free && xSemaphoreTake(press_sem, 0) != pdTRUE) {
            esp_codec_dev_read(mic, ear, CHUNK);
            room += (loudness(ear, CHUNK / 2) - room) / 32;
            hands_free = wake_heard(ear, CHUNK / 2) && !updating;
        }
        last_activity_us = esp_timer_get_time();
        last_talk_us = esp_timer_get_time();
        if (updating) {
            show(F_THINKING, "Installing an update, one moment...");
            continue;
        }
        widgets_showing(showing, sizeof(showing));
        if (showing[0]) widgets_go_home();  // Morpheus listens on its own page, then slides back
        show(F_LISTENING, "Listening...");
        chirp(spk, 660, 990);
        rec_len = 0;
        rec_done = false;
        // Hands-free, nothing is sent until someone really speaks, so waking by mistake shares nothing.
        bool sending = !hands_free;
        if (sending) xTaskCreatePinnedToCore(upload_task, "upload", 8192, NULL, 4, NULL, 0);
        int len = 0, quiet_ms = 0, heard_ms = 0;
        bool spoke = false;
        while ((hands_free || holding) && len + CHUNK <= MAX_REC) {
            esp_codec_dev_read(mic, rec + len, CHUNK);
            if (hands_free) {
                bool loud = loudness((const int16_t *)(rec + len), CHUNK / 2) > room * 2 + 60 && heard_ms > 400;  // past its own chirp
                heard_ms += HEAR_MS;
                spoke |= loud;
                quiet_ms = loud ? 0 : quiet_ms + HEAR_MS;
                if (quiet_ms >= (spoke ? PAUSE_MS : START_MS)) break;
            }
            len += CHUNK;
            rec_len = len;
            if (spoke && !sending) {
                sending = true;
                xTaskCreatePinnedToCore(upload_task, "upload", 8192, NULL, 4, NULL, 0);
            }
        }
        if (!sending) {  // woken by mistake, or nothing was asked
            show(F_NEUTRAL, "I didn't hear a question");
            wake_reset();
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
            wake_reset();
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
        if (!play_reply(h, spk)) brain_reset();
        widgets_refresh();  // Morpheus may have just made, changed or removed one
        if (reply_widget[0]) widgets_show(reply_widget);
        else if (showing[0]) widgets_show(showing);
        last_talk_us = esp_timer_get_time();
        xSemaphoreTake(press_sem, 0);  // ignore taps made while Morpheus was talking
        wake_reset();                  // and what the microphones heard of its own voice
    }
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
    press_sem = xSemaphoreCreateBinary();
    ui_init();
    xTaskCreate(usb_task, "usb", 4096, NULL, 3, NULL);
    xTaskCreate(screen_task, "screen", 3072, NULL, 2, NULL);
    if (cfg_ssid[0]) wifi_init();
    xTaskCreatePinnedToCore(talk_task, "talk", 12288, NULL, 5, NULL, 1);
    ESP_LOGI(TAG, "Morpheus ready");
}
