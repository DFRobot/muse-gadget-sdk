"""Run the K10 chat-session PCM dispatch and pump against a fake provider."""

from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import unittest


MUSE = Path(__file__).resolve().parents[1] / "components/muse"
CHAT = (MUSE / "muse_chat_session.cpp").read_text(encoding="utf8")


def function(signature):
    i = CHAT.index(signature)
    return CHAT[i:CHAT.index("\n}\n", i) + 3]


class K10Speech(unittest.TestCase):
    def test_routing(self):
        start = function("static void start_tts(void)")
        self.assertLess(start.index("care_tts_open(false)"), start.index("muse_tts_stream_open"))
        decode = function("static void decode(void)")
        self.assertLess(decode.index("pump_tts();"), decode.index("pace_silently();"))
        self.assertIn("muse_tts_stream_close(s_turn.speech)", function("static void turn_finish(void)"))

    def test_pcm(self):
        compiler = os.getenv("CXX") or ("cl" if os.name == "nt" else "c++")
        if not shutil.which(compiler):
            self.skipTest("C++ compiler unavailable")
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "tts.cpp"
            exe = Path(tmp) / "tts.exe"
            source.write_text(FAKES + function("static bool tts_is_current(") +
                              function("static void pump_tts(void)") +
                              function("static void start_tts(void)") + CASES, encoding="utf8")
            if Path(compiler).stem == "cl":
                args = ["/nologo", "/std:c++17", "/EHsc", "/I" + str(MUSE), str(source)]
            else:
                args = ["-std=c++17", "-I", str(MUSE), str(source), "-o", str(exe)]
            subprocess.run([compiler, *args], cwd=tmp, check=True)
            subprocess.run([str(exe)], cwd=tmp, check=True)


FAKES = r'''
#include <atomic>
#include <cassert>
#include <cstring>
#include "tts/tts_stream.h"
#define CONFIG_MUSE_BOARD_DFROBOT_UNIHIKER_K10 1
#define CONFIG_MUSE_K10_CARTESIA 1
#define ESP_LOGI(...) ((void)0)
#define CAPTION_LEN strlen
enum { MIC_RATE=16000, TEXT_MAX=80, TEXT_CHARS_PER_S=10, MINIMP3_MAX_SAMPLES_PER_FRAME=8,
       TTS_QUEUED, TTS_ACTIVE, TTS_FINISHED, M_AUDIO, M_TTS };
struct msg_t { int tts=TTS_QUEUED; const char *id="reply"; unsigned len=4, pcm_start=0, pcm_frames=0, pcm_end=0; };
static char text[]="test";
static struct turn_t {
    int nmsgs=1, tts_msg=-1; msg_t msgs[1]; uint32_t gen=7, pcm_out=3, pcm_bytes=640;
    bool silent=false, text=false; char *texts=::text; muse_tts_stream_t *speech=nullptr;
} s_turn;
static std::atomic<uint32_t> s_gen{7};
static int s_out, opens, closes, volume=10;
static bool speaker=true, configured=true, stale=false;
static int16_t s_pcm16[8];
static size_t space=5;
static muse_tts_update_t reply;
static bool speakable(msg_t &) { return true; }
static void show_reply_start(msg_t &) {}
static bool muse_settings_speaker_on() { return speaker; }
static int muse_settings_volume() { return volume; }
static void mark(int) {}
static size_t xStreamBufferSpacesAvailable(int) { return space; }
static size_t xStreamBufferSend(int, int16_t *, size_t n, int) { assert(n<=space); s_out+=int(n); return n; }
struct muse_tts_stream {} stream;
muse_tts_stream_t *muse_tts_stream_open(const char *t, uint32_t g, muse_tts_current_fn current) {
    assert(!strcmp(t,"test") && current(g)); ++opens; return configured ? &stream : nullptr;
}
muse_tts_update_t muse_tts_stream_read(muse_tts_stream_t *s, int16_t *, size_t n) {
    assert(s==&stream && n<=8 && n<=space/2); if(stale) ++s_gen; assert(reply.frames<=n); return reply;
}
void muse_tts_stream_close(muse_tts_stream_t *s) { assert(s==&stream); ++closes; }
'''

CASES = r'''
int main() {
    speaker=false; start_tts(); assert(s_turn.silent); speaker=true;
    s_turn={}; volume=0; start_tts(); assert(s_turn.silent); volume=10;
    s_turn={}; s_turn.text=true; start_tts(); assert(s_turn.silent);
    s_turn={}; s_turn.pcm_bytes=0; start_tts(); assert(s_turn.silent);
    s_turn={}; s_turn.texts=nullptr; start_tts(); assert(s_turn.silent && !opens);
    s_turn={}; configured=false; start_tts(); assert(s_turn.silent && opens==1); configured=true;
    s_turn={}; start_tts(); start_tts(); assert(opens==2 && !s_turn.silent);
    space=0; pump_tts(); assert(!s_out && !closes);
    space=5; reply={2,false,false}; pump_tts(); assert(s_out==4 && !closes);
    space=100; reply={1,true,false}; pump_tts(); assert(s_out==6 && closes==1 && !s_turn.speech);
    assert(s_turn.tts_msg==-1 && s_turn.msgs[0].pcm_frames==3 && s_turn.msgs[0].pcm_end==6);
    s_turn={}; start_tts(); reply={0,true,false}; pump_tts(); assert(s_turn.silent && closes==2);
    s_turn={}; start_tts(); reply={1,true,true}; pump_tts(); assert(s_turn.silent && closes==3);
    s_turn={}; start_tts(); stale=true; reply={2,true,false}; pump_tts(); assert(s_out==8 && closes==3);
}
'''
