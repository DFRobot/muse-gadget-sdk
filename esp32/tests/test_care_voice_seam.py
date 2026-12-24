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

"""The K10 care turn: the sensor's event becomes one Muse voice reply.

Source guards over the seam between the sensor, the voice task and the chat
session. muse_chat_session.cpp is ESP-IDF C++ over the session's own sockets and
the MP3 decoder, so there is nothing to compile on the host: what can be held
here is the order of the decisions and the conditions around them.

What they hold: the event is a voice-modality chat message sent only once Muse
accepted the reply subscription (a slot that exists is not an answer: the
subscribe's own status frame is), waiting for it for a bounded time and then
failing closed; nothing is captioned or spoken until something
proves it answers this request, and a turn nothing proves fails; the audio is
Muse's own, from the official TTS path, URL-encoded, with the older path tried
only on a 404 and only once; an empty stream and a stalled one fail explicitly;
the session has no local player; and other events still go out as text.

What they cannot hold: what Muse answers.

Three are state models rather than text guards: the care slot's publish/take
protocol, a held row's parent update, and the wait for the subscription, are
transcribed and driven through their interleavings, because two independent
atomics pass any line-by-line check and still lose a message between them, and
because 'the slot exists' reads exactly like 'the subscription was accepted'.
"""

import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MUSE = ROOT / 'components/muse'
SESSION = MUSE / 'muse_chat_session.cpp'
CHAT_H = MUSE / 'muse_chat.h'
VOICE = MUSE / 'muse_voice.c'
VOICE_H = MUSE / 'muse_voice.h'
SENSORS = MUSE / 'sensors/k10_sensors.c'
SENDER = MUSE / 'sensors/events/muse_event_sender.c'

OFFICIAL = '"/api/voice/tts-stream"'
OLDER = '"/voice/tts-stream"'


def body_of(source, signature):
    """One top-level function, from its signature to the closing brace."""
    start = source.index(signature)
    return source[start:source.index('\n}\n', start) + 3]


def log_line(source, needle):
    """The one ESP_LOG call whose arguments contain needle."""
    at = source.index(needle)
    return source[source.rindex('ESP_LOG', 0, at):source.index(');', at) + 2]


class CareSlot:
    """muse_voice.c's slot, transcribed: one atomic pointer to a node holding the
    window and the message, so both leave together. A producer fills only an
    empty slot; a taker takes the node in one exchange and owns its message; a
    gate that says no leaves the slot as it was.
    """

    def __init__(self):
        self.slot = None
        self.freed = []

    def publish(self, due, message):
        if self.slot is not None:
            return False      # CAS(NULL) fails: the pending event keeps its own message
        self.slot = (due, message)   # one store: the window and the message at once
        return True

    def peek(self):
        return self.slot

    def take(self):
        node, self.slot = self.slot, None
        return node

    def free(self, node):
        if node is not None:
            self.freed.append(node[1])


class SplitSlot:
    """The two-atomics shape this replaced, kept to show what the model catches."""

    def __init__(self):
        self.due = None
        self.msg = None
        self.freed = []

    def publish(self, due, message):
        if self.due is not None:
            return False
        self.due = due            # visible first
        self.msg = message        # ... the message second
        return True

    def take_due(self):
        seen, self.due = self.due, None
        return seen

    def free_msg(self):
        self.freed.append(self.msg)
        self.msg = None


