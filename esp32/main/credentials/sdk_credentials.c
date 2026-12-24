#include "sdkconfig.h"
#include "sdk_credentials.h"
#include "tts_credentials.h"
#include "usb/usb_mode.h"
#include "config_store.h"
#include "identity.h"
#include "wifi_known.h"
#include "muse_owner_keys.h"
#include "muse_restart.h"
#include "muse_settings.h"
#include "muse_voice.h"
#include "muse_wifi.h"
#include "nvs.h"
#include "cJSON.h"
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include <stdatomic.h>
#include <stdio.h>
#include <string.h>

#define SDK_TOKEN_KEY "sdk_token"
static atomic_bool s_enabled, s_ready, s_busy;

void sdk_credentials_init(void)
{
    tts_credentials_init();
    if (!identity_sdk_token()) muse_usb_mode_request();
}

void sdk_credentials_link_ready(void)
{
    atomic_store(&s_ready, true);
}

bool muse_usb_mode_request(void)
{
    atomic_store(&s_enabled, true);
    return true;
}

bool muse_usb_mode_enabled(void) { return atomic_load(&s_enabled); }
const char *muse_usb_mode_name(void) { return muse_usb_mode_enabled() ? "On" : "Off"; }

static void wipe(void *memory, size_t size)
{
    volatile unsigned char *p = memory;
    while (size--) *p++ = 0;
}

static void discard(cJSON *root)
{
    cJSON *field;
    cJSON_ArrayForEach(field, root) {
        if (cJSON_IsString(field)) wipe(field->valuestring, strlen(field->valuestring));
    }
    cJSON_Delete(root);
}

/* The active Wi-Fi list lives in Link. Also remove dormant pre-Link copies. */
static bool erase_legacy_wifi(void)
{
    nvs_handle_t h;
    esp_err_t e = nvs_open(MUSE_SETTINGS_NS, NVS_READWRITE, &h);
    if (e != ESP_OK) return false;
    esp_err_t ssid = nvs_erase_key(h, "ssid"), pass = nvs_erase_key(h, "pass");
    bool ok = (ssid == ESP_OK || ssid == ESP_ERR_NVS_NOT_FOUND) &&
              (pass == ESP_OK || pass == ESP_ERR_NVS_NOT_FOUND) && nvs_commit(h) == ESP_OK;
    nvs_close(h);
    return ok;
}

static const char *save_wifi(cJSON *root)
{
    const char *ssid = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "ssid"));
    const char *pass = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "password"));
    if (!ssid || !*ssid || strlen(ssid) > WIFI_KNOWN_SSID_MAX || !pass ||
        strlen(pass) > WIFI_KNOWN_PASS_MAX || strpbrk(ssid, "\r\n") || strpbrk(pass, "\r\n")) return "invalid_wifi";
    char name[WIFI_KNOWN_SSID_MAX + 1], check[WIFI_KNOWN_PASS_MAX + 1];
    bool ok = wifi_known_remember(ssid, pass, -1) &&
              config_get_str("ssid", name, sizeof(name)) && !strcmp(name, ssid) &&
              config_get_str("password", check, sizeof(check)) && !strcmp(check, pass);
    wipe(check, sizeof(check));
    return ok ? NULL : "storage_error";
}

static const char *save_tts(cJSON *root)
{
    muse_tts_config_t config = {0};
    const char *key = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "api_key"));
    const char *voice = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "voice"));
    const char *language = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "language"));
    if (!voice || !*voice) voice = MUSE_TTS_DEFAULT_VOICE;
    if (!language || !*language) language = "en";
    if (!key || strlen(key) >= sizeof(config.api_key) || strlen(voice) >= sizeof(config.voice) ||
        strlen(language) >= sizeof(config.language)) return "invalid_tts";
    strcpy(config.api_key, key);
    strcpy(config.voice, voice);
    strcpy(config.language, language);
    const char *error = !tts_credentials_valid(&config) ? "invalid_tts" :
                        !tts_credentials_save(&config) ? "storage_error" : NULL;
    wipe(&config, sizeof(config));
    return error;
}

