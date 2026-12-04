#include "audio.h"

#include <stdatomic.h>
#include <string.h>

#include "driver/gpio.h"
#include "driver/i2s_pdm.h"
#include "driver/i2s_std.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/queue.h"
#include "freertos/task.h"
#include "provision.h"

enum {
    DMA_COUNT = 4,
    RECORD_MAX_MS = 4000,
    CAPTURE_FRAMES = 80,
    CAPTURE_BYTES_PER_MS = ATOM_RECORD_RATE / 1000 * sizeof(int16_t),
    CAPTURE_STOP_MARGIN_US = 2000,
    IO_TIMEOUT_MS = 8,
    TONE_MAX_MS = 900,
    PLAY_FRAMES = 120,
    PLAY_TAPER_FRAMES = 480,
    PLAY_DRAIN_MS = 35,
    BUTTON_DEBOUNCE_US = 25000,
    AUDIO_PRIORITY = 8,
};

_Static_assert(RECORD_MAX_MS * CAPTURE_BYTES_PER_MS <= ATOM_PCM_LIMIT, "PCM size exceeds the protocol limit");
_Static_assert(__BYTE_ORDER__ == __ORDER_LITTLE_ENDIAN__, "PCM requires a little-endian target");

static const gpio_num_t audio_clock = GPIO_NUM_33;
static const gpio_num_t speaker_bclk = GPIO_NUM_19;
static const gpio_num_t speaker_data = GPIO_NUM_22;
static const gpio_num_t mic_data = GPIO_NUM_23;
static QueueHandle_t commands;
static QueueHandle_t results;
static TaskHandle_t observer;
static atomic_int stop_reason;
static atomic_int activity;
static bool teardown_fault;

typedef struct {
    atom_command_t command;
    atom_pcm_t *pcm;
    int64_t accepted_at;
} audio_job_t;

