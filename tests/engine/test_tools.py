"""Finding, downloading and checking tools (engine/tools.py)."""
import hashlib
import io
import json
import os
import sys
import tempfile
import unittest
import zipfile
from pathlib import Path

from faketool import clear_tool_env
from convert.engine import tools


class ToolTests(unittest.TestCase):
    CHECKSUMS = ("aaa111  ffmpeg-master-latest-win64-gpl.zip\n"
                 "BBB222 *ffmpeg-master-latest-win64-lgpl.zip\n"
                 "ccc333  ./other.zip\n")

    def test_unknown_tool_cannot_be_installed(self):
        from convert.engine import tools
        self.assertTrue(tools.install_problems("no-such-tool"))

    def test_ffmpeg_is_downloadable_on_windows_with_a_checksum_source(self):
        from convert.engine import tools
        orig = tools.platform_key
        tools.platform_key = lambda: "windows-x86_64"
        try:
            self.assertEqual(tools.install_problems("ffmpeg"), [])
            spec = tools.manifest()["ffmpeg"]["download"]["windows-x86_64"]
            self.assertIn("BtbN/FFmpeg-Builds", spec["url"])
            self.assertTrue(spec["url"].endswith("win64-lgpl.zip"))
            self.assertTrue(spec["sha256_url"].endswith("checksums.sha256"))
        finally:
            tools.platform_key = orig

    def test_ffprobe_comes_with_ffmpeg(self):
        from convert.engine import tools
        self.assertEqual(tools.owner("ffprobe"), "ffmpeg")
        self.assertEqual(tools.owner("ffmpeg"), "ffmpeg")
        orig = tools.platform_key
        tools.platform_key = lambda: "windows-x86_64"
        try:
            self.assertEqual(tools.install_problems("ffprobe"), [])      # installs ffmpeg's zip
        finally:
            tools.platform_key = orig

    def test_ffprobe_is_found_beside_a_configured_ffmpeg(self):
        from convert.engine import tools
        tmp = tempfile.TemporaryDirectory()
        saved = os.environ.get("APPDATA")
        removed_tools = clear_tool_env()
        try:
            os.environ["APPDATA"] = tmp.name
            (Path(tmp.name) / "TestApp").mkdir()
            bin_dir = Path(tmp.name) / "bin"
            bin_dir.mkdir()
            names = ["ffmpeg.exe", "ffprobe.exe"] if sys.platform == "win32" else ["ffmpeg", "ffprobe"]
            for name in names:
                (bin_dir / name).write_text("x")
            (Path(tmp.name) / "TestApp" / "settings.json").write_text(
                json.dumps({"tools": {"ffmpeg": str(bin_dir / names[0])}}))
            self.assertEqual(Path(tools.find("ffprobe")), bin_dir / names[1])
        finally:
            if saved is None:
                os.environ.pop("APPDATA", None)
            else:
                os.environ["APPDATA"] = saved
            os.environ.update(removed_tools)
            tmp.cleanup()

    def test_parse_checksums_picks_the_line_for_the_file(self):
        from convert.engine import tools
        self.assertEqual(tools.parse_checksums(self.CHECKSUMS, "ffmpeg-master-latest-win64-lgpl.zip"), "bbb222")
        self.assertEqual(tools.parse_checksums(self.CHECKSUMS, "other.zip"), "ccc333")
        self.assertEqual(tools.parse_checksums(self.CHECKSUMS, "missing.zip"), "")
        self.assertEqual(tools.parse_checksums("DEADBEEF\n"), "deadbeef")

    def test_download_with_wrong_checksum_is_refused(self):
        import hashlib, zipfile, io
        from convert.engine import tools
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("ffmpeg-x/bin/ffmpeg", "#!/bin/sh\n")
        data = buf.getvalue()
        tmp = tempfile.TemporaryDirectory()
        saved = (tools.platform_key, tools._fetch, tools._expected_hash, tools.user_data_dir, tools.manifest)
        try:
            tools.platform_key = lambda: "test-x"
            tools.user_data_dir = lambda: Path(tmp.name)
            tools.manifest = lambda: {"fake": {"exe": "ffmpeg", "download": {"test-x": {
                "url": "http://x/f.zip", "sha256_url": "http://x/c", "path": "*/bin/ffmpeg"}}}}
            tools._fetch = lambda url, dest, progress, cancel: Path(dest).write_bytes(data)
            tools._expected_hash = lambda spec: "0" * 64
            with self.assertRaises(tools.ToolError):
                tools.install("fake")
            self.assertEqual(list((Path(tmp.name) / "tools").glob("*")), [])       # nothing left behind
            tools._expected_hash = lambda spec: hashlib.sha256(data).hexdigest()
            exe = tools.install("fake")
            self.assertTrue(Path(exe).is_file())
        finally:
            (tools.platform_key, tools._fetch, tools._expected_hash, tools.user_data_dir, tools.manifest) = saved
            tmp.cleanup()


class HostToolTests(unittest.TestCase):
    def test_the_host_says_which_tool(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = os.path.join(tmp, "my-ffprobe")
            Path(exe).write_text("")
            old = os.environ.get("PEEL_TOOL_FFPROBE")
            os.environ["PEEL_TOOL_FFPROBE"] = exe
            try:
                self.assertEqual(tools.find("ffprobe"), exe)
                os.environ["PEEL_TOOL_FFPROBE"] = os.path.join(tmp, "missing")
                self.assertNotEqual(tools.find("ffprobe"), os.path.join(tmp, "missing"))
            finally:
                if old is None:
                    os.environ.pop("PEEL_TOOL_FFPROBE", None)
                else:
                    os.environ["PEEL_TOOL_FFPROBE"] = old



class BuiltinToolTests(unittest.TestCase):
    """py_ufbx: a Python library shipped with the app, declared in the shipped tools.json."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self._env = dict(os.environ)
        os.environ["APPDATA"] = self.tmp.name
        self.user = Path(self.tmp.name) / "TestApp"
        self.user.mkdir()

    def tearDown(self):
        os.environ.clear()
        os.environ.update(self._env)
        self.tmp.cleanup()

    def test_always_available_with_no_path_and_nothing_to_install(self):
        self.assertTrue(tools.builtin("py_ufbx"))
        self.assertTrue(tools.available("py_ufbx"))
        self.assertIsNone(tools.find("py_ufbx"))
        self.assertEqual(tools.tool_path("py_ufbx"), "")
        self.assertIn("built in", tools.install_problems("py_ufbx")[0])

    def test_ordinary_tools_are_not_built_in(self):
        self.assertFalse(tools.builtin("ffmpeg"))
        self.assertFalse(tools.builtin("no-such-tool"))
        self.assertFalse(tools.available("no-such-tool"))

    def test_only_the_shipped_tools_json_can_declare_one(self):
        (self.user / "tools.json").write_text(json.dumps({"tools": {"mine": {"builtin": True}}}))
        self.assertIn("mine", tools.manifest())
        self.assertFalse(tools.builtin("mine"))
        self.assertFalse(tools.available("mine"))


if __name__ == "__main__":
    unittest.main()
