#pragma once

#include <stdbool.h>
#include <stdint.h>

#include "esp_http_client.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "pcm.h"

enum {
    ATOM_UUID_SIZE = 37,
    ATOM_DEVICE_KEY_MAX = 256,
    ATOM_PLAY_RATE = 24000,
};

typedef enum {
    ATOM_IDLE,
    ATOM_PLAY,
    ATOM_RECORD,
    ATOM_STOP,
    ATOM_PAIR,
    ATOM_PLAY_AUDIO,
    ATOM_UPLOAD,
    ATOM_DISCARD,
} atom_action_t;

typedef enum {
    ATOM_FAILED,
    ATOM_COMPLETED,
    ATOM_STOPPED,
} atom_outcome_t;

typedef enum {
    ATOM_PCM_NONE,
    ATOM_PCM_BODY,
    ATOM_PCM_MANIFEST,
} atom_pcm_delivery_t;

typedef struct {
    char id[ATOM_UUID_SIZE];
    char source_id[ATOM_UUID_SIZE];
    atom_action_t action;
    int duration_ms;
    int sample_rate;
    bool keep_pcm;
    bool retain_local;
} atom_command_t;

typedef struct {
    char id[ATOM_UUID_SIZE];
    atom_action_t action;
    atom_outcome_t outcome;
    atom_pcm_delivery_t pcm_delivery;
    size_t pcm_size;
    int64_t finished_at;
    char wav_sha256[ATOM_WAV_SHA256_SIZE];
} atom_result_t;

esp_http_client_handle_t atom_client_open(const char *key);
int atom_poll(esp_http_client_handle_t client, const char *running_id, bool workflow_v2,
              atom_action_t activity, atom_command_t *command);
bool atom_fetch_audio(esp_http_client_handle_t client, const char *id, atom_pcm_t *pcm);
int atom_post_result(esp_http_client_handle_t client, const atom_result_t *result,
                     const atom_pcm_t *pcm, SemaphoreHandle_t pcm_lock, int64_t clip_expires);
