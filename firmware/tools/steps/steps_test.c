// Checks the step counter on a computer: cc -O2 -I../../main steps_test.c ../../main/steps.c -lm && ./a.out
#include <assert.h>
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include "steps.h"

static unsigned run(double hz, double amp_mg, double seconds, double noise_mg, int bumps)
{
    steps_t s;
    steps_init(&s);
    srand(7);
    for (int i = 0; i < seconds * 50; i++) {
        double t = i / 50.0;
        // Walking in a pocket: a sharp jolt each step on top of gravity, plus sway and noise.
        double phase = fmod(t * hz, 1.0);
        double jolt = amp_mg * exp(-pow((phase - 0.2) / 0.07, 2)) - amp_mg * 0.3 * exp(-pow((phase - 0.5) / 0.12, 2));
        double mg = 1000 + jolt + 40 * sin(t * 2.1) + noise_mg * ((rand() / (double)RAND_MAX) * 2 - 1);
        if (bumps && i % 400 == 100) mg += 900;  // a knock or setting it down, every 8 s
        steps_feed(&s, (int)mg, i * 20);
    }
    return s.total;
}

int main(void)
{
    struct { const char *what; double hz, amp, secs, noise; int bumps; unsigned lo, hi; } cases[] = {
        {"slow walk, 60 s", 1.5, 300, 60, 30, 0, 84, 92},
        {"brisk walk, 60 s", 2.0, 450, 60, 40, 0, 113, 122},
        {"jog, 30 s", 2.8, 900, 30, 60, 0, 78, 86},
        {"sitting with noise", 0, 0, 120, 60, 0, 0, 0},
        {"knocks and set-downs", 0, 0, 120, 30, 1, 0, 0},
        {"short shuffle (4 steps)", 1.5, 300, 2.7, 30, 0, 0, 0},
    };
    int bad = 0;
    for (unsigned i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
        unsigned got = cases[i].hz ? run(cases[i].hz, cases[i].amp, cases[i].secs, cases[i].noise, cases[i].bumps)
                                   : run(1, 0, cases[i].secs, cases[i].noise, cases[i].bumps);
        int ok = got >= cases[i].lo && got <= cases[i].hi;
        bad += !ok;
        printf("%-26s %4u steps  %s\n", cases[i].what, got, ok ? "ok" : "WRONG");
    }
    return bad;
}