typedef struct {
    const atom_pcm_t *pcm;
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

static void set_activity(atom_action_t value)
{
    atomic_store(&activity, value);
    if (value != ATOM_IDLE) {
        xTaskNotifyGive(observer);
    }
}

static bool capture_overflow(i2s_chan_handle_t channel, i2s_event_data_t *event, void *context)
{
    atomic_bool *overflow = context;
    atomic_store_explicit(overflow, true, memory_order_relaxed);
    return false;
}

static atom_outcome_t record_audio(int duration, atom_pcm_t *pcm)
{
    const size_t target = (size_t)duration * CAPTURE_BYTES_PER_MS;
    if (!atom_pcm_reserve(pcm, target)) {
        return atom_audio_stop_reason() ? ATOM_STOPPED : ATOM_FAILED;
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
    const bool start = err == ESP_OK && !atom_audio_stop_reason();
    const int64_t deadline = esp_timer_get_time() + (int64_t)duration * 1000;
    if (start) {
        err = i2s_channel_enable(channel);
    }
    const bool enabled = start && err == ESP_OK;
    if (enabled) {
        set_activity(ATOM_RECORD);
    }
    while (enabled && pcm->size < target && !atom_audio_stop_reason()) {
        const int64_t budget_ms = (deadline - esp_timer_get_time() - CAPTURE_STOP_MARGIN_US) / 1000;
        if (budget_ms < 1 || atomic_load_explicit(&overflow, memory_order_relaxed)) {
            break;
        }
        const size_t in_block = pcm->size % ATOM_PCM_BLOCK;
        size_t wanted = CAPTURE_FRAMES * sizeof(int16_t);
        if (wanted > ATOM_PCM_BLOCK - in_block) {
            wanted = ATOM_PCM_BLOCK - in_block;
        }
        if (wanted > target - pcm->size) {
            wanted = target - pcm->size;
        }
        const uint32_t timeout = budget_ms < IO_TIMEOUT_MS ? budget_ms : IO_TIMEOUT_MS;
        uint8_t *const data = pcm->blocks[pcm->size / ATOM_PCM_BLOCK] + in_block;
        size_t read = 0;
        err = i2s_channel_read(channel, data, wanted, &read, timeout);
        pcm->size += read;
        if (err != ESP_OK && err != ESP_ERR_TIMEOUT) {
            break;
        }
    }
    const bool closed = teardown(channel, enabled);
    set_activity(ATOM_IDLE);
    if (!closed) {
        return ATOM_FAILED;
    }
    if (atom_audio_stop_reason()) {
        pcm->size -= pcm->size % sizeof(int16_t);
        return ATOM_STOPPED;
    }
    const size_t tolerated_tail = 10 * CAPTURE_BYTES_PER_MS;
    if (!enabled || (err != ESP_OK && err != ESP_ERR_TIMEOUT) || !pcm->size ||
        pcm->size % sizeof(int16_t) || target - pcm->size > tolerated_tail || atomic_load(&overflow)) {
        ESP_LOGW("atom_audio", "PDM capture incomplete (%d, %u bytes)", err, (unsigned)pcm->size);
        return ATOM_FAILED;
    }
    return ATOM_COMPLETED;
}

static int16_t tone_sample(size_t frame, size_t total)
{
    static const int16_t sine[] = {
        0, 1087, 2100, 2970, 3637, 4057, 4200, 4057, 3637, 2970, 2100, 1087,
        0, -1087, -2100, -2970, -3637, -4057, -4200, -4057, -3637, -2970, -2100, -1087,
    };
    size_t taper = total - 1 - frame;
    taper = taper < frame ? taper : frame;
    taper = taper < PLAY_TAPER_FRAMES ? taper : PLAY_TAPER_FRAMES;
    return (sine[frame % (sizeof(sine) / sizeof(sine[0]))] * (int32_t)taper) / PLAY_TAPER_FRAMES;
}

static void fill_speaker(int16_t *samples, const playback_t *playback)
{
    for (size_t i = 0; i < PLAY_FRAMES; ++i) {
        const size_t frame = playback->next_frame + i;
        int16_t value = 0;
        if (frame < playback->frames) {
            if (playback->pcm) {
                const size_t offset = frame * sizeof(int16_t);
                const uint8_t *data = playback->pcm->blocks[offset / ATOM_PCM_BLOCK] +
                                      offset % ATOM_PCM_BLOCK;
                value = (int16_t)((unsigned)data[0] | (unsigned)data[1] << 8);
            } else {
                value = tone_sample(frame, playback->frames);
            }
        }
        samples[2 * i] = 0;
        samples[2 * i + 1] = value;
    }
}

static bool reload_speaker(i2s_chan_handle_t channel, i2s_event_data_t *event, void *context)
{
    playback_t *playback = context;
    if (playback->next_frame < playback->frames) {
        fill_speaker(event->dma_buf, playback);
        playback->next_frame += PLAY_FRAMES;
    }
    atomic_fetch_add_explicit(&playback->sent_blocks, 1, memory_order_relaxed);
    return false;
}

static atom_outcome_t play_audio(atom_action_t action, int sample_rate, size_t frames, const atom_pcm_t *pcm)
{
    i2s_chan_handle_t channel = NULL;
    i2s_chan_config_t driver = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
    driver.dma_desc_num = DMA_COUNT;
    driver.dma_frame_num = PLAY_FRAMES;
    driver.auto_clear_before_cb = true;
    const i2s_std_config_t speaker = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(sample_rate),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO),
        .gpio_cfg = {.mclk = I2S_GPIO_UNUSED, .bclk = GPIO_NUM_19, .ws = GPIO_NUM_33,
                     .dout = GPIO_NUM_22, .din = I2S_GPIO_UNUSED},
    };
    playback_t playback = {.pcm = pcm, .frames = frames};
    const i2s_event_callbacks_t callbacks = {.on_sent = reload_speaker};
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
        fill_speaker(samples, &playback);
        err = i2s_channel_preload_data(channel, samples, sizeof(samples), &loaded);
        if (err == ESP_OK && loaded != sizeof(samples)) {
            err = ESP_FAIL;
        }
        playback.next_frame += PLAY_FRAMES;
    }
    const bool start = err == ESP_OK && !atom_audio_stop_reason();
    const int duration = (frames * 1000 + sample_rate - 1) / sample_rate;
    const int64_t deadline = esp_timer_get_time() + (int64_t)(duration + PLAY_DRAIN_MS) * 1000;
    if (start) {
        err = i2s_channel_enable(channel);
    }
    const bool enabled = start && err == ESP_OK;
    if (enabled) {
        set_activity(action);
    }
    const unsigned needed = (playback.frames + PLAY_FRAMES - 1) / PLAY_FRAMES + 1;
    while (enabled && !atom_audio_stop_reason() && esp_timer_get_time() < deadline &&
           atomic_load_explicit(&playback.sent_blocks, memory_order_relaxed) < needed) {
        vTaskDelay(1);
    }
    const bool sent = atomic_load_explicit(&playback.sent_blocks, memory_order_relaxed) >= needed;
    const bool closed = teardown(channel, enabled);
    set_activity(ATOM_IDLE);
    if (!closed) {
        return ATOM_FAILED;
    }
    if (atom_audio_stop_reason()) {
        return ATOM_STOPPED;
    }
    if (sent) {
        return ATOM_COMPLETED;
    }
    ESP_LOGW("atom_audio", "I2S playback incomplete (%d)", err);
    return ATOM_FAILED;
}

