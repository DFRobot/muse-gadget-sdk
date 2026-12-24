#include "k10_sensors.h"
#include "k10_catalog.h"
#include "sensor_manager.h"
#include <math.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdarg.h>
#include "esp_attr.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "sdkconfig.h"
#if CONFIG_MUSE_REALTIME_VOICE
#include "k10_light_message.h"
#include "k10_light_policy.h"
#include "muse_settings.h"
#include "muse_state.h"
#include "muse_voice.h"
#endif

static const char *TAG = "k10.sensors";
#include "driver/gpio.h"
#include "freertos/FreeRTOS.h"
#include <string.h>

#define K10_LAMP_PIN GPIO_NUM_1  /* K10 edge P0, active high */
static portMUX_TYPE lamp_lock = portMUX_INITIALIZER_UNLOCKED;
static bool lamp_ready, lamp_live;
static int lamp_grant;
static int64_t lamp_until;

void k10_lamp_init(void)
{
    const gpio_config_t cfg = { .pin_bit_mask = 1ULL << K10_LAMP_PIN,
        .mode = GPIO_MODE_INPUT_OUTPUT, .pull_down_en = GPIO_PULLDOWN_ENABLE };
    lamp_ready = gpio_set_level(K10_LAMP_PIN, 0) == ESP_OK && gpio_config(&cfg) == ESP_OK &&
                 gpio_set_level(K10_LAMP_PIN, 0) == ESP_OK && !gpio_get_level(K10_LAMP_PIN);
    ESP_LOGI(TAG, "lamp: P0 init %s", lamp_ready ? "low" : "unavailable");
}

void k10_lamp_call(bool live)
{
    portENTER_CRITICAL(&lamp_lock);
    lamp_live = live;
    lamp_grant = 0;
    portEXIT_CRITICAL(&lamp_lock);
}

static int lamp_intent(const char *text)
{
    char words[128];
    size_t used = 0;
    if (!text || strlen(text) >= sizeof(words)) return 0;
    while (*text) {
        if (!strncmp(text, "，", 3) || !strncmp(text, "。", 3) || !strncmp(text, "！", 3)) {
            text += 3;
            continue;
        }
        unsigned char c = *text++;
        if (strchr(" ,.!\t\r\n", c)) continue;
        words[used++] = c >= 'A' && c <= 'Z' ? c + 32 : c;
    }
    words[used] = 0;
    const char *q = words;
    if (!strncmp(q, "好的", 6)) q += 6;
    if (!strncmp(q, "请", 3)) q += 3;
    if (!strncmp(q, "帮我", 6)) q += 6;
    if (!strncmp(q, "please", 6)) q += 6;
    static const char *const pairs[][2] = {
        {"开灯", "关灯"}, {"打开灯", "关闭灯"}, {"打开台灯", "关闭台灯"},
        {"把灯打开", "把灯关掉"}, {"把台灯打开", "把台灯关掉"}, {"打开桌灯", "关闭桌灯"},
        {"把灯开启", "把灯关闭"}, {"开一下灯", "关一下灯"}, {"开下灯", "关下灯"},
        {"开台灯", "关台灯"}, {"开启台灯", "关掉台灯"}, {"turnonthelamp", "turnoffthelamp"},
        {"turnonthedesklamp", "turnoffthedesklamp"}, {"turnonthelight", "turnoffthelight"},
    };
    for (size_t i = 0; i < sizeof(pairs)/sizeof(pairs[0]); ++i) {
        if (!strcmp(q, pairs[i][0])) return 1;
        if (!strcmp(q, pairs[i][1])) return -1;
    }
    return 0;
}

void k10_lamp_heard(const char *text)
{
    int intent = lamp_intent(text);
    portENTER_CRITICAL(&lamp_lock);
    lamp_grant = lamp_live ? intent : 0;
    lamp_until = esp_timer_get_time() + 15000000LL;
    portEXIT_CRITICAL(&lamp_lock);
    if (intent) ESP_LOGI(TAG, "lamp: explicit %s request", intent > 0 ? "on" : "off");
}

