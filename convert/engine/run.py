"""Running one op on one file, with no work framework around it.

    spec = job_spec(op, source, output, tool_path, settings=None, values=None)
    run_job(op, spec, log=..., progress=..., status=..., cancel=threading.Event(),
            on_process=..., timeout=None) -> output

job_spec() fills in the op's args for one file (engine/args.py) and gives the JobSpec the op
receives: the tool writes a temporary file beside `output` (paths.temp_name, spec.output).
run_job() runs it, renames the temp file to `output` when the tool succeeded, and removes it
otherwise.  OpJob (jobs.py) runs it on a worker thread and turns the callbacks into the job's
log, progress and status; a worker process, a script or the agent's trial run calls it the
same way.

Callbacks (each optional, called from the calling thread or a reader thread):
    log(stream, text)     stream is "stdout" or "stderr"
    progress(fraction)    0.0 to 1.0
    status(text)          a short line for a UI
    on_process(proc)      every child process, so a canceller can terminate() it

settings: the job's arg values (args.resolve() form; None = the definition's defaults).
values: what the caller knows about the file (engine.op.VALUES), given to the op in
JobSpec.values (only the names it declares).  The op's run() fills JobSpec.details with what
to keep about the run.

Outcome: returns `output`; raises Cancelled when `cancel` was set (nothing written),
OpError with a message for the user when it failed or ran longer than `timeout` seconds
(nothing written).

No PeelCore and no Qt here.
"""
import collections
import os
import re
import subprocess
import threading

from . import args as arglib
from . import paths
from .op import TOOL_FLAGS, JobSpec, OpError

_DURATION = re.compile(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)")
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Cancelled(Exception):
    """The run was cancelled; nothing was written."""


class ToolFailed(OpError):
    """The tool exited with a non-zero code.  `exit_code` and `tail` (its last stderr lines)
    are there for a caller that reports them, such as the agent's trial run."""

    def __init__(self, message, exit_code, tail):
        super().__init__(message)
        self.exit_code = exit_code
        self.tail = list(tail)


def _none(*_):
    pass


def job_spec(op, source, output, tool_path="", settings=None, values=None):
    """The JobSpec for running `op` on `source` to write `output` (the final path).
    Raises OpError when an arg value or a format field is bad."""
    temp = paths.temp_name(output)
    given = {k: v for k, v in (values or {}).items() if k in op.values and v not in (None, "")}
    try:
        settings = arglib.resolve(op, settings, strict=True)
        fields, typed, argv = arglib.fill(op, source, output, settings, given, write_to=temp)
    except arglib.ArgError as exc:
        raise OpError(str(exc)) from None
    return JobSpec(input=source, output=temp, tool_path=tool_path or "", values=given,
                   args=typed, arg_list=argv, fields=fields)


def final_output(spec):
    """The final path a spec's temp output is renamed to."""
    out = spec.fields.get("output") or {}
    return os.path.join(out.get("dir", ""), out.get("basename", ""))


