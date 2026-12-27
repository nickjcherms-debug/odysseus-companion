#include "display.h"
#include "bsp/esp-bsp.h"
#include "bsp/display.h"
#include "bsp/touch.h"
#include "esp_attr.h"
#include "esp_heap_caps.h"
#include "esp_lcd_panel_io.h"
#include "esp_lcd_panel_ops.h"
#include "esp_lcd_touch.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"

#define W 466
#define H 466
#define ROWS 20  // two buffers of 466 x 20 pixels: 37 KB of internal RAM. 40 rows left too little for Wi-Fi and Bluetooth to start

static const char *TAG = "display";
static SemaphoreHandle_t lock, done;
static esp_lcd_panel_handle_t panel;
static esp_lcd_panel_io_handle_t io;
static esp_lcd_touch_handle_t touch;

bool display_lock(int timeout_ms)
{
    return xSemaphoreTakeRecursive(lock, timeout_ms ? pdMS_TO_TICKS(timeout_ms) : portMAX_DELAY) == pdTRUE;
}

void display_unlock(void) { xSemaphoreGiveRecursive(lock); }

// The panel takes windows that start on an even pixel and are an even number of pixels wide and tall.
static void rounder(lv_event_t *e)
{
    lv_area_t *a = lv_event_get_param(e);
    a->x1 &= ~1;
    a->y1 &= ~1;
    a->x2 |= 1;
    a->y2 |= 1;
}

static void flush(lv_display_t *d, const lv_area_t *a, uint8_t *px)
{
    lv_draw_sw_rgb565_swap(px, lv_area_get_size(a));  // the panel wants the high byte first
    xSemaphoreTake(done, portMAX_DELAY);  // the other buffer has finished going out
    esp_lcd_panel_draw_bitmap(panel, a->x1, a->y1, a->x2 + 1, a->y2 + 1, px);
    // LVGL may draw into the other buffer now; it comes back here (and waits) before touching this one again.
    lv_display_flush_ready(d);
}

// Runs in the SPI interrupt, which also runs while flash is busy (saving settings), so it must live in IRAM
// and call nothing that lives in flash: calling LVGL from here crashed the device (code 4).
static IRAM_ATTR bool sent(esp_lcd_panel_io_handle_t io, esp_lcd_panel_io_event_data_t *ev, void *ctx)
{
    BaseType_t woke = pdFALSE;
    xSemaphoreGiveFromISR(done, &woke);
    return woke == pdTRUE;
}

static void read_touch(lv_indev_t *in, lv_indev_data_t *data)
{
    static int failed;
    esp_lcd_touch_point_data_t p[1];
    uint8_t n = 0;
    // After a failed read the driver still holds the last finger position. Three in a row are let pass, so a hold isn't
    // cut short (as Espressif's adapter does); then the finger counts as lifted, or Morpheus would go on listening with nobody touching it.
    failed = esp_lcd_touch_read_data(touch) == ESP_OK ? 0 : failed + 1;
    if (failed <= 3 && esp_lcd_touch_get_data(touch, p, &n, 1) == ESP_OK && n > 0) {
        data->point.x = p[0].x;
        data->point.y = p[0].y;
        data->state = LV_INDEV_STATE_PRESSED;
    } else {
        data->state = LV_INDEV_STATE_RELEASED;
    }
}

static uint32_t tick_ms(void) { return (uint32_t)(esp_timer_get_time() / 1000); }

static void lvgl_task(void *arg)
{
    for (;;) {
        display_lock(0);
        uint32_t wait = lv_timer_handler();
        display_unlock();
        if (wait < 5) wait = 5;
        if (wait > 30) wait = 30;
        vTaskDelay(pdMS_TO_TICKS(wait));
    }
}

// Plain sleep in and out (0x10, 0x11). The driver's own esp_lcd_panel_disp_sleep goes further, into a standby that
// loses the picture and takes over a second to come back from.
void display_sleep(bool on)
{
    vTaskDelay(pdMS_TO_TICKS(20));  // the last piece of picture may still be on its way
    esp_lcd_panel_io_tx_param(io, 0x02 << 24 | (on ? 0x10 : 0x11) << 8, NULL, 0);
    vTaskDelay(pdMS_TO_TICKS(120));  // the panel needs this long either way
    if (!on) lv_obj_invalidate(lv_screen_active());
}

lv_display_t *display_start(void)
{
    lock = xSemaphoreCreateRecursiveMutex();
    done = xSemaphoreCreateBinary();
    xSemaphoreGive(done);
    const bsp_display_config_t pcfg = {.max_transfer_sz = W * ROWS * 2};
    ESP_ERROR_CHECK(bsp_display_new(&pcfg, &panel, &io));
    bsp_display_brightness_set(0);  // the panel starts at full brightness showing noise: a white flash. Lit after the first picture
    bsp_display_cfg_t tcfg = {.touch_flags = {.swap_xy = 0, .mirror_x = 1, .mirror_y = 1}};  // as the BSP sets it
    if (bsp_touch_new(&tcfg, &touch) != ESP_OK) ESP_LOGE(TAG, "no touch");

    lv_init();
    lv_tick_set_cb(tick_ms);
    lv_display_t *d = lv_display_create(W, H);
    size_t bytes = W * ROWS * 2;
    void *b1 = heap_caps_malloc(bytes, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    void *b2 = heap_caps_malloc(bytes, MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL);
    assert(b1 && b2);
    lv_display_set_color_format(d, LV_COLOR_FORMAT_RGB565);
    lv_display_set_buffers(d, b1, b2, bytes, LV_DISPLAY_RENDER_MODE_PARTIAL);
    lv_display_set_flush_cb(d, flush);
    lv_display_add_event_cb(d, rounder, LV_EVENT_INVALIDATE_AREA, NULL);
    const esp_lcd_panel_io_callbacks_t cbs = {.on_color_trans_done = sent};
    ESP_ERROR_CHECK(esp_lcd_panel_io_register_event_callbacks(io, &cbs, NULL));

    if (touch) {
        lv_indev_t *in = lv_indev_create();
        lv_indev_set_type(in, LV_INDEV_TYPE_POINTER);
        lv_indev_set_read_cb(in, read_touch);
        lv_indev_set_display(in, d);
    }
    xTaskCreatePinnedToCore(lvgl_task, "lvgl", 8192, NULL, 4, NULL, 1);
    ESP_LOGI(TAG, "display started");
    return d;
}