class CareSlotModel(unittest.TestCase):
    """State tests for the slot, not counts of its lines: every interleaving of
    publish / peek / take / drop keeps the message with its own window.
    """

    def test_the_window_and_its_message_are_never_seen_apart(self):
        slot = CareSlot()
        self.assertTrue(slot.publish(100, 'm1'))
        seen = slot.peek()
        self.assertIsNotNone(seen)
        self.assertEqual(seen[1], 'm1')   # a window always has its message
        node = slot.take()
        self.assertEqual(node[1], 'm1')
        self.assertIsNone(slot.peek())    # taken: nothing left behind
        slot.free(node)
        self.assertEqual(slot.freed, ['m1'])

    def test_a_second_event_does_not_replace_a_pending_one(self):
        slot = CareSlot()
        self.assertTrue(slot.publish(100, 'm1'))
        self.assertFalse(slot.publish(200, 'm2'))
        self.assertEqual(slot.peek()[1], 'm1')
        slot.free(slot.take())
        self.assertEqual(slot.freed, ['m1'])   # m2 was refused, never stored

    def test_each_taken_message_is_freed_once_in_publication_order(self):
        import itertools
        steps = ['p1', 'p2', 'take', 'p3', 'take', 'take']
        names = {'p1': 'm1', 'p2': 'm2', 'p3': 'm3'}
        for order in itertools.permutations(steps):
            slot, accepted = CareSlot(), []
            for step in order:
                if step == 'take':
                    slot.free(slot.take())
                elif slot.publish(1, names[step]):
                    accepted.append(names[step])   # refused events never enter the slot
            slot.free(slot.take())   # the run ends by draining what is still pending
            self.assertEqual(sorted(slot.freed), sorted(accepted))
            self.assertEqual(len(slot.freed), len(set(slot.freed)))
            self.assertIsNone(slot.slot)

    def test_dropping_never_frees_a_message_it_did_not_take(self):
        slot = CareSlot()
        slot.publish(100, 'm1')
        # The gate refuses (a call, a held key): the event stays for the window.
        if False:                                  # the C's gate branch
            slot.free(slot.take())
        self.assertEqual(slot.freed, [])
        self.assertEqual(slot.peek()[1], 'm1')
        # Expired: the drop takes the node first, so what it frees is its own.
        node = slot.take()
        slot.free(node)
        slot.publish(300, 'm2')                    # a fresh event is never touched
        self.assertEqual(slot.freed, ['m1'])
        self.assertEqual(slot.peek()[1], 'm2')

    def test_the_replaced_shape_strands_a_message(self):
        """Why the model has teeth: the old shape reaches this state."""
        slot = SplitSlot()
        slot.due = 100                             # the producer's first store lands
        self.assertIsNone(slot.msg)                # a window with no message
        self.assertEqual(slot.take_due(), 100)     # the consumer consumes that window
        self.assertIsNone(slot.msg)                # nothing to speak, and the mark is gone
        slot.msg = 'm1'                            # the second store lands afterwards
        self.assertIsNone(slot.due)                # stranded: no window owns it now

    def test_the_c_slot_is_one_node(self):
        voice = VOICE.read_text(encoding='utf-8')
        self.assertIn('static _Atomic(care_claim_t *) s_care_claim;', voice)
        self.assertIn('return atomic_exchange(&s_care_claim, NULL);', voice)
        self.assertIn('if (!atomic_compare_exchange_strong(&s_care_claim, &empty, claim)) {', voice)
        # The node carries both, and no separate flag is left to drift from it.
        self.assertNotIn('s_light_care_due', voice)
        self.assertNotIn('s_light_care_msg', voice)
        claim = body_of(voice, 'bool muse_voice_request_light_care(const char *message)')
        self.assertLess(claim.index('claim->due ='), claim.index('atomic_compare_exchange_strong'))
        self.assertLess(claim.index('claim->msg = copy;'), claim.index('atomic_compare_exchange_strong'))
        # The consumer only ever frees what it took.
        self.assertIn('care_claim_free(care_claim_take());', voice)
        self.assertIn('care_claim_free(mine);', voice)


