#include "provision.h"

#include <stdatomic.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#include "bootloader_random.h"
#include "driver/gpio.h"
#include "driver/rmt_tx.h"
#include "esp_http_server.h"
#include "esp_log.h"
#include "esp_mac.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "mbedtls/platform_util.h"
#include "nvs.h"

enum {
    SETUP_MINUTES = 5,
    SETUP_DIGITS = 8,
    SETUP_NONCE_BYTES = 16,
    SETUP_NONCE_SIZE = 2 * SETUP_NONCE_BYTES + 1,
    FORM_MAX = 3 * (ATOM_SSID_MAX + ATOM_WIFI_PASSWORD_MAX + ATOM_DEVICE_KEY_MAX) + 96,
    LIGHT_OFF = 0,
    LIGHT_BLUE = 0x000020,
    LIGHT_GREEN = 0x200000,
    LIGHT_AMBER = 0x142000,
};

typedef struct {
    char nonce[SETUP_NONCE_SIZE];
    int64_t expires;
    atomic_bool saved;
} setup_t;

typedef struct {
    rmt_channel_handle_t channel;
    rmt_encoder_handle_t encoder;
} setup_light_t;

extern const char setup_html_start[] asm("_binary_setup_html_start");
static const char nvs_namespace[] = "atom_lab";
static const char credential_slot[] = "credentials_v1";
static const gpio_num_t button_pin = GPIO_NUM_39;

static int hex_value(char ch)
{
    if (ch >= '0' && ch <= '9') {
        return ch - '0';
    }
    if (ch >= 'A' && ch <= 'F') {
        return ch - 'A' + 10;
    }
    if (ch >= 'a' && ch <= 'f') {
        return ch - 'a' + 10;
    }
    return -1;
}

static bool valid_credentials(const atom_credentials_t *credentials)
{
    const size_t ssid = strnlen(credentials->ssid, sizeof(credentials->ssid));
    const size_t password = strnlen(credentials->password, sizeof(credentials->password));
    const size_t key = strnlen(credentials->device_key, sizeof(credentials->device_key));
    if (!ssid || ssid > ATOM_SSID_MAX || password > ATOM_WIFI_PASSWORD_MAX ||
        (password && password < 8) || !key || key > ATOM_DEVICE_KEY_MAX) {
        return false;
    }
    for (size_t i = 0; i < password; ++i) {
        const unsigned char ch = credentials->password[i];
        if (ch < 32 || ch > 126 || (password == ATOM_WIFI_PASSWORD_MAX && hex_value(ch) < 0)) {
            return false;
        }
    }
    for (size_t i = 0; i < key; ++i) {
        const unsigned char ch = credentials->device_key[i];
        if (ch < 33 || ch > 126) {
            return false;
        }
    }
    return true;
}

bool atom_credentials_load(atom_credentials_t *credentials)
{
    nvs_handle_t handle;
    if (nvs_open(nvs_namespace, NVS_READONLY, &handle) != ESP_OK) {
        return false;
    }
    size_t bytes = sizeof(*credentials);
    const bool loaded = nvs_get_blob(handle, credential_slot, credentials, &bytes) == ESP_OK &&
                        bytes == sizeof(*credentials) && valid_credentials(credentials);
    nvs_close(handle);
    if (!loaded) {
        mbedtls_platform_zeroize(credentials, sizeof(*credentials));
    }
    return loaded;
}

static bool save_credentials(const atom_credentials_t *credentials)
{
    nvs_handle_t handle;
    esp_err_t err = nvs_open(nvs_namespace, NVS_READWRITE, &handle);
    if (err == ESP_OK) {
        err = nvs_set_blob(handle, credential_slot, credentials, sizeof(*credentials));
        if (err == ESP_OK) {
            err = nvs_commit(handle);
        }
        nvs_close(handle);
    }
    return err == ESP_OK;
}

bool atom_button_pressed(void)
{
    return gpio_get_level(button_pin) == 0;
}

