#include "audio.h"

#include <stdatomic.h>
#include <stdlib.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/i2s_pdm.h"
#include "driver/i2s_std.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "mbedtls/platform_util.h"

enum {
    DMA_COUNT = 4,
    CAPTURE_FRAMES = 80,
    CAPTURE_BLOCK = 8000,
    CAPTURE_BYTES_PER_MS = ATOM_RECORD_RATE / 1000 * sizeof(int16_t),
    CAPTURE_CAPACITY = ATOM_RECORD_MAX_MS * CAPTURE_BYTES_PER_MS,
    CAPTURE_BLOCKS = CAPTURE_CAPACITY / CAPTURE_BLOCK,
    CAPTURE_STOP_MARGIN_US = 2000,
    IO_TIMEOUT_MS = 8,
    PLAY_RATE = 24000,
    PLAY_FRAMES = 120,
    PLAY_TAPER_FRAMES = 480,
    PLAY_DRAIN_MS = 35,
    AUDIO_PRIORITY = 8,
};

_Static_assert((int)CAPTURE_CAPACITY <= (int)ATOM_PCM_LIMIT, "PCM size exceeds the protocol limit");
_Static_assert(CAPTURE_CAPACITY % CAPTURE_BLOCK == 0, "PCM storage must cover the maximum capture");
_Static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__, "PCM requires a little-endian target");

static const gpio_num_t audio_clock = GPIO_NUM_33;
static const gpio_num_t speaker_bclk = GPIO_NUM_19;
static const gpio_num_t speaker_data = GPIO_NUM_22;
static const gpio_num_t mic_data = GPIO_NUM_23;
static QueueHandle_t commands;
static QueueHandle_t results;
static atomic_bool stop_requested;
static bool teardown_fault;
static uint8_t *capture[CAPTURE_BLOCKS];
static size_t captured;

typedef struct {
    size_t frames;
    size_t next_frame;
    atomic_uint sent_blocks;
} playback_t;

static void audio_pins_idle(void)
{
    const gpio_num_t outputs[] = {speaker_data, speaker_bclk, audio_clock};
    for (size_t i = 0; i < sizeof(outputs) / sizeof(outputs[0]); ++i) {
        gpio_reset_pin(outputs[i]);
        gpio_set_level(outputs[i], 0);
        gpio_set_direction(outputs[i], GPIO_MODE_OUTPUT);
    }
    gpio_reset_pin(mic_data);
    gpio_set_pull_mode(mic_data, GPIO_FLOATING);
}

static bool teardown(i2s_chan_handle_t channel, bool enabled)
{
    const esp_err_t disabled = enabled ? i2s_channel_disable(channel) : ESP_OK;
    const esp_err_t deleted = channel ? i2s_del_channel(channel) : ESP_OK;
    audio_pins_idle();
    if (disabled == ESP_OK && deleted == ESP_OK) {
        return true;
    }
    ESP_LOGE("atom_audio", "I2S teardown failed (%d, %d)", disabled, deleted);
    teardown_fault = true;
    return false;
}

void atom_capture_clear(void)
{
    for (size_t i = 0; i < CAPTURE_BLOCKS; ++i) {
        if (capture[i]) {
            mbedtls_platform_zeroize(capture[i], CAPTURE_BLOCK);
            free(capture[i]);
            capture[i] = NULL;
        }
    }
    captured = 0;
}

size_t atom_capture_size(void)
{
    return captured;
}

size_t atom_capture_span(size_t offset, const uint8_t **data)
{
    if (offset >= captured) {
        return 0;
    }
    const size_t in_block = offset % CAPTURE_BLOCK;
    *data = capture[offset / CAPTURE_BLOCK] + in_block;
    const size_t available = CAPTURE_BLOCK - in_block;
    const size_t remaining = captured - offset;
    return available < remaining ? available : remaining;
}

static bool allocate_capture(size_t bytes)
{
    for (size_t i = 0; i * CAPTURE_BLOCK < bytes; ++i) {
        if (atomic_load(&stop_requested) || !(capture[i] = malloc(CAPTURE_BLOCK))) {
            return false;
        }
    }
    return true;
}

static bool capture_overflow(i2s_chan_handle_t channel, i2s_event_data_t *event, void *context)
{
    atomic_bool *overflow = context;
    atomic_store_explicit(overflow, true, memory_order_relaxed);
    return false;
}