class CareTurn:
    """bind_msg's care path, transcribed: a row bound before the ack is held and
    shown to nobody; a held row's parent may arrive with a later event of that
    same row, and is taken as soon as it proves the ack's id.
    """

    def __init__(self, ack_id=None, secondary=None):
        self.secondary = secondary
        self.ack = ack_id
        self.rows = {}
        self.shown = []
        self.rejected = []

    def acked(self, ack_id):
        self.ack = ack_id

    def ours(self, parent):
        if not parent:
            return False
        if parent in (self.ack, self.secondary):
            return True
        row = self.rows.get(parent)
        return bool(row) and not row['held']

    def bind(self, rid, parent=None):
        row = self.rows.get(rid)
        if row is not None:
            return self.refresh(rid, parent)
        if (self.ack or self.secondary) and parent and not self.ours(parent) and parent not in self.rows:
            self.rejected.append(rid)
            return None
        self.rows[rid] = {'parent': parent or '', 'held': not self.ours(parent)}
        return self.rows[rid]

    def refresh(self, rid, parent):
        row = self.rows[rid]
        if row['held'] and parent and not row['parent']:
            row['parent'] = parent
        if row['held'] and self.ours(row['parent']):
            row['held'] = False
        return row

    def show(self, rid):
        row = self.rows[rid]
        if row['held']:
            return False
        self.shown.append(rid)
        return True

    def adopt_after_ack(self, ack_id):
        self.acked(ack_id)
        for rid, row in self.rows.items():
            if row['held'] and self.ours(row['parent']):
                row['held'] = False


class HeldRowModel(unittest.TestCase):
    def test_nothing_is_shown_before_the_ack(self):
        turn = CareTurn()
        turn.bind('r1', 'someone-else')
        turn.bind('r2')
        self.assertFalse(turn.show('r1'))
        self.assertFalse(turn.show('r2'))
        self.assertEqual(turn.shown, [])

    def test_a_row_that_names_the_ack_later_is_taken(self):
        turn = CareTurn()
        turn.bind('r1')                    # its first event names no parent
        turn.acked('u1')
        self.assertFalse(turn.show('r1'))  # the ack alone does not prove it
        turn.bind('r1', 'u1')              # a later event of the same row does
        self.assertFalse(turn.rows['r1']['held'])
        self.assertTrue(turn.show('r1'))

    def test_the_old_early_return_left_it_held_forever(self):
        """The replaced shape: a bound row returned untouched."""
        turn = CareTurn()
        turn.bind('r1')
        turn.acked('u1')
        if False:                          # the old 'if (i >= 0) return i;'
            turn.bind('r1', 'u1')
        self.assertTrue(turn.rows['r1']['held'])
        self.assertFalse(turn.show('r1'))  # and its own answer never played

    def test_a_foreign_parent_stays_out(self):
        turn = CareTurn()
        turn.acked('u1')
        self.assertIsNone(turn.bind('r1', 'someone-else'))
        self.assertEqual(turn.rejected, ['r1'])
        turn.bind('r2')                    # unparented after the ack: not ours
        self.assertFalse(turn.show('r2'))
        turn.bind('r2', 'u1')
        self.assertTrue(turn.show('r2'))

    def test_delayed_ack_alias_only(self):
        turn = CareTurn('u1', 'alias')
        turn.bind('r')
        self.assertFalse(turn.show('r'))
        turn.bind('r', 'alias')
        self.assertTrue(turn.show('r'))
        self.assertIsNone(turn.bind('other', 'unrelated'))

    def test_the_ack_adopts_only_rows_that_name_it(self):
        turn = CareTurn()
        turn.bind('r1')
        turn.bind('r2')
        turn.rows['r1']['parent'] = 'u1'
        turn.rows['r2']['parent'] = 'someone-else'
        turn.adopt_after_ack('u1')
        self.assertFalse(turn.rows['r1']['held'])
        self.assertTrue(turn.rows['r2']['held'])


class CareWait:
    """The event held between care_begin() and care_pump(), as the session has it.

    care_begin() starts the turn and holds the text; care_pump() sends it once
    the subscribe's status frame says 2xx, and turn_finish() frees a text whose
    turn ended first. One text is sent at most once and freed at most once.
    """

    def __init__(self):
        self.held = None
        self.sent = []
        self.freed = []

    def begin(self, text, ready):
        if ready:
            self.sent.append(text)
        else:
            self.held = text

    def pump(self, ready, timed_out=False):
        if self.held is None:
            return
        if ready:
            text, self.held = self.held, None
            self.sent.append(text)
        elif timed_out:
            self.freed.append(self.held)
            self.held = None

    def finish(self):
        if self.held is not None:
            self.freed.append(self.held)
            self.held = None


