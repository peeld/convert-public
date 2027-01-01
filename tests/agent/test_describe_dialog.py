"""The "Make an operation" window, offscreen, with fake models: which AI it uses and when.
Run from the python folder:  python -m unittest discover -s tests -t ."""
import os
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from convert.agent.describe import settings as describe_settings  # noqa: E402
from convert.agent.describe.model import ModelError  # noqa: E402
from convert.agent.ui.describe import DescribeDialog  # noqa: E402
from tests.agent.test_actions import Base  # noqa: E402
from tests.agent.test_describe import FakeModel, reply  # noqa: E402

APP = QApplication.instance() or QApplication([])


class DescribeDialogTests(Base):
    def setUp(self):
        super().setUp()
        self.made = []
        self.script = [reply("hello")]

    def dialog(self):
        def own(key, model):
            self.made.append(("own", key, model))
            return FakeModel(self.script)

        def hosted():
            self.made.append(("hosted",))
            return FakeModel(self.script)
        d = DescribeDialog(lambda definition: None, model_factory=own, cloud_factory=hosted)
        self.addCleanup(d.deleteLater)
        return d

    def ask(self, d):
        d.ask.setPlainText("make ogg")
        d._go()
        deadline = time.time() + 5
        while d._running and time.time() < deadline:
            APP.processEvents()
            time.sleep(0.01)
        self.assertFalse(d._running)

    def test_hosted_is_the_default_and_needs_no_key(self):
        d = self.dialog()
        self.assertTrue(d.use_ours.isChecked())
        self.assertTrue(d.go.isEnabled())
        self.assertTrue(d.need_key.isHidden())
        self.ask(d)
        self.assertEqual(self.made, [("hosted",)])

    def test_own_key_needs_a_key_and_the_choice_is_saved(self):
        d = self.dialog()
        d.use_own.click()
        self.assertEqual(describe_settings.load()["source"], describe_settings.OWN_KEY)
        self.assertFalse(d.go.isEnabled())
        self.assertFalse(d.need_key.isHidden())
        describe_settings.set_key("sk-test-1")
        d._show_page()
        self.assertTrue(d.go.isEnabled())
        self.ask(d)
        self.assertEqual(self.made, [("own", "sk-test-1", describe_settings.DEFAULT_MODEL)])

    def test_changing_the_ai_or_the_key_starts_a_new_session(self):
        self.script = [reply("a"), reply("b"), reply("c"), reply("d")]
        d = self.dialog()
        self.ask(d)
        self.ask(d)                                   # same AI: same session
        self.assertEqual(len(self.made), 1)
        describe_settings.set_key("sk-test-1")
        d.use_own.click()
        self.ask(d)
        describe_settings.set_key("sk-test-2")
        self.ask(d)
        self.assertEqual([m[:2] for m in self.made], [("hosted",), ("own", "sk-test-1"), ("own", "sk-test-2")])

    def test_a_license_without_the_service_points_to_the_own_key(self):
        self.script = [ModelError("plan", "Not in your plan.")]
        d = self.dialog()
        self.ask(d)
        self.assertIn("Not in your plan.", d.said.toPlainText())
        self.assertIn("own Anthropic key", d.said.toPlainText())


if __name__ == "__main__":
    unittest.main()
