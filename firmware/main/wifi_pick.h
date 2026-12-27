// Choosing Wi-Fi on the round screen: a list of nearby networks, then the password on an on-screen keyboard.
#pragma once
#include <stdbool.h>

typedef struct {
    void (*pause)(void);                              // stop joining the saved network while scanning
    void (*resume)(void);                             // go back to the saved network (closed without choosing)
    bool (*join)(const char *ssid, const char *pass); // try one, waiting until it works or fails
    void (*save)(const char *ssid, const char *pass); // keep it in flash
} wifi_pick_ops_t;

void wifi_pick_init(const wifi_pick_ops_t *ops);
void wifi_pick_open(void);  // from any task or LVGL event
bool wifi_pick_showing(void);
void wifi_pick_close(void);     // back to the saved network; ignored while it is joining or looking
void wifi_pick_new_code(void);  // the phone's set-up code changed: this page covers the message that shows it
