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

"""Who decides that the K10's light-care event may become a Muse voice turn.

The gate lives in the voice loop, where deciding it needs the mic, the hatch
turn and the device's own state, so there is no function to compile on its own:
these are source guards on the decision order and on what the ends log.

Only completed speaker playback may hand off to a call; a pending request never preempts a call that is already under
way (it is dropped where it is seen, not held to speak after that call),
disabled and expired are checked before anything else, the turn waits for a
quiet device and takes the speaker before it starts, and the request side
refuses during a call while copying the message it was given.

What they cannot hold: that Muse answered the event rather than another
message. The reply has to prove it answers this request before it may speak.
"""

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MUSE = ROOT / 'components/muse'
VOICE = MUSE / 'muse_voice.c'
SENDER = MUSE / 'sensors/events/muse_event_sender.c'
CALL = MUSE / 'muse_voice_call.cpp'
CORE = MUSE / 'muse_voice_call_core.c'

IN_CALL = 'light care dropped: in a call'   # the branch a running call takes


def body_of(source, signature):
    """One top-level function, from its signature to the closing brace."""
    start = source.index(signature)
    return source[start:source.index('\n}\n', start) + 3]


def log_line(source, needle):
    """The one ESP_LOG call whose arguments contain needle."""
    at = source.index(needle)
    return source[source.rindex('ESP_LOG', 0, at):source.index(');', at) + 2]


def care_block():
    """The care dispatch, from its #if guard to the #endif after the turn."""
    source = VOICE.read_text(encoding='utf-8')
    at = source.index(IN_CALL)
    start = source.rindex('#if CONFIG_MUSE_BOARD_DFROBOT_UNIHIKER_K10 && CONFIG_MUSE_REALTIME_VOICE', 0, at)
    return source[start:source.index('#endif', at)]