static const char *test_tts(cJSON *root)
{
    cJSON *long_test = cJSON_GetObjectItemCaseSensitive(root, "long");
    if (long_test && !cJSON_IsBool(long_test)) return "invalid_request";
    bool configured, restart;
    if (!tts_credentials_status(&configured, &restart, NULL)) return "storage_error";
    if (restart) return "restart_required";
    if (!configured || !muse_tts_configured()) return "tts_not_configured";
    if (!muse_wifi_connected()) return "wifi_offline";
    if (!muse_settings_speaker_on()) return "speaker_off";
    return muse_voice_request_ttstest(cJSON_IsTrue(long_test)) ? NULL : "busy";
}

static void reply(const char *id, bool configured, bool restart, bool readable)
{
    cJSON *json = cJSON_CreateObject();
    if (!json) return; /* Host times out and can query again; never invent an ACK. */
    cJSON_AddNumberToObject(json, "v", 1);
    cJSON_AddBoolToObject(json, "runtime_only", !CONFIG_GADGET_SDK_TOKEN[0]);
    cJSON_AddStringToObject(json, "id", id);
    cJSON_AddBoolToObject(json, "ok", true);
    cJSON_AddBoolToObject(json, "configured", configured);
    cJSON_AddBoolToObject(json, "sdk_storage_ok", readable);
    cJSON_AddBoolToObject(json, "active", identity_sdk_token() != NULL);
    cJSON_AddBoolToObject(json, "restart_required", restart);
    cJSON_AddStringToObject(json, "device", identity_node_id());
    cJSON_AddStringToObject(json, "board", CONFIG_MUSE_DEVICE_MODEL_NAME);
    cJSON_AddBoolToObject(json, "wifi_supported", true);
    cJSON_AddBoolToObject(json, "wifi_connected", muse_wifi_connected());
    cJSON_AddBoolToObject(json, "wifi_configured", config_key_lookup("ssid") == CONFIG_KEY_FOUND);
    bool tts_configured = false, tts_restart = false;
    muse_tts_config_t tts = {0};
    bool tts_ok = tts_credentials_status(&tts_configured, &tts_restart, &tts);
    cJSON_AddBoolToObject(json, "tts_supported", true);
    cJSON_AddBoolToObject(json, "tts_configured", tts_ok && tts_configured);
    cJSON_AddBoolToObject(json, "tts_active", muse_tts_configured());
    cJSON_AddBoolToObject(json, "tts_restart_required", tts_restart);
    cJSON_AddBoolToObject(json, "tts_storage_ok", tts_ok);
    cJSON_AddStringToObject(json, "tts_voice", tts.voice);
    cJSON_AddStringToObject(json, "tts_language", tts.language);
    cJSON_AddStringToObject(json, "tts_state", muse_tts_last_state());
    cJSON_AddStringToObject(json, "tts_error", muse_tts_last_error());
    wipe(&tts, sizeof(tts));
    char *text = cJSON_PrintUnformatted(json);
    if (text) { printf("\n@sdk.config %s\n", text); fflush(stdout); }
    cJSON_free(text);
    cJSON_Delete(json);
}

static void reject(const char *id, const char *error)
{
    /* Only the validated correlation ID and fixed error words are reflected. */
    printf("\n@sdk.config {\"v\":1,\"id\":\"%s\",\"ok\":false,\"error\":\"%s\"}\n", id, error);
    fflush(stdout);
}

static const char *apply(cJSON *root, const char *op)
{
    if (!strcmp(op, "status") || !strcmp(op, "restart")) return NULL;
    if (!strcmp(op, "save")) {
        const char *token = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "token"));
        if (!identity_sdk_token_valid(token)) return "invalid_token";
        return identity_set_sdk_token(token) ? NULL : "storage_error";
    }
    if (!strcmp(op, "clear")) return config_erase_key(SDK_TOKEN_KEY) ? NULL : "storage_error";
    if (!strcmp(op, "wifi.save")) return save_wifi(root);
    if (!strcmp(op, "wifi.clear")) {
        if (!cJSON_IsTrue(cJSON_GetObjectItemCaseSensitive(root, "confirm"))) return "invalid_request";
        return erase_legacy_wifi() && wifi_known_forget_all() &&
               config_key_lookup("ssid") == CONFIG_KEY_NOT_FOUND &&
               config_key_lookup("password") == CONFIG_KEY_NOT_FOUND &&
               config_key_lookup("wifi_others") == CONFIG_KEY_NOT_FOUND ? NULL : "storage_error";
    }
    if (!strcmp(op, "tts.save")) return save_tts(root);
    if (!strcmp(op, "tts.clear")) return tts_credentials_clear() ? NULL : "storage_error";
    if (!strcmp(op, "tts.test")) return test_tts(root);
    if (!strcmp(op, "tts.selftest")) {
        const char *state = muse_tts_last_state();
        if (!strcmp(state, "playing") || !strcmp(state, "buffering") || !strcmp(state, "connecting")) return "busy";
        return muse_tts_stream_selftest() ? NULL : "tts_selftest_failed";
    }
    if (!strcmp(op, "factory")) {
        /* Erase extra credentials before Link freezes writes and drops the binding. */
        return config_erase_key(SDK_TOKEN_KEY) && config_key_lookup(SDK_TOKEN_KEY) == CONFIG_KEY_NOT_FOUND &&
               tts_credentials_clear() && erase_legacy_wifi() && app_credentials_factory_locked() ? NULL : "storage_error";
    }
    return "invalid_request";
}

