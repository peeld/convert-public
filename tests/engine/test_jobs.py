"""OpJob and InstallJob (engine/jobs.py) end to end, against a fake PeelCore and a fake ffmpeg."""
import sys
import time
import unittest

from convert.engine import tools
from tests.support import OpTestBase


class OpJobTests(OpTestBase):
    def test_converts_and_renames_the_temp_file(self):
        op, src, out = self.make()
        self.run_op(op)
        self.assertEqual(op.state(), self.work.JobState.Finished)
        self.assertEqual(out.read_text(), "converted:hello")
        self.assertFalse(list(out.parent.glob("*.converting.*")))
        self.assertEqual(op.outputs().value("output"), str(out))
        text = [t for _, t in op.logs()]
        self.assertIn("progress 100%", text)

    def test_reports_progress_and_status(self):
        op, src, out = self.make()
        self.run_op(op)
        self.assertEqual(op.progress(), 1.0)
        self.assertEqual(op.status(), "Done")
        self.assertIn("Running: 50%", op.status_history)

    def test_failure_leaves_no_file(self):
        op, src, out = self.make("FAIL please")
        self.run_op(op)
        self.assertEqual(op.state(), self.work.JobState.Failed)
        self.assertIn("boom", op.error)
        self.assertFalse(out.exists())
        self.assertFalse(list(out.parent.glob("*")))

    @unittest.skipIf(sys.platform == "win32", "the fake tool is a .cmd wrapper: terminate() stops cmd.exe, not its Python child, which keeps the pipe open")
    def test_cancel_kills_the_process_and_removes_the_part_file(self):
        op, src, out = self.make("SLOW")
        self.assertTrue(op.launch(self.work.Params(), {}))
        import time
        time.sleep(1.0)
        op.requestCancel()
        self.assertTrue(op.settled.wait(10))
        self.assertEqual(op.state(), self.work.JobState.Cancelled)
        self.assertFalse(out.exists())

    def test_validation(self):
        op, src, out = self.make()
        self.assertEqual(op.state(), self.work.JobState.Ready)
        op.setProperty("output", str(src))
        self.assertIn("output would overwrite its input", op.validationProblems())
        op.setProperty("output", str(out))
        out.parent.mkdir(exist_ok=True)
        out.write_text("already")
        op.revalidate()
        self.assertIn("output exists", op.validationProblems())
        op.setProperty("conflict", "same output as other.mov")
        self.assertIn("same output as other.mov", op.validationProblems())

    def test_wrong_extension_and_missing_file(self):
        op, src, out = self.make(name="a.wav")
        self.assertTrue(any("does not accept" in p for p in op.validationProblems()))
        op.setProperty("input", str(self.root / "nope.mov"))
        self.assertIn("input file not found", op.validationProblems())

    def test_missing_tool_is_reported(self):
        (self.appdata / "TestApp" / "settings.json").write_text("{}")
        from convert.engine import tools
        orig = tools.shutil.which
        tools.shutil.which = lambda name: None
        try:
            op, src, out = self.make()
            self.assertIn("ffmpeg is not installed", op.validationProblems())
        finally:
            tools.shutil.which = orig

    def test_apply_limits(self):
        from convert.engine import jobs

        class Executor:                     # records what core's StepExecutor would be told
            def __init__(self):
                self.limits = {}

            def setLimit(self, type_name, count):
                self.limits[type_name] = count

        ex = Executor()
        jobs.apply_limits(ex)
        self.assertEqual(ex.limits, {jobs.OP_JOB_TYPE: 1})      # one conversion at a time
        jobs.apply_limits(ex, {jobs.OP_JOB_TYPE: 3, jobs.INSTALL_JOB_TYPE: 1})
        self.assertEqual(ex.limits, {jobs.OP_JOB_TYPE: 3, jobs.INSTALL_JOB_TYPE: 1})


if __name__ == "__main__":
    unittest.main()
