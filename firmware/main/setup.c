// See setup.h. The event handling follows ESP-IDF's BluFi example, cut down to station mode, plus the screen code.
#include "setup.h"
#include <string.h>
#include <stdio.h>
#include <stdlib.h>
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_log.h"
#include "esp_wifi.h"
#include "esp_event.h"
#include "esp_random.h"
#include "esp_system.h"
#include "esp_mac.h"
#include "esp_blufi_api.h"
#include "esp_blufi.h"
#if CONFIG_BT_CONTROLLER_ENABLED || !CONFIG_BT_NIMBLE_ENABLED
#include "esp_bt.h"
#endif
#include "blufi/blufi_example.h"

static const char *TAG = "setup";
void show_setup(const char *text);  // main.c

static setup_save_fn saver;
static bool running, code_ok, connecting, got_ip;
static int wrong;
static char code[5], name[20], ssid[33], pass[65];

static void new_code(void)
{
    snprintf(code, sizeof(code), "%04u", (unsigned)(esp_random() % 10000));
    char msg[160];
    snprintf(msg, sizeof(msg), "Wi-Fi set-up\nIn the Morph phone app: Settings, Round device Wi-Fi.\nCode %s", code);
    show_setup(msg);
}

static void report(void)
{
    esp_blufi_extra_info_t info = {0};
    esp_blufi_send_wifi_conn_report(WIFI_MODE_STA, got_ip ? ESP_BLUFI_STA_CONN_SUCCESS : connecting ? ESP_BLUFI_STA_CONNECTING
                                    : ESP_BLUFI_STA_CONN_FAIL, 0, &info);
}

static void restart_task(void *arg)
{
    vTaskDelay(pdMS_TO_TICKS(3000));  // time for the phone to hear it worked
    esp_restart();
}

static void give_up_task(void *arg)
{
    vTaskDelay(pdMS_TO_TICKS(20000));
    if (connecting && !got_ip) {
        connecting = false;
        report();
        char msg[96];
        snprintf(msg, sizeof(msg), "Couldn't join %s. Try again from the phone.\nCode %s", ssid, code);
        show_setup(msg);
    }
    vTaskDelete(NULL);
}

static volatile bool own_scan;

static void wifi_event(void *arg, esp_event_base_t base, int32_t id, void *data)
{
    if (base == IP_EVENT && id == IP_EVENT_STA_GOT_IP && connecting) {
        got_ip = true;
        saver(ssid, pass);  // kept only once it's known to work
        report();
        show_setup("Connected! Restarting...");
        xTaskCreate(restart_task, "restart", 2048, NULL, 5, NULL);
    } else if (base == WIFI_EVENT && id == WIFI_EVENT_SCAN_DONE && own_scan) {
        // Only the phone's scans: reading the results frees them, and the Wi-Fi page on the screen scans too.
        own_scan = false;
        uint16_t n = 0;
        esp_wifi_scan_get_ap_num(&n);
        if (n > 20) n = 20;
        wifi_ap_record_t *aps = calloc(n ? n : 1, sizeof(wifi_ap_record_t));
        esp_blufi_ap_record_t *list = calloc(n ? n : 1, sizeof(esp_blufi_ap_record_t));
        if (aps && list && esp_wifi_scan_get_ap_records(&n, aps) == ESP_OK) {
            for (int i = 0; i < n; i++) {
                list[i].rssi = aps[i].rssi;
                memcpy(list[i].ssid, aps[i].ssid, sizeof(aps[i].ssid));
            }
            if (code_ok) esp_blufi_send_wifi_list(n, list);
        }
        free(aps);
        free(list);
    }
}

