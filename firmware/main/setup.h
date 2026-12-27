// Wi-Fi set-up from the Morph phone app over Bluetooth (Espressif's BluFi, encrypted with its DH key exchange).
// The phone must first send the 4-digit code shown on the screen, so nobody nearby can change the Wi-Fi.
// Once the new network works, the device restarts and leaves Bluetooth off.
#pragma once
#include <stdbool.h>

typedef void (*setup_save_fn)(const char *ssid, const char *pass);
void setup_start(setup_save_fn save);  // Wi-Fi must already be started (station mode); shows its own message
bool setup_running(void);
const char *setup_code(void);          // the 4 digits for the phone, "" before set-up has started
