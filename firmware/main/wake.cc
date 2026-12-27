#include "wake.h"
#include <cmath>
#include <cstring>
#include "esp_heap_caps.h"
#include "esp_memory_utils.h"
#include "esp_log.h"
#include "frontend.h"
#include "frontend_util.h"
#include "tensorflow/lite/micro/micro_allocator.h"
#include "tensorflow/lite/micro/micro_interpreter.h"
#include "tensorflow/lite/micro/micro_mutable_op_resolver.h"
#include "tensorflow/lite/micro/micro_resource_variable.h"
#include "tensorflow/lite/micro/schema/schema_generated.h"

extern const uint8_t model_start[] asm("_binary_hey_morpheus_tflite_start");
extern const uint8_t model_end[] asm("_binary_hey_morpheus_tflite_end");

static const char *TAG = "wake";
static const int ARENA = 28 * 1024, STEP_MS = 10, WINDOW_MS = 30, BANDS = 40;
static const int AVERAGE = 5;         // answers averaged, one every 30 ms
static const int CUTOFF = 242;        // of 255; see firmware/README.md for what this catches and lets through
static const int SETTLE = 33;         // answers ignored after a reset, about a second

static FrontendState frontend;
static tflite::MicroInterpreter *interpreter;
static int filled, recent[AVERAGE], at, settle;

static bool frontend_start(void)
{
    // The same settings the model was trained with.
    FrontendConfig c;
    FrontendFillConfigWithDefaults(&c);
    c.window.size_ms = WINDOW_MS;
    c.window.step_size_ms = STEP_MS;
    c.filterbank.num_channels = BANDS;
    c.filterbank.lower_band_limit = 125.0;
    c.filterbank.upper_band_limit = 7500.0;
    c.noise_reduction.smoothing_bits = 10;
    c.noise_reduction.even_smoothing = 0.025;
    c.noise_reduction.odd_smoothing = 0.06;
    c.noise_reduction.min_signal_remaining = 0.05;
    c.pcan_gain_control.enable_pcan = 1;
    c.pcan_gain_control.strength = 0.95;
    c.pcan_gain_control.offset = 80.0;
    c.pcan_gain_control.gain_bits = 21;
    c.log_scale.enable_log = 1;
    c.log_scale.scale_shift = 6;
    return FrontendPopulateState(&c, &frontend, 16000);
}

extern "C" bool wake_init(void)
{
    size_t size = model_end - model_start;
    auto *model = (uint8_t *)heap_caps_aligned_alloc(16, size, MALLOC_CAP_SPIRAM);
    auto *arena = (uint8_t *)heap_caps_aligned_alloc(16, ARENA, MALLOC_CAP_INTERNAL);
    // The model runs 33 times a second: in external RAM it took the time the screen needs for its animations.
    if (!arena) arena = (uint8_t *)heap_caps_aligned_alloc(16, ARENA, MALLOC_CAP_SPIRAM);
    static uint8_t vars_arena[2048] __attribute__((aligned(16)));
    if (!model || !arena || !frontend_start()) return false;
    memcpy(model, model_start, size);

    static tflite::MicroMutableOpResolver<13> ops;
    ops.AddAssignVariable(); ops.AddCallOnce(); ops.AddConcatenation(); ops.AddConv2D(); ops.AddDepthwiseConv2D();
    ops.AddFullyConnected(); ops.AddLogistic(); ops.AddQuantize(); ops.AddReadVariable(); ops.AddReshape();
    ops.AddSplitV(); ops.AddStridedSlice(); ops.AddVarHandle();
    auto *vars = tflite::MicroResourceVariables::Create(tflite::MicroAllocator::Create(vars_arena, sizeof(vars_arena)), 20);
    if (!vars) return false;
    static tflite::MicroInterpreter it(tflite::GetModel(model), ops, arena, ARENA, vars);
    if (it.AllocateTensors() != kTfLiteOk || it.input(0)->dims->data[2] != BANDS) {
        ESP_LOGE(TAG, "the wake word model didn't load");
        return false;
    }
    interpreter = &it;
    wake_reset();
    ESP_LOGI(TAG, "listening, %u of %d bytes used, in %s memory", (unsigned)it.arena_used_bytes(), ARENA, esp_ptr_internal(arena) ? "fast" : "slow");
    return true;
}

extern "C" void wake_reset(void)
{
    if (!interpreter) return;
    interpreter->Reset();
    FrontendReset(&frontend);
    memset(recent, 0, sizeof(recent));
    filled = at = 0;
    settle = SETTLE;
}

extern "C" bool wake_heard(const int16_t *pcm, size_t n)
{
    if (!interpreter) return false;
    TfLiteTensor *in = interpreter->input(0), *out = interpreter->output(0);
    const int steps = in->dims->data[1];
    while (n) {
        size_t used = 0;
        FrontendOutput f = FrontendProcessSamples(&frontend, pcm, n, &used);
        pcm += used;
        n -= used;
        if (f.size != (size_t)BANDS) continue;
        for (int i = 0; i < BANDS; i++) {
            int v = (int)lroundf(f.values[i] * 0.0390625f / in->params.scale) + in->params.zero_point;
            in->data.int8[filled * BANDS + i] = v < -128 ? -128 : v > 127 ? 127 : v;
        }
        if (++filled < steps) continue;
        filled = 0;
        if (interpreter->Invoke() != kTfLiteOk) return false;
        recent[at] = out->data.uint8[0];
        at = (at + 1) % AVERAGE;
        if (settle) { settle--; continue; }
        int sum = 0;
        for (int r : recent) sum += r;
        if (sum >= CUTOFF * AVERAGE) {
            wake_reset();
            return true;
        }
    }
    return false;
}