def run_job(op, spec, log=None, progress=None, status=None, cancel=None, on_process=None, timeout=None):
    log, progress, status, on_process = log or _none, progress or _none, status or _none, on_process or _none
    cancel = cancel or threading.Event()
    output = final_output(spec)
    timer, timed_out = None, threading.Event()
    if timeout:
        procs, given_on_process = [], on_process

        def on_process(proc):
            procs.append(proc)
            given_on_process(proc)

        def expire():
            timed_out.set()
            cancel.set()
            for proc in procs:
                try:
                    if proc.poll() is None:
                        proc.terminate()
                except OSError:
                    pass
        timer = threading.Timer(timeout, expire)
        timer.daemon = True
        timer.start()
    try:
        os.makedirs(os.path.dirname(spec.output), exist_ok=True)
        if op.kind == "python":
            code, tail = _run_python(op, spec, log, status, cancel, on_process)
        else:
            code, tail = _run_tool(op, spec, log, progress, status, cancel, on_process)
        if cancel.is_set():
            raise Cancelled()
        if code != 0:
            raise ToolFailed("%s exited with code %d: %s" % (op.tool, code, " | ".join(tail[-3:])), code, tail)
        if not os.path.exists(spec.output):
            raise OpError("%s finished without writing the output" % op.tool)
        if os.path.exists(output):
            raise OpError("output exists")
        status("Finishing")
        os.replace(spec.output, output)
    except BaseException:
        _remove(spec.output)
        if timed_out.is_set():
            log("stderr", "timed out after %g seconds" % timeout)
            status("Timed out")
            raise OpError("timed out after %g seconds" % timeout) from None
        if cancel.is_set():
            log("stdout", "cancelled")
            status("Cancelled")
            raise Cancelled() from None
        raise
    finally:
        if timer is not None:
            timer.cancel()
    log("stdout", "wrote " + output)
    status("Done")
    return output


def _run_python(op, spec, log, status, cancel, on_process):
    """An op whose run() does the work (kind "python")."""
    log("stdout", "run: %s %s" % (spec.tool_path or op.tool, os.path.basename(spec.input)))
    status("Working")

    def track(proc):
        on_process(proc)
        if cancel.is_set():
            proc.terminate()

    op.run(spec, cancel, track, **spec.args)
    return 0, []


class _Progress:
    """ffmpeg's -progress lines (stdout) against the Duration it prints (stderr).  The two
    come on separate pipes and threads, so a progress line may arrive before the duration:
    the times seen so far are kept and reported, in order, once the duration is known."""

    def __init__(self, log, progress, status):
        self.log, self.progress, self.status = log, progress, status
        self.lock = threading.Lock()
        self.duration = 0.0
        self.early = []         # times seen before the duration
        self.pct = -1
        self.logged = -1

    def set_duration(self, seconds):
        with self.lock:
            if self.duration:
                return
            self.duration = seconds
            early, self.early = self.early, []
            for t in early:
                self._report(t)

    def set_time(self, seconds):
        with self.lock:
            if self.duration:
                self._report(seconds)
            else:
                self.early.append(seconds)

    def _report(self, seconds):
        fraction = min(1.0, seconds / self.duration)
        self.progress(fraction)
        percent = int(fraction * 100)
        if percent != self.pct:
            self.pct = percent
            self.status("Running: %d%%" % percent)
        if percent // 10 > self.logged // 10:
            self.logged = percent
            self.log("stdout", "progress %d%%" % percent)


def _run_tool(op, spec, log, progress, status, cancel, on_process):
    argv = [spec.tool_path, *TOOL_FLAGS]
    argv += op.build_command(spec, **spec.args)
    log("stdout", "run: " + " ".join(argv))
    status("Running")
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
    on_process(proc)
    if cancel.is_set():           # cancelled before the launch
        proc.terminate()
    tracker = _Progress(log, progress, status)
    tail = collections.deque(maxlen=12)

    def read_stderr():
        for raw in proc.stderr:
            line = raw.decode("utf-8", "replace").rstrip()
            if not line:
                continue
            match = _DURATION.search(line)
            if match:
                h, m, s = match.groups()
                tracker.set_duration(int(h) * 3600 + int(m) * 60 + float(s))
            tail.append(line)
            log("stderr", line)

    err_thread = threading.Thread(target=read_stderr, daemon=True)
    err_thread.start()
    for raw in proc.stdout:
        # key=value lines; out_time_us (and the misnamed out_time_ms) are microseconds
        key, _, value = raw.decode("utf-8", "replace").strip().partition("=")
        if key in ("out_time_us", "out_time_ms"):
            try:
                tracker.set_time(int(value) / 1_000_000)
            except ValueError:
                pass
    code = proc.wait()
    err_thread.join(5)
    proc.stdout.close()
    proc.stderr.close()
    return code, list(tail)


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass
