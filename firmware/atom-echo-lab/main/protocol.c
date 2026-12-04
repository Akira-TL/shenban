#include "protocol.h"

#include <stdio.h>
#include <string.h>
#include <strings.h>

#include "audio.h"
#include "cJSON.h"
#include "esp_crt_bundle.h"
#include "esp_heap_caps.h"
#include "esp_timer.h"
#include "mbedtls/platform_util.h"

#define ATOM_API "https://babelbeast.com:7676/api/v1/atom-lab/device"
#define WORKFLOW_VERSION "shenban-atom-workflow-v2"

enum {
    POLL_TIMEOUT_MS = 1200,
    RESULT_TIMEOUT_MS = 3000,
    DOWNLOAD_TIMEOUT_MS = 3000,
    HTTP_BUFFER = 1024,
    PLAYBACK_HEAP_SPARE = 40 * 1024,
    RESPONSE_CAPACITY = 384,
};

typedef struct {
    char data[RESPONSE_CAPACITY];
    size_t length;
    bool collect;
    bool overflow;
    bool encoded;
} http_response_t;

static const char *const actions[] = {
    [ATOM_IDLE] = "idle",
    [ATOM_PLAY] = "play",
    [ATOM_RECORD] = "record",
    [ATOM_STOP] = "stop",
    [ATOM_PAIR] = "pair",
    [ATOM_PLAY_AUDIO] = "play_audio",
    [ATOM_UPLOAD] = "upload",
    [ATOM_DISCARD] = "discard",
};

static const char *const outcomes[] = {
    [ATOM_FAILED] = "failed",
    [ATOM_COMPLETED] = "completed",
    [ATOM_STOPPED] = "stopped",
};

static esp_err_t receive_response(esp_http_client_event_t *event)
{
    http_response_t *response = event->user_data;
    if (!response) {
        return ESP_OK;
    }
    if (event->event_id == HTTP_EVENT_ON_HEADER &&
        strcasecmp(event->header_key, "Content-Encoding") == 0 &&
        strcasecmp(event->header_value, "identity") != 0) {
        response->encoded = true;
    }
    if (!response->collect || event->event_id != HTTP_EVENT_ON_DATA || event->data_len <= 0) {
        return ESP_OK;
    }
    const size_t length = event->data_len;
    if (length >= sizeof(response->data) - response->length) {
        response->overflow = true;
        return ESP_FAIL;
    }
    memcpy(response->data + response->length, event->data, length);
    response->length += length;
    return ESP_OK;
}

static bool read_id(const char *id, char output[ATOM_UUID_SIZE])
{
    if (strlen(id) != ATOM_UUID_SIZE - 1) {
        return false;
    }
    for (size_t i = 0; i < ATOM_UUID_SIZE - 1; ++i) {
        char ch = id[i];
        if (i == 8 || i == 13 || i == 18 || i == 23) {
            if (ch != '-') {
                return false;
            }
        } else {
            if (ch >= 'A' && ch <= 'F') {
                ch += 'a' - 'A';
            }
            if (!(ch >= '0' && ch <= '9') && !(ch >= 'a' && ch <= 'f')) {
                return false;
            }
        }
        output[i] = ch;
    }
    output[ATOM_UUID_SIZE - 1] = '\0';
    return true;
}

static bool read_flag(const cJSON *object, const char *name, bool *flag)
{
    const cJSON *member = cJSON_GetObjectItemCaseSensitive(object, name);
    *flag = cJSON_IsTrue(member);
    return !member || cJSON_IsBool(member);
}

static bool read_action_fields(const cJSON *object, atom_command_t *command)
{
    switch (command->action) {
        case ATOM_PLAY_AUDIO: {
            const cJSON *rate = cJSON_GetObjectItemCaseSensitive(object, "sampleRate");
            if (!cJSON_IsNumber(rate) ||
                (rate->valuedouble != ATOM_RECORD_RATE && rate->valuedouble != ATOM_PLAY_RATE)) {
                return false;
            }
            command->sample_rate = rate->valueint;
            return true;
        }
        case ATOM_UPLOAD:
        case ATOM_DISCARD: {
            const cJSON *source = cJSON_GetObjectItemCaseSensitive(object, "sourceId");
            return cJSON_IsString(source) && read_id(source->valuestring, command->source_id);
        }
        case ATOM_STOP:
            return read_flag(object, "keepPcm", &command->keep_pcm);
        case ATOM_RECORD:
            return read_flag(object, "retainLocal", &command->retain_local);
        default:
            return true;
    }
}

