"""Args (engine/args.py): checks, rendering, format fields, values, the store, the fingerprint."""
import json
import tempfile
import unittest
from pathlib import Path

from convert.engine import args as arglib
from tests.support import mp4, spec_for


def problems(*middle, output=None):
    op = mp4(*middle)
    if output is not None:
        op.output = output
    return op.problems()


class ArgCheckTests(unittest.TestCase):
    def assertProblem(self, words, *middle, **kw):
        found = problems(*middle, **kw)
        self.assertTrue(any(words in p for p in found), (words, found))

    def test_a_good_definition(self):
        self.assertEqual(problems(
            {"key": "autorotate", "type": "bool", "default": True},
            {"key": "crf", "type": "int", "default": 23, "min": 0, "max": 51, "use": "always"},
            {"key": "q", "type": "float", "default": 0.5},
            {"key": "preset", "type": "choice", "choices": ["fast", "slow"], "default": "slow"},
            {"key": "an", "type": "arg", "use": "off"},
            {"key": "title", "flag": "-metadata", "type": "text", "default": "title={input.stem} ({preset})"},
        ), [])

    def test_keys(self):
        self.assertProblem("identifier", {"key": "a-b", "type": "arg"})
        self.assertProblem("Python keyword", {"key": "class", "type": "arg"})
        self.assertProblem("reserved", {"key": "values", "type": "arg"})
        self.assertProblem("used twice", {"key": "src", "type": "arg"})

    def test_fields_per_type(self):
        self.assertProblem("type must be", {"key": "x", "type": "string"})
        self.assertProblem("use must be", {"key": "x", "type": "arg", "use": "maybe"})
        self.assertProblem("unknown field", {"key": "x", "type": "arg", "optional": True})
        self.assertProblem("needs a default", {"key": "x", "type": "int"})
        self.assertProblem("no default", {"key": "x", "type": "arg", "default": 1})
        self.assertProblem("between", {"key": "x", "type": "int", "default": 99, "max": 51})
        self.assertProblem("whole number", {"key": "x", "type": "int", "default": "high"})
        self.assertProblem("one of", {"key": "x", "type": "choice", "choices": ["a"], "default": "b"})
        self.assertProblem("choices must be", {"key": "x", "type": "choice", "default": "a"})
        self.assertProblem("only for type bool", {"key": "x", "type": "text", "true": "y"})
        self.assertProblem("must differ", {"key": "x", "type": "bool", "default": True, "true": "1", "false": "1"})
        self.assertProblem("would put nothing", {"key": "x", "type": "arg", "flag": ""})

    def test_format_strings(self):
        self.assertProblem("unknown object", {"key": "x", "type": "text", "default": "{nope}"})
        self.assertProblem("no field", {"key": "x", "type": "text", "default": "{input.size}"})
        self.assertProblem("needs a field", {"key": "x", "type": "text", "default": "{values}"})
        self.assertProblem("uses itself", {"key": "x", "type": "text", "default": "{x}"})
        self.assertProblem("loop", {"key": "a", "type": "text", "default": "{b}"},
                           {"key": "b", "type": "text", "default": "{a.value}"})
        self.assertProblem("uses {t}, which uses the output", {"key": "t", "type": "text", "default": "{output.stem}"},
                           output={"name": "{input.stem}{t}", "extension": "x"})