/* A temporary internal stack for NVS, reset and the stream self-test. No second serial reader. */
static void process(void *arg)
{
    cJSON *root = arg;
    const char *id = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "id"));
    const char *op = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "op"));
    if (!app_credentials_begin()) {
        reject(id, "busy");
    } else {
        const char *error = apply(root, op);
        bool reboot = !error && (!strcmp(op, "restart") || !strcmp(op, "factory"));
        /* Unrelated or damaged SDK storage must not block repair via status/clear. */
        char stored[IDENTITY_SDK_TOKEN_LEN + 1] = {0};
        config_key_lookup_t state = config_key_lookup(SDK_TOKEN_KEY);
        bool readable = state == CONFIG_KEY_NOT_FOUND || (state == CONFIG_KEY_FOUND &&
                        config_get_str(SDK_TOKEN_KEY, stored, sizeof(stored)));
        if (!readable) wipe(stored, sizeof(stored));
        if (!error && !strcmp(op, "save") &&
            strcmp(stored, cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "token")))) error = "storage_error";
        if (!strcmp(op, "clear") && state != CONFIG_KEY_NOT_FOUND) error = "storage_error";
        const char *active = identity_sdk_token();
        if (error) reject(id, error);
        else reply(id, identity_sdk_token_valid(stored), strcmp(stored, active ? active : "") != 0, readable);
        wipe(stored, sizeof(stored));
        if (reboot) muse_restart_soon_after(MUSE_RESTART_SETUP, 500);
        else app_credentials_end();
    }
    discard(root);
    atomic_store(&s_busy, false);
    vTaskDelete(NULL);
}

/* Bound cJSON recursion to a single object, including for malformed serial input. */
static bool flat_object(const char *s)
{
    if (strlen(s) > 501) return false;
    bool quoted = false, opened = false;
    for (; *s; ++s) {
        if (quoted && *s == '\\' && s[1]) {
            if (!strncmp(s + 1, "u0000", 5)) return false;
            ++s;
            continue;
        }
        if (*s == '"') quoted = !quoted;
        if (quoted) continue;
        if (*s == '[' || (*s == '{' && opened)) return false;
        if (*s == '{') opened = true;
    }
    return opened && !quoted;
}

bool muse_usb_command(const char *line)
{
    if (!line || strncmp(line, "sdk.config=", 11)) return false;
    cJSON *root = flat_object(line + 11) ? cJSON_ParseWithOpts(line + 11, NULL, true) : NULL;
    const char *id = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "id"));
    const char *op = cJSON_GetStringValue(cJSON_GetObjectItemCaseSensitive(root, "op"));
    if (!id || !*id || strlen(id) > 32 ||
        strspn(id, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-") != strlen(id)) {
        reject("", "invalid_request");
    } else if (!op) reject(id, "invalid_request");
    else if (!muse_usb_mode_enabled()) reject(id, "usb_off");
    else if (CONFIG_GADGET_SDK_TOKEN[0]) reject(id, "private_firmware");
    else if (!atomic_load(&s_ready) || atomic_exchange(&s_busy, true)) reject(id, "busy");
    else if (xTaskCreate(process, "usb_config", 8192, root, 5, NULL) == pdPASS) return true;
    else {
        atomic_store(&s_busy, false);
        reject(id, "busy");
    }
    discard(root);
    return true;
}
