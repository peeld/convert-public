"""The Broadcast WAV time reference (media/wav.py)."""
import os
import struct
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from convert import OpError, registry
from convert.media import wav


NTSC = Fraction(30000, 1001)


def ops():
    """The registry with the shipped ops loaded, and the timecode ops' classes and helpers."""
    registry.load_all()
    video, audio = sys.modules["convert_shipped_ffmpeg_video"], sys.modules["convert_shipped_ffmpeg_audio"]
    return registry, video.BurnInTimecode, audio.ExportWav, wav.set_time_reference, video.start_at


def _bwf(path, sample_rate=48000):
    """A minimal RIFF WAVE with fmt, bext (zeroed) and an empty data chunk."""
    fmt = struct.pack("<HHIIHH", 1, 1, sample_rate, sample_rate * 3, 3, 24)
    bext = bytes(602)
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt
    body += b"bext" + struct.pack("<I", len(bext)) + bext + b"data" + struct.pack("<I", 0)
    Path(path).write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


class TimeReferenceTests(unittest.TestCase):
    def test_writes_samples_since_midnight(self):
        set_time_reference = ops()[3]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.wav")
            _bwf(path)
            self.assertEqual(set_time_reference(path, "01:00:00:00", Fraction(25)), (172800000, 48000))
            data = Path(path).read_bytes()
            at = data.index(b"bext") + 8 + 338
            self.assertEqual(struct.unpack("<Q", data[at:at + 8])[0], 172800000)
            # 29.97 DF: an hour of labels is 3600 s less 3.6 ms of real time
            ref, _ = set_time_reference(path, "01:00:00;00", NTSC)
            self.assertEqual(ref, int(Fraction(107892) / NTSC * 48000))

    def test_not_a_wav(self):
        set_time_reference = ops()[3]
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "a.wav")
            Path(path).write_bytes(b"nope" * 10)
            with self.assertRaises(OpError):
                set_time_reference(path, "01:00:00:00", Fraction(25))


if __name__ == "__main__":
    unittest.main()
