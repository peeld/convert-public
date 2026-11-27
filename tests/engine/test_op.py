"""The Op base class (engine/op.py): matching, names, problems, describe()."""
import json
import unittest

from convert import Op
from tests.support import mp4, spec_for


class OpDefinitionTests(unittest.TestCase):
    def test_accepts_by_extension(self):
        c = mp4()
        self.assertTrue(c.accepts("X.MOV"))
        self.assertFalse(c.accepts("x.wav"))
        c.inputs = ()
        self.assertTrue(c.accepts("anything.xyz"))

    def test_build_command_is_the_rendered_args(self):
        c = mp4()
        spec = spec_for(c, "/v/in x.mov", "/o/out.mp4")
        self.assertEqual(c.build_command(spec, **spec.args), ["-i", "/v/in x.mov", "/o/out.converting.mp4"])

    def test_problems(self):
        self.assertIn("no id", Op().problems())
        c = mp4()
        c.args = []
        self.assertEqual(c.problems(), ["no args: a command op's args are its command line"])
        c = mp4()
        c.schema = 2
        self.assertIn("schema must be 1", c.problems())
        c = mp4()
        c.output = {"name": "{input.stem}"}
        self.assertIn("no output.extension", c.problems())
        c.output = {"extension": ".mp4"}
        self.assertTrue(any("without the dot" in p for p in c.problems()))
        c.output = {"extension": "mp4", "ext": "x"}
        self.assertTrue(any("unknown field" in p for p in c.problems()))

    def test_output_name(self):
        c = mp4()
        self.assertEqual(c.output_name("/a/take 1.mov"), "take 1.mp4")     # default {input.stem}
        c.output = {"name": "{input.stem}.tc", "extension": "mov"}
        self.assertEqual(c.output_name("/a/take.mov"), "take.tc.mov")
        c.output = {"name": "{input.basename}", "extension": "meta"}
        self.assertEqual(c.output_name("/a/take.mov"), "take.mov.meta")
        c.output = {"name": "{input.stem}_{input.extension}_{op.id}", "extension": "mp4"}
        self.assertEqual(c.output_name("take.MOV"), "take_MOV_t.mp4.mp4")
        self.assertEqual(c.problems(), [])

    def test_bad_output_and_version(self):
        for name, words in (("{input.bogus}", "no field"), ("{nothing.x}", "unknown object"),
                            ("sub/{input.stem}", "file name"), ("same", "does not use the input"),
                            ("{output.stem}", "uses the output"), ("{input.dir}", "folder"),
                            ("{input}", "folder"), ("{input.stem!r}", "conversions"),
                            ("{input.stem[0]}", "indexing"), ("{a.b.c}", "{object}")):
            c = mp4()
            c.output = {"name": name, "extension": "x"}
            self.assertTrue(any(words in p for p in c.problems()), (name, c.problems()))
        for version in (0, "2", 1.5, True):
            c = mp4()
            c.version = version
            self.assertIn("version must be a whole number, 1 or more", c.problems())

    def test_entry_points_take_kwargs(self):
        class Old(Op):
            id, label, group, kind, output = "t.old", "Old", "G", "python", {"extension": "x"}

            def run(self, spec, cancel, on_process=None):
                pass
        self.assertIn("run() must take **args", Old().problems())

        class Built(Op):
            id, label, group, output = "t.b", "B", "G", {"extension": "x"}

            def build_command(self, spec):
                return []
        self.assertIn("build_command() must take **args", Built().problems())

    def test_describe_is_plain_data(self):
        c = mp4({"key": "crf", "type": "int", "default": 23})
        c.inputs = ("MOV", ".mkv")
        c.version = 3
        d = c.describe()
        self.assertEqual(d["inputs"], ["mkv", "mov"])
        self.assertEqual((d["output"], d["version"]), ({"name": "{input.stem}", "extension": "mp4"}, 3))
        self.assertEqual(d["args"][1], {"key": "crf", "type": "int", "default": 23, "flag": "-crf", "use": "on"})
        self.assertFalse(d["python_accepts"] or d["python_output"])
        json.dumps(d)                                    # nothing but JSON values

        class Picky(Op):
            def accepts(self, path):
                return True
        self.assertTrue(Picky().describe()["python_accepts"])


if __name__ == "__main__":
    unittest.main()
