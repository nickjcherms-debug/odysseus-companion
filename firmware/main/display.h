// The round screen and its touch, driven directly: LVGL draws into two small buffers in internal RAM and
// esp_lcd sends each one to the panel, which hands it back when the transfer is done.
#pragma once
#include <stdbool.h>
#include "lvgl.h"

lv_display_t *display_start(void);  // panel, touch, LVGL and its task
bool display_lock(int timeout_ms);  // every LVGL call outside the LVGL task goes between these (recursive; 0 waits forever)
void display_unlock(void);
void display_sleep(bool on);        // the panel itself, for carry mode; with the display locked