class CareWaitModel(unittest.TestCase):
    def test_nothing_goes_out_before_the_subscription_is_accepted(self):
        wait = CareWait()
        wait.begin('m1', ready=False)
        for _ in range(10):
            wait.pump(ready=False)
        self.assertEqual(wait.sent, [])
        wait.pump(ready=True)
        self.assertEqual(wait.sent, ['m1'])
        self.assertIsNone(wait.held)

    def test_an_accepted_subscription_sends_it_at_once(self):
        wait = CareWait()
        wait.begin('m1', ready=True)
        self.assertEqual(wait.sent, ['m1'])
        # Pumps that follow have nothing left to send: never a second event.
        wait.pump(ready=True, timed_out=True)
        self.assertEqual(wait.sent, ['m1'])
        self.assertEqual(wait.freed, [])

    def test_a_turn_that_ends_first_frees_the_event_unsent(self):
        wait = CareWait()
        wait.begin('m1', ready=False)
        wait.finish()
        wait.pump(ready=True)
        self.assertEqual(wait.sent, [])
        self.assertEqual(wait.freed, ['m1'])

    def test_a_subscription_that_never_answers_fails_closed(self):
        wait = CareWait()
        wait.begin('m1', ready=False)
        wait.pump(ready=False, timed_out=True)
        self.assertEqual(wait.sent, [])
        self.assertEqual(wait.freed, ['m1'])
        wait.finish()
        self.assertEqual(wait.freed, ['m1'])


