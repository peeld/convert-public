"""run_job (engine/run.py): one op on one file with no job around it."""
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from faketool import make_tool
from convert import Op, OpError
from convert.engine.run import Cancelled, job_spec, run_job
from tests.support import FAKE_FFMPEG, mp4


class RunTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.tool = make_tool(self.root, "ffmpeg", FAKE_FFMPEG)
        self.logs, self.fractions, self.statuses = [], [], []

    def tearDown(self):
        self.tmp.cleanup()

    def run_it(self, text="hello", op=None, settings=None, **kw):
        src = self.root / "a.mov"
        src.write_text(text)
        out = self.root / "out" / "a.mp4"
        op = op or mp4()
        spec = job_spec(op, str(src), str(out), str(self.tool), settings)
        result = run_job(op, spec, log=lambda s, t: self.logs.append((s, t)), progress=self.fractions.append,
                         status=self.statuses.append, **kw)
        return result, out

    def test_writes_the_output_and_reports(self):
        result, out = self.run_it()
        self.assertEqual(result, str(out))
        self.assertEqual(out.read_text(), "converted:hello")
        self.assertEqual(list(out.parent.iterdir()), [out])        # no temp file left
        self.assertEqual(self.fractions, [0.2, 0.5, 1.0])
        self.assertIn("Running: 50%", self.statuses)
        self.assertEqual(self.statuses[-1], "Done")
        self.assertIn(("stderr", "  Duration: 00:00:10.00, start: 0.000000"), self.logs)
        self.assertIn(("stdout", "progress 100%"), self.logs)

    def test_failure_raises_and_writes_nothing(self):
        with self.assertRaises(OpError) as caught:
            self.run_it("FAIL")
        self.assertIn("boom", str(caught.exception))
        self.assertFalse(list((self.root / "out").iterdir()))

    def test_existing_output_is_not_replaced(self):
        out = self.root / "out" / "a.mp4"
        out.parent.mkdir()
        out.write_text("keep")
        with self.assertRaises(OpError):
            self.run_it()
        self.assertEqual(out.read_text(), "keep")
        self.assertEqual(list(out.parent.iterdir()), [out])

    @unittest.skipIf(sys.platform == "win32", "the fake tool is a .cmd wrapper: terminate() stops cmd.exe, not its Python child, which keeps the pipe open")
    def test_cancel_terminates_the_tool(self):
        cancel = threading.Event()
        procs = []

        def cancel_soon():
            while not procs:
                time.sleep(0.05)
            time.sleep(0.3)
            cancel.set()
            procs[0].terminate()

        threading.Thread(target=cancel_soon, daemon=True).start()
        started = time.monotonic()
        with self.assertRaises(Cancelled):
            self.run_it("SLOW", cancel=cancel, on_process=procs.append)
        self.assertLess(time.monotonic() - started, 10)
        self.assertFalse(list((self.root / "out").iterdir()))

    @unittest.skipIf(sys.platform == "win32", "the fake tool is a .cmd wrapper (see above)")
    def test_timeout_stops_the_tool(self):
        started = time.monotonic()
        with self.assertRaises(OpError) as caught:
            self.run_it("SLOW", timeout=0.5)
        self.assertIn("timed out", str(caught.exception))
        self.assertLess(time.monotonic() - started, 10)
        self.assertFalse(list((self.root / "out").iterdir()))

    def test_the_args_reach_the_command_line(self):
        op = mp4({"key": "crf", "type": "int", "default": 23})
        self.run_it(op=op, settings={"crf": {"value": 18}})
        self.assertTrue(any(t.startswith("run: ") and " -crf 18 " in t for _, t in self.logs), self.logs)

    def test_a_python_op_gets_its_args(self):
        class Upper(Op):
            id, label, group, kind = "t.up", "Upper", "Text", "python"
            output = {"extension": "txt"}
            args = [{"key": "times", "type": "int", "default": 1}, {"key": "tail", "type": "text", "use": "off"}]

            def run(self, spec, cancel, on_process=None, times=0, tail="unset", **args):
                Path(spec.output).write_text(Path(spec.input).read_text().upper() * times + tail)

        self.assertEqual(Upper().problems(), [])
        result, out = self.run_it("abc", op=Upper(), settings={"times": {"value": 2}})
        self.assertEqual(Path(result).read_text(), "ABCABCunset")     # an arg that is off is not passed
        self.assertEqual(self.statuses[-1], "Done")


if __name__ == "__main__":
    unittest.main()
