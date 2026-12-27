// Plays RIG-Omni's EAF expression animations (Apache 2.0): 240x240 frames, an 8-bit palette, run-length blocks.
// Format as in RIG-Omni's tools/analyze_eaf.py. Tested on a PC (tools/eaf).
#pragma once
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

typedef struct { const uint8_t *data; size_t len; uint32_t frames; } eaf_t;

bool eaf_open(eaf_t *e, const uint8_t *data, size_t len);
// Draws frame i scaled (nearest pixel) into a size x size RGB565 picture. false (dst untouched) for a frame it
// can't read, so the last good one stays on screen.
bool eaf_draw(const eaf_t *e, uint32_t i, uint16_t *dst, int size);
