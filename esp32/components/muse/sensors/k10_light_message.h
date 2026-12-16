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

/* The K10's low-light event text, as one snprintf() so it can be checked on
 * the host (tests/test_k10_light_message.py) and sized from its own format
 * string.
 *
 * The reading is a lux number from one sensor under a lamp: a dim office in
 * the afternoon reads exactly like the sun going down. So the text names the
 * desk light only, forbids a daylight claim outright, and names no time at
 * all: no clock is read here and no hour is guessed, so Muse gets nothing it
 * could take for a time of day.
 */

#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdio.h>

/* Room for the worst case (tests/test_k10_light_message.py computes it). */
#define K10_LIGHT_MESSAGE_BYTES 768

/* Returns what snprintf() returns: the length it would need, which the caller
 * compares with its cap. A truncated event is not sent (the sentence a cut
 * would drop can be the one that forbids the daylight claim). */
static inline int k10_light_message(char *out, size_t cap, float lux, unsigned threshold)
{
    return snprintf(out, cap,
                    "[K10 low-light event] Fresh estimated desk light %.1f lux, threshold %u lux, "
                    "below threshold for 3 seconds. The owner opted into a proactive voice call. "
                    "Please use this event as context for that call and briefly ask if they want "
                    "the desk lamp on. Describe only low desk light, not outdoor darkness or "
                    "sunset. Never turn on the lamp based on this event alone. Call desk_lamp.on "
                    "only if the user explicitly asks during the live call (e.g. 'Please turn "
                    "on the lamp'). Use desk_lamp.off to turn it off on request and "
                    "desk_lamp.status to check its state. This is not a medical judgement.",
                    lux, threshold);
}
