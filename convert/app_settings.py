"""The app's settings, reached from one place.

In the C++ host app the C++ code owns them (src/convertSettings.h). It reads and writes cloud.json,
describe.json, describe.key and settings.json in the user data folder, and the `convertapp` module
exposes it through plain `settings*` functions (src/bindings.h). `native()` wraps those, or returns
None when there is no C++ app: other hosts, tests, and the command line. In those places the modules keep their file code, which reads and writes
the same files, so both sides agree on the format.

Writes that fail raise OSError with the C++ side's message.
"""
from __future__ import annotations

import importlib

_native = None
_probed = False


class NativeSettings:
    """The C++ settings, through convertapp's plain functions (src/bindings.h).

    The functions take and return primitives only, so the convertapp module has no settings
    type. Every setter returns True or False; last_error() says why a setter failed."""

    def __init__(self, module):
        self._m = module

    def cloud_allow_input_paths(self):
        return bool(self._m.settingsCloudAllowInputPaths())

    def set_cloud_allow_input_paths(self, allowed):
        return bool(self._m.settingsSetCloudAllowInputPaths(bool(allowed)))

    def describe_model(self):
        return self._m.settingsDescribeModel()

    def set_describe_model(self, model):
        return bool(self._m.settingsSetDescribeModel(model))

    def describe_key(self):
        return self._m.settingsDescribeKey()

    def set_describe_key(self, key):
        return bool(self._m.settingsSetDescribeKey(key))

    def clear_describe_key(self):
        return bool(self._m.settingsClearDescribeKey())

    def has_auto_update(self):
        return bool(self._m.settingsHasAutoUpdate())

    def auto_update(self):
        return bool(self._m.settingsAutoUpdate())

    def set_auto_update(self, on):
        return bool(self._m.settingsSetAutoUpdate(bool(on)))

    def last_check(self):
        return self._m.settingsLastCheck()

    def set_last_check(self, iso_time):
        return bool(self._m.settingsSetLastCheck(iso_time))

    def developer_folder(self):
        return self._m.settingsDeveloperFolder()

    def set_developer_folder(self, path):
        return bool(self._m.settingsSetDeveloperFolder(path))

    def tool_override(self, name):
        return self._m.settingsToolOverride(name)

    def last_error(self):
        return self._m.settingsLastError()


def native():
    """The C++ settings, or None outside the C++ host app."""
    global _native, _probed
    if not _probed:
        _probed = True
        try:
            module = importlib.import_module("convertapp")
        except ImportError:
            module = None
        _native = NativeSettings(module) if hasattr(module, "settingsLastError") else None
    return _native


def _reset_for_tests():
    """Forget the probe, so a test can install a stand-in for convertapp."""
    global _native, _probed
    _native, _probed = None, False


def check(ok, obj, what):
    """Raise OSError when a C++ setter reported failure."""
    if not ok:
        raise OSError("%s: %s" % (what, obj.last_error()))


class NativeUpdaterSettings:
    """The updater's settings (updater.Settings' get/set) on the C++ settings.

    Only the keys the updater uses. Any other key is an error, so a new key is added here on
    purpose, not written by accident."""

    def __init__(self, cpp):
        self.cpp = cpp

    def get(self, key, default=None):
        if key == "auto_update":
            return self.cpp.auto_update() if self.cpp.has_auto_update() else default
        if key == "last_check":
            return self.cpp.last_check() or default
        if key == "developer_folder":
            return self.cpp.developer_folder() or default
        raise KeyError(key)

    def set(self, key, value):
        if key == "auto_update":
            ok = self.cpp.set_auto_update(bool(value))
        elif key == "last_check":
            ok = self.cpp.set_last_check("" if value is None else str(value))
        elif key == "developer_folder":
            ok = self.cpp.set_developer_folder("" if value is None else str(value))
        else:
            raise KeyError(key)
        check(ok, self.cpp, "settings.json")


def updater_settings(path):
    """The settings object for UpdateService: C++ in the C++ host app, else the file at `path`."""
    cpp = native()
    if cpp is not None:
        return NativeUpdaterSettings(cpp)
    from .update import release
    return release.Settings(path)
