/* K10 camera feature: Muse result, captions, busy state and USB diagnostics. */
#include "k10_camera.h"
#include "k10_camera_config.h"
#include "k10_camera_diag.h"
#include "k10_photo_upload.h"
#include "drivers/gc2145.h"

#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "camera.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/idf_additions.h"
#include "freertos/task.h"
#include "mbedtls/base64.h"
#include "muse_state.h"

static const char *TAG = "k10.camera";
static atomic_bool s_active;

void k10_camera_register(k10_camera_reset_fn reset)
{
    k10_gc2145_register(reset);
}

bool k10_camera_active(void) { return atomic_load(&s_active); }

static cJSON *failure(const char *code, const char *message)
{
    cJSON *result = cJSON_CreateObject();
    cJSON_AddBoolToObject(result, "ok", false);
    cJSON *error = cJSON_AddObjectToObject(result, "error");
    cJSON_AddStringToObject(error, "code", code);
    cJSON_AddStringToObject(error, "message", message);
    return result;
}

static cJSON *camera_command(bool (*output_ok)(void), bool (*show)(const uint8_t *, size_t), bool upload)
{
    if (atomic_exchange(&s_active, true)) return failure("camera_busy", "camera is taking another photo");
    muse_state_set_caption("Taking a photo. Hold steady.");
    int64_t start = esp_timer_get_time();
    camera_frame_t frame;
    esp_err_t err = camera_capture(&frame);
    char *base64 = NULL;
    size_t bytes = 0, written = 0;
    int width = 0, height = 0;
    bool displayed = false;
    char message_id[80] = {0};
    bool upload_failed = false;
    if (err == ESP_OK) {
        bytes = frame.len;
        width = frame.width; height = frame.height;
        const int64_t captured_us = esp_timer_get_time() - start;
        /* Forensic copy of the exact JPEG that goes to the display and to Muse.
         * Compiled out unless K10_CAMERA_JPEG_DUMP is 1 (k10_camera_diag.h). */
        const int64_t dumped_us = k10_camera_dump_jpeg(frame.jpeg, frame.len, esp_timer_get_time);
        size_t capacity = (bytes + 2) / 3 * 4 + 1;
        base64 = heap_caps_malloc(capacity, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if (!base64) err = ESP_ERR_NO_MEM;
        else if (mbedtls_base64_encode((unsigned char *)base64, capacity, &written,
                                      frame.jpeg, frame.len) != 0) err = ESP_FAIL;
        if (err == ESP_OK) {
            const bool authorized = !output_ok || output_ok();
            if (!authorized) ESP_LOGW(TAG, "display: skipped, output not authorized");
            else if (!show) ESP_LOGW(TAG, "display: no show callback");
            else {
                displayed = show(frame.jpeg, frame.len);
                ESP_LOGI(TAG, "display: shown=%d for %dx%d, %u bytes",
                         (int)displayed, width, height, (unsigned)bytes);
            }
        }
        if (dumped_us > 0) {
            const unsigned chunks =
                (unsigned)((bytes + K10_CAMERA_DUMP_CHUNK - 1) / K10_CAMERA_DUMP_CHUNK);
            const unsigned chars = (unsigned)((bytes + 2) / 3 * 4) + chunks * 24u;
            const unsigned wire_ms =
                (unsigned)((unsigned long long)chars * 10000ull / (unsigned)K10_CAMERA_DUMP_BAUD);
            ESP_LOGW(TAG, "jpeg dump: %u bytes, %u chunks, printed in %lld ms, ~%u ms on the wire "
                     "at %d baud; capture+encode %lld ms, total %lld ms of the %d ms command budget",
                     (unsigned)bytes, chunks, dumped_us / 1000, wire_ms, K10_CAMERA_DUMP_BAUD,
                     captured_us / 1000, (esp_timer_get_time() - start) / 1000,
                     K10_CAMERA_COMMAND_TIMEOUT_MS);
            if (wire_ms > (unsigned)K10_CAMERA_COMMAND_TIMEOUT_MS)
                ESP_LOGE(TAG, "jpeg dump needs ~%u ms at %d baud, more than the %d ms command timeout",
                         wire_ms, K10_CAMERA_DUMP_BAUD, K10_CAMERA_COMMAND_TIMEOUT_MS);
        }
        camera_release(&frame);
    }
    if (err == ESP_OK && upload) {
        base64[written] = 0;
        if (!k10_photo_upload(base64, written, start + (int64_t)K10_CAMERA_COMMAND_TIMEOUT_MS * 1000, output_ok, message_id)) {
            err = ESP_FAIL; upload_failed = true;
        }
    }
    cJSON *result = NULL;
    if (err == ESP_OK && output_ok && !output_ok()) {
        free(base64);
        atomic_store(&s_active, false);
        return failure("proof_required", "camera output no longer authorized");
    }
    if (err == ESP_OK) {
        base64[written] = '\0';
        result = cJSON_CreateObject();
        cJSON *payload = cJSON_AddObjectToObject(result, "payload");
        if (!result || !payload || !cJSON_AddBoolToObject(result, "ok", true) ||
            !cJSON_AddStringToObject(payload, "format", upload ? "chat-image" : "jpeg-base64") ||
            !cJSON_AddStringToObject(payload, "mime_type", "image/jpeg") ||
            !(upload ? cJSON_AddStringToObject(payload, "message_id", message_id) : cJSON_AddStringToObject(payload, "data_base64", base64)) ||
            !cJSON_AddNumberToObject(payload, "width", width) ||
            !cJSON_AddNumberToObject(payload, "height", height) ||
            !cJSON_AddBoolToObject(payload, "displayed", displayed) ||
            !cJSON_AddNumberToObject(payload, "bytes", bytes)) {
            cJSON_Delete(result); result = NULL; err = ESP_ERR_NO_MEM;
        }
    }
    free(base64);
    if (err != ESP_OK) {
        const char *message = err == ESP_ERR_TIMEOUT ? "camera did not produce a frame"
            : err == ESP_ERR_NO_MEM ? "not enough memory to capture the photo"
            : err == ESP_ERR_NOT_SUPPORTED ? "GC2145 camera not detected"
            : err == ESP_ERR_INVALID_SIZE ? "camera frame invalid or JPEG exceeds 96 KB"
            : "camera capture failed";
        result = failure(upload_failed ? "photo_upload_unconfirmed" : "camera_capture_failed",
                         upload_failed ? "Photo captured but upload is unconfirmed. Check Muse chat before retrying; do not automatically recapture." : message);
        muse_state_set_caption(upload_failed ? "Upload unconfirmed. Check Muse chat." : "Photo failed. Please retry.");
        ESP_LOGW(TAG, "capture failed: %s", esp_err_to_name(err));
    } else {
        muse_state_set_caption(upload ? "Photo accepted by Muse." : "Photo captured locally.");
        ESP_LOGI(TAG, "captured %dx%d JPEG, %u bytes in %lld ms", width, height,
                 (unsigned)bytes, (esp_timer_get_time() - start) / 1000);
    }
    atomic_store(&s_active, false);
    return result;
}

cJSON *k10_camera_command(bool (*output_ok)(void), bool (*show)(const uint8_t *, size_t))
{ return camera_command(output_ok, show, true); }

cJSON *k10_camera_local_command(bool (*output_ok)(void), bool (*show)(const uint8_t *, size_t))
{ return camera_command(output_ok, show, false); }

#define STRINGIFY_VALUE_(value) #value
#define STRINGIFY_VALUE(value) STRINGIFY_VALUE_(value)

const char *k10_camera_description(void)
{
    return "Take a fresh photo of what the UNIHIKER K10 camera is pointing at. "
        "Use when the user asks you to look at or identify an object or read visible text. "
        "Returns one up-to " STRINGIFY_VALUE(K10_CAMERA_WIDTH) "x" STRINGIFY_VALUE(K10_CAMERA_HEIGHT)
        " JPEG (smaller if memory is tight) uploaded directly as a Muse chat image. Returns payload.message_id after server acknowledgement, "
        "format chat-image, width, height and bytes; no base64 transcription or manual saving is needed. "
        "Use the uploaded chat image. Never recapture automatically after an unconfirmed upload. Only captures when invoked; "
        "the user should keep the camera aimed until the photo is taken.";
}
