#pragma once
#include <stdbool.h>
#include <stddef.h>
// After a crash restart: "task pc pc pc ..." of where it happened. false when there's nothing saved.
bool crash_last(char *out, size_t n);
