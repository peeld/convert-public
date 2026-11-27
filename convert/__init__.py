"""The operations of the Peel apps (convert-public).

The app owns the window and the work queue (a work::Pipeline) and its own glue.  This
package knows about ops and tools, and works in any app.  What an op author uses is here:

    Op          one operation definition (subclass it, or declare it in JSON)
    JobSpec     everything one run of an op needs: input, output, tool path, values, arg values
    OpError     raise it from an op with a message for the user
    register    decorator that adds an Op to the registry
    registry    every op the app offers
    app_name()  the running app's name, "" when there is none

The rest of the package (AGENTS.md section 2):

    host        what the running app says: its name, its user data folder
    engine/     loading, checking and running ops; engine/jobs.py holds the queue's jobs
    ops/        the shipped ops, one folder per tool, one file per group
    media/      facts about files (ffprobe, FBX, timecode, WAV, ffmpeg helpers)
    ui/         PySide6 pieces every app shares (the arg editor)
    agent/      everything AI (agent/README.md)
    update/     self-update from signed releases

Importing this package imports neither PeelCore nor Qt.
"""
from .engine.op import JobSpec, Op, OpError
from .engine.registry import register, registry

__all__ = ["Op", "JobSpec", "OpError", "register", "registry", "app_name"]


def app_name():
    """The running app's name (for metadata an op writes), "" when there is none."""
    from . import host
    try:
        return host.app_name()
    except host.HostError:
        return ""
