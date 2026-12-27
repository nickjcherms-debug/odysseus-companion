// Morpheus's ears and voice. One task owns the microphones and the wake word. While Morpheus speaks,
// the board's echo reference lets it cancel its own voice, so "Hey Morpheus" still works and stops it.
// Echo cancelling comes from Espressif's ESP-SR; the duplex sound setup is adapted from xiaozhi-esp32 (MIT).
#pragma once
#include <stdbool.h>
#include "esp_codec_dev.h"

esp_codec_dev_handle_t audio_start(void);  // starts listening; returns the speaker
bool ear_woke(int wait_ms);                // true once after "Hey Morpheus"
#define EAR_DEAF -2                          // ear_read: the microphones have stopped sending sound
int ear_read(int16_t *pcm, int n);         // n samples of what you're saying: 1 voice in them, 0 none, -1 can't tell
void ear_record(bool on);                  // collect what you say for ear_read (off: nothing is kept)
void ear_speaking(bool on);                // Morpheus is talking: cancel its echo, and let "Hey Morpheus" stop it
void ear_sleep(bool on);                   // carry mode: microphones and speaker off, then on again
void ear_reset(void);                      // forget what the wake word heard
int ear_room(void);                        // how loud the room is when nobody's talking to Morpheus
bool ear_cancels_echo(void);
extern volatile bool stop_talking;         // set by the wake word or a tap while Morpheus talks
