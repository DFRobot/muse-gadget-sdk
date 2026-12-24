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

#pragma once

#include <math.h>
#include <stdint.h>

/* 50% is the unboosted full-scale codec setting. */
static inline int k10_codec_volume(int volume)
{
    return volume <= 0 ? 0 : volume >= 50 ? 100 : volume * 2;
}

static inline float k10_speaker_gain(int volume)
{
    if (volume <= 0) return 0.0f;
    if (volume <= 50) return 1.0f;
    if (volume >= 100) return 7.94328235f;
    return powf(10.0f, (volume - 50) * (18.0f / 50.0f / 20.0f));
}

static inline int16_t k10_speaker_sample(int16_t pcm, float gain)
{
    if (gain == 1.0f) return pcm;   /* unboosted: no limiter */
    const float knee = 23198.0f, span = 29204.0f - knee;
    float mag = fabsf(pcm * gain);
    if (mag > knee) {
        const float over = mag - knee;
        mag = knee + span * (over / (span + over));
    }
    const int16_t rounded = (int16_t)lroundf(mag);
    return pcm < 0 ? -rounded : rounded;
}
