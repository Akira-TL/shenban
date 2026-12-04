#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#include "protocol.h"

typedef enum {
    ATOM_STOP_NONE,
    ATOM_STOP_KEEP,
    ATOM_STOP_DISCARD,
} atom_stop_t;

bool atom_audio_init(void);
void atom_audio_prepare(void);
bool atom_audio_start(const atom_command_t *command, atom_pcm_t *pcm);
void atom_audio_stop(bool keep_pcm);
atom_stop_t atom_audio_stop_reason(void);
atom_action_t atom_audio_activity(void);
bool atom_audio_result(atom_result_t *result);
