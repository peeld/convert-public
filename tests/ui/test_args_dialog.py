"""The arg editor (convert/ui/args_dialog.py), offscreen."""
import json
import os
import tempfile
import unittest
from pathlib import Path

try:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QCheckBox, QComboBox, QDialogButtonBox, QLineEdit
except ImportError:                     # plain Python without Qt: the rest of the suite still runs
    QApplication = None

from convert.engine import args as arglib
from tests.support import mp4


def op():
    return mp4({"key": "autorotate", "type": "bool", "default": True, "label": "Auto-rotate"},
               {"key": "crf", "type": "int", "default": 23, "min": 0, "max": 51, "use": "always"},
               {"key": "preset", "type": "choice", "choices": ["fast", "medium", "slow"], "default": "medium"},
               {"key": "an", "type": "arg", "use": "off"},
               {"key": "title", "flag": "-metadata", "type": "text", "default": "title={input.stem}"})


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class ArgsDialogTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def dialog(self, settings=None):
        from convert.ui.args_dialog import ArgsDialog
        o = op()
        return o, ArgsDialog(o.describe(), arglib.resolve(o, settings))

    def row(self, dialog, key):
        return next(r for r in dialog.rows if r.arg["key"] == key)

    def test_rows_follow_the_definition(self):
        _, d = self.dialog()
        self.assertEqual([r.arg["key"] for r in d.rows], ["autorotate", "crf", "preset", "an", "title"])   # no fixed
        crf = self.row(d, "crf")
        self.assertTrue(crf.on.isChecked() and not crf.on.isEnabled())           # always: ticked, greyed
        self.assertIsInstance(crf.editor, QLineEdit)
        self.assertEqual(crf.editor.text(), "23")
        self.assertIsInstance(self.row(d, "preset").editor, QComboBox)
        self.assertIsInstance(self.row(d, "autorotate").editor, QCheckBox)
        self.assertEqual(self.row(d, "autorotate").name.text(), "Auto-rotate")    # the label, else the key
        an = self.row(d, "an")
        self.assertIsNone(an.editor)
        self.assertFalse(an.on.isChecked())
        self.assertTrue(d.valid())

    def test_bad_number_disables_ok(self):
        _, d = self.dialog()
        crf = self.row(d, "crf")
        for bad in ("abc", "99", "2.5"):
            crf.editor.setText(bad)
            self.assertFalse(d.valid(), bad)
            self.assertTrue(crf.error.text())
        crf.editor.setText("18")
        self.assertTrue(d.valid())

    def test_a_bad_value_in_a_row_that_is_off_does_not_block(self):
        o = mp4({"key": "q", "type": "int", "default": 2, "max": 9})
        from convert.ui.args_dialog import ArgsDialog
        d = ArgsDialog(o.describe(), arglib.resolve(o))
        row = d.rows[0]
        row.editor.setText("x")
        self.assertFalse(d.valid())
        row.on.setChecked(False)
        self.assertTrue(d.valid())
        self.assertFalse(row.editor.isEnabled())
        self.assertEqual(d.settings(), {"q": {"on": False, "value": 2}})

    def test_settings_and_reset(self):
        o, d = self.dialog({"crf": {"value": 30}})
        self.assertEqual(self.row(d, "crf").editor.text(), "30")
        self.row(d, "preset").editor.setCurrentText("slow")
        self.row(d, "an").on.setChecked(True)
        self.row(d, "autorotate").editor.setChecked(False)
        got = d.settings()
        self.assertEqual(got["preset"], {"on": True, "value": "slow"})
        self.assertEqual(got["an"], {"on": True, "value": True})
        self.assertEqual(got["autorotate"], {"on": True, "value": False})
        self.assertEqual(got["crf"], {"on": True, "value": 30})
        self.assertEqual(arglib.resolve(o, got, strict=True)["crf"]["value"], 30)
        d.reset()
        self.assertEqual(arglib.stored_form(o, arglib.resolve(o, d.settings())), {})

    def test_ok_saves_and_cancel_does_not(self):
        from convert.ui import args_dialog
        o = op()
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "op_args.json"
            original = args_dialog.ArgsDialog.exec
            try:
                def ok(self):
                    self.row = lambda key: next(r for r in self.rows if r.arg["key"] == key)
                    self.row("crf").editor.setText("20")
                    return args_dialog.QDialog.Accepted
                args_dialog.ArgsDialog.exec = ok
                self.assertTrue(args_dialog.edit_args(o, path=path))
                self.assertEqual(json.loads(path.read_text()), {"t.mp4": {"crf": {"value": 20}}})
                args_dialog.ArgsDialog.exec = lambda self: args_dialog.QDialog.Rejected
                self.assertFalse(args_dialog.edit_args(o, path=path))
            finally:
                args_dialog.ArgsDialog.exec = original
            self.assertEqual(arglib.load(o, path)["crf"]["value"], 20)


if __name__ == "__main__":
    unittest.main()
