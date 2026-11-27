"""ffprobe's JSON to the .meta document (media/probe.py)."""
import unittest

from convert.media import probe


# ---- metadata (.meta) -------------------------------------------------------------------
RAW_MOV = {
    "format": {"format_name": "mov,mp4", "format_long_name": "QuickTime / MOV", "duration": "10.01",
               "size": "1000", "bit_rate": "800", "tags": {"encoder": "x"}},
    "streams": [
        {"index": 0, "codec_type": "video", "codec_name": "prores", "width": 1920, "height": 1080,
         "avg_frame_rate": "30000/1001", "nb_frames": "300", "duration": "10.01",
         "tags": {"timecode": "01:02:03;04"},
         "side_data_list": [{"side_data_type": "Display Matrix", "rotation": -90}]},
        {"index": 1, "codec_type": "audio", "codec_name": "pcm_s24le", "sample_rate": "48000", "channels": 2},
        {"index": 2, "codec_type": "data", "codec_tag_string": "tmcd", "tags": {"timecode": "01:02:03;04"}},
    ],
}


class MediaInfoTests(unittest.TestCase):
    def meta(self, raw=RAW_MOV, path="/x/foo.mov"):
        from convert.media import probe
        return probe.build_meta(raw, path)

    def test_video_fields(self):
        v = self.meta()["video"][0]
        self.assertEqual(v["resolution"], "1920x1080")
        self.assertEqual((v["width"], v["height"]), (1920, 1080))
        self.assertEqual(v["frame_count"], 300)
        self.assertEqual(v["frame_count_source"], "container")
        self.assertAlmostEqual(v["frame_rate"], 29.97003, places=5)
        self.assertEqual(v["frame_rate_text"], "30000/1001")
        self.assertEqual(v["rotation"], -90)
        self.assertEqual(v["timecode"], "01:02:03;04")

    def test_top_level_timecode_and_file(self):
        m = self.meta()
        self.assertEqual(m["schema"], 1)
        self.assertEqual(m["timecode"], "01:02:03;04")
        self.assertEqual(m["file"]["name"], "foo.mov")
        self.assertEqual(m["file"]["duration"], 10.01)
        self.assertEqual(m["audio"][0]["sample_rate"], 48000)

    def test_timecode_is_null_when_absent(self):
        raw = {"format": {}, "streams": [{"index": 0, "codec_type": "video", "codec_name": "h264",
                                          "width": 2, "height": 2, "r_frame_rate": "25/1"}]}
        m = self.meta(raw)
        self.assertIn("timecode", m)
        self.assertIsNone(m["timecode"])
        self.assertNotIn("timecode", m["video"][0])

    def test_frame_count_falls_back_to_packets_then_estimate(self):
        stream = {"index": 0, "codec_type": "video", "r_frame_rate": "25/1", "duration": "4.0"}
        v = self.meta({"format": {}, "streams": [dict(stream, nb_read_packets="99")]})["video"][0]
        self.assertEqual((v["frame_count"], v["frame_count_source"]), (99, "packets"))
        v = self.meta({"format": {}, "streams": [stream]})["video"][0]
        self.assertEqual((v["frame_count"], v["frame_count_source"]), (100, "estimated"))

    def test_junk_values_are_left_out(self):
        raw = {"format": {"duration": "N/A"}, "streams": [{"index": 0, "codec_type": "video",
               "avg_frame_rate": "0/0", "r_frame_rate": "0/0", "nb_frames": "N/A", "bit_rate": "N/A"}]}
        m = self.meta(raw)
        self.assertNotIn("duration", m["file"])
        for key in ("frame_rate", "frame_count", "bit_rate"):
            self.assertNotIn(key, m["video"][0])


if __name__ == "__main__":
    unittest.main()
