#include "wifi_pick.h"
#include "setup.h"
#include <stdio.h>
#include <string.h>
#include "bsp/esp-bsp.h"
#include "display.h"
#include "esp_system.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "lvgl.h"

#define MAX_AP 16
static const wifi_pick_ops_t *ops;
static lv_obj_t *layer, *title, *list, *pw_box, *pw_ta, *kb, *status, *refresh;
static char ssids[MAX_AP][33], chosen[33], typed[65];
static bool locked[MAX_AP];
static volatile bool busy;

static void say(const char *text) { lv_label_set_text(status, text); }

static void say_choose(void)
{
    if (setup_code()[0]) lv_label_set_text_fmt(status, "Choose your Wi-Fi, or use the Morph app\nwith code %s", setup_code());
    else say("Choose your Wi-Fi");
}

static lv_obj_t *button(lv_obj_t *parent, const char *text, lv_event_cb_t cb, int w)
{
    lv_obj_t *b = lv_button_create(parent);
    lv_obj_set_size(b, w, 52);
    lv_obj_set_style_bg_color(b, lv_color_hex(0xE0609A), 0);
    lv_obj_set_style_radius(b, 26, 0);
    lv_obj_t *l = lv_label_create(b);
    lv_label_set_text(l, text);
    lv_obj_set_style_text_font(l, &lv_font_montserrat_20, 0);
    lv_obj_center(l);
    lv_obj_add_event_cb(b, cb, LV_EVENT_CLICKED, NULL);
    return b;
}

// ---- joining ------------------------------------------------------------------------------------
static void join_task(void *arg)
{
    bool ok = ops->join(chosen, typed);
    display_lock(0);
    if (ok) {
        ops->save(chosen, typed);
        say("Connected. Restarting...");
    } else {
        say("Couldn't join. Check the password and try again.");
        lv_obj_remove_flag(pw_box, LV_OBJ_FLAG_HIDDEN);
    }
    display_unlock();
    busy = false;
    if (ok) {
        vTaskDelay(pdMS_TO_TICKS(1200));
        esp_restart();  // starts cleanly on the new network, as after set-up from the phone
    }
    vTaskDelete(NULL);
}