bool atom_setup_button(void)
{
    const gpio_config_t button = {.pin_bit_mask = 1ULL << button_pin, .mode = GPIO_MODE_INPUT};
    if (gpio_config(&button) != ESP_OK || !atom_button_pressed()) {
        return false;
    }
    vTaskDelay(pdMS_TO_TICKS(60));
    return atom_button_pressed();
}

static bool form_field(const char *form, const char *name, char *output, size_t capacity)
{
    const size_t name_size = strlen(name);
    bool found = false;
    const char *part = form;
    while (*part) {
        const char *end = strchr(part, '&');
        end = end ? end : part + strlen(part);
        const char *eq = memchr(part, '=', end - part);
        if (eq && (size_t)(eq - part) == name_size && memcmp(part, name, name_size) == 0) {
            if (found) {
                return false;
            }
            size_t length = 0;
            for (const char *p = eq + 1; p < end; ++p) {
                unsigned char ch = *p;
                if (ch == '+') {
                    ch = ' ';
                } else if (ch == '%') {
                    if (end - p < 3 || hex_value(p[1]) < 0 || hex_value(p[2]) < 0) {
                        return false;
                    }
                    ch = (hex_value(p[1]) << 4) | hex_value(p[2]);
                    p += 2;
                }
                if (!ch || length + 1 >= capacity) {
                    return false;
                }
                output[length++] = (char)ch;
            }
            output[length] = '\0';
            found = true;
        }
        part = *end ? end + 1 : end;
    }
    return found;
}

static bool setup_active(const setup_t *setup)
{
    return !atomic_load(&setup->saved) && esp_timer_get_time() < setup->expires;
}

static void page_headers(httpd_req_t *request)
{
    httpd_resp_set_type(request, "text/html; charset=utf-8");
    httpd_resp_set_hdr(request, "Cache-Control", "no-store");
    httpd_resp_set_hdr(request, "Content-Security-Policy",
                       "default-src 'none'; style-src 'unsafe-inline'; "
                       "form-action 'self'; frame-ancestors 'none'");
}

static esp_err_t show_setup(httpd_req_t *request)
{
    const setup_t *setup = request->user_ctx;
    if (!setup_active(setup)) {
        return httpd_resp_send_err(request, HTTPD_408_REQ_TIMEOUT, "Setup session expired");
    }
    static const char marker[] = "@NONCE@";
    const char *position = strstr(setup_html_start, marker);
    if (!position) {
        return httpd_resp_send_err(request, HTTPD_500_INTERNAL_SERVER_ERROR, "Setup could not start");
    }
    page_headers(request);
    if (httpd_resp_send_chunk(request, setup_html_start, position - setup_html_start) != ESP_OK ||
        httpd_resp_sendstr_chunk(request, setup->nonce) != ESP_OK ||
        httpd_resp_sendstr_chunk(request, position + sizeof(marker) - 1) != ESP_OK) {
        return ESP_FAIL;
    }
    return httpd_resp_send_chunk(request, NULL, 0);
}

