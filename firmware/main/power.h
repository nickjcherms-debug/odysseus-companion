// The battery and power chip (AXP2101). Register settings are the ones xiaozhi-esp32 (MIT) uses on this board.
#pragma once
#include <stdbool.h>

bool power_init(void);  // false if the chip doesn't answer (no battery features then)
bool power_read(int *percent, bool *charging, bool *on_battery);
void power_off(void);