static bool read_command(const http_response_t *response, atom_command_t *command)
{
    if (response->encoded || response->overflow || !response->length ||
        memchr(response->data, '\0', response->length)) {
        return false;
    }
    cJSON *object = cJSON_ParseWithLengthOpts(response->data, response->length + 1, NULL, true);
    const cJSON *id = cJSON_GetObjectItemCaseSensitive(object, "commandId");
    const cJSON *action = cJSON_GetObjectItemCaseSensitive(object, "action");
    const cJSON *duration = cJSON_GetObjectItemCaseSensitive(object, "durationMs");
    atom_command_t parsed = {0};
    bool valid = cJSON_IsObject(object) && cJSON_IsString(action) &&
                 (!duration || (cJSON_IsNumber(duration) && duration->valuedouble >= 0 &&
                                duration->valuedouble == duration->valueint));
    if (valid) {
        size_t index = 0;
        while (index < sizeof(actions) / sizeof(actions[0]) &&
               strcmp(actions[index], action->valuestring)) {
            ++index;
        }
        valid = index < sizeof(actions) / sizeof(actions[0]);
        parsed.action = (atom_action_t)index;
        parsed.duration_ms = duration ? duration->valueint : 0;
    }
    if (valid) {
        valid = cJSON_IsString(id) ? read_id(id->valuestring, parsed.id) : !id || cJSON_IsNull(id);
        if (parsed.action != ATOM_IDLE && parsed.action != ATOM_STOP) {
            valid = valid && parsed.id[0];
        }
        valid = valid && read_action_fields(object, &parsed);
    }
    cJSON_Delete(object);
    if (valid) {
        *command = parsed;
    }
    return valid;
}

esp_http_client_handle_t atom_client_open(const char *key)
{
    const esp_http_client_config_t config = {
        .url = ATOM_API "/poll",
        .method = HTTP_METHOD_POST,
        .timeout_ms = POLL_TIMEOUT_MS,
        .buffer_size = HTTP_BUFFER,
        .buffer_size_tx = 768,
        .disable_auto_redirect = true,
        .skip_cert_common_name_check = false,
        .max_authorization_retries = -1,
        .crt_bundle_attach = esp_crt_bundle_attach,
        .event_handler = receive_response,
    };
    esp_http_client_handle_t client = esp_http_client_init(&config);
    if (client) {
        char authorization[sizeof("Bearer ") + ATOM_DEVICE_KEY_MAX];
        snprintf(authorization, sizeof(authorization), "Bearer %s", key);
        const esp_err_t err = esp_http_client_set_header(client, "Authorization", authorization);
        mbedtls_platform_zeroize(authorization, sizeof(authorization));
        if (err != ESP_OK) {
            esp_http_client_cleanup(client);
            return NULL;
        }
    }
    return client;
}

static bool begin_request(esp_http_client_handle_t client, const char *url,
                          esp_http_client_method_t method, int timeout_ms)
{
    esp_http_client_delete_header(client, "X-Atom-Result");
    esp_http_client_delete_header(client, "X-Atom-PCM-Bytes");
    esp_http_client_delete_header(client, "X-Atom-Wav-SHA256");
    esp_http_client_set_post_field(client, NULL, 0);
    return esp_http_client_set_url(client, url) == ESP_OK &&
           esp_http_client_set_method(client, method) == ESP_OK &&
           esp_http_client_set_timeout_ms(client, timeout_ms) == ESP_OK;
}

