// cc -O2 -Wall -I../../main gesture_test.c ../../main/gesture.c -lm && ./a.out
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include "gesture.h"

static gesture_t g;
static int32_t t;
static int count[5];
static void feed(int x, int y, int z, int ms)
{
    for (int end = t + ms; t < end; t += 20) count[gesture_feed(&g, x, y, z, t)]++;
}
static void reset(void) { for (int i = 0; i < 5; i++) count[i] = 0; }

int main(void)
{
    gesture_init(&g);
    feed(0, 0, 1000, 3000);            // on the table, screen up
    assert(count[G_PICKUP] == 0 && count[G_FACE_DOWN] == 0);
    for (int i = 0; i < 20; i++) feed(400 * (i % 2 ? 1 : -1), 300, 900, 40);  // picked up
    assert(count[G_PICKUP] == 1);
    reset();
    feed(0, 0, 1000, 4000);            // set down again: still, no new event
    assert(count[G_PICKUP] == 0);

    reset();
    feed(0, 0, -1000, 1000);           // turned over, not yet long enough
    assert(count[G_FACE_DOWN] == 0);
    feed(0, 0, -1000, 1500);
    assert(count[G_FACE_DOWN] == 1);
    feed(0, 0, -1000, 3000);
    assert(count[G_FACE_DOWN] == 1);   // once
    feed(0, 0, 1000, 1000);
    assert(count[G_FACE_UP] == 1);

    reset();
    feed(0, 0, 1000, 3000);
    for (int i = 0; i < 6; i++) { feed(2600, 0, 1000, 60); feed(-2600, 0, 1000, 60); }  // shaken
    assert(count[G_SHAKE] == 1);

    reset();
    feed(0, 0, 1000, 3000);
    for (int i = 0; i < 200; i++) feed((int)(150 * sinf(i)), 0, 1000 + (int)(100 * cosf(i)), 20);  // walking around with it
    assert(count[G_SHAKE] == 0 && count[G_FACE_DOWN] == 0);

    reset();                            // a board mounted the other way: learned from a touch
    gesture_init(&g);
    t = 0;
    feed(0, 0, -1000, 2000);
    assert(count[G_FACE_DOWN] == 1);    // before learning it looks face down
    feed(0, 0, 1000, 1000);             // (turned over)
    reset();
    feed(0, 0, -1000, 500);
    gesture_learn_up(&g);               // touched while z is negative: that's screen up
    feed(0, 0, -1000, 3000);
    assert(count[G_FACE_DOWN] == 0);
    feed(0, 0, 1000, 2000);
    assert(count[G_FACE_DOWN] == 1);

    puts("gesture tests pass");
    return 0;
}
