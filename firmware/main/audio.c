// See audio.h. Pins and codec settings are the board's own (Waveshare ESP32-S3-Touch-AMOLED-1.75C); the duplex
// setup with the echo reference on TDM slot 1 follows xiaozhi-esp32's BoxAudioCodec (MIT License,
// Copyright (c) 2025 Shenzhen Xinzhi Future Technology Co., Ltd. and contributors).
#include "audio.h"
#include <string.h>
#include <stdlib.h>
#include "freertos/FreeRTOS.h"
#include "freertos/stream_buffer.h"
#include "freertos/idf_additions.h"
#include "freertos/semphr.h"
#include "esp_log.h"
#include "esp_heap_caps.h"
#include "driver/i2s_std.h"
#include "driver/i2s_tdm.h"
#include "esp_codec_dev_defaults.h"
#include "bsp/esp-bsp.h"
#include "esp_afe_sr_models.h"
#include "wake.h"

static const char *TAG = "ear";
#define RATE 16000

volatile bool stop_talking;
static esp_codec_dev_handle_t mic;
static const esp_afe_sr_iface_t *afe;
static esp_afe_sr_data_t *afe_data;
static StreamBufferHandle_t heard;          // what you say while recording
static SemaphoreHandle_t woke;
static volatile bool recording, speaking, reset_wake, has_vad;
static volatile int voice = -1, room = 100;
static esp_codec_dev_handle_t speaker;
static SemaphoreHandle_t parked, unpark;    // carry mode: the reading task waits here while the microphones are off
static volatile bool resting;

static void codecs_on(void)
{
    esp_codec_dev_sample_info_t fs = {.bits_per_sample = 16, .channel = 1, .sample_rate = RATE};
    ESP_ERROR_CHECK(esp_codec_dev_open(speaker, &fs));
    // Slot 0 is your voice, slot 1 the speaker's own signal looped back (the echo reference).
    fs = (esp_codec_dev_sample_info_t){.bits_per_sample = 16, .channel = 4, .sample_rate = RATE,
                                       .channel_mask = ESP_CODEC_DEV_MAKE_CHANNEL_MASK(0) | ESP_CODEC_DEV_MAKE_CHANNEL_MASK(1)};
    ESP_ERROR_CHECK(esp_codec_dev_open(mic, &fs));
    esp_codec_dev_set_in_channel_gain(mic, ESP_CODEC_DEV_MAKE_CHANNEL_MASK(0), 30.0);  // as before; tune on the board
}

