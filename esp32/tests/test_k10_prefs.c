/*
 * Copyright (c) Meta Platforms, Inc. and affiliates.
 *
 * Licensed under the Apache License, Version 2.0 (the "License");
 * you may not use this file except in compliance with the License.
 * You may obtain a copy of the License at
 *
 *     http://www.apache.org/licenses/LICENSE-2.0
 *
 * Unless required by applicable law or agreed to in writing, software
 * distributed under the License is distributed on an "AS IS" BASIS,
 * WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
 * See the License for the specific language governing permissions and
 * limitations under the License.
 */

/* Settings host test: keep the fake NVS across boots. */
#include <assert.h>
#include <string.h>
#include "muse_settings.h"
#include "muse_owner_keys.h"
#ifdef _MSC_VER
#define atomic_bool bool
#define atomic_uint unsigned
#define atomic_store(p, v) (*(p) = (v))
#define atomic_load(p) (*(p))
#else
#include <stdatomic.h>
#endif
#define ESP_OK 0
#define ESP_FAIL -1
#define ESP_ERR_NVS_NO_FREE_PAGES -2
#define ESP_ERR_NVS_NEW_VERSION_FOUND -3
#define ESP_ERROR_CHECK(x) assert((x) == ESP_OK)
#define ESP_LOGI(tag, ...) ((void)(tag))
#define ESP_LOGW(tag, ...) ((void)(tag))
#define NVS_READWRITE 1
#define xSemaphoreCreateMutex() 1
#define muse_server_noise_allowed(host) true
#define strlcpy(dst, src, len) memcpy(dst, src, sizeof(src))
typedef int SemaphoreHandle_t, nvs_handle_t;
static int commits, notices;
static int volume = -1, speaker = -1, wifi = -1, aec = -1;
static int nvs_flash_init(void) { return ESP_OK; }
static int nvs_flash_erase(void) { assert(0); return ESP_FAIL; }
static int nvs_open(const char *ns, int mode, int *h) { (void)ns; (void)mode; *h = 1; return ESP_OK; }
static int nvs_commit(int h) { assert(h == 1); ++commits; return ESP_OK; }
static int *slot(const char *key) {
    if (!strcmp(key, "volume")) return &volume;
    if (!strcmp(key, "speaker")) return &speaker;
    if (!strcmp(key, "wifi_on")) return &wifi;
    if (!strcmp(key, "call_aec")) return &aec;
    return NULL;
}
static int nvs_get_u8(int h, const char *key, uint8_t *v) {
    assert(h == 1);
    int *p = slot(key);
    if (!p || *p < 0) return ESP_FAIL;
    *v = (uint8_t)*p;
    return ESP_OK;
}
static int nvs_set_u8(int h, const char *key, uint8_t v) {
    assert(h == 1 && slot(key));
    *slot(key) = v;
    return ESP_OK;
}
static int nvs_get_u16(int h, const char *key, uint16_t *v) {
    (void)h; (void)key; (void)v; return ESP_FAIL;
}
static int nvs_get_str(int h, const char *key, char *v, size_t *n) {
    (void)h; (void)key; (void)v; (void)n; return ESP_FAIL;
}

#ifdef _MSC_VER
#pragma warning(push)
#pragma warning(disable: 4244) /* Production clampi results fit in uint8_t. */
#endif
#include "prefs.inc"
#ifdef _MSC_VER
#pragma warning(pop)
#endif

static void changed(muse_setting_t what) {
    assert(what == MUSE_SETTING_VOLUME || what == MUSE_SETTING_SPEAKER);
    ++notices;
}

int main(void) {
    (void)s_text_default; /* Its getter is outside the excerpt. */
    assert(muse_settings_init() == ESP_OK && muse_settings_wifi_on());
#if CONFIG_MUSE_BOARD_DFROBOT_UNIHIKER_K10 && CONFIG_MUSE_REALTIME_VOICE
    assert(muse_settings_call_aec());
#endif
    wifi = aec = speaker = 0; volume = 65;
    assert(muse_settings_init() == ESP_OK && !commits);
    assert(!muse_settings_speaker_on() && muse_settings_saved_speaker_volume() == 0);
    assert(muse_settings_volume() == 65);
    s_listener = changed;
#if CONFIG_MUSE_BOARD_DFROBOT_UNIHIKER_K10
    assert(muse_settings_wifi_on());
#if CONFIG_MUSE_REALTIME_VOICE
    assert(muse_settings_call_aec());
#endif
    muse_settings_set_volume_ram(30);
    assert(muse_settings_speaker_on() && !commits && muse_settings_saved_speaker_volume() == 0);
    muse_settings_set_volume(30);
    assert(!muse_settings_volume_is_ram() && speaker == 1 && volume == 30);
    assert(commits == 1 && notices == 2);
    muse_settings_set_volume(0);
    assert(!muse_settings_speaker_on() && !speaker && !volume);
    muse_settings_set_volume_by(40, MUSE_VOL_BY_PHONE);
    assert(volume == 40 && !speaker);
    muse_settings_set_volume_ram(80);
    muse_settings_volume_restore();
    assert(!muse_settings_speaker_on() && muse_settings_volume() == 40 && commits == 3);
    muse_settings_set_volume(101);
    assert(volume == 100 && speaker == 1 && muse_settings_saved_speaker_volume() == 100);
#else
    assert(!muse_settings_wifi_on());
    muse_settings_set_volume(30);
    assert(!speaker && volume == 30);
#endif
    return 0;
}
