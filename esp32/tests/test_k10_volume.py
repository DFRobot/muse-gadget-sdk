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


"""Host check: exercise real K10 speaker writes without a codec or credentials."""
import os
from pathlib import Path
import shlex
import subprocess
import tempfile
import unittest

MUSE = Path(__file__).resolve().parents[1] / "components/muse"


class K10Volume(unittest.TestCase):
    def test_speaker(self):
        audio = (MUSE / "muse_audio.c").read_text(encoding="utf-8")
        voice = (MUSE / "muse_voice.c").read_text(encoding="utf-8")
        self.assertNotIn("reply_gain", voice)
        self.assertIn("muse_audio_k10_write_reference(n ? out : silence", voice)
        self.assertIn("muse_audio_write(pcm, update.frames)", voice)
        self.assertIn("muse_audio_write(buf, n)", voice)
        for sound in ("muse_audio_chirp", "muse_audio_notify"):
            self.assertIn("muse_audio_write(buf, N)", audio.split("void " + sound + "(")[1].split("\n}")[0])
        with tempfile.TemporaryDirectory() as scratch:
            tmp = Path(scratch)
            # Use the actual volume setter and DMA-piece loop, as in test_motion.py.
            setter = audio[audio.index("static void apply_volume("):].split("\n}", 1)[0] + "\n}\n"
            write = audio[audio.index("esp_err_t muse_audio_write_chained("):audio.index("float muse_audio_dbfs(")]
            (tmp / "speaker.inc").write_text(setter + write, encoding="utf-8")
            source = Path(__file__).with_name("test_k10_volume.c").resolve()
            if os.name == "nt":
                cmd = ["cl", "/nologo", "/std:c11", "/W4", "/WX", "/I" + str(tmp), "/I" + str(MUSE),
                       str(source), "/Fe:test.exe"]
            else:
                cmd = [*shlex.split(os.environ.get("CC", "cc")), "-std=c11", "-Wall", "-Wextra", "-Werror",
                       "-I", str(tmp), "-I", str(MUSE), str(source), "-lm", "-o", "test.exe"]
            subprocess.run(cmd, cwd=tmp, check=True)
            subprocess.run([str(tmp / "test.exe")], cwd=tmp, check=True)


if __name__ == "__main__":
    unittest.main()
