"""The cloud connection dialog, offscreen, with a fake cloud. Run from the python folder:
python -m unittest discover -s tests"""
import os
import tempfile
import time
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication  # noqa: E402

from convert.agent.cloud import manager  # noqa: E402
from convert.agent.ui import cloud_dialog  # noqa: E402

APP = QApplication.instance() or QApplication([])


def wait_for(condition, seconds=5.0):
    deadline = time.time() + seconds
    while time.time() < deadline:
        APP.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    APP.processEvents()
    return condition()


class FakeCloud:
    def __init__(self):
        self.created = []
        self.revoked = []
        self.listed = [{"id": "con_1", "label": "Cursor", "scopes": ["read"], "expires_at": "2027-01-01T00:00:00Z",
                        "revoked": False},
                       {"id": "con_0", "label": "Old", "scopes": ["read"], "revoked": True}]

    def open_session(self):
        raise RuntimeError("not used here")

    def close_session(self):
        pass

    def create_connector(self, label, scopes, expires_in_days=90):
        self.created.append((label, scopes, expires_in_days))
        return {"id": "con_2", "token": "pcc_secret_value", "mcp_url": "https://asgi.test/mcp",
                "scopes": scopes, "tools": []}

    def list_connectors(self):
        return list(self.listed)

    def revoke_connector(self, connector_id):
        self.revoked.append(connector_id)


class CloudDialogTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.cloud = FakeCloud()
        self.link = manager.CloudLink(cloud=self.cloud, handler=object(), path=Path(self.dir.name, "c.json"),
                                      version="1")
        self.dialog = cloud_dialog.CloudDialog(self.link)
        self.addCleanup(self.dialog.close)

    def test_starts_off_with_turn_on(self):
        self.assertIn("Off", self.dialog.status.text())
        self.assertEqual(self.dialog.toggle.text(), "Turn on")

    def test_loads_live_connectors_only(self):
        self.dialog.show()
        self.assertTrue(wait_for(lambda: self.dialog.connectors.count() == 1))
        self.assertIn("Cursor", self.dialog.connectors.item(0).text())
        self.assertNotIn("Old", self.dialog.connectors.item(0).text())

    def test_new_connector_shows_the_token_once(self):
        window = cloud_dialog.NewConnectorDialog(self.link)
        self.addCleanup(window.close)
        window.label.setText("Claude Code")
        window.checks["test"].setChecked(True)
        window._make()
        self.assertTrue(wait_for(lambda: not window.address.isHidden()))
        self.assertIn("pcc_secret_value", window.address.toPlainText())
        self.assertIn("https://asgi.test/mcp", window.address.toPlainText())
        self.assertFalse(window.warning.isHidden())
        self.assertEqual(self.cloud.created, [("Claude Code", ["read", "test"], 90)])

    def test_a_connector_needs_a_name(self):
        window = cloud_dialog.NewConnectorDialog(self.link)
        self.addCleanup(window.close)
        window._make()
        self.assertEqual(self.cloud.created, [])
        self.assertIn("name", window.message.text())

    def test_revoke_calls_the_cloud(self):
        self.dialog.show()
        self.assertTrue(wait_for(lambda: self.dialog.connectors.count() == 1))
        self.dialog.connectors.setCurrentRow(0)
        from PySide6.QtWidgets import QMessageBox
        original = QMessageBox.question
        QMessageBox.question = staticmethod(lambda *a, **k: QMessageBox.Yes)
        self.addCleanup(lambda: setattr(QMessageBox, "question", original))
        self.dialog._revoke()
        self.assertTrue(wait_for(lambda: self.cloud.revoked == ["con_1"]))

    def test_the_test_files_box_follows_the_setting(self):
        self.dialog.test_files.setChecked(True)
        self.assertTrue(self.link.allow_input_paths)
        self.assertTrue(Path(self.dir.name, "c.json").exists())


if __name__ == "__main__":
    unittest.main()
