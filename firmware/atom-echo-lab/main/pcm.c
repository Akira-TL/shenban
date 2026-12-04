#include "pcm.h"

#include <stdlib.h>

#include "mbedtls/platform_util.h"
#include "mbedtls/sha256.h"

bool atom_pcm_reserve(atom_pcm_t *pcm, size_t size)
{
    if (size > ATOM_PCM_LIMIT) {
        return false;
    }
    for (size_t i = 0; i * ATOM_PCM_BLOCK < size; ++i) {
        if (!pcm->blocks[i] && !(pcm->blocks[i] = malloc(ATOM_PCM_BLOCK))) {
            return false;
        }
    }
    return true;
}

void atom_pcm_clear(atom_pcm_t *pcm)
{
    for (size_t i = 0; i < sizeof(pcm->blocks) / sizeof(pcm->blocks[0]); ++i) {
        if (pcm->blocks[i]) {
            mbedtls_platform_zeroize(pcm->blocks[i], ATOM_PCM_BLOCK);
            free(pcm->blocks[i]);
            pcm->blocks[i] = NULL;
        }
    }
    pcm->size = 0;
}

size_t atom_pcm_span(const atom_pcm_t *pcm, size_t offset, const uint8_t **data)
{
    if (offset >= pcm->size) {
        return 0;
    }
    const size_t in_block = offset % ATOM_PCM_BLOCK;
    *data = pcm->blocks[offset / ATOM_PCM_BLOCK] + in_block;
    const size_t available = ATOM_PCM_BLOCK - in_block;
    const size_t remaining = pcm->size - offset;
    return available < remaining ? available : remaining;
}

static void write_le32(uint8_t *output, uint32_t value)
{
    for (size_t i = 0; i < sizeof(value); ++i) {
        output[i] = (uint8_t)(value >> (i * 8));
    }
}

bool atom_pcm_wav_sha256(const atom_pcm_t *pcm, char output[ATOM_WAV_SHA256_SIZE])
{
    uint8_t header[44] = {
        'R', 'I', 'F', 'F', 0, 0, 0, 0, 'W', 'A', 'V', 'E', 'f', 'm', 't', ' ',
        16, 0, 0, 0, 1, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 2, 0, 16, 0,
        'd', 'a', 't', 'a', 0, 0, 0, 0,
    };
    write_le32(header + 4, 36 + pcm->size);
    write_le32(header + 24, ATOM_RECORD_RATE);
    write_le32(header + 28, 2 * ATOM_RECORD_RATE);
    write_le32(header + 40, pcm->size);

    mbedtls_sha256_context hash;
    mbedtls_sha256_init(&hash);
    int err = mbedtls_sha256_starts(&hash, 0);
    if (!err) {
        err = mbedtls_sha256_update(&hash, header, sizeof(header));
    }
    for (size_t offset = 0; !err && offset < pcm->size;) {
        const uint8_t *data;
        const size_t count = atom_pcm_span(pcm, offset, &data);
        err = mbedtls_sha256_update(&hash, data, count);
        offset += count;
    }
    uint8_t digest[32];
    if (!err) {
        err = mbedtls_sha256_finish(&hash, digest);
    }
    mbedtls_sha256_free(&hash);
    if (err) {
        return false;
    }
    static const char hex[] = "0123456789abcdef";
    for (size_t i = 0; i < sizeof(digest); ++i) {
        output[2 * i] = hex[digest[i] >> 4];
        output[2 * i + 1] = hex[digest[i] & 15];
    }
    output[2 * sizeof(digest)] = '\0';
    return true;
}
