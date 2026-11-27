"""Runs the real ffmpeg, when the environment names one (PEEL_TOOL_FFMPEG, which a dev run
sets from the machine profile).  Skipped otherwise: the other tests use fakes."""
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from convert.conversion import Conversion, ConversionError   # noqa: E402
from convert.run import run_conversion                       # noqa: E402

FFMPEG = os.environ.get("PEEL_TOOL_FFMPEG", "")


class Pcm(Conversion):
    id = "audio.pcm-wav"
    label = "Audio to WAV (PCM)"
    group = "Audio"
    tool = "ffmpeg"
    inputs = ("wav",)
    output_ext = "wav"
    command = ("-i", "{input}", "-c:a", "pcm_s16le", "{output}")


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
        run_conversion(Pcm(), str(src), str(out), FFMPEG)
        self.assertEqual(out.read_bytes()[:4], b"RIFF")
        self.assertGreater(out.stat().st_size, 1000)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["out.wav", "tone.wav"])

    def test_bad_input_fails_and_leaves_nothing_behind(self):
        src = self.root / "bad.wav"
        src.write_text("this is not audio")
        out = self.root / "out.wav"
        with self.assertRaises(ConversionError):
            run_conversion(Pcm(), str(src), str(out), FFMPEG)
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ["bad.wav"])


if __name__ == "__main__":
    unittest.main()
