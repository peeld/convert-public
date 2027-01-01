"""The Info ops: media.meta (ffprobe) and fbx.meta (py_ufbx)."""
import importlib.util
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path

from faketool import make_tool
from convert.engine import registry as engine_registry
from convert.media import fbx
from tests.support import OpTestBase, load_shipped


FAKE_FFPROBE = r"""import json, sys
args = sys.argv[1:]
path = args[args.index("-i") + 1]
text = open(path).read()
if text.startswith("FAIL"):
    sys.stderr.write("moov atom not found\n"); sys.exit(1)
if text.startswith("SLOW"):
    import time; time.sleep(30)
video = {{"index": 0, "codec_type": "video", "codec_name": "h264", "width": 640, "height": 360,
          "avg_frame_rate": "25/1", "tags": {{"timecode": "10:00:00:00"}}}}
if "-count_packets" in args:
    video["nb_read_packets"] = "50"
print(json.dumps({{"format": {{"format_name": "mov", "duration": "2.0"}}, "streams": [video]}}))
"""


HAVE_UFBX = importlib.util.find_spec("ufbx") is not None


ASCII_FBX = """; FBX 7.3.0 project file
FBXHeaderExtension:  {
	FBXHeaderVersion: 1003
	FBXVersion: 7300
	Creator: "hand made test"
}
GlobalSettings:  {
	Version: 1000
	Properties70:  {
		P: "UpAxis", "int", "Integer", "",2
		P: "UpAxisSign", "int", "Integer", "",1
		P: "FrontAxis", "int", "Integer", "",1
		P: "FrontAxisSign", "int", "Integer", "",-1
		P: "CoordAxis", "int", "Integer", "",0
		P: "CoordAxisSign", "int", "Integer", "",1
		P: "UnitScaleFactor", "double", "Number", "",100
		P: "TimeMode", "enum", "", "",11
	}
}
Takes:  {
	Current: "Take 001"
	Take: "Take 001" {
		FileName: "Take_001.tak"
		LocalTime: 46186158000,92372316000
		ReferenceTime: 46186158000,92372316000
	}
}
"""



def fbx_meta_op():
    """The fbx.meta op's class, from its shipped file."""
    return load_shipped("py_ufbx/info.py").FbxMeta

class MediaMetaJobTests(OpTestBase):
    def setUp(self):
        super().setUp()
        fake = make_tool(self.root, "ffprobe", FAKE_FFPROBE.format())
        settings = self.appdata / "TestApp" / "settings.json"
        data = json.loads(settings.read_text())
        data["tools"]["ffprobe"] = str(fake)
        settings.write_text(json.dumps(data))
        engine_registry.registry.register(self._meta_conversion())

    @staticmethod
    def _meta_conversion():
        return load_shipped("ffprobe/info.py").MediaMeta()

    def make_meta(self, text="hello", name="a.mov"):
        src = self.root / name
        src.write_text(text)
        op = self.jobs.OpJob(name)
        op.setProperty("op", "media.meta")
        op.setProperty("input", str(src))
        op.setProperty("output", str(self.root / (name + ".meta")))
        return op, src, self.root / (name + ".meta")

    def test_output_is_input_name_plus_meta(self):
        self.assertEqual(self._meta_conversion().output_name("C:/clips/foo.mov"), "foo.mov.meta")

    def test_writes_json_beside_the_source(self):
        op, src, out = self.make_meta()
        self.run_op(op)
        self.assertEqual(op.state(), self.work.JobState.Finished)
        meta = json.loads(out.read_text(encoding="utf-8"))
        self.assertEqual(meta["video"][0]["resolution"], "640x360")
        self.assertEqual(meta["video"][0]["frame_count"], 50)          # second pass: packets
        self.assertEqual(meta["timecode"], "10:00:00:00")
        self.assertEqual(sorted(p.name for p in self.root.glob("a.*")), ["a.mov", "a.mov.meta"])

    def test_unreadable_file_fails_with_ffprobes_message_and_leaves_nothing(self):
        op, src, out = self.make_meta("FAIL")
        self.run_op(op)
        self.assertEqual(op.state(), self.work.JobState.Failed)
        self.assertIn("moov atom not found", op.error)
        self.assertFalse(out.exists())
        self.assertEqual(list(self.root.glob("*.converting*")), [])

    @unittest.skipIf(sys.platform == "win32", "the fake tool is a .cmd wrapper: terminate() stops cmd.exe, not its Python child, which keeps the pipe open")
    def test_cancel_stops_ffprobe(self):
        op, src, out = self.make_meta("SLOW")
        self.assertTrue(op.launch(self.work.Params(), {}))
        import time; time.sleep(1)
        op.requestCancel()
        self.assertTrue(op.settled.wait(10))
        self.assertEqual(op.state(), self.work.JobState.Cancelled)
        self.assertFalse(out.exists())


class FbxDefinitionTests(unittest.TestCase):
    def test_registered_and_named(self):
        FbxMeta = fbx_meta_op()
        c = FbxMeta()
        self.assertEqual(c.problems(), [])
        self.assertEqual(c.output_name("C:/a/foo.fbx"), "foo.fbx.meta")
        self.assertTrue(c.accepts("foo.FBX"))
        self.assertFalse(c.accepts("foo.obj"))

    def test_unavailable_message_when_ufbx_missing(self):
        FbxMeta = fbx_meta_op()
        real = fbx.importlib.util.find_spec
        fbx.importlib.util.find_spec = lambda name, *a: None if name == "ufbx" else real(name, *a)
        try:
            self.assertEqual(FbxMeta().unavailable(), fbx.BUILTIN_MESSAGE)
            with self.assertRaises(fbx.FbxError):
                fbx.load("x.fbx")
        finally:
            fbx.importlib.util.find_spec = real


@unittest.skipUnless(HAVE_UFBX, "ufbx is not installed")
class FbxJobTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self._env = dict(os.environ)
        os.environ["APPDATA"] = str(self.root / "appdata")
        (self.root / "appdata" / "TestApp").mkdir(parents=True)
        engine_registry.registry.clear()
        FbxMeta = fbx_meta_op()
        engine_registry.registry.register(FbxMeta())
        from convert.engine import jobs
        from PeelCore import work
        self.jobs, self.work = jobs, work

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        self.tmp.cleanup()

    def make(self, name="tiny.fbx", text=ASCII_FBX):
        src = self.root / name
        src.write_text(text, encoding="ascii")
        op = self.jobs.OpJob(name)
        op.setProperty("op", "fbx.meta")
        op.setProperty("input", str(src))
        op.setProperty("output", str(self.root / (name + ".meta")))
        return op, self.root / (name + ".meta")

    def run_op(self, op):
        self.assertEqual(op.state(), self.work.JobState.Ready, op.validationProblems())
        self.assertTrue(op.launch(self.work.Params(), {}))
        self.assertTrue(op.settled.wait(20))

    def test_writes_meta(self):
        op, out = self.make()
        self.run_op(op)
        self.assertEqual(op.state(), self.work.JobState.Finished)
        self.assertEqual(json.loads(out.read_text(encoding="utf-8"))["kind"], "fbx")

    def test_bad_file_fails_with_message(self):
        op, out = self.make(text="junk")
        self.run_op(op)
        self.assertEqual(op.state(), self.work.JobState.Failed)
        self.assertFalse(out.exists())


if __name__ == "__main__":
    unittest.main()