static esp_err_t accept_setup(httpd_req_t *request)
{
    setup_t *setup = request->user_ctx;
    if (!setup_active(setup) || !request->content_len || request->content_len > FORM_MAX) {
        return httpd_resp_send_err(request, HTTPD_400_BAD_REQUEST, "Invalid or expired setup form");
    }
    char body[FORM_MAX + 1];
    size_t offset = 0;
    while (offset < request->content_len) {
        const int count = httpd_req_recv(request, body + offset, request->content_len - offset);
        if (count <= 0) {
            mbedtls_platform_zeroize(body, sizeof(body));
            return ESP_FAIL;
        }
        offset += count;
    }
    body[offset] = '\0';
    char nonce[SETUP_NONCE_SIZE];
    atom_credentials_t credentials = {0};
    const bool valid = !memchr(body, '\0', offset) &&
        form_field(body, "nonce", nonce, sizeof(nonce)) && strcmp(nonce, setup->nonce) == 0 &&
        form_field(body, "ssid", credentials.ssid, sizeof(credentials.ssid)) &&
        form_field(body, "password", credentials.password, sizeof(credentials.password)) &&
        form_field(body, "key", credentials.device_key, sizeof(credentials.device_key)) &&
        valid_credentials(&credentials) && setup_active(setup);
    const bool saved = valid && save_credentials(&credentials);
    mbedtls_platform_zeroize(&credentials, sizeof(credentials));
    mbedtls_platform_zeroize(body, sizeof(body));
    mbedtls_platform_zeroize(nonce, sizeof(nonce));
    page_headers(request);
    if (!valid) {
        httpd_resp_set_status(request, "400 Bad Request");
        return httpd_resp_sendstr(request, "<!doctype html><meta charset=utf-8>"
                                 "<p>请检查网络名称、密码和设备密钥。<a href=\"/\">返回</a></p>");
    }
    if (!saved) {
        return httpd_resp_send_err(request, HTTPD_500_INTERNAL_SERVER_ERROR, "Unable to save settings");
    }
    const esp_err_t sent = httpd_resp_sendstr(request,
        "<!doctype html><meta charset=utf-8><p>设置已保存。设备将重启并尝试联网。</p>");
    atomic_store(&setup->saved, true);
    return sent;
}

static bool start_light(setup_light_t *light)
{
    const rmt_tx_channel_config_t channel = {
        .gpio_num = GPIO_NUM_27, .clk_src = RMT_CLK_SRC_DEFAULT, .resolution_hz = 10000000,
        .mem_block_symbols = 64, .trans_queue_depth = 1,
    };
    const rmt_copy_encoder_config_t encoder = {};
    if (rmt_new_tx_channel(&channel, &light->channel) != ESP_OK) {
        return false;
    }
    if (rmt_new_copy_encoder(&encoder, &light->encoder) == ESP_OK && rmt_enable(light->channel) == ESP_OK) {
        return true;
    }
    if (light->encoder) {
        rmt_del_encoder(light->encoder);
    }
    rmt_del_channel(light->channel);
    return false;
}

static void set_light(const setup_light_t *light, uint32_t color)
{
    rmt_symbol_word_t symbols[25];
    for (size_t i = 0; i < 24; ++i) {
        const bool bit = (color >> (23 - i)) & 1;
        symbols[i] = (rmt_symbol_word_t){.level0 = 1, .duration0 = bit ? 7 : 3,
                                         .level1 = 0, .duration1 = bit ? 6 : 9};
    }
    symbols[24] = (rmt_symbol_word_t){.duration0 = 900, .duration1 = 900};
    const rmt_transmit_config_t tx = {0};
    if (rmt_transmit(light->channel, light->encoder, symbols, sizeof(symbols), &tx) == ESP_OK) {
        rmt_tx_wait_all_done(light->channel, -1);
    }
}

static bool phone_joined(void)
{
    wifi_sta_list_t list;
    return esp_wifi_ap_get_sta_list(&list) == ESP_OK && list.num > 0;
}

static bool light_step(const setup_t *setup, const setup_light_t *light, uint32_t color, int ms)
{
    set_light(light, color);
    vTaskDelay(pdMS_TO_TICKS(ms));
    return setup_active(setup) && !phone_joined();
}

static void display_password(const setup_t *setup, const setup_light_t *light, const uint8_t *password)
{
    if (!light_step(setup, light, LIGHT_BLUE, 1200) || !light_step(setup, light, LIGHT_OFF, 600)) {
        return;
    }
    for (size_t i = 0; i < SETUP_DIGITS; ++i) {
        const int digit = password[i] - '0';
        for (int flash = 0; flash < (digit ? digit : 1); ++flash) {
            if (!light_step(setup, light, digit ? LIGHT_GREEN : LIGHT_AMBER, 130) ||
                !light_step(setup, light, LIGHT_OFF, 150)) {
                return;
            }
        }
        if (!light_step(setup, light, LIGHT_OFF, 760)) {
            return;
        }
    }
    light_step(setup, light, LIGHT_OFF, 1800);
}

