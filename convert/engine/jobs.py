"""The jobs an app queues: OpJob (one op on one file) and InstallJob (download a tool).
OpJob's work is run.run_job(), which needs no job: a worker process can call it directly.
Both are asynchronous: start() returns at once and a worker thread calls complete(),
fail() or acknowledgeCancel().  This is the only module that imports PeelCore.

Both report progress (setProgress, 0.0 to 1.0) and a status line (setStatus) for the UI.

How many run at once is the queue's job: apply_limits(executor) sets core's per-type
limit (Executor.setLimit).  An OpJob waiting for its turn stays READY.

Properties of an OpJob (all strings):
    op           id of a registered op
    input        full path of the source file
    output       full path of the file to write; empty until the output directory is resolved
    args         the arg values the job was added with, as JSON ({key: {"on", "value"}};
                 empty = the definition's defaults).  args.job_form() makes it
    conflict     set by the app when another queued file would write the same output
"""
import json
import os
import re
import threading

from PeelCore import work

from . import args as arglib
from . import paths, tools
from .op import OpError
from .registry import registry
from .run import Cancelled, job_spec, run_job

OP_JOB_TYPE = "job.op"
INSTALL_JOB_TYPE = "job.install"

_DOWNLOADED = re.compile(r"downloaded (\d+)%")

# Most jobs of each type RUNNING at once.  ffmpeg already uses every core, so one op job
# at a time; tool downloads are not limited.
LIMITS = {OP_JOB_TYPE: 1}


def apply_limits(executor, limits=None):
    """Give a work executor (core's StepExecutor) the limits: LIMITS, updated by `limits`
    ({type name: count}, 0 = no limit)."""
    wanted = dict(LIMITS)
    wanted.update(limits or {})
    for type_name, count in wanted.items():
        executor.setLimit(type_name, int(count))


def _prop(job, name, default=""):
    return job.properties().value(name, default)


def job_settings(op, job):
    """The job's arg values (its `args` property), resolved against `op`.  Raises
    args.ArgError when they don't fit the op (it changed since the job was added)."""
    text = _prop(job, "args")
    try:
        given = json.loads(text) if text else {}
    except ValueError:
        raise arglib.ArgError("the job's args are not valid JSON") from None
    return arglib.resolve(op, given, strict=True)


class OpJob(work.Job):
    def __init__(self, *args):
        super().__init__(*args)
        self._cancel = threading.Event()
        self._proc = None
        self._proc_lock = threading.Lock()

    def typeName(self):
        return OP_JOB_TYPE

    # ---- checks -------------------------------------------------------------------
    def validate(self):
        op = registry.get(_prop(self, "op"))
        if op is None:
            return ["unknown operation '%s'" % _prop(self, "op")]
        source = _prop(self, "input")
        problems = []
        if not os.path.isfile(source):
            problems.append("input file not found")
        elif not op.accepts(source):
            ext = os.path.splitext(source)[1] or "(no extension)"
            problems.append("'%s' does not accept %s files" % (op.label, ext))
        if not tools.available(op.tool):
            problems.append("%s is not installed" % op.tool)
        reason = op.unavailable()
        if reason:
            problems.append(reason)
        output = _prop(self, "output")
        try:
            settings = job_settings(op, self)
            if output:
                job_spec(op, source, output, "", settings)       # format fields fill in
        except (arglib.ArgError, OpError) as exc:
            problems.append("args: %s" % exc)
        problems += paths.check_output(source, output)
        conflict = _prop(self, "conflict")
        if conflict:
            problems.append(conflict)
        if not _prop(self, "output"):
            problems.append("no output path yet")
        return problems

    # ---- running ------------------------------------------------------------------
    def start(self, inputs, upstream):
        op = registry.get(_prop(self, "op"))
        source = _prop(self, "input")
        self._cancel.clear()
        threading.Thread(target=self._run, args=(op, source), daemon=True,
                         name="job-" + os.path.basename(source)).start()

    def onCancel(self):
        self._cancel.set()
        with self._proc_lock:
            proc = self._proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except OSError:
                pass

    def _track(self, proc):
        with self._proc_lock:
            self._proc = proc

    def _log(self, stream, text):
        self.log(work.LogStream.Stderr if stream == "stderr" else work.LogStream.Stdout, text)

    def _run(self, op, source):
        """Worker thread: run.run_job() with the job as its callbacks."""
        try:
            try:
                spec = job_spec(op, source, _prop(self, "output"), tools.tool_path(op.tool),
                                job_settings(op, self))
                written = run_job(op, spec, log=self._log, progress=self.setProgress,
                                  status=self.setStatus, cancel=self._cancel, on_process=self._track)
            finally:
                self._track(None)
            out = work.Params()
            out.set("output", written)
            self.complete(out)
        except Cancelled:
            self.acknowledgeCancel()
        except (OpError, arglib.ArgError) as exc:     # the tool failed, or a python op said why
            self.log(work.LogStream.Stderr, str(exc))
            self.fail(str(exc))
        except Exception as exc:        # never leave the job RUNNING
            if self._cancel.is_set():
                self.acknowledgeCancel()
            else:
                self.log(work.LogStream.Stderr, "%s: %s" % (type(exc).__name__, exc))
                self.fail("%s: %s" % (type(exc).__name__, exc))


class InstallJob(work.Job):
    """Property: tool (name in tools.json)."""

    def __init__(self, *args):
        super().__init__(*args)
        self._cancel = threading.Event()
        self._logged = -1

    def typeName(self):
        return INSTALL_JOB_TYPE

    def validate(self):
        return tools.install_problems(_prop(self, "tool"))

    def start(self, inputs, upstream):
        self._cancel.clear()
        self._logged = -1
        threading.Thread(target=self._run, args=(_prop(self, "tool"),), daemon=True).start()

    def onCancel(self):
        self._cancel.set()

    def _report(self, text):
        """tools.install's progress callback: a log line, the status, and the download
        percentage (the download is the first 90% of the work, unpacking the rest)."""
        match = _DOWNLOADED.match(text)
        if match:
            percent = int(match.group(1))
            self.setProgress(0.9 * percent / 100)
            if percent // 10 > self._logged:        # the log gets every 10%, the status every update
                self._logged = percent // 10
                self.log(work.LogStream.Stdout, text)
        else:
            self.log(work.LogStream.Stdout, text)
            if text.startswith("checksum OK"):
                self.setProgress(0.9)
        self.setStatus(text)

    def _run(self, name):
        try:
            exe = tools.install(name, self._report, self._cancel)
            out = work.Params()
            out.set("path", exe)
            self.log(work.LogStream.Stdout, "installed " + exe)
            self.setStatus("Installed")
            self.complete(out)
        except tools.Cancelled:
            self.acknowledgeCancel()
        except Exception as exc:
            self.log(work.LogStream.Stderr, str(exc))
            self.fail(str(exc))


def register_types(job_registry):
    """Teach a work.JobRegistry the two types, so a saved queue can be rebuilt."""
    job_registry.registerType(OP_JOB_TYPE, lambda id, name: OpJob(id, name))
    job_registry.registerType(INSTALL_JOB_TYPE, lambda id, name: InstallJob(id, name))