class RenderTests(unittest.TestCase):
    def test_rendering_by_type_and_use(self):
        op = mp4({"key": "autorotate", "type": "bool", "default": True, "true": "yes", "false": "no"},
                 {"key": "crf", "type": "int", "default": 23, "use": "always"},
                 {"key": "q", "type": "float", "default": 2.0},
                 {"key": "an", "type": "arg", "use": "off"},
                 {"key": "vn", "type": "arg"},
                 {"key": "empty", "flag": "-e", "type": "text"},
                 {"key": "bare", "flag": "", "type": "text", "default": "x"})
        self.assertEqual(spec_for(op).arg_list,
                         ["-i", "/v/a.mov", "-autorotate", "yes", "-crf", "23", "-q", "2", "-vn", "-e", "", "x",
                          "/o/a.converting.mp4"])
        settings = {"autorotate": {"value": False}, "an": {"on": True}, "vn": {"on": False},
                    "crf": {"on": False, "value": 30}, "q": {"value": "2.5"}}
        spec = spec_for(op, settings=settings)
        self.assertEqual(spec.arg_list,
                         ["-i", "/v/a.mov", "-autorotate", "no", "-crf", "30", "-q", "2.5", "-an", "-e", "", "x",
                          "/o/a.converting.mp4"])           # "always" cannot be switched off
        self.assertEqual({k: spec.args[k] for k in ("autorotate", "crf", "q", "an")},
                         {"autorotate": False, "crf": 30, "q": 2.5, "an": True})
        self.assertNotIn("vn", spec.args)

    def test_format_fields_and_order(self):
        op = mp4({"key": "title", "flag": "-metadata", "type": "text",
                  "default": "title={input.stem} {vcodec} {vcodec.flag} {op.label} {{x}} {values.tc_start}"},
                 {"key": "vcodec", "flag": "-c:v", "type": "text", "default": "libx264"},
                 {"key": "off", "type": "text", "default": "z", "use": "off"},
                 {"key": "uses_off", "type": "text", "default": "[{off}]"})
        spec = spec_for(op, "/v/My Clip.mov", "/o/My Clip.mp4", values={"tc_start": "01:00:00:00"})
        self.assertEqual(spec.args["title"], "title=My Clip libx264 -c:v To MP4 {x} ")   # t.mp4 declares no values
        self.assertEqual(spec.args["uses_off"], "[]")                                    # an arg that is off is ""
        self.assertEqual(spec.fields["output"]["fullpath"], "/o/My Clip.converting.mp4")
        self.assertEqual(spec.fields["output"]["basename"], "My Clip.mp4")
        op.values = ("tc_start",)
        self.assertTrue(spec_for(op, values={"tc_start": "01:00:00:00"}).args["title"].endswith(" 01:00:00:00"))

    def test_user_text_is_checked_too(self):
        from convert import OpError
        op = mp4({"key": "title", "type": "text", "default": ""})
        for bad in ("{input.__class__}", "{input!r}", "{nope.x}", "{title}", "{input.stem:>9}"):
            with self.assertRaises(OpError, msg=bad):
                spec_for(op, settings={"title": {"value": bad}})

    def test_output_name_uses_args(self):
        op = mp4({"key": "crf", "type": "int", "default": 23})
        op.output = {"name": "{input.stem}_crf{crf.value}", "extension": "mp4"}
        self.assertEqual(op.problems(), [])
        self.assertEqual(op.output_name("/v/a.mov"), "a_crf23.mp4")
        self.assertEqual(op.output_name("/v/a.mov", arglib.resolve(op, {"crf": {"value": 18}})), "a_crf18.mp4")
        op = mp4({"key": "tag", "type": "text", "default": "x"})
        op.output = {"name": "{input.stem}{tag}", "extension": "mp4"}
        with self.assertRaises(arglib.ArgError):
            op.output_name("/v/a.mov", arglib.resolve(op, {"tag": {"value": "/{input.dir}"}}))


class ValueTests(unittest.TestCase):
    def setUp(self):
        self.op = mp4({"key": "crf", "type": "int", "default": 23, "min": 0, "max": 51},
                      {"key": "an", "type": "arg", "use": "off"},
                      {"key": "codec", "type": "choice", "choices": ["a", "b"], "default": "a", "use": "always"})

    def test_resolve(self):
        got = arglib.resolve(self.op, {"crf": {"value": 99}, "an": {"on": True}, "codec": {"on": False, "value": "b"},
                                       "src": {"value": "/etc/passwd"}, "gone": {"value": 1}})
        self.assertEqual(got["crf"], {"on": True, "value": 23})           # out of range: the default
        self.assertEqual(got["an"], {"on": True, "value": True})
        self.assertEqual(got["codec"], {"on": True, "value": "b"})        # always on
        self.assertEqual(got["src"]["value"], "{input}")                  # fixed: never from outside
        with self.assertRaises(arglib.ArgError):
            arglib.resolve(self.op, {"crf": {"value": 99}}, strict=True)
        with self.assertRaises(arglib.ArgError):
            arglib.resolve(self.op, {"gone": {"value": 1}}, strict=True)

    def test_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "op_args.json"
            self.assertEqual(arglib.load(self.op, path), arglib.resolve(self.op))
            arglib.save(self.op, {"crf": {"on": False, "value": 20}, "codec": {"value": "a"}}, path)
            self.assertEqual(json.loads(path.read_text()), {"t.mp4": {"crf": {"on": False, "value": 20}}})
            self.assertEqual(arglib.load(self.op, path)["crf"], {"on": False, "value": 20})
            arglib.save(self.op, arglib.resolve(self.op), path)           # back to the defaults: nothing stored
            self.assertEqual(json.loads(path.read_text()), {})

    def test_job_form_round_trips(self):
        settings = arglib.resolve(self.op, {"crf": {"value": 18}})
        form = arglib.job_form(self.op, settings)
        self.assertNotIn("src", form)
        self.assertEqual(arglib.resolve(self.op, json.loads(json.dumps(form)), strict=True), settings)

    def test_fingerprint(self):
        base = arglib.fingerprint(self.op)
        self.assertEqual(base, arglib.fingerprint(self.op, arglib.resolve(self.op)))
        self.assertNotEqual(base, arglib.fingerprint(self.op, {"crf": {"value": 18}}))
        other = mp4({"key": "crf", "type": "int", "default": 22, "min": 0, "max": 51},
                    {"key": "an", "type": "arg", "use": "off"},
                    {"key": "codec", "type": "choice", "choices": ["a", "b"], "default": "a", "use": "always"})
        self.assertNotEqual(base, arglib.fingerprint(other))                # a changed default
        self.op.version = 2
        self.assertNotEqual(base, arglib.fingerprint(self.op))


if __name__ == "__main__":
    unittest.main()
