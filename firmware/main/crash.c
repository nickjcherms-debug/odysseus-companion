// Remembers where the last crash happened, so the screen can show it after the restart.
// The addresses are looked up against this exact build (xtensa-esp32s3-elf-addr2line -e odie.elf).
#include "crash.h"
#include <stdio.h>
#include <string.h>
#include "esp_attr.h"
#include "esp_cpu_utils.h"
#include "esp_debug_helpers.h"
#include "esp_private/panic_internal.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "xtensa_context.h"

#define MAGIC 0x4D6F7270u
#define DEPTH 5
RTC_NOINIT_ATTR static uint32_t magic, pcs[DEPTH];
RTC_NOINIT_ATTR static char task[12];

void __real_esp_panic_handler(panic_info_t *info);

void IRAM_ATTR __wrap_esp_panic_handler(panic_info_t *info)
{
    const XtExcFrame *f = info ? info->frame : NULL;
    if (f) {
        esp_backtrace_frame_t fr = {.pc = f->pc, .sp = f->a1, .next_pc = f->a0, .exc_frame = (void *)f};
        for (int i = 0; i < DEPTH; i++) {
            pcs[i] = esp_cpu_process_stack_pc(fr.pc);
            if (!fr.next_pc || !esp_backtrace_get_next_frame(&fr)) {
                for (int j = i + 1; j < DEPTH; j++) pcs[j] = 0;
                break;
            }
        }
        const char *n = pcTaskGetName(NULL);
        for (int i = 0; i < (int)sizeof task; i++) task[i] = n && i < (int)sizeof task - 1 ? n[i] : 0;
        magic = MAGIC;
    }
    __real_esp_panic_handler(info);
}

bool crash_last(char *out, size_t n)
{
    if (magic != MAGIC) return false;
    magic = 0;
    task[sizeof task - 1] = 0;
    int k = snprintf(out, n, "%s", task);
    for (int i = 0; i < DEPTH && pcs[i] && k < (int)n; i++) k += snprintf(out + k, n - k, " %08lx", (unsigned long)pcs[i]);
    return true;
}
