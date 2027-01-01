"""What several test modules share: a sample op, a fake ffmpeg, the base for job tests,
and loading one shipped op file."""
import importlib.util
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

from faketool import clear_tool_env, make_tool
from convert import Op
from convert.engine import folders, registry as engine_registry


def load_shipped(rel):
    """The module of one shipped op file (e.g. "ffprobe/info.py"), imported under the name
    the registry gives it, so its @register ops are in the registry."""
    name = "convert_shipped_" + rel[:-3].replace("/", "_")
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, folders.shipped_dir() / rel)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
    return sys.modules[name]


SRC = {"key": "src", "flag": "-i", "type": "text", "default": "{input}", "use": "fixed"}
DST = {"key": "dst", "flag": "", "type": "text", "default": "{output}", "use": "fixed"}
IO_ARGS = [dict(SRC, key="i", flag=""), dict(DST, key="o")]       # just "{input} {output}"


def mp4(*middle):
    """A command op: -i {input} <middle args> {output}."""
    c = Op()
    c.id, c.label, c.inputs, c.output = "t.mp4", "To MP4", ("mov", "mkv"), {"extension": "mp4"}
    c.group = "Video"
    c.args = [SRC, *middle, DST]
    return c


def spec_for(op, source="/v/a.mov", output="/o/a.mp4", settings=None, tool_path="", values=None):
    from convert.engine.run import job_spec
    return job_spec(op, source, output, tool_path, settings, values)


FAKE_FFMPEG = r'''import sys, time
args = sys.argv[1:]
out = args[-1]
mode = open(out.rsplit(".converting", 1)[0] + ".mode").read().strip() if False else "ok"
inp = args[args.index("-i") + 1]
text = open(inp).read()
sys.stderr.write("  Duration: 00:00:10.00, start: 0.000000\n")
sys.stderr.flush()
if text.startswith("FAIL"):
    sys.stderr.write("boom: bad input\n"); sys.exit(1)
if text.startswith("SLOW"):
    time.sleep(30)
for i in (2, 5, 10):
    print("out_time_us=%d" % (i * 1000000)); sys.stdout.flush()
open(out, "w").write("converted:" + text)
print("progress=end")
'''


class OpTestBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.appdata = self.root / "appdata"
        self.appdata.mkdir()
        self._env = dict(os.environ)
        clear_tool_env()
        os.environ["APPDATA"] = str(self.appdata)
        fake = make_tool(self.root, "ffmpeg", FAKE_FFMPEG)
        (self.appdata / "TestApp").mkdir()
        (self.appdata / "TestApp" / "settings.json").write_text(json.dumps({"tools": {"ffmpeg": str(fake)}}))
        engine_registry.registry.clear()
        engine_registry.registry.register(mp4())
        from convert.engine import jobs
        from PeelCore import work
        self.jobs, self.work = jobs, work

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        self.tmp.cleanup()

    def make(self, text="hello", name="a.mov", output=None):
        src = self.root / name
        src.write_text(text)
        op = self.jobs.OpJob(name)
        op.setProperty("op", "t.mp4")
        op.setProperty("input", str(src))
        out = output or str(self.root / "out" / (src.stem + ".mp4"))
        op.setProperty("output", out)
        return op, src, Path(out)

    def run_op(self, op, timeout=20):
        self.assertEqual(op.state(), self.work.JobState.Ready, op.validationProblems())
        self.assertTrue(op.launch(self.work.Params(), {}))
        self.assertTrue(op.settled.wait(timeout), "op did not settle")

