"""Run K10 voice-note upload, correlation and native TTS with fake transport."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


MUSE = Path(__file__).resolve().parents[1] / "components/muse"
CHAT = (MUSE / "muse_chat_session.cpp").read_text(encoding="utf8")


def function(name):
    match = re.search(r"^static [\w ]+ \*?" + name + r"\([^;{}]*\)\s*\{", CHAT, re.M)
    if not match:
        raise AssertionError("Missing function: " + name)
    return CHAT[match.start():CHAT.index("\n}\n", match.end()) + 3]


class NativeNote(unittest.TestCase):
    def test_note_routing(self):
        self.assertIn("muse_voice_note_head(", function("open_note"))
        start = function("start_tts")
        self.assertLess(start.index("native_reply()"), start.index("care_tts_open(false)"))
        self.assertLess(start.index("care_tts_open(false)"), start.index("muse_tts_stream_open"))

    def test_envelope_ownership_and_playback(self):
        compiler = os.getenv("CXX") or ("cl" if os.name == "nt" else "c++")
        if not shutil.which(compiler):
            self.skipTest("C++ compiler unavailable")
        types = CHAT[CHAT.index("enum kind_t"):CHAT.index("EXT_RAM_BSS_ATTR static turn_t")]
        functions = "".join(function(name) for name in (
            "native_reply", "open_note", "find_msg", "is_user_id", "parent_id",
            "care_row_ours", "care_ack_id", "care_ours", "care_self_reply", "care_adopt",
            "bind_msg", "speakable", "care_tts_path", "care_tts_open", "native_audio_failed", "start_tts", "tts_end"))
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "native.cpp"
            exe = Path(tmp) / "native.exe"
            source.write_text(PRELUDE + types + FAKES + functions + CASES, encoding="utf8")
            if Path(compiler).stem.lower() == "cl":
                args = ["/nologo", "/utf-8", "/std:c++17", "/EHsc", "/I" + str(MUSE), str(source)]
            else:
                args = ["-std=c++17", "-I", str(MUSE), str(source), "-o", str(exe)]
            subprocess.run([compiler, *args], cwd=tmp, check=True)
            output = subprocess.check_output([str(exe)], cwd=tmp, text=True)
        voice, text = map(json.loads, output.splitlines())
        self.assertEqual(voice, {"node_id": "gadget-k10", "message": "",
                                 "device": "mcu-wearable", "output_modality": "voice",
                                 "items": [{"type": "file", "mime_type": "audio/wav",
                                            "filename": "voice_note.wav", "data_base64": "UklGRg=="}]})
        self.assertEqual(text, dict(voice, output_modality="text"))


PRELUDE = r'''
#include <cassert>
#include <cstdio>
#include <string>
#define CONFIG_MUSE_BOARD_DFROBOT_UNIHIKER_K10 1
#define CONFIG_MUSE_REALTIME_VOICE 1
#define CONFIG_MUSE_K10_CARTESIA 1
#ifdef _MSC_VER
#define __attribute__(x)
#endif
#include "muse_chat_priv.h"
#include "tts/tts_stream.h"
#define ESP_LOGI(...) ((void)0)
#define ESP_LOGW(...) ((void)0)
#define CAPTION_LEN strlen
enum { MIC_RATE=16000, TEXT_MAX=80, TEXT_CHARS_PER_S=10, MAX_MSGS=8, M_TTS };
using mp3dec_t = int;
'''

FAKES = r'''
static turn_t s_turn;
static stream_t audio;
static std::string head, path, failure;
static int opens, third_party, shown;
static bool offline, configured;
bool muse_tts_configured() { return configured; }
static void mp3dec_init(mp3dec_t *) {}
static int64_t now_us() { return 1; }
static void strlcpy(char *out, const char *src, size_t n) { snprintf(out, n, "%s", src); }
static void turn_fail(const char *why) { failure = why; }
static void show_reply_start(const msg_t &) { ++shown; }
static bool pending_played(const char *) { return false; }
struct cJSON { const char *parent; };
static const char *cJSON_GetObjectItem(cJSON *p, const char *) { return p->parent; }
static const char *cJSON_GetStringValue(const char *s) { return s; }
const char *muse_chat_node_id() { return "gadget-k10"; }
void muse_hatch_wav_header(uint8_t *, uint32_t) {}
static bool send_body(int64_t, const uint8_t *bytes, size_t len, bool) {
    head.assign(reinterpret_cast<const char *>(bytes), len);
    return true;
}
static int64_t open_stream(kind_t kind, const char *verb, const char *url, const char *,
                           const char *accept, const char *, bool) {
    if (kind == K_CHAT) {
        assert(!strcmp(verb, "POST") && !strcmp(url, "/chat/stream"));
        return 1;
    }
    assert(kind == K_TTS && !strcmp(verb, "GET") && !strcmp(accept, "audio/mpeg"));
    path = url; ++opens;
    return offline ? 0 : 2;
}
static stream_t *find_stream(int64_t id) { return id == 2 ? &audio : nullptr; }
static void close_stream(stream_t *) {}
static bool muse_settings_speaker_on() { return true; }
static int muse_settings_volume() { return 10; }
static bool tts_is_current(uint32_t) { return true; }
static void mark(int) {}
muse_tts_stream_t *muse_tts_stream_open(const char *, uint32_t, muse_tts_current_fn) {
    ++third_party; return nullptr;
}
'''

CASES = r'''
static void note(unsigned len = 5) {
    static char text[MAX_MSGS * TEXT_MAX] = "reply";
    static uint8_t wav[MUSE_HATCH_WAV_HEADER];
    s_turn = turn_t{};
    assert(!native_reply());
    s_turn.care = true; assert(native_reply()); s_turn.care = false;
    s_turn.note = wav;
    assert(open_note() && s_turn.native_note && !s_turn.care && native_reply());
    s_turn.phase = P_WAIT_REPLY; s_turn.tts_msg = -1;
    s_turn.texts = text; s_turn.pcm_bytes = 640; // otherwise Cartesia would be ineligible
    opens = shown = 0; failure.clear();
    cJSON ours{"user"}, foreign{"other"}, unknown{nullptr};
    assert(bind_msg("a/b", &ours) == 0);
    auto &row = s_turn.msgs[0];
    row.done = true; row.len = len; row.tts = TTS_QUEUED;
    start_tts();
    assert(row.held && !speakable(row) && !opens && !shown && !third_party);
    row.tts = TTS_NONE;
    s_turn.acked = true; strlcpy(s_turn.user_ids[1], "user", 80);
    care_adopt();
    assert(speakable(row) && row.tts == TTS_QUEUED);
    assert(bind_msg("bad", &foreign) < 0 && bind_msg("bad", &unknown) < 0);
    assert(bind_msg("missing", &unknown) == 1 && !speakable(s_turn.msgs[1]));
    start_tts();
    assert(opens == 1 && path == "/api/voice/tts-stream?message_id=a%2Fb" && !third_party);
}
int main() {
    note();
    assert(shown == 1 && !s_turn.silent && failure.empty());
    puts((head + "UklGRg==" MUSE_HATCH_NOTE_TAIL).c_str());
    char text[MUSE_NOTE_HEAD_MAX];
    size_t n = muse_note_head(text, sizeof(text), muse_chat_node_id());
    assert(n && n == strlen(text));
    puts((std::string(text) + "UklGRg==" MUSE_HATCH_NOTE_TAIL).c_str());
    assert(!muse_voice_note_head(text, 1, muse_chat_node_id()));
    audio.status = 404; tts_end(&audio, false);
    assert(opens == 2 && path == "/voice/tts-stream?message_id=a%2Fb" && failure.empty());
    tts_end(&audio, false);
    assert(opens == 2 && s_turn.silent && failure.empty() && !third_party);
    note(0); audio.status = 503; tts_end(&audio, false);
    assert(opens == 1 && failure == "NO VOICE FROM MUSE" && !third_party);
    offline = true; note();
    assert(failure.empty() && shown && s_turn.silent && !third_party);
    configured = true;
    assert(open_note() && !native_reply() && head == text);
}
'''


if __name__ == "__main__":
    unittest.main()
