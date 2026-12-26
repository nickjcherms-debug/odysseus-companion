// Reads clips from stdin (int32 sample count, then 16-bit sound) and prints 1 or 0 for each: did the device's code wake?
#include "wake.h"
#include <cstdio>
#include <vector>
int main() { if (!wake_init()) return 1; int n; while (fread(&n, 4, 1, stdin) == 1) { std::vector<int16_t> x(n); if (fread(x.data(), 2, n, stdin) != (size_t)n) return 2; wake_reset(); int hits = 0;
  for (int i = 0; i + 1024 <= n; i += 1024) hits += wake_heard(x.data() + i, 1024); printf("%d\n", hits); fflush(stdout); } }
