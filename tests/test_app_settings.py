"""The app's settings through the C++ side (the convertapp settings functions), with a stand-in for them.

The real object is C++ (src/convertSettings.cpp); here a dict-backed fake with the same method
names checks how the Python side calls it and what it does with the answers. The file code
(which runs when there is no C++ object) is covered by the tests of each module.
Run from the python folder:  python -m unittest discover -s tests
"""
import sys
import unittest
from unittest import mock
from pathlib import Path
from tempfile import TemporaryDirectory

from convert import app_settings
from convert.agent.describe import settings as describe_settings
from convert.engine import tools


class FakeCpp:
    """The `convertapp` functions src/bindings.h exposes for the settings, over a dict. The fake
    stands in for the module itself, so `import convertapp` gives this object."""

    def __init__(self):
        self.data = {"cloud": False, "model": "claude-sonnet-5-5", "key": "", "auto": None,
                     "last": "", "dev": "", "tools": {}}
        self.error = ""
        self.calls = []

    def _ok(self, name, *args):
        self.calls.append((name,) + args)
        return True

    def settingsCloudAllowInputPaths(self):
        return self.data["cloud"]

    def settingsSetCloudAllowInputPaths(self, v):
        self.data["cloud"] = v
        return self._ok("setCloudAllowInputPaths", v)

    def settingsDescribeModel(self):
        return self.data["model"]

    def settingsSetDescribeModel(self, m):
        self.data["model"] = m
        return self._ok("setDescribeModel", m)

    def settingsDescribeKey(self):
        return self.data["key"]

    def settingsSetDescribeKey(self, k):
        self.data["key"] = k
        return self._ok("setDescribeKey")

    def settingsClearDescribeKey(self):
        self.data["key"] = ""
        return True

    def settingsHasAutoUpdate(self):
        return self.data["auto"] is not None

    def settingsAutoUpdate(self):
        return bool(self.data["auto"])

    def settingsSetAutoUpdate(self, on):
        self.data["auto"] = bool(on)
        return self._ok("setAutoUpdate", on)

    def settingsLastCheck(self):
        return self.data["last"]

    def settingsSetLastCheck(self, t):
        self.data["last"] = t
        return self._ok("setLastCheck", t)

    def settingsDeveloperFolder(self):
        return self.data["dev"]

    def settingsSetDeveloperFolder(self, p):
        self.data["dev"] = p
        return self._ok("setDeveloperFolder", p)

    def settingsToolOverride(self, name):
        return self.data["tools"].get(name, "")

    def settingsLastError(self):
        return self.error


class NativeCase(unittest.TestCase):
    def setUp(self):
        self.cpp = FakeCpp()
        self._saved = sys.modules.get("convertapp")
        sys.modules["convertapp"] = self.cpp
        app_settings._reset_for_tests()

    def tearDown(self):
        if self._saved is None:
            sys.modules.pop("convertapp", None)
        else:
            sys.modules["convertapp"] = self._saved
        app_settings._reset_for_tests()


class NativeDispatchTests(NativeCase):
    def test_native_is_found_and_absent_without_the_module(self):
        self.assertIsInstance(app_settings.native(), app_settings.NativeSettings)
        sys.modules.pop("convertapp")
        app_settings._reset_for_tests()
        self.assertIsNone(app_settings.native())

    def test_describe_settings_go_to_the_cpp_object(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        patch = mock.patch.object(describe_settings, "user_data_dir", lambda: Path(tmp.name))
        patch.start()
        self.addCleanup(patch.stop)
        describe_settings.save("other-model")
        self.assertEqual(describe_settings.load(),
                         {"source": "peelconvert", "provider": "anthropic", "model": "other-model"})
        describe_settings.save(source="own_key")          # not a C++ option: kept in describe.json
        self.assertEqual(describe_settings.load(),
                         {"source": "own_key", "provider": "anthropic", "model": "other-model"})
        describe_settings.save("")
        self.assertEqual(self.cpp.data["model"], describe_settings.DEFAULT_MODEL)
        describe_settings.set_key("sk-test-1234567890")
        self.assertEqual(describe_settings.get_key(), "sk-test-1234567890")
        describe_settings.clear_key()
        self.assertIsNone(describe_settings.get_key())
        with self.assertRaises(ValueError):
            describe_settings.set_key("   ")

    def test_a_refused_write_raises_with_the_cpp_message(self):
        self.cpp.settingsSetDescribeKey = lambda k: False
        self.cpp.error = "Windows could not protect the secret (error 5)"
        with self.assertRaises(OSError) as ctx:
            describe_settings.set_key("sk-x")
        self.assertIn("Windows could not protect", str(ctx.exception))

    def test_updater_settings_map_its_keys(self):
        s = app_settings.updater_settings(Path("ignored/settings.json"))
        self.assertIsInstance(s, app_settings.NativeUpdaterSettings)
        self.assertIsNone(s.get("auto_update"))              # not asked yet
        self.assertIsNone(s.get("last_check"))
        s.set("auto_update", False)
        self.assertIs(s.get("auto_update"), False)           # asked, and off
        s.set("last_check", "2026-12-11T00:00:00+00:00")
        self.assertEqual(s.get("last_check"), "2026-12-11T00:00:00+00:00")
        s.set("last_check", None)
        self.assertIsNone(s.get("last_check"))
        s.set("developer_folder", "C:/clone")
        self.assertEqual(s.get("developer_folder"), "C:/clone")
        with self.assertRaises(KeyError):
            s.get("something_else")

    def test_tool_override_comes_from_the_cpp_object(self):
        self.cpp.data["tools"]["ffmpeg"] = str(Path(__file__).resolve())   # a file that exists
        self.assertEqual(tools.configured_path("ffmpeg"), str(Path(__file__).resolve()))
        self.assertIsNone(tools.configured_path("ffprobe"))


class FileFallbackTests(unittest.TestCase):
    """No C++ object: the modules keep their file code, unchanged."""

    def setUp(self):
        app_settings._reset_for_tests()
        sys.modules.pop("convertapp", None)

    def test_updater_settings_is_the_file_store_without_cpp(self):
        from convert.update import release
        with TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            s = app_settings.updater_settings(path)
            self.assertIsInstance(s, release.Settings)
            s.set("auto_update", True)
            self.assertIs(s.get("auto_update"), True)


if __name__ == "__main__":
    unittest.main()
