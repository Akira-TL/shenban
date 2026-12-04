#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "protocol.h"

enum {
    ATOM_RECORD_RATE = 16000,
    ATOM_RECORD_MAX_MS = 4000,
    ATOM_PLAY_MAX_MS = 900,
};

bool atom_audio_init(void);
void atom_audio_start(const atom_command_t *command);
void atom_audio_stop(void);
bool atom_audio_result(atom_result_t *result);
size_t atom_capture_size(void);
size_t atom_capture_span(size_t offset, const uint8_t **data);
void atom_capture_clear(void);
