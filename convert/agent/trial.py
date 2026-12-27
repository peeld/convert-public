"""Try an op on a sample file without touching the user's files.

Pure Python (no PeelCore, no Qt).  Used by the MCP actions (actions.py) so an AI agent can
test a draft before saving it, and runnable from a plain interpreter in tests.

    make_sample(op, folder)      -> (path, warnings)   a tiny generated input file
    run_trial(op, source, ...)   -> dict               what happened, JSON-friendly
"""
import json
import os
import subprocess
import time

from ..engine import tools
from ..engine.op import TOOL_FLAGS, OpError
from ..engine.run import Cancelled, ToolFailed, job_spec, run_job
from . import cancel, guide

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

VIDEO_EXTS = {"mov", "mkv", "avi", "webm", "mp4", "m4v", "wmv", "flv", "mpg", "mpeg", "ts", "mts",
              "m2ts", "3gp", "ogv"}
AUDIO_EXTS = {"wav", "flac", "mp3", "m4a", "aac", "ogg", "opus", "wma", "aiff", "aif"}
IMAGE_EXTS = {"png", "jpg", "jpeg", "bmp", "gif", "tif", "tiff", "webp"}

# containers where the generic mpeg4 + aac pair is known to work in an LGPL ffmpeg
_MPEG4_AAC = {"mp4", "mov", "mkv", "m4v", "ts", "mts", "m2ts", "3gp"}
_TAIL_LINES = 15


class TrialError(Exception):
    """The trial could not even start (no tool, no sample); the message is fit to show."""


def _ffmpeg_run(ffmpeg, args, timeout=60):
    argv = [ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y"] + args
    proc = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=timeout, creationflags=_NO_WINDOW)
    return proc.returncode, proc.stderr.decode("utf-8", "replace").strip()


def _first_ext(op):
    for ext in op.inputs:
        ext = ext.lower().lstrip(".")
        if ext and ext != "*":
            return ext
    return "mkv"


def make_sample(op, folder):
    """A short generated file the op accepts, in `folder`.  Returns (path, warnings)."""
    ffmpeg = tools.find("ffmpeg")
    if not ffmpeg:
        raise TrialError("ffmpeg is not installed, so no sample file can be made. Pass input_path, "
                         "or ask the person to let the app install ffmpeg first.")
    ext = _first_ext(op)
    video = ["-f", "lavfi", "-i", "testsrc=duration=2:size=320x240:rate=25"]
    audio = ["-f", "lavfi", "-i", "sine=frequency=440:duration=2"]
    if ext in AUDIO_EXTS:
        kind, args = "audio", audio
    elif ext in IMAGE_EXTS:
        kind, args = "image", video + ["-frames:v", "1"]
    else:
        kind = "video"
        args = video + audio + ["-shortest"]
        if ext in _MPEG4_AAC:
            args += ["-c:v", "mpeg4", "-c:a", "aac"]
    warnings = []
    path = os.path.join(folder, "sample." + ext)
    code, err = _ffmpeg_run(ffmpeg, args + [path])
    if code != 0:
        fallback = {"audio": "wav", "image": "png", "video": "mkv"}[kind]
        warnings.append("could not generate a sample .%s (%s); used .%s instead"
                        % (ext, err.splitlines()[-1] if err else "ffmpeg failed", fallback))
        path = os.path.join(folder, "sample." + fallback)
        args = args + (["-c:v", "mpeg4", "-c:a", "aac"] if kind == "video" else [])
        code, err = _ffmpeg_run(ffmpeg, args + [path])
        if code != 0:
            raise TrialError("could not generate a sample file: " + err)
    return path, warnings


