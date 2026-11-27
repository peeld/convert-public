"""convert.host (what the app tells this package) and the user's start-up scripts."""
import os
import tempfile
import unittest
from pathlib import Path

import _peelhost                                   # the fake one
from convert import host


class HostTests(unittest.TestCase):
    def setUp(self):
        self._env = dict(os.environ)
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["APPDATA"] = self.tmp.name

    def tearDown(self):
        host.configure(None)
        os.environ.clear()
        os.environ.update(self._env)
        self.tmp.cleanup()

    def test_the_app_names_itself(self):
        self.assertEqual(host.app_name(), _peelhost.APP_NAME)
        self.assertEqual(host.api(), 4)
        self.assertEqual(host.user_data_dir(), Path(self.tmp.name) / _peelhost.APP_NAME)

    def test_the_updater_asks_the_app_through_host(self):
        self.assertEqual(host.exe_path(), _peelhost.exe_path())
        self.assertEqual(host.bundled_dir(), _peelhost.bundled_dir())
        self.assertEqual(host.source(), _peelhost.source())
        self.assertFalse(host.can_verify())
        self.assertFalse(host.verify(b"data", b"sig"))

    def test_outside_an_app_the_updater_calls_say_so(self):
        real = host._peelhost
        host._peelhost = lambda: None
        try:
            with self.assertRaises(host.HostError):
                host.exe_path()
        finally:
            host._peelhost = real

    def test_the_app_can_give_its_folder(self):
        _peelhost.user_data_dir = lambda: "/somewhere/else"
        try:
            self.assertEqual(host.user_data_dir(), Path("/somewhere/else"))
        finally:
            del _peelhost.user_data_dir

    def test_configure_wins_outside_an_app(self):
        host.configure("OtherApp")
        self.assertEqual(host.app_name(), "OtherApp")
        self.assertEqual(host.user_data_dir(), Path(self.tmp.name) / "OtherApp")

    def test_no_app_is_an_error(self):
        saved = host._peelhost
        host._peelhost = lambda: None          # no _peelhost: not inside an app
        os.environ.pop("PEEL_APP_NAME", None)
        try:
            with self.assertRaises(host.HostError):
                host.app_name()
            os.environ["PEEL_APP_NAME"] = "EnvApp"
            self.assertEqual(host.app_name(), "EnvApp")
            self.assertEqual(host.user_data_dir(), Path(self.tmp.name) / "EnvApp")
            self.assertEqual(host.api(), 0)
        finally:
            host._peelhost = saved


class UserStartupTests(unittest.TestCase):
    def test_runs_install_in_name_order_and_skips_failures(self):
        import tempfile
        from pathlib import Path
        from convert import user_startup
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / "b_second.py").write_text("def install(window):\n    window.append('b')\n")
            (folder / "a_first.py").write_text("def install(window):\n    window.append('a')\n")
            (folder / "c_broken.py").write_text("raise RuntimeError('nope')\n")
            (folder / "d_no_install.py").write_text("X = 1\n")
            window = []
            loaded, problems = user_startup.run(window, folder)
        self.assertEqual(window, ["a", "b"])
        self.assertEqual(loaded, ["a_first.py", "b_second.py", "d_no_install.py"])
        self.assertEqual(len(problems), 1)
        self.assertIn("c_broken.py: RuntimeError: nope", problems[0])

    def test_no_folder_is_nothing(self):
        from pathlib import Path
        from convert import user_startup
        self.assertEqual(user_startup.run(None, Path("/no/such/folder")), ([], []))


if __name__ == "__main__":
    unittest.main()
