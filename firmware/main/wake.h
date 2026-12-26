// Listens for "Hey Morpheus" on the board itself (microWakeWord). Nothing it hears leaves the device.
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif
bool wake_init(void);                              // false if it can't run; holding the screen still works
bool wake_heard(const int16_t *pcm, size_t n);     // feed it 16 kHz sound; true once when it hears the phrase
void wake_reset(void);                             // forget what it heard, such as after Morpheus has spoken
#ifdef __cplusplus
}
#endif