static void generate_setup_secrets(wifi_config_t *wifi, setup_t *setup)
{
    static const char hex[] = "0123456789abcdef";
    uint8_t random[SETUP_NONCE_BYTES];
    bootloader_random_enable();
    esp_fill_random(random, sizeof(random));
    for (size_t i = 0; i < SETUP_DIGITS; ++i) {
        wifi->ap.password[i] = '0' + esp_random() % 10;
    }
    bootloader_random_disable();
    for (size_t i = 0; i < sizeof(random); ++i) {
        setup->nonce[2 * i] = hex[random[i] >> 4];
        setup->nonce[2 * i + 1] = hex[random[i] & 15];
    }
    mbedtls_platform_zeroize(random, sizeof(random));
}

bool atom_provision(void)
{
    setup_light_t light = {0};
    if (!start_light(&light)) {
        ESP_LOGE("atom_setup", "Configuration indicator unavailable");
        return false;
    }
    setup_t setup = {0};
    wifi_config_t wifi = {.ap = {.channel = 1, .authmode = WIFI_AUTH_WPA2_PSK, .max_connection = 1}};
    uint8_t mac[6] = {0};
    esp_read_mac(mac, ESP_MAC_WIFI_SOFTAP);
    wifi.ap.ssid_len = snprintf((char *)wifi.ap.ssid, sizeof(wifi.ap.ssid),
                               "AtomEcho-Setup-%02X%02X%02X", mac[3], mac[4], mac[5]);
    generate_setup_secrets(&wifi, &setup);
    esp_err_t err = esp_wifi_set_mode(WIFI_MODE_AP);
    if (err == ESP_OK) {
        err = esp_wifi_set_config(WIFI_IF_AP, &wifi);
    }
    if (err == ESP_OK) {
        err = esp_wifi_start();
    }
    const bool ap_up = err == ESP_OK;
    httpd_handle_t server = NULL;
    httpd_config_t config = HTTPD_DEFAULT_CONFIG();
    config.max_open_sockets = 4;
    config.lru_purge_enable = true;
    config.recv_wait_timeout = 3;
    config.send_wait_timeout = 3;
    config.stack_size = 6144;
    if (err == ESP_OK) {
        err = httpd_start(&server, &config);
    }
    if (err == ESP_OK) {
        setup.expires = esp_timer_get_time() + (int64_t)SETUP_MINUTES * 60 * 1000000;
        const httpd_uri_t page = {.uri = "/", .method = HTTP_GET,
                                 .handler = show_setup, .user_ctx = &setup};
        const httpd_uri_t save = {.uri = "/configure", .method = HTTP_POST,
                                 .handler = accept_setup, .user_ctx = &setup};
        err = httpd_register_uri_handler(server, &page);
        if (err == ESP_OK) {
            err = httpd_register_uri_handler(server, &save);
        }
    }
    if (err == ESP_OK) {
        while (setup_active(&setup)) {
            if (phone_joined()) {
                set_light(&light, LIGHT_BLUE);
                vTaskDelay(pdMS_TO_TICKS(200));
            } else {
                display_password(&setup, &light, wifi.ap.password);
            }
        }
        if (atomic_load(&setup.saved)) {
            vTaskDelay(pdMS_TO_TICKS(1200));
        }
    } else {
        ESP_LOGE("atom_setup", "Configuration AP or page failed (%d)", err);
    }
    if (server) {
        httpd_stop(server);
    }
    if (ap_up) {
        esp_wifi_stop();
    }
    set_light(&light, LIGHT_OFF);
    rmt_disable(light.channel);
    rmt_del_encoder(light.encoder);
    rmt_del_channel(light.channel);
    mbedtls_platform_zeroize(&wifi, sizeof(wifi));
    mbedtls_platform_zeroize(setup.nonce, sizeof(setup.nonce));
    return atomic_load(&setup.saved);
}
