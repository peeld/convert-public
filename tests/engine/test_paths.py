"""Output-path rules (engine/paths.py), for Windows paths on any machine."""
import ntpath
import posixpath
import unittest

from convert.engine import paths
from tests.support import mp4


class PathRuleTests(unittest.TestCase):
    """The table in the design plan, for Windows paths, whatever machine runs this."""
    pm = ntpath
    src = "C:\\v\\a.mov"

    def plan(self, conv, out_text, existing=("C:\\v",)):
        exists = lambda p: ntpath.normcase(ntpath.normpath(p)) in {ntpath.normcase(e) for e in existing}
        return paths.output_path(conv, self.src, out_text, pm=self.pm, exists=exists)

    def test_blank_is_the_source_folder(self):
        d, out = self.plan(mp4(), "")
        self.assertEqual(out, "C:\\v\\a.mp4")
        self.assertFalse(d.create)

    def test_blank_same_extension_is_rejected(self):
        c = mp4()
        c.output = {"extension": "mov"}
        _, out = self.plan(c, "")
        self.assertEqual(paths.check_output(self.src, out, self.pm, lambda p: False),
                         ["output would overwrite its input"])

    def test_case_is_ignored_on_windows(self):
        self.assertEqual(paths.check_output("C:\\v\\a.mov", "c:\\V\\A.MOV", self.pm, lambda p: False),
                         ["output would overwrite its input"])

    def test_name_is_a_subfolder_created_silently(self):
        d, out = self.plan(mp4(), "mp4")
        self.assertEqual(out, "C:\\v\\mp4\\a.mp4")
        self.assertTrue(d.create)
        self.assertFalse(d.ask)

    def test_trailing_separator_makes_it_a_path_and_asks(self):
        d, out = self.plan(mp4(), "mp4\\")
        self.assertEqual(d.path, "C:\\v\\mp4")
        self.assertTrue(d.ask)

    def test_full_path_asks_only_when_missing(self):
        d, _ = self.plan(mp4(), "C:\\v2")        # a bare name would be a subfolder; with a drive it is a path
        self.assertTrue(d.ask)
        d, _ = self.plan(mp4(), "C:\\v")
        self.assertFalse(d.create)
        self.assertFalse(d.ask)

    def test_same_folder_same_extension_via_full_path(self):
        c = mp4()
        c.output = {"extension": "mov"}
        _, out = self.plan(c, "C:\\v")
        self.assertEqual(paths.check_output(self.src, out, self.pm, lambda p: False),
                         ["output would overwrite its input"])
        _, out = self.plan(c, "C:\\v2")
        self.assertEqual(paths.check_output(self.src, out, self.pm, lambda p: False), [])

    def test_existing_output_is_invalid(self):
        self.assertEqual(paths.check_output(self.src, "C:\\v\\a.mp4", self.pm, lambda p: True), ["output exists"])

    def test_posix_paths_work_too(self):
        d, out = paths.output_path(mp4(), "/v/a.mov", "out", pm=posixpath, exists=lambda p: True)
        self.assertEqual(out, "/v/out/a.mp4")
        d, out = paths.output_path(mp4(), "/v/a.mov", "/x/y", pm=posixpath, exists=lambda p: False)
        self.assertEqual(out, "/x/y/a.mp4")
        self.assertTrue(d.ask)

    def test_temp_name_keeps_the_extension(self):
        self.assertEqual(paths.temp_name("C:\\v\\a.mp4", ntpath), "C:\\v\\a.converting.mp4")


if __name__ == "__main__":
    unittest.main()
