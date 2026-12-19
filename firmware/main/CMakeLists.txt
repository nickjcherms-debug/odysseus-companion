idf_component_register(
    SRCS "main.c"
    INCLUDE_DIRS "."
    REQUIRES esp_wifi esp_netif nvs_flash esp_http_client esp-tls json esp_driver_usb_serial_jtag
    EMBED_FILES faces/neutral.png faces/listening.png faces/thinking.png
                faces/happy.png faces/confused.png faces/proud.png)
