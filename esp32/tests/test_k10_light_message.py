# Copyright (c) Meta Platforms, Inc. and affiliates.
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""What the K10's low-light event says, and the clock it leaves out.

The message is one snprintf() in a header, so these are source guards on its
words plus a length check computed from the format string itself. They pin the
reading as desk light only: a dim office reads like the sun going down, so the
message may name "darkness" or "sunset" only inside the one sentence that
forbids inferring them, and it names no time and no clock at all, so Muse gets
nothing it could take for a time of day it was never given.

The second half pins that clock contract itself (muse_clock.c/.h): the offset
has a source only when a phone sent one or NVS kept one, because 0 is a real
offset and "no offset ever arrived" cannot be told from it otherwise. The event
no longer reads that clock; the API stays for its other callers.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MUSE = ROOT / 'components/muse'
MESSAGE = MUSE / 'sensors/k10_light_message.h'
SOURCE = MUSE / 'sensors/k10_sensors.c'
POLICY = MUSE / 'sensors/k10_light_policy.h'

HEADER = 'return snprintf(out, cap,'
# A daylight claim's vocabulary. Each may appear only in the prohibition.
DAYLIGHT_WORDS = ('night', 'sunset', 'sunrise', 'dusk', 'dawn', 'daylight', 'evening', 'dark')


def decode(literal: str) -> str:
    out, i = [], 0
    while i < len(literal):
        if literal[i] != '\\':
            out.append(literal[i]); i += 1; continue
        escape = literal[i + 1]
        out.append({'n': '\n', 't': '\t', '"': '"', '\\': '\\'}.get(escape, '\\' + escape))
        i += 2
    return ''.join(out)


def format_string(header: str) -> str:
    """The concatenated literal the helper hands snprintf(), decoded."""
    at = header.index(HEADER) + len(HEADER)
    parts = []
    while True:
        while header[at].isspace():
            at += 1
        if header[at] != '"':
            return ''.join(parts)
        end = at + 1
        while header[end] != '"':
            end += 2 if header[end] == '\\' else 1
        parts.append(decode(header[at + 1:end]))
        at = end + 1


class LightMessage(unittest.TestCase):
    def setUp(self):
        self.header = MESSAGE.read_text(encoding='utf-8')
        self.source = SOURCE.read_text(encoding='utf-8')
        self.message = format_string(self.header)

    def test_it_describes_the_desk_light_and_asks_about_the_lamp(self):
        for phrase in ('Fresh estimated desk light %.1f lux, threshold %u lux',
                       'below threshold for 3 seconds',
                       'Please use this event as context for that call',
                       'briefly ask if they want the desk lamp on',
                       'Describe only low desk light, not outdoor darkness or sunset',
                       'Never turn on the lamp based on this event alone',
                       'Call desk_lamp.on only if the user explicitly asks during the live call',
                       'desk_lamp.off to turn it off on request',
                       'desk_lamp.status to check its state',
                       'This is not a medical judgement'):
            self.assertIn(phrase, self.message)
        self.assertNotIn('no lamp control is configured', self.message)
        # One window, and the one the policy actually uses.
        self.assertEqual(re.findall(r'(\d+) seconds', self.message), ['3'])
        self.assertIn('now - p->low_since_us < 3000000LL', POLICY.read_text(encoding='utf-8'))

    def test_no_daylight_claim_outside_the_one_prohibition(self):
        start = self.message.index('Describe only low desk light')
        end = self.message.index('.', start)
        for word in DAYLIGHT_WORDS:
            for found in re.finditer(word, self.message):
                self.assertTrue(start < found.start() < end,
                                '%r at %d is outside the prohibition (%d..%d): a claim, not a refusal'
                                % (word, found.start(), start, end))
        # The refusal itself is word for word what it says it refuses.
        self.assertIn('Describe only low desk light, not outdoor darkness or sunset', self.message)

    def test_the_message_names_no_time_and_the_helper_reads_no_clock(self):
        # Whatever Muse receives carries no time of day it could read as local
        # time: the event prints none, from no clock.
        for word in ('UTC', 'offset', 'clock', 'local time'):
            self.assertNotIn(word, self.message)
        self.assertIsNone(re.search(r'\btime\b', self.message), 'the message names no time')
        self.assertIsNone(re.search(r'\d{1,2}:\d{2}|\d{4}-\d{2}-\d{2}', self.message),
                          'the message prints no clock reading')
        # The helper has no time parameter, reads no clock and guesses no hour.
        self.assertNotIn('struct tm', self.header)
        for reader in (r'\btime\(', r'\bgettimeofday\(', r'\bgmtime_r?\(', r'\blocaltime\(',
                       r'\bmuse_clock_', r'\bstrftime\(', r'<time\.h>'):
            self.assertIsNone(re.search(reader, self.header), reader)
        # The caller builds the event without a clock too.
        self.assertNotIn('muse_clock_local_verified', self.source)

    def test_the_helper_is_formatting_only(self):
        # No threshold, window or rearm rule lives here: the policy owns those.
        for policy in ('3000000', 'next_allowed', 'lux <', 'lux >=', 'threshold +'):
            self.assertNotIn(policy, self.header)

    def test_a_message_that_does_not_fit_is_never_sent(self):
        self.assertIn('char message[K10_LIGHT_MESSAGE_BYTES];', self.source)
        self.assertIn('const int written = k10_light_message(', self.source)
        check = self.source.index('if (written < 0 || (size_t)written >= sizeof(message))')
        send = self.source.index('muse_voice_request_light_care(message)')
        self.assertLess(check, send, 'the fit is checked before the event goes out')
        self.assertIn('not sent', self.source[check:send])
        # The hand-over is the else branch: a truncated message cannot reach it.
        self.assertIn('} else if (!muse_voice_request_light_care(message)) {', self.source[check - 4:])

    def test_the_worst_case_fits_with_room(self):
        found = re.findall(r'%[-+ #0]*\d*(?:\.\d+)?[a-zA-Z%]', self.message)
        self.assertEqual(found, ['%.1f', '%u'])
        cap = int(re.search(r'#define K10_LIGHT_MESSAGE_BYTES (\d+)', self.header).group(1))
        # FLT_MAX at %.1f is 39 digits plus a sign and ".0"; UINT_MAX is 10.
        worst = self.message.replace('%.1f', 'L' * 42).replace('%u', 'T' * 10)
        self.assertLess(len(worst), cap, 'worst case %d vs cap %d' % (len(worst), cap))
        self.assertGreaterEqual(cap - len(worst), 16, 'only %d bytes of headroom' % (cap - len(worst)))
        self.assertTrue(512 < cap <= 1024, 'cap %d is bigger than the old 512 and bounded' % cap)
        # What one real reading weighs, so a change to the words is seen here
        # before it is seen on a board.
        typical = self.message.replace('%u', '%d') % (12.3, 50)
        self.assertLess(len(typical), cap)
        print('typical %d, worst %d, cap %d' % (len(typical), len(worst), cap))