def describe_output(path):
    """A short, JSON-friendly summary of a media file (via ffprobe), or {} if that is not possible."""
    ffprobe = tools.find("ffprobe")
    if not ffprobe or not os.path.isfile(path):
        return {}
    try:
        proc = subprocess.run([ffprobe, "-v", "error", "-hide_banner", "-print_format", "json",
                               "-show_format", "-show_streams", "-i", path], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=30,
                              creationflags=_NO_WINDOW)
        raw = json.loads(proc.stdout.decode("utf-8", "replace") or "{}")
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}
    out = {}
    fmt = raw.get("format", {})
    if fmt.get("format_name"):
        out["container"] = fmt["format_name"]
    if fmt.get("duration"):
        try:
            out["duration_s"] = round(float(fmt["duration"]), 2)
        except ValueError:
            pass
    streams = []
    for s in raw.get("streams", []):
        item = {"type": s.get("codec_type"), "codec": s.get("codec_name")}
        for key in ("width", "height", "pix_fmt", "sample_rate", "channels"):
            if s.get(key) not in (None, ""):
                item[key] = s[key]
        if s.get("r_frame_rate") and s.get("codec_type") == "video":
            item["frame_rate"] = s["r_frame_rate"]
        streams.append(item)
    if streams:
        out["streams"] = streams
    return out


def run_trial(op, source, timeout=60.0, scope=None):
    """Run `op` on `source` (read only) with the output in a temporary folder, through
    engine.run.run_job with a timeout.

    Returns a dict: ok, command, exit_code, seconds, messages (the last lines the tool printed),
    and when it worked output (name, size, and ffprobe's view of it).  Raises TrialError when the
    tool is missing.  The temporary output is always deleted.

    `scope` (a cancel.CancelScope) or the thread's current one lets another thread stop the run: the
    tool's processes are terminated and the result says cancelled."""
    import tempfile
    exe = tools.tool_path(op.tool)
    if not tools.available(op.tool):
        raise TrialError("%s is not installed on this computer yet" % op.tool)
    if not os.path.isfile(source):
        raise TrialError("input file not found: " + source)
    reason = op.unavailable()
    if reason:
        raise TrialError(reason)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=guide.app_slug() + "-trial-") as tmp:
        result = {"ok": False, "input": os.path.basename(source)}
        try:
            output = os.path.join(tmp, op.output_name(source))
            spec = job_spec(op, os.path.abspath(source), output, exe or "")
        except Exception as exc:          # a bad arg value or format field: report it
            result.update(exit_code=None, problem=str(exc))
            return result
        if op.kind != "python":
            argv = [exe, *TOOL_FLAGS, *op.build_command(spec, **spec.args)]
            shown = [a.replace(spec.input, "<input>").replace(spec.output, "<output>") for a in argv[1:]]
            result["command"] = [os.path.basename(argv[0])] + shown
        stderr = []

        def log(stream, text):
            if stream == "stderr":
                stderr.append(text)

        scope = scope or cancel.current() or cancel.CancelScope()
        try:
            run_job(op, spec, log=log, timeout=timeout, cancel=scope.event, on_process=scope.track)
            result["exit_code"] = 0
        except Cancelled:
            result.update(exit_code=None, problem="the run was cancelled", cancelled=True)
        except ToolFailed as exc:
            result.update(exit_code=exc.exit_code, messages=_tail(stderr))
        except OpError as exc:            # timed out, wrote nothing, or a python op said why
            text = str(exc)
            if text.startswith("timed out"):
                result.update(exit_code=None, problem=text, messages=_tail(stderr))
            elif "without writing the output" in text:
                result.update(exit_code=0, problem="the tool finished without writing the output file")
            else:
                result.update(exit_code=1, messages=_tail(stderr) + [text])
        except Exception as exc:          # noqa: BLE001 - report, never crash the server
            result.update(exit_code=1, messages=["%s: %s" % (type(exc).__name__, exc)])
        result["seconds"] = round(time.monotonic() - started, 2)
        if result.get("exit_code") == 0 and os.path.isfile(output):
            size = os.path.getsize(output)
            result["output"] = {"name": os.path.basename(output), "bytes": size}
            if size == 0:
                result["problem"] = "the tool finished but wrote an empty file"
            else:
                result["ok"] = True
                result["output"].update(describe_output(output))
    return result


def _tail(lines):
    lines = [l.rstrip() for l in lines if l.strip() and not l.lstrip().startswith("timed out after")]
    return lines[-_TAIL_LINES:]
