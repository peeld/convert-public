"""Helpers for python ops that run ffmpeg themselves.

    run(argv, cancel, on_process)   run it, raise convert.OpError with its last lines on failure
    h264_encoder(ffmpeg)            libopenh264 when the build has it (LGPL builds), else libx264
    filter_value(text)              a drawtext option value, escaped twice
    font()                          a monospace TTF for drawtext: PEEL_FONT, else a system one
"""
import os
import shutil
import subprocess

from .. import OpError

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def run(argv, cancel=None, on_process=None):
    """Run ffmpeg (argv[0]) to the end; stderr's last lines are the error."""
    if cancel is not None and cancel.is_set():
        raise OpError("cancelled")
    proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    if on_process:
        on_process(proc)
    _, err = proc.communicate()
    if proc.returncode != 0:
        lines = [l for l in err.decode("utf-8", "replace").splitlines() if l.strip()]
        raise OpError("ffmpeg failed: " + ("\n".join(lines[-8:]) or "exit code %d" % proc.returncode))


def h264_encoder(ffmpeg):
    out = subprocess.run([ffmpeg, "-hide_banner", "-encoders"], capture_output=True, text=True,
                         errors="replace", creationflags=_NO_WINDOW).stdout
    for name in ("libopenh264", "libx264"):
        if (" %s " % name) in out:
            return name
    raise OpError("this ffmpeg has no H.264 encoder (libopenh264 or libx264)")


def escape(text, chars):
    return "".join("\\" + c if c in chars or c == "\\" else c for c in text)


def filter_value(text):
    """A drawtext option value, escaped for the option parser and then the filtergraph's."""
    return escape(escape(text, "':"), "'[],;")


def font():
    """A monospace TTF for drawtext: PEEL_FONT, else a system one."""
    candidates = [os.environ.get("PEEL_FONT", "")]
    if os.name == "nt":
        fonts = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
        candidates += [os.path.join(fonts, name) for name in ("consola.ttf", "lucon.ttf", "cour.ttf")]
    else:
        candidates += ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
                       "/usr/share/fonts/dejavu-sans-mono-fonts/DejaVuSansMono.ttf",
                       "/usr/share/fonts/TTF/DejaVuSansMono.ttf",
                       "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
                       "/usr/share/fonts/liberation-mono/LiberationMono-Regular.ttf",
                       "/System/Library/Fonts/Menlo.ttc"]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    if shutil.which("fc-match"):
        found = subprocess.run(["fc-match", "-f", "%{file}", "monospace"], capture_output=True, text=True).stdout
        if found and os.path.isfile(found):
            return found
    raise OpError("no font for the timecode: set PEEL_FONT to a .ttf file")
