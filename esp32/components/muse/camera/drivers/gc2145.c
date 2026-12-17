/* UNIHIKER K10 GC2145 capture backend.
 * Wiring: DFRobot/framework-arduinounihiker, tools/sdk/esp32s3/include/modules/
 * camera/who_camera.h. SCCB shares I2C0; the board owns XL9535 P01 reset.
 */
#include "gc2145.h"
#include "../k10_camera_config.h"
#include "../k10_camera_diag.h"
#include <stdlib.h>
#include <string.h>
#include "camera.h"
#include "driver/i2c_master.h"
#include "esp_camera.h"
#include "esp_heap_caps.h"
#include "esp_log.h"
#include "esp_timer.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "img_converters.h"

static const char *TAG = "k10.camera";
static k10_camera_reset_fn s_reset;

typedef struct {
    uint8_t *data;
    size_t len;
    bool overflow;
} jpeg_output_t;

/* esp32-camera's encoder ignores short callback writes, so track overflow
 * separately and discard the entire encoded image if it exceeds the limit. */
static size_t jpeg_write(void *arg, size_t index, const void *data, size_t len)
{
    jpeg_output_t *out = arg;
    if (out->overflow || index > K10_CAMERA_JPEG_MAX ||
        len > K10_CAMERA_JPEG_MAX - index) {
        out->overflow = true;
        return 0;
    }
    if (len) memcpy(out->data + index, data, len);
    out->len = index + len;
    return len;
}

