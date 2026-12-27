#include "settings.h"
#include "wifi_pick.h"
#include <stdio.h>
#include <string.h>
#include "driver/gpio.h"
#include "lvgl.h"

#define BOOT_PIN GPIO_NUM_0
#define ROW   0x1C1722
#define PINK  0xFF4FA3
#define LIGHT 0xF4EEF6
#define MUTED 0xB9AFC0

enum { CLOSED, APPS, SETTINGS, CONFIRM };
enum { OPEN_SETTINGS = 100, BACK, CLOSE, ASK_UNLINK, ASK_RESTART, ASK_BLUETOOTH_OFF };

static const settings_ops_t *ops;
static lv_obj_t *layer, *page;
static int showing, asking;

static void draw(void);
static void redraw(void *keep);

static void open_page(int p)
{
    showing = p;
    if (p == CLOSED) {
        lv_obj_add_flag(layer, LV_OBJ_FLAG_HIDDEN);
        lv_async_call(redraw, NULL);  // empties the page: its memory is for everything else
    } else lv_obj_remove_flag(layer, LV_OBJ_FLAG_HIDDEN);
}

// Redrawn after the event that asked for it: the row being tapped is one of those thrown away.
static void redraw(void *keep)
{
    int32_t y = keep ? lv_obj_get_scroll_y(page) : 0;
    draw();
    lv_obj_update_layout(page);
    lv_obj_scroll_to_y(page, y, LV_ANIM_OFF);
}

static void go(int p)
{
    open_page(p);
    lv_async_call(redraw, NULL);
}

static void ask(int what)
{
    asking = what;
    go(CONFIRM);
}

static void tap_cb(lv_event_t *e)
{
    int what = (int)(intptr_t)lv_event_get_user_data(e);
    settings_state_t s;
    ops->state(&s);
    switch (what) {
    case OPEN_SETTINGS: case BACK: go(SETTINGS); return;
    case CLOSE: open_page(CLOSED); return;
    case ASK_UNLINK: ask(SET_UNLINK); return;
    case ASK_RESTART: ask(SET_RESTART); return;
    case SET_BLUETOOTH: if (s.bluetooth) { ask(SET_RESTART); return; } break;  // only a restart switches it off
    case SET_WAKE: ops->act(what, !s.wake); lv_async_call(redraw, page); return;
    case SET_CARRY: ops->act(what, !s.carry); lv_async_call(redraw, page); return;
    case SET_FACE_NEXT: case SET_AOD_NEXT: ops->act(what, 0); lv_async_call(redraw, page); return;
    case SET_WIFI: ops->act(what, 0); return;  // its own page, on top of this one
    }
    open_page(CLOSED);
    ops->act(what, 0);
}

static void slide_cb(lv_event_t *e)
{
    int what = (int)(intptr_t)lv_event_get_user_data(e);
    ops->act(what, lv_slider_get_value(lv_event_get_target_obj(e)));
}

static lv_obj_t *label(lv_obj_t *parent, const char *text, uint32_t color)
{
    lv_obj_t *l = lv_label_create(parent);
    lv_obj_set_style_text_font(l, &lv_font_montserrat_20, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(color), 0);
    lv_label_set_text(l, text);
    return l;
}

static lv_obj_t *box(int h)
{
    lv_obj_t *b = lv_button_create(page);
    lv_obj_set_size(b, 340, h);
    lv_obj_set_style_radius(b, 28, 0);
    lv_obj_set_style_bg_color(b, lv_color_hex(ROW), 0);
    lv_obj_set_style_shadow_width(b, 0, 0);
    lv_obj_set_style_pad_hor(b, 22, 0);
    return b;
}

static void row(const char *name, const char *value, int what)
{
    lv_obj_t *b = box(value ? 76 : 64);
    if (what >= 0) lv_obj_add_event_cb(b, tap_cb, LV_EVENT_CLICKED, (void *)(intptr_t)what);
    lv_obj_t *l = label(b, name, LIGHT);
    lv_obj_align(l, LV_ALIGN_LEFT_MID, 0, value ? -14 : 0);
    if (!value) return;
    l = label(b, value, PINK);
    lv_obj_set_width(l, 296);
    lv_obj_set_height(l, 24);  // one line
    lv_label_set_long_mode(l, LV_LABEL_LONG_DOT);
    lv_obj_align(l, LV_ALIGN_LEFT_MID, 0, 14);
}

static void slider(const char *name, int value, int lowest, int what)
{
    lv_obj_t *b = box(96);
    lv_obj_remove_flag(b, LV_OBJ_FLAG_CLICKABLE);
    lv_obj_align(label(b, name, LIGHT), LV_ALIGN_TOP_LEFT, 0, 4);
    lv_obj_t *s = lv_slider_create(b);
    lv_obj_set_size(s, 270, 18);
    lv_obj_align(s, LV_ALIGN_BOTTOM_MID, 0, -12);
    lv_obj_set_ext_click_area(s, 14);
    lv_slider_set_range(s, lowest, 100);
    lv_slider_set_value(s, value, LV_ANIM_OFF);
    lv_obj_set_style_bg_color(s, lv_color_hex(MUTED), LV_PART_MAIN);
    lv_obj_set_style_bg_color(s, lv_color_hex(PINK), LV_PART_INDICATOR);
    lv_obj_set_style_bg_color(s, lv_color_hex(LIGHT), LV_PART_KNOB);
    lv_obj_add_event_cb(s, slide_cb, LV_EVENT_RELEASED, (void *)(intptr_t)what);  // once, when let go: it's saved to flash
}