static void open_codecs(void)
{
    // xiaozhi's duplex setup: speaker on standard I2S, both microphone channels (voice, echo reference) on TDM.
    i2s_chan_handle_t tx, rx;
    i2s_chan_config_t chan = {.id = I2S_NUM_0, .role = I2S_ROLE_MASTER, .dma_desc_num = 6, .dma_frame_num = 240,
                              .auto_clear_after_cb = true};
    ESP_ERROR_CHECK(i2s_new_channel(&chan, &tx, &rx));
    i2s_std_config_t std = {
        .clk_cfg = {.sample_rate_hz = RATE, .clk_src = I2S_CLK_SRC_DEFAULT, .mclk_multiple = I2S_MCLK_MULTIPLE_256},
        .slot_cfg = {.data_bit_width = I2S_DATA_BIT_WIDTH_16BIT, .slot_bit_width = I2S_SLOT_BIT_WIDTH_AUTO,
                     .slot_mode = I2S_SLOT_MODE_STEREO, .slot_mask = I2S_STD_SLOT_BOTH, .ws_width = I2S_DATA_BIT_WIDTH_16BIT,
                     .bit_shift = true, .left_align = true},
        .gpio_cfg = {.mclk = BSP_I2S_MCLK, .bclk = BSP_I2S_SCLK, .ws = BSP_I2S_LCLK, .dout = BSP_I2S_DOUT, .din = I2S_GPIO_UNUSED},
    };
    i2s_tdm_config_t tdm = {
        .clk_cfg = {.sample_rate_hz = RATE, .clk_src = I2S_CLK_SRC_DEFAULT, .mclk_multiple = I2S_MCLK_MULTIPLE_256, .bclk_div = 8},
        .slot_cfg = {.data_bit_width = I2S_DATA_BIT_WIDTH_16BIT, .slot_bit_width = I2S_SLOT_BIT_WIDTH_AUTO,
                     .slot_mode = I2S_SLOT_MODE_STEREO, .slot_mask = I2S_TDM_SLOT0 | I2S_TDM_SLOT1 | I2S_TDM_SLOT2 | I2S_TDM_SLOT3,
                     .ws_width = I2S_TDM_AUTO_WS_WIDTH, .bit_shift = true, .total_slot = I2S_TDM_AUTO_SLOT_NUM},
        .gpio_cfg = {.mclk = BSP_I2S_MCLK, .bclk = BSP_I2S_SCLK, .ws = BSP_I2S_LCLK, .dout = I2S_GPIO_UNUSED, .din = BSP_I2S_DSIN},
    };
    ESP_ERROR_CHECK(i2s_channel_init_std_mode(tx, &std));
    ESP_ERROR_CHECK(i2s_channel_init_tdm_mode(rx, &tdm));
    ESP_ERROR_CHECK(i2s_channel_enable(tx));
    ESP_ERROR_CHECK(i2s_channel_enable(rx));

    audio_codec_i2s_cfg_t i2s = {.port = I2S_NUM_0, .rx_handle = rx, .tx_handle = tx};
    const audio_codec_data_if_t *data = audio_codec_new_i2s_data(&i2s);
    audio_codec_i2c_cfg_t i2c = {.port = BSP_I2C_NUM, .addr = ES8311_CODEC_DEFAULT_ADDR, .bus_handle = bsp_i2c_get_handle()};
    es8311_codec_cfg_t out = {.ctrl_if = audio_codec_new_i2c_ctrl(&i2c), .gpio_if = audio_codec_new_gpio(),
                              .codec_mode = ESP_CODEC_DEV_WORK_MODE_DAC, .pa_pin = BSP_POWER_AMP_IO, .use_mclk = true,
                              .hw_gain = {.pa_voltage = 5.0, .codec_dac_voltage = 3.3}};
    esp_codec_dev_cfg_t dev = {.dev_type = ESP_CODEC_DEV_TYPE_OUT, .codec_if = es8311_codec_new(&out), .data_if = data};
    speaker = esp_codec_dev_new(&dev);
    i2c.addr = ES7210_CODEC_DEFAULT_ADDR;
    es7210_codec_cfg_t in = {.ctrl_if = audio_codec_new_i2c_ctrl(&i2c),
                             .mic_selected = ES7210_SEL_MIC1 | ES7210_SEL_MIC2 | ES7210_SEL_MIC3 | ES7210_SEL_MIC4};
    dev = (esp_codec_dev_cfg_t){.dev_type = ESP_CODEC_DEV_TYPE_IN, .codec_if = es7210_codec_new(&in), .data_if = data};
    mic = esp_codec_dev_new(&dev);
    assert(speaker && mic);
    codecs_on();
}

// Echo cancelling and voice detection. Without them (no memory) the plain microphone is used, as before this.
static void afe_start(void)
{
    for (int with_vad = 1; with_vad >= 0 && !afe_data; with_vad--) {
        afe_config_t *c = afe_config_init("MR", NULL, AFE_TYPE_FD, AFE_MODE_LOW_COST);
        if (!c) return;
        c->aec_init = true;
        c->aec_mode = AEC_MODE_FD_LOW_COST;
        c->aec_nlp_level = AEC_NLP_LEVEL_VERYAGGR;  // xiaozhi's setting for this board
        c->ns_init = false;
        c->wakenet_init = false;  // the wake word is Morpheus's own (wake.cc)
        c->vad_init = with_vad;
        c->vad_mode = VAD_MODE_0;
        c->vad_min_noise_ms = 100;
        afe = esp_afe_handle_from_config(c);
        afe_data = afe ? afe->create_from_config(c) : NULL;
        afe_config_free(c);
        has_vad = afe_data && with_vad;
    }
    if (afe_data) afe->disable_aec(afe_data);  // on only while Morpheus talks, so the wake word hears what it was trained on
    ESP_LOGI(TAG, "echo cancelling %s, voice detection %s", afe_data ? "on" : "unavailable", has_vad ? "on" : "off");
}

static void use(const int16_t *pcm, int n, int vad)
{
    if (reset_wake) {
        reset_wake = false;
        wake_reset();
    }
    long sum = 0;
    for (int i = 0; i < n; i++) sum += abs(pcm[i]);
    if (!recording && !speaking) room += ((int)(sum / n) - room) / 32;
    if (recording) {
        voice = vad;
        xStreamBufferSend(heard, pcm, n * 2, 0);  // if nobody reads in time, the oldest wait is what's lost: never blocks
    } else if (wake_heard(pcm, n)) {
        if (speaking) stop_talking = true;
        xSemaphoreGive(woke);
    }
}

