// See power.h. From xiaozhi-esp32's Waveshare 1.75 board and Axp2101 class (MIT License,
// Copyright (c) 2025 Shenzhen Xinzhi Future Technology Co., Ltd. and contributors). Only the settings that
// don't switch power rails off: the screen and touch already work on the board's own defaults.
#include "power.h"
#include "driver/i2c_master.h"
#include "esp_log.h"
#include "bsp/esp-bsp.h"

static i2c_master_dev_handle_t axp;

static int get(uint8_t reg)
{
    uint8_t v;
    return i2c_master_transmit_receive(axp, &reg, 1, &v, 1, 100) == ESP_OK ? v : -1;
}

static void set(uint8_t reg, uint8_t v)
{
    uint8_t b[2] = {reg, v};
    i2c_master_transmit(axp, b, 2, 100);
}

bool power_init(void)
{
    i2c_device_config_t cfg = {.dev_addr_length = I2C_ADDR_BIT_LEN_7, .device_address = 0x34, .scl_speed_hz = 400000};
    if (i2c_master_bus_add_device(bsp_i2c_get_handle(), &cfg, &axp) != ESP_OK || get(0x00) < 0) {
        ESP_LOGW("power", "no power chip answered");
        return false;
    }
    set(0x22, 0b110);  // the power button can switch it off
    set(0x27, 0x10);   // by holding it 4 seconds
    set(0x64, 0x02);   // charge to 4.1 V: a little less per charge, a longer-lived battery
    set(0x61, 0x02);   // precharge 50 mA
    set(0x62, 0x08);   // charge 200 mA, safe for the board's small battery
    set(0x63, 0x01);   // stop at 25 mA
    int ldo = get(0x90);
    if (ldo >= 0) set(0x90, ldo | 0x01);  // ALDO1 powers the microphones
    return true;
}

bool power_read(int *percent, bool *charging, bool *on_battery)
{
    int status = axp ? get(0x01) : -1, level = axp ? get(0xA4) : -1;
    if (status < 0 || level < 0 || level > 100) return false;
    int direction = (status & 0x60) >> 5;  // 1 charging, 2 running on the battery
    *percent = level;
    *charging = direction == 1;
    *on_battery = direction == 2;
    return true;
}

void power_off(void)
{
    int v = get(0x10);
    if (v >= 0) set(0x10, v | 0x01);
}
