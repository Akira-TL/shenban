#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum {
    ATOM_RECORD_RATE = 16000,
    ATOM_PCM_LIMIT = 160000,
    ATOM_PCM_BLOCK = 8000,
    ATOM_WAV_SHA256_SIZE = 65,
};

typedef struct {
    uint8_t *blocks[ATOM_PCM_LIMIT / ATOM_PCM_BLOCK];
    size_t size;
} atom_pcm_t;

bool atom_pcm_reserve(atom_pcm_t *pcm, size_t size);
void atom_pcm_clear(atom_pcm_t *pcm);
size_t atom_pcm_span(const atom_pcm_t *pcm, size_t offset, const uint8_t **data);
bool atom_pcm_wav_sha256(const atom_pcm_t *pcm, char output[ATOM_WAV_SHA256_SIZE]);
