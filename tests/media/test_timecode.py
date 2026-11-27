"""SMPTE timecode text and frames (media/timecode.py)."""
import unittest
from fractions import Fraction

from convert.media import timecode


NTSC = Fraction(30000, 1001)


class TimecodeTests(unittest.TestCase):
    def test_rates(self):
        self.assertEqual(timecode.parse_rate("30000/1001"), NTSC)
        self.assertEqual(timecode.parse_rate("25"), 25)
        for bad in ("", None, "x", "0", "-1", "1/0"):
            self.assertIsNone(timecode.parse_rate(bad), bad)
        self.assertEqual(timecode.rate_text(NTSC), "30000/1001")
        self.assertEqual(timecode.nominal(NTSC), 30)

    def test_non_drop(self):
        self.assertEqual(timecode.tc_frames("01:00:00:00", 25), 90000)
        self.assertEqual(timecode.frames_tc(90001, 25), "01:00:00:01")
        self.assertFalse(timecode.is_drop("01:00:00:00"))

    def test_drop_frame_known_values(self):
        # 29.97 DF: frames 0 and 1 of each minute are skipped, except every tenth minute.
        self.assertEqual(timecode.tc_frames("00:00:59;29", NTSC), 1799)
        self.assertEqual(timecode.tc_frames("00:01:00;02", NTSC), 1800)
        self.assertEqual(timecode.tc_frames("00:10:00;00", NTSC), 17982)
        self.assertEqual(timecode.tc_frames("01:00:00;00", NTSC), 107892)
        self.assertEqual(timecode.frames_tc(1800, NTSC, drop=True), "00:01:00;02")
        self.assertEqual(timecode.frames_tc(17982, NTSC, drop=True), "00:10:00;00")
        self.assertTrue(timecode.is_drop("01:00:00;00"))

    def test_drop_frame_round_trip(self):
        for rate in (NTSC, Fraction(60000, 1001)):
            for n in list(range(0, 4000)) + [107891, 107892, 863999, 1000000]:
                text = timecode.frames_tc(n, rate, drop=True)
                self.assertEqual(timecode.tc_frames(text, rate), n, (rate, n, text))

    def test_an_hour_of_drop_frame_is_an_hour_of_real_time(self):
        self.assertAlmostEqual(float(timecode.seconds("01:00:00;00", NTSC)), 3600, delta=0.004)

    def test_bad_timecode(self):
        with self.assertRaises(ValueError):
            timecode.tc_frames("1:00:00", 25)


if __name__ == "__main__":
    unittest.main()
