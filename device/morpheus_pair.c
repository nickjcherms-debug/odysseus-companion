#include "morpheus_pair.h"
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "config_store.h"
#include "esp_log.h"
#include "esp_random.h"
#include "identity.h"
#include "lvgl.h"
#include "mg_ble.h"

#define PAIRED_KEY "morph_paired"  // the start of the key a phone has proved: a new key (after a reset) shows its code again

static const char *TAG = "morpheus.pair";

bool morpheus_pair_ensure(void)
{
    if (config_setup_complete()) return true;
    if (!config_setup_unset() || config_key_lookup("mg_proof_k") != CONFIG_KEY_NOT_FOUND) return false;  // unreadable: decides nothing
    uint8_t k[32];
    char hex[65];
    esp_fill_random(k, sizeof k);
    for (int i = 0; i < 32; i++) snprintf(hex + 2 * i, 3, "%02x", k[i]);
    // The marker goes last: a power cut before it is cleared up at the next start, and this runs again.
    bool ok = config_mark_wifi_skipped() && config_set_str("node_id", identity_setup_node_id()) && config_set_str("mg_proof_k", hex)
              && config_mark_setup_complete();
    memset(k, 0, sizeof k);
    memset(hex, 0, sizeof hex);
    identity_refresh_node_id();
    ESP_LOGI(TAG, "%s", ok ? "made a pairing key" : "couldn't store a pairing key");
    return ok;
}

static lv_obj_t *page;

static void show(const char *hex)
{
    char text[128];
    snprintf(text, sizeof text, "morph://gadget?n=%s&k=%s", identity_ble_name(), hex);
    lv_lock();
    page = lv_obj_create(lv_layer_top());
    lv_obj_remove_style_all(page);
    lv_obj_set_size(page, lv_pct(100), lv_pct(100));
    lv_obj_set_style_bg_color(page, lv_color_black(), 0);
    lv_obj_set_style_bg_opa(page, LV_OPA_COVER, 0);
    lv_obj_t *qr = lv_qrcode_create(page);
    lv_qrcode_set_size(qr, 232);
    lv_qrcode_set_dark_color(qr, lv_color_black());
    lv_qrcode_set_light_color(qr, lv_color_white());
    lv_qrcode_update(qr, text, strlen(text));
    lv_obj_set_style_border_color(qr, lv_color_white(), 0);
    lv_obj_set_style_border_width(qr, 14, 0);  // the quiet edge scanners need
    lv_obj_align(qr, LV_ALIGN_CENTER, 0, -14);
    lv_obj_t *l = lv_label_create(page);
    lv_obj_set_style_text_font(l, &lv_font_montserrat_20, 0);
    lv_obj_set_style_text_color(l, lv_color_hex(0xFF4FA3), 0);
    lv_obj_set_style_text_align(l, LV_TEXT_ALIGN_CENTER, 0);
    lv_label_set_text(l, "Morph, Settings,\nRound device link");
    lv_obj_align(l, LV_ALIGN_BOTTOM_MID, 0, -42);
    lv_unlock();
    memset(text, 0, sizeof text);
}

void morpheus_pair_tick(void)
{
    char hex[65] = {0}, seen[9] = {0};
    if (page ? !mg_ble_ptt_ready() : config_key_lookup(PAIRED_KEY) == CONFIG_KEY_LOOKUP_ERROR) return;
    if (!config_get_proof_key_hex(hex, sizeof hex)) return;
    if (page) {  // ready for audio means it proved the key
        hex[8] = 0;
        if (config_set_str(PAIRED_KEY, hex)) {
            lv_lock();
            lv_obj_delete(page);
            lv_unlock();
            page = NULL;
            ESP_LOGI(TAG, "a phone is paired");
        }
    } else {
        config_get_str(PAIRED_KEY, seen, sizeof seen);
        if (strncmp(seen, hex, 8)) show(hex);
    }
    memset(hex, 0, sizeof hex);
}