class CareGate(unittest.TestCase):
    def test_care_handoff_requires_completed_audio_and_idle_input(self):
        block = care_block()
        gate = block[block.index('pending_down = hatch_reply_result'):block.index('run_call(false, 0, true)')]
        for condition in ('&playback_ok', '!pending_down && playback_ok', '!atomic_load(&s_shutdown)',
                          'muse_settings_light_care()', 'epoch == muse_input_call_epoch()',
                          'xQueuePeek', '!muse_voice_in_call()', 'muse_voice_call_ready()'):
            self.assertIn(condition, gate)
        source = VOICE.read_text(encoding='utf-8')
        self.assertIn('*playback_ok = done && played && write_ok;', source)
        self.assertIn('first_input_due = now + 30000000LL;', source)
        self.assertIn('!s_followup && (s_proactive || muse_settings_call_greeting())', CALL.read_text(encoding='utf-8'))

    def test_a_running_call_drops_the_request_instead_of_speaking_it(self):
        block = care_block()
        start = block.index('else if (muse_voice_in_call())')
        branch = block[start:block.index('} else if', start)]
        # Dropped, and nothing of it kept: the mark and the message both go, so
        # the end of that call cannot speak it afterwards.
        self.assertIn('care_claim_free(care_claim_take());', branch)
        self.assertNotIn('muse_hatch_care_turn', branch)
        # The in-call branch is considered before the turn is even a candidate.
        self.assertLess(block.index('muse_voice_in_call()'), block.index('muse_hatch_care_turn(care)'))

    def test_disabled_and_expired_are_checked_first(self):
        block = care_block()
        in_call = block.index('muse_voice_in_call()')
        self.assertLess(block.index('!muse_settings_light_care()'), in_call)
        self.assertLess(block.index('esp_timer_get_time() > pending->due'), in_call)
        # A lapsed window is not a delay: the event it held is freed with it.
        expired = block[block.index('esp_timer_get_time() > pending->due'):in_call]
        self.assertIn('care_claim_free(care_claim_take());', expired)

    def test_the_turn_waits_for_a_quiet_device_and_takes_the_speaker(self):
        block = care_block()
        gate = block[block.index('} else if (xQueuePeek'):block.index('muse_hatch_care_turn(care)')]
        for need in ('xQueuePeek(s_queue, &next, 0) != pdTRUE',
                     '!muse_hatch_incoming()',
                     'muse_state_mode(NULL) == MUSE_MODE_IDLE',
                     'muse_hatch_ready()'):
            self.assertIn(need, gate)
        # A reply, not a call: the speaker is claimed before the turn starts.
        self.assertIn('claim_audio(true);', gate)

    def test_the_request_side_copies_its_message_and_refuses_during_a_call(self):
        request = body_of(VOICE.read_text(encoding='utf-8'),
                          'bool muse_voice_request_light_care(const char *message)')
        for need in ('!muse_settings_light_care()', 'muse_voice_in_call()',
                     'MUSE_MODE_IDLE', 'muse_hatch_ready()'):
            self.assertIn(need, request)
        # The window is an expiry, not a delay: when it lapses, nothing speaks.
        self.assertIn('esp_timer_get_time() + MUSE_LIGHT_CARE_WINDOW_US', request)
        # Copied, so the sensor's buffer may go, and the window and the copy are
        # filled into one node before it is published: nothing is visible until
        # both are there, and a refusal frees the whole node.
        self.assertIn('char *copy = claim ? strdup(message) : NULL;', request)
        self.assertIn('claim->due = esp_timer_get_time() + MUSE_LIGHT_CARE_WINDOW_US;', request)
        self.assertIn('claim->msg = copy;', request)
        self.assertLess(request.index('strdup(message)'), request.index('atomic_compare_exchange_strong'))
        self.assertLess(request.index('claim->due ='), request.index('atomic_compare_exchange_strong'))
        self.assertLess(request.index('claim->msg = copy;'), request.index('atomic_compare_exchange_strong'))
        self.assertIn('atomic_compare_exchange_strong(&s_care_claim, &empty, claim)', request)
        self.assertIn('care_claim_free(claim);', request)
        # One window at a time: the slot is filled only while it is empty.
        self.assertIn('care_claim_t *empty = NULL;', request)

    def test_the_ack_ids_are_read_from_where_the_ack_puts_them(self):
        """The lookup's layers, as text: this runs no JSON parser.

        The daemon nests the ack's fields beside message_id, and the Linux
        client reads them with result = response.get("result", response)
        (linux/src/musegadget/muse_turn.py:278, :286-291), so a root-only read
        says "none" for every real acknowledgement.
        """
        response = body_of(SENDER.read_text(encoding='utf-8'), 'static void response(')
        self.assertIn('cJSON *reply = cJSON_IsObject(result) ? result : root;', response)
        for field in ('session_id', 'thread_id'):
            nested = response.index(f'cJSON_GetObjectItem(reply, "{field}")')
            top = response.index(f'cJSON_GetObjectItem(root, "{field}")')
            self.assertLess(nested, top)          # the ack's own layer first
        # message_id reads that same layer, and what makes an ack "ok" is
        # unchanged by any of this.
        self.assertIn('cJSON_GetObjectItem(reply, "message_id")', response)
        self.assertIn('ok = s_status == 200 && !s_overflow && id && id[0];', response)

    def test_the_ack_log_names_the_chat_the_event_landed_in(self):
        response = body_of(SENDER.read_text(encoding='utf-8'), 'static void response(')
        log = log_line(response, 'message_id=')
        for name in ('message_id', 'session_id', 'thread_id'):
            self.assertRegex(log, name + r'=%\.\d+s')      # cut short, so it prints
            self.assertNotRegex(log, name + r'=%s')          # never whole
        # Each id's real length sits beside its cut copy.
        self.assertEqual(response.count('(unsigned)strlen('), 3)
        # The wire body is untouched: the ids come from the acknowledgement.
        send = body_of(SENDER.read_text(encoding='utf-8'), 'bool muse_event_sender_send(')
        self.assertEqual(re.findall(r'cJSON_AddStringToObject\(body, "(\w+)"', send),
                         ['message', 'output_modality', 'device_id'])

    def test_the_call_ready_log_names_the_ids_to_compare_against(self):
        log = log_line(CALL.read_text(encoding='utf-8'), 'call %s live after')
        for name in ('session', 'thread'):
            self.assertRegex(log, name + r' %\.\d+s')
        self.assertIn('s_call.call_id', log)
        self.assertIn('s_call.session_id', log)
        self.assertIn('s_call.thread_id', log)

    def test_the_admission_cannot_carry_the_events_words(self):
        admission = body_of(CORE.read_text(encoding='utf-8'), 'bool muse_vc_admission(')
        # The record is one C string literal, so its keys carry escaped quotes.
        self.assertIn(r'\"proactive_greeting_enabled\"', admission)
        self.assertIn(r'\"call_media_type\":\"audio\"', admission)
        for field in (r'\"message\"', r'\"prompt\"', r'\"text\"'):
            self.assertNotIn(field, admission)


if __name__ == '__main__':
    unittest.main()
