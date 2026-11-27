"""Loading ops from JSON and Python files (engine/registry.py) and the user's folders."""
import json
import os
import tempfile
import textwrap
import unittest
from pathlib import Path

from convert import JobSpec
from convert.engine import registry as engine_registry
from convert.engine.folders import user_ops_dir
from convert.engine.registry import OpRegistry


class LoadingTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        (self.dir / name).write_text(textwrap.dedent(text), encoding="utf-8")

    def load(self):
        r = OpRegistry()
        r.load_dir(self.dir)
        return r

    def test_json_object_and_list(self):
        self.write("a.json", """{"id":"a","label":"A","group":"G","output_ext":"x","command":["{input}","{output}"]}""")
        self.write("b.json", """[{"id":"b","label":"B","group":"G","output_ext":"y","command":["{input}","{output}"]},
                                 {"id":"c","label":"C","group":"G","output_ext":"z","command":["{input}","{output}"]}]""")
        self.assertEqual([c.id for c in self.load().all()], ["a", "b", "c"])

    def test_folders_are_walked_and_same_named_files_do_not_collide(self):
        for folder, op_id in (("one", "one.x"), ("two/deep", "two.x")):
            (self.dir / folder).mkdir(parents=True)
            self.write(folder + "/info.py", """
                from convert import Op

                class Thing(Op):
                    label, group, output_ext, command = "T", "G", "t", ("{input}", "{output}")
                    marker = %r
            """ % folder)
            self.write(folder + "/info.json", '{"id": "%s", "label": "X", "class": "info.Thing"}' % op_id)
        (self.dir / "__pycache__").mkdir()
        self.write("__pycache__/skip.json", '{"id": "skipped"}')
        r = self.load()
        self.assertEqual(r.problems, [])
        self.assertEqual(r.get("one.x").marker, "one")               # each JSON finds the .py beside it
        self.assertEqual(r.get("two.x").marker, "two/deep")
        self.assertIsNone(r.get("skipped"))

    def test_one_definition_from_a_dict(self):
        r = OpRegistry()
        r.add_json({"id": "d", "label": "D", "group": "G", "output_ext": "x", "command": ["{input}", "{output}"]})
        r.add_json({"id": "e", "label": "E", "group": "G", "class": "nowhere.Thing"})
        self.assertEqual(r.all_ids(), ["d"])
        self.assertIn("cannot find class nowhere.Thing", r.problems[0])

    def test_bad_definitions_are_skipped_and_reported(self):
        self.write("bad.json", """[{"id":"x","label":"X","group":"G","output_ext":"x"},
                                   {"id":"y","label":"Y","group":"G","output_ext":"y","command":["{input}","{output}"],"bogus":1},
                                   {"id":"ok","label":"OK","group":"G","output_ext":"o","command":["{input}","{output}"]}]""")
        self.write("broken.json", "{not json")
        r = self.load()
        self.assertEqual([c.id for c in r.all()], ["ok"])
        self.assertEqual(len(r.problems), 3)

    def test_json_output_and_version(self):
        self.write("v.json", """[{"id":"v","label":"V","group":"G","output_ext":"mov","output":"{stem}.tc.mov",
                                  "version":2,"command":["{input}","{output}"]},
                                 {"id":"n","label":"N","group":"G","output_ext":"x","output":5,"command":["{input}","{output}"]}]""")
        r = self.load()
        v = r.get("v")
        self.assertEqual((v.version, v.output_name("a.mov")), (2, "a.tc.mov"))
        self.assertIsNone(r.get("n"))
        self.assertEqual(len(r.problems), 1)

    def test_python_file_registers_with_decorator(self):
        self.write("mine.py", """
            from convert import Op, register

            @register
            class Mine(Op):
                id = "mine"
                label = "Mine"
                group = "G"
                output_ext = "m"
                command = ("{input}", "{output}")
        """)
        r = OpRegistry()
        old = engine_registry.registry
        try:
            engine_registry.registry = r
            r.load_dir(self.dir)
        finally:
            engine_registry.registry = old
        self.assertIsNotNone(r.get("mine"))

    def test_a_missing_or_blank_group_is_rejected(self):
        self.write("g.json", """[{"id":"n","label":"N","output_ext":"x","command":["{input}","{output}"]},
                                 {"id":"b","label":"B","group":"  ","output_ext":"x","command":["{input}","{output}"]},
                                 {"id":"ok","label":"OK","group":"Audio","output_ext":"x","command":["{input}","{output}"]}]""")
        r = self.load()
        self.assertIsNone(r.get("n"))
        self.assertIsNone(r.get("b"))
        self.assertIsNotNone(r.get("ok"))
        self.assertEqual(len(r.problems), 2)
        self.assertTrue(all("no group" in line for line in r.problems))

    def test_json_names_a_class_in_a_py_file_beside_it(self):
        self.write("custom.py", """
            from convert import Op

            class Doubler(Op):
                def build_command(self, job):
                    return ["--twice", job.input, job.output]
        """)
        self.write("c.json", """{"id":"d","label":"D","group":"G","output_ext":"d","inputs":["wav"],"class":"custom.Doubler"}""")
        c = self.load().get("d")
        self.assertIsNotNone(c)
        self.assertEqual(c.build_command(JobSpec("i", "o")), ["--twice", "i", "o"])

    def test_later_folder_replaces_same_id(self):
        self.write("a.json", """{"id":"a","label":"First","group":"G","output_ext":"x","command":["{input}","{output}"]}""")
        other = Path(tempfile.mkdtemp())
        (other / "a.json").write_text("""{"id":"a","label":"Second","group":"G","output_ext":"x","command":["{input}","{output}"]}""")
        r = OpRegistry()
        r.load_dir(self.dir)
        r.load_dir(other)
        self.assertEqual(r.get("a").label, "Second")


class UserPythonTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.old_appdata = os.environ.get("APPDATA")
        os.environ["APPDATA"] = self.tmp.name
        self.root = Path(self.tmp.name) / "TestApp"

    def tearDown(self):
        if self.old_appdata is None:
            os.environ.pop("APPDATA", None)
        else:
            os.environ["APPDATA"] = self.old_appdata
        self.tmp.cleanup()

    def test_user_ops_live_inside_userpython(self):
        from convert.engine.folders import user_ops_dir, user_python_dir
        self.assertEqual(user_python_dir(), self.root / "userPython")
        self.assertEqual(user_ops_dir(), self.root / "userPython" / "ops")

    def test_a_user_op_overrides_a_shipped_one_and_is_marked(self):
        from convert.engine.folders import shipped_dir
        shipped_id = OpRegistry()
        shipped_id.load_dir(shipped_dir())
        some = shipped_id.all()[0].id
        user = Path(self.tmp.name) / "u"
        user.mkdir()
        (user / "x.json").write_text(json.dumps({"id": some, "label": "Mine", "group": "G", "output_ext": "x",
                                                 "command": ["{input}", "{output}"]}))
        (user / "y.json").write_text(json.dumps({"id": "brand.new", "label": "New", "group": "G", "output_ext": "x",
                                                 "command": ["{input}", "{output}"]}))
        r = OpRegistry()
        r.load_all([user])
        self.assertEqual(r.get(some).label, "Mine")
        self.assertEqual(r.overrides, {some})
        r.load_all([])
        self.assertEqual(r.overrides, set())


if __name__ == "__main__":
    unittest.main()
