// The app list and the Settings page. The BOOT button opens the list, and goes back to Morpheus from anywhere else.
#pragma once
#include <stdbool.h>
#include <stdint.h>

typedef struct {
    const char *ssid, *face, *aod;  // face and aod as watch.c names them
    bool online, linked, bluetooth, wake, carry, charging;
    int bright, volume, battery, build;  // battery -1: no power chip
} settings_state_t;

enum { SET_BRIGHT, SET_VOLUME, SET_WAKE, SET_CARRY, SET_FACE_NEXT, SET_AOD_NEXT, SET_WIFI, SET_BLUETOOTH, SET_UNLINK,
       SET_UPDATE, SET_RESTART, GO_HOME, GO_TIMERS, GO_TABLE };

typedef struct {
    void (*state)(settings_state_t *s);
    void (*act)(int what, int value);  // from the LVGL task
    bool (*wake_screen)(void);         // a button press: true if the screen was dark, so the press only lights it
    bool (*at_home)(void);
} settings_ops_t;

void settings_init(const settings_ops_t *ops);  // with the display locked, before anything that must cover it (ringing)
