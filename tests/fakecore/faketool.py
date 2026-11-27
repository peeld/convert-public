"""Fake command-line tools for the tests.

A fake tool is written as Python source.  On POSIX it is an executable script with a
#! line; Windows cannot run #! scripts through subprocess, so there it is a .cmd wrapper
that runs the same source with this Python.  Either way the caller gets a path it can
put in settings.json (or tools.find) and run like any tool.
"""
import os
import stat
import sys
from pathlib import Path


def make_tool(directory, name, source):
    directory = Path(directory)
    script = directory / (name + "_tool.py")
    script.write_text(source, encoding="utf-8")
    if sys.platform == "win32":
        exe = directory / (name + ".cmd")
        exe.write_text('@echo off\r\n"%s" "%s" %%*\r\n' % (sys.executable, script), encoding="utf-8")
    else:
        exe = directory / name
        exe.write_text("#!%s\n%s" % (sys.executable, source), encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return exe


def clear_tool_env():
    """Remove PEEL_TOOL_* from the environment and return them, so the caller can put them
    back.  A dev run sets them to the real tools, which would otherwise take precedence
    over a test's fake."""
    removed = {k: os.environ.pop(k) for k in [k for k in os.environ if k.startswith("PEEL_TOOL_")]}
    return removed
