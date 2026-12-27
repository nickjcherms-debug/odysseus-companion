/* Morpheus' faces in place of the SDK's avatar (its muse_pixel.h interface). Drawn for Morpheus; nothing of Meta's art. */
#include "muse_pixel.h"
#include <math.h>
#include "morpheus_faces.h"

static const struct { const uint16_t *pal; const uint8_t *px; uint32_t accent; } FACES[MUSE_MODE_COUNT] = {
    [MUSE_MODE_BOOT] = {PAL_NEUTRAL, IMG_NEUTRAL, 0xFF4FA3},
    [MUSE_MODE_IDLE] = {PAL_NEUTRAL, IMG_NEUTRAL, 0xFF4FA3},
    [MUSE_MODE_LISTENING] = {PAL_LISTENING, IMG_LISTENING, 0xFF4FA3},
    [MUSE_MODE_THINKING] = {PAL_THINKING, IMG_THINKING, 0xC9A7FF},
    [MUSE_MODE_SPEAKING] = {PAL_HAPPY, IMG_HAPPY, 0xFF8AC4},
    [MUSE_MODE_ERROR] = {PAL_CONFUSED, IMG_CONFUSED, 0xFFB35C},
    [MUSE_MODE_OFF] = {PAL_NEUTRAL, IMG_NEUTRAL, 0x5A4A60},
};
static int s_size = FACE_PX, s_mode, s_bob;

uint32_t muse_pixel_accent(muse_mode_t mode) { return FACES[(unsigned)mode < MUSE_MODE_COUNT ? mode : MUSE_MODE_IDLE].accent; }

void muse_pixel_set_size(int px) { s_size = px > MUSE_PIXEL_MAX_PX ? MUSE_PIXEL_MAX_PX : px; }

void muse_pixel_render(const muse_pose_t *p)
{
    s_mode = (unsigned)p->mode < MUSE_MODE_COUNT ? p->mode : MUSE_MODE_IDLE;
    if (p->happy > 0.2f && s_mode == MUSE_MODE_IDLE) s_mode = MUSE_MODE_SPEAKING;  // petted: the happy face
    s_bob = (int)lroundf(4 * sinf(p->t * 1.6f) - 7 * p->level);  // floats gently, and lifts with the voice
}

void muse_pixel_scale(uint16_t *dst, int stride_px, int x0, int x1, int y0, int y1)
{
    const uint16_t *pal = FACES[s_mode].pal;
    for (int y = y0; y <= y1; y++, dst += stride_px) {
        int sy = s_size > 0 ? y * FACE_PX / s_size - s_bob : -1;
        const uint8_t *row = sy >= 0 && sy < FACE_PX ? FACES[s_mode].px + sy * FACE_PX : NULL;
        for (int x = x0; x <= x1; x++) {
            int sx = s_size > 0 ? x * FACE_PX / s_size : FACE_PX;
            dst[x - x0] = row && sx < FACE_PX ? pal[row[sx]] : 0;
        }
    }
}