static const char *lamp_apply(int action, int *level)
{
    const char *error = NULL;
    portENTER_CRITICAL(&lamp_lock);
    if (!lamp_ready) error = "P0 unavailable";
    else if (action && (!lamp_live || lamp_grant != action || esp_timer_get_time() >= lamp_until)) {
        error = "Requires a fresh explicit matching spoken lamp command in this live call";
    } else if (action) {
        lamp_grant = 0;
        if (gpio_set_level(K10_LAMP_PIN, action > 0) != ESP_OK) error = "P0 write failed";
    }
    *level = lamp_ready ? gpio_get_level(K10_LAMP_PIN) : -1;
    if (!error && action && *level != (action > 0)) {
        gpio_set_level(K10_LAMP_PIN, 0);
        error = "P0 readback mismatch";
    }
    portEXIT_CRITICAL(&lamp_lock);
    return error;
}

cJSON *k10_lamp_command(const char *command)
{
    int action = !strcmp(command, "desk_lamp.on") ? 1 : !strcmp(command, "desk_lamp.off") ? -1 : 0;
    int level;
    const char *error = lamp_apply(action, &level);
    ESP_LOGI(TAG, "lamp: %s %s P0=%d", command, error ? "denied/error" : "ok", level);
    cJSON *result = cJSON_CreateObject();
    if (!result) return NULL;
    cJSON_AddBoolToObject(result, "ok", !error);
    cJSON *body = cJSON_AddObjectToObject(result, error ? "error" : "payload");
    if (error) {
        cJSON_AddStringToObject(body, "code", "lamp_not_applied");
        cJSON_AddStringToObject(body, "message", error);
    } else {
        cJSON_AddNumberToObject(body, "p0_level", level);
        cJSON_AddBoolToObject(body, "output_on", level == 1);
    }
    return result;
}

static void append(char *out, size_t size, size_t *used, const char *format, ...)
    __attribute__((format(printf, 4, 5)));
static void append(char *out, size_t size, size_t *used, const char *format, ...)
{
    if (*used >= size) return;
    va_list args; va_start(args, format);
    int n = vsnprintf(out + *used, size - *used, format, args);
    va_end(args);
    if (n > 0) *used += (size_t)n < size - *used ? (size_t)n : size - *used - 1;
}

/* JSON and presentation enumerate the same registered channels. */
static cJSON *payload(const sensor_snapshot_t *snapshot, int64_t now)
{
    cJSON *out = cJSON_CreateObject();
    if (!out) return NULL;
    for (size_t i = 0; i < snapshot->count; ++i) {
        const sensor_reading_t *r = &snapshot->readings[i];
        const sensor_channel_t *channel = r->channel;
        if (!r->valid) {
            if (!cJSON_AddNullToObject(out, channel->key)) goto no_memory;
            continue;
        }
        cJSON *entry = cJSON_AddObjectToObject(out, channel->key);
        if (!entry) goto no_memory;
        if (channel->kind == SENSOR_VECTOR3) {
            cJSON *vector = cJSON_AddObjectToObject(entry, "value");
            if (!vector || !cJSON_AddNumberToObject(vector, "x", r->value.axis[0]) ||
                !cJSON_AddNumberToObject(vector, "y", r->value.axis[1]) ||
                !cJSON_AddNumberToObject(vector, "z", r->value.axis[2])) goto no_memory;
        } else if (!cJSON_AddNumberToObject(entry, "value", round(r->value.axis[0] * 100) / 100)) goto no_memory;
        if (!cJSON_AddStringToObject(entry, "unit", channel->unit) ||
            !cJSON_AddNumberToObject(entry, "age_s", (now - r->sampled_us) / 1000000.0)) goto no_memory;
        if (channel->estimated && !cJSON_AddBoolToObject(entry, "estimated", true)) goto no_memory;
    }
    return out;
no_memory:
    cJSON_Delete(out); return NULL;
}