static void join(void)
{
    if (busy) return;
    busy = true;
    lv_obj_add_flag(pw_box, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(list, LV_OBJ_FLAG_HIDDEN);
    char msg[64];
    snprintf(msg, sizeof msg, "Joining %s...", chosen);
    say(msg);
    xTaskCreate(join_task, "wjoin", 4096, NULL, 4, NULL);
}

static void kb_cb(lv_event_t *e)
{
    lv_event_code_t c = lv_event_get_code(e);
    if (c == LV_EVENT_READY) {  // the keyboard's check key
        strlcpy(typed, lv_textarea_get_text(pw_ta), sizeof typed);
        if (strlen(typed) < 8) { say("Wi-Fi passwords are at least 8 characters."); return; }
        join();
    } else if (c == LV_EVENT_CANCEL) {
        lv_obj_add_flag(pw_box, LV_OBJ_FLAG_HIDDEN);
        lv_obj_remove_flag(list, LV_OBJ_FLAG_HIDDEN);
        lv_obj_remove_flag(refresh, LV_OBJ_FLAG_HIDDEN);
        say_choose();
    }
}

static void show_cb(lv_event_t *e)  // see what you typed
{
    lv_textarea_set_password_mode(pw_ta, !lv_textarea_get_password_mode(pw_ta));
}

static void pick_cb(lv_event_t *e)
{
    int i = (int)(intptr_t)lv_event_get_user_data(e);
    strlcpy(chosen, ssids[i], sizeof chosen);
    if (!locked[i]) { typed[0] = 0; join(); return; }
    lv_obj_add_flag(list, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(refresh, LV_OBJ_FLAG_HIDDEN);
    lv_textarea_set_text(pw_ta, "");
    lv_obj_remove_flag(pw_box, LV_OBJ_FLAG_HIDDEN);
    char msg[64];
    snprintf(msg, sizeof msg, "Password for %s", chosen);
    say(msg);
}

// ---- scanning -----------------------------------------------------------------------------------
static void close_cb(lv_event_t *e);
static void rescan_cb(lv_event_t *e);

static lv_obj_t *row(const char *icon, const char *text)  // in Morph's colors, not the default white
{
    lv_obj_t *b = lv_list_add_button(list, icon, text);
    lv_obj_set_style_bg_color(b, lv_color_hex(0x2A2230), 0);
    lv_obj_set_style_bg_color(b, lv_color_hex(0x4A3350), LV_STATE_PRESSED);
    lv_obj_set_style_text_color(b, lv_color_hex(0xF2E6EE), 0);
    lv_obj_set_style_border_color(b, lv_color_hex(0x1C1722), 0);
    return b;
}

static void scan_task(void *arg)
{
    ops->pause();
    wifi_scan_config_t sc = {.show_hidden = false};
    static wifi_ap_record_t recs[24];
    uint16_t n = 0;
    int found = 0;
    esp_err_t err = ESP_OK;
    // A scan can fail or come back empty while the radio is busy (Bluetooth set-up starting): try a few times.
    for (int attempt = 0; attempt < 3 && !n; attempt++) {
        if (attempt) vTaskDelay(pdMS_TO_TICKS(1500));
        n = 24;
        err = esp_wifi_scan_start(&sc, true);
        if (err != ESP_OK || esp_wifi_scan_get_ap_records(&n, recs) != ESP_OK) n = 0;
    }
    {
        // Strongest first, one line per name (mesh systems answer from several access points).
        for (int i = 0; i < n; i++)
            for (int j = i + 1; j < n; j++)
                if (recs[j].rssi > recs[i].rssi) { wifi_ap_record_t t = recs[i]; recs[i] = recs[j]; recs[j] = t; }
        for (int i = 0; i < n && found < MAX_AP; i++) {
            const char *s = (const char *)recs[i].ssid;
            bool dup = !s[0];
            for (int k = 0; k < found && !dup; k++) dup = !strcmp(ssids[k], s);
            if (dup) continue;
            strlcpy(ssids[found], s, sizeof ssids[0]);
            locked[found] = recs[i].authmode != WIFI_AUTH_OPEN;
            found++;
        }
    }
    display_lock(0);
    lv_obj_clean(list);
    for (int i = 0; i < found; i++) {
        char line[48];
        snprintf(line, sizeof line, "%s%s", ssids[i], locked[i] ? "" : "  (open)");
        lv_obj_t *b = row(LV_SYMBOL_WIFI, line);
        lv_obj_add_event_cb(b, pick_cb, LV_EVENT_CLICKED, (void *)(intptr_t)i);
    }
    lv_obj_add_event_cb(row(LV_SYMBOL_CLOSE, "Close"), close_cb, LV_EVENT_CLICKED, NULL);
    lv_obj_remove_flag(list, LV_OBJ_FLAG_HIDDEN);
    lv_obj_remove_flag(refresh, LV_OBJ_FLAG_HIDDEN);
    char msg[96];
    if (found) say_choose();
    else if (err != ESP_OK) snprintf(msg, sizeof msg, "Couldn't scan for Wi-Fi (%s). Tap Refresh.", esp_err_to_name(err));
    else snprintf(msg, sizeof msg, "No networks found. It needs 2.4 GHz. Tap Refresh.");
    if (!found) say(msg);
    display_unlock();
    busy = false;
    vTaskDelete(NULL);
}

static void scan(void)
{
    if (busy) return;
    busy = true;
    lv_obj_add_flag(list, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(pw_box, LV_OBJ_FLAG_HIDDEN);
    lv_obj_add_flag(refresh, LV_OBJ_FLAG_HIDDEN);
    say("Looking for Wi-Fi...");
    xTaskCreate(scan_task, "wscan", 4096, NULL, 4, NULL);
}

static void rescan_cb(lv_event_t *e) { scan(); }

void wifi_pick_close(void)
{
    if (busy) return;
    display_lock(0);
    lv_obj_add_flag(layer, LV_OBJ_FLAG_HIDDEN);
    display_unlock();
    ops->resume();
}

static void close_cb(lv_event_t *e) { wifi_pick_close(); }

// ---- building it --------------------------------------------------------------------------------
void wifi_pick_init(const wifi_pick_ops_t *o)
{
    ops = o;
    display_lock(0);
    layer = lv_obj_create(lv_layer_top());  // above every page
    lv_obj_set_size(layer, 466, 466);
    lv_obj_center(layer);
    lv_obj_set_style_bg_color(layer, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(layer, LV_OPA_COVER, 0);  // the top layer's objects are see-through otherwise
    lv_obj_set_style_border_width(layer, 0, 0);
    lv_obj_add_flag(layer, LV_OBJ_FLAG_CLICKABLE);    // and touches stop here instead of reaching the pages below
    lv_obj_set_style_radius(layer, 233, 0);
    lv_obj_remove_flag(layer, LV_OBJ_FLAG_SCROLLABLE);
    lv_obj_add_flag(layer, LV_OBJ_FLAG_HIDDEN);

    title = lv_label_create(layer);
    lv_label_set_text(title, "Wi-Fi");
    lv_obj_set_style_text_font(title, &lv_font_montserrat_28, 0);
    lv_obj_set_style_text_color(title, lv_color_hex(0xFF4FA3), 0);
    lv_obj_align(title, LV_ALIGN_TOP_MID, 0, 34);
    status = lv_label_create(layer);
    lv_obj_set_width(status, 320);
    lv_label_set_long_mode(status, LV_LABEL_LONG_WRAP);
    lv_obj_set_style_text_align(status, LV_TEXT_ALIGN_CENTER, 0);
    lv_obj_set_style_text_font(status, &lv_font_montserrat_16, 0);
    lv_obj_set_style_text_color(status, lv_color_hex(0xF2E6EE), 0);
    lv_obj_align(status, LV_ALIGN_TOP_MID, 0, 76);
    lv_label_set_text(status, "");

    list = lv_list_create(layer);
    lv_obj_set_size(list, 340, 226);  // ends above the Refresh button
    lv_obj_align(list, LV_ALIGN_CENTER, 0, 10);
    lv_obj_set_style_bg_color(list, lv_color_hex(0x1C1722), 0);
    lv_obj_set_style_border_width(list, 0, 0);
    lv_obj_set_style_text_font(list, &lv_font_montserrat_20, 0);

    refresh = button(layer, LV_SYMBOL_REFRESH " Refresh", rescan_cb, 170);  // always there below the list
    lv_obj_align(refresh, LV_ALIGN_BOTTOM_MID, 0, -34);
    lv_obj_add_flag(refresh, LV_OBJ_FLAG_HIDDEN);

    pw_box = lv_obj_create(layer);
    lv_obj_set_size(pw_box, 466, 330);
    lv_obj_align(pw_box, LV_ALIGN_BOTTOM_MID, 0, 0);
    lv_obj_set_style_bg_opa(pw_box, LV_OPA_TRANSP, 0);
    lv_obj_set_style_border_width(pw_box, 0, 0);
    lv_obj_remove_flag(pw_box, LV_OBJ_FLAG_SCROLLABLE);
    pw_ta = lv_textarea_create(pw_box);
    lv_textarea_set_one_line(pw_ta, true);
    lv_textarea_set_password_mode(pw_ta, true);
    lv_textarea_set_max_length(pw_ta, 63);
    lv_obj_set_width(pw_ta, 260);
    lv_obj_set_style_text_font(pw_ta, &lv_font_montserrat_20, 0);
    lv_obj_align(pw_ta, LV_ALIGN_TOP_MID, -30, 0);
    lv_obj_t *eye = button(pw_box, LV_SYMBOL_EYE_OPEN, show_cb, 56);
    lv_obj_align_to(eye, pw_ta, LV_ALIGN_OUT_RIGHT_MID, 8, 0);
    kb = lv_keyboard_create(pw_box);
    lv_obj_set_size(kb, 360, 180);  // inside the round edge
    lv_obj_align(kb, LV_ALIGN_TOP_MID, 0, 62);
    lv_keyboard_set_textarea(kb, pw_ta);
    lv_obj_add_event_cb(kb, kb_cb, LV_EVENT_ALL, NULL);
    lv_obj_add_flag(pw_box, LV_OBJ_FLAG_HIDDEN);
    display_unlock();
}

void wifi_pick_open(void)
{
    if (!ops) return;
    display_lock(0);
    bool already = !lv_obj_has_flag(layer, LV_OBJ_FLAG_HIDDEN);
    lv_obj_remove_flag(layer, LV_OBJ_FLAG_HIDDEN);
    if (!already) scan();
    display_unlock();
}

void wifi_pick_new_code(void)
{
    if (!wifi_pick_showing()) return;
    display_lock(0);
    if (!busy && lv_obj_has_flag(pw_box, LV_OBJ_FLAG_HIDDEN)) say_choose();
    display_unlock();
}

bool wifi_pick_showing(void)
{
    display_lock(0);
    bool on = layer && !lv_obj_has_flag(layer, LV_OBJ_FLAG_HIDDEN);
    display_unlock();
    return on;
}
