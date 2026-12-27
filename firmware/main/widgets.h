// Widgets Morpheus built on request (see relay/src/odie.js cleanWidget), shown as swipe pages
// to the right of Morpheus's face, with up to two pinned readouts around the face.
#pragma once
#include <stdint.h>
#include "lvgl.h"

// tv: the screen's tileview; home: its first tile (Morpheus's face). url/token are read on each call,
// so a token saved after linking is picked up. talk_cb gets each page's touches (hold to talk).
void widgets_init(lv_obj_t *tv, lv_obj_t *home, const char *url, const char *token,
                  lv_event_cb_t talk_cb, volatile int64_t *last_activity_us);
void widgets_start(void);                // once Wi-Fi has joined: begins fetching the widgets
void widgets_refresh(void);              // fetch the list again soon (any task)
void widgets_showing(char *id, int cap); // id of the widget on screen, "" on Morpheus's face (any task)
void widgets_show(const char *id);       // slide to it now, or once it arrives (any task)
void widgets_go_home(void);              // back to Morpheus's face (any task)
