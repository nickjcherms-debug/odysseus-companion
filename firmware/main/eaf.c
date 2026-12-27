#include "eaf.h"
#include <stdlib.h>
#include <string.h>

static uint32_t u32(const uint8_t *p) { return p[0] | p[1] << 8 | p[2] << 16 | (uint32_t)p[3] << 24; }
static uint16_t u16(const uint8_t *p) { return p[0] | p[1] << 8; }

bool eaf_open(eaf_t *e, const uint8_t *d, size_t len)
{
    if (len < 16 || d[0] != 0x89 || memcmp(d + 1, "EAF", 3)) return false;
    uint32_t n = u32(d + 4);
    if (n == 0 || n > 1000 || 16 + (size_t)n * 8 > len) return false;
    *e = (eaf_t){d, len, n};
    return true;
}

bool eaf_draw(const eaf_t *e, uint32_t i, uint16_t *dst, int size)
{
    static uint8_t *px;  // one decoded frame of palette indexes (58 KB; external memory on the device)
    if (i >= e->frames) return false;
    if (!px && !(px = malloc(240 * 240))) return false;
    const uint8_t *d = e->data;
    size_t base = 16 + (size_t)e->frames * 8, off = base + u32(d + 16 + i * 8 + 4);
    if (off + 20 > e->len || u16(d + off) != 0x5A5A || memcmp(d + off + 2, "_S", 2)) return false;
    const uint8_t *f = d + off + 2;
    int bits = f[9], w = u16(f + 10), h = u16(f + 12), blocks = u16(f + 14);
    if (bits != 8 || w != 240 || h != 240 || blocks == 0 || blocks > 64) return false;
    size_t pal = off + 2 + 18 + (size_t)blocks * 4, cur = pal + 256 * 4;
    if (cur > e->len) return false;
    uint16_t rgb[256];
    for (int c = 0; c < 256; c++) {
        const uint8_t *p = d + pal + c * 4;  // blue, green, red, alpha
        rgb[c] = (uint16_t)((p[2] >> 3) << 11 | (p[1] >> 2) << 5 | p[0] >> 3);
    }
    size_t n = 0;
    for (int b = 0; b < blocks; b++) {
        size_t blen = u32(f + 18 + b * 4);
        if (!blen || cur + blen > e->len || d[cur] != 0) return false;  // only run-length blocks
        for (size_t j = cur + 1; j + 1 < cur + blen; j += 2) {
            uint8_t count = d[j], v = d[j + 1];
            if (n + count > 240 * 240) return false;
            memset(px + n, v, count);
            n += count;
        }
        cur += blen;
    }
    if (n != 240 * 240) return false;
    for (int y = 0; y < size; y++) {
        const uint8_t *row = px + (y * 240 / size) * 240;
        uint16_t *out = dst + y * size;
        for (int x = 0; x < size; x++) out[x] = rgb[row[x * 240 / size]];
    }
    return true;
}
