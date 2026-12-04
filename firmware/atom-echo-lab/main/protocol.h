#pragma once

#include <stdbool.h>
#include <stddef.h>

#include "esp_http_client.h"

enum {
    ATOM_UUID_SIZE = 37,
    ATOM_DEVICE_KEY_MAX = 256,
    ATOM_PCM_LIMIT = 160000,
};

typedef enum {
    ATOM_IDLE,
    ATOM_PLAY,
    ATOM_RECORD,
    ATOM_STOP,
} atom_action_t;

typedef enum {
    ATOM_FAILED,
    ATOM_COMPLETED,
    ATOM_STOPPED,
} atom_outcome_t;

typedef struct {
    char id[ATOM_UUID_SIZE];
    atom_action_t action;
    int duration_ms;
} atom_command_t;

typedef struct {
    char id[ATOM_UUID_SIZE];
    atom_action_t action;
    atom_outcome_t outcome;
} atom_result_t;

esp_http_client_handle_t atom_client_open(const char *key);
bool atom_poll(esp_http_client_handle_t client, const char *running_id,
               atom_command_t *command);
int atom_post_result(esp_http_client_handle_t client, const atom_result_t *result);
