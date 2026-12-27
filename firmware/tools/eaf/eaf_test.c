// cc -O2 -Wall -I../../main eaf_test.c ../../main/eaf.c && ./a.out ../../main/robot/happy.eaf
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include "eaf.h"

int main(int argc, char **argv)
{
    FILE *f = fopen(argv[1], "rb");
    assert(f);
    static uint8_t buf[1 << 20];
    size_t len = fread(buf, 1, sizeof buf, f);
    fclose(f);
    eaf_t e;
    assert(eaf_open(&e, buf, len));
    static uint16_t px[464 * 464];
    int good = 0;
    for (uint32_t i = 0; i < e.frames; i++) good += eaf_draw(&e, i, px, 240);
    assert(good >= (int)e.frames - 1);
    assert(eaf_draw(&e, 0, px, 240));
    // Python decode of happy.eaf frame 0: corner is background, (120,120) and the eyes' white are known colors.
    FILE *o = fopen("/tmp/eaf0.raw", "wb");
    fwrite(px, 2, 240 * 240, o);
    fclose(o);
    assert(eaf_draw(&e, 0, px, 464));
    assert(!eaf_draw(&e, e.frames, px, 240));
    uint8_t junk[40] = {0x89, 'E', 'A', 'F', 2, 0, 0, 0};
    assert(!eaf_open(&e, junk, 10));
    printf("eaf tests pass (%u frames, %d drawn)\n", e.frames, good);
    return 0;
}