static void on_blufi(esp_blufi_cb_event_t event, esp_blufi_cb_param_t *p)
{
    switch (event) {
    case ESP_BLUFI_EVENT_INIT_FINISH:
        esp_blufi_adv_start_with_name(name);
        break;
    case ESP_BLUFI_EVENT_BLE_CONNECT:
        code_ok = false;
        esp_blufi_adv_stop();
        blufi_security_init();
        break;
    case ESP_BLUFI_EVENT_BLE_DISCONNECT:
        blufi_security_deinit();
        if (!got_ip) esp_blufi_adv_start_with_name(name);
        break;
    case ESP_BLUFI_EVENT_RECV_CUSTOM_DATA: {
        // "code:1234" from the phone, which the owner read off this screen.
        bool ok = p->custom_data.data_len == 9 && !memcmp(p->custom_data.data, "code:", 5) && !memcmp(p->custom_data.data + 5, code, 4);
        code_ok = ok;
        esp_blufi_send_custom_data((uint8_t *)(ok ? "code ok" : "code wrong"), ok ? 7 : 10);
        if (ok) show_setup("Phone connected. Choose your Wi-Fi in the app.");
        else if (++wrong % 5 == 0) new_code();  // guessing all 10,000 would take a new code every 5 tries
        break;
    }
    case ESP_BLUFI_EVENT_RECV_STA_SSID:
        if (!code_ok || p->sta_ssid.ssid_len >= (int)sizeof(ssid)) { esp_blufi_send_error_info(ESP_BLUFI_DATA_FORMAT_ERROR); break; }
        memcpy(ssid, p->sta_ssid.ssid, p->sta_ssid.ssid_len);
        ssid[p->sta_ssid.ssid_len] = 0;
        break;
    case ESP_BLUFI_EVENT_RECV_STA_PASSWD:
        if (!code_ok || p->sta_passwd.passwd_len >= (int)sizeof(pass)) { esp_blufi_send_error_info(ESP_BLUFI_DATA_FORMAT_ERROR); break; }
        memcpy(pass, p->sta_passwd.passwd, p->sta_passwd.passwd_len);
        pass[p->sta_passwd.passwd_len] = 0;
        break;
    case ESP_BLUFI_EVENT_REQ_CONNECT_TO_AP: {
        if (!code_ok || !ssid[0]) { esp_blufi_send_error_info(ESP_BLUFI_DATA_FORMAT_ERROR); break; }
        wifi_config_t wc = {0};
        strlcpy((char *)wc.sta.ssid, ssid, sizeof(wc.sta.ssid));
        strlcpy((char *)wc.sta.password, pass, sizeof(wc.sta.password));
        connecting = true;
        got_ip = false;
        char msg[80];
        snprintf(msg, sizeof(msg), "Joining %s...", ssid);
        show_setup(msg);
        esp_wifi_disconnect();  // main.c's handler connects again, now with this network
        esp_wifi_set_config(WIFI_IF_STA, &wc);
        report();
        xTaskCreate(give_up_task, "give_up", 3072, NULL, 3, NULL);
        break;
    }
    case ESP_BLUFI_EVENT_GET_WIFI_STATUS:
        report();
        break;
    case ESP_BLUFI_EVENT_GET_WIFI_LIST: {
        wifi_scan_config_t scan = {.show_hidden = false};
        own_scan = code_ok;
        if (!code_ok || esp_wifi_scan_start(&scan, false) != ESP_OK) { own_scan = false; esp_blufi_send_error_info(ESP_BLUFI_WIFI_SCAN_FAIL); }
        break;
    }
    case ESP_BLUFI_EVENT_REPORT_ERROR:
        esp_blufi_send_error_info(p->report_error.state);
        break;
    default:
        break;
    }
}

static esp_blufi_callbacks_t callbacks = {
    .event_cb = on_blufi,
    .negotiate_data_handler = blufi_dh_negotiate_data_handler,
    .encrypt_func = blufi_aes_encrypt,
    .decrypt_func = blufi_aes_decrypt,
    .checksum_func = blufi_crc_checksum,
};

void setup_start(setup_save_fn save)
{
    if (running) return;
    running = true;
    saver = save;
    uint8_t mac[6];
    esp_read_mac(mac, ESP_MAC_BT);
    snprintf(name, sizeof(name), "Morpheus-%02X%02X", mac[4], mac[5]);
    esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, wifi_event, NULL);
    esp_event_handler_register(WIFI_EVENT, WIFI_EVENT_SCAN_DONE, wifi_event, NULL);
    new_code();
#if CONFIG_BT_CONTROLLER_ENABLED || !CONFIG_BT_NIMBLE_ENABLED
    if (esp_blufi_controller_init() != ESP_OK) goto failed;
#endif
    if (esp_blufi_host_and_cb_init(&callbacks) != ESP_OK) goto failed;
    ESP_LOGI(TAG, "advertising as %s", name);
    return;
failed:
    show_setup("Bluetooth didn't start. Set up Wi-Fi from the desktop app over USB instead.");
}

const char *setup_code(void) { return code; }
bool setup_running(void) { return running; }
