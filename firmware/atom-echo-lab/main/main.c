#include <stdatomic.h>
#include <string.h>
#include <time.h>

#include "audio.h"
#include "esp_event.h"
#include "esp_log.h"
#include "esp_netif.h"
#include "esp_netif_sntp.h"
#include "esp_system.h"
#include "esp_timer.h"
#include "esp_wifi.h"
#include "esp_wifi_default.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "mbedtls/platform_util.h"
#include "nvs_flash.h"
#include "protocol.h"
#include "provision.h"

enum {
    POLL_IDLE_MS = 500,
    POLL_ACTIVE_MS = 150,
    RETRY_MIN_MS = 500,
    RETRY_MAX_MS = 16000,
    STATION_RETRY_MS = 2000,
    RECENT_RESULTS = 16,
};

typedef struct {
    char running[ATOM_UUID_SIZE];
    char stop_id[ATOM_UUID_SIZE];
    atom_result_t pending[2];
    size_t next_result;
    size_t result_count;
    char reported[RECENT_RESULTS][ATOM_UUID_SIZE];
    size_t recent_cursor;
} lab_session_t;

static atomic_uint wifi_link;
static atomic_bool clock_ready;

static void link_event(void *context, esp_event_base_t base, int32_t id, void *data)
{
    const unsigned generation = (atomic_load(&wifi_link) & ~1u) + 2;
    const bool online = base == IP_EVENT && id == IP_EVENT_STA_GOT_IP;
    atomic_store(&wifi_link, generation | (unsigned)online);
}

static void clock_synchronized(struct timeval *time)
{
    atomic_store(&clock_ready, time->tv_sec >= 1735689600);
}

static void start_station(const atom_credentials_t *credentials)
{
    ESP_ERROR_CHECK(esp_netif_create_default_wifi_sta() ? ESP_OK : ESP_ERR_NO_MEM);
    ESP_ERROR_CHECK(esp_event_handler_register(WIFI_EVENT, WIFI_EVENT_STA_DISCONNECTED, link_event, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_GOT_IP, link_event, NULL));
    ESP_ERROR_CHECK(esp_event_handler_register(IP_EVENT, IP_EVENT_STA_LOST_IP, link_event, NULL));
    esp_sntp_config_t sntp = ESP_NETIF_SNTP_DEFAULT_CONFIG_MULTIPLE(
        2, ESP_SNTP_SERVER_LIST("time.cloudflare.com", "pool.ntp.org"));
    sntp.start = false;
    sntp.wait_for_sync = false;
    sntp.sync_cb = clock_synchronized;
    ESP_ERROR_CHECK(esp_netif_sntp_init(&sntp));

    wifi_config_t wifi = {.sta = {.pmf_cfg = {.capable = true}}};
    memcpy(wifi.sta.ssid, credentials->ssid, strlen(credentials->ssid));
    memcpy(wifi.sta.password, credentials->password, strlen(credentials->password));
    wifi.sta.threshold.authmode = credentials->password[0] ? WIFI_AUTH_WPA2_PSK : WIFI_AUTH_OPEN;
    ESP_ERROR_CHECK(esp_wifi_set_mode(WIFI_MODE_STA));
    const esp_err_t configured = esp_wifi_set_config(WIFI_IF_STA, &wifi);
    mbedtls_platform_zeroize(&wifi, sizeof(wifi));
    ESP_ERROR_CHECK(configured);
    ESP_ERROR_CHECK(esp_wifi_start());
    ESP_ERROR_CHECK(esp_wifi_set_ps(WIFI_PS_NONE));
}

static bool known_command(const lab_session_t *session, const char *id)
{
    if (!id[0]) {
        return false;
    }
    for (size_t i = 0; i < RECENT_RESULTS; ++i) {
        if (strcmp(session->reported[i], id) == 0) {
            return true;
        }
    }
    return false;
}

static void handle_command(lab_session_t *session, const atom_command_t *command)
{
    if (known_command(session, command->id)) {
        return;
    }
    if (command->action == ATOM_STOP) {
        if (session->running[0]) {
            if (command->id[0] && strcmp(command->id, session->running) != 0) {
                memcpy(session->stop_id, command->id, sizeof(session->stop_id));
            }
            atom_audio_stop();
        } else if (command->id[0]) {
            session->pending[0] = (atom_result_t){.action = ATOM_STOP, .outcome = ATOM_FAILED};
            memcpy(session->pending[0].id, command->id, sizeof(command->id));
            session->result_count = 1;
        }
    } else if (!session->running[0] && (command->action == ATOM_PLAY || command->action == ATOM_RECORD)) {
        memcpy(session->running, command->id, sizeof(session->running));
        atom_audio_start(command);
    }
}

static bool collect_audio_result(lab_session_t *session)
{
    atom_result_t result;
    if (!session->running[0] || !atom_audio_result(&result)) {
        return false;
    }
    session->running[0] = '\0';
    session->next_result = 0;
    session->result_count = 1;
    session->pending[0] = result;
    if (session->stop_id[0]) {
        session->pending[1] = (atom_result_t){
            .action = ATOM_STOP,
            .outcome = result.outcome == ATOM_STOPPED ? ATOM_STOPPED : ATOM_FAILED,
        };
        memcpy(session->pending[1].id, session->stop_id, sizeof(session->stop_id));
        session->stop_id[0] = '\0';
        session->result_count = 2;
    }
    return true;
}

