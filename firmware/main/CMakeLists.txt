idf_component_register(
    SRCS "main.c" "widgets.c" "wake.cc" "audio.c" "power.c" "setup.c" "watch.c" "steps.c" "game.c" "table.c" "wifi_pick.c" "display.c" "gesture.c" "eaf.c" "crash.c" "settings.c" "blufi/blufi_init.c" "blufi/blufi_security.c" "fonts/font_big.c" "fonts/font_mid.c"
    INCLUDE_DIRS "."
    REQUIRES esp_wifi esp_netif nvs_flash esp_http_client esp-tls json esp_driver_usb_serial_jtag
             esp_https_ota app_update esp_timer bt mbedtls esp_driver_i2s esp_driver_i2c esp_netif lwip
    EMBED_FILES hey_morpheus.tflite faces/neutral.png faces/listening.png faces/thinking.png
                faces/happy.png faces/confused.png faces/proud.png
                robot/neutral.eaf robot/listen.eaf robot/thinking.eaf robot/happy.eaf robot/confused.eaf robot/confident.eaf
                icons/drop.png icons/cup.png icons/check.png icons/clock.png icons/card.png
                icons/note.png icons/sun.png icons/book.png icons/heart.png icons/star.png)

# Saves where a crash happened (crash.c) before the normal panic handler restarts the device.
target_link_libraries(${COMPONENT_LIB} INTERFACE "-Wl,--wrap=esp_panic_handler")
