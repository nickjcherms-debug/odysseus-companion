// Odie, step 1: hold the screen to talk, let go to send.
// The Worker (/odie/talk) turns speech into a Claude reply and streams back speech.
// Board: Waveshare ESP32-S3-Touch-AMOLED-1.75C (its BSP drives screen, touch, mics, speaker).

#include <string.h>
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
#include "nvs_flash.h"
#include "bsp/esp-bsp.h"
#include "esp_codec_dev.h"
#include "lvgl.h"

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

// ---- UI --------------------------------------------------------------------
static lv_obj_t *face_img, *caption;
static volatile bool holding;
static SemaphoreHandle_t press_sem;

static void show(int face, const char *text)
{
    bsp_display_lock(0);
    lv_image_set_src(face_img, &faces[face]);
    lv_label_set_text(caption, text);
    bsp_display_unlock();
}

static void touch_cb(lv_event_t *e)
{
    lv_event_code_t code = lv_event_get_code(e);
    if (code == LV_EVENT_PRESSED) {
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
    lv_obj_set_clickable(scr, true);
    lv_obj_add_event_cb(scr, touch_cb, LV_EVENT_ALL, NULL);

    face_img = lv_image_create(scr);
    lv_obj_align(face_img, LV_ALIGN_CENTER, 0, -50);

    caption = lv_label_create(scr);
    lv_obj_set_width(caption, 330);  // stays inside the round edge
    lv_label_set_long_mode(caption, LV_LABEL_LONG_WRAP);
    lv_obj_set_style_text_align(caption, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_color(caption, lv_color_hex(0xF4EEF6), 0);
    lv_obj_set_style_text_font(caption, &lv_font_montserrat_20, 0);
    lv_obj_align(caption, LV_ALIGN_CENTER, 0, 130);
    bsp_display_unlock();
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
    // shortcut: Wi-Fi is set in menuconfig; move to phone-app setup over Bluetooth in step 3.
    wifi_events = xEventGroupCreate();
    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    esp_netif_create_default_wifi_sta();
    wifi_init_config_t cfg = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&cfg));
    esp_event_handler_register(WIFI_EVENT, ESP_EVENT_ANY_ID, wifi_cb, NULL);
    esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_cb, NULL);
    wifi_config_t wc = {0};
    strlcpy((char *)wc.sta.ssid, CONFIG_ODIE_WIFI_SSID, sizeof(wc.sta.ssid));
    strlcpy((char *)wc.sta.password, CONFIG_ODIE_WIFI_PASSWORD, sizeof(wc.sta.password));
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    ESP_ERROR_CHECK(esp_wifi_set_config(WIFI_IF_STA, &wc));
    ESP_ERROR_CHECK(esp_wifi_start());
}

// ---- talking to the Worker -------------------------------------------------
static char reply_face[16];
static char reply_text[512];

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
        if (!strcasecmp(e->header_key, "x-odie-text")) url_decode(reply_text, e->header_value, sizeof(reply_text));
    }
    return ESP_OK;
}

static int face_index(const char *name)
{
    for (int i = 0; i < F_COUNT; i++) if (!strcmp(name, face_names[i])) return i;
    return F_NEUTRAL;
}

// Sends the recording, shows the reply, plays the spoken answer as it streams in.
static void ask_worker(const uint8_t *pcm, int len, esp_codec_dev_handle_t spk)
{
    reply_face[0] = reply_text[0] = 0;
    esp_http_client_config_t cfg = {
        .url = CONFIG_ODIE_URL "/odie/talk",
        .method = HTTP_METHOD_POST,
        .crt_bundle_attach = esp_crt_bundle_attach,
        .event_handler = http_cb,
        .timeout_ms = 30000,
        .buffer_size = 2048,
    };
    esp_http_client_handle_t h = esp_http_client_init(&cfg);
    esp_http_client_set_header(h, "Authorization", "Bearer " CONFIG_ODIE_TOKEN);
    esp_http_client_set_header(h, "Content-Type", "application/octet-stream");

    if (esp_http_client_open(h, len) != ESP_OK) {
        show(F_CONFUSED, "Can't reach my brain. Is Wi-Fi up?");
        goto done;
    }
    for (int sent = 0; sent < len;) {
        int n = esp_http_client_write(h, (const char *)pcm + sent, len - sent);
        if (n <= 0) { show(F_CONFUSED, "Lost the connection. Try again?"); goto done; }
        sent += n;
    }
    esp_http_client_fetch_headers(h);
    int status = esp_http_client_get_status_code(h);
    if (status != 200) {
        static char msg[64];
        snprintf(msg, sizeof(msg), status == 401 ? "My device token is wrong." : "Brain error %d. Try again?", status);
        show(F_CONFUSED, msg);
        goto done;
    }
    show(face_index(reply_face), reply_text);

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
done:
    esp_http_client_cleanup(h);
}

static void talk_task(void *arg)
{
    esp_codec_dev_handle_t spk = bsp_audio_codec_speaker_init();
    esp_codec_dev_handle_t mic = bsp_audio_codec_microphone_init();
    esp_codec_dev_sample_info_t fs = {.sample_rate = RATE, .channel = 1, .bits_per_sample = 16};
    esp_codec_dev_open(spk, &fs);
    esp_codec_dev_open(mic, &fs);
    esp_codec_dev_set_out_vol(spk, 75);
    esp_codec_dev_set_in_gain(mic, 30.0);  // tune on the real board if speech is too quiet or clips

    uint8_t *rec = heap_caps_malloc(MAX_REC, MALLOC_CAP_SPIRAM);
    assert(rec);
    show(F_NEUTRAL, "Connecting to Wi-Fi...");
    xEventGroupWaitBits(wifi_events, 1, pdFALSE, pdTRUE, portMAX_DELAY);
    show(F_NEUTRAL, "Hold the screen to talk");

    for (;;) {
        xSemaphoreTake(press_sem, portMAX_DELAY);
        show(F_LISTENING, "Listening...");
        int len = 0;
        while (holding && len + CHUNK <= MAX_REC) {
            esp_codec_dev_read(mic, rec + len, CHUNK);
            len += CHUNK;
        }
        if (len < MIN_REC) {
            show(F_NEUTRAL, "Hold the screen while you talk");
            continue;
        }
        show(F_THINKING, "Thinking...");
        ask_worker(rec, len, spk);
        xSemaphoreTake(press_sem, 0);  // ignore taps made while Odie was talking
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

    press_sem = xSemaphoreCreateBinary();
    ui_init();
    wifi_init();
    xTaskCreatePinnedToCore(talk_task, "talk", 8192, NULL, 5, NULL, 1);
    ESP_LOGI(TAG, "Odie ready");
}