static bool final_http_status(int status)
{
    switch (status) {
        case 204:
        case 400:
        case 404:
        case 405:
        case 409:
        case 410:
        case 413:
        case 415:
        case 422:
            return true;
        default:
            return false;
    }
}

static bool post_pending(esp_http_client_handle_t client, lab_session_t *session)
{
    const atom_result_t *result = &session->pending[session->next_result];
    const int status = atom_post_result(client, result);
    if (!final_http_status(status)) {
        return false;
    }
    if (status != 204) {
        ESP_LOGW("atom_lab", "Result rejected by server (HTTP %d)", status);
    }
    memcpy(session->reported[session->recent_cursor], result->id, sizeof(result->id));
    session->recent_cursor = (session->recent_cursor + 1) % RECENT_RESULTS;
    if (result->action == ATOM_RECORD && result->outcome == ATOM_COMPLETED) {
        atom_capture_clear();
    }
    if (++session->next_result == session->result_count) {
        session->next_result = 0;
        session->result_count = 0;
    }
    return true;
}

static int double_retry(int ms)
{
    return ms < RETRY_MAX_MS / 2 ? 2 * ms : RETRY_MAX_MS;
}

static void run_lab(esp_http_client_handle_t client)
{
    lab_session_t session = {0};
    int wifi_retry = STATION_RETRY_MS;
    int http_retry = RETRY_MIN_MS;
    int64_t next_connect = 0;
    int64_t next_http = 0;
    unsigned cached_link = 0;

    for (;;) {
        const int64_t now = esp_timer_get_time();
        const unsigned link = atomic_load(&wifi_link);
        const bool online = link & 1;
        if (link != cached_link) {
            cached_link = link;
            esp_http_client_close(client);
            if (online) {
                esp_netif_sntp_start();
                next_http = 0;
                next_connect = 0;
                wifi_retry = STATION_RETRY_MS;
                http_retry = RETRY_MIN_MS;
            }
        }
        if (!online && now >= next_connect) {
            esp_wifi_connect();
            next_connect = now + (int64_t)wifi_retry * 1000;
            wifi_retry = double_retry(wifi_retry);
        }
        if (collect_audio_result(&session)) {
            http_retry = RETRY_MIN_MS;
            next_http = 0;
        }
        if (online && atomic_load(&clock_ready) && now >= next_http) {
            bool ok;
            if (session.result_count) {
                ok = post_pending(client, &session);
            } else {
                atom_command_t command;
                ok = atom_poll(client, session.running, &command);
                if (ok) {
                    handle_command(&session, &command);
                }
            }
            if (ok) {
                const int interval = session.result_count ? 0 :
                    (session.running[0] ? POLL_ACTIVE_MS : POLL_IDLE_MS);
                next_http = now + (int64_t)interval * 1000;
                http_retry = RETRY_MIN_MS;
            } else if (session.running[0]) {
                next_http = esp_timer_get_time() + POLL_ACTIVE_MS * 1000;
            } else {
                next_http = esp_timer_get_time() + (int64_t)http_retry * 1000;
                http_retry = double_retry(http_retry);
            }
        }
        vTaskDelay(pdMS_TO_TICKS(15));
    }
}

void app_main(void)
{
    esp_log_level_set("wifi", ESP_LOG_NONE);
    ESP_ERROR_CHECK(nvs_flash_init());
    atom_credentials_t credentials = {0};
    const bool configured = atom_credentials_load(&credentials);
    const bool setup_pressed = atom_setup_button();

    ESP_ERROR_CHECK(esp_netif_init());
    ESP_ERROR_CHECK(esp_event_loop_create_default());
    const wifi_init_config_t wifi_config = WIFI_INIT_CONFIG_DEFAULT();
    ESP_ERROR_CHECK(esp_wifi_init(&wifi_config));
    ESP_ERROR_CHECK(esp_wifi_set_storage(WIFI_STORAGE_RAM));

    if (!configured || setup_pressed) {
        esp_netif_t *ap = esp_netif_create_default_wifi_ap();
        ESP_ERROR_CHECK(ap ? ESP_OK : ESP_ERR_NO_MEM);
        const bool saved = atom_provision();
        esp_netif_destroy_default_wifi(ap);
        if (saved) {
            mbedtls_platform_zeroize(&credentials, sizeof(credentials));
            esp_restart();
        }
        if (!configured) {
            return;
        }
    }

    if (!atom_audio_init()) {
        ESP_LOGE("atom_lab", "Audio task could not start");
        mbedtls_platform_zeroize(&credentials, sizeof(credentials));
        return;
    }
    esp_http_client_handle_t client = atom_client_open(credentials.device_key);
    if (!client) {
        ESP_LOGE("atom_lab", "HTTPS client could not start");
        mbedtls_platform_zeroize(&credentials, sizeof(credentials));
        return;
    }
    start_station(&credentials);
    mbedtls_platform_zeroize(&credentials, sizeof(credentials));
    run_lab(client);
}