class CareVoiceSeam(unittest.TestCase):
    def setUp(self):
        self.source = SESSION.read_text(encoding='utf-8')

    def test_the_event_is_sent_in_voice_modality_once_subscribed(self):
        care = body_of(self.source, 'static void care_begin(uint32_t gen, char *text)')
        self.assertIn('if (!turn_start(gen, false))', care)
        self.assertIn('send_chat(text, "voice", false);', care)
        # The ack binds the reply to this request, so the turn is marked for it
        # and the subscription is checked before the message goes out.
        self.assertLess(care.index('turn_start('), care.index('s_turn.care = true;'))
        self.assertLess(care.index('s_turn.care = true;'), care.index('care_sub_ready()'))
        self.assertLess(care.index('care_sub_ready()'), care.index('send_chat('))
        self.assertLess(care.index('send_chat('), care.rindex('free(text);'))

    def test_the_event_waits_for_the_subscription_to_be_accepted(self):
        """A live slot only means the subscribe was sent, not that Muse took it."""
        # open_stream() returns before the answer; its own status starts at 0.
        self.assertIn('slot->status = 0;', body_of(self.source, 'static int64_t open_stream(kind_t kind, const char *verb, const char *path, const char *content_type,\n                           const char *accept, const char *body, bool end_body)'))
        ready = body_of(self.source, 'static bool care_sub_ready(void)')
        self.assertIn('sub && sub->kind == K_SUB', ready)
        self.assertIn('sub->status >= 200 && sub->status < 300', ready)
        # Until then the text is held, and a bounded wait ends in a failure.
        care = body_of(self.source, 'static void care_begin(uint32_t gen, char *text)')
        self.assertIn('if (!care_sub_ready()) {', care)
        self.assertIn('s_care_wait = text;', care)
        self.assertLess(care.index('s_care_wait = text;'), care.index('send_chat('))
        pump = body_of(self.source, 'static void care_pump(void)')
        self.assertLess(pump.index('if (!s_care_wait) {'), pump.index('care_sub_ready()'))
        self.assertIn('char *text = s_care_wait;', pump)
        self.assertLess(pump.index('s_care_wait = nullptr;'), pump.index('send_chat('))
        self.assertIn('#define CARE_SUB_WAIT_US (8 * 1000000LL)', self.source)
        self.assertIn('now_us() - s_care_wait_us > CARE_SUB_WAIT_US', pump)
        self.assertIn('turn_fail("NOT SUBSCRIBED");', pump)
        self.assertLess(pump.index('care_wait_forget();'), pump.index('turn_fail("NOT SUBSCRIBED");'))
        # Every way a turn ends frees a text that never went out...
        self.assertIn('care_wait_forget();', body_of(self.source, 'static void turn_finish(void)'))
        # ...a lost connection fails it rather than waiting out the bound...
        drop = body_of(self.source, 'static void drop_connection(const char *why)')
        self.assertIn('in_turn = in_turn || s_care_wait;', drop)
        # ...and the session loop is what sends it once the answer is in.
        self.assertEqual(self.source.count('care_pump();'), 1)
        self.assertLess(self.source.index('sent = VOICE_NOTE ? record_note() : pump_mic();'),
                        self.source.index('care_pump();'))

    def test_the_turn_is_refused_until_the_session_is_configured(self):
        api = body_of(self.source, 'extern "C" void muse_hatch_care_turn(const char *message)')
        for need in ('!s_cmds', 'muse_hatch_configured()', 'CMD_CARE', 'xQueueSend(s_cmds'):
            self.assertIn(need, api)
        # Copied before the sensor's buffer may go, and freed if the queue is full.
        self.assertIn('memcpy(copy, message, n);', api)
        self.assertIn('free(copy);', api)
        # Its own turn number: a press replaces it, it never replaces a press.
        self.assertIn('uint32_t gen = ++s_gen;', api)

    def test_a_reply_must_prove_it_answers_this_request(self):
        ours = body_of(self.source, 'static bool care_ours(const char *parent)')
        # A row with no parent answers nothing: unproven, not "probably ours".
        self.assertIn('if (!parent || !parent[0]) {', ours)
        self.assertIn('return false;', ours)
        self.assertIn('if (care_ack_id(parent)) {', ours)
        self.assertIn('return i >= 0 && care_row_ours(s_turn.msgs[i]);', ours)
        ack = body_of(self.source, 'static bool care_ack_id(const char *parent)')
        self.assertIn('s_turn.acked && is_user_id(parent)', ack)
        self.assertIn('return s_turn.care || s_turn.native_note;', body_of(self.source, 'static bool native_reply(void)'))
        ids = body_of(self.source, 'static bool is_user_id(const char *id)')
        for k in (0, 1):
            self.assertIn(f'!strcmp(id, s_turn.user_ids[{k}])', ids)
        bind = body_of(self.source, 'static int bind_msg(const char *id, cJSON *payload)')
        self.assertIn('if (native_reply() && s_turn.acked && parent && parent[0] && !care_ours(parent) && find_msg(parent) < 0) {', bind)
        self.assertIn('muse_chat_reject(&s_turn.rejected, id);', bind)
        self.assertIn('m.held = true;', bind)
        # A row held before the ack is taken as its own once the ack proves it.
        adopt = body_of(self.source, 'static void care_adopt(void)')
        self.assertIn('if (m.done && (m.len || s_turn.native_note) && m.tts == TTS_NONE) {', adopt)
        self.assertIn('m.tts = TTS_QUEUED;', adopt)

    def test_a_held_row_takes_a_parent_that_arrives_later(self):
        """A bound row is not final: a later event of it may name its parent."""
        bind = body_of(self.source, 'static int bind_msg(const char *id, cJSON *payload)')
        refresh = bind[:bind.index('if (s_turn.phase != P_WAIT_REPLY) {')]
        self.assertIn('m.parent[0] && strcmp(m.parent, parent)', refresh)
        self.assertIn('if (m.held && !m.parent[0]) {', refresh)
        self.assertLess(refresh.index('strlcpy(m.parent, parent,'), refresh.index('if (s_turn.acked) care_adopt();'))
        # and it is the one place that adopts: no second copy in on_message.
        self.assertNotIn('care_ours(m.parent)', body_of(self.source, 'static void on_message(const char *event, cJSON *payload, cJSON *line)'))

    def test_nothing_unproven_is_captioned_or_spoken(self):
        self.assertIn('if (!m.len || !speakable(m)) return;',
                      body_of(self.source, 'static void show_reply_start(const msg_t &m)'))
        self.assertIn('speakable(m)', body_of(self.source, 'static void message_done(int i, const char *final_text)'))
        self.assertIn('!speakable(m)', body_of(self.source, 'static void start_tts(void)'))
        speakable = body_of(self.source, 'static bool speakable(const msg_t &m)')
        self.assertIn('return !m.held && !m.dropped;', speakable)

    def test_a_turn_nothing_proved_fails_instead_of_ending_quietly(self):
        done = body_of(self.source, 'static void turn_done(bool complete)')
        self.assertLess(done.index('care_drop_held()'), done.index('care_any_proven()'))
        self.assertIn('if (!care_any_proven()) {', done)
        self.assertIn('turn_fail("NO REPLY FROM MUSE");', done)
        # Dropped rows are forgotten unshown: rejected, unqueued, marked.
        drop = body_of(self.source, 'static int care_drop_held(void)\n{')
        self.assertIn('m.dropped = true;', drop)
        self.assertIn('m.tts = TTS_NONE;', drop)

    def test_the_audio_is_muses_own_official_stream_url_encoded(self):
        path = body_of(self.source, 'static bool care_tts_path(char *out, size_t cap, const char *id, bool older)')
        for endpoint in (OFFICIAL, OLDER):
            self.assertIn(endpoint, path)
        self.assertIn('%s?message_id=', path)
        # Percent-encoded one byte at a time: a reply id is not a raw path.
        self.assertIn('out[n++] = hex[', path)
        self.assertNotIn('strcat', path)
        self.assertNotIn('strcpy', path)
        # The official path is the one a care turn tries first.
        self.assertIn('care_tts_open(false)', body_of(self.source, 'static void start_tts(void)'))
        open_ = body_of(self.source, 'static bool care_tts_open(bool older)')
        self.assertIn('open_stream(K_TTS, "GET", path, nullptr, "audio/mpeg", nullptr, false)', open_)

    def test_the_older_path_is_tried_once_and_only_on_a_404(self):
        end = body_of(self.source, 'static void tts_end(stream_t *s, bool ok)')
        self.assertLess(end.index('const int status = s->status;'), end.index('close_stream(s);'))
        self.assertIn('if (!ok && status == 404 && !s_turn.tts_retried) {', end)
        failure = body_of(self.source, 'static void native_audio_failed(const char *why)')
        self.assertRegex(failure, r'if \(!s_turn.native_note\) \{\s*turn_fail\(why\);\s*return;')
        self.assertEqual(end.count('care_tts_open(true)'), 1)
        # Anything else that fails says so, and the stream's end lets decode()
        # drain it rather than claiming the reply is finished here.
        self.assertIn('native_audio_failed("NO VOICE FROM MUSE");', end)
        self.assertIn('s_turn.mp3_ended = true;', end)

    def test_a_refused_audio_stream_never_reaches_the_decoder(self):
        """An error's body is an error, not MP3, and its 404 is what retries."""
        frame = body_of(self.source, 'static bool on_frame(const DecodedServiceFrame &f)')
        # The status is recorded, and a refusal ends the stream instead of
        # feeding its body on as audio.
        self.assertLess(frame.index('s->status = f.response.status;'),
                        frame.index('if (f.response.status >= 400) {'))
        self.assertLess(frame.index('return on_http_error(s, f.response);'),
                        frame.index('stream_data(s, f.response.body);'))
        err = body_of(self.source, 'static bool on_http_error(stream_t *s, const ApplicationResponseView &resp)')
        self.assertIn('return stream_end(s, false);', err)
        # stream_end hands the refusal, and the status it recorded, to tts_end.
        end = body_of(self.source, 'static bool stream_end(stream_t *s, bool ok)')
        self.assertIn('tts_end(s, ok);', end)
        # A closed slot is not found again, so neither the error's own body nor
        # a late chunk of it can reach tts_data().
        self.assertIn('if (s.kind != K_NONE && s.id == id) {',
                      body_of(self.source, 'static stream_t *find_stream(int64_t id)'))
        self.assertIn('s->kind = K_NONE;', body_of(self.source, 'static void close_stream(stream_t *s)'))
        data = body_of(self.source, 'static void stream_data(stream_t *s, ConstByteSpan data)')
        self.assertIn('if (s->msg == s_turn.tts_msg && s->status >= 200 && s->status < 300) {', data)

    def test_an_empty_stream_fails_on_the_frames_it_decoded(self):
        decode = body_of(self.source, 'static void decode(void)')
        self.assertIn('if (native_reply() && !s_turn.tts_frames) {', decode)
        # Received bytes, counted before the buffer may clamp them, name the case.
        self.assertIn('care: reply %s carried no speech (%u bytes)', decode)
        self.assertIn('native_audio_failed("NO VOICE FROM MUSE");', decode)
        # The buffer may already be drained when the check runs, so its length
        # alone cannot say whether a reply was spoken.
        self.assertNotIn('!s_turn.mp3_len && !s_turn.mp3_len', decode)
        data = body_of(self.source, 'static void tts_data(const uint8_t *data, size_t len)')
        self.assertIn('s_turn.tts_rx += (uint32_t)len;', data)

    def test_the_turn_is_bounded_in_time(self):
        self.assertIn('#define CARE_DEADLINE_US (45 * 1000000LL)', self.source)
        self.assertIn('native_reply() && complete && !care_any_proven()', self.source)
        check = body_of(self.source, 'static void check_turn(void)')
        # No first row, or audio that stopped arriving: both are failures.
        self.assertIn('t - s_turn.chat_us > CARE_DEADLINE_US', check)
        self.assertIn('t - s_turn.tts_last_us > CARE_DEADLINE_US', check)
        # A care turn is never detached into a late reply: it is one answer.
        self.assertIn('!care_active()', check)
        # The deadline holds with no ack too: it counts from the send, not from
        # an acknowledgement that may never come.
        tail = check[check.index('if (!s_turn.nmsgs) {'):]
        self.assertIn('if (native_reply() && t - s_turn.chat_us > CARE_DEADLINE_US) {', tail)
        self.assertNotIn('acked', tail[:tail.index('CARE_DEADLINE_US')])

    def test_the_session_has_no_player_of_its_own(self):
        for player in ('muse_audio_write', 'i2s_'):
            self.assertNotIn(player, self.source)

    def test_the_end_log_names_the_ids_and_the_counts_only(self):
        log = log_line(self.source, 'care end:')
        for field in ('user=%s', 'reply=%s', 'http=%d', 'bytes=%u', 'frames=%u',
                      'complete=%d', 'unproven=%d'):
            self.assertIn(field, log)
        # The two ids are the only words in it: no reply text, no audio.
        self.assertEqual(log.count('%s'), 2)

    def test_the_sensor_hands_the_event_to_the_care_turn(self):
        sensors = SENSORS.read_text(encoding='utf-8')
        self.assertNotIn('muse_event_sender_send', sensors)
        self.assertNotIn('events/muse_event_sender.h', sensors)
        self.assertIn('muse_voice_request_light_care(message)', sensors)
        check = sensors.index('if (written < 0 || (size_t)written >= sizeof(message))')
        self.assertLess(check, sensors.index('muse_voice_request_light_care(message)'))

    def test_other_events_still_go_out_as_text(self):
        send = body_of(SENDER.read_text(encoding='utf-8'), 'bool muse_event_sender_send(')
        self.assertIn('"output_modality"', send)
        self.assertIn('"text"', send)

    def test_the_headers_declare_what_the_sources_define(self):
        self.assertIn('bool muse_voice_request_light_care(const char *message);',
                      VOICE_H.read_text(encoding='utf-8'))
        self.assertIn('void muse_hatch_care_turn(const char *message);',
                      CHAT_H.read_text(encoding='utf-8'))
        self.assertIn('void muse_hatch_care_turn(const char *message)',
                      self.source)


if __name__ == '__main__':
    unittest.main()
