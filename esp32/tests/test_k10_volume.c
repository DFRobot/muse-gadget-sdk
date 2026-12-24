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

#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>
#include "muse_k10_volume.h"

#define CONFIG_MUSE_BOARD_DFROBOT_UNIHIKER_K10 1
#define MUSE_AUDIO_RATE 16000
#define MUSE_AUDIO_CHUNK 320
#define CHANNELS 2
#define ESP_OK 0
#define ESP_FAIL -1
#define ESP_CODEC_DEV_OK 0
#define pdMS_TO_TICKS(ms) (ms)
#define vTaskDelay(ms) ((void)(ms))
#define atomic_store(p, v) (*(p) = (v))
#define atomic_load(p) (*(p))
typedef int esp_err_t;
static struct { bool mic_init; } board, *muse_board = &board;
static float s_speaker_gain;
static bool speaker = true, quiet, mirror;
static int s_spk = 1, codec_volume;
static int16_t s_out_stereo[MUSE_AUDIO_CHUNK * CHANNELS], sent[16];
static size_t count;
#define codecs_reachable() true
#define ensure_open() true
#define closed_wait(n) ESP_FAIL
#define muse_settings_speaker_on() speaker
#define muse_motion_quiet() quiet
#define muse_mirror_audio_playback(p, n) mirror
#define esp_codec_dev_set_out_vol(dev, v) (codec_volume = (v))
#define muse_audio_tx_note_begin(n) ((n) > 2 ? 2 : (n))
#define muse_audio_tx_note_write(p, n, m) ((void)0)
static int esp_codec_dev_write(int dev, const int16_t *pcm, size_t bytes)
{
    assert(dev == 1);
    for (size_t i = 0; i < bytes / sizeof(*pcm); i += 2) {
        assert(pcm[i] == pcm[i + 1]);
        sent[count++] = pcm[i];
    }
    return 0;
}
esp_err_t muse_audio_k10_write_reference(const int16_t *mono, size_t frames, int16_t *reference);
#include "speaker.inc"

int main(void)
{
    assert(k10_codec_volume(-1) == 0 && k10_codec_volume(101) == 100);
    assert(k10_speaker_gain(-1) == 0 && k10_speaker_gain(101) == k10_speaker_gain(100));
    for (int v = 0; v <= 100; ++v) {
        apply_volume(v);
        assert(codec_volume == (v <= 50 ? 2 * v : 100));
        float g = s_speaker_gain;
        if (v > 0) assert(fabs(20 * log10(g) - (v > 50 ? (v - 50) * 0.36 : 0)) < 0.0001);
        assert(g >= k10_speaker_gain(v - 1) && g <= 7.94328235f);
        int last = INT16_MIN;
        for (int x = INT16_MIN; x <= INT16_MAX; ++x) {
            int y = k10_speaker_sample((int16_t)x, g);
            assert(y >= last);
            assert(v == 0 ? y == 0 : v <= 50 ? y == x : y >= -29204 && y <= 29204);
            last = y;
        }
    }
    const int16_t pcm[] = {100, -100, 0, INT16_MIN, INT16_MAX};
    int16_t ref[5];
    for (int m = 0; m < 5; ++m) {
        quiet = m == 1; mirror = m == 2; speaker = m != 3;
        apply_volume(m == 4 ? 0 : 100);
        count = 0;
        assert(muse_audio_write_chained(pcm, 5) == ESP_OK);
        assert(muse_audio_k10_write_reference(pcm, 5, ref) == ESP_OK);
        assert(count == 10 && sent[0] == (m ? 0 : 794) && sent[1] == -sent[0]);
        for (int i = 0; i < 5; ++i) {
            assert(ref[i] == sent[i] && sent[i] == sent[i + 5]);
            if (m) assert(!sent[i]);
        }
    }
    puts("K10: 101 x 65536 samples, shared output, reference and mutes OK");
    return 0;
}
