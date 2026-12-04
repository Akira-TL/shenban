idf_component_register(
    SRCS "main.c" "audio.c" "pcm.c" "protocol.c" "provision.c"
    PRIV_REQUIRES bootloader_support esp_driver_gpio esp_driver_i2s esp_driver_rmt
                  esp_event esp_http_client esp_http_server esp_netif esp_timer
                  esp_wifi json mbedtls nvs_flash
    EMBED_TXTFILES "setup.html"
)