int atom_poll(esp_http_client_handle_t client, const char *running_id, bool workflow_v2,
              atom_action_t activity, atom_command_t *command)
{
    char request[192];
    char id[ATOM_UUID_SIZE + 2];
    if (running_id[0]) {
        snprintf(id, sizeof(id), "\"%s\"", running_id);
    } else {
        strcpy(id, "null");
    }
    const bool playing = activity == ATOM_PLAY || activity == ATOM_PLAY_AUDIO;
    const int length = workflow_v2 ?
        snprintf(request, sizeof(request), "{\"runningId\":%s,\"protocolVersion\":\"%s\","
                 "\"recordingActive\":%s,\"playbackActive\":%s}", id, WORKFLOW_VERSION,
                 activity == ATOM_RECORD ? "true" : "false", playing ? "true" : "false") :
        snprintf(request, sizeof(request), "{\"runningId\":%s}", id);
    if (length < 0 || length >= sizeof(request) ||
        !begin_request(client, ATOM_API "/poll", HTTP_METHOD_POST, POLL_TIMEOUT_MS) ||
        esp_http_client_set_header(client, "Content-Type", "application/json") != ESP_OK ||
        esp_http_client_set_post_field(client, request, length) != ESP_OK) {
        esp_http_client_set_post_field(client, NULL, 0);
        return -1;
    }
    http_response_t response = {.collect = true};
    esp_http_client_set_user_data(client, &response);
    const esp_err_t err = esp_http_client_perform(client);
    const int status = esp_http_client_get_status_code(client);
    esp_http_client_set_user_data(client, NULL);
    esp_http_client_set_post_field(client, NULL, 0);
    if (err != ESP_OK || !esp_http_client_is_complete_data_received(client)) {
        esp_http_client_close(client);
        return -1;
    }
    if (status != 200) {
        esp_http_client_close(client);
        return status;
    }
    return read_command(&response, command) ? 200 : -1;
}

static int64_t request_deadline(int timeout_ms, int64_t clip_expires)
{
    const int64_t timeout = esp_timer_get_time() + (int64_t)timeout_ms * 1000;
    return clip_expires && clip_expires < timeout ? clip_expires : timeout;
}

static bool set_request_budget(esp_http_client_handle_t client, int64_t deadline, int max_ms)
{
    const int64_t remaining_ms = (deadline - esp_timer_get_time()) / 1000;
    const int timeout = remaining_ms < max_ms ? (int)remaining_ms : max_ms;
    return timeout > 0 && esp_http_client_set_timeout_ms(client, timeout) == ESP_OK;
}

static bool download_pcm(esp_http_client_handle_t client, atom_pcm_t *pcm, int64_t length, int64_t deadline)
{
    if (length < 0 || length > ATOM_PCM_LIMIT || length % 2) {
        return false;
    }
    const size_t limit = length ? (size_t)length : ATOM_PCM_LIMIT;
    while (!atom_audio_stop_reason() && set_request_budget(client, deadline, POLL_TIMEOUT_MS)) {
        if (pcm->size == limit) {
            char extra;
            return (length || esp_http_client_read(client, &extra, 1) == 0) &&
                   esp_http_client_is_complete_data_received(client);
        }
        const size_t in_block = pcm->size % ATOM_PCM_BLOCK;
        if (!in_block &&
            (heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT) < ATOM_PCM_BLOCK + PLAYBACK_HEAP_SPARE ||
             !atom_pcm_reserve(pcm, pcm->size + 1))) {
            return false;
        }
        size_t available = ATOM_PCM_BLOCK - in_block;
        if (available > HTTP_BUFFER) {
            available = HTTP_BUFFER;
        }
        if (available > limit - pcm->size) {
            available = limit - pcm->size;
        }
        uint8_t *const data = pcm->blocks[pcm->size / ATOM_PCM_BLOCK] + in_block;
        const int count = esp_http_client_read(client, (char *)data, (int)available);
        if (count <= 0) {
            return count == 0 && esp_http_client_is_complete_data_received(client) && !length;
        }
        pcm->size += (size_t)count;
    }
    return false;
}

