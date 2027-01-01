"""Cancelling a running tool: the CancelScope, and a real ffmpeg run that is
stopped from another thread. Run from the python folder:  python -m unittest discover -s tests"""
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from convert import Op
from convert.agent import cancel

FFMPEG = os.environ.get("PEEL_TOOL_FFMPEG") or shutil.which("ffmpeg") or ""


class CancelScopeTests(unittest.TestCase):
    def test_cancel_terminates_a_running_process(self):
        scope = cancel.CancelScope()
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        scope.track(proc)
        started = time.monotonic()
        scope.cancel()
        proc.wait(timeout=5)
        self.assertLess(time.monotonic() - started, 5)
        self.assertTrue(scope.cancelled)

    def test_a_process_tracked_after_cancel_is_stopped_at_once(self):
        scope = cancel.CancelScope()
        scope.cancel()
        proc = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        scope.track(proc)
        proc.wait(timeout=5)
        self.assertIsNotNone(proc.returncode)


@unittest.skipUnless(FFMPEG and os.path.isfile(FFMPEG), "no ffmpeg to run (set PEEL_TOOL_FFMPEG)")
class RealFfmpegCancelTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.src = Path(self.tmp.name, "src.mp4")
        subprocess.run([FFMPEG, "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
                        "-i", "testsrc=duration=60:size=1920x1080:rate=30", "-c:v", "mpeg4", "-q:v", "2",
                        str(self.src)], check=True, timeout=120)

    def test_cancelling_a_real_encode_stops_ffmpeg_quickly(self):
        from convert.agent import trial
        from convert.engine import tools
        os.environ["PEEL_TOOL_FFMPEG"] = FFMPEG

        class Reencode(Op):
            id = "test.reencode"
            label = "Re-encode (test)"
            group = "Test"
            tool = "ffmpeg"
            inputs = ("mp4",)
            output = {"extension": "mp4"}
            args = [{"key": "src", "flag": "-i", "type": "text", "default": "{input}", "use": "fixed"},
                    {"key": "vcodec", "flag": "-c:v", "type": "text", "default": "mpeg4", "use": "fixed"},
                    {"key": "q", "flag": "-q:v", "type": "text", "default": "1", "use": "fixed"},
                    {"key": "dst", "flag": "", "type": "text", "default": "{output}", "use": "fixed"}]

        scope = cancel.CancelScope()
        out = {}

        def run():
            out["result"] = trial.run_trial(Reencode(), str(self.src), timeout=120, scope=scope)

        worker = threading.Thread(target=run)
        worker.start()
        time.sleep(0.5)
        stopped_at = time.monotonic()
        scope.cancel()
        worker.join(30)
        self.assertFalse(worker.is_alive(), "the run did not stop")
        self.assertLess(time.monotonic() - stopped_at, 10)
        self.assertTrue(out["result"].get("cancelled"))
        self.assertFalse(out["result"]["ok"])


if __name__ == "__main__":
    unittest.main()