CLOCK = MUSE / 'muse_clock.c'
CLOCK_H = MUSE / 'muse_clock.h'


def body(text: str, signature: str) -> str:
    """The function's text, from its signature to its closing brace."""
    at = text.index(signature)
    depth, i = 0, text.index('{', at)
    while True:
        depth += {'{': 1, '}': -1}.get(text[i], 0)
        i += 1
        if depth == 0:
            return text[at:i]


class ClockOffsetKnown(unittest.TestCase):
    """muse_clock's offset provenance: what a caller may claim as local time."""

    def setUp(self):
        self.c = CLOCK.read_text(encoding='utf-8')
        self.h = CLOCK_H.read_text(encoding='utf-8')

    def test_the_flag_comes_only_from_a_phone_or_from_nvs(self):
        self.assertIn('static bool s_offset_known;', self.c)
        self.assertEqual(self.c.count('s_offset_known = true'), 2,
                         'exactly two sources: the NVS load and has_offset')
        nvs = body(self.c, 'static void load(void)')
        self.assertIn('if (nvs_get_i16(h, "off", &off) == ESP_OK) {\n            s_offset = s_saved_offset = off;\n'
                      '            s_offset_known = true;', nvs)
        setter = body(self.c, 'void muse_clock_set(')
        self.assertIn('if (has_offset) {\n        s_offset = offset_min;\n        s_offset_known = true;', setter)
        # The flag is set under the same lock that guards the offset.
        start = setter.index('s_offset_known = true')
        self.assertLess(setter.rindex('portENTER_CRITICAL', 0, start), start)
        self.assertLess(start, setter.index('portEXIT_CRITICAL'))

    def test_verified_requires_a_known_offset_and_the_local_clock(self):
        self.assertIn('bool muse_clock_local_verified(struct tm *out);', self.h)
        self.assertIn('bool muse_clock_offset_known(void);', self.h)
        self.assertIn('return muse_clock_offset_known() && muse_clock_local(out);',
                      body(self.c, 'bool muse_clock_local_verified('))
        self.assertIn('return s_offset_known;', body(self.c, 'bool muse_clock_offset_known('))

    def test_local_keeps_its_meaning_for_the_face(self):
        local = body(self.c, 'bool muse_clock_local(struct tm *out)')
        self.assertIn('if (ms == INT64_MIN) {', local)
        self.assertIn('gmtime_r(&t, out);', local)
        self.assertNotIn('offset_known', local, 'the face keeps the old answer')
        self.assertIn('so it does not prove the timezone', self.h)

    def test_no_fixed_zone_and_no_zero_means_unknown(self):
        for wrong in ('+8', '28800', '{' + '480}'):
            self.assertNotIn(wrong, self.c)
        self.assertIsNone(re.search(r'(s_offset|offset_min|\boff)\s*!=\s*0', self.c),
                          '0 is a real offset; it cannot mean unknown')
        self.assertIsNone(re.search(r'!\s*s_offset\b', self.c))

if __name__ == '__main__':
    unittest.main()