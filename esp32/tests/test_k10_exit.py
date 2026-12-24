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

"""Host replay of debounced K10 board edges through the production key handlers."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

if __package__:
    from .test_k10_menu import INPUT, function, section
else:
    from test_k10_menu import INPUT, function, section


class K10Exit(unittest.TestCase):
    def test_physical_only(self):
        poll = section(INPUT, "unsigned own = muse_board->poll_buttons();", "link_user_keys(ev);")
        self.assertLess(poll.index("own = menu_exit_chord(own, usb_locked);"),
                        poll.index("update_prompt_press(own)"))
        self.assertLess(poll.index("menu_exit_chord("), poll.index("bench_talk()"))

    def test_board_edges(self):
        code = r'''
#include <stdint.h>
#include <stdbool.h>
#include <assert.h>
#define CONFIG_MUSE_BOARD_DFROBOT_UNIHIKER_K10 1
#define MUSE_BTN_TALK_PRESS 1
#define MUSE_BTN_TALK_RELEASE 2
#define MUSE_LINK_CONFIRM 1
#define MUSE_PASS_WHY_TALK 0
#define MUSE_PTT_DOWN 1
#define MUSE_PTT_UP 2
#define NOTE_TOGGLED() false
#define muse_state_poke() ((void)0)
#define muse_state_asleep() false
#define set_asleep(...) ((void)0)
#define muse_link_state() 0
#define muse_link_confirm_press(...) false
#define muse_passcode_locked_at_press() false
#define muse_passcode_request_keypad(...) ((void)0)
#define MUSE_BTN_AUX_PRESS 4
#define MUSE_BTN_AUX_RELEASE 8
typedef enum { MUSE_MENU_UP, MUSE_MENU_DOWN, MUSE_MENU_LEFT, MUSE_MENU_SELECT, MUSE_MENU_EXIT } muse_menu_key_t;
static struct { bool audio_init, mic_init, app_touch_exit; } board, *muse_board = &board;
static int64_t now = 1, s_talk_released_us;
static int64_t esp_timer_get_time(void) { return now; }
static bool s_talk_down, locked;
static bool opened, aux_down;
static int exits, singles, ptt;
static bool muse_menu_is_open(void) { return opened; }
static bool muse_usb_mode_enabled(void) { return locked; }
static void post(int event, bool wake) { (void)event; (void)wake; ++ptt; }
static void muse_menu_key(muse_menu_key_t key) {
    if (key == MUSE_MENU_EXIT) { ++exits; opened = false; }
    else { ++singles; opened = true; }
}
''' + section(INPUT, '#define K10_MENU_HOLD_US', '#endif') + '\n'.join(
            function(INPUT, name) for name in ('menu_exit_chord', 'talk_input', 'menu_button')) + r'''
#define aux_key(p,e,i) menu_button(p,e)
static void poll(unsigned own) {
    unsigned ev = menu_exit_chord(own, locked);
    if (ev & 3) talk_input(ev);
''' + section(INPUT, '        bool aux_press = ev & MUSE_BTN_AUX_PRESS;', '        menu_hold_tick();') + r'''
    menu_hold_tick();
#endif
}
int main(void) {
    board.audio_init = true;
    const unsigned order[] = {0, MUSE_BTN_TALK_PRESS, MUSE_BTN_AUX_PRESS};
    for (int i = 0; i < 3; ++i) {
        unsigned first = order[i];
        opened = true; exits = singles = ptt = 0;
        poll(first); now += 599999; poll(5 ^ first);
        assert(exits == 1 && !opened);
        now += 900000; poll(0); poll(2); poll(1); poll(8); poll(4); poll(10);
        assert(exits == 1 && !singles && !ptt && !aux_down && !s_talk_down);
        poll(1); poll(2); assert(ptt == 2);
        poll(4); poll(8); assert(opened && singles == 1);
    }
    opened = false; exits = singles = ptt = 0;
    poll(4); poll(1); poll(2); poll(8); /* opening B does not count */
    assert(opened && !exits && singles == 2);
    poll(1); poll(2 | 4); poll(8); /* non-overlapping handoff */
    assert(!exits && singles == 4);
    poll(4); now += 600000; poll(0); assert(singles == 5);
    poll(1); poll(10); assert(!exits && singles == 6);
    locked = true; poll(5); poll(10); locked = false;
    assert(!exits && singles == 6 && !ptt);
    opened = false; poll(5); poll(10);
    assert(!exits && singles == 6 && ptt == 2);
    return 0;
}
'''
        cc = os.environ.get("CC") or shutil.which("cc") or shutil.which("cl")
        if not cc:
            self.skipTest("host C compiler needed")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "exit.c"
            src.write_text(code, encoding="utf-8")
            exe = Path(tmp) / "exit.exe"
            if Path(cc).stem.lower() == "cl":
                flags = ["/nologo", "/std:c11", "/utf-8", str(src), "/Fe:" + str(exe)]
            else:
                flags = ["-std=c11", str(src), "-o", str(exe)]
            subprocess.run([cc, *flags], cwd=tmp, check=True)
            subprocess.run([str(exe)], cwd=tmp, check=True)


if __name__ == "__main__":
    unittest.main()
