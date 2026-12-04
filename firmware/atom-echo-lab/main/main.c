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
#include "freertos/semphr.h"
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
    LEGACY_RECHECK_MS = 30000,
    CLIP_TTL_US = 120000000,
    RECENT_RESULTS = 64,
};

typedef struct {
    atom_command_t running;
    char stop_id[ATOM_UUID_SIZE];
    atom_result_t pending[2];
    size_t next_result;
    size_t result_count;
    char reported[RECENT_RESULTS][ATOM_UUID_SIZE];
    size_t recent_cursor;
    atom_pcm_t capture;
    atom_pcm_t playback;
    char clip_id[ATOM_UUID_SIZE];
    size_t clip_size;
    int64_t clip_expires;
    SemaphoreHandle_t clip_lock;
    esp_timer_handle_t clip_timer;
} lab_session_t;

static atomic_uint wifi_link;
static atomic_bool clock_ready;

static void link_event(void *context, esp_event_base_t base, int32_t id, void *data)
{
    const unsigned generation = (atomic_load(&wifi_link) & ~1u) + 2;
    const bool online = base == IP_EVENT && id == IP_EVENT_STA_GOT_IP;
    atomic_store(&wifi_link, generation | (unsigned)online);
    if (!online) {
        atom_audio_stop(false);
    }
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

static void enqueue_result(lab_session_t *session, atom_result_t result)
{
    session->pending[0] = result;
    session->next_result = 0;
    session->result_count = 1;
}

static atom_result_t command_result(const atom_command_t *command, atom_outcome_t outcome)
{
    atom_result_t result = {.action = command->action, .outcome = outcome};
    memcpy(result.id, command->id, sizeof(result.id));
    return result;
}

static void clear_clip(lab_session_t *session)
{
    xSemaphoreTake(session->clip_lock, portMAX_DELAY);
    esp_timer_stop(session->clip_timer);
    atom_pcm_clear(&session->capture);
    session->clip_id[0] = '\0';
    session->clip_size = 0;
    session->clip_expires = 0;
    xSemaphoreGive(session->clip_lock);
}

static void clear_expired_pcm(void *context)
{
    lab_session_t *session = context;
    xSemaphoreTake(session->clip_lock, portMAX_DELAY);
    if (session->clip_expires && esp_timer_get_time() >= session->clip_expires) {
        atom_pcm_clear(&session->capture);
    }
    xSemaphoreGive(session->clip_lock);
}

static void expire_clip(lab_session_t *session)
{
    if (!session->clip_expires || esp_timer_get_time() < session->clip_expires) {
        return;
    }
    clear_clip(session);
    if (session->result_count) {
        atom_result_t *result = &session->pending[session->next_result];
        if (result->pcm_delivery != ATOM_PCM_NONE) {
            result->pcm_delivery = ATOM_PCM_NONE;
            if (result->outcome == ATOM_COMPLETED) {
                result->outcome = ATOM_FAILED;
            }
        }
    }
}

static bool retain_capture(lab_session_t *session, atom_result_t *result)
{
    if (!atom_pcm_wav_sha256(&session->capture, result->wav_sha256)) {
        return false;
    }
    const int64_t expires = result->finished_at + CLIP_TTL_US;
    xSemaphoreTake(session->clip_lock, portMAX_DELAY);
    const int64_t remaining = expires - esp_timer_get_time();
    const bool armed = remaining > 0 && esp_timer_start_once(session->clip_timer, remaining) == ESP_OK;
    if (armed) {
        memcpy(session->clip_id, result->id, sizeof(session->clip_id));
        session->clip_size = result->pcm_size;
        session->clip_expires = expires;
        result->pcm_delivery = ATOM_PCM_MANIFEST;
    }
    xSemaphoreGive(session->clip_lock);
    return armed;
}

static void finish_recording(lab_session_t *session, atom_result_t *result, atom_stop_t stop)
{
    const bool keep = result->outcome == ATOM_COMPLETED ||
                      (result->outcome == ATOM_STOPPED && stop == ATOM_STOP_KEEP);
    if (!keep || !session->capture.size) {
        clear_clip(session);
        return;
    }
    result->pcm_size = session->capture.size;
    if (!session->running.retain_local) {
        result->pcm_delivery = ATOM_PCM_BODY;
        return;
    }
    if (!retain_capture(session, result)) {
        result->outcome = ATOM_FAILED;
        clear_clip(session);
    }
}

static void finish_running(lab_session_t *session, atom_result_t result)
{
    const atom_stop_t stop = atom_audio_stop_reason();
    if (stop && result.outcome == ATOM_COMPLETED) {
        result.outcome = ATOM_STOPPED;
    }
    if (result.action == ATOM_RECORD) {
        finish_recording(session, &result, stop);
    } else if (result.action == ATOM_PLAY_AUDIO) {
        atom_pcm_clear(&session->playback);
    }
    session->running.id[0] = '\0';
    enqueue_result(session, result);
    if (session->stop_id[0]) {
        session->pending[1] = (atom_result_t){
            .action = ATOM_STOP,
            .outcome = result.outcome == ATOM_STOPPED ? ATOM_STOPPED : ATOM_FAILED,
        };
        memcpy(session->pending[1].id, session->stop_id, sizeof(session->stop_id));
        session->stop_id[0] = '\0';
        session->result_count = 2;
    }
}

static void handle_stop(lab_session_t *session, const atom_command_t *command)
{
    if (known_command(session, command->id)) {
        return;
    }
    if (session->running.id[0]) {
        if (command->id[0] && !session->stop_id[0] && strcmp(command->id, session->running.id) != 0) {
            memcpy(session->stop_id, command->id, sizeof(session->stop_id));
        }
        atom_audio_stop(command->keep_pcm);
    } else if (command->id[0]) {
        enqueue_result(session, command_result(command, ATOM_FAILED));
    }
}

static void start_playback(esp_http_client_handle_t client, lab_session_t *session, unsigned link)
{
    const atom_command_t *running = &session->running;
    const bool fetched = atom_fetch_audio(client, running->id, &session->playback);
    if (!atom_audio_stop_reason() && link == atomic_load(&wifi_link)) {
        atom_command_t command;
        const int status = atom_poll(client, running->id, true, ATOM_IDLE, &command);
        if (status != 200 || link != atomic_load(&wifi_link)) {
            atom_audio_stop(false);
        } else if (command.action == ATOM_STOP) {
            handle_stop(session, &command);
        }
    }
    if (atom_audio_stop_reason() || link != atomic_load(&wifi_link)) {
        finish_running(session, command_result(running, ATOM_STOPPED));
    } else if (!fetched || !atom_audio_start(running, &session->playback)) {
        finish_running(session, command_result(running, ATOM_FAILED));
    }
}

static void handle_command(esp_http_client_handle_t client, lab_session_t *session,
                           const atom_command_t *command, unsigned link)
{
    if (command->action == ATOM_STOP) {
        handle_stop(session, command);
        return;
    }
    if (command->action == ATOM_IDLE || session->running.id[0] || known_command(session, command->id)) {
        return;
    }

    expire_clip(session);
    atom_audio_prepare();
    if (link != atomic_load(&wifi_link)) {
        enqueue_result(session, command_result(command, ATOM_STOPPED));
        return;
    }
    const bool matches_clip = session->clip_id[0] && strcmp(command->source_id, session->clip_id) == 0;
    if (command->action == ATOM_DISCARD) {
        if (matches_clip) {
            clear_clip(session);
        }
        enqueue_result(session, command_result(command, ATOM_COMPLETED));
        return;
    }
    if (command->action == ATOM_UPLOAD) {
        atom_result_t result = command_result(command, matches_clip ? ATOM_COMPLETED : ATOM_FAILED);
        if (matches_clip) {
            result.pcm_delivery = ATOM_PCM_BODY;
            result.pcm_size = session->clip_size;
        }
        enqueue_result(session, result);
        return;
    }
    if (command->action == ATOM_RECORD && session->clip_id[0]) {
        enqueue_result(session, command_result(command, ATOM_FAILED));
        return;
    }

    session->running = *command;
    if (command->action == ATOM_PLAY_AUDIO) {
        start_playback(client, session, link);
    } else {
        atom_pcm_t *pcm = command->action == ATOM_RECORD ? &session->capture : NULL;
        if (!atom_audio_start(command, pcm)) {
            finish_running(session, command_result(command, ATOM_FAILED));
        }
    }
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
    const int64_t expires = result->pcm_delivery == ATOM_PCM_NONE ? 0 : session->clip_expires;
    const int status = atom_post_result(client, result, &session->capture, session->clip_lock, expires);
    if (!final_http_status(status)) {
        return false;
    }
    if (status != 204) {
        ESP_LOGW("atom_lab", "Result rejected by server (HTTP %d)", status);
    }
    memcpy(session->reported[session->recent_cursor], result->id, sizeof(result->id));
    session->recent_cursor = (session->recent_cursor + 1) % RECENT_RESULTS;
    if (result->pcm_delivery == ATOM_PCM_BODY && (result->action == ATOM_RECORD || status == 204)) {
        clear_clip(session);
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
    static lab_session_t session;
    session.clip_lock = xSemaphoreCreateMutex();
    const esp_timer_create_args_t clip_timer = {
        .callback = clear_expired_pcm, .arg = &session, .name = "atom_clip",
    };
    if (!session.clip_lock || esp_timer_create(&clip_timer, &session.clip_timer) != ESP_OK) {
        ESP_LOGE("atom_lab", "Clip expiration could not start");
        esp_http_client_cleanup(client);
        return;
    }
    int wifi_retry = STATION_RETRY_MS;
    int http_retry = RETRY_MIN_MS;
    int64_t next_connect = 0;
    int64_t next_http = 0;
    int64_t legacy_until = 0;
    unsigned cached_link = 0;
    atom_action_t reported_activity = ATOM_IDLE;

    for (;;) {
        const int64_t now = esp_timer_get_time();
        const unsigned link = atomic_load(&wifi_link);
        const bool online = link & 1;
        if (link != cached_link) {
            cached_link = link;
            esp_http_client_close(client);
            if (session.running.id[0]) {
                atom_audio_stop(false);
            }
            if (online) {
                esp_netif_sntp_start();
                next_http = 0;
                next_connect = 0;
                wifi_retry = STATION_RETRY_MS;
                http_retry = RETRY_MIN_MS;
                legacy_until = 0;
            }
        }
        if (!online && now >= next_connect) {
            esp_wifi_connect();
            next_connect = now + (int64_t)wifi_retry * 1000;
            wifi_retry = double_retry(wifi_retry);
        }
        atom_result_t result;
        if (session.running.id[0] && atom_audio_result(&result)) {
            finish_running(&session, result);
            http_retry = RETRY_MIN_MS;
            next_http = 0;
            reported_activity = ATOM_IDLE;
        }
        expire_clip(&session);
        const atom_action_t activity = atom_audio_activity();
        if (activity != ATOM_IDLE && activity != reported_activity) {
            next_http = 0;
        }
        if (online && atomic_load(&clock_ready) && now >= next_http) {
            bool ok;
            if (session.result_count) {
                ok = post_pending(client, &session);
            } else {
                atom_command_t command;
                if (!session.running.id[0] && legacy_until && now >= legacy_until) {
                    legacy_until = 0;
                }
                const int status = atom_poll(client, session.running.id, !legacy_until, activity, &command);
                reported_activity = activity;
                ok = status == 200;
                if (session.running.id[0] && (!ok || link != atomic_load(&wifi_link))) {
                    atom_audio_stop(false);
                }
                if (ok) {
                    handle_command(client, &session, &command, link);
                } else if (status == 422 && !legacy_until && !session.running.id[0]) {
                    legacy_until = now + (int64_t)LEGACY_RECHECK_MS * 1000;
                    next_http = 0;
                    continue;
                }
            }
            if (ok) {
                const int interval = session.result_count ? 0 :
                    (session.running.id[0] ? POLL_ACTIVE_MS : POLL_IDLE_MS);
                next_http = now + (int64_t)interval * 1000;
                http_retry = RETRY_MIN_MS;
            } else if (session.running.id[0]) {
                next_http = esp_timer_get_time() + POLL_ACTIVE_MS * 1000;
            } else {
                next_http = esp_timer_get_time() + (int64_t)http_retry * 1000;
                http_retry = double_retry(http_retry);
            }
        }
        ulTaskNotifyTake(pdTRUE, pdMS_TO_TICKS(15));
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
