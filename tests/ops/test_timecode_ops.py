"""Burn In Timecode and Export WAV without ffmpeg: definitions, values, the start timecode."""
import os
import sys
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from convert import Op, registry
from convert.engine.run import job_spec, run_job
from convert.media import wav


def ops():
    """The registry with the shipped ops loaded, and the timecode ops' classes and helpers."""
    registry.load_all()
    video, audio = sys.modules["convert_shipped_ffmpeg_video"], sys.modules["convert_shipped_ffmpeg_audio"]
    return registry, video.BurnInTimecode, audio.ExportWav, wav.set_time_reference, video.start_at


class StartAtTests(unittest.TestCase):
    def test_same_rate_converted_rate_and_none(self):
        start_at = ops()[4]
        self.assertEqual(start_at("01:00:00:00", Fraction(25), Fraction(25)), ("01:00:00:00", []))
        self.assertEqual(start_at("01:00:00:00", None, Fraction(25)), ("01:00:00:00", []))
        tc, warnings = start_at("01:00:00:00", Fraction(25), Fraction(50))
        self.assertEqual(tc, "01:00:00:00")             # the same instant at 50 fps
        self.assertTrue(warnings)
        self.assertEqual(start_at("", None, Fraction(25))[0], "00:00:00:00")


class DefinitionTests(unittest.TestCase):
    def test_registered_and_described_as_data(self):
        registry = ops()[0]
        self.assertEqual(registry.problems, [])
        burn, wav = registry.get("video.burn-in-timecode"), registry.get("audio.export-bwf")
        self.assertEqual(burn.output_name("/x/a.MOV"), "a.tc.mov")
        self.assertEqual(wav.output_name("/x/a.mp4"), "a.wav")
        d = {e["id"]: e for e in registry.describe()}
        self.assertEqual(d["video.burn-in-timecode"]["values"], ["tc_start", "tc_rate", "video_rate"])
        self.assertEqual(d["audio.export-bwf"]["values"], ["tc_start", "tc_rate"])
        self.assertEqual(d["video.to-mp4"]["values"], [])
        self.assertEqual([a["key"] for a in d["video.burn-in-timecode"]["args"]], ["bitrate"])

    def test_unknown_value_is_a_problem(self):
        c = Op()
        c.values = ("tc_start", "colour")
        self.assertIn("unknown values: colour", c.problems())

    def test_run_conversion_passes_declared_values_and_returns_details(self):
        seen = {}

        class Echo(Op):
            id, label, group, kind = "echo", "Echo", "G", "python"
            output = {"extension": "txt"}
            values = ("tc_start",)

            def run(self, job, cancel, on_process=None, **args):
                seen.update(job.values)
                Path(job.output).write_text("x")
                job.details["used"] = job.values.get("tc_start")

        with tempfile.TemporaryDirectory() as tmp:
            src = os.path.join(tmp, "a.mov")
            Path(src).write_text("v")
            spec = job_spec(Echo(), src, os.path.join(tmp, "a.txt"), "tool",
                            values={"tc_start": "01:00:00:00", "video_rate": "25", "tc_rate": ""})
            run_job(Echo(), spec)
        self.assertEqual(seen, {"tc_start": "01:00:00:00"})    # only what it declares, nothing empty
        self.assertEqual(spec.details, {"used": "01:00:00:00"})


if __name__ == "__main__":
    unittest.main()