static atom_outcome_t wait_for_pair(int64_t accepted_at, int duration_ms)
{
    const int64_t deadline = accepted_at + (int64_t)duration_ms * 1000;
    bool pressed = atom_button_pressed();
    bool armed = !pressed;
    int64_t changed = esp_timer_get_time();
    while (!atom_audio_stop_reason()) {
        const int64_t now = esp_timer_get_time();
        if (now >= deadline) {
            break;
        }
        const bool down = atom_button_pressed();
        if (down != pressed) {
            pressed = down;
            changed = now;
        } else if (now - changed >= BUTTON_DEBOUNCE_US) {
            if (pressed && armed) {
                return ATOM_COMPLETED;
            }
            armed = !pressed;
        }
        vTaskDelay(pdMS_TO_TICKS(5));
    }
    return atom_audio_stop_reason() ? ATOM_STOPPED : ATOM_FAILED;
}

static atom_outcome_t run_audio(const audio_job_t *job)
{
    const atom_command_t *command = &job->command;
    if (atom_audio_stop_reason()) {
        return ATOM_STOPPED;
    }
    if (command->action == ATOM_PAIR) {
        return wait_for_pair(job->accepted_at, command->duration_ms);
    }
    if (teardown_fault) {
        return ATOM_FAILED;
    }
    if (command->action == ATOM_PLAY_AUDIO) {
        return play_audio(ATOM_PLAY_AUDIO, command->sample_rate,
                          job->pcm->size / sizeof(int16_t), job->pcm);
    }
    if (command->duration_ms <= 0) {
        return ATOM_FAILED;
    }
    if (command->action == ATOM_RECORD) {
        const int duration = command->duration_ms < RECORD_MAX_MS ? command->duration_ms : RECORD_MAX_MS;
        return record_audio(duration, job->pcm);
    }
    const int duration = command->duration_ms < TONE_MAX_MS ? command->duration_ms : TONE_MAX_MS;
    return play_audio(ATOM_PLAY, ATOM_PLAY_RATE, (size_t)duration * (ATOM_PLAY_RATE / 1000), NULL);
}

static void audio_task(void *context)
{
    audio_job_t job;
    while (xQueueReceive(commands, &job, portMAX_DELAY) == pdTRUE) {
        atom_result_t result = {.action = job.command.action, .outcome = run_audio(&job)};
        result.finished_at = esp_timer_get_time();
        memcpy(result.id, job.command.id, sizeof(result.id));
        xQueueSend(results, &result, portMAX_DELAY);
        xTaskNotifyGive(observer);
    }
}

bool atom_audio_init(void)
{
    audio_pins_idle();
    observer = xTaskGetCurrentTaskHandle();
    commands = xQueueCreate(1, sizeof(audio_job_t));
    results = xQueueCreate(1, sizeof(atom_result_t));
    return commands && results &&
           xTaskCreatePinnedToCore(audio_task, "atom_audio", 4096, NULL, AUDIO_PRIORITY, NULL, 1) == pdPASS;
}

void atom_audio_prepare(void)
{
    atomic_store(&stop_reason, ATOM_STOP_NONE);
}

bool atom_audio_start(const atom_command_t *command, atom_pcm_t *pcm)
{
    const audio_job_t job = {.command = *command, .pcm = pcm, .accepted_at = esp_timer_get_time()};
    return xQueueSend(commands, &job, 0) == pdTRUE;
}

void atom_audio_stop(bool keep_pcm)
{
    if (!keep_pcm) {
        atomic_store(&stop_reason, ATOM_STOP_DISCARD);
        return;
    }
    int expected = ATOM_STOP_NONE;
    atomic_compare_exchange_strong(&stop_reason, &expected, ATOM_STOP_KEEP);
}

atom_stop_t atom_audio_stop_reason(void)
{
    return atomic_load(&stop_reason);
}

atom_action_t atom_audio_activity(void)
{
    return atomic_load(&activity);
}

bool atom_audio_result(atom_result_t *result)
{
    return xQueueReceive(results, result, 0) == pdTRUE;
}
