#include "k10_photo_upload.h"
#include <string.h>
#include <stdio.h>
#include "cJSON.h"
#include "esp_log.h"
#include "esp_random.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/semphr.h"
#include "freertos/task.h"
#include "muse_link.h"
#include "muse_voice_call.h"

static SemaphoreHandle_t s_lock;
static uint32_t s_generation;
static bool s_done, s_overflow;
static int s_status;
static size_t s_len;
static char s_response[1024];

static void response(void *ctx, int status, const uint8_t *data, size_t len, bool end)
{
    uint32_t generation = (uint32_t)(uintptr_t)ctx;
    xSemaphoreTake(s_lock, portMAX_DELAY);
    if (generation != s_generation || s_done) { xSemaphoreGive(s_lock); return; }
    if (status) s_status = status;
    size_t room = sizeof(s_response) - 1 - s_len;
    if (len > room) { len = room; s_overflow = true; }
    if (len) memcpy(s_response + s_len, data, len);
    s_len += len; s_response[s_len] = 0;
    if (end || status < 0) s_done = true;
    xSemaphoreGive(s_lock);
}

static bool permitted(bool (*authorized)(void), int64_t deadline)
{
    return esp_timer_get_time() < deadline && muse_link_req_ready() &&
           (!authorized || authorized());
}

static bool send_part(int64_t stream, const char *data, size_t len, bool last,
                      bool (*authorized)(void), int64_t deadline)
{
    while (len) {
        size_t n = len > 2048 ? 2048 : len;
        if (!permitted(authorized, deadline)) return false;
        int64_t left_ms = (deadline - esp_timer_get_time()) / 1000;
        if (left_ms <= 0 || !muse_link_req_send(stream, data, n, last && n == len,
                                               left_ms > 200 ? 200 : (int)left_ms)) return false;
        data += n; len -= n;
    }
    return true;
}

bool k10_photo_upload(const char *base64, size_t len, int64_t deadline,
                      bool (*authorized)(void), char message_id[80])
{
    message_id[0] = 0;
    if (!base64 || !len || !permitted(authorized, deadline)) return false;
    if (!s_lock) s_lock = xSemaphoreCreateMutex();
    if (!s_lock) return false;
    const char *node = muse_voice_call_device_id();
    if (!node || !node[0]) return false;
    cJSON *body = cJSON_CreateObject();
    bool built = body && cJSON_AddStringToObject(body, "node_id", node) &&
        cJSON_AddStringToObject(body, "message", "Requested K10 camera photo. Use this attached image; do not capture again or copy base64.") &&
        cJSON_AddStringToObject(body, "output_modality", "text");
    char *json = built ? cJSON_PrintUnformatted(body) : NULL;
    cJSON_Delete(body);
    if (!json) return false;
    size_t head_len = strlen(json);
    if (!head_len || json[head_len - 1] != '}') { cJSON_free(json); return false; }
    json[--head_len] = 0;
    static const char image_head[] = ",\"items\":[{\"type\":\"image\",\"mime_type\":\"image/jpeg\",\"filename\":\"k10-photo.jpg\",\"data_base64\":\"";
    static const char tail[] = "\"}]}";
    xSemaphoreTake(s_lock, portMAX_DELAY);
    uint32_t generation = ++s_generation;
    if (!generation) generation = ++s_generation;
    s_done = s_overflow = false; s_status = 0; s_len = 0; s_response[0] = 0;
    xSemaphoreGive(s_lock);
    char request_id[64];
    snprintf(request_id, sizeof(request_id), "k10-photo-%08lx-%lu", (unsigned long)esp_random(), (unsigned long)generation);
    const char *headers[] = {"Content-Type", "application/json", "Accept", "application/json",
                             "x-app-id", "musegadget", "x-request-id", request_id, NULL};
    int64_t started = esp_timer_get_time();
    int64_t stream = muse_link_req_open("POST", "/chat/stream", headers, false, response,
                                       (void *)(uintptr_t)generation);
    bool sent = stream && send_part(stream, json, head_len, false, authorized, deadline) &&
        send_part(stream, image_head, sizeof(image_head) - 1, false, authorized, deadline) &&
        send_part(stream, base64, len, false, authorized, deadline) &&
        send_part(stream, tail, sizeof(tail) - 1, true, authorized, deadline);
    cJSON_free(json);
    bool done = false;
    while (sent && permitted(authorized, deadline)) {
        xSemaphoreTake(s_lock, portMAX_DELAY);
        done = s_done;
        xSemaphoreGive(s_lock);
        if (done) break;
        vTaskDelay(pdMS_TO_TICKS(10) ? pdMS_TO_TICKS(10) : 1);
    }
    xSemaphoreTake(s_lock, portMAX_DELAY);
    bool ok = sent && done && s_status == 200 && !s_overflow && permitted(authorized, deadline);
    if (ok) {
        cJSON *root = cJSON_Parse(s_response);
        cJSON *result = cJSON_GetObjectItemCaseSensitive(root, "result");
        cJSON *obj = cJSON_IsObject(result) ? result : root;
        const char *id = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(obj, "message_id"));
        ok = id && id[0] && strlen(id) < 80;
        if (ok) memcpy(message_id, id, strlen(id) + 1);
        cJSON_Delete(root);
    }
    done = s_done;
    int status = s_status;
    ++s_generation;
    xSemaphoreGive(s_lock);
    if (stream && !done) muse_link_req_cancel(stream);
    ESP_LOGI("k10.photo", "upload %s: HTTP %d, message_id=%s, %lld ms (no automatic retry)",
             ok ? "acknowledged" : "unconfirmed", status, message_id,
             (esp_timer_get_time() - started) / 1000);
    return ok;
}