bool atom_fetch_audio(esp_http_client_handle_t client, const char *id, atom_pcm_t *pcm)
{
    char url[sizeof(ATOM_API "/audio/") + ATOM_UUID_SIZE];
    snprintf(url, sizeof(url), ATOM_API "/audio/%s", id);
    const int64_t deadline = request_deadline(DOWNLOAD_TIMEOUT_MS, 0);
    http_response_t response = {0};
    esp_http_client_set_user_data(client, &response);
    bool ok = begin_request(client, url, HTTP_METHOD_GET, POLL_TIMEOUT_MS) &&
              set_request_budget(client, deadline, POLL_TIMEOUT_MS) &&
              !atom_audio_stop_reason() && esp_http_client_open(client, 0) == ESP_OK;
    if (ok && set_request_budget(client, deadline, POLL_TIMEOUT_MS)) {
        const int64_t length = esp_http_client_fetch_headers(client);
        ok = esp_http_client_get_status_code(client) == 200 && !response.encoded &&
             download_pcm(client, pcm, length, deadline) && pcm->size && !(pcm->size % 2) &&
             esp_timer_get_time() < deadline;
    } else {
        ok = false;
    }
    esp_http_client_set_user_data(client, NULL);
    esp_http_client_close(client);
    if (!ok) {
        atom_pcm_clear(pcm);
    }
    return ok;
}

static bool send_pcm(esp_http_client_handle_t client, size_t length, const atom_pcm_t *pcm,
                     SemaphoreHandle_t pcm_lock, int64_t deadline)
{
    char packet[HTTP_BUFFER];
    bool sent = true;
    for (size_t offset = 0; sent && offset < length;) {
        const uint8_t *data = NULL;
        xSemaphoreTake(pcm_lock, portMAX_DELAY);
        const size_t available = atom_pcm_span(pcm, offset, &data);
        const size_t count = available < sizeof(packet) ? available : sizeof(packet);
        if (count) {
            memcpy(packet, data, count);
        }
        xSemaphoreGive(pcm_lock);
        sent = count && set_request_budget(client, deadline, RESULT_TIMEOUT_MS) &&
               esp_http_client_write(client, packet, (int)count) == (int)count;
        offset += count;
    }
    mbedtls_platform_zeroize(packet, sizeof(packet));
    return sent;
}

int atom_post_result(esp_http_client_handle_t client, const atom_result_t *result,
                     const atom_pcm_t *pcm, SemaphoreHandle_t pcm_lock, int64_t clip_expires)
{
    const bool body = result->pcm_delivery == ATOM_PCM_BODY;
    const bool manifest = result->pcm_delivery == ATOM_PCM_MANIFEST;
    const size_t length = body ? result->pcm_size : 0;
    char url[sizeof(ATOM_API "/result/") + ATOM_UUID_SIZE];
    snprintf(url, sizeof(url), ATOM_API "/result/%s", result->id);
    if (length > ATOM_PCM_LIMIT || length % 2 ||
        !begin_request(client, url, HTTP_METHOD_POST, RESULT_TIMEOUT_MS) ||
        esp_http_client_set_header(client, "X-Atom-Result", outcomes[result->outcome]) != ESP_OK ||
        (body && esp_http_client_set_header(client, "Content-Type", "application/octet-stream") != ESP_OK)) {
        return -1;
    }
    if (manifest) {
        char size[12];
        snprintf(size, sizeof(size), "%u", (unsigned)result->pcm_size);
        if (esp_http_client_set_header(client, "X-Atom-PCM-Bytes", size) != ESP_OK ||
            esp_http_client_set_header(client, "X-Atom-Wav-SHA256", result->wav_sha256) != ESP_OK) {
            return -1;
        }
    }

    const int64_t deadline = request_deadline(RESULT_TIMEOUT_MS, clip_expires);
    int status = -1;
    const bool sent = set_request_budget(client, deadline, RESULT_TIMEOUT_MS) &&
                      esp_http_client_open(client, (int)length) == ESP_OK &&
                      (!length || send_pcm(client, length, pcm, pcm_lock, deadline));
    if (sent && set_request_budget(client, deadline, RESULT_TIMEOUT_MS) &&
        esp_http_client_fetch_headers(client) >= 0) {
        status = esp_http_client_get_status_code(client);
    }
    esp_http_client_close(client);
    return status;
}
