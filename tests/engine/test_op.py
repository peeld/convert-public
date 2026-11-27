"""The Op base class (engine/op.py): matching, names, problems, describe()."""
import json
import unittest

from convert import JobSpec, Op
from tests.support import mp4


class OpDefinitionTests(unittest.TestCase):
    def test_accepts_by_extension(self):
        c = mp4()
        self.assertTrue(c.accepts("X.MOV"))
        self.assertFalse(c.accepts("x.wav"))
        c.inputs = ()
        self.assertTrue(c.accepts("anything.xyz"))

    def test_build_command(self):
        self.assertEqual(mp4().build_command(JobSpec("in x.mov", "out.mp4")), ["-i", "in x.mov", "out.mp4"])

    def test_problems(self):
        c = Op()
        self.assertIn("no id", c.problems())
        c = mp4()
        c.command = ("-i", "{input}")
        self.assertEqual(c.problems(), ["command has no {output}"])

    def test_output_template(self):
        c = mp4()
        self.assertEqual(c.output_name("/a/take 1.mov"), "take 1.mp4")     # default {stem}.<output_ext>
        c.output = "{stem}.tc.mov"
        self.assertEqual(c.output_name("/a/take.mov"), "take.tc.mov")
        c.output = "{name}.meta"
        self.assertEqual(c.output_name("/a/take.mov"), "take.mov.meta")
        c.output = "{stem}_{ext}.mp4"
        self.assertEqual(c.output_name("take.MOV"), "take_MOV.mp4")
        self.assertEqual(c.problems(), [])

    def test_bad_output_and_version(self):
        for output, words in (("{stem}.{bogus}", "unknown"), ("sub/{stem}.x", "file name"),
                              ("same.mp4", "{stem} or {name}")):
            c = mp4()
            c.output = output
            self.assertTrue(any(words in p for p in c.problems()), (output, c.problems()))
        for version in (0, "2", 1.5, True):
            c = mp4()
            c.version = version
            self.assertIn("version must be a whole number, 1 or more", c.problems())

    def test_describe_is_plain_data(self):
        c = mp4()
        c.inputs = ("MOV", ".mkv")
        c.version = 3
        d = c.describe()
        self.assertEqual(d["inputs"], ["mkv", "mov"])
        self.assertEqual((d["output"], d["version"]), ("{stem}.mp4", 3))
        self.assertFalse(d["python_accepts"] or d["python_output"])
        json.dumps(d)                                    # nothing but JSON values

        class Picky(Op):
            def accepts(self, path):
                return True
        self.assertTrue(Picky().describe()["python_accepts"])


if __name__ == "__main__":
    unittest.main()
