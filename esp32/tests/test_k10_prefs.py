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

"""Compile actual settings initialization and volume code with fake NVS."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

MUSE = Path(__file__).resolve().parents[1] / "components/muse"


class K10Prefs(unittest.TestCase):
    def test_prefs(self):
        src = (MUSE / "muse_settings.c").read_text(encoding="utf-8")

        def section(start, end):
            i = src.index(start)
            return src[i:src.index(end, i)]

        prefs = (section("static const char *TAG", "static void save_str")
                 + section("static void notify", "void muse_settings_set_listener")
                 + section("int muse_settings_volume(void)", "int muse_settings_mic_gain(void)")
                 + section("bool muse_settings_wifi_on(void)", "bool muse_settings_ble_on(void)")
                 + "#if CONFIG_MUSE_BOARD_DFROBOT_UNIHIKER_K10 && CONFIG_MUSE_REALTIME_VOICE\n"
                 + section("bool muse_settings_call_aec(void)", "void muse_settings_set_call_aec")
                 + "#endif\n"
                 + section("static bool s_vol_ram", "void muse_settings_set_mic_gain"))
        with tempfile.TemporaryDirectory() as scratch:
            tmp = Path(scratch)
            (tmp / "prefs.inc").write_text(prefs, encoding="utf-8")
            (tmp / "esp_err.h").write_text("typedef int esp_err_t;\n")
            source = Path(__file__).with_suffix(".c").resolve()
            for board, realtime in ((1, 1), (1, 0), (0, 1)):
                with self.subTest(k10=board, realtime=realtime):
                    (tmp / "sdkconfig.h").write_text(
                        "#define CONFIG_MUSE_DEFAULT_VOLUME 20\n"
                        f"#define CONFIG_MUSE_BOARD_DFROBOT_UNIHIKER_K10 {board}\n"
                        f"#define CONFIG_MUSE_REALTIME_VOICE {realtime}\n")
                    if os.name == "nt":
                        cmd = ["cl", "/nologo", "/std:c11", "/utf-8", "/W4", "/WX", "/I" + str(tmp),
                               "/I" + str(MUSE), str(source), "/Fe:test.exe"]
                    else:
                        cmd = [*shlex.split(os.environ.get("CC", "cc")), "-std=c11", "-Wall", "-Wextra",
                               "-Werror", "-I", str(tmp), "-I", str(MUSE), str(source), "-o", "test.exe"]
                    subprocess.run(cmd, cwd=tmp, check=True)
                    subprocess.run([str(tmp / "test.exe")], cwd=tmp, check=True)


if __name__ == "__main__":
    unittest.main()
