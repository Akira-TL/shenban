#include "protocol.h"

#include <limits.h>
#include <stdio.h>
#include <string.h>

#include "audio.h"
#include "cJSON.h"
#include "esp_crt_bundle.h"
#include "mbedtls/platform_util.h"

#define ATOM_API "https://babelbeast.com:7676/api/v1/atom-lab/device"

enum {
    POLL_TIMEOUT_MS = 1200,
    RESULT_TIMEOUT_MS = 3000,
    RESPONSE_CAPACITY = 384,
};

typedef struct {
    char data[RESPONSE_CAPACITY];
    size_t length;
    bool overflow;
} poll_response_t;

static const char *const actions[] = {
    [ATOM_IDLE] = "idle",
    [ATOM_PLAY] = "play",
    [ATOM_RECORD] = "record",
    [ATOM_STOP] = "stop",
};

static const char *const outcomes[] = {
    [ATOM_FAILED] = "failed",
    [ATOM_COMPLETED] = "completed",
    [ATOM_STOPPED] = "stopped",
};

static esp_err_t receive_response(esp_http_client_event_t *event)
{
    poll_response_t *response = event->user_data;
    if (event->event_id != HTTP_EVENT_ON_DATA || !response || event->data_len <= 0) {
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

static bool read_command(const poll_response_t *response, atom_command_t *command)
{
    if (response->overflow || !response->length || memchr(response->data, '\0', response->length)) {
        return false;
    }
    cJSON *object = cJSON_ParseWithLengthOpts(response->data, response->length + 1, NULL, true);
    const cJSON *id = cJSON_GetObjectItemCaseSensitive(object, "commandId");
    const cJSON *action = cJSON_GetObjectItemCaseSensitive(object, "action");
    const cJSON *duration = cJSON_GetObjectItemCaseSensitive(object, "durationMs");
    atom_command_t parsed = {0};
    bool valid = cJSON_IsObject(object) && cJSON_IsString(action) && cJSON_IsNumber(duration) &&
                 duration->valuedouble >= 0 && duration->valuedouble <= INT_MAX &&
                 duration->valuedouble == duration->valueint;
    if (valid) {
        size_t index = 0;
        while (index < sizeof(actions) / sizeof(actions[0]) &&
               strcmp(actions[index], action->valuestring)) {
            ++index;
        }
        valid = index < sizeof(actions) / sizeof(actions[0]);
        parsed.action = (atom_action_t)index;
        parsed.duration_ms = duration->valueint;
    }
    if (valid) {
        valid = cJSON_IsString(id) ? read_id(id->valuestring, parsed.id) : cJSON_IsNull(id);
        if (parsed.action == ATOM_PLAY || parsed.action == ATOM_RECORD) {
            valid = valid && parsed.id[0];
        }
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
        .buffer_size = 1024,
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

bool atom_poll(esp_http_client_handle_t client, const char *running_id, atom_command_t *command)
{
    char request[sizeof("{\"runningId\":\"\"}") + ATOM_UUID_SIZE];
    const int length = running_id[0] ?
        snprintf(request, sizeof(request), "{\"runningId\":\"%s\"}", running_id) :
        snprintf(request, sizeof(request), "{\"runningId\":null}");
    esp_http_client_delete_header(client, "X-Atom-Result");
    if (esp_http_client_set_url(client, ATOM_API "/poll") != ESP_OK ||
        esp_http_client_set_timeout_ms(client, POLL_TIMEOUT_MS) != ESP_OK ||
        esp_http_client_set_header(client, "Content-Type", "application/json") != ESP_OK ||
        esp_http_client_set_post_field(client, request, length) != ESP_OK) {
        return false;
    }
    poll_response_t response = {0};
    esp_http_client_set_user_data(client, &response);
    const esp_err_t err = esp_http_client_perform(client);
    const int status = esp_http_client_get_status_code(client);
    esp_http_client_set_user_data(client, NULL);
    esp_http_client_set_post_field(client, NULL, 0);
    if (err != ESP_OK || status != 200 || !esp_http_client_is_complete_data_received(client)) {
        esp_http_client_close(client);
        return false;
    }
    return read_command(&response, command);
}

int atom_post_result(esp_http_client_handle_t client, const atom_result_t *result)
{
    const bool pcm = result->action == ATOM_RECORD && result->outcome == ATOM_COMPLETED;
    const size_t length = pcm ? atom_capture_size() : 0;
    char url[sizeof(ATOM_API "/result/") + ATOM_UUID_SIZE];
    snprintf(url, sizeof(url), ATOM_API "/result/%s", result->id);
    if (!pcm) {
        esp_http_client_delete_header(client, "Content-Type");
    }
    if ((pcm && (!length || length > ATOM_PCM_LIMIT || length % 2)) ||
        esp_http_client_set_url(client, url) != ESP_OK ||
        esp_http_client_set_timeout_ms(client, RESULT_TIMEOUT_MS) != ESP_OK ||
        esp_http_client_set_header(client, "X-Atom-Result", outcomes[result->outcome]) != ESP_OK ||
        (pcm && esp_http_client_set_header(client, "Content-Type", "application/octet-stream") != ESP_OK)) {
        return -1;
    }

    int status = -1;
    bool sent = esp_http_client_open(client, (int)length) == ESP_OK;
    for (size_t offset = 0; sent && offset < length;) {
        const uint8_t *data = NULL;
        const size_t count = atom_capture_span(offset, &data);
        sent = count && esp_http_client_write(client, (const char *)data, (int)count) == (int)count;
        offset += count;
    }
    if (sent && esp_http_client_fetch_headers(client) >= 0) {
        status = esp_http_client_get_status_code(client);
    }
    esp_http_client_close(client);
    return status;
}
