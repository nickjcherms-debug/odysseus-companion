// The Table life counter page (game rules in game.c). The device keeps the game; it sends each change to the
// Worker and takes the phone's and players' links' changes from it.
#pragma once
#include <stdbool.h>
#include <stdint.h>
#include "cJSON.h"
#include "lvgl.h"
#include "esp_codec_dev.h"

void table_ui(lv_obj_t *tileview, lv_event_cb_t talk_cb, volatile int64_t *last_activity_us);  // with the display locked
void table_start(esp_codec_dev_handle_t spk, const char *url, const char *token);
void table_apply(const cJSON *device);  // device.table: actions from a spoken answer
bool table_showing(void);
bool table_in_use(void);                // a game changed in the last half hour: stay awake for the players' links
bool table_take_reply(void);            // true once after a game change: call at the wake to clear, then after the answer
void table_show(void);