static atom_outcome_t record_audio(int duration)
{
    const size_t target = (size_t)duration * CAPTURE_BYTES_PER_MS;
    if (!allocate_capture(target)) {
        return atomic_load(&stop_requested) ? ATOM_STOPPED : ATOM_FAILED;
    }

    i2s_chan_handle_t channel = NULL;
    i2s_chan_config_t driver = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
    driver.dma_desc_num = DMA_COUNT;
    driver.dma_frame_num = CAPTURE_FRAMES;
    i2s_pdm_rx_config_t microphone = {
        .clk_cfg = I2S_PDM_RX_CLK_DEFAULT_CONFIG(ATOM_RECORD_RATE),
        .slot_cfg = I2S_PDM_RX_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_MONO),
        .gpio_cfg = {.clk = GPIO_NUM_33, .din = GPIO_NUM_23},
    };
    microphone.slot_cfg.slot_mask = I2S_PDM_SLOT_RIGHT;
    atomic_bool overflow = false;
    const i2s_event_callbacks_t callbacks = {.on_recv_q_ovf = capture_overflow};

    esp_err_t err = i2s_new_channel(&driver, NULL, &channel);
    if (err == ESP_OK) {
        err = i2s_channel_init_pdm_rx_mode(channel, &microphone);
    }
    if (err == ESP_OK) {
        err = i2s_channel_register_event_callback(channel, &callbacks, &overflow);
    }
    const bool start = err == ESP_OK && !atomic_load(&stop_requested);
    const int64_t deadline = esp_timer_get_time() + (int64_t)duration * 1000;
    if (start) {
        err = i2s_channel_enable(channel);
    }
    const bool enabled = start && err == ESP_OK;
    while (enabled && captured < target && !atomic_load(&stop_requested)) {
        const int64_t budget_ms = (deadline - esp_timer_get_time() - CAPTURE_STOP_MARGIN_US) / 1000;
        if (budget_ms < 1 || atomic_load_explicit(&overflow, memory_order_relaxed)) {
            break;
        }
        const size_t in_block = captured % CAPTURE_BLOCK;
        size_t wanted = CAPTURE_FRAMES * sizeof(int16_t);
        if (wanted > CAPTURE_BLOCK - in_block) {
            wanted = CAPTURE_BLOCK - in_block;
        }
        if (wanted > target - captured) {
            wanted = target - captured;
        }
        const uint32_t timeout = budget_ms < IO_TIMEOUT_MS ? budget_ms : IO_TIMEOUT_MS;
        size_t read = 0;
        err = i2s_channel_read(channel, capture[captured / CAPTURE_BLOCK] + in_block,
                               wanted, &read, timeout);
        captured += read;
        if (err != ESP_OK && err != ESP_ERR_TIMEOUT) {
            break;
        }
    }
    const bool stopped = atomic_load(&stop_requested);
    if (!teardown(channel, enabled)) {
        return ATOM_FAILED;
    }
    if (stopped) {
        return ATOM_STOPPED;
    }
    const size_t tolerated_tail = 10 * CAPTURE_BYTES_PER_MS;
    if (!enabled || (err != ESP_OK && err != ESP_ERR_TIMEOUT) || !captured ||
        captured % sizeof(int16_t) || target - captured > tolerated_tail || atomic_load(&overflow)) {
        ESP_LOGW("atom_audio", "PDM capture incomplete (%d, %u bytes)", err, (unsigned)captured);
        return ATOM_FAILED;
    }
    return ATOM_COMPLETED;
}

static void fill_tone(int16_t *samples, size_t start, size_t total)
{
    static const int16_t sine[] = {
        0, 1087, 2100, 2970, 3637, 4057, 4200, 4057, 3637, 2970, 2100, 1087,
        0, -1087, -2100, -2970, -3637, -4057, -4200, -4057, -3637, -2970, -2100, -1087,
    };
    for (size_t i = 0; i < PLAY_FRAMES; ++i) {
        const size_t frame = start + i;
        int32_t value = 0;
        if (frame < total) {
            size_t taper = total - 1 - frame;
            taper = taper < frame ? taper : frame;
            taper = taper < PLAY_TAPER_FRAMES ? taper : PLAY_TAPER_FRAMES;
            value = (sine[frame % (sizeof(sine) / sizeof(sine[0]))] * (int32_t)taper) /
                    PLAY_TAPER_FRAMES;
        }
        samples[2 * i] = 0;
        samples[2 * i + 1] = (int16_t)value;
    }
}

static bool reload_tone(i2s_chan_handle_t channel, i2s_event_data_t *event, void *context)
{
    playback_t *playback = context;
    if (playback->next_frame < playback->frames) {
        fill_tone(event->dma_buf, playback->next_frame, playback->frames);
        playback->next_frame += PLAY_FRAMES;
    }
    atomic_fetch_add_explicit(&playback->sent_blocks, 1, memory_order_relaxed);
    return false;
}