static void title(const char *t) { label(page, t, MUTED); }

static const char *named(const char *v, const char *const (*names)[2], int n)
{
    for (int i = 0; i < n; i++) if (!strcmp(v, names[i][0])) return names[i][1];
    return v;
}

static void draw(void)
{
    static const char *const faces[][2] = {{"morpheus", "Morpheus"}, {"digital", "Digital clock"}, {"analog", "Analog clock"}, {"robot", "Robot eyes"}};
    static const char *const aods[][2] = {{"charging", "While charging"}, {"always", "Always (uses more battery)"}, {"never", "Never"}};
    char t[64];
    settings_state_t s;
    lv_obj_clean(page);
    if (showing == CLOSED) return;
    ops->state(&s);
    if (showing == APPS) {
        title("Apps");
        slider("Volume", s.volume, 0, SET_VOLUME);
        row(LV_SYMBOL_HOME "  Morpheus", NULL, GO_HOME);
        if (!s.bluetooth) {  // nothing else is started while Bluetooth set-up is on
            row(LV_SYMBOL_BELL "  Timers and alarms", NULL, GO_TIMERS);
            row(LV_SYMBOL_LIST "  Life counter", NULL, GO_TABLE);
        }
        row(LV_SYMBOL_SETTINGS "  Settings", NULL, OPEN_SETTINGS);
        return;
    }
    if (showing == CONFIRM) {
        lv_obj_t *l = label(page, asking == SET_UNLINK ? "Unlink from your account?\nIt restarts and shows a new\ncode for the Morph app."
                                                       : "Restart now?", LIGHT);
        lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
        lv_obj_set_style_pad_ver(l, 24, 0);
        row(asking == SET_UNLINK ? "Yes, unlink" : "Yes, restart", NULL, asking);
        row("Cancel", NULL, BACK);
        return;
    }
    title("Settings");
    row(LV_SYMBOL_LEFT "  Close", NULL, CLOSE);
    title("Connections");
    if (!s.ssid[0]) strcpy(t, "Choose a network");
    else snprintf(t, sizeof t, "%s%s", s.ssid, s.online ? "" : " (not connected)");
    row(LV_SYMBOL_WIFI "  Wi-Fi", t, SET_WIFI);
    row(LV_SYMBOL_BLUETOOTH "  Bluetooth set-up", s.bluetooth ? "On. Tap to switch off" : "Off. Tap to start", SET_BLUETOOTH);
    row("Phone and account", s.linked ? "Linked. Tap to unlink" : "Not linked", s.linked ? ASK_UNLINK : -1);
    title("Screen");
    slider("Brightness", s.bright, 5, SET_BRIGHT);
    row("Home screen", named(s.face, faces, 4), SET_FACE_NEXT);
    row("Always-on clock", named(s.aod, aods, 3), SET_AOD_NEXT);
    title("Sound");
    slider("Volume (alarms always ring)", s.volume, 0, SET_VOLUME);
    row("Answer to \"Hey Morpheus\"", s.wake ? "On" : "Off. Hold the screen to talk", SET_WAKE);
    title("Battery");
    if (s.battery >= 0) {
        snprintf(t, sizeof t, "%d%%%s", s.battery, s.charging ? ", charging" : "");
        row("Battery", t, -1);
    }
    row("Carry mode", s.carry ? "On. Rests after 10 minutes" : "Off. Uses more battery", SET_CARRY);
    title("About");
    snprintf(t, sizeof t, "Build %d. Tap to check now", s.build);
    row("Updates", t, SET_UPDATE);
    row(LV_SYMBOL_REFRESH "  Restart", NULL, ASK_RESTART);
}

static void button_cb(lv_timer_t *timer)
{
    static bool was;
    bool down = gpio_get_level(BOOT_PIN) == 0;
    bool pressed = down && !was;
    was = down;
    if (!pressed || ops->wake_screen()) return;
    if (wifi_pick_showing()) { wifi_pick_close(); return; }
    if (showing != CLOSED || !ops->at_home()) {
        open_page(CLOSED);
        ops->act(GO_HOME, 0);
    } else go(APPS);
}

void settings_init(const settings_ops_t *o)
{
    ops = o;
    const gpio_config_t boot = {.pin_bit_mask = BIT64(BOOT_PIN), .mode = GPIO_MODE_INPUT, .pull_up_en = GPIO_PULLUP_ENABLE};
    gpio_config(&boot);
    layer = lv_obj_create(lv_layer_top());
    lv_obj_remove_style_all(layer);
    lv_obj_set_size(layer, 466, 466);
    lv_obj_set_style_bg_color(layer, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(layer, LV_OPA_COVER, 0);
    lv_obj_add_flag(layer, LV_OBJ_FLAG_CLICKABLE | LV_OBJ_FLAG_HIDDEN);  // touches stop here
    page = lv_obj_create(layer);
    lv_obj_remove_style_all(page);
    lv_obj_set_size(page, 466, 466);
    lv_obj_set_flex_flow(page, LV_FLEX_FLOW_COLUMN);
    lv_obj_set_flex_align(page, LV_FLEX_ALIGN_START, LV_FLEX_ALIGN_CENTER, LV_FLEX_ALIGN_CENTER);
    lv_obj_set_style_pad_top(page, 44, 0);
    lv_obj_set_style_pad_bottom(page, 120, 0);  // so the last row scrolls up to where the round screen is wide
    lv_obj_set_style_pad_row(page, 10, 0);
    lv_obj_set_scroll_dir(page, LV_DIR_VER);
    lv_timer_create(button_cb, 40, NULL);
}