static esp_err_t capture(camera_frame_t *out)
{
    if (!s_reset) return ESP_ERR_INVALID_STATE;
    esp_err_t err = s_reset(false);
    if (err != ESP_OK) return err;
    vTaskDelay(pdMS_TO_TICKS(K10_CAMERA_RESET_HOLD_MS));
    err = s_reset(true);
    if (err != ESP_OK) return err;
    vTaskDelay(pdMS_TO_TICKS(K10_CAMERA_RESET_RELEASE_MS));

    camera_config_t config = {
        .pin_pwdn = -1, .pin_reset = -1, .pin_xclk = K10_CAMERA_PIN_XCLK,
        .pin_sccb_sda = -1, .pin_sccb_scl = -1, .sccb_i2c_port = I2C_NUM_0,
        .pin_d0 = K10_CAMERA_PIN_D0, .pin_d1 = K10_CAMERA_PIN_D1, .pin_d2 = K10_CAMERA_PIN_D2, .pin_d3 = K10_CAMERA_PIN_D3,
        .pin_d4 = K10_CAMERA_PIN_D4, .pin_d5 = K10_CAMERA_PIN_D5, .pin_d6 = K10_CAMERA_PIN_D6, .pin_d7 = K10_CAMERA_PIN_D7,
        .pin_vsync = K10_CAMERA_PIN_VSYNC, .pin_href = K10_CAMERA_PIN_HREF, .pin_pclk = K10_CAMERA_PIN_PCLK,
        .xclk_freq_hz = K10_CAMERA_XCLK_HZ,
        .ledc_timer = LEDC_TIMER_1, .ledc_channel = LEDC_CHANNEL_1,
        .pixel_format = PIXFORMAT_RGB565, .frame_size = K10_CAMERA_FRAME_SIZE,
        .fb_count = 1, .fb_location = CAMERA_FB_IN_PSRAM,
        .grab_mode = CAMERA_GRAB_WHEN_EMPTY,
    };
    bool started = false;
    camera_fb_t *fb = NULL;
    jpeg_output_t jpeg = {0};
    ESP_LOGI(TAG, "start capture: internal free=%u largest=%u",
             (unsigned)heap_caps_get_free_size(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT),
             (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT));
    /* A voice note or call can hold ~480 KB of PSRAM, so the full-size frame
     * may not fit. Step down through the sizes instead of failing outright:
     * QVGA needs only ~154 KB and still answers "what is this module". */
    static const struct { framesize_t size; unsigned width, height; } candidates[] = {
        { FRAMESIZE_VGA, 640, 480 },
        { FRAMESIZE_QVGA, 320, 240 },
    };
    int chosen = -1;
    for (size_t i = 0; i < sizeof candidates / sizeof candidates[0]; ++i) {
        const size_t frame_need = candidates[i].width * candidates[i].height * 2 + 4096;
        const int64_t memory_deadline = esp_timer_get_time() + 4000000;
        while (heap_caps_get_largest_free_block(MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT) < frame_need &&
               esp_timer_get_time() < memory_deadline) {
            vTaskDelay(pdMS_TO_TICKS(50));
        }
        const unsigned largest = heap_caps_get_largest_free_block(MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
        if ((unsigned)largest >= frame_need) { chosen = (int)i; break; }
        ESP_LOGW(TAG, "PSRAM short for %ux%u (largest=%u need=%u), stepping down",
                 candidates[i].width, candidates[i].height, largest, (unsigned)frame_need);
    }
    if (chosen < 0) { err = ESP_ERR_NO_MEM; goto done; }
    ESP_LOGI(TAG, "PSRAM before init: free=%u largest=%u frame_need=%u at %ux%u",
             (unsigned)heap_caps_get_free_size(MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT),
             (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT),
             (unsigned)(candidates[chosen].width * candidates[chosen].height * 2 + 4096),
             candidates[chosen].width, candidates[chosen].height);
    config.frame_size = candidates[chosen].size;
    err = esp_camera_init(&config);
    if (err != ESP_OK) goto done; /* Driver cleans up its failed init. */
    started = true;
#if INCLUDE_xTaskGetHandle
    /* The upstream driver doesn't check its task-creation result. Detect a
     * failed task allocation instead of waiting on a queue with no consumer. */
    if (!xTaskGetHandle("cam_task")) {
        ESP_LOGW(TAG, "camera task unavailable: internal largest=%u",
                 (unsigned)heap_caps_get_largest_free_block(MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT));
        err = ESP_ERR_NO_MEM;
        goto done;
    }
#endif
    sensor_t *sensor = esp_camera_sensor_get();
    if (!sensor || sensor->id.PID != GC2145_PID) {
        err = ESP_ERR_NOT_SUPPORTED;
        goto done;
    }
    /* GC2145 settings page 1, 0x13 is the AEC Y target (default 0x40). */
    int aec_before = -1, aec_after = -1;
    int aec_error = sensor->set_reg(sensor, 0xfe, 0xff, 1);
    if (!aec_error) {
        aec_before = sensor->get_reg(sensor, 0x13, 0xff);
        aec_error = sensor->set_reg(sensor, 0x13, 0xff, K10_CAMERA_AEC_TARGET);
        if (!aec_error) aec_after = sensor->get_reg(sensor, 0x13, 0xff);
    }
    int page_error = sensor->set_reg(sensor, 0xfe, 0xff, 0);
    ESP_LOGI(TAG, "AEC target: before=0x%02x requested=0x%02x readback=0x%02x",
             aec_before, K10_CAMERA_AEC_TARGET, aec_after);
    if (aec_error || page_error || aec_before < 0 || aec_after != K10_CAMERA_AEC_TARGET) {
        err = ESP_FAIL; goto done;
    }
    /* Let auto-exposure settle; all buffers belong to this request, so no
     * cached image from a previous conversation can be returned. */
    for (int i = 0; i <= K10_CAMERA_WARMUP_FRAMES; ++i) {
        fb = esp_camera_fb_get();
        if (!fb) { err = ESP_ERR_TIMEOUT; goto done; }
        int exposure_hi = sensor->get_reg(sensor, 0x03, 0xff);
        int exposure_lo = sensor->get_reg(sensor, 0x04, 0xff);
        int aec_enabled = sensor->get_reg(sensor, 0xb6, 0xff);
        ESP_LOGI(TAG, "AE settle frame=%d exposure_hi=0x%02x exposure_lo=0x%02x aec=0x%02x",
                 i, exposure_hi, exposure_lo, aec_enabled);
        if (i < K10_CAMERA_WARMUP_FRAMES) {
            esp_camera_fb_return(fb);
            fb = NULL;
            vTaskDelay(pdMS_TO_TICKS(K10_CAMERA_WARMUP_DELAY_MS));
        }
    }
    if (fb->format != PIXFORMAT_RGB565 || (int)fb->width != candidates[chosen].width ||
        (int)fb->height != candidates[chosen].height || fb->len != fb->width * fb->height * 2) {
        err = ESP_ERR_INVALID_SIZE;
        goto done;
    }
#if K10_CAMERA_JPEG_DUMP
    /* The driver assigns fb->len from its own count, so this line records the
     * geometry and PSRAM address the DMA actually filled. */
    ESP_LOGI(TAG, "raw frame: %ux%u format=%d len=%u buf=%p",
             (unsigned)fb->width, (unsigned)fb->height, (int)fb->format,
             (unsigned)fb->len, (void *)fb->buf);
#endif
    jpeg.data = heap_caps_malloc(K10_CAMERA_JPEG_MAX, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (!jpeg.data) { err = ESP_ERR_NO_MEM; goto done; }
    bool encoded = frame2jpg_cb(fb, K10_CAMERA_JPEG_QUALITY, jpeg_write, &jpeg);
    if (jpeg.overflow) {
        jpeg.len = 0;
        jpeg.overflow = false;
        encoded = frame2jpg_cb(fb, K10_CAMERA_JPEG_FALLBACK_QUALITY, jpeg_write, &jpeg);
    }
    if (!encoded || jpeg.overflow || jpeg.len < 4 || jpeg.data[0] != 0xff ||
        jpeg.data[1] != 0xd8 || jpeg.data[jpeg.len - 2] != 0xff ||
        jpeg.data[jpeg.len - 1] != 0xd9) {
        err = jpeg.overflow ? ESP_ERR_INVALID_SIZE : ESP_FAIL;
        goto done;
    }
    out->jpeg = jpeg.data;
    out->len = jpeg.len;
    out->width = fb->width;
    out->height = fb->height;
    jpeg.data = NULL;
    err = ESP_OK;
done:
    free(jpeg.data);
    if (fb) esp_camera_fb_return(fb);
    if (started) {
        esp_err_t stop = esp_camera_deinit();
        if (stop != ESP_OK) ESP_LOGW(TAG, "camera stop: %s", esp_err_to_name(stop));
    }
    /* Stop XCLK/free DMA and RGB buffers before returning the JPEG. Keep the
     * sensor in reset between requests; the shared I2C bus remains installed. */
    esp_err_t reset = s_reset(false);
    if (reset != ESP_OK) ESP_LOGW(TAG, "camera reset: %s", esp_err_to_name(reset));
    return err;
}

static void release(camera_frame_t *frame) { free((void *)frame->jpeg); }

void k10_gc2145_register(k10_camera_reset_fn reset)
{
    static const camera_driver_t driver = {
        .name = "GC2145 (UNIHIKER K10)",
        .max_width = K10_CAMERA_WIDTH, .max_height = K10_CAMERA_HEIGHT,
        .capture = capture, .release = release,
    };
    s_reset = reset;
    camera_register(&driver);
}