static void feed_task(void *arg)
{
    const int n = afe_data ? afe->get_feed_chunksize(afe_data) : 512;
    int16_t *both = heap_caps_malloc(n * 2 * sizeof(int16_t), MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    int16_t *one = heap_caps_malloc(n * sizeof(int16_t), MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    assert(both && one);
    for (;;) {
        if (resting) {
            xSemaphoreGive(parked);
            xSemaphoreTake(unpark, portMAX_DELAY);
        }
        if (esp_codec_dev_read(mic, both, n * 2 * sizeof(int16_t)) != ESP_CODEC_DEV_OK) {
            vTaskDelay(pdMS_TO_TICKS(20));  // this task outranks the others: failing without a pause would stop them all
            continue;
        }
        if (afe_data) {
            afe->feed(afe_data, both);
            continue;
        }
        for (int i = 0; i < n; i++) one[i] = both[2 * i];
        use(one, n, -1);
    }
}

static void fetch_task(void *arg)
{
    bool cancelling = false;
    for (;;) {
        if (speaking != cancelling) {  // switched here, where the AFE is used, as xiaozhi does
            cancelling = speaking;
            if (cancelling) afe->enable_aec(afe_data); else afe->disable_aec(afe_data);
        }
        afe_fetch_result_t *r = afe->fetch_with_delay(afe_data, portMAX_DELAY);
        if (!r || r->ret_value == ESP_FAIL || !r->data) continue;
        use(r->data, r->data_size / 2, has_vad ? r->vad_state == VAD_SPEECH : -1);
    }
}

esp_codec_dev_handle_t audio_start(void)
{
    woke = xSemaphoreCreateBinary();
    heard = xStreamBufferCreateWithCaps(RATE * 2 * 2, 1, MALLOC_CAP_SPIRAM);  // two seconds of slack
    parked = xSemaphoreCreateBinary();
    unpark = xSemaphoreCreateBinary();
    assert(woke && heard && parked && unpark);
    open_codecs();
    if (!wake_init()) ESP_LOGW(TAG, "no wake word: hold the screen to talk");
    afe_start();
    // The wake word's model runs in whichever task uses the sound, so both get room for it. Their stacks live in
    // the big external memory, as xiaozhi's AFE task does, to leave the chip's own memory for Wi-Fi and Bluetooth.
    BaseType_t ok = xTaskCreatePinnedToCoreWithCaps(feed_task, "ear_feed", 12288, NULL, 6, NULL, 0, MALLOC_CAP_SPIRAM);
    if (afe_data) ok &= xTaskCreatePinnedToCoreWithCaps(fetch_task, "ear_fetch", 12288, NULL, 6, NULL, 1, MALLOC_CAP_SPIRAM);
    assert(ok == pdPASS);
    return speaker;
}

bool ear_woke(int wait_ms) { return xSemaphoreTake(woke, pdMS_TO_TICKS(wait_ms)) == pdTRUE; }

void ear_record(bool on)
{
    recording = on;
    if (on) xStreamBufferReset(heard);
    voice = -1;
}

int ear_read(int16_t *pcm, int n)
{
    for (size_t got = 0; got < n * 2;) {
        size_t more = xStreamBufferReceive(heard, (uint8_t *)pcm + got, n * 2 - got, pdMS_TO_TICKS(1500));
        if (!more) return EAR_DEAF;  // waiting for ever here left "Listening..." on the screen for good
        got += more;
    }
    return voice;
}

void ear_speaking(bool on)
{
    stop_talking = false;
    speaking = on;
}

void ear_sleep(bool on)
{
    if (on) {
        resting = true;
        xSemaphoreTake(parked, portMAX_DELAY);  // never close the microphones under a read
        esp_codec_dev_close(mic);
        esp_codec_dev_close(speaker);           // this also switches the speaker's amplifier off
    } else {
        codecs_on();
        resting = false;
        xSemaphoreGive(unpark);
        ear_reset();
    }
}

void ear_reset(void)
{
    reset_wake = true;
    xSemaphoreTake(woke, 0);
}

int ear_room(void) { return room; }
bool ear_cancels_echo(void) { return afe_data != NULL; }
