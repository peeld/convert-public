"""The cloud connection manager (no UI): settings, on/off, activity, connectors, and the client's
connector calls. Run from the python folder:  python -m unittest discover -s tests"""
import tempfile
import time
import unittest
from pathlib import Path

from convert.agent.cloud import manager
from convert.agent.cloud.client import CloudClient, CloudError


class FakeCloud:
    def __init__(self, error=None):
        self.error = error
        self.created = []
        self.revoked = []

    def open_session(self):
        if self.error:
            raise self.error
        raise CloudError("network", "not for this test")

    def close_session(self):
        pass

    def create_connector(self, label, scopes, expires_in_days=90):
        self.created.append((label, scopes, expires_in_days))
        return {"id": "con_1", "token": "pcc_x"}

    def list_connectors(self):
        return [{"id": "con_1"}]

    def revoke_connector(self, connector_id):
        self.revoked.append(connector_id)


class SettingsTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.path = Path(self.dir.name, "cloud.json")

    def test_defaults_to_not_letting_ai_test_on_files(self):
        self.assertFalse(manager.CloudLink(cloud=FakeCloud(), handler=object(), path=self.path,
                                           version="1").allow_input_paths)

    def test_setting_is_saved_and_read_back(self):
        link = manager.CloudLink(cloud=FakeCloud(), handler=object(), path=self.path, version="1")
        link.set_allow_input_paths(True)
        self.assertEqual(link.error, "")
        again = manager.CloudLink(cloud=FakeCloud(), handler=object(), path=self.path, version="1")
        self.assertTrue(again.allow_input_paths)

    def test_a_damaged_settings_file_means_the_safe_default(self):
        self.path.write_text("{not json", encoding="utf-8")
        self.assertFalse(manager.load_settings(self.path)["allow_input_paths"])


class LinkStateTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.changes = []

    def make(self, cloud):
        return manager.CloudLink(cloud=cloud, handler=object(), path=Path(self.dir.name, "c.json"),
                                 version="1", on_change=lambda: self.changes.append(1))

    def test_starts_off(self):
        link = self.make(FakeCloud())
        self.assertFalse(link.running)
        self.assertEqual(link.status_text(), "Off")

    def test_a_cloud_error_that_a_retry_cannot_fix_shows_as_an_error(self):
        link = self.make(FakeCloud(error=CloudError("not_licensed", "Not licensed on this computer.")))
        link.turn_on()
        deadline = time.time() + 5
        while link.state != "error" and time.time() < deadline:
            time.sleep(0.02)
        self.assertEqual(link.state, "error")
        self.assertIn("Not licensed", link.status_text())
        link.turn_off()
        self.assertEqual(link.state, "off")
        self.assertFalse(link.running)

    def test_turning_on_twice_is_one_link(self):
        link = self.make(FakeCloud(error=CloudError("not_licensed", "no")))
        link.turn_on()
        first = link._link
        link.turn_on()
        self.assertIs(link._link, first)
        link.turn_off()

    def test_changes_notify_the_ui(self):
        link = self.make(FakeCloud())
        link.turn_on()
        link.turn_off()
        self.assertGreaterEqual(len(self.changes), 2)


class ActivityTests(unittest.TestCase):
    def test_newest_first_and_bounded(self):
        link = manager.CloudLink(cloud=FakeCloud(), handler=object(), path=Path(tempfile.gettempdir(), "x.json"),
                                 version="1")
        for i in range(manager.ACTIVITY_LIMIT + 5):
            link._record({"tool": "t%d" % i, "outcome": "ok"})
        recent = link.recent_activity(3)
        self.assertEqual([e["tool"] for e in recent],
                         ["t%d" % (manager.ACTIVITY_LIMIT + 4), "t%d" % (manager.ACTIVITY_LIMIT + 3),
                          "t%d" % (manager.ACTIVITY_LIMIT + 2)])
        self.assertEqual(len(link._activity), manager.ACTIVITY_LIMIT)


class ConnectorTests(unittest.TestCase):
    def test_delegates_to_the_cloud_client(self):
        cloud = FakeCloud()
        link = manager.CloudLink(cloud=cloud, handler=object(), path=Path(tempfile.gettempdir(), "y.json"),
                                 version="1")
        self.assertEqual(link.create_connector("Cursor", ["read"], 30)["token"], "pcc_x")
        self.assertEqual(cloud.created, [("Cursor", ["read"], 30)])
        self.assertEqual(link.connectors(), [{"id": "con_1"}])
        link.revoke_connector("con_1")
        self.assertEqual(cloud.revoked, ["con_1"])


class ClientConnectorCallTests(unittest.TestCase):
    """The HTTP shape of the connector calls, with _request replaced."""

    def setUp(self):
        self.calls = []
        self.client = CloudClient(base_url="https://x.test", load_credentials=None, version="1")
        self.client.token = lambda: "tok"
        self.client._request = self._fake

    def _fake(self, method, path, headers=None, body=None, expect_body=True):
        self.calls.append((method, path, body, expect_body, (headers or {}).get("Authorization")))
        if method == "POST":
            return {"id": "con_1", "token": "pcc_x"}
        if method == "GET":
            return {"connectors": [{"id": "con_1"}]}
        return None

    def test_create_posts_label_scopes_and_days(self):
        reply = self.client.create_connector("Cursor", ["read", "test"], 30)
        self.assertEqual(reply["token"], "pcc_x")
        self.assertEqual(self.calls[0], ("POST", "/api/cloud/v1/connectors",
                                         {"label": "Cursor", "scopes": ["read", "test"], "expires_in_days": 30},
                                         True, "Bearer tok"))

    def test_list_and_revoke(self):
        self.assertEqual(self.client.list_connectors(), [{"id": "con_1"}])
        self.client.revoke_connector("con_1")
        self.assertEqual(self.calls[-1][:2], ("DELETE", "/api/cloud/v1/connectors/con_1"))
        self.assertFalse(self.calls[-1][3])          # a 204 has no body to read


if __name__ == "__main__":
    unittest.main()
