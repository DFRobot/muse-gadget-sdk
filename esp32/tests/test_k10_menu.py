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

"""Exercise K10 production menu and key handlers with a fake clock and rows."""
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest


MUSE = Path(__file__).resolve().parents[1] / "components/muse"
MENU = (MUSE / "muse_menu.c").read_text(encoding="utf-8")
INPUT = (MUSE / "muse_input.c").read_text(encoding="utf-8")
HEADER = (MUSE / "muse_menu.h").read_text(encoding="utf-8")


def section(src, start, end):
    pos = src.index(start)
    return src[pos:src.index(end, pos)]


def function(src, name):
    return re.search(r"^(?:static )?\w+ " + name + r"\([^)]*\)\n\{.*?^\}", src, re.M | re.S)[0]


class K10Menu(unittest.TestCase):
    def test_guards(self):
        self.assertNotIn("Voice boost", MENU)
        self.assertIn("menu_hold_tick();", function(INPUT, "input_task"))
        self.assertIn("s_visible_rows = 5;", MENU)
        poll = section(INPUT, "unsigned own = muse_board->poll_buttons();", "link_user_keys(ev);")
        self.assertLess(poll.index("if (usb_locked)"), poll.index("update_prompt_press(own)"))
        self.assertIn("if (usb_locked) ev = 0;", poll)
        self.assertIn("muse_usb_mode_enabled()", function(INPUT, "check_sleep"))

    def test_keys(self):
        code = r'''
#include <stdint.h>
#include <stdio.h>
#include <stdbool.h>
#include <assert.h>
#include <string.h>
#define CONFIG_MUSE_BOARD_DFROBOT_UNIHIKER_K10 1
#define CONFIG_MUSE_WAKEWORD_ENABLE 1
#define CONFIG_MUSE_REALTIME_VOICE 1
#define CONFIG_MUSE_VOICE_SOFTWARE_AEC 1
#define MUSE_BTN_TALK_PRESS 1
#define MUSE_BTN_TALK_RELEASE 2
#define MUSE_LINK_CONFIRM 1
#define MUSE_PASS_WHY_TALK 0
#define MUSE_PTT_DOWN 1
#define MUSE_PTT_UP 2
#define NOTE_TOGGLED() false
#define LV_OBJ_FLAG_HIDDEN 1
#define ESP_LOGI(...) ((void)0)
#define muse_state_poke() ((void)0)
#define muse_state_asleep() false
#define set_asleep(...) ((void)0)
#define muse_link_state() 0
#define muse_link_confirm_press(...) false
#define muse_passcode_locked_at_press() false
#define muse_passcode_request_keypad(...) ((void)0)
''' + section(HEADER, 'typedef enum {', '/* Safe from any task.') + section(
            MENU, 'typedef enum {', 'static QueueHandle_t') + r'''
static struct { bool audio_init, mic_init, app_touch_exit; } board, *muse_board = &board;
static int64_t now = 1, s_talk_released_us;
static int64_t esp_timer_get_time(void) { return now; }
static bool s_talk_down, locked, fail;
static int s_sel, s_first, s_visible_rows = 5, s_rows[ITEM_COUNT], presses, ptt, resets, powers;
static view_t s_view;
static int volume = 10, fake_lux = 200;
static bool speaker = true;
static bool hidden[ITEM_COUNT];
static char s_title[40], s_hint_down[40], s_hint_select[40];
static void set_text(char *s, const char *v) { assert(strlen(v) < 40); memcpy(s,v,strlen(v)+1); }
static void lv_obj_set_flag(int row, int flag, bool hide) { (void)flag; hidden[row] = hide; }
static bool muse_menu_is_open(void) { return s_view != VIEW_CLOSED; }
static bool muse_usb_mode_enabled(void) { return locked; }
static bool muse_usb_mode_request(void) { return locked = !fail; }
static void post(int event, bool wake) { (void)wake; ptt = event; }
static void muse_input_request_power_off(void) { ++powers; }
static void muse_link_reset_setup(void) { ++resets; }
static void muse_state_set_caption(const char *s) { (void)s; }
static void show(view_t v) { s_view = v; }
static void open_menu(void) { s_sel = 0; show(VIEW_LIST); }
static bool page_scroll(int dir) { (void)dir; return false; }
static void page_hint(void) {}
static void refresh(void) {}
#define muse_settings_volume() volume
#define muse_settings_speaker_on() speaker
#define muse_settings_light_lux() fake_lux
#define muse_settings_set_light_lux(v) (fake_lux = (v))
#define muse_settings_set_volume(v) (volume = (v))
#define muse_voice_request_chirp() ((void)0)
#define muse_state_set_asleep(v) ((void)0)
#define lv_obj_add_flag(...) ((void)0)
static bool s_root = true, s_open;
''' + '\n'.join(function(MENU, name) for name in (
            "item_shown", "menu_volume", "k10_value_row", "k10_page", "value_step", "muse_menu_close")) + "\n" + (
            section(MENU, 'static void activate(', '    case ITEM_SPEAKER:') +
            section(MENU, '    case ITEM_LIGHT_LUX: {', '    case ITEM_CALL_GREETING:') +
            section(MENU, '    case ITEM_INFO:\n        show(', '/* Only Enter/Select') + function(MENU, 'handle')) + r'''
static void muse_menu_key(muse_menu_key_t key) { ++presses; handle(key); }
''' + section(INPUT, '#define K10_MENU_HOLD_US', '#endif') + '\n' + function(
            INPUT, 'menu_button') + '\n' + function(INPUT, 'talk_input') + r'''
static void key(bool b, int duration) {
    int before = presses;
    if (b) menu_button(true, true); else talk_input(MUSE_BTN_TALK_PRESS);
    now += duration;
    if (b) menu_button(false, true); else talk_input(MUSE_BTN_TALK_RELEASE);
    assert(presses == before + 1);
}
static void hold_threshold_test(void) {
    int initial = presses;
    menu_button(true, true); /* B opens, even a long opening press does not select */
    now += 900000; menu_hold_tick();
    menu_button(false, true);
    assert(presses == initial + 1 && s_sel == ITEM_VOLUME && volume == 10);

    menu_button(true, true);
    now += 599999; menu_hold_tick(); assert(volume == 10);
    ++now; menu_hold_tick(); assert(volume == 25); /* still held */
    now += 3000000; menu_hold_tick(); menu_button(false, true);
    assert(presses == initial + 2 && volume == 25 && s_sel == ITEM_VOLUME);
    talk_input(MUSE_BTN_TALK_PRESS);
    now += 600001; menu_hold_tick(); assert(volume == 0);
    now += 800000; menu_hold_tick(); talk_input(MUSE_BTN_TALK_RELEASE);
    assert(presses == initial + 3 && volume == 0 && s_sel == ITEM_VOLUME);

    s_sel = ITEM_SLEEP; menu_button(true, true); now += 599999; menu_hold_tick();
    assert(s_sel == ITEM_SLEEP); menu_button(false, true); k10_page();
    assert(s_sel == ITEM_LIGHT_CARE && s_first == ITEM_LIGHT_CARE);
    talk_input(MUSE_BTN_TALK_PRESS); now += 599999; menu_hold_tick();
    assert(s_sel == ITEM_LIGHT_CARE); talk_input(MUSE_BTN_TALK_RELEASE); k10_page();
    assert(s_sel == ITEM_SLEEP && !s_first);

    s_sel = ITEM_RESET; menu_button(true, true); now += 600000; menu_hold_tick();
    assert(s_view == VIEW_RESET && resets == 0);
    now += 3000000; menu_hold_tick(); menu_button(false, true);
    assert(s_view == VIEW_RESET && resets == 0);
    menu_button(true, true); now += 600000; menu_hold_tick();
    assert(s_view == VIEW_CLOSED && resets == 1);
    menu_button(false, true); assert(s_view == VIEW_CLOSED && resets == 1);

    open_menu(); s_sel = ITEM_INFO; ptt = 0;
    talk_input(MUSE_BTN_TALK_PRESS); now += 600000; menu_hold_tick();
    assert(s_view == VIEW_CLOSED && !ptt);
    now += 800000; menu_hold_tick(); talk_input(MUSE_BTN_TALK_RELEASE);
    assert(!ptt && !s_talk_down && s_view == VIEW_CLOSED);
    open_menu(); menu_button(true, true); muse_menu_close(); menu_hold_tick();
    open_menu(); now += 600000; menu_hold_tick(); menu_button(false, true);
    assert(s_sel == ITEM_VOLUME && volume == 0); /* cancelled on close */
    locked = true; menu_button(true, true); now += 600000; menu_hold_tick();
    menu_button(false, true); assert(volume == 0 && s_sel == ITEM_VOLUME);
    locked = false; muse_menu_close(); resets = 0; volume = 10;
}
int main(void) {
    board.audio_init = true;
    hold_threshold_test();
    talk_input(MUSE_BTN_TALK_PRESS); assert(ptt == MUSE_PTT_DOWN);
    talk_input(MUSE_BTN_TALK_RELEASE); assert(ptt == MUSE_PTT_UP);
    key(true, 900000); assert(s_view == VIEW_LIST && s_sel == ITEM_VOLUME && volume == 10);
    key(false, 600000); assert(volume == 0 && s_sel == ITEM_VOLUME);
    key(false, 600000); assert(volume == 100 && s_sel == ITEM_VOLUME);
    key(true, 600000); assert(volume == 0 && s_sel == ITEM_VOLUME);
    for (int i = 1; i <= 5; ++i) {
        key(true, 600000); assert(volume == (i % 5) * 25 && s_sel == ITEM_VOLUME);
    }
    for (int i = 4; i >= 0; --i) {
        key(false, 600000); assert(volume == i * 25 && s_sel == ITEM_VOLUME);
    }
    speaker = false; volume = 75; assert(menu_volume() == 0);
    key(true, 600000); assert(volume == 25);
    volume = 75; key(false, 600000); assert(volume == 100); speaker = true;
    const int order[] = { ITEM_VOLUME, ITEM_MIC, ITEM_WAKE, ITEM_CALL_GREETING, ITEM_SLEEP,
                          ITEM_LIGHT_CARE, ITEM_LIGHT_LUX, ITEM_PHONE, ITEM_USB,
                          ITEM_INFO, ITEM_RESET, ITEM_SLEEP_NOW };
    const char *titles[] = { "SETTINGS 1/3", "FEATURES 2/3", "SYSTEM 3/3" };
    for (int i = 0; i < ITEM_COUNT; ++i) s_rows[i] = i;
    for (int dir = 1; dir >= -1; dir -= 2) {
        for (int i = 0; i < COUNT(order); ++i) {
            int pos = (COUNT(order) + dir * i) % COUNT(order);
            assert(s_sel == order[pos]);
            k10_page();
            int first = pos < 5 ? 0 : pos < 9 ? 5 : 9;
            int end = pos < 5 ? 5 : pos < 9 ? 9 : 12;
            assert(!strcmp(s_title, titles[pos < 5 ? 0 : pos < 9 ? 1 : 2]));
            assert(s_first == order[first] && k10_value_row(s_sel) == (pos < 8));
            for (int j = 0; j < ITEM_COUNT; ++j) {
                bool shown = false;
                for (int k = first; k < end; ++k) if (order[k] == j) shown = true;
                assert(hidden[j] != shown);
            }
            key(dir > 0, 599999);
        }
        assert(s_sel == ITEM_VOLUME);
    }
    s_sel = ITEM_LIGHT_LUX; fake_lux = 50;
    const int steps[] = { 50, 100, 200, 300, 500, 1000, 2000 };
    for (int i = 1; i <= COUNT(steps); ++i) { key(true, 600000); assert(fake_lux == steps[i % COUNT(steps)]); }
    for (int i = COUNT(steps)-1; i >= 0; --i) { key(false, 600000); assert(fake_lux == steps[i]); }
    fake_lux = 250; key(true, 600000); assert(fake_lux == 300);
    fake_lux = 250; key(false, 600000); assert(fake_lux == 200);
    for (int v = VIEW_CLOSED; v <= VIEW_USB; ++v) {
        s_view = (view_t)v; handle(MUSE_MENU_EXIT);
        assert(s_view == VIEW_CLOSED && !resets && !powers);
    }
    open_menu();
    s_sel = ITEM_RESET; key(true, 700000); assert(s_view == VIEW_RESET);
    key(false, 700000); assert(s_view == VIEW_LIST && !resets);
    key(true, 700000); key(true, 1); assert(s_view == VIEW_LIST && !resets);
    key(true, 700000); key(true, 700000); assert(resets == 1 && !muse_menu_is_open());
    open_menu(); s_sel = ITEM_POWER; key(true, 700000); assert(s_view == VIEW_POWER && !powers);
    key(true, 700000); assert(powers == 1 && !muse_menu_is_open());
    open_menu(); s_sel = ITEM_CLOSE; key(true, 700000); assert(!muse_menu_is_open());
    open_menu(); s_sel = ITEM_USB; key(false, 700000); assert(!muse_menu_is_open() && !locked);
    open_menu(); s_sel = ITEM_USB; fail = true; key(true, 700000); assert(!locked && s_view == VIEW_LIST);
    fail = false; key(true, 700000); assert(locked && s_view == VIEW_USB);
    handle(MUSE_MENU_EXIT); handle(MUSE_MENU_LEFT); muse_menu_close(); assert(s_view == VIEW_USB);
    locked = false; handle(MUSE_MENU_LEFT); assert(s_view == VIEW_LIST);
    return 0;
}
'''
        cc = os.environ.get("CC") or shutil.which("cc") or shutil.which("cl")
        if not cc:
            self.skipTest("host C compiler needed")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "menu.c"
            src.write_text(code, encoding="utf-8")
            exe = Path(tmp) / "menu.exe"
            if Path(cc).stem.lower() == "cl":
                flags = ["/nologo", "/std:c11", "/utf-8", str(src), "/Fe:" + str(exe)]
            else:
                flags = ["-std=c11", str(src), "-o", str(exe)]
            subprocess.run([cc, *flags], cwd=tmp, check=True)
            subprocess.run([str(exe)], cwd=tmp, check=True)


if __name__ == "__main__":
    unittest.main()
