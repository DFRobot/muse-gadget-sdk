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

"""What the light-care acknowledgement says about is_thread, as the log reports it.

This suite runs no C. The acknowledgement path needs ESP-IDF, the session task
and a live Link request, so the extraction is modelled in Python from the
source's own order of checks, and source guards hold the C to that model: the
nested result's value wins, only a layer that does not name the field at all
falls through to the root, and the log says exactly one of
missing / invalid / true / false.

What it cannot hold: that Muse sets the field, that a call joins the message's
chat, or that is_thread names the voice thread. It is a monitoring word for a
later comparison that can be falsified, never a proven identity.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SENDER = ROOT / 'components/muse/sensors/events/muse_event_sender.c'

MISSING, INVALID, TRUE, FALSE = 'missing', 'invalid', 'true', 'false'


def body_of(source, signature):
    """One top-level function, from its signature to the closing brace."""
    start = source.index(signature)
    return source[start:source.index('\n}\n', start) + 3]


def log_line(source, needle):
    """The one ESP_LOG call whose arguments contain needle."""
    at = source.index(needle)
    return source[source.rindex('ESP_LOG', 0, at):source.index(');', at) + 2]


def is_thread_word(reply, root):
    """The C's ack_is_thread(): the ack's own layer first, then the root.

    A layer that names the field decides, whatever it says; only silence in
    that layer reaches the next one. Mirrors the order the guards below check.
    """
    if 'is_thread' in reply:
        item = reply['is_thread']
    elif reply is not root and 'is_thread' in root:
        item = root['is_thread']
    else:
        return MISSING
    if not isinstance(item, bool):
        return INVALID
    return TRUE if item else FALSE


class AckIsThreadWord(unittest.TestCase):
    def test_nested_value_decides(self):
        self.assertEqual(is_thread_word({'is_thread': True}, {}), TRUE)
        self.assertEqual(is_thread_word({'is_thread': False}, {}), FALSE)

    def test_nested_false_is_not_overridden_by_a_root_true(self):
        # A false is a value, not an absence: the root must not win here.
        self.assertEqual(is_thread_word({'is_thread': False}, {'is_thread': True}), FALSE)
        self.assertEqual(is_thread_word({'message_id': 'm', 'is_thread': False},
                                        {'is_thread': True}), FALSE)

    def test_nested_invalid_is_not_overridden_by_a_root_true(self):
        for item in (None, 'true', 'false', 1, 0, [], {}):
            self.assertEqual(is_thread_word({'is_thread': item}, {'is_thread': True}), INVALID, item)

    def test_a_nested_layer_without_the_field_falls_through_to_the_root(self):
        self.assertEqual(is_thread_word({'message_id': 'm'}, {'is_thread': True}), TRUE)
        self.assertEqual(is_thread_word({'message_id': 'm'}, {'is_thread': False}), FALSE)
        self.assertEqual(is_thread_word({'message_id': 'm'}, {'is_thread': None}), INVALID)
        self.assertEqual(is_thread_word({}, {}), MISSING)

    def test_the_root_alone_is_the_nested_layer_when_there_is_no_result_object(self):
        # reply is root when the ack has no "result" object (reply == root).
        for item, word in ((True, TRUE), (False, FALSE), (None, INVALID), ('true', INVALID)):
            ack = {'message_id': 'm', 'is_thread': item}
            self.assertEqual(is_thread_word(ack, ack), word, item)
        alone = {'message_id': 'm'}
        self.assertEqual(is_thread_word(alone, alone), MISSING)


class SourceGuards(unittest.TestCase):
    def test_this_suite_runs_no_c(self):
        # Anchored, so this guard's own pattern does not match itself.
        self.assertNotRegex(Path(__file__).read_text(encoding='utf-8'),
                            r'(?m)^\s*(import|from)\s+subprocess\b')

    def test_the_nested_layer_is_read_first_and_the_root_only_when_it_is_silent(self):
        source = SENDER.read_text(encoding='utf-8')
        helper = body_of(source, 'static const char *ack_is_thread(')
        nested = helper.index('cJSON_GetObjectItem(reply, "is_thread")')
        root = helper.index('cJSON_GetObjectItem(root, "is_thread")')
        self.assertLess(nested, root)
        # The root read exists once, behind the reply-is-not-root guard.
        self.assertEqual(helper.count('cJSON_GetObjectItem(root, "is_thread")'), 1)
        self.assertIn('if (!item && reply != root) item = cJSON_GetObjectItem(root, "is_thread");', helper)

    def test_the_words_are_a_fixed_enum_and_never_the_ack_itself(self):
        helper = body_of(SENDER.read_text(encoding='utf-8'), 'static const char *ack_is_thread(')
        order = [helper.index('return "missing";'), helper.index('return "invalid";'),
                 helper.index('return cJSON_IsTrue(item) ? "true" : "false";')]
        self.assertEqual(order, sorted(order))
        self.assertIn('if (!cJSON_IsBool(item)) return "invalid";', helper)
        # No id, no response text, no size arithmetic: only the four words.
        self.assertNotIn('s_response', helper)
        self.assertNotIn('strlen', helper)
        self.assertEqual(sorted(re.findall(r'"(missing|invalid|true|false)"', helper)),
                         ['false', 'invalid', 'missing', 'true'])

    def test_the_log_keeps_its_bounded_ids_and_adds_the_word(self):
        source = SENDER.read_text(encoding='utf-8')
        response = body_of(source, 'static void response(')
        log = log_line(response, 'message_id=')
        for name in ('message_id', 'session_id', 'thread_id'):
            self.assertRegex(log, name + r'=%\.\d+s')   # cut short, so it prints
            self.assertNotRegex(log, name + r'=%s')        # never whole
        self.assertIn('is_thread=%s', log)
        self.assertIn('ack_is_thread(reply, root)', log)
        # The ids' real lengths stay three; the word is an enum, not a length.
        self.assertEqual(response.count('(unsigned)strlen('), 3)
        # Nothing of the raw response or a credential reaches the line.
        self.assertNotIn('s_response', log)

    def test_the_word_is_read_only_once_the_ack_is_complete(self):
        response = body_of(SENDER.read_text(encoding='utf-8'), 'static void response(')
        self.assertEqual(response.count('ack_is_thread('), 1)
        self.assertLess(response.index('if (complete) {'), response.index('ack_is_thread(reply, root)'))
        self.assertLess(response.index('cJSON_Parse(s_response)'), response.index('ack_is_thread(reply, root)'))

    def test_the_wire_body_and_the_callback_are_unchanged(self):
        source = SENDER.read_text(encoding='utf-8')
        send = body_of(source, 'bool muse_event_sender_send(')
        self.assertEqual(re.findall(r'cJSON_AddStringToObject\(body, "(\w+)"', send),
                         ['message', 'output_modality', 'device_id'])
        self.assertNotIn('is_thread', send)
        response = body_of(source, 'static void response(')
        self.assertIn('ok = s_status == 200 && !s_overflow && id && id[0];', response)
        self.assertIn('take_completion(generation, &done, &owner);', response)
        self.assertEqual(response.count('done(owner, ok)'), 1)


if __name__ == '__main__':
    unittest.main()
