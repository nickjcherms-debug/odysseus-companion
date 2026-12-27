// Watch features that need no phone: the time (internet time, kept by the board's clock chip when offline), timers,
// alarms and a stopwatch that ring here, three clock faces with a dim always-on clock, and steps.
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "cJSON.h"
#include "lvgl.h"
#include "esp_codec_dev.h"

extern volatile bool talking_back;  // main.c: Morpheus is speaking, so ringing waits

void watch_ui(lv_obj_t *tileview, lv_obj_t *home_tile);  // with the display locked
void watch_start(esp_codec_dev_handle_t spk);
void watch_apply(const cJSON *d);                          // timer, alarm, cancel, ring, face, aod, utc_offset
int watch_screen(int64_t idle_us, int want, bool plugged); // the brightness to use; shows the clock when it should
bool watch_ringing(void);                                  // light the screen, so Stop and Snooze can be seen
bool watch_due(void);                                      // something should ring now
void watch_carry(bool on);                                 // carry mode reads the motion chip itself, with watch_motion
int watch_motion(int ms);                                  // one reading, ms after the last; how long until the next
bool watch_waiting(void);                                  // something is set to ring, or ringing: don't switch off
void watch_status(char *out, size_t n);                    // JSON fields for the check-in, starting with a comma
const char *watch_face_name(void);          // morpheus, digital, analog or robot
const char *watch_aod_name(void);           // charging, always or never
int watch_face(void);                       // 1 when the owner picked the robot eyes for home
void watch_on_gesture(void (*cb)(int));     // G_PICKUP, G_FACE_DOWN, G_FACE_UP, G_SHAKE (gesture.h), from the motion task
void watch_touched(void);                   // the screen was touched: learn which way is up