cJSON *k10_sensors_command(void)
{
    sensor_snapshot_t snapshot; sensor_manager_snapshot(&snapshot);
    cJSON *result = cJSON_CreateObject();
    if (!result) return NULL;
    if (!snapshot.count) {
        cJSON_AddBoolToObject(result, "ok", false);
        cJSON *error = cJSON_AddObjectToObject(result, "error");
        cJSON_AddStringToObject(error, "code", "no_readings");
        cJSON_AddStringToObject(error, "message", "K10 sensor sampling is unavailable");
        return result;
    }
    cJSON *readings = payload(&snapshot, esp_timer_get_time());
    if (!readings) { cJSON_Delete(result); return NULL; }
    cJSON_AddBoolToObject(result, "ok", true); cJSON_AddItemToObject(result, "payload", readings);
    ESP_LOGI(TAG, "sensors.read: %u registered channels", (unsigned)snapshot.count);
    return result;
}

const char *k10_sensors_description(void)
{
    EXT_RAM_BSS_ATTR static char description[SENSOR_DESCRIPTION_BYTES];
    if (description[0]) return description;
    size_t used = 0;
    append(description, sizeof(description), &used,
           "Read UNIHIKER K10 onboard sensors. Each field has value, unit and age_s; "
           "missing/failed readings or readings older than %lld seconds are null. "
           "Call for current measurements; do not invent readings. Channels: ", (long long)(SENSOR_STALE_US / 1000000));
    for (size_t i = 0; i < K10_SENSOR_DRIVER_COUNT; ++i)
        for (size_t j = 0; j < K10_SENSOR_DRIVERS[i]->channel_count; ++j) {
            const sensor_channel_t *channel = &K10_SENSOR_DRIVERS[i]->channels[j];
            append(description, sizeof(description), &used, "%s (%s%s). %s ", channel->key,
                   channel->unit, channel->estimated ? ", estimated" : "", channel->note ? channel->note : "");
        }
    return description;
}

#if CONFIG_MUSE_REALTIME_VOICE
static void on_snapshot(const sensor_snapshot_t *snapshot)
{
    static k10_light_policy_t policy;
    sensor_snapshot_t fresh = *snapshot;
    const int64_t now = esp_timer_get_time();
    sensor_snapshot_expire(&fresh, now);
    const sensor_reading_t *light = sensor_snapshot_find(&fresh, "light");
    const bool idle = muse_state_mode(NULL) == MUSE_MODE_IDLE && !muse_voice_in_call();
    if (k10_light_policy_tick(&policy, muse_settings_light_care(), light && light->valid,
            light ? light->value.axis[0] : 0, muse_settings_light_lux(), idle, now)) {
        char message[K10_LIGHT_MESSAGE_BYTES];
        const int written = k10_light_message(message, sizeof(message), light->value.axis[0],
                                              muse_settings_light_lux());
        if (written < 0 || (size_t)written >= sizeof(message)) {
            /* Never send half an event: what a cut drops may be the sentence
             * that forbids a daylight claim. */
            ESP_LOGW(TAG, "low-light event needs %d of %u bytes; not sent", written, (unsigned)sizeof(message));
        } else if (!muse_voice_request_light_care(message)) {
            /* Off, in a call, busy or offline: the event is not sent at all,
             * rather than landing in the chat with nobody to speak it. */
            ESP_LOGW(TAG, "low-light care not queued");
        }
    }
}
#endif

void k10_sensors_start(i2c_master_bus_handle_t bus)
{
    if (!sensor_manager_start(bus, K10_SENSOR_DRIVERS, K10_SENSOR_DRIVER_COUNT,
#if CONFIG_MUSE_REALTIME_VOICE
                              on_snapshot
#else
                              NULL
#endif
                              ))
        ESP_LOGE(TAG, "Sensor manager initialization failed");
}