static atom_outcome_t play_audio(int duration)
{
    i2s_chan_handle_t channel = NULL;
    i2s_chan_config_t driver = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
    driver.dma_desc_num = DMA_COUNT;
    driver.dma_frame_num = PLAY_FRAMES;
    driver.auto_clear_before_cb = true;
    const i2s_std_config_t speaker = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(PLAY_RATE),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO),
        .gpio_cfg = {.mclk = I2S_GPIO_UNUSED, .bclk = GPIO_NUM_19, .ws = GPIO_NUM_33,
                     .dout = GPIO_NUM_22, .din = I2S_GPIO_UNUSED},
    };
    playback_t playback = {.frames = (size_t)duration * (PLAY_RATE / 1000)};
    const i2s_event_callbacks_t callbacks = {.on_sent = reload_tone};
    esp_err_t err = i2s_new_channel(&driver, &channel, NULL);
    if (err == ESP_OK) {
        err = i2s_channel_init_std_mode(channel, &speaker);
    }
    if (err == ESP_OK) {
        err = i2s_channel_register_event_callback(channel, &callbacks, &playback);
    }
    for (size_t i = 0; i < DMA_COUNT && err == ESP_OK; ++i) {
        int16_t samples[PLAY_FRAMES * 2];
        size_t loaded = 0;
        fill_tone(samples, playback.next_frame, playback.frames);
        err = i2s_channel_preload_data(channel, samples, sizeof(samples), &loaded);
        if (err == ESP_OK && loaded != sizeof(samples)) {
            err = ESP_FAIL;
        }
        playback.next_frame += PLAY_FRAMES;
    }
    const bool start = err == ESP_OK && !atomic_load(&stop_requested);
    const int64_t deadline = esp_timer_get_time() + (int64_t)(duration + PLAY_DRAIN_MS) * 1000;
    if (start) {
        err = i2s_channel_enable(channel);
    }
    const bool enabled = start && err == ESP_OK;
    const unsigned needed = (playback.frames + PLAY_FRAMES - 1) / PLAY_FRAMES + 1;
    while (enabled && !atomic_load(&stop_requested) && esp_timer_get_time() < deadline &&
           atomic_load_explicit(&playback.sent_blocks, memory_order_relaxed) < needed) {
        vTaskDelay(1);
    }
    const bool stopped = atomic_load(&stop_requested);
    const bool sent = atomic_load_explicit(&playback.sent_blocks, memory_order_relaxed) >= needed;
    if (!teardown(channel, enabled)) {
        return ATOM_FAILED;
    }
    if (sent) {
        return ATOM_COMPLETED;
    }
    if (stopped) {
        return ATOM_STOPPED;
    }
    ESP_LOGW("atom_audio", "I2S playback incomplete (%d)", err);
    return ATOM_FAILED;
}

static void audio_task(void *context)
{
    atom_command_t command;
    while (xQueueReceive(commands, &command, portMAX_DELAY) == pdTRUE) {
        atom_result_t result = {.action = command.action, .outcome = ATOM_FAILED};
        memcpy(result.id, command.id, sizeof(result.id));
        const int maximum = command.action == ATOM_RECORD ? ATOM_RECORD_MAX_MS : ATOM_PLAY_MAX_MS;
        const int duration = command.duration_ms < maximum ? command.duration_ms : maximum;
        if (!teardown_fault && duration > 0) {
            result.outcome = command.action == ATOM_RECORD ? record_audio(duration) : play_audio(duration);
        }
        if (result.outcome != ATOM_COMPLETED) {
            atom_capture_clear();
        }
        xQueueSend(results, &result, portMAX_DELAY);
    }
}

bool atom_audio_init(void)
{
    audio_pins_idle();
    commands = xQueueCreate(1, sizeof(atom_command_t));
    results = xQueueCreate(1, sizeof(atom_result_t));
    return commands && results &&
           xTaskCreatePinnedToCore(audio_task, "atom_audio", 4096, NULL, AUDIO_PRIORITY, NULL, 1) == pdPASS;
}

void atom_audio_start(const atom_command_t *command)
{
    atomic_store(&stop_requested, false);
    xQueueSend(commands, command, 0);
}

void atom_audio_stop(void)
{
    atomic_store(&stop_requested, true);
}

bool atom_audio_result(atom_result_t *result)
{
    return xQueueReceive(results, result, 0) == pdTRUE;
}
