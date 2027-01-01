"""Runs the real ffmpeg, when the environment names one (PEEL_TOOL_FFMPEG, which a dev run
sets from the machine profile).  Skipped otherwise: the other tests use fakes."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import tests  # noqa: F401  (sys.path)
from convert import Op, OpError
from convert.engine.run import job_spec, run_job

FFMPEG = os.environ.get("PEEL_TOOL_FFMPEG", "")


class Pcm(Op):
    id = "audio.pcm-wav"
    label = "Audio to WAV (PCM)"
    group = "Audio"
    tool = "ffmpeg"
    inputs = ("wav",)
    output = {"extension": "wav"}
    args = [{"key": "src", "flag": "-i", "type": "text", "default": "{input}", "use": "fixed"},
            {"key": "acodec", "flag": "-c:a", "type": "text", "default": "pcm_s16le", "use": "fixed"},
            {"key": "dst", "flag": "", "type": "text", "default": "{output}", "use": "fixed"}]


def run_pcm(src, out):
    return run_job(Pcm(), job_spec(Pcm(), src, out, FFMPEG))


@unittest.skipUnless(FFMPEG and os.path.isfile(FFMPEG),
                     "PEEL_TOOL_FFMPEG is not set to a real ffmpeg (a dev run sets it)")
class RealFfmpegTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_converts_a_generated_tone(self):
        src = self.root / "tone.wav"
        subprocess.run([FFMPEG, "-hide_banner", "-nostdin", "-y", "-f", "lavfi",
                        "-i", "sine=frequency=440:duration=1", "-c:a", "pcm_s16le", str(src)],
                       check=True, capture_output=True)
        out = self.root / "out.wav"
        run_pcm(str(src), str(out))
        self.assertEqual(out.read_bytes()[:4], b"RIFF")
        self.assertGreater(out.stat().st_size, 1000)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["out.wav", "tone.wav"])

    def test_bad_input_fails_and_leaves_nothing_behind(self):
        src = self.root / "bad.wav"
        src.write_text("this is not audio")
        out = self.root / "out.wav"
        with self.assertRaises(OpError):
            run_pcm(str(src), str(out))
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["bad.wav"])


if __name__ == "__main__":
    unittest.main()
